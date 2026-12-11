import asyncio
import json
import logging

import httpx

from .settings import TIMEZONE

CURRENT_FIELDS = """
temperature_2m relative_humidity_2m apparent_temperature is_day precipitation rain
showers snowfall weather_code cloud_cover pressure_msl surface_pressure wind_speed_10m
wind_direction_10m wind_gusts_10m
""".split()
HOURLY_FIELDS = CURRENT_FIELDS + """
dew_point_2m precipitation_probability visibility uv_index cloud_cover_low cloud_cover_mid
cloud_cover_high snow_depth freezing_level_height shortwave_radiation et0_fao_evapotranspiration
""".split()
DAILY_FIELDS = """
weather_code temperature_2m_max temperature_2m_min apparent_temperature_max apparent_temperature_min
sunrise sunset daylight_duration sunshine_duration uv_index_max uv_index_clear_sky_max
rain_sum showers_sum snowfall_sum precipitation_sum precipitation_hours precipitation_probability_max
wind_speed_10m_max wind_gusts_10m_max wind_direction_10m_dominant shortwave_radiation_sum
et0_fao_evapotranspiration
""".split()
MAX_RESPONSE_BYTES = 1_000_000
logger = logging.getLogger(__name__)


class ProviderError(Exception):
    pass


async def get_object(client, url, params):
    try:
        async with asyncio.timeout(10):
            async with client.stream("GET", url, params=params) as response:
                if response.status_code != 200:
                    logger.warning("Provider %s%s returned HTTP %s",
                                   response.request.url.host, response.request.url.path,
                                   response.status_code)
                    raise ProviderError()
                length = response.headers.get("content-length")
                if length is not None and int(length) > MAX_RESPONSE_BYTES:
                    raise ProviderError()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ProviderError()
                    body.extend(chunk)
            # The API returns the provider document intact, so ensure it can be serialized as JSON.
            data = json.loads(body)
            json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
            if not isinstance(data, dict):
                raise ProviderError()
            return data
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError) as exc:
        raise ProviderError() from exc


async def forecast(client, base, lat, lon):
    return await get_object(client, base.rstrip("/") + "/v1/forecast", {
        "latitude": lat, "longitude": lon, "timezone": TIMEZONE, "forecast_days": 7,
        "current": ",".join(CURRENT_FIELDS), "hourly": ",".join(HOURLY_FIELDS),
        "daily": ",".join(DAILY_FIELDS),
    })
