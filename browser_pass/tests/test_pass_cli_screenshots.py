"""Grouped suite: the CLI's `--screenshots` option (off by default, and what it adds when on).

The engine is `_cli_fixtures.FakeEngine`, so these tests see exactly what a run asks of the
engine and what it writes. A run without the option asks for no picture and writes exactly
what it always did. A run with it hands the engine a `screenshots` folder inside the run's own
folder, records each rendering's picture in `report.json`, and says where they are in
`report.md`. The real engines take the pictures in `test_pass_screenshots_live.py`.
"""

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's folder on
# sys.path, and the CLI it imports adds the tool's src/, for every import after it.
from _cli_fixtures import CliCase

import json
import unittest

import browser_pass
import pass_screenshots
from pass_report import JSON_NAME, MARKDOWN_NAME

#: The scratch project's home page alone, at one fixed window.
_WINDOW = """pages = ["/"]
[[viewport]]
width = 1280
height = 800
"""

#: One engine and one mode: a matrix small enough to list whole.
_NARROW = ("--engines", "webkit", "--modes", "light")


class ScreenshotsParserTests(unittest.TestCase):
    """`--screenshots` is a flag, off unless given."""

    def test_it_is_off_by_default_and_on_when_given(self) -> None:
        parser = browser_pass.build_parser()
        self.assertFalse(parser.parse_args(["--targets", "t"]).screenshots)
        self.assertIs(
            parser.parse_args(["--targets", "t", "--screenshots"]).screenshots, True
        )

    def test_help_names_it(self) -> None:
        self.assertIn("--screenshots", browser_pass.build_parser().format_help())


class ScreenshotsRunTests(CliCase):
    """What a run asks of the engine and writes, with the option and without."""

    def setUp(self) -> None:
        super().setUp()
        self.targets.write_text(_WINDOW, encoding="utf-8", newline="\n")

    def _recorded(self) -> tuple[object, list[object]]:
        """What the one run's `report.json` says: its facts' flag, and each picture's path."""
        text = (self.only_run_dir() / JSON_NAME).read_text(encoding="utf-8")
        document = json.loads(text)
        pictures = [rendering["screenshot"] for rendering in document["renderings"]]
        return document["facts"]["screenshots"], pictures

    def test_a_run_without_the_option_asks_for_no_picture_and_keeps_no_folder(
        self,
    ) -> None:
        code, out, _ = self.run_cli("--serve", str(self.site), *_NARROW)
        self.assertEqual(code, 0)
        (call,) = self.engine.calls
        self.assertIsNone(call["screenshots"])
        run_dir = self.only_run_dir()
        # The two files a run always wrote, and no folder beside them.
        self.assertEqual(
            sorted(path.name for path in run_dir.iterdir()), [JSON_NAME, MARKDOWN_NAME]
        )
        markdown = (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8")
        self.assertNotIn("screenshot", (markdown + out).lower())
        # The record says so: no picture was asked for, and each rendering's is null.
        self.assertEqual(self._recorded(), (False, [None, None]))

    def test_a_run_with_it_hands_the_engine_a_folder_inside_its_run_folder(
        self,
    ) -> None:
        code, _, _ = self.run_cli("--serve", str(self.site), *_NARROW, "--screenshots")
        self.assertEqual(code, 0)
        (call,) = self.engine.calls
        run_dir = self.only_run_dir()
        self.assertEqual(
            call["screenshots"], run_dir / pass_screenshots.SCREENSHOTS_DIR_NAME
        )

    def test_a_run_with_it_records_each_picture_and_says_where_they_are(self) -> None:
        self.run_cli("--serve", str(self.site), *_NARROW, "--screenshots")
        run_dir = self.only_run_dir()
        taken, recorded = self._recorded()
        self.assertIs(taken, True)
        self.assertEqual(
            recorded,
            [
                "screenshots/webkit___2f__1280x800__light__scripts-on.png",
                "screenshots/webkit___2f__1280x800__light__scripts-off.png",
            ],
        )
        # Each path is relative to the run folder, and names the picture the engine wrote.
        for path in recorded:
            self.assertTrue((run_dir / str(path)).is_file(), path)
        self.assertTrue((run_dir / "index.html").is_file())
        markdown = (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8")
        self.assertIn(
            "\n- Screenshots: one full-page picture of each rendering whose page load "
            "was measured, in "
            "`screenshots/` beside this report\n",
            markdown,
        )


if __name__ == "__main__":
    unittest.main()
