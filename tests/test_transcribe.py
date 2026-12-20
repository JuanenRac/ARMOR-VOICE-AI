# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""POST /v1/transcribe: a recording and a closed list of phrases in, the words the engine wrote out. Nothing is understood or asked of the server."""
import base64
import json
import threading
import unittest
import urllib.error
import urllib.request

from armor_voice_ai import service
from armor_voice_ai.confirmation import ConfirmationSigner
from armor_voice_ai.turn import MAX_AUDIO_BYTES, MAX_GRAMMAR_PHRASES, CommandEngine, TurnError, TurnService, closed_list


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


class RouteTest(unittest.TestCase):
    def ask(self, turns, **change):
        server = service.make_server("127.0.0.1", 0, "t" * 24, ConfirmationSigner(b"s" * 32), None, turns)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            headers = {"X-Armor-Voice-Token": "t" * 24, "Content-Type": "audio/L16;rate=16000", "X-Armor-Language": "en", "X-Armor-Grammar": base64.b64encode(b'["go back"]').decode("ascii")}
            headers.update(change.pop("headers", {}))
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/v1/transcribe", data=change.pop("body", bytes(320)), headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=5) as reply:
                    return reply.status, json.loads(reply.read())
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read())
        finally:
            server.shutdown()
            server.server_close()

    def test_the_route_answers_and_refuses(self) -> None:
        turns = TurnService(Recorder(), None, None)
        self.assertEqual(self.ask(turns), (200, {"heard": "go back"}))
        self.assertEqual(self.ask(turns, headers={"X-Armor-Voice-Token": "x" * 24})[0], 401)
        self.assertEqual(self.ask(turns, headers={"X-Armor-Language": "xx"})[0], 422)
        self.assertEqual(self.ask(turns, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.ask(turns, headers={"X-Armor-Grammar": "!!"})[0], 422)
        self.assertEqual(self.ask(turns, headers={"X-Armor-Grammar": ""})[0], 422)
        self.assertEqual(self.ask(turns, body=b"")[0], 411)
        self.assertEqual(self.ask(turns, body=bytes(MAX_AUDIO_BYTES + 2))[0], 413)
        self.assertEqual(self.ask(None)[0], 501)
        self.assertEqual(self.ask(TurnService(None, None, None))[0], 501)


if __name__ == "__main__":
    unittest.main()
