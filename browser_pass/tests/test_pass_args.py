"""Grouped suite: the CLI's axis options, and its value parsers (`--timeout` and `--zoom`).

Each value parser takes one option value as text and hands back the number, or refuses it with
argparse's own error, which the parser prints as a usage error. The CLI suites drive both
through the parser; this one pins each on its own, and the axes a bare parser is given.
"""

from __future__ import annotations

import argparse
import math
import sys
import threading
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pass_args  # noqa: E402 - the tool's private src/, via the insert above
import pass_bounds  # noqa: E402 - the tool's private src/, via the insert above
import pass_extension  # noqa: E402 - the tool's private src/, via the insert above
import pass_targets  # noqa: E402 - the tool's private src/, via the insert above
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

    def test_refuses_non_finite_and_overlong_timeouts(self) -> None:
        max_base = math.floor(
            (threading.TIMEOUT_MAX - pass_bounds.RENDER_BOUND_MARGIN_SECONDS)
            / pass_bounds.RENDER_BOUND_TIMEOUTS
        )
        just_over = (
            threading.TIMEOUT_MAX - pass_bounds.RENDER_BOUND_MARGIN_SECONDS
        ) / pass_bounds.RENDER_BOUND_TIMEOUTS + 1
        for bad in (
            "nan",
            "inf",
            "-inf",
            "1e12",
            str(threading.TIMEOUT_MAX),
            str(just_over),
            str(threading.TIMEOUT_MAX * 2),
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(
                    argparse.ArgumentTypeError,
                    f"more than 0 seconds and at most {max_base}",
                ),
            ):
                pass_args.positive_seconds(bad)
        self.assertEqual(
            pass_args.positive_seconds(str(max_base)),
            float(max_base),
        )


class BoundsPlanTests(unittest.TestCase):
    """Derived per-rendering bounds cover states, extensions, and screenshots."""

    def test_max_rendering_bound_accounts_for_empty_states_extensions_and_screenshots(
        self,
    ) -> None:
        base = pass_bounds.rendering_bound(10.0)
        self.assertEqual(
            pass_bounds.max_rendering_bound(
                10.0, (), (), pass_extension.NO_ISOLATION, screenshots=False
            ),
            base,
        )
        state = pass_targets.State(
            "opened", "/", (), (pass_targets.Action("wait_ms", None, 500),)
        )
        plain = pass_targets.Rendering("chromium", "/", 1280, 800, "light", "on")
        with_state = pass_targets.Rendering(
            "firefox", "/", 1280, 800, "light", "on", state="opened"
        )
        ff_ext = pass_extension.Extension(
            pass_extension.ExtensionFacts(
                "firefox", "Ext", "1.0", "ext@example.invalid"
            ),
            Path("ext.xpi"),
        )
        isolation = pass_extension.Isolation(loopback_only=True, extensions=(ff_ext,))
        expected = (
            pass_bounds.rendering_bound(10.0, state)
            + pass_bounds.extension_bound("firefox", 10.0)
            + pass_bounds.DOCUMENTS * 10.0
        )
        self.assertEqual(
            pass_bounds.max_rendering_bound(
                10.0, (plain, with_state), (state,), isolation, screenshots=True
            ),
            expected,
        )
        self.assertIsNone(
            pass_bounds.bound_problem(
                10.0, (plain, with_state), (state,), isolation, screenshots=True
            )
        )
        # A timeout fitting the base bound fails once a state/extension pushes past TIMEOUT_MAX.
        max_base = math.floor(pass_bounds.max_base_timeout())
        problem = pass_bounds.bound_problem(
            max_base, (with_state,), (state,), isolation, screenshots=False
        )
        self.assertIsNotNone(problem)
        self.assertIn(str(math.floor(threading.TIMEOUT_MAX)), problem or "")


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
