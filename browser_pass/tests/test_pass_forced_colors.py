"""Grouped suite: the forced-colors axis (its share of the matrix, its names, and its guard).

Forced colors is the engine's own emulation, asked of the browser context, and a rendering
with it `active` is named and keyed for it while one with `none` is exactly the rendering it
always was. These tests pin the axis's values, the matrix a run's values expand to, the
guard that refuses a page that does not read the value asked for back, its second half, which
refuses a page whose author color the engine did not replace (or replaced unasked), which
renderings each half asks, and what the report says. The page here is a stand-in answering
one evaluation.
The engine's wiring of the guard into both loads is `test_pass_forced_colors_engine.py`'s,
and the real engines answer it in `test_pass_forced_colors_live.py`.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pass_forced_colors  # noqa: E402 - the tool's private src/, via the insert above
import pass_matrix  # noqa: E402 - the tool's private src/, via the insert above
import pass_report  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
import pass_targets  # noqa: E402 - the tool's private src/, via the insert above
from pass_digest import Box  # noqa: E402 - the tool's private src/, via the insert above
from pass_motion import NO_MOTION  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/

_BASE_URL = "http://127.0.0.1:8123"

_DOCUMENT: dict[str, object] = {
    "pages": ["/"],
    "viewport": [{"width": 1280, "height": 800, "zoom_base": True}],
}

_PLAIN = Rendering("chromium", "/", 1280, 800, "light", "on")
_ACTIVE = Rendering("chromium", "/", 1280, 800, "light", "on", forced_colors="active")

_READS_NONE = "forced-colors reads none, asked for active"
_READS_ACTIVE = "forced-colors reads active, asked for none"

#: The color the palette probe's element asks for, and one a forced palette puts in its place.
_AUTHORED = "rgb(1, 2, 3)"
_FORCED = "rgb(255, 255, 255)"

_NOT_REPLACED = "forced-colors: the query matches but an author color was not replaced"

_FACTS = pass_report.RunFacts(
    started="20261116T120000Z",
    commit="abc1234",
    tree_dirty=False,
    served="src",
    base_url=_BASE_URL,
    playwright="1.63.0",
    engines={"chromium": "153.0", "webkit": "26.6"},
    prove=False,
    require_csp=False,
)


class _Page:
    """Stands in for a page: answers the forced-colors read-back, counting each asking."""

    def __init__(self, read: object) -> None:
        """`read` is what the page says of `(forced-colors: active)`."""
        self._read = read
        self.asked: list[str] = []

    def evaluate(self, expression: str) -> object:
        """The scripted read-back, whatever was evaluated."""
        self.asked.append(expression)
        return self._read


def _result(rendering: Rendering) -> pass_report.RenderingResult:
    """A clean result for `rendering`."""
    return pass_report.RenderingResult(
        rendering=rendering,
        faults=(),
        findings={},
        verdicts={},
        digest={"body>main:1": Box(True, 0.0, 0.0, 1280.0, 100.0, 16.0)},
        late_shift=pass_shift.LateShift(pass_shift.MEASURED),
        motion=NO_MOTION,
    )


class ValuesTests(unittest.TestCase):
    """The axis's two values, and what each asks of the browser context."""

    def test_the_values_are_none_then_active_and_none_is_the_default(self) -> None:
        self.assertEqual(pass_forced_colors.FORCED_COLORS, ("none", "active"))
        self.assertEqual(pass_forced_colors.NO_FORCED_COLORS, "none")
        self.assertEqual(_PLAIN.forced_colors, "none")

    def test_each_value_is_the_engine_s_own_emulation_option(self) -> None:
        self.assertEqual(pass_forced_colors.emulation("none"), "none")
        self.assertEqual(pass_forced_colors.emulation("active"), "active")

    def test_a_value_the_axis_does_not_have_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "'high-contrast' is not one of"):
            pass_forced_colors.emulation("high-contrast")


