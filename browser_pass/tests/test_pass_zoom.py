"""Grouped suite: the zoom axis (its arithmetic, its share of the matrix, and its read-back guard).

A zoom level divides a `zoom_base` viewport and multiplies the pixel density by the same factor.
These tests pin that arithmetic, which viewports a level renders from, how a zoomed rendering is
named, keyed, and reported, the context the engine opens for one, and the guard that refuses a
rendering whose page does not read the requested size and density back. The page here is a
stand-in answering one evaluation; the real engines answer it in `test_pass_zoom_live.py`.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pass_engine  # noqa: E402 - the tool's private src/, via the insert above
import pass_matrix  # noqa: E402 - the tool's private src/, via the insert above
import pass_report  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
import pass_targets  # noqa: E402 - the tool's private src/, via the insert above
import pass_zoom  # noqa: E402 - the tool's private src/, via the insert above
from pass_digest import Box  # noqa: E402 - the tool's private src/, via the insert above
from pass_motion import NO_MOTION  # noqa: E402 - the tool's private src/
from pass_targets import Rendering, Viewport  # noqa: E402 - the tool's private src/

_BASE_URL = "http://127.0.0.1:8123"

#: A phone that turns, and a laptop window marked as the one a desktop visitor zooms.
_DOCUMENT: dict[str, object] = {
    "pages": ["/"],
    "viewport": [
        {"width": 390, "height": 844, "rotates": True},
        {"width": 1280, "height": 800, "zoom_base": True},
    ],
}

_PLAIN = Rendering("chromium", "/", 853, 533, "light", "on")
_ZOOMED = Rendering("chromium", "/", 853, 533, "light", "on", zoom=150)

#: A faithful read-back of everything but the zoom, for `_ZOOMED`.
_READ_BACK = {
    "innerWidth": 853,
    "innerHeight": 533,
    "clientWidth": 853,
    "scriptingNone": False,
    "dark": False,
    "landscape": True,
    "reducedMotion": False,
}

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
    """Stands in for a page: answers the zoom read-back with `read`, counting each asking."""

    def __init__(self, read: object) -> None:
        """`read` is what the page says of its own width, height, and density."""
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
        digest={"body>main:1": Box(True, 0.0, 0.0, 853.0, 100.0, 16.0)},
        late_shift=pass_shift.LateShift(pass_shift.MEASURED),
        motion=NO_MOTION,
    )


class ArithmeticTests(unittest.TestCase):
    """A level divides the viewport and multiplies the density by the same factor."""

    def test_the_ruled_levels_of_a_laptop_window(self) -> None:
        for level, size, density in (
            (150, (853, 533), 1.5),
            (200, (640, 400), 2),
            (400, (320, 200), 4),
        ):
            with self.subTest(level=level):
                self.assertEqual(pass_zoom.zoomed_size(1280, 800, level), size)
                self.assertEqual(pass_zoom.scale_factor(level), density)

    def test_a_half_pixel_rounds_up_never_to_the_even_neighbor(self) -> None:
        # 5 * 100 / 200 is 2.5, which Python's own round() would take down to 2.
        self.assertEqual(pass_zoom.zoomed_size(5, 7, 200), (3, 4))

    def test_the_plain_level_is_the_viewport_at_a_whole_density_of_one(self) -> None:
        self.assertEqual(
            pass_zoom.zoomed_size(1280, 800, pass_zoom.PLAIN_ZOOM), (1280, 800)
        )
        density = pass_zoom.scale_factor(pass_zoom.PLAIN_ZOOM)
        self.assertEqual(density, 1)
        # A whole number, so the plain context is asked for exactly what it always was.
        self.assertIsInstance(density, int)

    def test_the_bounds_are_plain_and_what_a_browser_allows(self) -> None:
        self.assertEqual((pass_zoom.PLAIN_ZOOM, pass_zoom.MAX_ZOOM), (100, 500))


class SizesTests(unittest.TestCase):
    """Which sizes each level renders: every viewport plain, a zoom base alone above it."""

    _VIEWPORTS = (
        Viewport(390, 844, True),
        Viewport(760, 1024, False),
        Viewport(1280, 800, False, zoom_base=True),
    )
    _PLAIN_SIZES = ((390, 844), (760, 1024), (1280, 800))

    def test_the_plain_level_is_every_plain_size(self) -> None:
        self.assertEqual(
            pass_zoom.zoom_sizes(self._VIEWPORTS, (100,), self._PLAIN_SIZES),
            [(390, 844, 100), (760, 1024, 100), (1280, 800, 100)],
        )

    def test_a_level_above_plain_renders_from_the_zoom_bases_alone(self) -> None:
        self.assertEqual(
            pass_zoom.zoom_sizes(self._VIEWPORTS, (150, 400), self._PLAIN_SIZES),
            [(853, 533, 150), (320, 200, 400)],
        )

    def test_levels_run_in_the_order_given_each_size_once(self) -> None:
        twice = (*self._VIEWPORTS, Viewport(1280, 800, False, zoom_base=True))
        self.assertEqual(
            pass_zoom.zoom_sizes(twice, (200, 100, 200), ((1280, 800),)),
            [(640, 400, 200), (1280, 800, 100)],
        )

    def test_a_level_above_plain_with_no_zoom_base_cannot_run(self) -> None:
        no_base = self._VIEWPORTS[:2]
        refusal = pass_zoom.unzoomable(no_base, (100, 150, 200))
        assert refusal is not None
        self.assertIn("--zoom 150 200", refusal)
        self.assertIn("zoom_base = true", refusal)

    def test_a_base_a_level_divides_to_no_pixels_cannot_run(self) -> None:
        # 1px at 400% is a quarter of a pixel, which rounds to none: no engine has a
        # viewport of no width, so the level is refused before one is asked for it.
        for base, level, left in (
            (Viewport(1, 800, False, zoom_base=True), 400, "0x200"),
            (Viewport(1280, 2, False, zoom_base=True), 500, "256x0"),
        ):
            with self.subTest(level=level):
                refusal = pass_zoom.unzoomable((*self._VIEWPORTS, base), (100, level))
                assert refusal is not None
                self.assertIn(f"--zoom {level}", refusal)
                self.assertIn(f"{base.width}x{base.height}", refusal)
                self.assertIn(left, refusal)

    def test_the_smallest_base_a_level_leaves_a_pixel_of_can_run(self) -> None:
        # 2px at 400% is half a pixel, and a half rounds up to one.
        base = Viewport(2, 2, False, zoom_base=True)
        self.assertEqual(pass_zoom.zoomed_size(2, 2, 400), (1, 1))
        self.assertIsNone(pass_zoom.unzoomable((base,), (400,)))

    def test_the_plain_level_needs_no_zoom_base(self) -> None:
        self.assertIsNone(pass_zoom.unzoomable(self._VIEWPORTS[:2], (100,)))

    def test_a_zoom_base_makes_every_level_runnable(self) -> None:
        self.assertIsNone(pass_zoom.unzoomable(self._VIEWPORTS, (100, 150, 400)))


class TargetsTests(unittest.TestCase):
    """`zoom_base` in a `[[viewport]]` table, and the matrix a run's levels expand to."""

    def test_a_fixed_viewport_may_be_a_zoom_base(self) -> None:
        targets = pass_targets.parse_targets(_DOCUMENT)
        self.assertEqual(
            targets.viewports,
            (Viewport(390, 844, True), Viewport(1280, 800, False, zoom_base=True)),
        )
        self.assertIs(targets.viewports[0].zoom_base, False)

    def test_refuses_a_zoom_base_that_is_not_true_or_false(self) -> None:
        document = {
            **_DOCUMENT,
            "viewport": [{"width": 1280, "height": 800, "zoom_base": 1}],
        }
        with self.assertRaisesRegex(
            pass_targets.TargetsError, "viewport 1 zoom_base must be true or false"
        ):
            pass_targets.parse_targets(document)

    def test_refuses_a_zoom_base_on_a_rotating_viewport(self) -> None:
        phone = {"width": 390, "height": 844, "rotates": True, "zoom_base": True}
        with self.assertRaisesRegex(
            pass_targets.TargetsError, "viewport 1 rotates, so it cannot be a zoom_base"
        ):
            pass_targets.parse_targets({**_DOCUMENT, "viewport": [phone]})

    def test_the_default_matrix_is_the_plain_one(self) -> None:
        targets = pass_targets.parse_targets(_DOCUMENT)
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light",),
            scripts=("on",),
        )
        self.assertEqual(
            renderings,
            [
                Rendering("chromium", "/", 390, 844, "light", "on"),
                Rendering("chromium", "/", 1280, 800, "light", "on"),
            ],
        )
        self.assertEqual({r.zoom for r in renderings}, {100})

    def test_each_level_adds_the_zoom_base_at_its_zoomed_size(self) -> None:
        targets = pass_targets.parse_targets(_DOCUMENT)
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium", "webkit"),
            orientations=("portrait",),
            modes=("light",),
            scripts=("on",),
            zoom=(100, 150, 400),
        )
        chromium = [
            Rendering("chromium", "/", 390, 844, "light", "on"),
            Rendering("chromium", "/", 1280, 800, "light", "on"),
            Rendering("chromium", "/", 853, 533, "light", "on", zoom=150),
            Rendering("chromium", "/", 320, 200, "light", "on", zoom=400),
        ]
        self.assertEqual(renderings[:4], chromium)
        # Engine outermost still: one browser launch serves a contiguous run.
        self.assertEqual({r.engine for r in renderings[4:]}, {"webkit"})
        self.assertEqual(len(renderings), 8)

    def test_a_state_is_zoomed_as_its_page_is(self) -> None:
        state = {"name": "opened", "page": "/", "actions": [{"click": "#open"}]}
        targets = pass_targets.parse_targets({**_DOCUMENT, "state": [state]})
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light",),
            scripts=("on", "off"),
            zoom=(200,),
        )
        self.assertEqual(
            [(r.state, r.scripts, r.width, r.height, r.zoom) for r in renderings],
            [
                (None, "on", 640, 400, 200),
                (None, "off", 640, 400, 200),
                ("opened", "on", 640, 400, 200),
            ],
        )


