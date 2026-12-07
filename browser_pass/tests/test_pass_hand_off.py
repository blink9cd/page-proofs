"""Grouped suite: a page whose script hands the browser on, its trail, excuses, and report.

Which requests open a document, the trail of documents and the one hand-off followed, the
fault naming every address of a second, which canceled requests the abandoned document is
excused (decided when the findings are read, since Firefox reported the cancel before the
hand-off's own request), and the report's line and record. The two loads measuring where the
page lands are `test_pass_hand_off_loads.py`'s, and the live boundary is
`test_pass_hand_off_live.py`'s.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable

# First, beside this module: it puts the tool's private src/ on sys.path for every import after it.
from _hand_off_fixtures import (
    ARRIVED,
    BASE_URL,
    FURTHER,
    PAGE,
    Frame,
    Request,
    trail_of,
)

import pass_hand_off
import pass_listeners
import pass_records
import pass_report
import pass_shift
from pass_motion import NO_MOTION
from pass_targets import Rendering


class DocumentTests(unittest.TestCase):
    """Only the main frame asking for a document opens one."""

    def test_the_main_frame_s_navigation_to_a_document_opens_one(self) -> None:
        self.assertTrue(pass_hand_off.opens_document(Request(PAGE)))

    def test_nothing_else_does(self) -> None:
        cases = {
            "a frame's": Request(PAGE, frame=Frame(parent=Frame())),
            "a script": Request(PAGE, "script", navigates=False),
            "a document fetched, not navigated to": Request(PAGE, navigates=False),
        }
        for name, request in cases.items():
            with self.subTest(name):
                self.assertFalse(pass_hand_off.opens_document(request))

    def test_the_trail_counts_documents_and_loads_and_names_the_arrival(self) -> None:
        trail = pass_hand_off.DocumentTrail()
        self.assertEqual((trail.current, trail.handed_on), (0, False))
        self.assertFalse(trail.saw(Request(f"{BASE_URL}/late.js", "script")))
        self.assertTrue(trail.saw(Request(PAGE)))
        self.assertIsNone(trail.arrived(BASE_URL))
        trail.saw(Request(ARRIVED))
        trail.saw_load(object())
        self.assertEqual((trail.current, trail.handed_on, trail.loads), (2, True, 1))
        self.assertEqual(trail.arrived(BASE_URL), "/arrived.html?from=gone")


class HopsTests(unittest.TestCase):
    """One hand-off is followed; a second is a fault naming every address."""

    def test_none_or_one_is_no_fault(self) -> None:
        self.assertIsNone(pass_hand_off.hops_fault(trail_of(PAGE), BASE_URL))
        self.assertIsNone(pass_hand_off.hops_fault(trail_of(PAGE, ARRIVED), BASE_URL))

    def test_a_second_names_all_three(self) -> None:
        trail = trail_of(PAGE, ARRIVED, FURTHER)
        self.assertEqual(
            pass_hand_off.hops_fault(trail, BASE_URL),
            "the page handed the browser on more than once, from /gone to "
            "/arrived.html?from=gone to /further.html; one hand-off is followed",
        )


class OffSiteTests(unittest.TestCase):
    """A hand-off is followed only on the served site, as a declared meta refresh is."""

    def test_one_on_the_served_site_is_no_fault(self) -> None:
        self.assertIsNone(pass_hand_off.hand_off_fault(trail_of(PAGE), BASE_URL))
        trail = trail_of(PAGE, ARRIVED)
        self.assertIsNone(pass_hand_off.hand_off_fault(trail, BASE_URL))

    def test_one_off_the_served_site_is_a_fault_naming_its_address(self) -> None:
        for address in (
            "http://203.0.113.9/elsewhere",
            "https://127.0.0.1:0/arrived.html",
            "http://127.0.0.1:1/arrived.html",
            "http://127.0.0.1:0@203.0.113.9/arrived.html",
        ):
            with self.subTest(address):
                self.assertEqual(
                    pass_hand_off.hand_off_fault(trail_of(PAGE, address), BASE_URL),
                    f"the page handed the browser on to {address}, off the served "
                    "site; a hand-off is followed only on it",
                )

    def test_a_second_hand_off_is_still_the_one_hop_fault(self) -> None:
        trail = trail_of(PAGE, ARRIVED, "http://203.0.113.9/elsewhere")
        self.assertIn(
            "more than once", str(pass_hand_off.hand_off_fault(trail, BASE_URL))
        )


class AbandonedTests(unittest.TestCase):
    """Only a cancel, and only of a document a later one replaced, is excused."""

    def test_each_engine_s_cancel_of_an_abandoned_document_is_excused(self) -> None:
        trail = trail_of(PAGE, ARRIVED)
        for failure in pass_hand_off.CANCELED:
            with self.subTest(failure):
                self.assertTrue(pass_hand_off.abandoned(1, trail, failure))
        self.assertTrue(
            pass_hand_off.abandoned(
                1,
                trail,
                "Load request cancelled",  # spelling: allow[cancelled] Linux WebKit text
            )
        )

    def test_a_real_failure_or_the_measured_document_s_cancel_is_not(self) -> None:
        trail = trail_of(PAGE, ARRIVED)
        cases = {
            "a reset": (1, "NS_ERROR_NET_RESET"),
            "Chromium's abort, never reported for it": (1, "net::ERR_ABORTED"),
            "the measured document's own": (2, pass_hand_off.WEBKIT_CANCELED),
            "no failure text": (1, None),
        }
        for name, (issued_in, failure) in cases.items():
            with self.subTest(name):
                self.assertFalse(pass_hand_off.abandoned(issued_in, trail, failure))

    def test_a_page_that_never_handed_on_has_nothing_abandoned(self) -> None:
        self.assertFalse(
            pass_hand_off.abandoned(1, trail_of(PAGE), pass_hand_off.WEBKIT_CANCELED)
        )


class _EventPage:
    """A page keeping each listener, so a test can fire the browser's events in any order."""

    def __init__(self) -> None:
        """No listener yet."""
        self.listeners: dict[str, Callable[[object], None]] = {}

    def on(self, event: str, handler: Callable[[object], None]) -> None:
        """Keep `handler` for `event`."""
        self.listeners[event] = handler

    def fire(self, event: str, payload: object) -> None:
        """Deliver `payload` to the listener for `event`."""
        self.listeners[event](payload)


