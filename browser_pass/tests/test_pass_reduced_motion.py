"""Grouped suite: a page measured as a reader asking for less motion, named in the targets file.

Every page is measured with no motion preference, as most readers' browsers send, except a
page the targets file lists under `reduced_motion`, which is measured asking for less motion.
These pin the key's parsing and refusals, the renderings it marks, the context each load opens,
the read-back that proves the page saw what was asked in each load, and the report's record.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest import mock

# First, beside this module: it puts the tool's private src/ on sys.path for every import after it.
from _late_fixtures import ROOMY_TIMEOUT, FakePage, FakeRoute, measure

import pass_checks
import pass_engine
import pass_late_load
import pass_matrix
import pass_records
import pass_reduced_motion
import pass_report
import pass_shift
import pass_targets
from pass_motion import NO_MOTION
from pass_targets import Rendering, TargetsError

_DOCUMENT: dict[str, object] = {
    "pages": ["/", "/animation"],
    "viewport": [{"width": 1280, "height": 800}],
}

_STILL = Rendering(
    "chromium", "/animation", 1280, 800, "light", "on", reduced_motion=True
)
_MOVING = Rendering("chromium", "/", 1280, 800, "light", "on")

#: What a page reports of itself when it is all that was asked.
_STATE = pass_checks.PageState(
    inner_width=1280,
    inner_height=800,
    client_width=1280,
    scripting_none=False,
    dark=False,
    landscape=True,
    reduced_motion=False,
)


def _parsed(value: object) -> pass_targets.Targets:
    """The targets document with `reduced_motion` set to `value`."""
    return pass_targets.parse_targets({**_DOCUMENT, "reduced_motion": value})


class ParseTests(unittest.TestCase):
    """The key lists pages the file measures, each once; anything else is refused naming it."""

    def test_lists_the_pages_measured_asking_for_less_motion(self) -> None:
        self.assertEqual(_parsed(["/animation"]).reduced_motion, ("/animation",))

    def test_absent_measures_every_page_with_no_preference(self) -> None:
        self.assertEqual(pass_targets.parse_targets(_DOCUMENT).reduced_motion, ())

    def test_refuses_what_is_not_a_list_of_pages(self) -> None:
        for value in ("/animation", [1], [None]):
            with self.subTest(value=value), self.assertRaises(TargetsError) as raised:
                _parsed(value)
            self.assertEqual(
                str(raised.exception),
                "reduced_motion must be a list of pages, each one pages lists",
            )

    def test_refuses_a_page_the_file_does_not_measure(self) -> None:
        with self.assertRaises(TargetsError) as raised:
            _parsed(["/blue-pill"])
        self.assertEqual(
            str(raised.exception),
            "reduced_motion holds '/blue-pill', which pages does not list",
        )

    def test_refuses_a_page_listed_twice(self) -> None:
        with self.assertRaises(TargetsError) as raised:
            _parsed(["/animation", "/animation"])
        self.assertEqual(
            str(raised.exception), "reduced_motion holds '/animation' twice"
        )


class MatrixTests(unittest.TestCase):
    """Only the listed page's renderings ask for less motion, in every engine and size."""

    def test_the_listed_page_alone_is_marked(self) -> None:
        targets = _parsed(["/animation"])
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium", "webkit"),
            orientations=("portrait",),
            modes=("light", "dark"),
            scripts=("on", "off"),
        )
        marked = {(r.page, r.reduced_motion) for r in renderings}
        self.assertEqual(marked, {("/", False), ("/animation", True)})


class ContextTests(unittest.TestCase):
    """Each load's context is opened asking for what the rendering asks."""

    def test_the_context_asks_for_reduce_or_no_preference(self) -> None:
        for rendering, asked in ((_STILL, "reduce"), (_MOVING, "no-preference")):
            with self.subTest(asked):
                browser = mock.Mock()
                pass_engine.open_context(browser, rendering)
                options = browser.new_context.call_args.kwargs
                self.assertEqual(options["reduced_motion"], asked)


