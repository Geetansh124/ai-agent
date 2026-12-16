import base64
import secrets
import unittest
from unittest.mock import AsyncMock

from agroarth_agent.runtime import AgentRuntime
from agroarth_agent.server import AgroArthApp


class HostedPreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_http_password_and_websocket_cookie(self):
        runtime = AgentRuntime()
        self.addAsyncCleanup(runtime.close)
        host = b"preview.example.com"
        origin = b"https://" + host
        password = secrets.token_urlsafe(28)
        app = AgroArthApp(runtime, origin.decode(), password)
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
        self.assertEqual((await request("/api/session", method="POST"))[0]["status"], 401)
        credentials = b"Basic " + base64.b64encode(("preview:" + password).encode())
        response = await request("/", [(b"authorization", credentials)])
        self.assertEqual(response[0]["status"], 200)
        issued = dict(response[0]["headers"])
        self.assertIn(b"; Secure; HttpOnly; SameSite=Strict", issued[b"set-cookie"])
        self.assertIn(b"wss://" + host, issued[b"content-security-policy"])
        cookie = issued[b"set-cookie"].split(b";", 1)[0]
        response = await request("/api/session", [(b"cookie", cookie), (b"origin", origin)], "POST")
        self.assertEqual(response[0]["status"], 201)
        for headers, allowed in [
            ([(b"origin", origin)], False),
            ([(b"cookie", cookie), (b"origin", b"https://other.example")], False),
            ([(b"cookie", cookie), (b"origin", origin)], True),
        ]:
            await request("/api/voice/session", headers, socket=True)
            self.assertEqual(app.voice.await_args.args[1], allowed)
