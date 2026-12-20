# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""The Wyoming service with input that is wrong in every way a header, its extra data or its payload can be, the start-up of the program and the connections beyond the limit. Nothing here
listens on a port except the one socket test, which uses the loopback address and a port the system chooses."""
import io
import json
import socket
import sys
import threading
import unittest
from unittest import mock

from armor_voice_ai import wyoming
from armor_voice_ai.wyoming import Handler, WyomingError, make_server, read_event, write_event


def header(**fields: object) -> bytes:
    return json.dumps({"type": "describe", **fields}).encode() + b"\n"


class DataAfterTheHeader(unittest.TestCase):
    def test_the_data_that_follows_is_merged_over_the_data_of_the_header(self) -> None:
        extra = b'{"text": "late", "x": 1}'
        stream = io.BytesIO(header(data={"text": "early", "y": 2}, data_length=len(extra)) + extra)
        self.assertEqual(read_event(stream), ("describe", {"text": "late", "y": 2, "x": 1}))

    def test_data_that_is_not_json_is_refused(self) -> None:
        for raw in (b"{nope", b"\xff\xfe\xfd!", b"[1, 2]", b'"text"', b"123"):
            with self.subTest(raw=raw), self.assertRaises(WyomingError):
                read_event(io.BytesIO(header(data_length=len(raw)) + raw))

    def test_data_that_is_cut_short_is_refused(self) -> None:
        with self.assertRaisesRegex(WyomingError, "data cut short"):
            read_event(io.BytesIO(header(data_length=50) + b'{"a": 1}'))

    def test_a_payload_that_is_cut_short_is_refused_and_a_whole_one_is_dropped(self) -> None:
        with self.assertRaisesRegex(WyomingError, "payload cut short"):
            read_event(io.BytesIO(header(payload_length=10) + b"abc"))
        stream = io.BytesIO(header(payload_length=3) + b"abc" + header())
        self.assertEqual(read_event(stream), ("describe", {}))
        self.assertEqual(read_event(stream), ("describe", {}), "the next event starts right after the payload")

    def test_lengths_that_are_negative_huge_or_not_whole_numbers_are_refused(self) -> None:
        for value in (-1, 10**9, 1.5, "5", True, None, [3]):
            with self.subTest(data_length=value), self.assertRaisesRegex(WyomingError, "bad data_length"):
                read_event(io.BytesIO(header(data_length=value)))
            with self.subTest(payload_length=value), self.assertRaisesRegex(WyomingError, "bad payload_length"):
                read_event(io.BytesIO(header(payload_length=value)))

    def test_a_header_that_is_not_an_event_is_refused(self) -> None:
        for line in (b"[1]\n", b'"text"\n', b"{}\n", b'{"type": 3}\n', b"{nope\n", b"\xff\xfe\n", b'{"type": "a", "data": [1]}\n', b'{"type": "a"}'):
            with self.subTest(line=line), self.assertRaises(WyomingError):
                read_event(io.BytesIO(line))

    def test_an_empty_connection_is_the_end_and_a_very_long_header_is_refused(self) -> None:
        self.assertIsNone(read_event(io.BytesIO(b"")))
        with self.assertRaisesRegex(WyomingError, "header too long"):
            read_event(io.BytesIO(b'{"type": "' + b"a" * (wyoming.MAX_HEADER_BYTES + 10) + b'"}\n'))

    def test_what_is_written_can_be_read_back(self) -> None:
        stream = io.BytesIO()
        write_event(stream, "handled", {"text": "café 日本"})
        write_event(stream, "pong")
        stream.seek(0)
        self.assertEqual(read_event(stream), ("handled", {"text": "café 日本"}))
        self.assertEqual(read_event(stream), ("pong", {}))


class Listening(unittest.TestCase):
    def test_an_address_outside_the_machine_is_refused_unless_it_is_allowed(self) -> None:
        handler = Handler(None, "en", "0")
        for host in ("0.0.0.0", "192.168.0.10", "example.lan", ""):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "loopback address only"):
                make_server(host, 0, handler)
        server = make_server("127.0.0.1", 0, handler)
        server.server_close()

    def test_a_peer_that_sends_rubbish_is_closed_without_an_answer_and_the_slot_is_given_back(self) -> None:
        server = make_server("127.0.0.1", 0, Handler(None, "en", "0"))
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        for _ in range(wyoming.MAX_CONNECTIONS + 3):   # more connections than slots, one after the other: each must free its slot
            with socket.create_connection(("127.0.0.1", port), timeout=5) as peer:
                peer.sendall(b"this is not an event\n")
                peer.settimeout(5)
                self.assertEqual(peer.recv(100), b"")


class StartUp(unittest.TestCase):
    def test_the_service_stays_off_unless_it_is_switched_on(self) -> None:
        for value in (None, "", "off", "yes", "1", "true"):
            env = {} if value is None else {"ARMOR_VOICE_WYOMING": value}
            with self.subTest(value=value), mock.patch.dict("os.environ", env, clear=True), mock.patch.object(sys, "argv", ["wyoming"]), \
                    mock.patch.object(wyoming, "make_server", side_effect=AssertionError("must not start")):
                with self.assertRaises(SystemExit) as caught:
                    wyoming.main()
                self.assertIn("is off", str(caught.exception))

    def test_when_it_is_on_the_server_is_built_from_the_arguments_and_always_closed(self) -> None:
        server = mock.MagicMock()
        server.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.dict("os.environ", {"ARMOR_VOICE_WYOMING": " ON "}, clear=True), mock.patch.object(sys, "argv", ["wyoming", "--host", "::1", "--port", "12345", "--language", "de"]), \
                mock.patch.object(wyoming, "server_link_from_env", return_value=None), mock.patch.object(wyoming, "make_server", return_value=server) as built:
            with self.assertRaises(KeyboardInterrupt):
                wyoming.main()
        host, port, handler, remote = built.call_args.args
        self.assertEqual((host, port, remote), ("::1", 12345, False))
        self.assertIsInstance(handler, Handler)
        server.server_close.assert_called_once()

    def test_a_link_to_the_server_gives_the_handler_a_way_to_ask(self) -> None:
        link = mock.MagicMock()
        with mock.patch.dict("os.environ", {"ARMOR_VOICE_WYOMING": "on"}, clear=True), mock.patch.object(sys, "argv", ["wyoming", "--allow-remote"]), \
                mock.patch.object(wyoming, "server_link_from_env", return_value=link), mock.patch.object(wyoming, "make_server", return_value=mock.MagicMock()) as built:
            wyoming.main()
        self.assertTrue(built.call_args.args[3])
        self.assertIs(built.call_args.args[2]._ask, link.command)

    def test_a_checkout_that_is_not_installed_has_version_zero(self) -> None:
        with mock.patch("importlib.metadata.version", side_effect=Exception("not installed")):
            self.assertEqual(wyoming._version(), "0")


if __name__ == "__main__":
    unittest.main()
