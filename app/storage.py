import asyncio
import logging
import math
import re
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

import httpx

from .settings import LOCAL_ZONE, TIMEZONE

MEASUREMENTS = {
    "current": "weather_current",
    "hourly": "weather_hourly",
    "daily": "weather_daily_sao_paulo",
}
FIELD = re.compile(r"[a-z][a-z0-9_]*")
logger = logging.getLogger(__name__)


def provider_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.replace(tzinfo=LOCAL_ZONE) if parsed.tzinfo is None else parsed.astimezone(LOCAL_ZONE)
    except (ValueError, OverflowError):
        return None


def samples(weather, period):
    data = weather.get(period)
    if not isinstance(data, dict):
        return
    times = data.get("time")
    if period == "current":
        yield times, data
    elif isinstance(times, list):
        columns = {key: values for key, values in data.items() if isinstance(values, list)}
        for index, stamp in enumerate(times):
            yield stamp, {key: values[index] for key, values in columns.items() if index < len(values)}


def encode_points(weather, lat, lon):
    location = f"{round(lat * 10000)}_{round(lon * 10000)}"
    lines = []
    for period, measurement in MEASUREMENTS.items():
        for stamp, values in samples(weather, period):
            parsed = provider_time(stamp)
            if parsed is None:
                continue
            if period == "daily":
                parsed = parsed.replace(hour=0, minute=0, second=0, microsecond=0)
            fields = []
            for key, value in values.items():
                if key == "interval" or not FIELD.fullmatch(key) or type(value) not in (float, int):
                    continue
                try:
                    numeric = float(value)
                except OverflowError:
                    continue
                if math.isfinite(numeric):
                    fields.append(f"{key}={numeric!r}")
            if fields:
                lines.append(f'{measurement},location={location} {",".join(fields)} {int(parsed.timestamp())}')
    return "\n".join(lines)


async def save_forecast(client, settings, weather, lat, lon):
    if not settings.influx_write_token:
        return "disabled"
    body = encode_points(weather, lat, lon)
    if not body:
        return "unavailable"
    try:
        async with asyncio.timeout(4):
            response = await client.post(
                settings.influx_url.rstrip("/") + "/api/v2/write",
                params={"org": settings.influx_org, "bucket": settings.influx_bucket, "precision": "s"},
                content=body.encode(),
                headers={"Content-Type": "text/plain; charset=utf-8",
                         "Authorization": f"Token {settings.influx_write_token}"},
            )
        if response.status_code == 204:
            return "saved"
        logger.warning("InfluxDB write returned HTTP %s", response.status_code)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
        logger.warning("InfluxDB write failed")
    return "unavailable"


def dashboard_url(base, weather, lat, lon):
    current = weather.get("current")
    start = provider_time(current.get("time")) if isinstance(current, dict) else None
    if start is None:
        params = {"from": "now-6h", "to": "now+7d"}
    else:
        params = {"from": int(start.timestamp() * 1000),
                  "to": int((start + timedelta(days=7)).timestamp() * 1000)}
    params.update({"var-location": f"{Decimal(str(lat)):f},{Decimal(str(lon)):f}", "timezone": TIMEZONE})
    return base.rstrip("/") + "/d/weather-forecast/weather-forecast?" + urlencode(params)
