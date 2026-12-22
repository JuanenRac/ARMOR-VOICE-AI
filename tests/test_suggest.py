# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
import os
import sys
import unittest
from unittest import mock

from armor_voice_ai import suggest
from armor_voice_ai.intent import ACTIONS, normalize_text, parse_intent
from armor_voice_ai.phrases import LANGUAGES, PHRASES
from armor_voice_ai.turn import CommandEngine, TurnError, TurnService

SPEECH = b"\x01\x00" * 8_000


def engine_saying(text: str) -> CommandEngine:
    return CommandEngine([sys.executable, "-c", f"import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write({text!r}.encode('utf-8'))"])


class Server:
    def __init__(self):
        self.asked = []

    def __call__(self, text, language, confirmation):
        self.asked.append((text, language, confirmation))
        return {"accepted": True, "intent": parse_intent(text), "outcome": "accepted", "speech": "ok " + text}


class SuggestFunctionTests(unittest.TestCase):
    def test_it_is_off_unless_the_setting_is_exactly_on(self):
        self.assertFalse(suggest.enabled({}))
        for value in ("", "1", "true", "yes"):
            self.assertFalse(suggest.enabled({"ARMOR_VOICE_SUGGEST": value}), value)
        self.assertTrue(suggest.enabled({"ARMOR_VOICE_SUGGEST": "on"}))
        self.assertTrue(suggest.enabled({"ARMOR_VOICE_SUGGEST": " ON "}))

    def test_the_numbers_fall_back_to_the_default_when_wrong_never_to_a_looser_rule(self):
        for raw in ("0.1", "1.5", "abc", "nan", ""):
            self.assertEqual(suggest.min_ratio({"ARMOR_VOICE_SUGGEST_MIN": raw}), suggest.DEFAULT_MIN_RATIO, raw)
        self.assertEqual(suggest.min_ratio({"ARMOR_VOICE_SUGGEST_MIN": "0.9"}), 0.9)
        for raw in ("0", "1000", "x"):
            self.assertEqual(suggest.ttl_s({"ARMOR_VOICE_SUGGEST_TTL_S": raw}), suggest.DEFAULT_TTL_S, raw)
        self.assertEqual(suggest.ttl_s({"ARMOR_VOICE_SUGGEST_TTL_S": "30"}), 30.0)

    def test_a_near_miss_of_a_question_is_suggested(self):
        self.assertEqual(suggest.suggest(normalize_text("sistem status"), "en"), "system status")
        self.assertEqual(suggest.suggest(normalize_text("active alarm"), "en"), "active alarms")

    def test_a_phrase_that_is_on_the_list_is_not_suggested(self):
        self.assertIsNone(suggest.suggest("system status", "en"))

    def test_far_words_and_short_words_are_not_suggested(self):
        self.assertIsNone(suggest.suggest("open the pod bay doors", "en"))
        self.assertIsNone(suggest.suggest("sta", "en"))
        self.assertIsNone(suggest.suggest("", "en"))
        self.assertIsNone(suggest.suggest(None, "en"))   # type: ignore[arg-type]

    def test_an_action_is_never_suggested_whatever_the_language(self):
        for language in LANGUAGES:
            for intent in ACTIONS:
                for phrase in PHRASES[intent].get(language, ()):
                    near = phrase[:-1] if len(phrase) > 4 else phrase + "x"
                    got = suggest.suggest(normalize_text(near), language, 0.80)
                    if got is not None:
                        self.assertNotIn(parse_intent(got), ACTIONS, (language, phrase, got))

    def test_every_suggestion_is_a_phrase_that_the_closed_list_understands_as_a_query(self):
        for language in LANGUAGES:
            for _intent, by_language in PHRASES.items():
                for phrase in by_language.get(language, ()):
                    got = suggest.suggest(normalize_text(phrase)[:-1] + "q", language, 0.80)
                    if got is not None:
                        self.assertIsNotNone(parse_intent(got), (language, got))
                        self.assertNotIn(parse_intent(got), ACTIONS)

    def test_two_different_queries_equally_close_are_not_guessed_between_but_two_that_mean_the_same_are(self):
        different = {"status one": "status one", "status two": "status two"}
        with mock.patch.object(suggest, "_candidates", return_value=different), mock.patch.object(suggest, "parse_intent", side_effect=lambda text: text):
            self.assertIsNone(suggest.suggest("status xxo", "en", 0.5))
        with mock.patch.object(suggest, "_candidates", return_value=different), mock.patch.object(suggest, "parse_intent", return_value="status"):
            self.assertEqual(suggest.suggest("status xxo", "en", 0.5), "status two")

    def test_the_question_exists_in_the_eight_languages_and_names_the_phrase(self):
        self.assertEqual(set(suggest.ASK), set(LANGUAGES))
        for language, text in suggest.ASK.items():
            self.assertIn("{phrase}", text, language)
            self.assertIn("X", text.format(phrase="X"))


class SuggestTurnTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ARMOR_VOICE_SUGGEST": "on"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = [1000.0]
        self.server = Server()

    def service(self, heard):
        return TurnService(engine_saying(heard), None, self.server, now=lambda: self.clock[0])

    def test_a_yes_asks_the_suggested_question_and_a_no_cancels(self):
        service = self.service("sistem status")
        self.assertEqual(service.handle(SPEECH, "en", "panel")["reply"], "Did you mean: system status? Say yes or no.")
        self.assertEqual(self.server.asked, [])   # nothing is asked of the server until the person says yes
        service._stt = engine_saying("yes")
        self.assertEqual(service.handle(SPEECH, "en", "panel")["reply"], "ok system status")
        self.assertEqual(self.server.asked, [("system status", "en", None)])
        service._stt = engine_saying("sistem status")
        service.handle(SPEECH, "en", "panel")
        service._stt = engine_saying("no")
        self.assertEqual(service.handle(SPEECH, "en", "panel")["reply"], "Cancelled.")
        self.assertEqual(len(self.server.asked), 1)

    def test_the_offer_expires_and_a_second_yes_confirms_nothing(self):
        service = self.service("sistem status")
        service.handle(SPEECH, "en", "panel")
        self.clock[0] += suggest.DEFAULT_TTL_S + 1
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel")
        self.assertEqual([text for text, _l, _c in self.server.asked], ["yes"])   # the yes was just a new command: the offer had expired
        service2 = self.service("sistem status")
        service2.handle(SPEECH, "en", "panel")
        service2._stt = engine_saying("yes")
        service2.handle(SPEECH, "en", "panel")
        service2.handle(SPEECH, "en", "panel")   # the offer was used once
        self.assertEqual([text for text, _l, _c in self.server.asked].count("system status"), 1)

    def test_an_offer_that_expired_is_forgotten_when_another_client_speaks_and_no_server_means_no_proof_is_taken(self):
        service = self.service("sistem status")
        service.handle(SPEECH, "en", "panel-1")
        self.assertEqual(list(service._suggested), ["panel-1"])
        self.clock[0] += suggest.DEFAULT_TTL_S + 1
        self.assertIsNone(service._take_suggestion("panel-2"))
        self.assertEqual(service._suggested, {})
        with self.assertRaises(TurnError) as raised:
            TurnService(None, None, None)._ask_checked("silence", "en")
        self.assertEqual((raised.exception.status, raised.exception.code), (501, "server_not_configured"))

    def test_the_offer_belongs_to_the_client_that_heard_it(self):
        service = self.service("sistem status")
        service.handle(SPEECH, "en", "panel-1")
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel-2")
        self.assertNotIn("system status", [text for text, _l, _c in self.server.asked])

    def test_anything_else_after_an_offer_is_a_new_command_and_drops_it(self):
        service = self.service("sistem status")
        service.handle(SPEECH, "en", "panel")
        service._stt = engine_saying("active alarms")
        service.handle(SPEECH, "en", "panel")
        service._stt = engine_saying("yes")
        service.handle(SPEECH, "en", "panel")
        self.assertNotIn("system status", [text for text, _l, _c in self.server.asked])

    def test_off_by_default_the_words_go_to_the_server_as_before(self):
        with mock.patch.dict(os.environ, {"ARMOR_VOICE_SUGGEST": "off"}):
            service = self.service("sistem status")
            self.assertEqual(service.handle(SPEECH, "en", "panel")["reply"], "ok sistem status")
        self.assertEqual(self.server.asked, [("sistem status", "en", None)])

    def test_an_action_misheard_is_never_offered(self):
        service = self.service("arm the sistem")
        answer = service.handle(SPEECH, "en", "panel")
        self.assertNotIn("Did you mean", answer["reply"])
        self.assertEqual(len(self.server.asked), 1)


if __name__ == "__main__":
    unittest.main()
