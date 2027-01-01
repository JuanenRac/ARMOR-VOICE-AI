# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""What goes wrong around a spoken turn: a slow server, a number said as a number, the panic phrase with a closed grammar, two panels, refused bodies and questions left behind."""
from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from armor_voice_ai import turn as turn_module  # noqa: E402
from armor_voice_ai import wakeword  # noqa: E402
from armor_voice_ai.confirmation import ConfirmationSigner  # noqa: E402
from armor_voice_ai.intent import normalize_text, parse_intent  # noqa: E402
from armor_voice_ai.service import make_server  # noqa: E402
from armor_voice_ai.silence_policy import spoken_number  # noqa: E402
from armor_voice_ai.turn import OUTCOME_UNKNOWN, ServerLink, TurnError, TurnService  # noqa: E402

PCM = bytes(3200)


class Heard:
    def __init__(self, *lines):
        self.lines, self.grammars = list(lines), []

    def run(self, data, language, limit, deadline=None, grammar=None):
        self.grammars.append(grammar)
        return self.lines.pop(0).encode("utf-8")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class SlowTurnTests(unittest.TestCase):
    def test_an_order_is_not_sent_once_the_time_of_the_turn_is_spent(self):
        clock, sent = Clock(), []

        def panic(text, language):
            clock.now += 3.0

        class Slow(Heard):
            def run(self, *args, **kwargs):
                clock.now += 8.9
                return super().run(*args, **kwargs)

        service = TurnService(Slow("what is the status"), None, lambda *a: sent.append(a) or {"speech": "ok"}, panic_check=panic)
        with mock.patch.object(turn_module.time, "monotonic", clock):
            with self.assertRaises(TurnError) as caught:
                service.handle(PCM, "en", "panel")
        self.assertEqual((caught.exception.code, sent), ("turn_too_slow", []))

    def test_an_order_sent_with_no_answer_in_time_is_not_called_failed(self):
        def server(text, language, confirmation):
            raise TurnError(504, "server_outcome_unknown")

        result = TurnService(Heard("what is the status"), None, server).handle(PCM, "en", "panel")
        self.assertEqual(result["reply"], OUTCOME_UNKNOWN["en"])

    def test_a_read_that_times_out_is_an_unknown_outcome(self):
        link = ServerLink("http://127.0.0.1:1", "t" * 24)
        with mock.patch.object(turn_module._OPENER, "open", side_effect=TimeoutError()):
            with self.assertRaises(TurnError) as caught:
                link.command("status", "en", None)
        self.assertEqual(caught.exception.code, "server_outcome_unknown")

    def test_an_answer_that_is_not_an_object_is_no_answer(self):
        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit):
                return b"[1, 2]"

        with mock.patch.object(turn_module._OPENER, "open", return_value=Reply()):
            with self.assertRaises(TurnError) as caught:
                ServerLink("http://127.0.0.1:1", "t" * 24).command("status", "en", None)
        self.assertEqual(caught.exception.code, "server_not_answering")


class NumberTests(unittest.TestCase):
    def test_the_number_is_understood_as_it_is_read(self):
        for language, said, expected in (("es", "cuarenta y dos", "42"), ("es", "veintitrés", "23"), ("en", "forty-two", "42"), ("en", "four two", "42"),
                                         ("fr", "quatre vingt dix", "90"), ("fr", "soixante et onze", "71"), ("de", "zweiundvierzig", "42"), ("it", "ventotto", "28"),
                                         ("pt", "quarenta e dois", "42"), ("ja", "四十二", "42"), ("ja", "よんじゅうに", "42"), ("zh", "十五", "15"), ("zh", "四 十", "40")):
            with self.subTest(language=language, said=said):
                self.assertEqual(spoken_number(normalize_text(said), language), expected)

    def test_something_that_is_not_two_digits_is_not_a_try(self):
        service = TurnService(Heard("silence the alarm", "one", "forty two"), None, lambda *a: {"speech": "done"})
        service.challenge_guard._draw = lambda: 42
        policy = {"silence_confirmation": "challenge"}
        self.assertEqual(service.handle(PCM, "en", "panel", policy)["challenge"], "42")
        again = service.handle(PCM, "en", "panel", policy)
        self.assertEqual(again["challenge"], "42")
        self.assertEqual(service.handle(PCM, "en", "panel", policy)["reply"], "done")


