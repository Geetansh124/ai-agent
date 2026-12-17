"""Serve the local browser client and run both modes through Google ADK."""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
from contextlib import aclosing
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

from google.adk.live import LiveRequestQueue
from google.genai import types

from .agent import root_agent
from .languages import DEFAULT_LANGUAGE, LANGUAGES
from .memory import MAX_PROFILE_LENGTH, LearningTurn
from .rag_snapshot import MAX_BUNDLE, bootstrap_signature, private_catalog, upload_snapshot, validate_snapshot
from .runtime import AgentRuntime, ProviderFailure, postgres_sessions, provider_message
from .uploads import MAX_JSON_BYTES, validate_upload


_WEB = Path(__file__).with_name("web")
_ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
           "/audio.js": ("audio.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
_BROWSER_COOKIE = "agroarth_browser"


def _browser_token(headers) -> str:
    try:
        cookies = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1"))
    except CookieError:
        return ""
    cookie = cookies.get(_BROWSER_COOKIE)
    return cookie.value if cookie and re.fullmatch(r"[A-Za-z0-9_-]{32}", cookie.value) else ""


def _browser_id(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest() if token else ""


async def _respond(send, status: int, body: bytes, mime: str = "application/json", *, cookie=b"") -> None:
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", f"{mime}; charset=utf-8".encode()), (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
        (b"permissions-policy", b"geolocation=(), microphone=(self)"),
        (b"content-security-policy", b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
         b"connect-src 'self' ws://127.0.0.1:* ws://localhost:*"),
        *([(b"set-cookie", cookie)] if cookie else []),
    ]})
    await send({"type": "http.response.body", "body": body})