class MatrixTests(unittest.TestCase):
    """The matrix a run's values expand to: every value, between the mode and the scripting."""

    def setUp(self) -> None:
        self.targets = pass_targets.parse_targets(_DOCUMENT)

    def test_the_default_matrix_is_the_one_it_always_was(self) -> None:
        renderings = pass_matrix.expand_matrix(
            self.targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light", "dark"),
            scripts=("on", "off"),
        )
        self.assertEqual(
            renderings,
            [
                Rendering("chromium", "/", 1280, 800, "light", "on"),
                Rendering("chromium", "/", 1280, 800, "light", "off"),
                Rendering("chromium", "/", 1280, 800, "dark", "on"),
                Rendering("chromium", "/", 1280, 800, "dark", "off"),
            ],
        )
        self.assertEqual({r.forced_colors for r in renderings}, {"none"})

    def test_every_listed_value_runs_in_every_mode_and_scripting(self) -> None:
        renderings = pass_matrix.expand_matrix(
            self.targets,
            engines=("chromium", "webkit"),
            orientations=("portrait",),
            modes=("light", "dark"),
            scripts=("on", "off"),
            forced_colors=("none", "active"),
        )
        self.assertEqual(
            [(r.mode, r.forced_colors, r.scripts) for r in renderings[:8]],
            [
                ("light", "none", "on"),
                ("light", "none", "off"),
                ("light", "active", "on"),
                ("light", "active", "off"),
                ("dark", "none", "on"),
                ("dark", "none", "off"),
                ("dark", "active", "on"),
                ("dark", "active", "off"),
            ],
        )
        # Engine outermost still: one browser launch serves a contiguous run.
        self.assertEqual({r.engine for r in renderings[8:]}, {"webkit"})
        self.assertEqual(len(renderings), 16)

    def test_a_value_listed_twice_runs_once(self) -> None:
        renderings = pass_matrix.expand_matrix(
            self.targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light",),
            scripts=("on",),
            forced_colors=("active", "none", "active", "none"),
        )
        self.assertEqual([r.forced_colors for r in renderings], ["active", "none"])

    def test_it_combines_with_a_zoom_level_and_a_state(self) -> None:
        state = {"name": "opened", "page": "/", "actions": [{"click": "#open"}]}
        targets = pass_targets.parse_targets({**_DOCUMENT, "state": [state]})
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light",),
            scripts=("on", "off"),
            zoom=(200,),
            forced_colors=("active",),
        )
        self.assertEqual(
            [
                (r.state, r.scripts, r.width, r.zoom, r.forced_colors)
                for r in renderings
            ],
            [
                (None, "on", 640, 200, "active"),
                (None, "off", 640, 200, "active"),
                ("opened", "on", 640, 200, "active"),
            ],
        )


class NamingTests(unittest.TestCase):
    """An active rendering's name and key carry it; a `none` one's name is as it was."""

    def test_a_none_rendering_keeps_its_name(self) -> None:
        self.assertEqual(_PLAIN.label, "chromium / 1280x800 light scripts-on")
        self.assertEqual(pass_forced_colors.forced_colors_suffix("none"), "")

    def test_an_active_rendering_is_named_for_it_after_its_mode(self) -> None:
        self.assertEqual(
            _ACTIVE.label, "chromium / 1280x800 light forced-colors scripts-on"
        )
        self.assertEqual(
            pass_forced_colors.forced_colors_suffix("active"), " forced-colors"
        )

    def test_an_active_zoomed_state_is_named_with_all_three(self) -> None:
        opened = Rendering(
            "webkit", "/", 320, 200, "dark", "on", "opened", 400, "active"
        )
        self.assertEqual(
            opened.label,
            "webkit / [opened] 320x200 @400% dark forced-colors scripts-on",
        )

    def test_the_value_is_in_the_cross_engine_key(self) -> None:
        self.assertEqual(
            _ACTIVE.key, ("/", None, 1280, 800, "light", "on", 100, "active")
        )
        self.assertEqual(_PLAIN.key, ("/", None, 1280, 800, "light", "on", 100, "none"))


