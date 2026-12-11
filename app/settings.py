import base64
import binascii
import os
import secrets
from dataclasses import dataclass
from zoneinfo import ZoneInfo

TIMEZONE = "America/Sao_Paulo"
LOCAL_ZONE = ZoneInfo(TIMEZONE)
ISSUER = "weather-micronaut-app"
AUDIENCE = "weather-api"
SUBJECT = "anonymous-weather-client"
TOKEN_TTL = 300
ROLES = ("places", "address", "forecast")


@dataclass(frozen=True)
class Settings:
    jwt_key: bytes
    geocoder_db: str
    national_weather_url: str
    open_meteo_url: str
    grafana_url: str
    influx_url: str
    influx_org: str
    influx_bucket: str
    influx_write_token: str

    @classmethod
    def from_environment(cls):
        secret = os.getenv("WEATHER_JWT_SECRET", "")
        try:
            key = base64.b64decode(secret, validate=True) if secret else secrets.token_bytes(32)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("WEATHER_JWT_SECRET must be Base64 encoded") from exc
        if len(key) < 32:
            raise ValueError("WEATHER_JWT_SECRET must decode to at least 32 bytes")
        return cls(
            jwt_key=key,
            geocoder_db=os.getenv("GEOCODER_DB", ".geocoder/brazil.sqlite"),
            national_weather_url=os.getenv("NATIONAL_WEATHER_URL", "https://api.weather.gov"),
            open_meteo_url=os.getenv("OPEN_METEO_URL", "https://api.open-meteo.com"),
            grafana_url=os.getenv("GRAFANA_URL", "http://localhost:3000"),
            influx_url=os.getenv("INFLUX_URL", "http://localhost:8086"),
            influx_org=os.getenv("INFLUX_ORG", "weather"),
            influx_bucket=os.getenv("INFLUX_BUCKET", "forecasts"),
            influx_write_token=os.getenv("INFLUX_WRITE_TOKEN", ""),
        )
