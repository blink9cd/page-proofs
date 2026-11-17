"""Grouped suite: the forced-colors guard as the engine wires it into both of its loads.

`test_pass_forced_colors.py` pins the guard itself. These tests pin where the engine applies
it: the context it opens for each value, the page load measuring nothing past a read-back that
disagrees, the palette probe run only once the detectors and the digest are read and before
any plant, a rendering it refuses discarded, `run_matrix` telling every rendering whether the
run renders forced colors anywhere (so a `none` rendering beside an active one is held to
`none`), `render` handing that word to both loads, and the late-script load refusing in its
own context as the page load does in its own, its palette probe after its shift record. The
pages are stand-ins; the real engines are `test_pass_forced_colors_live.py`'s.
"""

from __future__ import annotations

import contextlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_engine  # noqa: E402 - the tool's private src/, via the insert above
import pass_late_load  # noqa: E402 - the tool's private src/, via the insert above
import pass_report  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
from _late_fixtures import (  # noqa: E402 - beside this file, after the insert
    ROOMY_TIMEOUT,
    FakePage,
    FakeRoute,
)
from _late_fixtures import measure as measure_late  # noqa: E402 - beside this file
from pass_motion import NO_MOTION  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/

_BASE_URL = "http://127.0.0.1:8123"

_PLAIN = Rendering("chromium", "/", 1280, 800, "light", "on")
_ACTIVE = Rendering("chromium", "/", 1280, 800, "light", "on", forced_colors="active")

#: A faithful read-back of everything but forced colors, for both renderings above.
_STATE_RECORD = {
    "innerWidth": 1280,
    "innerHeight": 800,
    "clientWidth": 1280,
    "scriptingNone": False,
    "dark": False,
    "landscape": True,
    "reducedMotion": False,
}

#: What the probe answers each operation the page load asks, on a page with nothing to find.
_RECORDS: dict[str, object] = {
    "state": _STATE_RECORD,
    "layout": {
        "overflow": 0,
        "pastRightEdge": [],
        "hiddenRendered": [],
        "smallTargets": [],
    },
    "digest": [],
}

_READS_NONE = "forced-colors reads none, asked for active"
_READS_ACTIVE = "forced-colors reads active, asked for none"

#: The color the palette probe's element asks for, and one a forced palette puts in its place.
_AUTHORED = "rgb(1, 2, 3)"
_FORCED = "rgb(255, 255, 255)"

_NOT_REPLACED = "forced-colors: the query matches but an author color was not replaced"
_REPLACED = (
    "forced-colors: the query does not match but an author color reads "
    f"{_FORCED}, not {_AUTHORED}"
)


def _half(expression: str) -> str:
    """Which half of the guard `expression` asks: the media `query`, or the probe's `color`."""
    return "color" if "getComputedStyle" in expression else "query"


def _result(rendering: Rendering) -> pass_report.RenderingResult:
    """A clean result for `rendering`, its late-script load not yet run."""
    late = pass_shift.LateShift(pass_shift.NOT_MEASURED)
    return pass_report.RenderingResult(rendering, (), {}, {}, {}, late, NO_MOTION)


