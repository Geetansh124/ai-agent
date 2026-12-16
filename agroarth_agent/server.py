"""Serve the local browser client and run both modes through Google ADK."""

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import aclosing
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import urlsplit

from google.adk.live import LiveRequestQueue
from google.genai import types

from .agent import root_agent
from .rag_snapshot import MAX_BUNDLE, bootstrap_signature, private_catalog, upload_snapshot, validate_snapshot
from .runtime import AgentRuntime, ProviderFailure, postgres_sessions, provider_message
from .uploads import MAX_JSON_BYTES, validate_upload
from .weather import VoiceWeather


_WEB = Path(__file__).with_name("web")
_ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
           "/audio.js": ("audio.js", "text/javascript"), "/style.css": ("style.css", "text/css")}


async def _respond(send, status: int, body: bytes, mime: str = "application/json") -> None:
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", f"{mime}; charset=utf-8".encode()), (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
        (b"permissions-policy", b"geolocation=(), microphone=(self)"),
        (b"content-security-policy", b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
         b"connect-src 'self' ws://127.0.0.1:* ws://localhost:*"),
    ]})
    await send({"type": "http.response.body", "body": body})


async def _reply(send, status: int, value: dict) -> None:
    await _respond(send, status, json.dumps(value, ensure_ascii=False).encode())


async def _body(receive) -> dict:
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ValueError("The request was interrupted.")
        body.extend(message.get("body", b""))
        if len(body) > MAX_JSON_BYTES:
            raise ValueError("The attachment exceeds the upload limit.")
        if not message.get("more_body"):
            value = json.loads(body)
            if not isinstance(value, dict):
                raise ValueError("Send a JSON object.")
            return value