class ReadBackTests(unittest.TestCase):
    """The guard: the page must read back the value asked for, whichever it was."""

    def test_an_active_rendering_reading_active_is_no_fault(self) -> None:
        page = _Page(True)
        faults = pass_forced_colors.forced_colors_faults(page, _ACTIVE, in_play=True)
        self.assertEqual(faults, [])
        (asked,) = page.asked
        self.assertIn('matchMedia("(forced-colors: active)").matches', asked)

    def test_an_active_rendering_the_engine_ignored_is_a_fault(self) -> None:
        self.assertEqual(
            pass_forced_colors.forced_colors_faults(
                _Page(False), _ACTIVE, in_play=True
            ),
            [_READS_NONE],
        )

    def test_an_active_rendering_is_asked_even_when_the_run_was_not_said_to_be(
        self,
    ) -> None:
        # A caller rendering one active rendering on its own has claimed the emulation.
        self.assertEqual(
            pass_forced_colors.forced_colors_faults(
                _Page(False), _ACTIVE, in_play=False
            ),
            [_READS_NONE],
        )

    def test_a_none_rendering_reading_active_is_as_wrong_as_the_reverse(self) -> None:
        self.assertEqual(
            pass_forced_colors.forced_colors_faults(_Page(True), _PLAIN, in_play=True),
            [_READS_ACTIVE],
        )
        self.assertEqual(
            pass_forced_colors.forced_colors_faults(_Page(False), _PLAIN, in_play=True),
            [],
        )

    def test_a_none_rendering_of_a_run_without_the_axis_is_not_asked(self) -> None:
        page = _Page(None)
        self.assertEqual(
            pass_forced_colors.forced_colors_faults(page, _PLAIN, in_play=False), []
        )
        self.assertEqual(page.asked, [])

    def test_a_read_back_that_is_not_true_or_false_is_a_fault(self) -> None:
        for read in (None, 1, "true", [True]):
            with self.subTest(read=read):
                self.assertEqual(
                    pass_forced_colors.forced_colors_faults(
                        _Page(read), _ACTIVE, in_play=True
                    ),
                    [
                        f"forced-colors: the page's read-back is {read!r}, "
                        "not true or false"
                    ],
                )

    def test_the_axis_is_in_play_once_any_rendering_is_active(self) -> None:
        self.assertIs(pass_forced_colors.in_play([_PLAIN, _ACTIVE]), True)
        self.assertIs(pass_forced_colors.in_play([_PLAIN]), False)
        self.assertIs(pass_forced_colors.in_play([]), False)


class PaletteTests(unittest.TestCase):
    """The guard's second half: an author color is replaced when asked, and only then."""

    def _faults(
        self, read: object, rendering: Rendering, *, in_play: bool
    ) -> list[str]:
        """The palette faults of `rendering` on a page whose probe element reads `read`."""
        return pass_forced_colors.palette_faults(
            _Page(read), rendering, in_play=in_play
        )

    def test_an_active_rendering_whose_author_color_was_replaced_is_no_fault(
        self,
    ) -> None:
        page = _Page(_FORCED)
        self.assertEqual(
            pass_forced_colors.palette_faults(page, _ACTIVE, in_play=True), []
        )
        (asked,) = page.asked
        # The recipe: a transient element whose own declarations no page rule outranks,
        # appended to the root, read, and removed whatever the read did.
        for part in (
            'document.createElement("span")',
            '"important"',
            '"forced-color-adjust", "auto"',
            f'"color", "{_AUTHORED}"',
            '"position", "fixed"',
            '"visibility", "hidden"',
            "document.documentElement.appendChild",
            "getComputedStyle",
            "finally",
            ".remove()",
        ):
            with self.subTest(part=part):
                self.assertIn(part, asked)

    def test_an_active_rendering_whose_author_color_stands_is_a_fault(self) -> None:
        # The pinned WebKit's answer: the query matches, and no palette is forced.
        self.assertEqual(
            self._faults(_AUTHORED, _ACTIVE, in_play=True), [_NOT_REPLACED]
        )

    def test_any_color_but_the_authored_one_passes_whatever_the_palette(self) -> None:
        # Never compared with a palette color: a hostile page's own red is still a change.
        for read in ("rgb(255, 0, 0)", "rgb(0, 0, 0)", "canvastext"):
            with self.subTest(read=read):
                self.assertEqual(self._faults(read, _ACTIVE, in_play=True), [])

    def test_an_active_rendering_is_asked_even_when_the_run_was_not_said_to_be(
        self,
    ) -> None:
        self.assertEqual(
            self._faults(_AUTHORED, _ACTIVE, in_play=False), [_NOT_REPLACED]
        )

    def test_a_none_rendering_keeps_the_authored_color_exactly(self) -> None:
        self.assertEqual(self._faults(_AUTHORED, _PLAIN, in_play=True), [])
        self.assertEqual(
            self._faults(_FORCED, _PLAIN, in_play=True),
            [
                "forced-colors: the query does not match but an author color reads "
                f"{_FORCED}, not {_AUTHORED}"
            ],
        )

    def test_a_none_rendering_of_a_run_without_the_axis_is_not_asked(self) -> None:
        page = _Page(None)
        self.assertEqual(
            pass_forced_colors.palette_faults(page, _PLAIN, in_play=False), []
        )
        self.assertEqual(page.asked, [])

    def test_a_read_that_is_not_a_color_is_a_fault(self) -> None:
        for rendering in (_ACTIVE, _PLAIN):
            for read in (None, True, 3, ["rgb(1, 2, 3)"]):
                with self.subTest(rendering=rendering.label, read=read):
                    self.assertEqual(
                        self._faults(read, rendering, in_play=True),
                        [
                            "forced-colors: the page's color read-back is "
                            f"{read!r}, not a color"
                        ],
                    )


