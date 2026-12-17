from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from google.adk.events import Event, EventActions
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from agroarth_agent.runtime import AgentRuntime
from agroarth_agent.memory import LearningTurn


class DurablePreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_weather_memory_and_history_recover_after_restarting_runner(self):
        with TemporaryDirectory() as directory:
            database = (Path(directory) / "sessions.db").as_posix()
            url = "sqlite+aiosqlite:///" + database
            first = AgentRuntime(session_service=DatabaseSessionService(db_url=url))
            try:
                token = await first.create_session("browser-one")
                other = await first.create_session("browser-one")
                await first.profile_memory.save("browser-one", "I grow pearl millet.")
                await first.profile_memory.save("browser-one", "I grow rice.")
                await first.profile_memory.remember("browser-one", token, LearningTurn(
                    "I grow rice. My first plot is River Lantern.",
                    {"crops": ("rice", "I grow rice."), "plot": ("River Lantern", "My first plot is River Lantern."),
                     "units": ("kilograms", "I prefer kilograms.")},
                ))
                preference = await first.conversation_record("browser-one", token)
                await first.set_language(preference, "mr")
                voice = await first.session_service.get_session(
                    app_name=first.voice.app_name, user_id=token, session_id=token
                )
                await first.session_service.append_event(voice, Event(
                    author="agroarth_voice", invocation_id="voice-demo",
                    actions=EventActions(state_delta={"weather_location": {
                        "latitude": 18.52, "longitude": 73.86, "name": "Pune, Maharashtra"
                    }}), input_transcription=types.Transcription(text="Use Pune", finished=True),
                ))
                chat = await first.session_service.get_session(
                    app_name=first.chat.app_name, user_id=token, session_id=token
                )
                await first.session_service.append_event(chat, Event(
                    author="user", invocation_id="chat-demo",
                    content=types.Content(role="user", parts=[types.Part(text="How many hectares?")]),
                ))
                await first.session_service.append_event(chat, Event(
                    author=first.chat.app_name, actions=EventActions(state_delta={
                        "attachment_source": "sample.pdf", "attachment_answer": "Sample attachment answer.",
                    }),
                ))
            finally:
                await first.close()

            second = AgentRuntime(session_service=DatabaseSessionService(db_url=url))
            try:
                self.assertIsNone(await second.get_conversation("wrong"))
                recovered = await second.get_conversation(token)
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered.weather.location.name, "Pune, Maharashtra")
                self.assertIsNone((await second.owned_conversation("browser-one", other)).weather.location)
                self.assertIsNone(await second.owned_conversation("browser-two", token))
                preference = await second.conversation_record("browser-one", token)
                self.assertEqual(preference.state.get("language"), "mr")
                self.assertEqual({record["session"] for record in await second.list_conversations("browser-one")},
                                 {other, token})
                self.assertEqual(await second.conversation_history(token), [
                    {"role": "You", "text": "Use Pune"},
                    {"role": "You", "text": "How many hectares?"},
                ])
                self.assertEqual(await second.conversation_history(other), [])
                self.assertEqual(await second.profile_memory.get("browser-one"), "I grow rice.")
                self.assertEqual(await second.profile_memory.get("browser-two"), "")
                self.assertEqual(await second.profile_memory.learned("browser-one", token),
                                 ({"crops": "rice"}, {"plot": "River Lantern"}))
                self.assertEqual(await second.profile_memory.learned("browser-one", other), ({"crops": "rice"}, {}))
                self.assertEqual(await second.profile_memory.learned("browser-two", token), ({}, {}))
                voice_context = await second._memory_context(token, "I grow rice.", voice=True)
                self.assertEqual(voice_context["recent_text_turns"][0]["text"], "How many hectares?")
                self.assertEqual(voice_context["earlier_attachment"]["filename"], "sample.pdf")
                switched_context = await second._memory_context(token, "", voice=True, include_voice_history=True)
                self.assertEqual(switched_context["recent_voice_turns"][0]["text"], "Use Pune")
                chat_context = await second._memory_context(token, "", voice=False)
                self.assertEqual(chat_context["recent_voice_turns"][0]["text"], "Use Pune")
                self.assertEqual(await second._memory_context(other, "", voice=True), {})
                await second.profile_memory.clear_profile("browser-one")
                self.assertEqual(await second.profile_memory.get("browser-one"), "")
                self.assertEqual(await second.profile_memory.learned("browser-one", token), ({}, {"plot": "River Lantern"}))
                voice = await second.session_service.get_session(
                    app_name=second.voice.app_name, user_id=token, session_id=token
                )
                self.assertEqual(len(voice.events), 1)
            finally:
                await second.close()
