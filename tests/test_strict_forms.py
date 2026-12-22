# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
"""A line break at the end of a panel id, of a wake model file name or of a release version is refused (a ``$`` lets one through), and so are the digits of other scripts in a
version (``\\d`` takes them): the exact form of each is the one of test_strict_names."""
import tempfile
import unittest
from pathlib import Path

from test_strict_names import name_problem, panel_seen, run_release
from test_wake_models import model


class LineBreakAtTheEndTest(unittest.TestCase):
    def test_a_panel_id_with_a_line_break_at_the_end_is_not_taken(self):
        for panel in ("panel-1\n", "panel-1\r\n", "panel-1\r", "\n"):
            self.assertEqual(panel_seen(panel), "", repr(panel))

    def test_a_model_file_name_with_a_line_break_after_the_extension_is_refused(self):
        for file_name in ("hey_armor_en.onnx\n", "hey_armor_en.onnx\r\n"):
            self.assertTrue(name_problem(file_name), repr(file_name))


class ReleaseVersionStrictTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)
        self.models = self.dir / "models"
        self.models.mkdir()
        (self.models / "hey_armor_en.onnx").write_bytes(model())

    def refused(self, version):
        out = self.dir / "refused"
        self.assertNotEqual(run_release(version, self.models, out), 0, repr(version))
        self.assertFalse(out.exists(), repr(version))

    def test_a_line_break_at_the_end_is_not_a_version(self):
        for version in ("0.3.6\n", "0.8.0.1\r\n"):
            self.refused(version)

    def test_the_digits_of_other_scripts_are_not_a_version(self):
        for version in ("\u0660.\u0663.\u0666", "\uff10.\uff13.\uff16", "0.3.\u0666", "\u09e6.\u09e9.\u09ec.\u09e7"):
            self.refused(version)


if __name__ == "__main__":
    unittest.main()