class ReportTests(unittest.TestCase):
    """The report states the axis only when `active` ran, and pairs like with like."""

    def test_the_values_run_are_read_off_the_renderings_in_order(self) -> None:
        webkit = Rendering("webkit", "/", 1280, 800, "light", "on")
        self.assertEqual(
            pass_forced_colors.values_run([_ACTIVE, _PLAIN, webkit]),
            ("active", "none"),
        )
        self.assertEqual(pass_forced_colors.values_run([]), ())

    def test_a_run_of_none_alone_has_no_forced_colors_line(self) -> None:
        self.assertEqual(pass_forced_colors.forced_colors_lines(("none",)), [])
        self.assertEqual(pass_forced_colors.forced_colors_lines(()), [])
        markdown = pass_report.report_markdown([_result(_PLAIN)], [], _FACTS)
        self.assertNotIn("forced", markdown.lower())
        self.assertEqual(_FACTS.forced_colors, ("none",))

    def test_a_run_with_active_states_the_values_it_ran(self) -> None:
        self.assertEqual(
            pass_forced_colors.forced_colors_lines(("none", "active")),
            ["- Forced colors: none, active"],
        )
        self.assertEqual(
            pass_forced_colors.forced_colors_lines(("active",)),
            ["- Forced colors: active"],
        )
        facts = pass_report.RunFacts(
            **{**vars(_FACTS), "forced_colors": ("none", "active")}
        )
        results = [_result(_PLAIN), _result(_ACTIVE)]
        markdown = pass_report.report_markdown(results, [], facts)
        self.assertIn("\n- Forced colors: none, active\n", markdown)
        document = json.loads(
            json.dumps(pass_report.report_document(results, [], facts))
        )
        self.assertEqual(document["facts"]["forced_colors"], ["none", "active"])
        self.assertEqual(
            [r["forced_colors"] for r in document["renderings"]], ["none", "active"]
        )

    def test_a_finding_names_the_active_rendering_it_was_found_in(self) -> None:
        found = pass_report.RenderingResult(
            **{
                **vars(_result(_ACTIVE)),
                "findings": {
                    "page_overflow": ("the page is 4px wider than the viewport",)
                },
            }
        )
        markdown = pass_report.report_markdown([found], [], _FACTS)
        self.assertIn(
            "1 rendering: chromium / 1280x800 light forced-colors scripts-on",
            markdown,
        )

    def test_an_active_rendering_is_compared_only_with_an_active_one(self) -> None:
        webkit_active = Rendering(
            "webkit", "/", 1280, 800, "light", "on", forced_colors="active"
        )
        webkit_none = Rendering("webkit", "/", 1280, 800, "light", "on")
        results = [_result(_ACTIVE), _result(webkit_none), _result(webkit_active)]
        (comparison,) = pass_report.cross_engine(results, reference="chromium")
        self.assertEqual(comparison.key, _ACTIVE.key)
        document = pass_report.report_document(results, [comparison], _FACTS)
        (record,) = json.loads(json.dumps(document))["cross_engine"]
        self.assertEqual((record["zoom"], record["forced_colors"]), (100, "active"))


if __name__ == "__main__":
    unittest.main()
