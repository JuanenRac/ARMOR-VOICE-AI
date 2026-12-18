"""POST /v1/transcribe: a recording and a closed list of phrases in, the words the engine wrote out. Nothing is understood or asked of the server."""
import base64
import json
import unittest

from armor_voice_ai.turn import MAX_GRAMMAR_PHRASES, CommandEngine, TurnError, TurnService, closed_list


class Recorder(CommandEngine):
    def __init__(self) -> None:
        super().__init__(["unused"])
        self.grammar = None

    def run(self, data, language, limit, deadline=None, grammar=None):
        self.grammar = grammar
        return b"go back\n"


class TranscribeTest(unittest.TestCase):
    def test_only_writes_down_with_the_list_given(self) -> None:
        engine, asked = Recorder(), []
        turns = TurnService(engine, None, lambda *a: asked.append(a) or {})
        self.assertEqual(turns.transcribe(b"\0\0" * 160, "en", ["go back", "[unk]"]), "go back")
        self.assertEqual(json.loads(engine.grammar), ["go back", "[unk]"])
        self.assertEqual(asked, [])

    def test_a_list_is_required(self) -> None:
        for bad in (None, "go back", [], [""], ["a\nb"], [1], ["x" * 97], ["x"] * (MAX_GRAMMAR_PHRASES + 1)):
            with self.assertRaises(TurnError):
                closed_list(bad)

    def test_without_an_engine_or_audio(self) -> None:
        with self.assertRaises(TurnError):
            TurnService(None, None, None).transcribe(b"\0\0", "en", ["a"])
        with self.assertRaises(TurnError):
            TurnService(Recorder(), None, None).transcribe(b"\0", "en", ["a"])

    def test_the_grammar_of_the_request_reaches_the_engine_environment(self) -> None:
        self.assertEqual(CommandEngine._environment("en", closed_list(["a"]))["ARMOR_VOICE_ENGINE_GRAMMAR"], '["a"]')
        self.assertEqual(base64.b64decode(base64.b64encode(b'["a"]')), b'["a"]')


if __name__ == "__main__":
    unittest.main()
