"""Grouped suite: the CLI's `--zoom` axis (its default, its levels, and each refusal).

The engine is `_cli_fixtures.FakeEngine`, so these tests see exactly which renderings a run asks
for and what it writes. A run that names no level is the run it always was; a level above 100
renders from the targets file's `zoom_base` viewport, and without one the run is refused before
the engine is asked. The real engines zoom in `test_pass_zoom_live.py`.
"""

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's folder on
# sys.path, and the CLI it imports adds the tool's src/, for every import after it.
from _cli_fixtures import TARGETS, CliCase

import contextlib
import io
import json
import unittest

import browser_pass
from pass_report import JSON_NAME, MARKDOWN_NAME
from pass_targets import Rendering

#: The scratch project's home page alone, at its phone and at a laptop window a desktop
#: visitor zooms.
_ZOOMABLE = """pages = ["/"]
[[viewport]]
width = 390
height = 844
rotates = true

[[viewport]]
width = 1280
height = 800
zoom_base = true
"""

#: One engine, one mode, scripts on, portrait: a matrix small enough to list whole.
_NARROW = (
    "--engines",
    "webkit",
    "--orientations",
    "portrait",
    "--modes",
    "light",
    "--scripts",
    "on",
)


class ZoomParserTests(unittest.TestCase):
    """`--zoom` takes one or more whole percents, and defaults to the plain one."""

    def test_the_default_is_the_plain_level_alone(self) -> None:
        args = browser_pass.build_parser().parse_args(["--targets", "t"])
        self.assertEqual(args.zoom, [100])

    def test_takes_several_levels(self) -> None:
        args = browser_pass.build_parser().parse_args(
            ["--targets", "t", "--zoom", "100", "150", "400"]
        )
        self.assertEqual(args.zoom, [100, 150, 400])

    def test_refuses_a_level_that_is_no_zoom(self) -> None:
        for bad in ("99", "501", "1.5", "big"):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    browser_pass.build_parser().parse_args(
                        ["--targets", "t", "--zoom", bad]
                    )
                self.assertEqual(caught.exception.code, 2)

    def test_help_shows_the_default_and_the_placeholder(self) -> None:
        text = browser_pass.build_parser().format_help()
        self.assertIn("--zoom PERCENT [PERCENT ...]", text)
        self.assertIn("(default: [100])", text)


class ZoomRunTests(CliCase):
    """What a run renders and writes at each level."""

    def test_a_run_naming_no_level_is_the_run_it_always_was(self) -> None:
        self.targets.write_text(_ZOOMABLE, encoding="utf-8", newline="\n")
        code, _, _ = self.run_cli("--serve", str(self.site), *_NARROW)
        self.assertEqual(code, 0)
        (call,) = self.engine.calls
        self.assertEqual(
            call["renderings"],
            [
                Rendering("webkit", "/", 390, 844, "light", "on"),
                Rendering("webkit", "/", 1280, 800, "light", "on"),
            ],
        )
        run_dir = self.only_run_dir()
        self.assertNotIn("Zoom", (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8"))
        document = json.loads((run_dir / JSON_NAME).read_text(encoding="utf-8"))
        self.assertEqual(document["facts"]["zoom"], [100])

    def test_each_level_renders_the_zoom_base_and_the_facts_state_them(self) -> None:
        self.targets.write_text(_ZOOMABLE, encoding="utf-8", newline="\n")
        code, out, _ = self.run_cli(
            "--serve", str(self.site), *_NARROW, "--zoom", "100", "150", "200", "400"
        )
        self.assertEqual(code, 0)
        (call,) = self.engine.calls
        renderings = call["renderings"]
        assert isinstance(renderings, list)
        self.assertEqual(
            renderings,
            [
                Rendering("webkit", "/", 390, 844, "light", "on"),
                Rendering("webkit", "/", 1280, 800, "light", "on"),
                Rendering("webkit", "/", 853, 533, "light", "on", zoom=150),
                Rendering("webkit", "/", 640, 400, "light", "on", zoom=200),
                Rendering("webkit", "/", 320, 200, "light", "on", zoom=400),
            ],
        )
        self.assertIn("5 renderings", out)
        run_dir = self.only_run_dir()
        markdown = (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8")
        self.assertIn("- Zoom levels: 100%, 150%, 200%, 400%\n", markdown)
        document = json.loads((run_dir / JSON_NAME).read_text(encoding="utf-8"))
        self.assertEqual(document["facts"]["zoom"], [100, 150, 200, 400])
        self.assertEqual(
            [r["zoom"] for r in document["renderings"]], [100, 100, 150, 200, 400]
        )

    def test_a_zoomed_level_alone_renders_no_plain_viewport(self) -> None:
        self.targets.write_text(_ZOOMABLE, encoding="utf-8", newline="\n")
        self.run_cli("--serve", str(self.site), *_NARROW, "--zoom", "200")
        (call,) = self.engine.calls
        self.assertEqual(
            call["renderings"],
            [
                Rendering("webkit", "/", 640, 400, "light", "on", zoom=200),
            ],
        )

    def test_a_finding_in_a_zoomed_rendering_is_announced_with_its_level(self) -> None:
        self.targets.write_text(_ZOOMABLE, encoding="utf-8", newline="\n")
        self.engine.findings = {"page_overflow": ("the page is 4px wider",)}
        code, out, _ = self.run_cli(
            "--serve", str(self.site), *_NARROW, "--zoom", "400"
        )
        self.assertEqual(code, 1)
        self.assertIn(
            "browser_pass: webkit / 320x200 @400% light scripts-on: page_overflow", out
        )

    def test_a_level_above_plain_with_no_zoom_base_is_refused_before_the_engine(
        self,
    ) -> None:
        code, out, err = self.run_cli("--serve", str(self.site), "--zoom", "100", "150")
        self.assertEqual(code, 2)
        self.assertIn("--zoom 150", err)
        self.assertIn("zoom_base = true", err)
        self.assertEqual((out, self.engine.calls), ("", []))

    def test_a_level_that_leaves_a_zoom_base_no_pixels_is_refused_before_the_engine(
        self,
    ) -> None:
        sliver = (
            'pages = ["/"]\n[[viewport]]\nwidth = 1\nheight = 800\nzoom_base = true\n'
        )
        self.targets.write_text(sliver, encoding="utf-8", newline="\n")
        code, out, err = self.run_cli("--serve", str(self.site), "--zoom", "400")
        self.assertEqual(code, 2)
        self.assertIn("--zoom 400", err)
        self.assertIn("0x200", err)
        self.assertEqual((out, self.engine.calls), ("", []))

    def test_a_rotating_zoom_base_is_a_targets_file_this_tool_cannot_read(self) -> None:
        self.targets.write_text(
            TARGETS + "zoom_base = true\n", encoding="utf-8", newline="\n"
        )
        code, _, err = self.run_cli("--serve", str(self.site))
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)
        self.assertIn("viewport 1 rotates, so it cannot be a zoom_base", err)
        self.assertEqual(self.engine.calls, [])


if __name__ == "__main__":
    unittest.main()
