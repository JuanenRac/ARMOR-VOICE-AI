"""The voice gateway as a small local HTTP service.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.

The same closed gateway as the JSON-lines one (gateway.py): a request is `{"text", "language"?, "confirmation"?}` and the answer says what was understood, whether it needs
a confirmation (a signed token to echo back) and what to say. This only decides - it understands a phrase and holds the two-turn confirmation of the sensitive ones; it
never arms anything itself: whoever calls it (ARMOR-SERVER) carries out what was accepted, with the session of the person who spoke.

It listens on the loopback address only (so nothing on the network can reach it), wants a token in `X-Armor-Voice-Token`, takes at most 2 KB, and answers JSON. A request that
is not valid is refused, never guessed at.

    python -m armor_voice_ai.service --port 18090 --token-file /opt/armor/etc/armor.voice.env
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .confirmation import ConfirmationSigner
from .grammar import enabled as grammar_enabled
from .gateway import MAX_LINE_BYTES, SPEECH_BY_LANGUAGE, handle_request
from .intent import parse_intent
from .silence_policy import PinGuard, policy_from_header
from .wakeword import MAX_CHUNK_BYTES, OpenWakeWordDetector, WakeError, WakeService, generic_models_on, load_words
from .turn import MAX_AUDIO_BYTES, MAX_SPEAK_CHARS, TurnError, TurnService, check_engines, engine_from_command, preload_engines, server_link_from_env

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def make_server(host: str, port: int, token: str, signer: ConfirmationSigner, audit: Path | None = None, turns: TurnService | None = None,
                pin_guard: PinGuard | None = None, wake: WakeService | None = None) -> ThreadingHTTPServer:
    """A server that answers `POST /v1/command`, `POST /v1/turn` (audio, when a speech engine is configured) and `GET /healthz`; call serve_forever() on it."""
    if len(token) < 16:
        raise ValueError("the token must be at least 16 characters")

    turn_slots = threading.BoundedSemaphore(2)
    counts = {"turns": 0, "understood": 0, "not_understood": 0, "failed": 0, "answer_seconds": 0.0}   # numbers only: never a word or a sound
    counting = threading.Lock()

    def count(result: dict[str, object] | None, seconds: float) -> None:
        heard = str(result.get("heard") or "") if result is not None else ""
        with counting:
            counts["turns"] += 1
            counts["answer_seconds"] = round(counts["answer_seconds"] + seconds, 3)
            if result is None:
                counts["failed"] += 1
            elif heard:
                counts["understood" if parse_intent(heard) is not None else "not_understood"] += 1

    class Handler(BaseHTTPRequestHandler):
        server_version = "armor-voice"
        protocol_version = "HTTP/1.1"
        timeout = 15   # a client that promises a body and does not send it, or keeps a connection idle, does not hold a thread for ever

        def log_message(self, format: str, *args: object) -> None:   # noqa: A002 - the name is the one of the base class
            return   # what was said is never written to a log

        _body_read = False

        def _body(self, length: int) -> bytes:
            self._body_read = True
            return self.rfile.read(length)

        def _send(self, status: int, payload: dict[str, object]) -> None:
            # the connection is kept open between requests: a body nobody read would be taken for the next request, so it is thrown away and the connection closed
            if self.command == "POST" and not self._body_read:
                try:
                    unread = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    unread = 0
                if unread != 0 or self.headers.get("Transfer-Encoding"):
                    self._refuse_unread(unread)
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")   # the caller must not send the next request down this one
            self.end_headers()
            self.wfile.write(data)

        def _refuse_unread(self, length: int) -> None:
            """A refused body is read and thrown away (up to a limit) before the answer: closing a connection with the body still unread resets it, and the client would see a broken
            connection instead of the 413 that says why."""
            self.close_connection = True
            if self._body_read:
                return
            self._body_read = True
            remaining = min(length, 2_000_000) if length > 0 else 0
            try:
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except OSError:
                pass

        def _authorized(self) -> bool:
            sent = self.headers.get("X-Armor-Voice-Token", "")
            return hmac.compare_digest(sent.encode("utf-8"), token.encode("utf-8"))

        def do_GET(self) -> None:   # noqa: N802
            if self.path == "/healthz":
                # "ok" is that the process answers; "ready" says whether a spoken turn can work with what is configured
                can_hear, can_speak = turns is not None and turns.can_hear, turns is not None and turns.can_speak
                return self._send(200, {"ok": True, "service": "armor-voice", "ready": can_hear, "can_hear": can_hear, "can_speak": can_speak, "wake": wake is not None})
            if self.path == "/v1/metrics":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                with counting:
                    return self._send(200, dict(counts))
            self._send(404, {"error": "not found"})

        def _policy_header(self) -> dict[str, str] | None:
            """The policy the server sent with the turn (`X-Armor-Policy`, a JSON object). No header is no policy; an unreadable one is the strictest silence mode and keeps disarming on the screen."""
            return policy_from_header(self.headers.get("X-Armor-Policy"))

        def _turn(self) -> None:
            """Audio in (16 kHz mono 16-bit PCM), the answer out: what was heard, what to say and, with a speech engine, the audio of it."""
            language = self.headers.get("X-Armor-Language", "en")
            if language not in SPEECH_BY_LANGUAGE:
                return self._send(422, {"error": "invalid language"})
            if turns is None:
                return self._send(501, {"error": "stt_unavailable"})
            if not self.headers.get("Content-Type", "").lower().startswith("audio/l16"):
                return self._send(415, {"error": "audio/L16;rate=16000 is expected"})
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_AUDIO_BYTES:
                self._refuse_unread(length)
                return self._send(413 if length > MAX_AUDIO_BYTES else 411, {"error": "bad audio length"})
            pcm = self._body(length)
            if not turn_slots.acquire(blocking=False):   # each turn starts a speech program: only a couple at a time
                return self._send(503, {"error": "busy"})
            began = time.monotonic()
            try:
                policy = self._policy_header()
                result = turns.handle(pcm, language, self.headers.get("X-Armor-Client", "")[:64] or self.client_address[0], policy, self.headers.get("X-Armor-Panel", "")[:64])
                count(result, time.monotonic() - began)
                self._send(200, result)
            except TurnError as error:
                count(None, time.monotonic() - began)
                self._send(error.status, {"error": error.code})
            finally:
                turn_slots.release()

        def _transcribe(self) -> None:
            """Audio in with a closed list of phrases (`X-Armor-Grammar`: base64 of a JSON array), `{"heard"}` out. Nothing is understood or carried out."""
            language = self.headers.get("X-Armor-Language", "en")
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_AUDIO_BYTES:
                self._refuse_unread(length)
                return self._send(413 if length > MAX_AUDIO_BYTES else 411, {"error": "bad audio length"})
            pcm = self._body(length)
            if language not in SPEECH_BY_LANGUAGE:
                return self._send(422, {"error": "invalid language"})
            if turns is None:
                return self._send(501, {"error": "stt_unavailable"})
            if not self.headers.get("Content-Type", "").lower().startswith("audio/l16"):
                return self._send(415, {"error": "audio/L16;rate=16000 is expected"})
            try:
                phrases = json.loads(base64.b64decode(self.headers.get("X-Armor-Grammar", ""), validate=True).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._send(422, {"error": "invalid_grammar"})
            if not turn_slots.acquire(blocking=False):
                return self._send(503, {"error": "busy"})
            try:
                self._send(200, {"heard": turns.transcribe(pcm, language, phrases)})
            except TurnError as error:
                self._send(error.status, {"error": error.code})
            finally:
                turn_slots.release()

        def _speak(self) -> None:
            """A sentence in, its audio out: `{"text", "language"}` gives `{"audio": "<base64 of 16 kHz 16-bit mono PCM>"}`. The speech engine says it and nothing else happens."""
            if turns is None or not turns.can_speak:
                return self._send(501, {"error": "tts_unavailable"})
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_SPEAK_CHARS * 4 + 200:
                self._refuse_unread(length)
                return self._send(413 if length > 0 else 411, {"error": "bad length"})
            try:
                request = json.loads(self._body(length).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self._send(400, {"error": "invalid json"})
            if not isinstance(request, dict) or set(request) != {"text", "language"} or not isinstance(request["text"], str) or request["language"] not in SPEECH_BY_LANGUAGE:
                return self._send(422, {"error": "invalid request shape"})
            if not turn_slots.acquire(blocking=False):   # each sentence starts a speech program: only a couple at a time
                return self._send(503, {"error": "busy"})
            try:
                self._send(200, {"audio": base64.b64encode(turns.speak(request["text"], request["language"])).decode("ascii")})
            except TurnError as error:
                self._send(error.status, {"error": error.code})
            finally:
                turn_slots.release()

        def _wake(self) -> None:
            """A chunk of audio (16 kHz mono 16-bit PCM, at most two seconds) in; whether the wake word ended in it out. Off unless the service was started with ARMOR_WAKE_WORD=on."""
            if wake is None:
                return self._send(403, {"error": "wake_disabled"})
            language = self.headers.get("X-Armor-Language", "en")
            if language not in SPEECH_BY_LANGUAGE:
                return self._send(422, {"error": "invalid language"})
            if not self.headers.get("Content-Type", "").lower().startswith("audio/l16"):
                return self._send(415, {"error": "audio/L16;rate=16000 is expected"})
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_CHUNK_BYTES:
                self._refuse_unread(length)
                return self._send(413 if length > MAX_CHUNK_BYTES else 411, {"error": "bad audio length"})
            pcm = self._body(length)
            try:
                self._send(200, wake.process(pcm, language, self.headers.get("X-Armor-Client", "")[:64] or self.client_address[0]))
            except WakeError as error:
                self._send(error.status, {"error": error.code})

        def do_POST(self) -> None:   # noqa: N802
            self._body_read = False
            if self.path == "/v1/wake":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._wake()
            if self.path == "/v1/transcribe":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._transcribe()
            if self.path == "/v1/speak":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._speak()
            if self.path == "/v1/turn":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._turn()
            if self.path != "/v1/command":
                return self._send(404, {"error": "not found"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_LINE_BYTES:
                self._refuse_unread(length)
                return self._send(413 if length > MAX_LINE_BYTES else 411, {"accepted": False, "error": "line too long" if length > MAX_LINE_BYTES else "length required"})
            raw = self._body(length)
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self._send(400, {"accepted": False, "error": "invalid json"})
            self._send(200, handle_request(request, signer, audit, pin_guard))

    return ThreadingHTTPServer((host, port), Handler)


def _read_token(args: argparse.Namespace) -> str:
    if args.token_file:
        try:
            text = Path(args.token_file).read_text(encoding="utf-8-sig")   # an editor on Windows may add a byte-order mark
        except (OSError, UnicodeDecodeError) as error:
            raise SystemExit(f"{args.token_file} cannot be read as UTF-8 text ({type(error).__name__})") from None
        for line in text.splitlines():
            if line.startswith("ARMOR_VOICE_TOKEN="):
                return line.split("=", 1)[1].strip()
        raise SystemExit(f"{args.token_file} has no ARMOR_VOICE_TOKEN= line")
    return os.environ.get("ARMOR_VOICE_TOKEN", "")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="A.R.M.O.R. voice gateway as a local HTTP service")
    parser.add_argument("--host", default="127.0.0.1", help="the address to listen on (loopback only unless --allow-remote)")
    parser.add_argument("--port", type=int, default=18090)
    parser.add_argument("--token-file", type=Path, help="a file with a line ARMOR_VOICE_TOKEN=...; else the environment variable of the same name")
    parser.add_argument("--audit-file", type=Path, help="append one line per decision (no audio, no raw text)")
    parser.add_argument("--check-engines", action="store_true", help="run the speech engines once on a sample, print whether they work and how long they take, and stop (no token needed)")
    parser.add_argument("--allow-remote", action="store_true", help="listen on a non-loopback address (not recommended)")
    args = parser.parse_args(argv)
    if args.host not in LOOPBACK and not args.allow_remote:
        raise SystemExit("refusing to listen on a non-loopback address without --allow-remote")
    if args.check_engines:
        stt_command, tts_command = os.environ.get("ARMOR_VOICE_STT_COMMAND", "").strip(), os.environ.get("ARMOR_VOICE_TTS_COMMAND", "").strip()
        report = check_engines(engine_from_command(stt_command), engine_from_command(tts_command))
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if any(item.get("configured") for item in report) and all(item.get("ok", True) for item in report) else 1)
    token = _read_token(args)
    if len(token) < 16:
        raise SystemExit("a token of at least 16 characters is needed (ARMOR_VOICE_TOKEN)")
    stt = os.environ.get("ARMOR_VOICE_STT_COMMAND", "").strip()
    tts = os.environ.get("ARMOR_VOICE_TTS_COMMAND", "").strip()
    link = server_link_from_env()
    if grammar_enabled():
        free = os.environ.get("ARMOR_VOICE_PANIC_FREE", "on").strip().lower() != "off"
        print("armor-voice: ARMOR_VOICE_GRAMMAR=on; " + ("each turn is heard a second time without the list, for the panic phrase" if free else
              "with ARMOR_VOICE_PANIC_FREE=off a spoken panic phrase is NOT heard"), file=sys.stderr, flush=True)
    try:
        guard = PinGuard(os.environ.get("ARMOR_VOICE_SILENCE_PIN") or None)
    except ValueError as error:
        raise SystemExit(f"ARMOR_VOICE_SILENCE_PIN is not valid: {error}") from None   # the value itself is never printed
    signer = ConfirmationSigner()
    engines = engine_from_command(stt), engine_from_command(tts)
    preload_engines(engines, os.environ.get("ARMOR_VOICE_RESIDENT_PRELOAD", ""))
    turns = TurnService(*engines, link, pin_guard=guard, signer=signer)
    wake = None
    if os.environ.get("ARMOR_WAKE_WORD", "").strip().lower() == "on":
        try:
            folder = os.environ.get("ARMOR_WAKE_MODELS", "").strip()
            config_file = os.environ.get("ARMOR_WAKE_CONFIG", "").strip()
            wake = WakeService(OpenWakeWordDetector(Path(folder) if folder else None), load_words(Path(config_file) if config_file else None, generic_models_on(os.environ.get("ARMOR_WAKE_GENERIC"))))
        except (WakeError, ValueError, OSError) as error:
            raise SystemExit(f"ARMOR_WAKE_WORD=on but the wake word cannot start: {error}") from None
    server = make_server(args.host, args.port, token, signer, args.audit_file, turns, guard, wake)
    print(f"armor-voice listening on {args.host}:{server.server_address[1]}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