class PageLoadReadBackTests(unittest.TestCase):
    """The page load proves the page saw what was asked; anything else is a fault."""

    def test_a_page_asked_for_less_motion_that_reads_reduce_is_measured(self) -> None:
        state = replace(_STATE, reduced_motion=True)
        self.assertEqual(pass_checks.emulation_faults(_STILL, state), [])

    def test_a_page_asked_for_less_motion_that_reads_no_preference_is_a_fault(
        self,
    ) -> None:
        self.assertEqual(
            pass_checks.emulation_faults(_STILL, _STATE),
            ["prefers-reduced-motion reads no-preference, asked for reduce"],
        )

    def test_a_page_with_no_preference_that_reads_reduce_is_a_fault(self) -> None:
        state = replace(_STATE, reduced_motion=True)
        self.assertEqual(
            pass_checks.emulation_faults(_MOVING, state),
            ["prefers-reduced-motion reads reduce, asked for no-preference"],
        )


class LateLoadReadBackTests(unittest.TestCase):
    """The late-script load opens a context of its own, so it proves the preference too."""

    def _measure(self, rendering: Rendering, *, reads_reduce: bool) -> tuple[str, ...]:
        """The late load of `rendering` on a page reading `reads_reduce`; its faults."""
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/swap.js"),
        )
        page.reads_reduce = reads_reduce
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure(page, timeout=ROOMY_TIMEOUT, rendering=rendering)
        return outcome.faults

    def test_a_faithful_preference_is_measured_either_way(self) -> None:
        self.assertEqual(self._measure(_STILL, reads_reduce=True), ())
        self.assertEqual(self._measure(_MOVING, reads_reduce=False), ())

    def test_a_preference_the_context_ignored_is_this_load_s_fault(self) -> None:
        self.assertEqual(
            self._measure(_STILL, reads_reduce=False),
            (
                "late_shift: prefers-reduced-motion reads no-preference, "
                "asked for reduce",
            ),
        )


def _result(rendering: Rendering) -> pass_report.RenderingResult:
    """A clean rendering of `rendering`."""
    late = pass_shift.LateShift(pass_shift.NOT_MEASURED)
    return pass_report.RenderingResult(rendering, (), {}, {}, {}, late, NO_MOTION)


class ReportTests(unittest.TestCase):
    """The record says which renderings asked for less motion, and the page names them once."""

    def test_each_rendering_s_record_names_its_preference(self) -> None:
        self.assertEqual(
            pass_records.rendering_record(_result(_STILL))["reduced_motion"], "reduce"
        )
        self.assertEqual(
            pass_records.rendering_record(_result(_MOVING))["reduced_motion"],
            "no-preference",
        )

    def test_the_facts_name_each_page_measured_asking_for_less_motion_once(
        self,
    ) -> None:
        results = [
            _result(_STILL),
            _result(replace(_STILL, engine="webkit")),
            _result(_MOVING),
        ]
        self.assertEqual(
            pass_reduced_motion.reduced_motion_lines(results),
            [
                "- Reduced motion asked for: `/animation`; "
                "every other page with no preference"
            ],
        )

    def test_a_run_asking_for_no_preference_everywhere_writes_no_line(self) -> None:
        self.assertEqual(
            pass_reduced_motion.reduced_motion_lines([_result(_MOVING)]), []
        )

    def test_the_page_a_person_reads_carries_the_line(self) -> None:
        facts = pass_report.RunFacts(
            started="20261116T000000Z",
            commit=None,
            tree_dirty=None,
            served=None,
            base_url="http://127.0.0.1:0",
            playwright="1.63.0",
            engines={"chromium": "1"},
            prove=False,
            require_csp=False,
        )
        markdown = pass_report.report_markdown([_result(_STILL)], [], facts)
        self.assertIn("- Reduced motion asked for: `/animation`", markdown)


if __name__ == "__main__":
    unittest.main()
