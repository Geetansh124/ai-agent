import unittest
import asyncio
import json
from unittest.mock import ANY, AsyncMock, patch

from google.adk.events import Event
from google.genai import types

from agroarth_agent.runtime import AgentRuntime
from agroarth_agent.server import AgroArthApp


class HostedPreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_voice_switches_language_on_the_same_socket(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        key = await runtime.create_session("owner")
        app = AgroArthApp(runtime)
        frames, output, models = asyncio.Queue(), asyncio.Queue(), asyncio.Queue()
        events = asyncio.Queue()

        async def live_events(key, requests, language, profile, *, language_changed, browser, learner):
            await models.put((language, language_changed))
            while True:
                yield await events.get()

        runtime.live_events = live_events
        socket = asyncio.create_task(app.voice(f"/api/voice/{key}", True, frames.get, output.put, "owner"))
        async with asyncio.timeout(4):
            try:
                self.assertEqual((await output.get())["type"], "websocket.accept")
                self.assertEqual(await models.get(), ("en", False))
                await frames.put({"type": "websocket.receive",
                                  "text": json.dumps({"type": "language", "language": "hi"})})
                self.assertEqual(json.loads((await output.get())["text"])["kind"], "switching_language")
                self.assertEqual(json.loads((await output.get())["text"])["language"], "hi")
                self.assertEqual(await models.get(), ("hi", True))

                await events.put(Event(author="agroarth_voice", content=types.Content(parts=[
                    types.Part.from_function_response(name="change_spoken_language", response={"language": "ta"}),
                ])))
                self.assertEqual(json.loads((await output.get())["text"])["kind"], "switching_language")
                self.assertEqual(json.loads((await output.get())["text"])["language"], "ta")
                self.assertEqual(await models.get(), ("ta", True))
                self.assertEqual((await runtime.conversation_record("owner", key)).state["language"], "ta")
            finally:
                await frames.put({"type": "websocket.disconnect"})
                await socket

    async def test_public_frontend_and_same_origin_sessions(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        host = b"preview.example.com"
        origin = b"https://" + host
        app = AgroArthApp(runtime, origin.decode())

        async def request(path, headers=(), method="GET", socket=False, payload=None):
            output = []

            async def receive():
                return {"type": "websocket.connect" if socket else "http.request",
                        "body": json.dumps(payload or {}).encode()}

            async def send(message):
                output.append(message)

            scope = {"type": "websocket" if socket else "http", "path": path,
                     "method": method, "scheme": "http", "headers": [(b"host", host), *headers]}
            await app(scope, receive, send)
            return output

        self.assertEqual((await request("/healthz"))[0]["status"], 200)
        response = await request("/")
        self.assertEqual(response[0]["status"], 200)
        headers = dict(response[0]["headers"])
        self.assertNotIn(b"www-authenticate", headers)
        self.assertNotIn(b"set-cookie", headers)
        self.assertIn(b"wss://" + host, headers[b"content-security-policy"])
        self.assertEqual((await request("/api/session", [(b"origin", b"https://other.example")], "POST"))[0]["status"], 403)
        self.assertEqual((await request("/api/preview-status"))[0]["status"], 404)
        with patch.object(app, "voice", new_callable=AsyncMock) as voice:
            for supplied, allowed in [((), False), ([(b"origin", b"https://other.example")], False),
                                      ([(b"origin", origin)], True)]:
                await request("/api/voice/session", supplied, socket=True)
                self.assertEqual(voice.await_args.args[1], allowed)

        async def start_browser():
            response = await request("/api/session", method="POST")
            self.assertEqual(response[0]["status"], 201)
            cookie = dict(response[0]["headers"])[b"set-cookie"].split(b"; ")
            for attribute in (b"HttpOnly", b"SameSite=Strict", b"Secure"):
                self.assertIn(attribute, cookie[1:])
            return json.loads(response[1]["body"])["session"], [(b"cookie", cookie[0]), (b"origin", origin)]

        first_key, own_headers = await start_browser()
        other_key, other_headers = await start_browser()
        result = await request("/api/memory", own_headers, "POST", payload={"profile": "  I prefer metric units.  "})
        self.assertEqual(json.loads(result[1]["body"]), {"profile": "I prefer metric units.", "learned": {}})
        self.assertEqual((await request("/api/memory", method="POST", payload={"profile": "Hello"}))[0]["status"], 404)
        self.assertEqual(json.loads((await request("/api/memory", other_headers))[1]["body"]),
                         {"profile": "", "learned": {}})
        self.assertEqual((await request("/api/memory", own_headers, "POST", payload={"profile": "x" * 1001}))[0]["status"], 400)
        second = await request("/api/session", own_headers, "POST")
        second_key = json.loads(second[1]["body"])["session"]
        for browser_headers, expected in ((own_headers, {first_key, second_key}), (other_headers, {other_key})):
            listing = await request("/api/sessions", browser_headers)
            self.assertEqual({row["session"] for row in json.loads(listing[1]["body"])["conversations"]}, expected)
        self.assertEqual((await request("/api/session", own_headers, "POST",
                                        payload={"session": first_key}))[0]["status"], 200)
        self.assertEqual((await request(f"/api/sessions/{first_key}/history", own_headers))[0]["status"], 200)
        language_path = f"/api/sessions/{first_key}/language"
        for language in ("en", "hi", "bn", "te", "mr", "ta"):
            result = await request(language_path, own_headers, "POST", payload={"language": language})
            self.assertEqual(result[0]["status"], 200)
            history = await request(f"/api/sessions/{first_key}/history", own_headers)
            self.assertEqual(json.loads(history[1]["body"])["language"], language)
        self.assertEqual((await request(language_path, own_headers, "POST",
                                        payload={"language": ["fr"]}))[0]["status"], 400)
        with patch.object(runtime, "answer", new_callable=AsyncMock, return_value="வணக்கம்") as answer:
            await request("/api/chat", own_headers, "POST", payload={"session": first_key, "text": "Hello"})
            answer.assert_awaited_once_with(first_key, "Hello", None, language="ta",
                                            profile="I prefer metric units.", browser=ANY)
            await request("/api/chat", own_headers, "POST", payload={"session": second_key, "text": "Hello"})
            answer.assert_awaited_with(second_key, "Hello", None, language="en",
                                       profile="I prefer metric units.", browser=ANY)
        await request("/api/memory", own_headers, "POST", payload={"clear": True})
        self.assertEqual(json.loads((await request("/api/memory", own_headers))[1]["body"]),
                         {"profile": "", "learned": {}})
        history = await request(f"/api/sessions/{second_key}/history", own_headers)
        self.assertEqual(json.loads(history[1]["body"])["language"], "en")
        for foreign_headers in (other_headers, [(b"origin", origin)]):
            self.assertEqual((await request(language_path, foreign_headers, "POST",
                                            payload={"language": "en"}))[0]["status"], 404)
            self.assertEqual((await request("/api/session", foreign_headers, "POST",
                                            payload={"session": first_key}))[0]["status"], 404)
            self.assertEqual((await request(f"/api/sessions/{first_key}/history", foreign_headers))[0]["status"], 404)
            self.assertEqual((await request("/api/chat", foreign_headers, "POST",
                                            payload={"session": first_key, "text": "Hello"}))[0]["status"], 404)
            self.assertEqual((await request(f"/api/voice/{first_key}", foreign_headers, socket=True))[0]["code"], 1008)

        legacy_key = await runtime.create_session()
        self.assertEqual((await request("/api/session", own_headers, "POST",
                                        payload={"session": legacy_key}))[0]["status"], 200)
        self.assertEqual((await request("/api/session", other_headers, "POST",
                                        payload={"session": legacy_key}))[0]["status"], 404)