class NamingTests(unittest.TestCase):
    """A zoomed rendering's name and key carry its level; a plain one's are as they were."""

    def test_a_plain_rendering_keeps_its_name(self) -> None:
        self.assertEqual(_PLAIN.label, "chromium / 853x533 light scripts-on")
        self.assertEqual(pass_zoom.zoom_suffix(100), "")

    def test_a_zoomed_rendering_is_named_with_its_level(self) -> None:
        self.assertEqual(_ZOOMED.label, "chromium / 853x533 @150% light scripts-on")
        self.assertEqual(pass_zoom.zoom_suffix(150), " @150%")

    def test_a_zoomed_state_is_named_with_both(self) -> None:
        opened = Rendering("webkit", "/", 320, 200, "dark", "on", "opened", 400)
        self.assertEqual(
            opened.label, "webkit / [opened] 320x200 @400% dark scripts-on"
        )

    def test_the_level_is_in_the_cross_engine_key(self) -> None:
        self.assertEqual(_ZOOMED.key, ("/", None, 853, 533, "light", "on", 150, "none"))
        self.assertNotEqual(_ZOOMED.key, _PLAIN.key)


class ReadBackTests(unittest.TestCase):
    """The guard: a zoomed rendering's page must read back the size and density asked for."""

    def test_a_plain_rendering_is_not_asked(self) -> None:
        page = _Page(None)
        self.assertEqual(pass_zoom.zoom_faults(page, _PLAIN), [])
        self.assertEqual(page.asked, [])

    def test_a_faithful_read_back_is_no_fault(self) -> None:
        page = _Page([853, 533, 1.5])
        self.assertEqual(pass_zoom.zoom_faults(page, _ZOOMED), [])
        (asked,) = page.asked
        for read in ("innerWidth", "innerHeight", "devicePixelRatio"):
            self.assertIn(f"window.{read}", asked)

    def test_a_density_within_float_noise_is_no_fault(self) -> None:
        self.assertEqual(
            pass_zoom.zoom_faults(_Page([853, 533, 1.5000001]), _ZOOMED), []
        )

    def test_the_neighboring_whole_percent_densities_are_faults(self) -> None:
        # 151% and 149% are the nearest levels a run could have asked for instead: the
        # tolerance is room for a float's rounding, and far short of either.
        for shown in (1.51, 1.49):
            with self.subTest(shown=shown):
                self.assertEqual(
                    pass_zoom.zoom_faults(_Page([853, 533, shown]), _ZOOMED),
                    [
                        f"zoom 150%: the page reads 853x533 at density {shown:g}, "
                        "asked for 853x533 at density 1.5"
                    ],
                )

    def test_a_density_the_engine_ignored_is_a_fault(self) -> None:
        self.assertEqual(
            pass_zoom.zoom_faults(_Page([853, 533, 1]), _ZOOMED),
            [
                "zoom 150%: the page reads 853x533 at density 1, "
                "asked for 853x533 at density 1.5"
            ],
        )

    def test_a_size_the_page_does_not_report_is_a_fault(self) -> None:
        for read in ([1280, 533, 1.5], [853, 800, 1.5]):
            with self.subTest(read=read):
                (fault,) = pass_zoom.zoom_faults(_Page(read), _ZOOMED)
                self.assertIn(f"reads {read[0]}x{read[1]} at density 1.5", fault)

    def test_a_read_back_of_the_wrong_shape_is_a_fault(self) -> None:
        for read in (None, [853, 533], [853, 533, "1.5"], [True, 533, 1.5], "853"):
            with self.subTest(read=read):
                (fault,) = pass_zoom.zoom_faults(_Page(read), _ZOOMED)
                self.assertEqual(
                    fault,
                    f"zoom 150%: the page's read-back is {read!r}, "
                    "not a width, a height, and a density",
                )


