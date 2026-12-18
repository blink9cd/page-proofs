"""Grouped suite: the CLI's `--forced-colors` axis (its default, its values, and what it writes).

The engine is `_cli_fixtures.FakeEngine`, so these tests see exactly which renderings a run asks
for and what it writes. A run that names no value, or `none` alone, is the run it always was:
the same renderings in the same order under the same names, and a `report.md` that says nothing
of the axis. A run naming `active` renders it beside every mode and scripting setting, and
states it. The real engines emulate it in `test_pass_forced_colors_live.py`.
"""

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's folder on
# sys.path, and the CLI it imports adds the tool's src/, for every import after it.
from _cli_fixtures import CliCase

import contextlib
import io
import json
import unittest

import browser_pass
from pass_report import JSON_NAME, MARKDOWN_NAME
from pass_targets import Rendering

#: The scratch project's home page alone, at one fixed window.
_WINDOW = """pages = ["/"]
[[viewport]]
width = 1280
height = 800
"""

#: One engine and one mode: a matrix small enough to list whole.
_NARROW = ("--engines", "webkit", "--modes", "light")


class ForcedColorsParserTests(unittest.TestCase):
    """`--forced-colors` takes one or both values, and defaults to `none` alone."""

    def test_the_default_is_none_alone(self) -> None:
        args = browser_pass.build_parser().parse_args(["--targets", "t"])
        self.assertEqual(args.forced_colors, ["none"])

    def test_takes_both_values_in_the_order_given(self) -> None:
        args = browser_pass.build_parser().parse_args(
            ["--targets", "t", "--forced-colors", "active", "none"]
        )
        self.assertEqual(args.forced_colors, ["active", "none"])

    def test_refuses_a_value_the_axis_does_not_have(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                browser_pass.build_parser().parse_args(
                    ["--targets", "t", "--forced-colors", "high-contrast"]
                )
        self.assertEqual(caught.exception.code, 2)

    def test_help_shows_the_values_and_the_default(self) -> None:
        text = browser_pass.build_parser().format_help()
        self.assertIn("--forced-colors {none,active} [{none,active} ...]", text)
        self.assertIn("(default: ['none'])", text)


class ForcedColorsRunTests(CliCase):
    """What a run renders and writes for each value."""

    def setUp(self) -> None:
        super().setUp()
        self.targets.write_text(_WINDOW, encoding="utf-8", newline="\n")

    def _renderings(self) -> list[Rendering]:
        """The renderings the one run asked the engine for."""
        (call,) = self.engine.calls
        renderings = call["renderings"]
        assert isinstance(renderings, list)
        return renderings

    def test_a_run_naming_no_value_is_the_run_it_always_was(self) -> None:
        plain = [
            Rendering("webkit", "/", 1280, 800, "light", "on"),
            Rendering("webkit", "/", 1280, 800, "light", "off"),
        ]
        for index, named in enumerate(((), ("--forced-colors", "none"))):
            with self.subTest(named=named):
                self.engine.calls.clear()
                code, out, _ = self.run_cli(
                    "--serve",
                    str(self.site),
                    "--out",
                    str(self.root / f"runs-{index}"),
                    *_NARROW,
                    *named,
                )
                self.assertEqual(code, 0)
                self.assertEqual(self._renderings(), plain)
                self.assertEqual(
                    [r.label for r in self._renderings()],
                    [
                        "webkit / 1280x800 light scripts-on",
                        "webkit / 1280x800 light scripts-off",
                    ],
                )
                self.assertNotIn("forced", out.lower())

    def test_a_run_of_none_writes_a_report_that_says_nothing_of_the_axis(self) -> None:
        self.run_cli("--serve", str(self.site), *_NARROW)
        run_dir = self.only_run_dir()
        markdown = (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8")
        self.assertNotIn("forced", markdown.lower())
        document = json.loads((run_dir / JSON_NAME).read_text(encoding="utf-8"))
        self.assertEqual(document["facts"]["forced_colors"], ["none"])
        self.assertEqual(
            [r["forced_colors"] for r in document["renderings"]], ["none", "none"]
        )

    def test_both_values_render_and_the_facts_state_them(self) -> None:
        code, out, _ = self.run_cli(
            "--serve", str(self.site), *_NARROW, "--forced-colors", "none", "active"
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            self._renderings(),
            [
                Rendering("webkit", "/", 1280, 800, "light", "on"),
                Rendering("webkit", "/", 1280, 800, "light", "off"),
                Rendering(
                    "webkit", "/", 1280, 800, "light", "on", forced_colors="active"
                ),
                Rendering(
                    "webkit", "/", 1280, 800, "light", "off", forced_colors="active"
                ),
            ],
        )
        self.assertIn("4 renderings", out)
        run_dir = self.only_run_dir()
        markdown = (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8")
        self.assertIn("- Forced colors: none, active\n", markdown)
        document = json.loads((run_dir / JSON_NAME).read_text(encoding="utf-8"))
        self.assertEqual(document["facts"]["forced_colors"], ["none", "active"])
        self.assertEqual(
            [r["forced_colors"] for r in document["renderings"]],
            ["none", "none", "active", "active"],
        )

    def test_active_alone_renders_no_plain_rendering(self) -> None:
        self.run_cli(
            "--serve",
            str(self.site),
            *_NARROW,
            "--scripts",
            "on",
            "--forced-colors",
            "active",
        )
        self.assertEqual(
            self._renderings(),
            [
                Rendering(
                    "webkit", "/", 1280, 800, "light", "on", forced_colors="active"
                )
            ],
        )

    def test_a_finding_in_an_active_rendering_is_announced_under_its_name(self) -> None:
        self.engine.findings = {"page_overflow": ("the page is 4px wider",)}
        code, out, _ = self.run_cli(
            "--serve",
            str(self.site),
            *_NARROW,
            "--scripts",
            "on",
            "--forced-colors",
            "active",
        )
        self.assertEqual(code, 1)
        self.assertIn(
            "browser_pass: webkit / 1280x800 light forced-colors scripts-on: "
            "page_overflow",
            out,
        )


if __name__ == "__main__":
    unittest.main()
