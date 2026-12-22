# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""The names the service accepts from outside - the id of a wall panel, the file name of a wake model and the version of a release of the models - are held to their exact form:
the limits to the character, no line break at the end (a ``$`` lets one through), and only the digits 0 to 9 (``\\d`` also takes the digits of other scripts)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from armor_voice_ai import turn as turn_module
from armor_voice_ai import wake_model_check as check
from armor_voice_ai import wake_release as release
from armor_voice_ai.turn import TurnService
from test_wake_models import model, names


def panel_seen(panel):
    """The panel that the turn carries while it is handled (what goes back to the server in `X-Armor-Panel`)."""
    seen = []

    def spy(self, *arguments):
        seen.append(turn_module.CURRENT_PANEL.get())
        return {}

    with mock.patch.object(TurnService, "_handle", spy):
        TurnService.__new__(TurnService).handle(b"", "en", "client", None, panel)
    return seen[0]


class PanelIdTest(unittest.TestCase):
    def test_a_good_id_is_kept_as_it_came(self):
        for panel in ("p", "hmi-kitchen", "a.b-c_d", "7", "A" * 64):
            self.assertEqual(panel_seen(panel), panel, panel)

    def test_the_limit_is_64_characters(self):
        self.assertEqual(panel_seen("x" * 64), "x" * 64)
        self.assertEqual(panel_seen("x" * 65), "")

    def test_it_cannot_start_with_a_sign_and_cannot_be_empty(self):
        for panel in ("", ".x", "-x", "_x"):
            self.assertEqual(panel_seen(panel), "", repr(panel))

    def test_nothing_but_ascii_letters_and_digits_is_taken(self):
        for panel in ("é", "p\u00e9", "\u0663", "x\u0663", "\uff11x", "a b", "a/b", "a\tb"):
            self.assertEqual(panel_seen(panel), "", repr(panel))


def name_problem(file_name):
    return any("the file name" in problem for problem in check.check_bytes(model(), file_name, None).problems)


class ModelFileNameTest(unittest.TestCase):
    def test_good_names_have_no_problem(self):
        for file_name in ("hey_armor_en.onnx", "a1.onnx", "9_.onnx", "x" * 61 + ".onnx"):
            self.assertFalse(name_problem(file_name), file_name)

    def test_the_limits_are_two_and_61_characters_before_the_extension(self):
        self.assertTrue(name_problem("a.onnx"))
        self.assertFalse(name_problem("ab.onnx"))
        self.assertFalse(name_problem("a" * 61 + ".onnx"))
        self.assertTrue(name_problem("a" * 62 + ".onnx"))

    def test_the_wrong_forms_are_refused(self):
        for file_name in ("", ".onnx", "_ab.onnx", "Hey_armor.onnx", "hey.armor.onnx", "hey-armor.onnx", "hey armor.onnx", "hey_armor.ONNX", "hey_armor.onnx.bak", "hey_armor", "h\u00e9y_armor.onnx", "\u0661\u0662.onnx"):
            self.assertTrue(name_problem(file_name), repr(file_name))


def run_release(version, models, out):
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = release.main(["--models", str(models), "--version", version, "--out", str(out)])
    except SystemExit as stop:
        code = stop.code
    return code


class ReleaseVersionTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)
        self.models = self.dir / "models"
        self.models.mkdir()
        (self.models / "hey_armor_en.onnx").write_bytes(model())

    def test_three_or_four_components_are_a_version(self):
        for version in ("0.3.6", "0.8.0.1", "10.20.30.40"):
            out = self.dir / ("out" + version)
            self.assertEqual(run_release(version, self.models, out), 0, version)
            self.assertEqual(names(out), [f"armor-voice-wake-models-{version}.manifest", "hey_armor_en.onnx"])

    def test_anything_else_stops_before_a_file_is_written(self):
        for version in ("", "0", "0.3", "1.2.3.4.5", "0.3.6.", ".0.3.6", "0..3.6", "v0.3.6", "0.3.6-rc1", " 0.3.6", "0.3.6 ", "0.3.6\t", "0.3.a"):
            out = self.dir / "refused"
            self.assertNotEqual(run_release(version, self.models, out), 0, repr(version))
            self.assertFalse(out.exists(), repr(version))


if __name__ == "__main__":
    unittest.main()