class EngineTests(unittest.TestCase):
    """The engine opens a zoomed context, and measures nothing past a read-back that disagrees."""

    def test_a_zoomed_context_is_the_divided_viewport_at_the_multiplied_density(
        self,
    ) -> None:
        browser = mock.Mock()
        pass_engine.open_context(browser, _ZOOMED)
        options = browser.new_context.call_args.kwargs
        self.assertEqual(options["viewport"], {"width": 853, "height": 533})
        self.assertEqual(options["device_scale_factor"], 1.5)

    def test_a_plain_context_is_still_density_one(self) -> None:
        browser = mock.Mock()
        pass_engine.open_context(browser, _PLAIN)
        density = browser.new_context.call_args.kwargs["device_scale_factor"]
        self.assertEqual((density, type(density)), (1, int))

    def _measure(self, read: object) -> tuple[pass_report.RenderingResult, list[str]]:
        """`measure` of `_ZOOMED` on a page reading `read` back; the result, and each probe run."""
        probed: list[str] = []

        def probe(page: object, operation: str, **extra: object) -> object:
            probed.append(operation)
            return _READ_BACK

        page = mock.Mock()
        page.evaluate.return_value = read
        with (
            mock.patch.object(pass_engine, "probe", probe),
            mock.patch.object(pass_engine, "_settle", return_value=(True, NO_MOTION)),
        ):
            result = pass_engine.measure(
                page,
                pass_engine.Listeners(page, _BASE_URL),
                _ZOOMED,
                _BASE_URL,
                timeout=1.0,
                prove=True,
            )
        return result, probed

    def test_a_zoom_the_engine_ignored_is_an_instrument_fault_not_a_measurement(
        self,
    ) -> None:
        result, probed = self._measure([853, 533, 1])
        self.assertEqual(
            result.faults,
            (
                "zoom 150%: the page reads 853x533 at density 1, "
                "asked for 853x533 at density 1.5",
            ),
        )
        self.assertEqual(
            (result.findings, result.verdicts, result.digest), ({}, {}, {})
        )
        # Read back, and nothing after it: no detector, no digest, no plant.
        self.assertEqual(probed, ["state"])
        self.assertEqual(pass_report.exit_code([result]), 2)


