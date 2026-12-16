"""Weather lookups shared by text chat, voice, and the local forecast form."""
import asyncio
import json
import logging
import math
import os
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Location:
    latitude: float
    longitude: float
    name: str


LOG = logging.getLogger(__name__)
SOURCE = "Open-Meteo"
CURRENT = ("temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m")
DAILY = ("temperature_2m_min", "temperature_2m_max", "precipitation_probability_max", "precipitation_sum")
SERVICE_ERROR = "The weather service is unavailable right now. Try again shortly."


class LocationError(ValueError):
    pass


def _get_json(endpoint: str, params: dict) -> dict:
    request = Request(endpoint + "?" + urlencode(params), headers={"Accept": "application/json",
                                                                      "User-Agent": "AgroArth-Weather/1.0"})
    with urlopen(request, timeout=7) as response:
        data = json.loads(response.read(512_000))
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError("Invalid weather response")
    return data


def _provider(host: str, path: str, params: dict) -> dict:
    if token := os.getenv("AGROARTH_OPEN_METEO_API_KEY"):
        host = "customer-" + host
        params = {**params, "apikey": token}
    try:
        return _get_json("https://" + host + ".open-meteo.com/v1/" + path, params)
    except HTTPError as error:
        LOG.warning("Open-Meteo %s returned HTTP %s", path, error.code)
        raise
    except URLError as error:
        LOG.warning("Open-Meteo %s connection failed (%s)", path, type(error.reason).__name__)
        raise


def _resolve_place(place: str) -> Location:
    name, separator, region = place.partition(",")
    name, region = name.strip(), region.strip()
    if len(name) < 2 or len(place) > 100 or not any(character.isalnum() for character in name):
        raise LocationError("Enter a city or postal code, optionally followed by its state.")
    geocoded = _provider("geocoding-api", "search", {
        "name": f"{name}, {region}" if separator and region else name,
        "count": 10, "language": "en", "countryCode": "IN",
    })
    matches = [item for item in geocoded.get("results", []) if item.get("country_code") == "IN"]
    if not matches:
        raise LocationError("I couldn’t find that place in India. Try a nearby city or include the state.")
    exact = [item for item in matches if str(item.get("name", "")).casefold() == name.casefold()]
    matches = exact or matches
    cities = [item for item in matches if str(item.get("feature_code", "")).startswith("PPL")]
    matches = cities or matches
    state_matches = {}
    for item in matches:
        label = ", ".join(dict.fromkeys(piece for piece in (item.get("name"), item.get("admin1")) if piece))
        state_matches.setdefault(label, item)
    if len(state_matches) > 1:
        raise LocationError("Which place do you mean? " + " or ".join(list(state_matches)[:4]) + ".")
    label, found = next(iter(state_matches.items()))
    return Location(found["latitude"], found["longitude"], label)


def _number(value, unit: str) -> str:
    if type(value) not in (int, float) or not math.isfinite(value):
        return "unavailable"
    return f"{value:g}{unit}"


def _forecast(location: Location) -> str:
    data = _provider("api", "forecast", {
        "latitude": location.latitude, "longitude": location.longitude,
        "timezone": "auto", "forecast_days": 7, "current": ",".join(CURRENT), "daily": ",".join(DAILY),
    })
    current, daily = data["current"], data["daily"]
    if not isinstance(daily.get("time"), list) or not daily["time"]:
        raise ValueError("Forecast days missing")
    lines = [
        f"{location.name} · {data['timezone']}",
        f"Current conditions at {current['time'].replace('T', ' ')} · "
        f"{_number(current.get('temperature_2m'), '°C')}, "
        f"humidity {_number(current.get('relative_humidity_2m'), '%')}, "
        f"wind {_number(current.get('wind_speed_10m'), ' km/h')}",
        "",
        "Daily forecast",
    ]
    for index, date in enumerate(daily["time"][:7]):
        low, high, chance, rain = (
            _number(daily[field][index], unit) for field, unit in zip(DAILY, ("°C", "°C", "%", " mm"))
        )
        lines.append(f"{date} · {low} to {high} · precipitation chance {chance} · {rain} expected")
    lines.append(f"Source · {SOURCE}")
    return "\n".join(lines)


@dataclass
class VoiceWeather:
    """Current weather city for one voice session, resolved from what the user says."""

    location: Location | None = None

    async def manage_location(self, action: str, place: str = "") -> dict:
        if action == "clear":
            self.location = None
            return {"message": "I cleared the weather city for this voice session."}
        if action == "get":
            if self.location:
                return {"location": self.location.name}
            return {"error": "Say your city or postal code so I can use it for local weather."}
        if action != "set":
            return {"error": "Choose whether to set, check, or clear the weather city."}
        if not isinstance(place, str) or not place.strip() or len(place) > 100:
            return {"error": "Say your city or postal code. You can include the state."}
        try:
            self.location = await asyncio.to_thread(_resolve_place, place.strip())
        except LocationError as error:
            return {"error": str(error)}
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            return {"error": SERVICE_ERROR}
        return {"location": self.location.name}

    async def get_forecast(self, place: str = "") -> dict:
        if place:
            result = await self.manage_location("set", place)
            if "error" in result:
                return result
        location = self.location
        if location is None:
            return {"error": "Which city or postal code should I check?"}
        try:
            forecast = await asyncio.to_thread(_forecast, location)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            return {"error": SERVICE_ERROR}
        return {"forecast": forecast, "source": SOURCE}
