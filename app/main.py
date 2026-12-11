import asyncio
import logging
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

import httpx
import jwt
import uvicorn
import yaml
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from swagger_ui_bundle import swagger_ui_path

from . import providers
from .geocoder import Geocoder
from .settings import AUDIENCE, ISSUER, ROLES, SUBJECT, TOKEN_TTL, Settings
from .storage import dashboard_url, save_forecast

STATIC = Path(__file__).with_name("static")
CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'"
OPENAPI_URL = "/swagger/weather-outlook-api-0.1.yml"
logger = logging.getLogger(__name__)
bearer = HTTPBearer(scheme_name="weatherJwt", bearerFormat="JWT", auto_error=False)


@asynccontextmanager
async def lifespan(application):
    application.state.settings = Settings.from_environment()
    application.state.geocoder = Geocoder(application.state.settings.geocoder_db)
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4)) as client:
        application.state.http = client
        yield


app = FastAPI(title="Weather Outlook", version="0.1", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def content_security_policy(request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(_request: Request, _exc: RequestValidationError):
    return JSONResponse({"detail": "Missing or invalid query parameters."}, status_code=400)


class Location(BaseModel):
    label: str
    lat: float
    lon: float


class Tokens(BaseModel):
    places: str
    address: str
    forecast: str


class TokenBatch(BaseModel):
    expiresIn: Literal[300]
    tokens: Tokens


class Forecast(BaseModel):
    weather: dict
    storage: Literal["saved", "disabled", "unavailable"]
    dashboard: str


class Health(BaseModel):
    status: Literal["UP"]


def allow(role):
    async def authenticate(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    ):
        try:
            if credentials is None:
                raise jwt.InvalidTokenError()
            claims = jwt.decode(
                credentials.credentials, request.app.state.settings.jwt_key, algorithms=["HS256"],
                audience=AUDIENCE, issuer=ISSUER, subject=SUBJECT,
                options={"require": ["iss", "aud", "sub", "iat", "exp", "jti", "roles"]},
            )
        except jwt.InvalidTokenError as exc:
            raise HTTPException(401, "Missing, invalid, or expired token.",
                                headers={"WWW-Authenticate": "Bearer"}) from exc
        if claims["roles"] != [role]:
            raise HTTPException(403, "Token does not grant access to this endpoint.")
    return [Depends(authenticate)]


async def coordinates(
    lat: Annotated[float, Query(ge=-90, le=90, allow_inf_nan=False)],
    lon: Annotated[float, Query(ge=-180, le=180, allow_inf_nan=False)],
):
    return lat, lon


Coordinates = Annotated[tuple[float, float], Depends(coordinates)]


@app.get("/api/health")
async def health() -> Health:
    return Health(status="UP")


@app.post("/api/tokens")
async def tokens(request: Request, response: Response) -> TokenBatch:
    response.headers["Cache-Control"] = "no-store"
    now = int(time.time())
    common = {"iss": ISSUER, "aud": AUDIENCE, "sub": SUBJECT, "iat": now, "exp": now + TOKEN_TTL}
    try:
        issued = {role: jwt.encode(common | {"roles": [role], "jti": str(uuid4())},
                                   request.app.state.settings.jwt_key, algorithm="HS256")
                  for role in ROLES}
    except Exception as exc:
        logger.exception("Token generation failed")
        raise HTTPException(500, "Token generation failed.", headers={"Cache-Control": "no-store"}) from exc
    return TokenBatch(expiresIn=TOKEN_TTL, tokens=Tokens(**issued))


async def lookup(operation, *args):
    try:
        return await asyncio.to_thread(operation, *args)
    except sqlite3.Error as exc:
        logger.warning("Address index query failed: %s", exc)
        raise HTTPException(502, "The address index is unavailable.") from exc


@app.get("/api/places", dependencies=allow("places"))
async def places(request: Request, q: Annotated[str, Query(description="3–160 characters after trimming")]) -> list[Location]:
    query = q.strip()
    if not 3 <= len(query) <= 160:
        raise HTTPException(400, "Enter 3–160 characters.")
    return await lookup(request.app.state.geocoder.search, query)


@app.get("/api/address", dependencies=allow("address"))
async def address(request: Request, point: Coordinates) -> list[Location]:
    lat, lon = point
    return await lookup(request.app.state.geocoder.reverse, lat, lon)


@app.get("/api/forecast", dependencies=allow("forecast"))
async def forecast(request: Request, point: Coordinates) -> Forecast:
    lat, lon = point
    state = request.app.state
    try:
        weather = await providers.forecast(state.http, state.settings.open_meteo_url, lat, lon)
    except providers.ProviderError as exc:
        raise HTTPException(502, "Weather provider failed.") from exc
    return Forecast(weather=weather, storage=await save_forecast(state.http, state.settings, weather, lat, lon),
                    dashboard=dashboard_url(state.settings.grafana_url, weather, lat, lon))


@app.get(OPENAPI_URL, include_in_schema=False)
async def openapi_document():
    document = deepcopy(app.openapi())
    document["openapi"] = "3.0.3"
    for model in document["components"]["schemas"].values():
        for field in model.get("properties", {}).values():
            if "const" in field:
                field["enum"] = [field.pop("const")]
    for path in document["paths"].values():
        for operation in path.values():
            operation.get("responses", {}).pop("422", None)
    return Response(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), media_type="application/yaml")


@app.get("/", include_in_schema=False)


@app.get("/index.html", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/{asset}", include_in_schema=False)
async def browser_asset(asset: str):
    if asset not in {"weather.css", "translations.js", "weather.js"}:
        raise HTTPException(404)
    return FileResponse(STATIC / asset)


@app.get("/swagger-ui/{asset}", include_in_schema=False)
async def swagger(asset: str):
    if asset in {"index.html", "init.js"}:
        return FileResponse(STATIC / ("swagger.html" if asset == "index.html" else "swagger-init.js"))
    if asset in {"swagger-ui.css", "swagger-ui-bundle.js"}:
        return FileResponse(Path(swagger_ui_path) / asset)
    raise HTTPException(404)


def run():
    uvicorn.run("app.main:app", host=os.getenv("MICRONAUT_SERVER_HOST", "localhost"),
                port=int(os.getenv("MICRONAUT_SERVER_PORT", "8081")))
