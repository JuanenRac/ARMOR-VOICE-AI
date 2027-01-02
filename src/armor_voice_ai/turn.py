"""One spoken turn: audio in, the answer (text and, when there is a speech engine, audio) out.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.

The panel of the house (ARMOR-NODE-HMI) sends what the microphones heard to `POST /v1/turn` and plays what comes back. This module is the middle of that: the speech engine turns the audio into
words (STT), the words are given to ARMOR-SERVER's own voice route - the one that decides, holds the two-turn confirmation and carries out what was accepted, in the audit trail -
and the answer is turned into audio (TTS) when an engine for it is configured.

Nothing here understands speech or says it by itself: the engines are programs the installation chooses (whisper.cpp or Vosk for hearing, Piper for speaking, anything that reads
standard input and writes standard output) and they are given in the environment, without a shell. Without an engine the turn says so (`stt_unavailable`) instead of inventing a transcript.

The panel has no keyboard, so the confirmation of "arm the system" is spoken: the service remembers the question it asked this client for half a minute and takes the next turn that
says yes (in the language of the panel) as the confirmation, and the next that says no as a refusal. Disarming is done from here, with the same spoken yes, only when the server's policy says so
(`"panel_disarm": "voice"`); otherwise it needs the PIN of a person on the screen, and a PIN is not said aloud.
"""

from __future__ import annotations

import atexit
import base64
import contextvars
import http.client
import ipaddress
import json
import logging
import os
import socket
import queue
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from shlex import split as shell_split

from .confirmation import ConfirmationSigner
from .intent import RISK, SILENCE, SPOKEN_CONFIRMED, allowed_from_panel, compact, normalize_text, parse_intent
from . import suggest as _suggest
from .silence_policy import (ASK_CHALLENGE, ASK_PIN, ASK_YES, CHALLENGE, CHALLENGE_VALIDITY_S, DOUBLE_TURN, DOUBLE_TURN_VALIDITY_S, LOCKED, NO_PIN_SET, OFF, PIN, PIN_VALIDITY_S, WRONG_CHALLENGE, WRONG_PIN,
                             ChallengeGuard, PinGuard, disarm_by_voice, mode_from_policy, spoken_digits,
                             spoken_number)

