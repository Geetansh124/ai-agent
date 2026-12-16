import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agroarth_agent.runtime import AgentRuntime
from agroarth_agent.server import AgroArthApp
from agroarth_agent.weather import Location, VoiceWeather


class WeatherTest(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_city_requires_spoken_clarification(self):
        places = {"results": [
            {"name": "Rampur", "feature_code": "PPL", "country_code": "IN", "admin1": "Uttar Pradesh"},
            {"name": "Rampur", "feature_code": "PPL", "country_code": "IN", "admin1": "Himachal Pradesh"},
        ]}
        with patch("agroarth_agent.weather._provider", return_value=places) as provider:
            result = await VoiceWeather().get_forecast("Rampur")
        self.assertIn("Which place", result["error"])
        provider.assert_called_once()

    async def test_voice_tools_remember_city_for_followups_and_can_clear_it(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        key = await runtime.create_session()
        other = await runtime.create_session()
        context = SimpleNamespace(state={"conversation_key": key})
        second = SimpleNamespace(state={"conversation_key": other})
        tools = {tool.__name__: tool for tool in runtime.voice.agent.tools}
        self.assertNotIn("get_weather", {tool.__name__ for tool in runtime.chat.agent.tools})

        pune = Location(18.52, 73.86, "Pune, Maharashtra")
        with patch("agroarth_agent.weather._resolve_place", return_value=pune) as locate, patch(
            "agroarth_agent.weather._forecast", return_value="Pune forecast"
        ) as forecast:
            self.assertEqual((await tools["get_weather"](context, "Pune"))["forecast"], "Pune forecast")
            self.assertEqual((await tools["get_weather"](context))["forecast"], "Pune forecast")
            self.assertEqual(await tools["manage_weather_location"](context, "get"), {"location": pune.name})
            locate.assert_called_once_with("Pune")
            self.assertEqual(forecast.call_count, 2)
            self.assertIn("Which city", (await tools["get_weather"](second))["error"])
            await tools["manage_weather_location"](context, "clear")
            self.assertIn("Which city", (await tools["get_weather"](context))["error"])

    async def test_provider_failure_is_reported(self):
        with patch("agroarth_agent.weather._forecast", side_effect=OSError()):
            result = await VoiceWeather(Location(18.52, 73.86, "Pune")).get_forecast()
        self.assertIn("unavailable", result["error"])

    async def test_browser_weather_and_location_routes_are_removed(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        app = AgroArthApp(runtime)

        async def request(method, path):
            output = []

            async def receive():
                return {"type": "http.request", "body": b"{}"}

            async def send(event):
                output.append(event)

            await app({"type": "http", "method": method, "path": path,
                       "headers": [(b"host", b"127.0.0.1:8038")]}, receive, send)
            return output[0], output[1]["body"]

        page, body = await request("GET", "/")
        self.assertIn(b"geolocation=()", dict(page["headers"])[b"permissions-policy"])
        self.assertNotIn(b"weather-form", body)
        for path in ("/api/location", "/api/weather"):
            response, body = await request("POST", path)
            self.assertEqual(response["status"], 404)
            self.assertEqual(json.loads(body), {"error": "Page not found."})