class EngineTests(unittest.TestCase):
    """The engine asks the context for the value, and measures nothing past a disagreement."""

    def test_the_context_is_asked_for_the_rendering_s_value(self) -> None:
        for rendering, asked in ((_PLAIN, "none"), (_ACTIVE, "active")):
            with self.subTest(asked=asked):
                browser = mock.Mock()
                pass_engine.open_context(browser, rendering)
                options = browser.new_context.call_args.kwargs
                self.assertEqual(options["forced_colors"], asked)

    def _measure(
        self,
        rendering: Rendering,
        query: object,
        color: object = None,
        *,
        forced_colors_run: bool,
    ) -> tuple[pass_report.RenderingResult, list[str]]:
        """`measure`, proving, on a page answering each half of the guard; and what ran.

        The log holds each probe operation, each half of the guard asked, and the proof, in
        the order they ran.
        """
        log: list[str] = []

        def probe(page: object, operation: str, **extra: object) -> object:
            log.append(operation)
            return _RECORDS[operation]

        def evaluate(expression: str) -> object:
            log.append(_half(expression))
            return color if _half(expression) == "color" else query

        def prove(*_args: object, **_options: object) -> dict[str, str]:
            log.append("prove")
            return {}

        page = mock.Mock()
        page.evaluate.side_effect = evaluate
        with (
            mock.patch.object(pass_engine, "probe", probe),
            mock.patch.object(pass_engine, "_settle", return_value=(True, NO_MOTION)),
            mock.patch.object(pass_engine, "_prove", prove),
        ):
            result = pass_engine.measure(
                page,
                pass_engine.Listeners(page, _BASE_URL),
                rendering,
                _BASE_URL,
                timeout=1.0,
                prove=True,
                forced_colors_run=forced_colors_run,
            )
        return result, log

    def test_an_emulation_the_engine_ignored_is_an_instrument_fault(self) -> None:
        result, log = self._measure(_ACTIVE, False, forced_colors_run=True)
        self.assertEqual(result.faults, (_READS_NONE,))
        self.assertEqual(
            (result.findings, result.verdicts, result.digest), ({}, {}, {})
        )
        # Read back, and nothing after it: no detector, no digest, no probe, no plant.
        self.assertEqual(log, ["state", "query"])
        self.assertEqual(pass_report.exit_code([result]), 2)

    def test_a_none_rendering_beside_an_active_one_is_held_to_none(self) -> None:
        result, log = self._measure(_PLAIN, True, forced_colors_run=True)
        self.assertEqual(result.faults, (_READS_ACTIVE,))
        self.assertEqual(log, ["state", "query"])

    def test_the_palette_is_probed_after_the_detectors_and_before_any_plant(
        self,
    ) -> None:
        # The probe adds an element for a moment, which a page's own observer could see: so
        # every reading is taken first, and no plant is in the page yet.
        for rendering, color in ((_ACTIVE, _FORCED), (_PLAIN, _AUTHORED)):
            with self.subTest(rendering=rendering.label):
                result, log = self._measure(
                    rendering, rendering is _ACTIVE, color, forced_colors_run=True
                )
                self.assertEqual(result.faults, ())
                self.assertEqual(
                    log, ["state", "query", "layout", "digest", "color", "prove"]
                )

    def test_an_author_color_the_engine_left_alone_discards_the_rendering(
        self,
    ) -> None:
        result, log = self._measure(_ACTIVE, True, _AUTHORED, forced_colors_run=True)
        self.assertEqual(result.faults, (_NOT_REPLACED,))
        # Measured already, and discarded: nothing read in a mode never entered is kept.
        self.assertEqual(
            (result.findings, result.verdicts, result.digest), ({}, {}, {})
        )
        self.assertEqual(log, ["state", "query", "layout", "digest", "color"])
        self.assertEqual(pass_report.exit_code([result]), 2)

    def test_an_author_color_replaced_unasked_discards_a_none_rendering(self) -> None:
        result, log = self._measure(_PLAIN, False, _FORCED, forced_colors_run=True)
        self.assertEqual(result.faults, (_REPLACED,))
        self.assertEqual(log[-1], "color")

    def test_a_run_without_the_axis_asks_its_pages_nothing_more(self) -> None:
        # Measured and proved with neither half of the guard asked.
        result, log = self._measure(_PLAIN, None, forced_colors_run=False)
        self.assertEqual(result.faults, ())
        self.assertEqual(log, ["state", "layout", "digest", "prove"])

    def _run(self, renderings: list[Rendering]) -> list[bool]:
        """`run_matrix` over `renderings`; what each rendering's `render` was told of the run."""
        told: list[bool] = []

        def render(
            _browser: object, rendering: Rendering, *_args: object, **options: object
        ) -> pass_report.RenderingResult:
            told.append(options["forced_colors_run"] is True)
            late = pass_shift.LateShift(pass_shift.NOT_APPLICABLE)
            return pass_report.RenderingResult(
                rendering, (), {}, {}, {}, late, NO_MOTION
            )

        with (
            mock.patch.object(
                pass_engine,
                "sync_playwright",
                lambda: contextlib.nullcontext(mock.Mock()),
            ),
            mock.patch.object(pass_engine, "launch", return_value=mock.Mock()),
            mock.patch.object(pass_engine, "render", render),
        ):
            pass_engine.run_matrix(
                renderings,
                _BASE_URL,
                timeout=10.0,
                prove=False,
                scratch=Path("unused"),
                progress=lambda _result: None,
            )
        return told

    def test_a_run_with_an_active_rendering_holds_every_rendering_to_its_value(
        self,
    ) -> None:
        webkit = Rendering("webkit", "/", 1280, 800, "light", "on")
        self.assertEqual(self._run([_PLAIN, _ACTIVE, webkit]), [True, True, True])

    def test_a_run_with_none_alone_holds_no_rendering_to_it(self) -> None:
        self.assertEqual(self._run([_PLAIN]), [False])

    def test_render_hands_the_run_s_word_to_both_loads(self) -> None:
        clean = _result(_PLAIN)
        outcome = pass_late_load.LateOutcome(pass_shift.LateShift(pass_shift.MEASURED))
        with (
            mock.patch.object(pass_engine, "measure", return_value=clean) as measure,
            mock.patch.object(
                pass_late_load, "measure_late_shift", return_value=outcome
            ) as late,
        ):
            pass_engine.render(
                mock.Mock(),
                _PLAIN,
                _BASE_URL,
                timeout=1.0,
                prove=False,
                forced_colors_run=True,
            )
        self.assertIs(measure.call_args.kwargs["forced_colors_run"], True)
        self.assertIs(late.call_args.kwargs["forced_colors_run"], True)


