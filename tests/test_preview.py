import unittest
from unittest.mock import AsyncMock

from agroarth_agent.runtime import AgentRuntime
from agroarth_agent.server import AgroArthApp


class HostedPreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_public_frontend_and_same_origin_sessions(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        host = b"preview.example.com"
        origin = b"https://" + host
        app = AgroArthApp(runtime, origin.decode())
        app.voice = AsyncMock()

        async def request(path, headers=(), method="GET", socket=False):
            output = []

            async def receive():
                return {"type": "websocket.connect" if socket else "http.request", "body": b"{}"}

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
        self.assertEqual((await request("/api/session", [(b"origin", origin)], "POST"))[0]["status"], 201)
        self.assertEqual((await request("/api/session", [(b"origin", b"https://other.example")], "POST"))[0]["status"], 403)
        self.assertEqual((await request("/api/preview-status"))[0]["status"], 404)
        for supplied, allowed in [((), False), ([(b"origin", b"https://other.example")], False),
                                  ([(b"origin", origin)], True)]:
            await request("/api/voice/session", supplied, socket=True)
            self.assertEqual(app.voice.await_args.args[1], allowed)