async def _reply(send, status: int, value: dict, *, cookie=b"") -> None:
    await _respond(send, status, json.dumps(value, ensure_ascii=False).encode(), cookie=cookie)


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
    def __init__(self, runtime: AgentRuntime, public_url: str = ""):
        self.runtime = runtime
        self.public_host = b""
        if public_url:
            url = urlsplit(public_url)
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.path not in ("", "/") or url.query or url.fragment):
                raise ValueError("The hosted origin must be a single HTTPS origin.")
            self.public_host = url.netloc.lower().encode("ascii")

    def public_response(self, send):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = [(key, value) for key, value in message["headers"] if key != b"content-security-policy"]
                headers.append((b"content-security-policy",
                                b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                b"connect-src 'self' wss://" + self.public_host))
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
            if same_origin and not is_socket:
                send = self.public_response(send)
        else:
            local_host = host.partition(b":")[0] in {b"127.0.0.1", b"localhost"}
            same_origin = local_host and (origin is None or origin == scheme.encode() + b"://" + host)

        token = _browser_token(headers)
        if is_socket:
            await receive()
            await self.voice(scope["path"], same_origin, receive, send, _browser_id(token))
        elif not same_origin:
            await _reply(send, 403, {"error": "Use the app from its own browser origin."})
        else:
            await self.http(scope, receive, send, token)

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

    async def http(self, scope, receive, send, token) -> None:
        path, method = scope["path"], scope["method"]
        browser = _browser_id(token)
        if method == "GET" and path in _ASSETS:
            name, mime = _ASSETS[path]
            await _respond(send, 200, (_WEB / name).read_bytes(), mime)
        elif method == "POST" and path == "/api/session":
            try:
                payload = await _body(receive)
                previous = payload.get("session")
                cookie = b""
                if not browser:
                    token = token_urlsafe(24)
                    browser = _browser_id(token)
                    secure = "; Secure" if self.public_host or scope.get("scheme") == "https" else ""
                    cookie = (f"{_BROWSER_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; "
                              f"Max-Age=31536000{secure}").encode("ascii")
                if previous is None:
                    session = await self.runtime.create_session(browser)
                    await _reply(send, 201, {"session": session}, cookie=cookie)
                elif await self.runtime.resume_conversation(browser, previous):
                    await _reply(send, 200, {"session": previous}, cookie=cookie)
                else:
                    await _reply(send, 404, {"error": "This conversation is unavailable."})
            except (ValueError, UnicodeError) as error:
                await _reply(send, 400, {"error": str(error)})
        elif method == "GET" and path == "/api/sessions":
            await _reply(send, 200, {"conversations": await self.runtime.list_conversations(browser)})
        elif path == "/api/memory" and method in {"GET", "POST"}:
            if not browser:
                await _reply(send, 404, {"error": "Open a conversation to manage memory."})
                return
            if method == "GET":
                profile = await self.runtime.profile_memory.get(browser)
            else:
                try:
                    payload = await _body(receive)
                    clear = payload.get("clear") is True
                    profile = "" if clear else payload.get("profile")
                    if not isinstance(profile, str) or len(profile) > MAX_PROFILE_LENGTH:
                        raise ValueError(f"Enter up to {MAX_PROFILE_LENGTH:,} characters.")
                    profile = profile.strip()
                except (ValueError, UnicodeError) as error:
                    await _reply(send, 400, {"error": str(error)})
                    return
                if clear:
                    await self.runtime.profile_memory.clear_profile(browser)
                else:
                    await self.runtime.profile_memory.save(browser, profile)
            learned, _ = await self.runtime.profile_memory.learned(browser)
            await _reply(send, 200, {"profile": profile, "learned": learned})
        elif method == "GET" and (history := re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]{32})/history", path)):
            key = history[1]
            if record := await self.runtime.conversation_record(browser, key):
                await _reply(send, 200, {"turns": await self.runtime.conversation_history(key),
                                         "language": record.state.get("language", DEFAULT_LANGUAGE)})
            else:
                await _reply(send, 404, {"error": "This conversation is unavailable."})
        elif method == "POST" and (preference := re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]{32})/language", path)):
            record = await self.runtime.conversation_record(browser, preference[1])
            if record is None:
                await _reply(send, 404, {"error": "This conversation is unavailable."})
                return
            try:
                language = (await _body(receive)).get("language")
                if not isinstance(language, str) or language not in LANGUAGES:
                    raise ValueError("Choose a language from the list.")
            except (ValueError, UnicodeError) as error:
                await _reply(send, 400, {"error": str(error)})
                return
            if record.state.get("language", DEFAULT_LANGUAGE) != language:
                await self.runtime.set_language(record, language)
            await _reply(send, 200, {"language": language})
        elif method == "POST" and path == "/api/chat":
            try:
                payload = await _body(receive)
                key, text = payload.get("session"), payload.get("text", "")
                record = await self.runtime.conversation_record(browser, key)
                if record is None:
                    await _reply(send, 404, {"error": "This conversation is unavailable."})
                    return
                if not isinstance(text, str) or len(text) > 8000:
                    raise ValueError("Enter a message of at most 8,000 characters.")
                upload = validate_upload(payload["attachment"]) if "attachment" in payload else None
                question = text.strip() or ("Summarize the attached PDF." if upload else "")
                if not question:
                    raise ValueError("Enter a message or attach a PDF.")
                answer = await self.runtime.answer(key, question, upload,
                                                   language=record.state.get("language", DEFAULT_LANGUAGE),
                                                   profile=await self.runtime.profile_memory.get(browser),
                                                   browser=browser)
            except (ValueError, UnicodeError) as error:
                await _reply(send, 400, {"error": str(error)})
                return
            except ProviderFailure as error:
                await _reply(send, 502, {"error": str(error)})
                return
            await _reply(send, 200, {"answer": answer})
        else:
            await _reply(send, 404, {"error": "Page not found."})

    async def voice(self, path, same_origin, receive, send, browser) -> None:
        key = path.removeprefix("/api/voice/")
        record = (await self.runtime.conversation_record(browser, key)
                  if path.startswith("/api/voice/") and same_origin else None)
        session = await self.runtime.get_conversation(key) if record else None
        if session is None or session.voice_lock.locked():
            await send({"type": "websocket.close", "code": 1008})
            return
        async with session.voice_lock:
            await send({"type": "websocket.accept"})
            language = record.state.get("language", DEFAULT_LANGUAGE)
            pending_language = asyncio.Queue(maxsize=1)
            queue = None
            learner = LearningTurn()

            async def emit(kind, text="", **fields):
                await send({"type": "websocket.send", "text": json.dumps({"kind": kind, "text": text, **fields})})

            async def upstream():
                while True:
                    event = await receive()
                    if event["type"] == "websocket.disconnect":
                        return
                    if audio := event.get("bytes"):
                        if queue is not None and len(audio) <= 8192 and len(audio) % 2 == 0:
                            queue.send_realtime(types.Blob(data=audio, mime_type="audio/pcm;rate=16000"))
                    elif raw := event.get("text"):
                        message = json.loads(raw)
                        if not isinstance(message, dict):
                            raise ValueError("Invalid voice message.")
                        if message.get("type") == "language":
                            requested = message.get("language")
                            if not isinstance(requested, str) or requested not in LANGUAGES:
                                await emit("language_error", "Choose a language from the list.")
                            elif pending_language.full():
                                await emit("language_error", "A language change is already in progress.")
                            else:
                                pending_language.put_nowait(requested)
                        elif message.get("type") == "mic_end":
                            if queue is not None:
                                queue.send_audio_stream_end()
                        elif (message.get("type") == "text" and isinstance(message.get("text"), str)
                              and 0 < len(message["text"].strip()) <= 8000):
                            if queue is not None:
                                learner.user_text = message["text"]
                                queue.send_content(types.Content(role="user", parts=[types.Part(text=message["text"])]))
                        else:
                            raise ValueError("Invalid voice message.")

            async def downstream(requests, active_language, language_changed):
                async with aclosing(self.runtime.live_events(
                    key, requests, active_language,
                    await self.runtime.profile_memory.get(browser),
                    language_changed=language_changed, browser=browser, learner=learner,
                )) as events:
                    async for event in events:
                        if event.error_code:
                            raise ProviderFailure(provider_message(f"{event.error_code} {event.error_message}"))
                        if event.interrupted:
                            learner.take()
                            await emit("interrupted")
                        if event.input_transcription and event.input_transcription.text:
                            learner.append_transcript(event.input_transcription.text)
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
                            if part.function_response and part.function_response.name == "change_spoken_language":
                                requested = (part.function_response.response or {}).get("language")
                                if isinstance(requested, str) and requested in LANGUAGES and requested != active_language:
                                    return requested
                            if part.function_call and part.function_call.name == "ask_documents":
                                await emit("working", "Checking the document evidence…")
                        if event.turn_complete and event.interaction_status != types.InteractionStatus.IN_PROGRESS:
                            await self.runtime.profile_memory.remember(browser, key, learner.take())
                            await emit("complete")
                return None

            incoming = asyncio.create_task(upstream())
            close = True
            try:
                changed = False
                while True:
                    queue = LiveRequestQueue()
                    learner = LearningTurn()
                    if changed:
                        await emit("language", language=language)
                    playback = asyncio.create_task(downstream(queue, language, changed))
                    update = asyncio.create_task(pending_language.get())
                    next_language = None
                    try:
                        while True:
                            done, _ = await asyncio.wait({incoming, playback, update},
                                                         return_when=asyncio.FIRST_COMPLETED)
                            if incoming in done:
                                incoming.result()
                                close = False
                                break
                            next_language = update.result() if update in done else playback.result()
                            if next_language != language:
                                if next_language is not None:
                                    await emit("switching_language", language=next_language)
                                break
                            await emit("language", language=language)
                            update = asyncio.create_task(pending_language.get())
                    finally:
                        queue.close()
                        queue = None
                        for task in (playback, update):
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(playback, update, return_exceptions=True)
                    if not close or next_language is None:
                        break
                    await self.runtime.set_language(record, next_language)
                    language = next_language
                    changed = True
            except (OSError, asyncio.CancelledError):
                close = False
            except Exception as error:
                message = (str(error) if isinstance(error, ProviderFailure) else "Invalid voice message."
                           if isinstance(error, ValueError) else provider_message(error))
                await emit("error", message)
            finally:
                if not incoming.done():
                    incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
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
    app = AgroArthApp(runtime, public_url)
    with private_catalog(database_url):
        run(app, host="0.0.0.0" if public_url else "127.0.0.1", port=config.port,
            ws_max_size=16384, access_log=False)


if __name__ == "__main__":
    main()