class _ReadBackPage(FakePage):
    """A presentable page that also answers the guard, the driver's own evaluation."""

    def __init__(self, query: object, color: object = None) -> None:
        """`query` is what the page says of `(forced-colors: active)`, `color` its probe's."""
        super().__init__(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/swap.js"),
        )
        self._answers = {"query": query, "color": color}

    def evaluate(self, source: str, argument: list[object] | None = None) -> object:
        """A half of the guard for an evaluation with no argument; the probe's for the rest."""
        if argument is None:
            self.asked.append((_half(source), {}))
            return self._answers[_half(source)]
        return super().evaluate(source, argument)

    @property
    def order(self) -> list[object]:
        """Everything asked of the page, in order: probe operations and the guard's halves."""
        return [operation for operation, _ in self.asked]


class LateLoadTests(unittest.TestCase):
    """The late-script load's own context is held to the value as the page load's is."""

    def _measure(
        self,
        rendering: Rendering,
        query: object,
        color: object = None,
        *,
        forced_colors_run: bool,
    ) -> tuple[pass_late_load.LateOutcome, _ReadBackPage]:
        """The late load of `rendering`, proving, on a page answering the guard's halves."""
        page = _ReadBackPage(query, color)
        context = mock.Mock()
        context.new_page.return_value = page

        def prove(*_args: object, **_options: object) -> str:
            page.asked.append(("prove", {}))
            return "caught"

        with (
            mock.patch.object(pass_late_load, "wait_until_settled", return_value=True),
            mock.patch.object(pass_late_load, "_prove", prove),
        ):
            outcome = pass_late_load.measure_late_shift(
                context,
                rendering,
                _BASE_URL,
                timeout=ROOMY_TIMEOUT,
                prove=True,
                forced_colors_run=forced_colors_run,
            )
        return outcome, page

    def test_a_faithful_read_back_is_measured(self) -> None:
        outcome, page = self._measure(_ACTIVE, True, _FORCED, forced_colors_run=True)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self.assertEqual(outcome.verdict, "caught")
        self.assertEqual((page.order.count("query"), page.order.count("color")), (1, 1))

    def test_the_palette_is_probed_after_the_shift_record_and_before_the_plant(
        self,
    ) -> None:
        _, page = self._measure(_ACTIVE, True, _FORCED, forced_colors_run=True)
        # The query before the record, as before; the probe's element only once the record
        # is read, and the plant only after it has gone.
        self.assertEqual(page.order[-4:], ["query", "lateShifts", "color", "prove"])

    def test_an_emulation_its_context_ignored_is_the_late_load_s_fault(self) -> None:
        outcome, page = self._measure(_ACTIVE, False, forced_colors_run=True)
        self.assertEqual(outcome.faults, (f"late_shift: {_READS_NONE}",))
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        self.assertEqual(page.order[-1], "query")

    def test_an_author_color_its_context_left_alone_is_the_late_load_s_fault(
        self,
    ) -> None:
        outcome, page = self._measure(_ACTIVE, True, _AUTHORED, forced_colors_run=True)
        self.assertEqual(outcome.faults, (f"late_shift: {_NOT_REPLACED}",))
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        # Its shifts are not counted, and no plant follows a refusal.
        self.assertEqual((outcome.late.shifts, outcome.verdict), ((), None))
        self.assertEqual(page.order[-1], "color")

    def test_a_none_rendering_beside_an_active_one_is_held_to_none(self) -> None:
        outcome, _ = self._measure(_PLAIN, True, forced_colors_run=True)
        self.assertEqual(outcome.faults, (f"late_shift: {_READS_ACTIVE}",))
        outcome, _ = self._measure(_PLAIN, False, _FORCED, forced_colors_run=True)
        self.assertEqual(outcome.faults, (f"late_shift: {_REPLACED}",))

    def test_a_run_without_the_axis_asks_its_page_nothing_more(self) -> None:
        # The shared stand-in's default: a rendering of a run that never names the axis.
        page = _ReadBackPage(None)
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure_late(page, timeout=ROOMY_TIMEOUT)
        self.assertEqual(outcome.faults, ())
        self.assertEqual((page.order.count("query"), page.order.count("color")), (0, 0))


if __name__ == "__main__":
    unittest.main()
