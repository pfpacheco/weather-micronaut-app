import base64
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import jwt
import yaml

from app.geocoder_import import build
from app.main import app
from app.providers import CURRENT_FIELDS, DAILY_FIELDS, HOURLY_FIELDS
from app.settings import LOCAL_ZONE
from app.storage import encode_points

KEY = b"k" * 32
WEATHER = {
    "timezone": "America/Sao_Paulo",
    "current": {"time": "2026-02-03T11:15", "interval": 900, "temperature_2m": 25.2},
    "current_units": {"temperature_2m": "°C"},
    "hourly": {"time": ["2026-02-03T12:00", "2026-02-03T13:00"], "temperature_2m": [26, None]},
    "daily": {"time": ["2026-02-03"], "rain_sum": [1.2], "sunrise": ["2026-02-03T06:00"]},
}


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        data = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(data) / "places.sqlite"
        records = {"type": "Place", "content": [
            {"centroid": [-46.6, -23.5], "name": {"name": "São Paulo"},
             "address": {"street": "Rua A", "city": "São Paulo"},
             "housenumber": "7", "country_code": "br"},
            {"centroid": [0, 91], "name": {"name": "Invalid"}},
        ]}
        build(io.BytesIO(json.dumps(records, separators=(",", ":")).encode()), self.database)
        env = patch.dict("os.environ", {
            "WEATHER_JWT_SECRET": base64.b64encode(KEY).decode(),
            "INFLUX_WRITE_TOKEN": "write-token",
            "GEOCODER_DB": str(self.database),
            "OPEN_METEO_URL": "https://forecast.test",
            "INFLUX_URL": "https://influx.test",
        })
        env.start()
        self.addCleanup(env.stop)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        )
        self.calls = []
        self.write_status = 204
        self.weather = WEATHER
        def upstream(request):
            self.calls.append(request)
            if request.url.host == "forecast.test":
                return httpx.Response(200, json=self.weather)
            return httpx.Response(self.write_status)

        app.state.http = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
        self.batch = await self.client.post("/api/tokens")
        self.tokens = self.batch.json()["tokens"]

    def auth(self, role):
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    async def test_roles_and_validation(self):
        self.assertEqual(self.batch.headers["Cache-Control"], "no-store")
        self.assertEqual(self.batch.json()["expiresIn"], 300)
        ids = set()
        for role, token in self.tokens.items():
            claims = jwt.decode(token, KEY, algorithms=["HS256"], audience="weather-api", issuer="weather-micronaut-app")
            self.assertEqual(claims["exp"] - claims["iat"], 300)
            self.assertEqual(claims["roles"], [role])
            self.assertEqual(claims["sub"], "anonymous-weather-client")
            ids.add(UUID(claims["jti"]))
        self.assertEqual(len(ids), 3)
        self.assertEqual((await self.client.get("/api/forecast")).status_code, 401)
        self.assertEqual((await self.client.get("/api/forecast", headers=self.auth("places"))).status_code, 403)
        for query in ("", "?lat=nan&lon=0", "?lat=1&lon=inf", "?lat=-91&lon=0", "?lat=0&lon=181"):
            self.assertEqual((await self.client.get("/api/forecast" + query, headers=self.auth("forecast"))).status_code, 400)
        self.assertEqual((await self.client.get("/api/places?q=ab", headers=self.auth("places"))).status_code, 400)
        self.assertEqual(self.calls, [])

    async def test_lookup(self):
        for path, role in [
            ("/api/places?q=%20Rua%20A%20", "places"),
            ("/api/places?q=Sao+Pau", "places"),
            ("/api/places?q=R.+A", "places"),
            ("/api/address?lat=-23.5&lon=-46.6", "address"),
        ]:
            result = await self.client.get(path, headers=self.auth(role))
            self.assertEqual(result.json(), [{"label": "São Paulo, Rua A 7, Brasil", "lat": -23.5, "lon": -46.6}])
        self.assertEqual(self.calls, [])
        missing = await self.client.get("/api/address?lat=0&lon=0", headers=self.auth("address"))
        self.assertEqual(missing.json(), [])

    async def test_missing_index_keeps_coordinate_forecasts_available(self):
        self.database.unlink()
        with self.assertLogs("app.main", level="WARNING") as logs:
            search = await self.client.get("/api/places?q=Rua+Example", headers=self.auth("places"))
            address = await self.client.get("/api/address?lat=1&lon=2", headers=self.auth("address"))
        self.assertEqual(search.status_code, 502)
        self.assertEqual(address.status_code, 502)
        self.assertNotIn("Example", logs.output[0])
        result = await self.client.get("/api/forecast?lat=1&lon=2", headers=self.auth("forecast"))
        self.assertEqual(result.status_code, 200)

    async def test_forecast_and_write(self):
        path = "/api/forecast?lat=-23.55051&lon=-46.63334"
        result = await self.client.get(path, headers=self.auth("forecast"))
        self.assertEqual(result.status_code, 200)
        body = result.json()
        self.assertEqual(body["weather"], WEATHER)
        self.assertEqual(body["storage"], "saved")
        params = self.calls[0].url.params
        self.assertEqual(params["latitude"], "-23.55051")
        self.assertEqual(params["longitude"], "-46.63334")
        self.assertEqual(params["timezone"], "America/Sao_Paulo")
        self.assertEqual(params["forecast_days"], "7")
        for period, fields in [("current", CURRENT_FIELDS), ("hourly", HOURLY_FIELDS), ("daily", DAILY_FIELDS)]:
            self.assertEqual(params[period].split(","), fields)
        write = self.calls[1]
        self.assertEqual(write.url.path, "/api/v2/write")
        self.assertEqual(write.url.params["precision"], "s")
        self.assertEqual(write.headers["Authorization"], "Token write-token")
        self.assertEqual(write.content.decode(), encode_points(WEATHER, -23.55051, -46.63334))
        dashboard = parse_qs(urlsplit(body["dashboard"]).query)
        self.assertEqual(dashboard["var-location"], ["-23.55051,-46.63334"])
        self.assertEqual(dashboard["timezone"], ["America/Sao_Paulo"])
        self.write_status = 500
        result = await self.client.get(path, headers=self.auth("forecast"))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["storage"], "unavailable")

    async def test_public_health_and_openapi(self):
        response = await self.client.get("/api/health")
        self.assertEqual(response.json(), {"status": "UP"})
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        response = await self.client.get("/swagger/weather-outlook-api-0.1.yml")
        document = yaml.safe_load(response.text)
        self.assertEqual(document["components"]["securitySchemes"]["weatherJwt"]["scheme"], "bearer")
        self.assertEqual(document["paths"]["/api/forecast"]["get"]["security"], [{"weatherJwt": []}])
        self.assertNotIn("422", document["paths"]["/api/forecast"]["get"]["responses"])


class StorageTests(unittest.TestCase):
    def test_numeric_fields_and_local_timestamps(self):
        lines = encode_points(WEATHER, -23.55051, -46.63334).splitlines()
        self.assertEqual(len(lines), 3)
        times = [(11, 15), (12, 0), (0, 0)]
        measurements = ["current", "hourly", "daily_sao_paulo"]
        fields = ["temperature_2m=25.2", "temperature_2m=26.0", "rain_sum=1.2"]
        for line, measurement, field, (hour, minute) in zip(lines, measurements, fields, times):
            stamp = int(datetime(2026, 2, 3, hour, minute, tzinfo=LOCAL_ZONE).timestamp())
            self.assertEqual(line, f"weather_{measurement},location=-235505_-466333 {field} {stamp}")
