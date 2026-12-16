"""Serve the local browser client and run both modes through Google ADK."""

import argparse
import asyncio
import json
import os
from contextlib import aclosing
from pathlib import Path

from google.adk.live import LiveRequestQueue
from google.genai import types

from .agent import root_agent
from .runtime import AgentRuntime, ProviderFailure, provider_message
from .uploads import MAX_JSON_BYTES, validate_upload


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
    def __init__(self, runtime: AgentRuntime):
        self.runtime = runtime

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await self.runtime.close()
            await send({"type": "lifespan.shutdown.complete"})
            return

        headers = dict(scope.get("headers", []))
        scheme = "https" if scope.get("scheme") in {"https", "wss"} else "http"
        origin = headers.get(b"origin")
        host = headers.get(b"host", b"")
        local_host = host.partition(b":")[0] in {b"127.0.0.1", b"localhost"}
        same_origin = local_host and (origin is None or origin == scheme.encode() + b"://" + host)
        if scope["type"] == "websocket":
            await receive()
            await self.voice(scope["path"], same_origin, receive, send)
        elif not same_origin:
            await _reply(send, 403, {"error": "Use the app from its own browser origin."})
        else:
            await self.http(scope, receive, send)

    async def http(self, scope, receive, send) -> None:
        path, method = scope["path"], scope["method"]
        if method == "GET" and path in _ASSETS:
            name, mime = _ASSETS[path]
            await _respond(send, 200, (_WEB / name).read_bytes(), mime)
        elif method == "POST" and path == "/api/session":
            await _reply(send, 201, {"session": await self.runtime.create_session()})
        elif method == "POST" and path == "/api/chat":
            try:
                payload = await _body(receive)
                key, text = payload.get("session"), payload.get("text", "")
                if not isinstance(key, str) or key not in self.runtime.sessions:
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
        session = self.runtime.sessions.get(key) if path.startswith("/api/voice/") and same_origin else None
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
    arguments.add_argument("--port", default=8000, type=int)
    config = arguments.parse_args()
    chat = root_agent.model_copy(update={"model": os.getenv("AGROARTH_MODEL") or root_agent.model})
    run(AgroArthApp(AgentRuntime(chat_agent=chat)), host="127.0.0.1", port=config.port,
        ws_max_size=16384, access_log=False)


if __name__ == "__main__":
    main()
