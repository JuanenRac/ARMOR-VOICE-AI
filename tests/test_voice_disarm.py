# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""Disarming by voice from the wall panel, allowed only by the server's policy, and speech recognisers that split Japanese and Chinese into words. The speech engine is a
stand-in program that writes a transcript; no microphone or recogniser is involved."""
import unittest

from armor_voice_ai.intent import DISARM, allowed_from_panel, parse_intent
from armor_voice_ai.phrases import PHRASES
from armor_voice_ai.silence_policy import disarm_by_voice, policy_from_header, spoken_digits
from armor_voice_ai.turn import DISARM_REFUSED, TurnService, _YES_RAW, confirmation_question

from test_turn import SPEECH, engine_saying

VOICE = {"silence_confirmation": "off", "panel_disarm": "voice"}


class Server:
    def __init__(self):
        self.asked = []

    def __call__(self, text, language, confirmation):
        self.asked.append((text, language, confirmation))
        if not confirmation:
            return {"accepted": False, "intent": "disarm", "outcome": "confirmation-needed", "speech": "Please confirm", "confirmation_token": "tok"}
        return {"accepted": True, "executed": True, "intent": "disarm", "outcome": "accepted", "speech": "System disarmed."}


class VoiceDisarmTests(unittest.TestCase):
    def test_in_every_language_the_policy_lets_the_panel_disarm_after_a_spoken_yes(self):
        for language, phrases in PHRASES["disarm"].items():
            with self.subTest(language=language):
                server = Server()
                service = TurnService(engine_saying(phrases[0]), None, server)
                self.assertEqual(service.handle(SPEECH, language, "panel", VOICE)["reply"], confirmation_question("disarm", phrases[0], language))   # the question reads back the words and names the action
                service._stt = engine_saying(_YES_RAW[language][0])
                self.assertEqual(service.handle(SPEECH, language, "panel", VOICE)["reply"], "System disarmed.")
                self.assertEqual(server.asked[-1], (phrases[0], language, "tok"))

    def test_without_that_exact_policy_it_stays_on_the_screen(self):
        for policy in (None, {}, {"silence_confirmation": "off"}, {"panel_disarm": "screen"}, {"panel_disarm": True}, "voice"):
            with self.subTest(policy=policy):
                server = Server()
                service = TurnService(engine_saying("disarm the system"), None, server)
                self.assertEqual(service.handle(SPEECH, "en", "panel", policy)["reply"], DISARM_REFUSED["en"])
                self.assertEqual(server.asked, [])
        self.assertFalse(allowed_from_panel(DISARM))
        self.assertTrue(allowed_from_panel(DISARM, disarm_by_voice(VOICE)))

    def test_a_policy_switched_to_the_screen_between_the_question_and_the_yes_refuses(self):
        server = Server()
        service = TurnService(engine_saying("disarm the system"), None, server)
        service.handle(SPEECH, "en", "panel", VOICE)
        service._stt = engine_saying("yes")
        answer = service.handle(SPEECH, "en", "panel", {"silence_confirmation": "off"})
        self.assertEqual(answer["reply"], DISARM_REFUSED["en"])

    def test_the_header_is_read_strictly(self):
        self.assertIsNone(policy_from_header(None))
        self.assertEqual(policy_from_header('{"silence_confirmation":"pin","panel_disarm":"voice"}'), {"silence_confirmation": "pin", "panel_disarm": "voice"})
        for raw in ("", "not json", "[1]", '{"panel_disarm":"yes"}', '{"panel_disarm":"voice"}' + " " * 300):
            with self.subTest(raw=raw[:30]):
                self.assertNotIn("panel_disarm", policy_from_header(raw))


class SplitWordsTests(unittest.TestCase):
    def test_a_recogniser_that_puts_spaces_between_japanese_or_chinese_words_is_understood(self):
        for heard, intent in (("警備 を 解除 し て", "disarm"), ("警備 開始", "arm"), ("系统 布 防", "arm"), ("撤 防", "disarm")):
            with self.subTest(heard=heard):
                self.assertEqual(parse_intent(heard), intent)

    def test_a_german_recogniser_that_splits_a_compound_verb_is_understood(self):
        for heard, intent in (("alarm scharf schalten", "arm"), ("das system scharf schalten", "arm"), ("den alarm stumm schalten", "silence")):
            with self.subTest(heard=heard):
                self.assertEqual(parse_intent(heard), intent)

    def test_spoken_digits_are_still_read_word_by_word(self):
        self.assertEqual(spoken_digits("いち に さん", "ja"), "123")

    def test_a_split_yes_confirms(self):
        server = Server()
        service = TurnService(engine_saying("撤防"), None, server)
        service.handle(SPEECH, "zh", "panel", VOICE)
        service._stt = engine_saying("确 认")
        self.assertEqual(service.handle(SPEECH, "zh", "panel", VOICE)["reply"], "System disarmed.")


if __name__ == "__main__":
    unittest.main()
