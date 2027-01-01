# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""A spoken yes confirms only when it is a yes and nothing else: noise, filler and sentences that merely begin with one confirm nothing."""
import unittest

from armor_voice_ai.intent import normalize_text, parse_intent
from armor_voice_ai.turn import YES, affirms


class AffirmationTests(unittest.TestCase):
    def check(self, language, phrases, expected):
        for phrase in phrases:
            with self.subTest(language=language, phrase=phrase):
                self.assertIs(affirms(normalize_text(phrase), language), expected)

    def test_noise_and_filler_are_not_a_yes_in_any_language(self):
        noise = ("...", "…", "[...]", "oye", "bueno", "por favor", "armor", "puedes", "please", "bitte", "svp", "ehi", "  ")
        for language, entries in YES.items():
            self.assertNotIn("", entries)
            self.check(language, noise, False)

    def test_a_yes_and_nothing_else(self):
        for language, phrases in {"es": ("sí", "si", "vale", "sí, por favor", "vale, adelante", "sí gracias"), "en": ("yes", "yes please", "yeah thanks"), "de": ("ja", "ja bitte"),
                                  "fr": ("oui", "oui vas-y", "oui merci"), "it": ("sì", "sì grazie"), "ja": ("はい", "はい、お願いします", "ええ どうぞ"), "zh": ("是", "是的", "好的", "确认"),
                                  "pt": ("sim", "sim obrigado", "pode ser")}.items():
            self.check(language, phrases, True)

    def test_a_sentence_that_only_begins_with_a_yes_confirms_nothing(self):
        for language, phrases in {"es": ("si alguien llama no abras", "sí, no", "vale pero no"), "en": ("yes no wait stop",), "ja": ("ええと、いいえ",),
                                  "zh": ("好像不对，不要", "是不是搞错了"),
                                  "de": ("ja nein", "ja aber nicht"), "fr": ("oui non", "oui mais pas maintenant"), "it": ("sì no", "si ma non ora"),
                                  "pt": ("sim não", "sim mas não agora")}.items():
            self.check(language, phrases, False)

    def test_an_order_opened_with_vale_is_still_understood(self):
        self.assertEqual(parse_intent("vale, enciende las luces"), parse_intent("enciende las luces"))
        self.assertIsNotNone(parse_intent("enciende las luces"))


if __name__ == "__main__":
    unittest.main()
