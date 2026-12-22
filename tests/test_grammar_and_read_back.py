# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""The closed grammar for a recogniser, the read-back of what was heard before an order that does something, and the corpus of written transcripts.
The speech engine is a stand-in program that writes a transcript; no microphone, no audio and no recogniser is involved."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from armor_voice_ai import grammar  # noqa: E402
from armor_voice_ai.intent import ACTIONS, QUERIES, RISK, SENSITIVE, SPOKEN_CONFIRMED, normalize_text, parse_intent  # noqa: E402
from armor_voice_ai.phrases import LANGUAGES, PHRASES  # noqa: E402
from armor_voice_ai.turn import ASK_CONFIRM, ASK_SILENCE, HEARD_BACK, MAX_READ_BACK_CHARS, CommandEngine, TurnService, _YES_RAW, confirmation_question  # noqa: E402

from test_turn import SPEECH, engine_saying  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class Server:
    def __init__(self):
        self.asked = []

    def __call__(self, text, language, confirmation):
        self.asked.append((text, language, confirmation))
        if text.startswith(("arm", "activa", "armar")) and not confirmation:
            return {"accepted": False, "intent": "arm", "outcome": "confirmation-needed", "speech": "Please confirm", "confirmation_token": "tok-arm"}
        return {"accepted": True, "executed": True, "intent": "lights_on", "outcome": "accepted", "speech": "Done."}


class GrammarTests(unittest.TestCase):
    def test_every_phrase_of_every_command_is_in_the_grammar_of_its_language(self):
        for language in LANGUAGES:
            listed = set(grammar.grammar(language))
            for intent, by_language in PHRASES.items():
                for phrase in by_language[language]:
                    with self.subTest(language=language, intent=intent, phrase=phrase):
                        self.assertIn(grammar.compact(normalize_text(phrase)), listed)

    def test_what_a_recogniser_writes_from_the_grammar_is_understood(self):
        for language in LANGUAGES:
            for phrase in grammar.phrases_of(language):
                with self.subTest(language=language, phrase=phrase):
                    self.assertIsNotNone(parse_intent(phrase))

    def test_the_answers_and_the_digits_and_the_unknown_marker_are_there_and_nothing_is_repeated(self):
        for language in LANGUAGES:
            words = grammar.grammar(language)
            self.assertEqual(words[-1], grammar.UNKNOWN)
            self.assertEqual(len(words), len(set(words)))
            self.assertIn(normalize_text(_YES_RAW[language][0]), words)
            self.assertTrue(set(grammar.answer_words(language)) <= set(words))
        self.assertIn("cero", grammar.grammar("es"))
        self.assertIn("zwei", grammar.grammar("de"))

    def test_it_is_json_the_same_every_time_and_an_unknown_language_is_refused(self):
        self.assertEqual(json.loads(grammar.grammar_json("es")), grammar.grammar("es"))
        self.assertEqual(grammar.grammar_json("pt"), grammar.grammar_json("pt"))
        with self.assertRaises(ValueError):
            grammar.grammar("xx")

    def test_the_engine_is_given_the_grammar_only_when_it_is_switched_on(self):
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_ENGINE_GRAMMAR": "left over by somebody"}):
            os.environ.pop("ARMOR_VOICE_GRAMMAR", None)
            self.assertNotIn("ARMOR_VOICE_ENGINE_GRAMMAR", CommandEngine._environment("es"))   # off: nothing, not even a list that was left in the environment
            for value in ("on", "ON", " on "):
                with mock.patch.dict(os.environ, {"ARMOR_VOICE_GRAMMAR": value}):
                    self.assertEqual(json.loads(CommandEngine._environment("es")["ARMOR_VOICE_ENGINE_GRAMMAR"]), grammar.grammar("es"))
            for value in ("off", "1", "yes", ""):
                with mock.patch.dict(os.environ, {"ARMOR_VOICE_GRAMMAR": value}):
                    self.assertNotIn("ARMOR_VOICE_ENGINE_GRAMMAR", CommandEngine._environment("es"))
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_GRAMMAR": "on"}):
            self.assertNotIn("ARMOR_VOICE_ENGINE_GRAMMAR", CommandEngine._environment("xx"))

    def test_the_command_line_writes_one_language_and_all_of_them(self):
        one = subprocess.run([sys.executable, "-m", "armor_voice_ai.grammar", "pt"], capture_output=True, cwd=ROOT / "src", check=False)   # the package folder is the working folder, so it is found
        self.assertEqual(one.returncode, 0, one.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(one.stdout.decode("utf-8")), grammar.grammar("pt"))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(grammar.main(["--all", str(Path(folder) / "out")]), 0)
            for language in LANGUAGES:
                self.assertEqual(json.loads((Path(folder) / "out" / f"grammar_{language}.json").read_text(encoding="utf-8")), grammar.grammar(language))
        written = io.BytesIO()
        with mock.patch.object(sys, "stdout", mock.Mock(buffer=written)):
            self.assertEqual(grammar.main(["pt"]), 0)
        self.assertEqual(json.loads(written.getvalue().decode("utf-8")), grammar.grammar("pt"))
        self.assertEqual(grammar.main(["xx"]), 2)
        self.assertEqual(grammar.main([]), 2)