class PanicTests(unittest.TestCase):
    def test_with_a_closed_grammar_the_panic_check_gets_a_free_hearing(self):
        engine, checked = Heard("status", "pineapple on the roof"), []
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_GRAMMAR": "on"}):
            TurnService(engine, None, lambda *a: {"speech": "ok"}, panic_check=lambda text, language: checked.append(text)).handle(PCM, "en", "panel")
        self.assertEqual((checked, engine.grammars), (["pineapple on the roof"], [None, ""]))

    def test_a_spoken_pin_is_not_shown_to_the_panic_check(self):
        checked = []
        service = TurnService(Heard("silence the alarm", "one two three four"), None, lambda *a: {"speech": "ok"}, panic_check=lambda text, language: checked.append(text))
        service.pin_guard._pin = "1234"
        for _ in range(2):
            service.handle(PCM, "en", "panel", {"silence_confirmation": "pin"})
        self.assertEqual(checked, ["silence the alarm"])


class OneQuestionTests(unittest.TestCase):
    def test_a_new_order_drops_the_question_about_the_lights(self):
        sent = []
        service = TurnService(Heard("turn on the lights", "silence the alarm", "no", "yes"), None, lambda text, *a: sent.append(text) or {"speech": "ok"})
        for _ in range(4):
            service.handle(PCM, "en", "panel", {"silence_confirmation": "double_turn"})
        self.assertNotIn("turn on the lights", sent)


class LongAnswerTests(unittest.TestCase):
    def test_a_voice_too_long_to_play_is_said_to_be_left_out(self):
        class Speaker:
            def run(self, data, language, limit, deadline=None, grammar=None):
                return turn_module.wav_from_pcm(bytes(turn_module.MAX_REPLY_AUDIO_BYTES + 2))

        result = TurnService(Heard("what is the status"), Speaker(), lambda *a: {"speech": "ok"}).handle(PCM, "en", "panel")
        self.assertTrue(result.get("audio_omitted"))
        self.assertNotIn("audio", result)


class PhraseTests(unittest.TestCase):
    def test_the_everyday_forms_are_understood(self):
        for said, intent in (("alarm unscharf schalten", "disarm"), ("unscharf schalten", "disarm"), ("arme le système", "arm"), ("désarme l'alarme", "disarm"),
                             ("désactive l'alarme", "disarm"), ("disinserisci l'allarme", "disarm"), ("inserisci l'allarme", "arm"), ("silencia", "silence")):
            with self.subTest(said=said):
                self.assertEqual(parse_intent(said), intent)


class TwoPanelTests(unittest.TestCase):
    def test_each_panel_has_its_own_detector(self):
        made = []

        class Model:
            def __init__(self, **kwargs):
                self.heard = 0
                made.append(self)

            def predict(self, samples):
                self.heard += 1
                return {"word": 0.0}

        detector = object.__new__(wakeword.OpenWakeWordDetector)
        detector._numpy = mock.Mock()
        detector._Model, detector._folder, detector._lock = Model, None, threading.Lock()
        detector._models, detector._heard_at = {}, {}
        service = wakeword.WakeService(detector, wakeword.parse_words(json.dumps({"en": {"phrase": "hey armor", "model": str(Path(__file__)), "threshold": 0.6}})))
        frame = bytes(wakeword.FRAME_BYTES)
        for panel in ("hall", "kitchen", "hall"):
            service.process(frame, "en", panel)
        self.assertEqual([model.heard for model in made], [2, 1])


class RefusedBodyTests(unittest.TestCase):
    def setUp(self):
        self.server = make_server("127.0.0.1", 0, "k" * 32, ConfirmationSigner())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_a_refused_request_does_not_spoil_the_next_one(self):
        for path, headers in (("/v1/turn", {"X-Armor-Voice-Token": "k" * 32, "Content-Type": "audio/l16"}), ("/v1/turn", {}), ("/v1/nothing", {}), ("/v1/wake", {"X-Armor-Voice-Token": "k" * 32})):
            with self.subTest(path=path, headers=headers):
                connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
                connection.request("POST", path, body=b"A" * 300, headers=headers)
                connection.getresponse().read()
                connection.request("GET", "/healthz")
                self.assertEqual(connection.getresponse().status, 200)
                connection.close()

    def test_metrics_need_the_token_and_count_nothing_but_numbers(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        connection.request("GET", "/v1/metrics")
        answer = connection.getresponse()
        answer.read()
        self.assertEqual(answer.status, 401)
        connection.request("GET", "/v1/metrics", headers={"X-Armor-Voice-Token": "k" * 32})
        self.assertEqual(sorted(json.loads(connection.getresponse().read())), ["answer_seconds", "failed", "not_understood", "turns", "understood"])
        connection.close()


class TestFilesTests(unittest.TestCase):
    def test_no_test_is_written_after_the_line_that_runs_the_file(self):
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            text = path.read_text(encoding="utf-8")
            if "\n    unittest.main()" in text:
                self.assertNotRegex(text.split("\n    unittest.main()")[-1], r"(?m)^class |^def test_", path.name)


if __name__ == "__main__":
    unittest.main()