class ReportTests(unittest.TestCase):
    """The report states the levels run, and pairs a zoomed rendering only with its like."""

    def test_the_levels_run_are_read_off_the_renderings_in_order(self) -> None:
        webkit = Rendering("webkit", "/", 853, 533, "light", "on", zoom=150)
        self.assertEqual(pass_zoom.levels_run([_PLAIN, _ZOOMED, webkit]), (100, 150))
        self.assertEqual(pass_zoom.levels_run([]), ())

    def test_a_plain_run_s_report_has_no_zoom_line(self) -> None:
        self.assertEqual(pass_zoom.zoom_lines((100,)), [])
        markdown = pass_report.report_markdown([_result(_PLAIN)], [], _FACTS)
        self.assertNotIn("Zoom", markdown)
        self.assertEqual(_FACTS.zoom, (100,))

    def test_a_zoomed_run_s_facts_state_its_levels(self) -> None:
        self.assertEqual(
            pass_zoom.zoom_lines((100, 150, 400)), ["- Zoom levels: 100%, 150%, 400%"]
        )
        facts = pass_report.RunFacts(**{**vars(_FACTS), "zoom": (100, 150)})
        results = [_result(_PLAIN), _result(_ZOOMED)]
        markdown = pass_report.report_markdown(results, [], facts)
        self.assertIn("\n- Zoom levels: 100%, 150%\n", markdown)
        document = json.loads(
            json.dumps(pass_report.report_document(results, [], facts))
        )
        self.assertEqual(document["facts"]["zoom"], [100, 150])
        self.assertEqual([r["zoom"] for r in document["renderings"]], [100, 150])

    def test_a_finding_names_the_zoomed_rendering_it_was_found_in(self) -> None:
        found = pass_report.RenderingResult(
            **{
                **vars(_result(_ZOOMED)),
                "findings": {
                    "page_overflow": ("the page is 4px wider than the viewport",)
                },
            }
        )
        markdown = pass_report.report_markdown([found], [], _FACTS)
        self.assertIn(
            "1 rendering: chromium / 853x533 @150% light scripts-on", markdown
        )

    def test_a_zoomed_rendering_is_compared_only_with_the_same_level(self) -> None:
        webkit_zoomed = Rendering("webkit", "/", 853, 533, "light", "on", zoom=150)
        webkit_plain = Rendering("webkit", "/", 853, 533, "light", "on")
        results = [_result(_ZOOMED), _result(webkit_plain), _result(webkit_zoomed)]
        (comparison,) = pass_report.cross_engine(results, reference="chromium")
        self.assertEqual(comparison.key, _ZOOMED.key)
        document = pass_report.report_document(results, [comparison], _FACTS)
        (record,) = json.loads(json.dumps(document))["cross_engine"]
        self.assertEqual((record["width"], record["zoom"]), (853, 150))


if __name__ == "__main__":
    unittest.main()
