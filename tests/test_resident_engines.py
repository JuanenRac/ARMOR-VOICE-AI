"""The resident form of the speech programs: started once, asked many times (ARMOR_VOICE_RESIDENT, off by default). The programs here are small stand-ins.

Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>. GPL-3.0-or-later.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from armor_voice_ai import turn
from armor_voice_ai.turn import CommandEngine, ResidentEngine, TurnError, engine_from_command, preload_engines

# A resident program: says it is ready, then answers each request with "<its process id>:<language>:<request>". Special requests make it misbehave.
STAND_IN = r'''
import os, sys, time
mode = sys.argv[1]
assert sys.argv[-1] == "--serve"
def write(status, payload=b""):
    sys.stdout.buffer.write(bytes([status]) + len(payload).to_bytes(4, "big") + payload)
    sys.stdout.buffer.flush()
if mode == "dies":
    sys.exit(2)
if mode == "wrong-hello":
    write(0, b"hello")
    time.sleep(60)
if mode == "slow-load":
    time.sleep(1.5)
if mode == "never-ready":
    time.sleep(60)
write(0)
while True:
    head = sys.stdin.buffer.read(4)
    if len(head) != 4:
        break
    data = sys.stdin.buffer.read(int.from_bytes(head, "big"))
    if data == b"hang":
        time.sleep(60)
    if data == b"crash":
        sys.exit(1)
    if data == b"refuse":
        write(1)
        continue
    if data == b"long":
        write(0, b"x" * 500)
        continue
    if data == b"huge":
        sys.stdout.buffer.write(b"\x00\xff\xff\xff\xff")
        sys.stdout.buffer.flush()
        continue
    if data == b"cut":
        sys.stdout.buffer.write(b"\x00\x00\x00\x00\x09abc")
        sys.stdout.buffer.flush()
        sys.exit(0)
    write(0, f"{os.getpid()}:{os.environ['ARMOR_VOICE_LANGUAGE']}:".encode() + data)
'''


class ResidentEngineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="armor-voice-resident-")
        self.addCleanup(folder.cleanup)
        self.program = Path(folder.name) / "program.py"
        self.program.write_text(STAND_IN, encoding="utf-8")

    def engine(self, mode: str = "ok", timeout_s: float = 20.0) -> ResidentEngine:
        engine = ResidentEngine([sys.executable, str(self.program), mode], timeout_s=timeout_s)
        self.addCleanup(engine.close)
        return engine

    @staticmethod
    def pid(answer: bytes) -> int:
        return int(answer.split(b":")[0])

    def refused(self, engine: ResidentEngine, data: bytes, limit: int = 100, language: str = "en", deadline: float | None = None) -> None:
        with self.assertRaises(TurnError) as raised:
            engine.run(data, language, limit, deadline)
        self.assertEqual((raised.exception.status, raised.exception.code), (502, "engine_failed"))

    def test_the_same_program_answers_every_turn_of_a_language(self):
        engine = self.engine()
        first, second = engine.run(b"one", "en", 100), engine.run(b"two", "en", 100)
        self.assertTrue(first.endswith(b":en:one") and second.endswith(b":en:two"))
        self.assertEqual(self.pid(first), self.pid(second))

    def test_each_language_has_its_program_and_the_one_used_longest_ago_is_stopped(self):
        engine = self.engine()
        english = self.pid(engine.run(b"a", "en", 100))
        spanish = self.pid(engine.run(b"a", "es", 100))
        self.assertNotEqual(english, spanish)
        self.assertEqual(self.pid(engine.run(b"a", "en", 100)), english)
        engine.run(b"a", "de", 100)   # the third: Spanish, not used for longest, goes
        self.assertEqual(self.pid(engine.run(b"a", "en", 100)), english)
        self.assertNotEqual(self.pid(engine.run(b"a", "es", 100)), spanish)

    def test_a_program_that_is_answering_is_not_stopped_to_make_room(self):
        engine = self.engine()
        engine.run(b"a", "en", 100)
        engine.run(b"a", "es", 100)
        busy = engine._programs[("en", "")]
        with busy.turn:
            engine.run(b"a", "de", 100)
            self.assertTrue(busy.usable())
            self.assertEqual(sorted(language for language, _grammar in engine._programs), ["de", "en"])

    def test_a_new_grammar_starts_a_new_program(self):
        engine = self.engine()
        plain = self.pid(engine.run(b"a", "en", 100))
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_GRAMMAR": "on"}):
            closed = self.pid(engine.run(b"a", "en", 100))
        self.assertNotEqual(plain, closed)

    def test_a_refusal_or_an_answer_that_is_too_long_fails_the_turn_and_keeps_the_program(self):
        engine = self.engine()
        first = self.pid(engine.run(b"a", "en", 100))
        self.refused(engine, b"refuse")
        self.refused(engine, b"long")
        self.assertEqual(self.pid(engine.run(b"a", "en", 100)), first)

    def test_a_program_that_hangs_crashes_or_writes_nonsense_is_stopped_and_started_again(self):
        engine = self.engine()
        for bad in (b"hang", b"crash", b"huge", b"cut"):
            first = self.pid(engine.run(b"a", "en", 100))
            held = engine._programs[("en", "")]
            self.refused(engine, bad, deadline=time.monotonic() + 1.5)
            self.assertFalse(held.usable(), bad)
            self.assertNotEqual(self.pid(engine.run(b"a", "en", 100)), first, bad)

    def test_a_turn_does_not_wait_past_its_time_for_a_program_that_is_busy(self):
        engine = self.engine()
        engine.run(b"a", "en", 100)
        program = engine._programs[("en", "")]
        with program.turn:
            self.refused(engine, b"a", deadline=time.monotonic() + 0.1)
        self.assertTrue(program.usable())

    def test_a_program_still_loading_is_left_to_finish(self):
        engine = self.engine("slow-load")
        self.refused(engine, b"a", deadline=time.monotonic())   # one second is the least a turn gives
        program = engine._programs[("en", "")]
        self.assertTrue(program.usable())
        self.assertTrue(engine.run(b"b", "en", 100).endswith(b":en:b"))
        self.assertIs(engine._programs[("en", "")], program)

    def test_a_program_that_never_says_it_is_ready_is_stopped_after_the_load_time(self):
        engine = self.engine("never-ready", timeout_s=0.2)
        with mock.patch.object(turn, "RESIDENT_LOAD_S", 0.0):
            self.refused(engine, b"a")
        self.assertFalse(engine._programs[("en", "")].usable())

    def test_a_program_that_ends_or_greets_wrongly_is_a_failed_engine(self):
        for mode in ("dies", "wrong-hello"):
            engine = self.engine(mode)
            self.refused(engine, b"a")
            self.refused(engine, b"a")

    def test_a_program_that_does_not_exist_is_a_failed_engine(self):
        engine = ResidentEngine(["no-such-speech-program-anywhere"])
        self.addCleanup(engine.close)
        self.refused(engine, b"a")

    def test_closing_stops_every_program(self):
        engine = self.engine()
        engine.run(b"a", "en", 100)
        program = engine._programs[("en", "")]
        engine.close()
        self.assertFalse(program.usable())
        self.assertEqual(engine._programs, {})
        program.stop()   # a second stop does nothing


class ResidentSettingTests(unittest.TestCase):
    def test_resident_only_when_the_setting_is_on(self):
        self.assertIsNone(engine_from_command(""))
        for value, kind in ((None, CommandEngine), ("off", CommandEngine), ("yes", CommandEngine), (" ON ", ResidentEngine)):
            with mock.patch.dict(os.environ, {} if value is None else {"ARMOR_VOICE_RESIDENT": value}):
                if value is None:
                    os.environ.pop("ARMOR_VOICE_RESIDENT", None)
                engine = engine_from_command("some-program --flag")
            self.assertIs(type(engine), kind, value)

    def test_the_languages_of_the_preload_list_are_started_and_a_failure_is_only_logged(self):
        engine = ResidentEngine(["no-such-speech-program-anywhere"])
        self.addCleanup(engine.close)
        with self.assertLogs("armor_voice_ai", "WARNING") as logs:
            preload_engines((engine, None), "es, xx,")
        self.assertEqual(len(logs.output), 1)
        self.assertIn("for es did not start", logs.output[0])
        working = ResidentEngine([sys.executable, "-c", "import sys, time; sys.stdout.buffer.write(bytes(5)); sys.stdout.buffer.flush(); time.sleep(60)"])
        self.addCleanup(working.close)
        preload_engines((working, CommandEngine("program")), "es,en")
        self.assertEqual([language for language, _grammar in working._programs], ["es", "en"])

    def test_the_check_of_the_engines_uses_the_resident_form(self):
        program = "import sys; w = sys.stdout.buffer; w.write(bytes(5)); w.flush(); n = int.from_bytes(sys.stdin.buffer.read(4), 'big'); sys.stdin.buffer.read(n); w.write(bytes([0, 0, 0, 0, 2]) + b'ok'); w.flush(); sys.stdin.buffer.read()"
        engine = ResidentEngine([sys.executable, "-c", program])
        self.addCleanup(engine.close)
        report = turn.check_engines(engine, None)
        self.assertEqual((report[0]["ok"], report[0]["text_chars"]), (True, 2))


if __name__ == "__main__":
    unittest.main()