MAX_AUDIO_BYTES = 480_000          # fifteen seconds of 16 kHz, 16-bit mono
MAX_REPLY_AUDIO_BYTES = 190_000    # what the panel accepts to play: it takes at most 256 KB of answer in all, and the audio goes as base64 (4/3 of its size) inside a JSON
ENGINE_TIMEOUT_S = 25.0
PENDING_VALIDITY_S = 30.0
#: The panel gives up on a turn after twelve seconds. Past nine, once the words are known, the server is not asked: what the person was told (that it failed) and what the house did
#: must not be two things. And a question that took longer than the panel waits is not remembered, so nobody's next "yes" answers a question they never heard.
TURN_BUDGET_S = 9.0
PANEL_WAITS_S = 12.0
PANIC_CHECK_TIMEOUT_S = 3.0        # the check may not eat the budget of the turn
ANSWER_BY_S = PANEL_WAITS_S - 1.0  # a call to the server is not waited for past this point of the turn: there must be time left to tell the panel
MAX_HEARD_CHARS = 200              # what the server and the intent engine take
MAX_SPEAK_CHARS = 300              # the longest sentence `speak` says (an alarm is a few words)
MAX_GRAMMAR_PHRASES = 256          # the longest closed list a caller of `transcribe` may give
MAX_GRAMMAR_PHRASE_BYTES = 96
_ENGINE_ENVIRONMENT = ("PATH", "HOME", "USERPROFILE", "LANG", "LANGUAGE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "LD_LIBRARY_PATH", "PYTHONPATH")

_YES_RAW = {"en": ("yes", "yeah", "confirm", "do it"), "es": ("sí", "si", "confirmo", "adelante", "vale"), "de": ("ja", "bestätige", "mach das"), "fr": ("oui", "confirme", "vas-y"),
       "it": ("sì", "si", "conferma", "vai"), "ja": ("はい", "ええ", "確認"), "zh": ("是", "是的", "确认", "好"), "pt": ("sim", "confirmo", "confirma", "avança", "pode ser")}
_NO_RAW = {"en": ("no", "cancel", "stop"), "es": ("no", "cancela", "cancelar"), "de": ("nein", "abbrechen"), "fr": ("non", "annule"), "it": ("no", "annulla"), "ja": ("いいえ", "キャンセル"), "zh": ("不", "不要", "取消"), "pt": ("não", "nao", "cancela", "cancelar")}


def _normalised(table: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    # An entry that the normalisation empties would make any noise match it: it is left out.
    return {language: tuple(entry for entry in (normalize_text(word) for word in words) if entry) for language, words in table.items()}


YES = _normalised(_YES_RAW)
NO = _normalised(_NO_RAW)
#: What may follow a yes and leaves it a yes (besides another yes). "please" and "por favor" are gone already with the filler.
_POLITE_RAW = {"en": ("thanks", "thank you", "please"), "es": ("gracias", "por favor"), "de": ("danke", "bitte"), "fr": ("merci",), "it": ("grazie",), "ja": ("お願いします", "です", "どうぞ", "します"),
               "zh": ("的", "啊", "呀", "谢谢", "请"), "pt": ("obrigado", "obrigada", "por favor")}
POLITE = {language: tuple(normalize_text(word) or word for word in words) for language, words in _POLITE_RAW.items()}


def affirms(words: str, language: str) -> bool:
    """Whether what was heard (already normalised) is a yes and nothing else: it starts with a yes of the language and all the rest is more yeses or polite words. A phrase that only
    begins with a yes ("si alguien llama no abras", "yes no wait") confirms nothing."""
    yes = YES.get(language, ())
    tails = yes + POLITE.get(language, ())
    cjk = language in ("ja", "zh")
    if cjk:
        words = compact(words)
    rest = words
    allowed = yes
    while rest:
        for entry in sorted(allowed, key=len, reverse=True):
            if rest == entry or rest.startswith(entry if cjk else entry + " "):
                rest = rest[len(entry):].lstrip()
                break
        else:
            return False
        allowed = tails
    return bool(words)


def says(words: str, entries: tuple[str, ...], language: str) -> bool:
    """Whether what was heard (already normalised) is one of the entries, alone or followed by something polite ("yes please", "si por favor" - the filler is gone already, so "oui vas y")."""
    if language in ("ja", "zh"):
        words = compact(words)
    for entry in entries:
        if words == entry or words.startswith(entry + " ") or (language in ("ja", "zh") and words.startswith(entry)):
            return True
    return False


DISARM_REFUSED = {"en": "Disarming needs your PIN: do it on the screen.", "es": "Para desarmar hace falta tu PIN: hazlo en la pantalla.", "de": "Zum Entschärfen brauchst du deine PIN: mach es auf dem Bildschirm.",
                  "fr": "Pour désarmer il faut votre PIN : faites-le sur l'écran.", "it": "Per disarmare serve il tuo PIN: fallo sullo schermo.", "ja": "解除には PIN が必要です。画面で操作してください。", "zh": "撤防需要 PIN，请在屏幕上操作。", "pt": "Para desarmar é preciso o seu PIN: faça-o no ecrã."}
#: Said when an order was sent and no answer came in time: it may have been carried out, so neither "done" nor "failed" is true.
OUTCOME_UNKNOWN = {"en": "I do not know if it was done: look at the screen.", "es": "No sé si se ha hecho: mira la pantalla.", "de": "Ich weiß nicht, ob es ausgeführt wurde: sieh auf den Bildschirm.",
                   "fr": "Je ne sais pas si cela a été fait : regardez l'écran.", "it": "Non so se è stato fatto: guarda lo schermo.", "ja": "実行できたか分かりません。画面を確認してください。",
                   "zh": "不确定是否已执行，请查看屏幕。", "pt": "Não sei se foi feito: veja o ecrã."}
CANCELLED = {"en": "Cancelled.", "es": "Cancelado.", "de": "Abgebrochen.", "fr": "Annulé.", "it": "Annullato.", "ja": "キャンセルしました。", "zh": "已取消。", "pt": "Cancelado."}
NOTHING_HEARD = {"en": "I did not hear anything.", "es": "No he oído nada.", "de": "Ich habe nichts gehört.", "fr": "Je n'ai rien entendu.", "it": "Non ho sentito nulla.", "ja": "聞き取れませんでした。", "zh": "没有听到内容。", "pt": "Não ouvi nada."}


#: The question asked before arming or disarming. It names the action, because a recogniser can hear one for the other ("desactiva" as "activa"): the person must be able to say no.
ASK_CONFIRM = {
    "arm": {"en": "Arm the system? Say yes to confirm.", "es": "¿Armar el sistema? Di sí para confirmar.", "de": "System scharfschalten? Sag ja zum Bestätigen.", "fr": "Armer le système ? Dites oui pour confirmer.",
            "it": "Armare il sistema? Di' sì per confermare.", "ja": "警備を開始しますか？はい、と言ってください。", "zh": "要布防吗？请说是来确认。", "pt": "Armar o sistema? Diga sim para confirmar."},
    "disarm": {"en": "Disarm the system? Say yes to confirm.", "es": "¿Desarmar el sistema? Di sí para confirmar.", "de": "System entschärfen? Sag ja zum Bestätigen.", "fr": "Désarmer le système ? Dites oui pour confirmer.",
               "it": "Disarmare il sistema? Di' sì per confermare.", "ja": "警備を解除しますか？はい、と言ってください。", "zh": "要撤防吗？请说是来确认。", "pt": "Desarmar o sistema? Diga sim para confirmar."},
    "lights_on": {"en": "Turn the lights on? Say yes to confirm.", "es": "¿Encender las luces? Di sí para confirmar.", "de": "Licht einschalten? Sag ja zum Bestätigen.", "fr": "Allumer les lumières ? Dites oui pour confirmer.",
                  "it": "Accendere le luci? Di' sì per confermare.", "ja": "電気をつけますか？はい、と言ってください。", "zh": "要开灯吗？请说是来确认。", "pt": "Acender as luzes? Diga sim para confirmar."},
    "lights_off": {"en": "Turn the lights off? Say yes to confirm.", "es": "¿Apagar las luces? Di sí para confirmar.", "de": "Licht ausschalten? Sag ja zum Bestätigen.", "fr": "Éteindre les lumières ? Dites oui pour confirmer.",
                   "it": "Spegnere le luci? Di' sì per confermare.", "ja": "電気を消しますか？はい、と言ってください。", "zh": "要关灯吗？请说是来确认。", "pt": "Apagar as luzes? Diga sim para confirmar."},
}
#: The question asked before a silence when the server's policy asks for nothing of its own (policy off): the same spoken yes as the lights, once, inside half a minute.
ASK_SILENCE = {
    "en": "Silence the alarm? Say yes to confirm.", "es": "¿Silenciar la alarma? Di sí para confirmar.", "de": "Alarm stummschalten? Sag ja zum Bestätigen.",
    "fr": "Couper l'alarme ? Dites oui pour confirmer.", "it": "Silenziare l'allarme? Di' sì per confermare.", "ja": "警報を止めますか？はい、と言ってください。",
    "zh": "要消音警报吗？请说是来确认。", "pt": "Silenciar o alarme? Diga sim para confirmar.",
}
#: The phrase the recogniser wrote is read back before the question, so that the person hears what the house understood ("desactiva la alarma" heard as "activa la alarma") and can say no.
HEARD_BACK = {"en": "I heard: {heard}. ", "es": "He oído: {heard}. ", "de": "Ich habe gehört: {heard}. ", "fr": "J'ai entendu : {heard}. ", "it": "Ho sentito: {heard}. ", "ja": "聞こえた内容：{heard}。", "zh": "听到的是：{heard}。",
              "pt": "Ouvi: {heard}. "}
MAX_READ_BACK_CHARS = 80


def confirmation_question(intent: str, heard: str, language: str) -> str:
    """The question asked before an order that does something: the words that were heard, then the action named. One place, so no confirmation can leave the heard words out."""
    words = " ".join(heard.split())[:MAX_READ_BACK_CHARS]
    question = ASK_SILENCE[language] if intent == SILENCE else ASK_CONFIRM[intent][language]
    return HEARD_BACK[language].format(heard=words) + question


def confirm_actions_enabled() -> bool:
    """Whether the lights are confirmed with a spoken yes (ARMOR_VOICE_CONFIRM_ACTIONS, on unless it says `off`). Arming and disarming are always confirmed, whatever this says."""
    return os.environ.get("ARMOR_VOICE_CONFIRM_ACTIONS", "on").strip().lower() != "off"


def second_hearing_for_panic(language: str) -> bool:
    """Whether the audio is heard a second time, free of the closed grammar, for the panic check: only when the grammar is on for this language and ARMOR_VOICE_PANIC_FREE is not off."""
    from . import grammar as _grammar
    return _grammar.enabled() and language in _grammar.LANGUAGES and os.environ.get("ARMOR_VOICE_PANIC_FREE", "on").strip().lower() != "off"


class TurnError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


class CommandEngine:
    """A speech engine that is a program: the input goes to its standard input and the result comes from its standard output. No shell, a time limit and a size limit."""

    def __init__(self, command: str | list[str], timeout_s: float = ENGINE_TIMEOUT_S) -> None:
        self._argv = list(command) if isinstance(command, list) else shell_split(command)
        if not self._argv:
            raise ValueError("an engine needs a command")
        self._timeout = timeout_s

    @staticmethod
    def _environment(language: str, grammar: str | None = None) -> dict[str, str]:
        """What the engine is given to run with: the usual environment without any secret (the tokens of this service and of the server are not for a speech program), and the language."""
        # a short list of what a speech program needs, not a list of what to take away: a secret in a variable nobody thought of never reaches it
        kept = {key: value for key, value in os.environ.items() if key.upper() in _ENGINE_ENVIRONMENT or key.upper().startswith(("LC_", "ARMOR_VOICE_ENGINE_"))}
        kept["ARMOR_VOICE_LANGUAGE"] = language
        kept.pop("ARMOR_VOICE_ENGINE_GRAMMAR", None)   # never a list somebody left in the environment: it is the one written here, or none
        from . import grammar as _grammar   # here, not at the top: the grammar reads the answer words of this module
        if grammar is not None:   # the closed list of this one request (transcribe); empty means free hearing on purpose
            if grammar:
                kept["ARMOR_VOICE_ENGINE_GRAMMAR"] = grammar
        elif _grammar.enabled() and language in _grammar.LANGUAGES:
            kept["ARMOR_VOICE_ENGINE_GRAMMAR"] = _grammar.grammar_json(language)
        return kept

    def run(self, data: bytes, language: str, limit: int, deadline: float | None = None, grammar: str | None = None) -> bytes:
        timeout = self._timeout if deadline is None else max(1.0, min(self._timeout, deadline - time.monotonic()))
        try:
            done = subprocess.run(self._argv, input=data, capture_output=True, timeout=timeout, check=False, env=self._environment(language, grammar))
        except (OSError, subprocess.TimeoutExpired) as error:
            raise TurnError(502, "engine_failed") from error
        if done.returncode != 0 or len(done.stdout) > limit:
            raise TurnError(502, "engine_failed")
        return done.stdout


RESIDENT_MAX_PROGRAMS = 2           # per engine: one for each of the two languages used last; each one holds a model in memory
RESIDENT_LOAD_S = 120.0             # a program that has not said it is ready after this long is stopped
RESIDENT_MAX_FRAME = 4 * 1024 * 1024


def resident_enabled() -> bool:
    return os.environ.get("ARMOR_VOICE_RESIDENT", "off").strip().lower() == "on"


class _Resident:
    """One running speech program: it wrote a ready frame once its model was loaded and then answers one request at a time."""

    def __init__(self, argv: list[str], env: dict[str, str]) -> None:
        self.turn = threading.Lock()
        self.ready = False
        self.stopped = False
        self.started = time.monotonic()
        self._frames: queue.Queue[tuple[int, bytes] | None] = queue.Queue()
        try:
            self.process = subprocess.Popen([*argv, "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)   # noqa: S603 - the program of the installation, no shell
        except OSError as error:
            raise TurnError(502, "engine_failed") from error
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        try:
            while True:
                head = stream.read(5)
                size = int.from_bytes(head[1:5], "big")
                if len(head) != 5 or size > RESIDENT_MAX_FRAME:
                    break
                payload = stream.read(size)
                if len(payload) != size:
                    break
                self._frames.put((head[0], payload))
        except (OSError, ValueError):
            pass   # the pipe was closed under the reader: the same as the end of the program
        self._frames.put(None)

    def _send(self, data: bytes) -> None:
        stream = self.process.stdin
        assert stream is not None
        try:
            stream.write(len(data).to_bytes(4, "big") + data)
            stream.flush()
        except (OSError, ValueError):
            pass   # the program ended: the reader says so

    def usable(self) -> bool:
        return not self.stopped and self.process.poll() is None

    def stop(self) -> None:
        self.stopped = True
        self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def ask(self, data: bytes, limit: int, end: float) -> bytes:
        """The answer to one request, before `end`. A program that is still loading its model is left to finish; one that is late with an answer is stopped."""
        if not self.ready:
            try:
                first = self._frames.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                if time.monotonic() - self.started > RESIDENT_LOAD_S:
                    self.stop()
                raise TurnError(502, "engine_failed") from None
            if first != (0, b""):
                self.stop()
                raise TurnError(502, "engine_failed")
            self.ready = True
        # written from a thread of its own: a program that stopped reading must not hold the turn past its time
        threading.Thread(target=self._send, args=(data,), daemon=True).start()
        try:
            answer = self._frames.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            answer = None
        if answer is None:
            self.stop()
            raise TurnError(502, "engine_failed")
        if answer[0] != 0 or len(answer[1]) > limit:
            raise TurnError(502, "engine_failed")
        return answer[1]


class ResidentEngine(CommandEngine):
    """The same kind of program, started once with `--serve` and kept running, so that its model is loaded once and not at every turn (ARMOR_VOICE_RESIDENT=on, off by default).

    The form on its standard input and output: first the program writes a ready frame (status 0, length 0); each request is four bytes of length (big endian) and the data; each
    answer is a status byte (0 is success), four bytes of length and the result. One program for each language (and grammar) used, at most RESIDENT_MAX_PROGRAMS."""

    def __init__(self, command: str | list[str], timeout_s: float = ENGINE_TIMEOUT_S) -> None:
        super().__init__(command, timeout_s)
        self._lock = threading.Lock()
        self._programs: dict[tuple[str, str], _Resident] = {}   # the one used longest ago comes first
        atexit.register(self.close)

    def _program(self, language: str, grammar: str | None = None) -> _Resident:
        env = self._environment(language, grammar)
        key = (language, env.get("ARMOR_VOICE_ENGINE_GRAMMAR", ""))
        with self._lock:
            program = self._programs.pop(key, None)
            if program is None or not program.usable():
                if program is not None:
                    program.stop()
                program = _Resident(self._argv, env)
            self._programs[key] = program
            for old, other in list(self._programs.items()):
                if len(self._programs) <= RESIDENT_MAX_PROGRAMS:
                    break
                if other is not program and other.turn.acquire(blocking=False):   # one that is answering is left alone
                    del self._programs[old]
                    other.stop()
                    other.turn.release()
            return program

    def preload(self, language: str) -> None:
        """Starts the program of a language ahead of its first turn; its model loads while nobody waits."""
        self._program(language)

    def run(self, data: bytes, language: str, limit: int, deadline: float | None = None, grammar: str | None = None) -> bytes:
        now = time.monotonic()
        end = now + (self._timeout if deadline is None else max(1.0, min(self._timeout, deadline - now)))
        program = self._program(language, grammar)
        if not program.turn.acquire(timeout=max(0.0, end - time.monotonic())):
            raise TurnError(502, "engine_failed")
        try:
            return program.ask(data, limit, end)
        finally:
            program.turn.release()

    def close(self) -> None:
        with self._lock:
            programs, self._programs = list(self._programs.values()), {}
        for program in programs:
            program.stop()


def engine_from_command(command: str) -> CommandEngine | None:
    """The engine of a setting: resident when ARMOR_VOICE_RESIDENT=on, one process for each turn otherwise, none for an empty setting."""
    if not command:
        return None
    return ResidentEngine(command) if resident_enabled() else CommandEngine(command)


def preload_engines(engines: tuple[CommandEngine | None, ...], languages: str) -> None:
    """Loads the resident programs of the languages of ARMOR_VOICE_RESIDENT_PRELOAD (a comma-separated list) at start. A language that cannot start is told in the log, no more."""
    for language in (item.strip() for item in languages.split(",")):
        for engine in engines:
            if language in YES and isinstance(engine, ResidentEngine):
                try:
                    engine.preload(language)
                except TurnError:
                    LOG.warning("the resident speech program for %s did not start", language)


def closed_list(phrases: object) -> str:
    """The list of phrases of a request as the JSON a recogniser takes, or a refusal: free recognition is never used in its place."""
    def fits(item: object) -> bool:
        return isinstance(item, str) and item.isprintable() and 0 < len(item.encode("utf-8", "replace")) <= MAX_GRAMMAR_PHRASE_BYTES
    if not isinstance(phrases, list) or not 0 < len(phrases) <= MAX_GRAMMAR_PHRASES or not all(fits(item) for item in phrases):
        raise TurnError(422, "invalid_grammar")
    return json.dumps(phrases, ensure_ascii=False, separators=(",", ":"))


def wav_from_pcm(pcm: bytes, rate: int = 16_000) -> bytes:
    """A RIFF/WAVE header in front of 16-bit mono PCM, which is what the speech engines read."""
    size = len(pcm)
    header = (b"RIFF" + (36 + size).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
              + rate.to_bytes(4, "little") + (rate * 2).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little") + b"data" + size.to_bytes(4, "little"))
    return header + pcm


def pcm_from_wav(wav: bytes) -> bytes:
    """The samples of a WAVE file made by a text-to-speech engine (16-bit mono is what the panel plays): the data chunk, found by walking the chunks."""
    if len(wav) < 12 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise TurnError(502, "engine_failed")
    position = 12
    format_ok = False
    while position + 8 <= len(wav):
        name, size = wav[position:position + 4], int.from_bytes(wav[position + 4:position + 8], "little")
        if name == b"fmt " and size >= 16 and position + 8 + 16 <= len(wav):
            code, channels, rate, _bytes_s, _align, bits = (int.from_bytes(wav[position + 8 + a:position + 8 + b], "little") for a, b in ((0, 2), (2, 4), (4, 8), (8, 12), (12, 14), (14, 16)))
            format_ok = code == 1 and channels == 1 and rate == 16_000 and bits == 16   # the panel plays 16 kHz, 16-bit, mono: another rate would sound too fast or too slow
        if name == b"data":
            if not format_ok:
                raise TurnError(502, "engine_failed")
            # an engine that writes to a pipe cannot go back to say how long it is: 0 or 0xFFFFFFFF mean "to the end"
            end = len(wav) if size in (0, 0xFFFFFFFF) else position + 8 + size
            return wav[position + 8:end]
        position += 8 + size + (size & 1)
    raise TurnError(502, "engine_failed")


def check_engines(stt: CommandEngine | None, tts: CommandEngine | None, language: str = "en") -> list[dict[str, object]]:
    """Runs each configured speech engine once on a sample (a second of silence for hearing, the word "test" for speaking) and says whether it works, how long it took and
    what it gave back. Nothing is sent anywhere and nothing is kept; the command line of an engine is never part of the report."""
    report: list[dict[str, object]] = []
    for name, engine in (("stt", stt), ("tts", tts)):
        if engine is None:
            report.append({"engine": name, "configured": False})
            continue
        started = time.monotonic()
        try:
            if name == "stt":
                heard = engine.run(wav_from_pcm(bytes(32_000)), language, 4096).decode("utf-8", "replace").strip()
                detail: dict[str, object] = {"text_chars": len(heard)}
            else:
                wav = engine.run(b"test", language, MAX_AUDIO_BYTES * 4)
                pcm = pcm_from_wav(wav)
                detail = {"audio_seconds": round(len(pcm) / 32_000, 2), "fits_a_turn": len(pcm) <= MAX_REPLY_AUDIO_BYTES}
        except TurnError:
            report.append({"engine": name, "configured": True, "ok": False, "seconds": round(time.monotonic() - started, 2),
                           "problem": "the engine failed, timed out or gave an output that is not usable (for speaking: a 16 kHz, 16-bit, mono WAVE)"})
            continue
        report.append({"engine": name, "configured": True, "ok": True, "seconds": round(time.monotonic() - started, 2), **detail})
    return report


#: The wall panel whose turn is being handled (its node id, as the server sent it in `X-Armor-Panel`). Each request runs in its own thread, so the value never leaks to another panel.
CURRENT_PANEL: contextvars.ContextVar[str] = contextvars.ContextVar("armor_panel", default="")
PANEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


#: When (on `time.monotonic`) the turn being handled stops waiting for the server; None outside a turn.
TURN_ENDS: contextvars.ContextVar[float | None] = contextvars.ContextVar("armor_turn_ends", default=None)


def _time_left(limit: float) -> float:
    ends = TURN_ENDS.get()
    return limit if ends is None else max(0.1, min(limit, ends - time.monotonic()))


def _panel_header() -> dict[str, str]:
    panel = CURRENT_PANEL.get()
    return {"X-Armor-Panel": panel} if panel else {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The operator token goes to the address that was configured and nowhere else: a redirect is an answer, not a place to follow."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):   # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
LOG = logging.getLogger("armor_voice_ai")


def own_address(host: str) -> bool:
    """Whether `host` is an address of this machine (the installation may serve on its address in the house and not on the loopback): only an address of its own can be bound."""
    try:
        address = ipaddress.ip_address(host)
        if address.is_unspecified or address.is_multicast:
            return False
        with socket.socket(socket.AF_INET6 if address.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((host, 0))
    except (ValueError, OSError):
        return False
    return True


def plain_server_refusal(url: str) -> str | None:
    """None when the operator token may be sent to `url` (https, or plain http to this same machine), otherwise the reason."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    local = host == "localhost"
    if not local:
        try:
            local = ipaddress.ip_address(host).is_loopback or own_address(host)
        except ValueError:
            local = False
    if (parsed.scheme == "https" and host) or (parsed.scheme == "http" and local):
        return None
    return "ARMOR_VOICE_SERVER_URL must be https://..., or http:// to this same machine (127.0.0.1 or localhost): the operator token must not cross a network in clear"


def server_link_from_env(environ: dict[str, str] | None = None) -> ServerLink | None:
    """The link to ARMOR-SERVER from ARMOR_VOICE_SERVER_URL and ARMOR_VOICE_SERVER_TOKEN, or None when either is missing. A plain-http address to another machine is refused
    (the default) unless ARMOR_VOICE_ALLOW_PLAIN_SERVER=1; then it is accepted and a warning says the token travels in clear."""
    env = os.environ if environ is None else environ
    url, token = env.get("ARMOR_VOICE_SERVER_URL", ""), env.get("ARMOR_VOICE_SERVER_TOKEN", "")
    if not url or not token:
        return None
    problem = plain_server_refusal(url)
    if problem:
        if env.get("ARMOR_VOICE_ALLOW_PLAIN_SERVER", "0").strip() != "1":
            raise SystemExit(problem + " (ARMOR_VOICE_ALLOW_PLAIN_SERVER=1 accepts it)")
        LOG.warning("%s; accepted because ARMOR_VOICE_ALLOW_PLAIN_SERVER=1", problem)
    return ServerLink(url, token)


@dataclass
class ServerLink:
    """ARMOR-SERVER's route for written and spoken commands, with the operator token of the installation."""
    url: str
    token: str
    timeout_s: float = 8.0

    def command(self, text: str, language: str, confirmation: str | None) -> dict[str, object]:
        body: dict[str, object] = {"text": text, "language": language}
        if confirmation:
            body["confirmation"] = confirmation
        request = urllib.request.Request(self.url.rstrip("/") + "/api/v1/voice/command", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}", "X-Requested-With": "armor", **_panel_header()})
        try:
            with _OPENER.open(request, timeout=_time_left(self.timeout_s)) as reply:  # noqa: S310 - the address is the installation's own
                answer = json.loads(reply.read(65_536).decode("utf-8", "replace"))
        except urllib.error.HTTPError as error:
            error.close()
            raise TurnError(502, f"server_{error.code}") from error
        except (OSError, ValueError, http.client.HTTPException) as error:   # HTTPException: the answer was cut or was not HTTP
            if isinstance(error, TimeoutError):   # waiting for the answer, not for the connection (that one comes wrapped in URLError: nothing left)
                raise TurnError(504, "server_outcome_unknown") from error   # the order left; whether it was carried out is not known
            raise TurnError(502, "server_not_answering") from error
        if not isinstance(answer, dict):   # JSON that is not an object (a list from something in between) is no answer
            raise TurnError(502, "server_not_answering")
        return answer

    def panic_check(self, text: str, language: str) -> None:
        """Tells the server what was just transcribed, before it is interpreted, so that the server can look for a panic phrase. The answer is always the same and is not read: the gateway
        never learns whether the words matched, and the turn goes on exactly as it would have. A server that does not know the route, or does not answer, changes nothing."""
        request = urllib.request.Request(self.url.rstrip("/") + "/api/v1/voice/panic-check", data=json.dumps({"text": text, "language": language}).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}", "X-Requested-With": "armor", **_panel_header()})
        try:
            with _OPENER.open(request, timeout=_time_left(min(self.timeout_s, PANIC_CHECK_TIMEOUT_S))) as reply:  # noqa: S310 - the address is the installation's own
                reply.read(1024)
        except (OSError, ValueError, http.client.HTTPException):
            pass   # urllib.error.HTTPError is an OSError: a refusal or a missing route is not the person's problem


class TurnService:
    def __init__(self, stt: CommandEngine | None, tts: CommandEngine | None, server: ServerLink | Callable[[str, str, str | None], dict[str, object]] | None,
                 now: Callable[[], float] = time.time, pin_guard: PinGuard | None = None, challenge_guard: ChallengeGuard | None = None,
                 panic_check: Callable[[str, str], None] | None = None, signer: ConfirmationSigner | None = None) -> None:
        self._stt, self._tts, self._now = stt, tts, now
        self._signer = signer   # the signer of this service: with it a silence that the person proved on the panel (the PIN) is completed with a confirmation of its own
        self.pin_guard = pin_guard or PinGuard(None)
        self.challenge_guard = challenge_guard or ChallengeGuard()
        self._challenges: dict[str, str] = {}   # the number each panel was shown, kept only until it is answered or dropped
        # what a panel was asked before a "silence" is passed on: (the words of the command, the mode, until when)
        self._silence_wait: dict[str, tuple[str, str, float]] = {}
        self._ask = server.command if isinstance(server, ServerLink) else server
        #: asked with every transcript before it is interpreted; what it answers is never read (see ServerLink.panic_check)
        self._panic_check = panic_check if panic_check is not None else (server.panic_check if isinstance(server, ServerLink) else None)
        self._pending: dict[str, tuple[str, str, float]] = {}
        # an order that moves something in the house (the lights) and waits for a spoken yes before the server is asked: (the words of the order, until when)
        self._spoken_wait: dict[str, tuple[str, float]] = {}
        # the phrase of a query that was offered as "did you mean" (off unless ARMOR_VOICE_SUGGEST=on): (the phrase, until when); only queries are ever offered
        self._suggested: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    @property
    def can_hear(self) -> bool:
        return self._stt is not None and self._ask is not None

    @property
    def can_speak(self) -> bool:
        return self._tts is not None

    def speak(self, text: str, language: str) -> bytes:
        """The samples (16 kHz, 16-bit, mono PCM) of a sentence said out loud, for a panel that plays an alarm without having asked anything. Only the speech engine is used: nothing is
        understood, nothing is carried out and nothing is kept. Without an engine, or when it fails or makes more than a panel plays, it is an error (the caller keeps its own tone)."""
        if self._tts is None:
            raise TurnError(501, "tts_unavailable")
        if not text or len(text) > MAX_SPEAK_CHARS:
            raise TurnError(422, "invalid_text")
        audio = pcm_from_wav(self._tts.run(text.encode("utf-8"), language, MAX_REPLY_AUDIO_BYTES * 2))
        if not audio or len(audio) > MAX_REPLY_AUDIO_BYTES or len(audio) % 2:
            raise TurnError(502, "engine_failed")
        return audio

    def transcribe(self, pcm: bytes, language: str, phrases: object) -> str:
        """Only writes down what was said, out of the closed list the caller gives (and `[unk]`): nothing is understood, asked of the server, carried out or kept."""
        if self._stt is None:
            raise TurnError(501, "stt_unavailable")
        if not pcm or len(pcm) > MAX_AUDIO_BYTES or len(pcm) % 2:
            raise TurnError(413 if len(pcm) > MAX_AUDIO_BYTES else 400, "bad_audio")
        grammar = closed_list(phrases)
        heard = self._stt.run(wav_from_pcm(pcm), language, 4_096, deadline=time.monotonic() + TURN_BUDGET_S, grammar=grammar)
        return heard.decode("utf-8", "replace").strip()[:MAX_HEARD_CHARS]

    def handle(self, pcm: bytes, language: str, client: str, policy: object = None, panel: str = "") -> dict[str, object]:
        """One spoken turn. `panel` is the id of the wall panel that spoke (from `X-Armor-Panel`); it is handed back to the server on the command so that what the panel asked is written down as that panel."""
        token = CURRENT_PANEL.set(panel if PANEL_ID.fullmatch(panel or "") else "")
        ends = TURN_ENDS.set(None)
        try:
            return self._handle(pcm, language, client, policy)
        except TurnError as error:
            if error.code != "server_outcome_unknown":
                raise
            return self._answer("", OUTCOME_UNKNOWN.get(language, OUTCOME_UNKNOWN["en"]), language)
        finally:
            TURN_ENDS.reset(ends)
            CURRENT_PANEL.reset(token)

    def _order(self, text: str, language: str, confirmation: str | None) -> dict[str, object]:
        """Sends one order to the server, only while the turn still has time for it: past that nothing is asked, so what the panel says and what the house does stay one thing."""
        if self._ask is None:
            raise TurnError(501, "server_not_configured")
        ends = TURN_ENDS.get()
        if ends is not None and time.monotonic() > ends - (ANSWER_BY_S - TURN_BUDGET_S):
            raise TurnError(504, "turn_too_slow")
        return self._ask(text, language, confirmation)

    def _handle(self, pcm: bytes, language: str, client: str, policy: object = None) -> dict[str, object]:
        if self._stt is None:
            raise TurnError(501, "stt_unavailable")
        if self._ask is None:
            raise TurnError(501, "server_not_configured")
        if not pcm or len(pcm) > MAX_AUDIO_BYTES or len(pcm) % 2:
            raise TurnError(413 if len(pcm) > MAX_AUDIO_BYTES else 400, "bad_audio")
        started = time.monotonic()
        TURN_ENDS.set(started + ANSWER_BY_S)
        heard = self._stt.run(wav_from_pcm(pcm), language, 4_096, deadline=started + TURN_BUDGET_S).decode("utf-8", "replace").strip()
        if not heard:
            return self._answer("", NOTHING_HEARD[language], language)
        if len(heard) > MAX_HEARD_CHARS:      # noise transcribed at length is not a command: the server would refuse it as too long
            return self._answer(heard[:MAX_HEARD_CHARS], NOTHING_HEARD[language], language)
        if time.monotonic() - started > TURN_BUDGET_S:
            raise TurnError(504, "turn_too_slow")   # nothing was asked of the server, so nothing was done
        words = normalize_text(heard)
        # a spoken PIN that is being waited for never travels: digits alone are not shown to the panic check
        pin_digits = self._waits_for_pin(client) and bool(spoken_digits(words, language))
        if self._panic_check is not None and not pin_digits:
            try:
                self._panic_check(self._panic_words(pcm, heard, language, started), language)   # BEFORE the words are interpreted; nothing is learnt from it and nothing about the turn changes
            except Exception:  # noqa: BLE001 - whatever went wrong there must never take the turn with it
                pass
        mode = mode_from_policy(policy)
        voice_disarm = disarm_by_voice(policy)
        waiting = self._take_silence_wait(client)
        # one question at a time for each panel: a turn with words takes every question that was waiting, and whatever is not answered by this turn is gone
        offered = self._take_suggestion(client)
        held_order = self._take_spoken_wait(client)
        pending = self._take_pending(client)
        if waiting is not None:
            original, waiting_mode = waiting
            if says(words, NO.get(language, ()), language):
                self._forget_challenge(client)
                return self._answer("" if waiting_mode in (PIN, CHALLENGE) else heard, CANCELLED[language], language)
            if waiting_mode == DOUBLE_TURN and affirms(words, language):
                return self._finish(heard, self._ask_checked(original, language), language, client, started, original)
            if waiting_mode == PIN:
                digits = spoken_digits(words, language)
                if digits:   # a PIN attempt: never kept, never echoed back
                    verdict = self.pin_guard.check(digits)
                    if verdict == "ok":
                        return self._finish("", self._ask_checked(original, language), language, client, started, original)
                    return self._answer("", {"wrong": WRONG_PIN, "locked": LOCKED}.get(verdict, NO_PIN_SET)[language], language)
            if waiting_mode == CHALLENGE:
                expected = self._challenges.pop(client, "")
                digits = spoken_number(words, language)
                if digits and expected and len(digits) != 2:   # not a number of the screen: not counted as a try, and the same question goes on
                    with self._lock:
                        self._silence_wait[client] = (original, CHALLENGE, self._now() + CHALLENGE_VALIDITY_S)
                        self._challenges[client] = expected
                    return self._answer("", ASK_CHALLENGE[language], language, challenge=expected)
                if digits and expected:   # a try at the number: never echoed back
                    verdict = self.challenge_guard.check(expected, digits)
                    if verdict == "ok":
                        return self._finish("", self._ask_checked(original, language), language, client, started, original)
                    return self._answer("", (LOCKED if verdict == "locked" else WRONG_CHALLENGE)[language], language)
            # anything else is a new command: the question that was waiting is dropped
        self._forget_challenge(client)
        if mode != OFF and parse_intent(heard) == SILENCE:
            if mode == PIN:
                if not self.pin_guard.configured:
                    return self._answer(heard, NO_PIN_SET[language], language)
                if self.pin_guard.locked:
                    return self._answer(heard, LOCKED[language], language)
            if mode == CHALLENGE and self.challenge_guard.locked:
                return self._answer(heard, LOCKED[language], language)
            validity = {PIN: PIN_VALIDITY_S, CHALLENGE: CHALLENGE_VALIDITY_S}.get(mode, DOUBLE_TURN_VALIDITY_S)
            number = None
            with self._lock:
                self._silence_wait[client] = (heard, mode, self._now() + validity)
                if mode == CHALLENGE:
                    number = self._challenges[client] = self.challenge_guard.new_number()
            ask = {PIN: ASK_PIN, CHALLENGE: ASK_CHALLENGE}.get(mode, ASK_YES)
            return self._answer(heard, ask[language], language, challenge=number)
        spoken_intent = parse_intent(heard)
        if isinstance(spoken_intent, str) and spoken_intent in RISK and not allowed_from_panel(spoken_intent, voice_disarm):
            # the matrix says this is for the screen: the server is not asked at all (the check of _finish stays as the second barrier)
            return self._answer(heard, DISARM_REFUSED[language], language)
        if offered is not None:
            if says(words, NO.get(language, ()), language):
                return self._answer(heard, CANCELLED[language], language)
            if affirms(words, language):
                return self._finish(heard, self._order(offered, language, None), language, client, started, offered, voice_disarm)
            # anything else is a new command: the offer is dropped
        if held_order is not None:
            if says(words, NO.get(language, ()), language):
                return self._answer(heard, CANCELLED[language], language)
            if affirms(words, language):
                if parse_intent(held_order) == SILENCE:   # the spoken yes is the confirmation: a silence is not asked a second time
                    return self._finish(heard, self._ask_checked(held_order, language), language, client, started, held_order, voice_disarm)
                return self._finish(heard, self._order(held_order, language, None), language, client, started, held_order, voice_disarm)
            # anything else is a new command: the question that was waiting is dropped
        if pending is not None:
            original, token = pending
            if says(words, NO.get(language, ()), language):
                return self._answer(heard, CANCELLED[language], language)
            if affirms(words, language):
                return self._finish(heard, self._order(original, language, token), language, client, started, original, voice_disarm)
            # anything else is a new command: the question that was waiting is dropped
        reads_back = (spoken_intent in SPOKEN_CONFIRMED and confirm_actions_enabled() and language in ASK_CONFIRM.get(spoken_intent, {})) or (spoken_intent == SILENCE and mode == OFF and language in ASK_SILENCE)
        if isinstance(spoken_intent, str) and reads_back:
            # nothing is asked of the server yet: the words heard are read back with the action named, and only a spoken yes sends the order on
            if time.monotonic() - started <= PANEL_WAITS_S:   # a question the panel gave up on is not remembered, so nobody's next "yes" answers a question they never heard
                with self._lock:
                    self._spoken_wait[client] = (heard, self._now() + PENDING_VALIDITY_S)
            return self._answer(heard, confirmation_question(spoken_intent, heard, language), language)
        if spoken_intent is None and _suggest.enabled():
            near = _suggest.suggest(words, language, _suggest.min_ratio())
            if near is not None:
                with self._lock:
                    self._suggested[client] = (near, self._now() + _suggest.ttl_s())
                return self._answer(heard, _suggest.ASK[language].format(phrase=near), language)
        return self._finish(heard, self._order(heard, language, None), language, client, started, voice_disarm=voice_disarm)

    def _waits_for_pin(self, client: str) -> bool:
        with self._lock:
            held = self._silence_wait.get(client)
        return held is not None and held[1] == PIN and held[2] >= self._now()

    def _panic_words(self, pcm: bytes, heard: str, language: str, started: float) -> str:
        """The words the panic check gets. With the closed grammar on, the recogniser cannot write a secret phrase that is not in the list, so the audio is heard once more without it,
        only for this check (ARMOR_VOICE_PANIC_FREE=off turns the second hearing off). When it fails or there is no time, the first transcript goes, as before."""
        if not second_hearing_for_panic(language) or self._stt is None:
            return heard
        left = started + TURN_BUDGET_S - PANIC_CHECK_TIMEOUT_S - time.monotonic()
        if left < 1.0:
            return heard
        try:
            free = self._stt.run(wav_from_pcm(pcm), language, 4_096, deadline=time.monotonic() + left, grammar="")
        except TurnError:
            return heard
        return free.decode("utf-8", "replace").strip()[:MAX_HEARD_CHARS] or heard

    def _take_suggestion(self, client: str) -> str | None:
        with self._lock:
            held = self._suggested.pop(client, None)
            for key in [key for key, (_phrase, until) in self._suggested.items() if until < self._now()]:
                del self._suggested[key]
        if held is None or held[1] < self._now():
            return None
        return held[0]

    def _ask_checked(self, original: str, language: str) -> dict[str, object]:
        """Asks the server for a silence that the person has just proved here (a yes, the PIN or the number on the screen). A server that also asks for its own confirmation of a
        silence answers with the token of its own signer: it is echoed back at once, because the person's proof is what that confirmation is for. Without this the silence would stay
        waiting for a second yes that nobody was told to say. Only a silence is completed this way; any other intent keeps its own two turns."""
        ask = self._order
        answer = ask(original, language, None)
        token = answer.get("confirmation_token")
        if answer.get("intent") == SILENCE and not answer.get("accepted") and isinstance(token, str) and token:
            return ask(original, language, token)
        if answer.get("intent") == SILENCE and not answer.get("accepted") and self._signer is not None:
            # with the PIN as the policy the service asks for a PIN it was never given (the PIN is proved here and never travels): what the person proved is passed on as a confirmation
            # of the service's own signer, bound to the same subject the server gives the turn (the panel, or the operator token when no panel is behind it)
            panel = CURRENT_PANEL.get()
            return ask(original, language, self._signer.issue(SILENCE, f"panel:{panel}" if panel else "operator"))
        return answer

    def _finish(self, heard: str, answer: dict[str, object], language: str, client: str, started: float | None = None, original: str | None = None,
                voice_disarm: bool = False) -> dict[str, object]:
        """`heard` is what the person just said (a yes, or nothing for a PIN); `original` is the order that was waiting for that proof. When the answer asks for one more confirmation it
        is the ORDER that is kept for it, never the proof: keeping the yes would send "yes" to the server as if it were the command."""
        intent = answer.get("intent")
        if isinstance(intent, str) and intent in RISK and not allowed_from_panel(intent, voice_disarm):   # the matrix of intent.py and the server's policy
            return self._answer(heard, DISARM_REFUSED[language], language)
        token = answer.get("confirmation_token")
        reply = str(answer.get("speech") or "")
        if isinstance(token, str) and token and (started is None or time.monotonic() - started <= PANEL_WAITS_S):
            with self._lock:
                self._pending[client] = (heard if original is None else original, token, self._now() + PENDING_VALIDITY_S)
            if isinstance(intent, str) and intent in ASK_CONFIRM and language in ASK_CONFIRM[intent]:
                reply = confirmation_question(intent, heard if original is None else original, language)
        return self._answer(heard, reply, language)

    def _take_silence_wait(self, client: str) -> tuple[str, str] | None:
        with self._lock:
            held = self._silence_wait.pop(client, None)
            for key in [key for key, (_text, _mode, until) in self._silence_wait.items() if until < self._now()]:
                del self._silence_wait[key]
        if held is None or held[2] < self._now():
            return None
        return held[0], held[1]

    def _take_spoken_wait(self, client: str) -> str | None:
        with self._lock:
            held = self._spoken_wait.pop(client, None)
            for key in [key for key, (_text, until) in self._spoken_wait.items() if until < self._now()]:
                del self._spoken_wait[key]
        if held is None or held[1] < self._now():
            return None
        return held[0]

    def _take_pending(self, client: str) -> tuple[str, str] | None:
        with self._lock:
            held = self._pending.pop(client, None)
            for key in [key for key, (_text, _token, until) in self._pending.items() if until < self._now()]:
                del self._pending[key]
        if held is None or held[2] < self._now():
            return None
        return held[0], held[1]

    def _forget_challenge(self, client: str) -> None:
        with self._lock:
            self._challenges.pop(client, None)

    def _answer(self, heard: str, reply: str, language: str, challenge: str | None = None) -> dict[str, object]:
        result: dict[str, object] = {"heard": heard, "reply": reply}
        if challenge is not None:
            result["challenge"] = challenge   # for the screen of the panel only: it is not in `reply`, so it is not said aloud
        if self._tts is not None and reply:
            try:
                audio = pcm_from_wav(self._tts.run(reply.encode("utf-8"), language, MAX_REPLY_AUDIO_BYTES * 2))
                if len(audio) <= MAX_REPLY_AUDIO_BYTES:
                    result["audio"] = base64.b64encode(audio).decode("ascii")
                else:
                    result["audio_omitted"] = True   # longer than the panel plays: the words still go, and it is said that the voice does not
            except TurnError:
                pass   # the words still go; a speech engine that failed does not take the answer with it
        return result