class ListenerTests(unittest.TestCase):
    """The page load's listeners note each document, and excuse only the abandoned cancels."""

    def setUp(self) -> None:
        self.page = _EventPage()
        self.listeners = pass_listeners.Listeners(
            self.page,  # type: ignore[arg-type] # a stand-in keeping the listeners
            BASE_URL,
        )

    def _http_errors(self) -> tuple[str, ...]:
        """What the page load reports of its HTTP traffic, as its detectors read it."""
        layout = {
            "overflow": 0,
            "pastRightEdge": [],
            "hiddenRendered": [],
            "smallTargets": [],
        }
        return self.listeners.observation(layout).http_errors

    def test_a_cancel_reported_before_the_hand_off_is_still_excused(self) -> None:
        # Firefox's order: the abandoned document's cancel, then the hand-off's request.
        fetch = Request(f"{BASE_URL}/never", "fetch", navigates=False)
        self.page.fire("request", Request(PAGE))
        self.page.fire("request", fetch)
        fetch.failure = "NS_BINDING_ABORTED"
        self.page.fire("requestfailed", fetch)
        self.assertEqual(self._http_errors(), ("failed /never (NS_BINDING_ABORTED)",))
        self.page.fire("request", Request(ARRIVED))
        self.assertEqual(self._http_errors(), ())
        self.assertEqual(
            self.listeners.trail.arrived(BASE_URL), "/arrived.html?from=gone"
        )

    def test_a_real_failure_and_the_arrived_page_s_cancel_stay_findings(self) -> None:
        reset = Request(f"{BASE_URL}/a.css", "stylesheet", navigates=False)
        late = Request(f"{BASE_URL}/b.css", "stylesheet", navigates=False)
        self.page.fire("request", Request(PAGE))
        self.page.fire("request", reset)
        self.page.fire("request", Request(ARRIVED))
        self.page.fire("request", late)
        reset.failure = "NS_ERROR_NET_RESET"
        late.failure = pass_hand_off.WEBKIT_CANCELED
        self.page.fire("requestfailed", reset)
        self.page.fire("requestfailed", late)
        self.assertEqual(
            self._http_errors(),
            (
                "failed /a.css (NS_ERROR_NET_RESET)",
                f"failed /b.css ({pass_hand_off.WEBKIT_CANCELED})",
            ),
        )


def _result(page: str, arrived: str | None) -> pass_report.RenderingResult:
    """A clean rendering of `page`, handed on to `arrived` if anything."""
    late = pass_shift.LateShift(pass_shift.NOT_MEASURED)
    rendering = Rendering("chromium", page, 390, 844, "light", "on")
    return pass_report.RenderingResult(
        rendering, (), {}, {}, {}, late, NO_MOTION, arrived=arrived
    )


class ReportTests(unittest.TestCase):
    """The report names each hand-off followed once, and each rendering's record its arrival."""

    def test_no_hand_off_writes_no_line(self) -> None:
        self.assertEqual(pass_hand_off.hand_off_lines([_result("/", None)]), [])

    def test_each_hand_off_is_named_once_in_order(self) -> None:
        results = [
            _result("/start", "/index.html?from=start"),
            _result("/", None),
            _result("/elsewhere", "/index.html?from=elsewhere"),
            _result("/start", "/index.html?from=start"),
        ]
        self.assertEqual(
            pass_hand_off.hand_off_lines(results),
            [
                "- Hand-offs followed: `/start` to `/index.html?from=start`; "
                "`/elsewhere` to `/index.html?from=elsewhere`"
            ],
        )

    def test_the_record_carries_the_arrived_address(self) -> None:
        record = pass_records.rendering_record(_result("/start", "/index.html?from=s"))
        self.assertEqual(record["arrived"], "/index.html?from=s")
        self.assertIsNone(pass_records.rendering_record(_result("/", None))["arrived"])


if __name__ == "__main__":
    unittest.main()