class AgroArthApp:
    def __init__(self, runtime: AgentRuntime, public_url: str = "", preview_password: str = ""):
        self.runtime = runtime
        self.preview_password = preview_password.encode()
        self.public_host = b""
        if public_url:
            url = urlsplit(public_url)
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.path not in ("", "/") or url.query or url.fragment):
                raise ValueError("The hosted origin must be a single HTTPS origin.")
            if len(self.preview_password) < 24:
                raise ValueError("Set a preview password of at least 24 characters for hosted previews.")
            self.public_host = url.netloc.lower().encode("ascii")

    def preview_cookie(self, headers: dict) -> bool:
        try:
            cookies = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1"))
            expires, signature = cookies["agroarth_preview"].value.split(".", 1)
            expected = hmac.digest(self.preview_password, expires.encode("ascii"), "sha256").hex()
            return int(expires) > time.time() and hmac.compare_digest(signature.encode("ascii"), expected.encode("ascii"))
        except (CookieError, KeyError, ValueError):
            return False

    def preview_response(self, send, issue_cookie: bool):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = [(key, value) for key, value in message["headers"] if key != b"content-security-policy"]
                headers.append((b"content-security-policy",
                                b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                b"connect-src 'self' wss://" + self.public_host))
                if issue_cookie:
                    expires = str(int(time.time()) + 3600).encode()
                    signature = hmac.digest(self.preview_password, expires, "sha256").hex().encode()
                    headers.append((b"set-cookie", b"agroarth_preview=" + expires + b"." + signature
                                    + b"; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=3600"))
                message = {**message, "headers": headers}
            await send(message)
        return wrapped

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await self.runtime.close()
            await send({"type": "lifespan.shutdown.complete"})
            return

        is_socket = scope["type"] == "websocket"
        if not is_socket and scope["path"] == "/healthz" and scope["method"] in {"GET", "HEAD"}:
            await _respond(send, 200, b"ok" if scope["method"] == "GET" else b"", "text/plain")
            return

        headers = dict(scope.get("headers", []))
        scheme = "https" if scope.get("scheme") in {"https", "wss"} else "http"
        origin = headers.get(b"origin")
        host = headers.get(b"host", b"").lower()
        if (not is_socket and self.public_host and host == self.public_host
                and scope["path"] == "/internal/bootstrap-corpus" and scope["method"] == "POST"):
            await self.bootstrap_corpus(headers, receive, send)
            return
        if self.public_host:
            expected_origin = b"https://" + self.public_host
            same_origin = host == self.public_host and (origin == expected_origin or (origin is None and not is_socket))
            if same_origin:
                authorized = self.preview_cookie(headers)
                if not is_socket and not authorized:
                    credentials = b"Basic " + base64.b64encode(b"preview:" + self.preview_password)
                    if not hmac.compare_digest(headers.get(b"authorization", b""), credentials):
                        await send({"type": "http.response.start", "status": 401, "headers": [
                            (b"www-authenticate", b'Basic realm="AgroArth preview"'),
                            (b"cache-control", b"no-store"), (b"content-type", b"text/plain; charset=utf-8"),
                        ]})
                        await send({"type": "http.response.body", "body": b"Enter the AgroArth preview credentials."})
                        return
                if is_socket:
                    same_origin = authorized
                else:
                    send = self.preview_response(send, issue_cookie=not authorized)
        else:
            local_host = host.partition(b":")[0] in {b"127.0.0.1", b"localhost"}
            same_origin = local_host and (origin is None or origin == scheme.encode() + b"://" + host)

        if is_socket:
            await receive()
            await self.voice(scope["path"], same_origin, receive, send)
        elif not same_origin:
            await _reply(send, 403, {"error": "Use the app from its own browser origin."})
        else:
            await self.http(scope, receive, send)

    async def bootstrap_corpus(self, headers, receive, send) -> None:
        database_url = os.getenv("DATABASE_URL")
        digest = headers.get(b"x-agroarth-corpus-sha256", b"").decode("ascii", "replace")
        signature = headers.get(b"x-agroarth-corpus-signature", b"")
        if (not database_url or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
                or not hmac.compare_digest(signature, bootstrap_signature(database_url, digest).encode())):
            await _reply(send, 403, {"error": "Private corpus authorization failed."})
            return
        payload = bytearray()
        while True:
            request = await receive()
            if request["type"] == "http.disconnect":
                return
            payload.extend(request.get("body", b""))
            if len(payload) > MAX_BUNDLE:
                await _reply(send, 413, {"error": "Private corpus exceeds the preview size limit."})
                return
            if not request.get("more_body"):
                break
        if not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), digest):
            await _reply(send, 400, {"error": "Private corpus checksum mismatch."})
            return
        try:
            snapshot = bytes(payload)
            await asyncio.to_thread(validate_snapshot, snapshot)
            created = await asyncio.to_thread(upload_snapshot, database_url, snapshot, replace=False)
        except ValueError as error:
            await _reply(send, 400, {"error": str(error)})
            return
        except Exception:
            await _reply(send, 502, {"error": "Could not store the private corpus in PostgreSQL."})
            return
        await _reply(send, 201 if created else 409, {"created": created, "sha256": digest} if created
                     else {"error": "A private corpus is already present."})

    async def http(self, scope, receive, send) -> None:
        path, method = scope["path"], scope["method"]
        if method == "GET" and path in _ASSETS:
            name, mime = _ASSETS[path]
            await _respond(send, 200, (_WEB / name).read_bytes(), mime)
        elif method == "GET" and path == "/api/preview-status" and self.public_host:
            from .rag import index_path, load_index
            snapshot = await asyncio.to_thread(load_index, index_path())
            weather = await VoiceWeather().get_forecast("Pune, Maharashtra")
            await _reply(send, 200, {"documents": len(snapshot or {}), "database": bool(os.getenv("DATABASE_URL")),
                                     "weather": "forecast" in weather})
        elif method == "POST" and path == "/api/session":
            try:
                payload = await _body(receive)
                previous = payload.get("session")
                if await self.runtime.get_conversation(previous):
                    await _reply(send, 200, {"session": previous})
                else:
                    await _reply(send, 201, {"session": await self.runtime.create_session()})
            except (ValueError, UnicodeError) as error:
                await _reply(send, 400, {"error": str(error)})
        elif method == "POST" and path == "/api/chat":
            try:
                payload = await _body(receive)
                key, text = payload.get("session"), payload.get("text", "")
                if await self.runtime.get_conversation(key) is None:
                    await _reply(send, 404, {"error": "The chat session expired. Refresh and try again."})
                    return
                if not isinstance(text, str) or len(text) > 8000:
                    raise ValueError("Enter a message of at most 8,000 characters.")
                upload = validate_upload(payload["attachment"]) if "attachment" in payload else None
                question = text.strip() or ("Summarize the attached PDF." if upload else "")
                if not question:
                    raise ValueError("Enter a message or attach a PDF.")
                answer = await self.runtime.answer(key, question, upload)
            except (ValueError, UnicodeError) as error:
                await _reply(send, 400, {"error": str(error)})
                return
            except ProviderFailure as error:
                await _reply(send, 502, {"error": str(error)})
                return
            await _reply(send, 200, {"answer": answer})
        else:
            await _reply(send, 404, {"error": "Page not found."})

    async def voice(self, path, same_origin, receive, send) -> None:
        key = path.removeprefix("/api/voice/")
        session = await self.runtime.get_conversation(key) if path.startswith("/api/voice/") and same_origin else None
        if session is None or session.voice_lock.locked():
            await send({"type": "websocket.close", "code": 1008})
            return
        async with session.voice_lock:
            await send({"type": "websocket.accept"})
            queue = LiveRequestQueue()

            async def emit(kind, text="", **fields):
                await send({"type": "websocket.send", "text": json.dumps({"kind": kind, "text": text, **fields})})

            async def upstream():
                while True:
                    event = await receive()
                    if event["type"] == "websocket.disconnect":
                        return False
                    if audio := event.get("bytes"):
                        if len(audio) <= 8192 and len(audio) % 2 == 0:
                            queue.send_realtime(types.Blob(data=audio, mime_type="audio/pcm;rate=16000"))
                    elif raw := event.get("text"):
                        message = json.loads(raw)
                        if not isinstance(message, dict):
                            raise ValueError("Invalid voice message.")
                        if message.get("type") == "mic_end":
                            queue.send_audio_stream_end()
                        elif (message.get("type") == "text" and isinstance(message.get("text"), str)
                              and 0 < len(message["text"].strip()) <= 8000):
                            queue.send_content(types.Content(role="user", parts=[types.Part(text=message["text"])]))
                        else:
                            raise ValueError("Invalid voice message.")

            async def downstream():
                async with aclosing(self.runtime.live_events(key, queue)) as events:
                    async for event in events:
                        if event.error_code:
                            raise ProviderFailure(provider_message(f"{event.error_code} {event.error_message}"))
                        if event.interrupted:
                            await emit("interrupted")
                        for role, transcript in (("user", event.input_transcription),
                                                 ("assistant", event.output_transcription)):
                            if transcript and transcript.text:
                                await emit(role, transcript.text, finished=bool(transcript.finished))
                        for part in (event.content.parts or []) if event.content else []:
                            if part.inline_data and (part.inline_data.mime_type or "").startswith("audio/pcm"):
                                await send({"type": "websocket.send", "bytes": part.inline_data.data})
                            if part.function_response and part.function_response.name == "ask_documents":
                                answer = (part.function_response.response or {}).get("answer")
                                if answer:
                                    await emit("sources", answer)
                            if part.function_call and part.function_call.name == "ask_documents":
                                await emit("working", "Checking the document evidence…")
                        if event.turn_complete and event.interaction_status != types.InteractionStatus.IN_PROGRESS:
                            await emit("complete")
                return True

            tasks = {asyncio.create_task(upstream()), asyncio.create_task(downstream())}
            close = True
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                close = all(task.result() for task in done)
            except (OSError, asyncio.CancelledError):
                close = False
            except Exception as error:
                message = (str(error) if isinstance(error, ProviderFailure) else "Invalid voice message."
                           if isinstance(error, ValueError) else provider_message(error))
                await emit("error", message)
            finally:
                queue.close()
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if close:
                await send({"type": "websocket.close", "code": 1000})


