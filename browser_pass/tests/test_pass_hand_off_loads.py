"""Grouped suite: the two loads of a page whose script hands the browser on, through stand-ins.

The wait for the arrived page, the page load measuring where it lands and `render` recording
the address, a settle the page handed on during waited out again, a malformed probe record as
the rendering's fault in either load, and a read the page refused as the late load's fault.
`test_pass_hand_off.py` holds the trail and the report; the live boundary is
`test_pass_hand_off_live.py`'s.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable
from unittest import mock

# First, beside this module: it puts the tool's private src/ on sys.path for every import after it.
from _hand_off_fixtures import (
    ARRIVED,
    BASE_URL,
    FURTHER,
    PAGE,
    ArrivingPage,
    Request,
    trail_of,
)

import pass_arrival
import pass_csp
import pass_engine
import pass_hand_off
import pass_late_load
import pass_listeners
import pass_report
import pass_shift
from _csp_fixtures import BASE_URL as CSP_BASE_URL
from _csp_fixtures import Script, render
from _late_fixtures import ROOMY_TIMEOUT, FakePage, FakeRoute, measure
from pass_checks import ProbeError
from pass_motion import NO_MOTION, Motion
from pass_targets import Rendering
from playwright.sync_api import Error as PlaywrightError

_RENDERING = Rendering("firefox", "/gone", 390, 844, "light", "on")


class ArrivalTests(unittest.TestCase):
    """The wait for the arrived page: until it is the one shown, or the bound runs out."""

    def _fault(
        self, page: ArrivingPage, trail: pass_hand_off.DocumentTrail, **options: object
    ) -> str | None:
        """`arrival_fault` for `page` and `trail`, at `timeout` (by default a roomy one)."""
        timeout = float(str(options.get("timeout", ROOMY_TIMEOUT)))
        loaded = bool(options.get("loaded", True))
        return pass_arrival.arrival_fault(
            page,  # type: ignore[arg-type] # a stand-in answering the arrival read
            trail,
            BASE_URL,
            timeout=timeout,
            loaded=loaded,
        )

    def test_a_page_that_handed_on_to_nothing_is_not_read(self) -> None:
        page = ArrivingPage(True)
        self.assertIsNone(self._fault(page, trail_of(PAGE)))
        self.assertEqual(page.asked, [])

    def test_a_read_refused_mid_navigation_is_read_again(self) -> None:
        torn_down = PlaywrightError("Execution context was destroyed\nCall log: ...")
        page = ArrivingPage(torn_down, False, True)
        self.assertIsNone(self._fault(page, trail_of(PAGE, ARRIVED)))
        self.assertEqual(page.asked, [[ARRIVED, True]] * 3)

    def test_a_page_that_never_arrives_is_a_fault_naming_it(self) -> None:
        for loaded, reached in ((True, "loaded"), (False, "opened")):
            with self.subTest(reached):
                fault = self._fault(
                    ArrivingPage(False),
                    trail_of(PAGE, ARRIVED),
                    timeout=0.05,
                    loaded=loaded,
                )
                self.assertEqual(
                    fault,
                    "the page handed the browser on to /arrived.html?from=gone, which "
                    f"had not {reached} after 0.05s",
                )

    def test_a_second_hand_off_is_refused_unread(self) -> None:
        page = ArrivingPage(True)
        fault = self._fault(page, trail_of(PAGE, ARRIVED, FURTHER))
        self.assertIn("more than once", str(fault))
        self.assertEqual(page.asked, [])

    def test_a_hand_off_off_the_served_site_is_refused_unread(self) -> None:
        page = ArrivingPage(True)
        fault = self._fault(page, trail_of(PAGE, "http://203.0.113.9/elsewhere"))
        self.assertIn("http://203.0.113.9/elsewhere, off the served site", str(fault))
        self.assertEqual(page.asked, [])


#: What the probe answers each operation the page load asks, on a page with nothing to find.
_RECORDS: dict[str, object] = {
    "state": {
        "innerWidth": 390,
        "innerHeight": 844,
        "clientWidth": 390,
        "scriptingNone": False,
        "dark": False,
        "landscape": False,
        "reducedMotion": False,
    },
    "layout": {
        "overflow": 0,
        "pastRightEdge": [],
        "hiddenRendered": [],
        "smallTargets": [],
    },
    "digest": [],
}


class PageLoadTests(unittest.TestCase):
    """The page load measures where the page lands, and `render` records the address."""

    def _measure(
        self, *addresses: str, late: tuple[str, ...] = ()
    ) -> tuple[pass_report.RenderingResult, str | None]:
        """`measure` of a page asking for a document at each of `addresses` as it loads.

        With `late`, it asks for each of those too, once it has settled, as its digest is
        first read. Returns the result and the address the listeners' trail says it arrived
        at, and keeps how often it settled in `self.settles`.
        """
        page = mock.Mock()
        listeners = pass_engine.Listeners(page, BASE_URL)
        pending = list(late)

        def goto(url: str, **_options: object) -> None:
            for address in addresses:
                listeners.trail.saw(Request(address))

        def probe(_page: object, operation: str) -> object:
            if operation == "digest":
                while pending:
                    listeners.trail.saw(Request(pending.pop(0)))
            return _RECORDS[operation]

        page.goto.side_effect = goto
        page.evaluate.return_value = True
        settle = mock.Mock(return_value=(True, NO_MOTION))
        with (
            mock.patch.object(pass_engine, "probe", probe),
            mock.patch.object(pass_engine, "_settle", settle),
        ):
            result = pass_engine.measure(
                page, listeners, _RENDERING, BASE_URL, timeout=1.0, prove=False
            )
        self.settles = settle.call_count
        return result, listeners.trail.arrived(BASE_URL)

    def test_a_hand_off_seen_after_the_settle_is_measured_where_it_lands(self) -> None:
        # The abandoned page's `load` came first: what was read belongs to no page a visitor
        # lands on, so the page is settled and read again once it has arrived.
        result, arrived = self._measure(PAGE, late=(ARRIVED,))
        self.assertEqual(result.faults, ())
        self.assertEqual(arrived, "/arrived.html?from=gone")
        self.assertEqual(self.settles, 2)

    def test_a_second_hand_off_seen_after_the_settle_is_the_rendering_s_fault(
        self,
    ) -> None:
        result, _arrived = self._measure(PAGE, ARRIVED, late=(FURTHER,))
        (fault,) = result.faults
        self.assertIn("/gone to /arrived.html?from=gone to /further.html", fault)
        self.assertEqual(result.findings, {})

    def test_a_page_that_hands_on_is_measured_where_it_lands(self) -> None:
        result, arrived = self._measure(PAGE, ARRIVED)
        self.assertEqual(result.faults, ())
        self.assertEqual(arrived, "/arrived.html?from=gone")

    def test_a_second_hand_off_is_the_rendering_s_fault(self) -> None:
        result, _arrived = self._measure(PAGE, ARRIVED, FURTHER)
        (fault,) = result.faults
        self.assertIn("/gone to /arrived.html?from=gone to /further.html", fault)
        self.assertEqual(result.findings, {})

    def _render(
        self, measured: Callable[..., pass_report.RenderingResult]
    ) -> pass_report.RenderingResult:
        """`render` in a stand-in browser, its page load `measured`; the result."""
        rendering = Rendering("chromium", "/gone", 390, 844, "light", "on")
        with mock.patch.object(pass_engine, "measure", measured):
            result, _browser = render(rendering, Script())
        return result

    def test_render_records_the_arrival_of_a_rendering_it_refused_too(self) -> None:
        result = self._render(
            _refusing(f"{CSP_BASE_URL}/gone", f"{CSP_BASE_URL}/arrived.html")
        )
        self.assertEqual(result.faults, ("never settled",))
        self.assertEqual(result.arrived, "/arrived.html")

    def test_render_records_no_arrival_for_a_page_that_handed_on_to_nothing(
        self,
    ) -> None:
        self.assertIsNone(self._render(_refusing(f"{CSP_BASE_URL}/gone")).arrived)

    def test_a_read_the_page_load_s_page_refused_is_its_fault(self) -> None:
        refused = PlaywrightError("Execution context was destroyed\nCall log: ...")
        result = self._render(mock.Mock(side_effect=refused))
        self.assertEqual(
            result.faults,
            ("the page could not be read: Execution context was destroyed",),
        )

    def test_a_refused_read_with_no_text_is_still_a_fault_naming_it(self) -> None:
        result = self._render(mock.Mock(side_effect=PlaywrightError(" ")))
        self.assertEqual(
            result.faults, ("the page could not be read: Error, with no message",)
        )

    def test_render_records_the_arrival_of_a_rendering_whose_read_was_refused(
        self,
    ) -> None:
        # Refused by an error rather than a fault the load returned: the report still says
        # which page the rendering was of.
        hand_off = (f"{CSP_BASE_URL}/gone", f"{CSP_BASE_URL}/arrived.html")
        for error in (
            PlaywrightError("Target page, context or browser has been closed"),
            ProbeError("a digest row is [1], not 7 values"),
        ):
            with self.subTest(type(error).__name__):
                result = self._render(_refusing(*hand_off, error=error))
                (fault,) = result.faults
                self.assertIn(str(error), fault)
                self.assertEqual(result.arrived, "/arrived.html")

    def test_a_rendering_refused_before_its_page_opened_names_no_arrival(
        self,
    ) -> None:
        # The policy watch failed before any page: nothing was asked for, so nothing arrived.
        refused = pass_csp.CspWatchError("the collector could not be installed")
        rendering = Rendering("chromium", "/gone", 390, 844, "light", "on")
        with mock.patch.object(pass_csp, "watch", side_effect=refused):
            result, _browser = render(rendering, Script())
        (fault,) = result.faults
        self.assertIn("the collector could not be installed", fault)
        self.assertIsNone(result.arrived)


def _refusing(
    *addresses: str, error: Exception | None = None
) -> Callable[..., pass_report.RenderingResult]:
    """A page load asking for a document at each of `addresses`, then refusing as unsettled.

    With `error`, it raises that instead, as a read the page refused does.
    """

    def measured(
        _page: object,
        listeners: pass_listeners.Listeners,
        rendering: Rendering,
        *_args: object,
        **_options: object,
    ) -> pass_report.RenderingResult:
        for address in addresses:
            listeners.trail.saw(Request(address))
        if error is not None:
            raise error
        return pass_engine._faulted(rendering, NO_MOTION, "never settled")

    return measured


class _Settle:
    """A settle that, on each call, may hand the browser on, and may then be cut short."""

    def __init__(
        self,
        trail: pass_hand_off.DocumentTrail,
        *steps: tuple[str | None, bool | Exception],
    ) -> None:
        """Each step: the address the page hands on to mid-settle, if any; what it raises.

        True raises a read of a page torn down; an exception raises that one.
        """
        self._trail = trail
        self._steps = list(steps)
        self.calls = 0

    def __call__(self) -> tuple[str | None, Motion]:
        """Settle once, as the next step says."""
        self.calls += 1
        address, raises = self._steps.pop(0)
        if address is not None:
            self._trail.saw(Request(address))
        if isinstance(raises, Exception):
            raise raises
        if raises:
            raise PlaywrightError("Execution context was destroyed")
        return None, NO_MOTION


class SettleWhereItLandsTests(unittest.TestCase):
    """A settle the page handed on during is waited out again where it lands."""

    def _settled(
        self, settle: _Settle, trail: pass_hand_off.DocumentTrail
    ) -> tuple[str | None, Motion]:
        """`measured_where_it_lands` of `settle` on a page that has always arrived."""
        return pass_arrival.measured_where_it_lands(
            ArrivingPage(True),  # type: ignore[arg-type] # a stand-in answering arrival
            trail,
            BASE_URL,
            settle,
            lambda fault: (fault, NO_MOTION),
            timeout=ROOMY_TIMEOUT,
        )

    def test_a_settle_cut_short_by_a_hand_off_is_run_again(self) -> None:
        trail = trail_of(PAGE)
        settle = _Settle(trail, (ARRIVED, True), (None, False))
        self.assertEqual(self._settled(settle, trail), (None, NO_MOTION))
        self.assertEqual(settle.calls, 2)

    def test_a_settle_the_page_handed_on_during_is_run_again(self) -> None:
        trail = trail_of(PAGE)
        settle = _Settle(trail, (ARRIVED, False), (None, False))
        self.assertEqual(self._settled(settle, trail), (None, NO_MOTION))
        self.assertEqual(settle.calls, 2)

    def test_a_read_refused_with_no_hand_off_is_not_swallowed(self) -> None:
        trail = trail_of(PAGE)
        with self.assertRaises(PlaywrightError):
            self._settled(_Settle(trail, (None, True)), trail)

    def test_a_record_misread_as_the_page_hands_on_is_read_again(self) -> None:
        # A page arrived at reads as a fresh one: a record of the wrong shape then is the
        # hand-off's doing, and the page is measured where it lands.
        trail = trail_of(PAGE)
        settle = _Settle(
            trail, (ARRIVED, ProbeError("released is None")), (None, False)
        )
        self.assertEqual(self._settled(settle, trail), (None, NO_MOTION))
        self.assertEqual(settle.calls, 2)

    def test_a_misread_record_with_no_hand_off_is_not_swallowed(self) -> None:
        trail = trail_of(PAGE)
        with self.assertRaises(ProbeError):
            self._settled(_Settle(trail, (None, ProbeError("released is None"))), trail)

    def test_what_an_attempt_the_page_handed_on_during_made_is_discarded(self) -> None:
        trail = trail_of(PAGE)
        settle = _Settle(trail, (ARRIVED, False), (None, False))
        made: list[tuple[str | None, Motion]] = []
        pass_arrival.measured_where_it_lands(
            ArrivingPage(True),  # type: ignore[arg-type] # a stand-in answering arrival
            trail,
            BASE_URL,
            settle,
            lambda fault: (fault, NO_MOTION),
            timeout=ROOMY_TIMEOUT,
            discarded=made.append,
        )
        self.assertEqual(made, [(None, NO_MOTION)])

    def test_a_second_hand_off_mid_settle_is_the_fault(self) -> None:
        trail = trail_of(PAGE, ARRIVED)
        fault, _motion = self._settled(_Settle(trail, (FURTHER, True)), trail)
        self.assertIn("more than once", str(fault))


class MalformedRecordTests(unittest.TestCase):
    """A probe record of the wrong shape is a rendering's fault in either load, never a crash."""

    def test_in_the_page_load_it_is_the_rendering_s_fault(self) -> None:
        rendering = Rendering("chromium", "/csp.html", 390, 844, "light", "on")
        malformed = ProbeError("a digest row is [1], not 7 values")
        with mock.patch.object(pass_engine, "parse_digest", side_effect=malformed):
            result, _browser = render(rendering, Script())
        self.assertEqual(
            result.faults,
            (
                "the probe's record could not be read: a digest row is [1], not 7 values",
            ),
        )

    def test_a_read_the_late_load_s_page_refused_is_its_fault(self) -> None:
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute(f"{BASE_URL}/swap.js"),
        )
        refused = PlaywrightError("Execution context was destroyed\nCall log: ...")
        with mock.patch.object(
            pass_late_load, "wait_until_settled", side_effect=refused
        ):
            outcome = measure(page, timeout=ROOMY_TIMEOUT)
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: the page could not be read: Execution context was destroyed",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)


if __name__ == "__main__":
    unittest.main()