class ReadBackTests(unittest.TestCase):
    def test_every_order_that_does_something_is_confirmed_and_no_action_is_left_without_a_proof(self):
        for name in ACTIONS:
            self.assertNotEqual(RISK[name].confirmation, "none", name)   # an action is never carried out on the first thing said
        self.assertEqual(SPOKEN_CONFIRMED, {"lights_on", "lights_off"})
        for name in SENSITIVE | SPOKEN_CONFIRMED:
            self.assertEqual(set(ASK_CONFIRM[name]), set(LANGUAGES), name)   # a question in all eight languages
        for name in QUERIES:
            self.assertEqual(RISK[name].confirmation, "none")

    def test_the_question_reads_back_the_words_and_names_the_action_in_every_language(self):
        for language in LANGUAGES:
            for intent in ASK_CONFIRM:
                question = confirmation_question(intent, "  words   heard ", language)
                self.assertTrue(question.startswith(HEARD_BACK[language].format(heard="words heard")))
                self.assertTrue(question.endswith(ASK_CONFIRM[intent][language]))
        self.assertLessEqual(len(confirmation_question("arm", "x" * 500, "en")), MAX_READ_BACK_CHARS + len(HEARD_BACK["en"]) + len(ASK_CONFIRM["arm"]["en"]))

    def test_an_order_heard_as_its_opposite_is_read_back_so_that_it_can_be_refused(self):
        # "desactiva la alarma" written as "activa la alarma": the person hears "armar" and says no, and nothing reaches the server
        server = Server()
        service = TurnService(engine_saying("activa la alarma"), None, server)
        reply = service.handle(SPEECH, "es", "panel")["reply"]
        self.assertIn("He oído: activa la alarma.", reply)
        self.assertIn("¿Armar el sistema?", reply)
        service._stt = engine_saying("no")
        self.assertEqual(service.handle(SPEECH, "es", "panel")["reply"], "Cancelado.")
        self.assertEqual([entry[2] for entry in server.asked], [None])   # only the first turn asked, to get the token; never a confirmation

    def test_the_lights_wait_for_a_yes_and_the_server_is_not_asked_before_it(self):
        for language, phrases in PHRASES["lights_on"].items():
            with self.subTest(language=language):
                server = Server()
                service = TurnService(engine_saying(phrases[0]), None, server)
                reply = service.handle(SPEECH, language, "panel")["reply"]
                self.assertEqual(reply, confirmation_question("lights_on", phrases[0], language))
                self.assertEqual(server.asked, [], "nothing is asked of the server before the yes")
                service._stt = engine_saying(_YES_RAW[language][0])
                self.assertEqual(service.handle(SPEECH, language, "panel")["reply"], "Done.")
                self.assertEqual(server.asked, [(phrases[0], language, None)])
                self.assertEqual(service.handle(SPEECH, language, "panel")["reply"], "Done.")   # the yes was used: a second one is an ordinary phrase, not a confirmation
                self.assertEqual(len(server.asked), 2)

    def test_a_no_another_command_another_panel_or_a_late_yes_confirm_nothing(self):
        clock = [1000.0]
        server = Server()
        service = TurnService(engine_saying("lights off"), None, server, now=lambda: clock[0])
        service.handle(SPEECH, "en", "panel-1")
        service._stt = engine_saying("no")
        self.assertEqual(service.handle(SPEECH, "en", "panel-1")["reply"], "Cancelled.")
        service._stt = engine_saying("lights off")
        service.handle(SPEECH, "en", "panel-1")
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-2")        # another panel's yes
        self.assertEqual(server.asked[0][0], "yes")   # it went on as a phrase of its own, never as the confirmation of the lights
        server.asked.clear()
        service._stt = engine_saying("lights off")
        service.handle(SPEECH, "en", "panel-3")
        service._stt = engine_saying("what time is it")
        service.handle(SPEECH, "en", "panel-3")        # a new command drops the question
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-3")
        self.assertNotIn("lights off", [entry[0] for entry in server.asked])
        server.asked.clear()
        service._stt = engine_saying("lights off")
        service.handle(SPEECH, "en", "panel-4")
        clock[0] += 31
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-4")
        self.assertNotIn("lights off", [entry[0] for entry in server.asked])

    def test_the_switch_that_turns_the_read_back_of_the_lights_off_never_touches_arming(self):
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_CONFIRM_ACTIONS": "off"}):
            server = Server()
            service = TurnService(engine_saying("lights on"), None, server)
            self.assertEqual(service.handle(SPEECH, "en", "panel")["reply"], "Done.")
            self.assertEqual(server.asked, [("lights on", "en", None)])
            service._stt = engine_saying("arm the system")
            self.assertIn("Arm the system? Say yes to confirm.", service.handle(SPEECH, "en", "panel")["reply"])


