from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from google.adk.events import Event, EventActions
from google.adk.sessions import DatabaseSessionService

from agroarth_agent.runtime import AgentRuntime


class DurablePreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_weather_memory_and_history_recover_after_restarting_runner(self):
        with TemporaryDirectory() as directory:
            database = (Path(directory) / "sessions.db").as_posix()
            url = "sqlite+aiosqlite:///" + database
            first = AgentRuntime(session_service=DatabaseSessionService(db_url=url))
            try:
                token = await first.create_session()
                voice = await first.session_service.get_session(
                    app_name=first.voice.app_name, user_id=token, session_id=token
                )
                await first.session_service.append_event(voice, Event(
                    author="agroarth_voice", invocation_id="voice-demo",
                    actions=EventActions(state_delta={"weather_location": {
                        "latitude": 18.52, "longitude": 73.86, "name": "Pune, Maharashtra"
                    }}),
                ))
            finally:
                await first.close()

            second = AgentRuntime(session_service=DatabaseSessionService(db_url=url))
            try:
                self.assertIsNone(await second.get_conversation("wrong"))
                recovered = await second.get_conversation(token)
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered.weather.location.name, "Pune, Maharashtra")
                voice = await second.session_service.get_session(
                    app_name=second.voice.app_name, user_id=token, session_id=token
                )
                self.assertEqual(len(voice.events), 1)
            finally:
                await second.close()
