"""Grouped suite: the CLI's axis options, and its value parsers (`--timeout` and `--zoom`).

Each value parser takes one option value as text and hands back the number, or refuses it with
argparse's own error, which the parser prints as a usage error. The CLI suites drive both
through the parser; this one pins each on its own, and the axes a bare parser is given.
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pass_args  # noqa: E402 - the tool's private src/, via the insert above
import pass_zoom  # noqa: E402 - the tool's private src/, via the insert above


class AxisOptionsTests(unittest.TestCase):
    """Every axis is declared, and a run naming none of them runs every value of each."""

    def setUp(self) -> None:
        self.parser = argparse.ArgumentParser()
        pass_args.add_axis_options(self.parser)

    def test_a_run_naming_no_axis_runs_every_value_unzoomed_and_unforced(
        self,
    ) -> None:
        self.assertEqual(
            vars(self.parser.parse_args([])),
            {
                "engines": ["chromium", "firefox", "webkit"],
                "orientations": ["portrait", "landscape"],
                "modes": ["light", "dark"],
                "scripts": ["on", "off"],
                "zoom": [100],
                "forced_colors": ["none"],
            },
        )

    def test_each_axis_takes_the_values_listed_in_the_order_given(self) -> None:
        args = self.parser.parse_args(
            [
                "--engines",
                "webkit",
                "chromium",
                "--modes",
                "dark",
                "--zoom",
                "400",
                "150",
            ]
        )
        self.assertEqual(args.engines, ["webkit", "chromium"])
        self.assertEqual((args.modes, args.zoom), (["dark"], [400, 150]))


class PositiveSecondsTests(unittest.TestCase):
    """`--timeout`: a positive number of seconds."""

    def test_reads_whole_and_fractional_seconds(self) -> None:
        self.assertEqual(pass_args.positive_seconds("12"), 12.0)
        self.assertEqual(pass_args.positive_seconds("0.5"), 0.5)

    def test_refuses_what_is_not_a_number(self) -> None:
        with self.assertRaisesRegex(
            argparse.ArgumentTypeError, "'soon' is not a number"
        ):
            pass_args.positive_seconds("soon")

    def test_refuses_no_time_at_all(self) -> None:
        for bad in ("0", "-1"):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(
                    argparse.ArgumentTypeError, "more than 0 seconds"
                ),
            ):
                pass_args.positive_seconds(bad)


class ZoomLevelTests(unittest.TestCase):
    """`--zoom`: a whole percent from plain to the most a browser allows."""

    def test_reads_a_level_at_each_bound_and_between(self) -> None:
        for text, level in (("100", 100), ("150", 150), ("500", 500)):
            with self.subTest(text=text):
                self.assertEqual(pass_args.zoom_level(text), level)

    def test_refuses_what_is_not_a_whole_number(self) -> None:
        for bad in ("1.5", "150%", "big", ""):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(
                    argparse.ArgumentTypeError, "is not a whole percent"
                ),
            ):
                pass_args.zoom_level(bad)

    def test_refuses_a_level_outside_the_bounds_naming_them(self) -> None:
        for bad in ("99", "0", "-200", "501"):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(
                    argparse.ArgumentTypeError,
                    f"from {pass_zoom.PLAIN_ZOOM} to {pass_zoom.MAX_ZOOM}",
                ),
            ):
                pass_args.zoom_level(bad)


if __name__ == "__main__":
    unittest.main()