class SilenceReadBackTests(unittest.TestCase):
    def test_a_silence_with_the_policy_off_waits_for_a_spoken_yes_in_every_language(self):
        for language, phrases in PHRASES["silence"].items():
            with self.subTest(language=language):
                server = Server()
                service = TurnService(engine_saying(phrases[0]), None, server)
                reply = service.handle(SPEECH, language, "panel")["reply"]
                self.assertEqual(reply, confirmation_question("silence", phrases[0], language))
                self.assertTrue(reply.endswith(ASK_SILENCE[language]))
                self.assertEqual(set(ASK_SILENCE), set(LANGUAGES))
                self.assertEqual(server.asked, [], "nothing is asked of the server before the yes")
                service._stt = engine_saying(_YES_RAW[language][0])
                service.handle(SPEECH, language, "panel")
                self.assertEqual(server.asked, [(phrases[0], language, None)])   # asked once, after the yes
                service.handle(SPEECH, language, "panel")   # the yes was used: a second one is an ordinary phrase
                self.assertEqual(len(server.asked), 2)

    def test_a_no_a_late_yes_or_another_panel_do_not_silence(self):
        clock = [1000.0]
        server = Server()
        service = TurnService(engine_saying("silence the alarm"), None, server, now=lambda: clock[0])
        service.handle(SPEECH, "en", "panel-1")
        service._stt = engine_saying("no")
        self.assertEqual(service.handle(SPEECH, "en", "panel-1")["reply"], "Cancelled.")
        service._stt = engine_saying("silence the alarm")
        service.handle(SPEECH, "en", "panel-1")
        clock[0] += 31
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-1")
        service._stt = engine_saying("silence the alarm")
        service.handle(SPEECH, "en", "panel-2")
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-3")
        self.assertNotIn("silence the alarm", [entry[0] for entry in server.asked])

    def test_the_switch_of_the_lights_does_not_touch_the_silence(self):
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_CONFIRM_ACTIONS": "off"}):
            server = Server()
            service = TurnService(engine_saying("silence the alarm"), None, server)
            self.assertIn("Silence the alarm? Say yes to confirm.", service.handle(SPEECH, "en", "panel")["reply"])
            self.assertEqual(server.asked, [])


class SplitPrefixTests(unittest.TestCase):
    def test_a_split_prefix_is_joined_and_never_turns_an_order_into_its_opposite(self):
        for heard, intent in (("des activa la alarma", "disarm"), ("des armar el sistema", "disarm"), ("des ativa o alarme", "disarm"), ("dis attiva l'allarme", "disarm"), ("dis arm", "disarm"),
                              ("activa la alarma", "arm"), ("ativa o alarme", "arm"), ("attiva l'allarme", "arm"), ("arm", "arm")):
            with self.subTest(heard=heard):
                self.assertEqual(parse_intent(heard), intent)


class CorpusTests(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "voice_corpus_eval.py"), *args], capture_output=True, check=False)

    def test_nothing_in_the_corpus_is_understood_wrongly_and_arming_is_never_swapped_with_disarming(self):
        done = self.run_tool("--json")
        self.assertEqual(done.returncode, 0, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace"))
        report = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual((report["total"]["wrong"], report["total"]["swapped"]), (0, 0))
        self.assertEqual(report["total"]["lines"], sum(report["total"][key] for key in ("correct", "missed", "wrong", "swapped")))
        for language in LANGUAGES:
            self.assertGreaterEqual(report["corpus"][language]["lines"], 7, language)
        for row in report["list_itself"].values():
            self.assertEqual(row["lines"], row["correct"])   # every phrase of the list comes back as its own command

    def test_the_corpus_keeps_its_floor_of_understood_lines(self):
        report = json.loads(self.run_tool("--json").stdout.decode("utf-8"))
        # a floor, not a boast: it is the number of lines of this file that the list understands; a change that lowers it is a change of what is understood
        self.assertGreaterEqual(report["total"]["correct"] / report["total"]["lines"], 0.85)

    def test_a_badly_made_line_is_refused_and_a_wrong_or_swapped_one_fails_the_tool(self):
        scratch = ROOT / "tests" / "_corpus_scratch.json"
        try:
            scratch.write_text(json.dumps({"entries": [{"language": "en", "heard": "arm the system", "expect": "disarm"}]}), encoding="utf-8")
            done = self.run_tool("--corpus", str(scratch))
            self.assertEqual(done.returncode, 1)
            self.assertIn("1", done.stdout.decode("utf-8").splitlines()[1])   # the line is counted as swapped
            scratch.write_text(json.dumps({"entries": [{"language": "xx", "heard": "arm", "expect": "arm"}]}), encoding="utf-8")
            self.assertNotEqual(self.run_tool("--corpus", str(scratch)).returncode, 0)
        finally:
            scratch.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