def main() -> None:
    from google.adk.cli.utils.envs import load_dotenv_for_agent
    from uvicorn import run

    agent_dir = Path(__file__).resolve().parent
    load_dotenv_for_agent(agent_dir.name, str(agent_dir.parent))

    arguments = argparse.ArgumentParser(description="Run the local AgroArth ADK app.")
    arguments.add_argument("--port", default=os.getenv("PORT", "8000"), type=int)
    config = arguments.parse_args()
    chat = root_agent.model_copy(update={"model": os.getenv("AGROARTH_MODEL") or root_agent.model})
    public_url = os.getenv("RENDER_EXTERNAL_URL", "")
    if os.getenv("RENDER") == "true" and not public_url:
        raise SystemExit("Render must provide RENDER_EXTERNAL_URL.")
    database_url = os.getenv("DATABASE_URL")
    session_service = postgres_sessions(database_url) if database_url else None
    runtime = AgentRuntime(chat_agent=chat, session_service=session_service)
    app = AgroArthApp(runtime, public_url, os.getenv("AGROARTH_PREVIEW_PASSWORD", ""))
    with private_catalog(database_url):
        run(app, host="0.0.0.0" if public_url else "127.0.0.1", port=config.port,
            ws_max_size=16384, access_log=False)


if __name__ == "__main__":
    main()
