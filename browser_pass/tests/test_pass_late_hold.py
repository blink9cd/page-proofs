"""Grouped suite: the late-script load's hold, driven request by request.

`test_pass_late_load.py` drives the hold through a whole scripted load. These drive the
`ScriptHold` alone, one route at a time, so which script it holds, and for which document,
is pinned without a page between the two.
"""

from __future__ import annotations

import unittest
from typing import cast
from unittest import mock

# First, beside this module: it puts the tool's private src/ on sys.path for every import after it.
from _late_fixtures import (
    HANDS_ON_AT_LOADED,
    HANDS_ON_AT_READ,
    ROOMY_TIMEOUT,
    FakePage,
    FakeRoute,
    measure,
)

import pass_late_load
import pass_shift
from pass_late_hold import ScriptHold
from playwright.sync_api import Route

_PAGE = "http://127.0.0.1:0/gone"
_ARRIVED = "http://127.0.0.1:0/arrived.html"
_FURTHER = "http://127.0.0.1:0/further.html"


def _route(hold: ScriptHold, route: FakeRoute) -> None:
    """Hand `route` to `hold`'s route handler, as Playwright hands it each request."""
    # A scripted stand-in with the part of Playwright's Route the hold reads and calls.
    hold.route(cast("Route", route))


def _document(url: str) -> FakeRoute:
    """The main frame's request for the document at `url`."""
    return FakeRoute(url, resource_type="document")


class RearmTests(unittest.TestCase):
    """A document asked for after the release is held again: the arrived page's scripts wait."""

    def test_a_script_of_a_document_asked_for_after_the_release_is_held(self) -> None:
        hold = ScriptHold()
        _route(hold, _document(_PAGE))
        hold.release(1)
        _route(hold, _document(_ARRIVED))
        script = FakeRoute(f"{_ARRIVED}.js")
        _route(hold, script)
        self.assertFalse(script.continued)

    def test_a_script_of_the_released_document_goes_straight_through(self) -> None:
        hold = ScriptHold()
        _route(hold, _document(_PAGE))
        hold.release(1)
        script = FakeRoute(f"{_PAGE}.js")
        _route(hold, script)
        self.assertTrue(script.continued)

    def test_a_third_document_is_never_held(self) -> None:
        # One hand-off is followed: a chain shows itself rather than waiting out the bound.
        hold = ScriptHold()
        _route(hold, _document(_PAGE))
        hold.release(1)
        _route(hold, _document(_ARRIVED))
        hold.release(2)
        _route(hold, _document(_FURTHER))
        script = FakeRoute(f"{_FURTHER}.js")
        _route(hold, script)
        self.assertTrue(script.continued)


class DocumentTests(unittest.TestCase):
    """Each release lets through only the scripts of its own document and those before it.

    A page can hand on while its scripts are still held, and a release then belongs to the
    page handed on from: the arrived page's scripts wait for a release of their own.
    """

    def test_a_hand_off_during_the_hold_keeps_the_arrived_page_s_scripts_held(
        self,
    ) -> None:
        hold = ScriptHold()
        _route(hold, _document(_PAGE))
        first = FakeRoute(f"{_PAGE}.js")
        _route(hold, first)
        _route(hold, _document(_ARRIVED))
        arrived = FakeRoute(f"{_ARRIVED}.js")
        _route(hold, arrived)
        self.assertEqual(hold.release(1), [f"{_PAGE}.js"])
        self.assertTrue(first.continued)
        self.assertFalse(arrived.continued)
        self.assertEqual(hold.release(2), [f"{_ARRIVED}.js"])
        self.assertTrue(arrived.continued)

    def test_the_release_names_the_document_it_belongs_to(self) -> None:
        hold = ScriptHold()
        self.assertEqual(hold.released_through, 0)
        _route(hold, _document(_PAGE))
        hold.release(1)
        self.assertEqual(hold.released_through, 1)


class HandOffAfterTheLoadTests(unittest.TestCase):
    """A hand-off first seen after the load took the page for loaded is followed, never trusted.

    The abandoned page's `load` can come before its hand-off's request is seen, so the load
    takes the first page for the one to measure. What it then measures is the arrived page,
    whose scripts are still held: it is followed, held, marked and released, or refused.
    """

    def _measure(
        self, *hands_on: str, at: str = HANDS_ON_AT_LOADED
    ) -> tuple[pass_late_load.LateOutcome, FakePage]:
        """The late load of a page handing on to `hands_on` once its `load` was seen.

        `at` moves the hand-off, as `_late_fixtures.HANDS_ON_AT_READ` does.
        """
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute(f"{_PAGE}.js"),
            hands_on=hands_on,
            hands_on_at=at,
        )
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            return measure(page, timeout=ROOMY_TIMEOUT), page

    def test_the_page_handed_on_to_is_held_released_and_measured(self) -> None:
        outcome, page = self._measure(_ARRIVED)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self.assertEqual(page.log[-2:], [f"mark {_ARRIVED}", f"continue {_ARRIVED}.js"])
        held = [extra["heldUrls"] for op, extra in page.asked if op == "lateShifts"]
        self.assertEqual(held[-1], [f"{_ARRIVED}.js"])

    def test_a_measurement_that_completed_as_the_page_handed_on_is_not_trusted(
        self,
    ) -> None:
        # Nothing it read failed, and still the page it measured is not the one shown.
        outcome, page = self._measure(_ARRIVED, at=HANDS_ON_AT_READ)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(page.log[-2:], [f"mark {_ARRIVED}", f"continue {_ARRIVED}.js"])
        held = [extra["heldUrls"] for op, extra in page.asked if op == "lateShifts"]
        self.assertEqual(held[-1], [f"{_ARRIVED}.js"])

    def test_a_second_hand_off_is_a_fault_naming_every_address(self) -> None:
        outcome, _page = self._measure(_ARRIVED, _FURTHER)
        (fault,) = outcome.faults
        self.assertIn("handed the browser on more than once", fault)
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)

    def test_a_hand_off_during_the_post_release_load_poll_loops_to_the_new_document(
        self,
    ) -> None:
        # Deterministically exercise the loop-back when trail.current advances while
        # polling for the released document's load event (pass_late_hold.released_where_it_lands).
        import pass_late_hold

        hold = ScriptHold()
        _route(hold, _document(_PAGE))
        calls = 0

        def fake_poll(predicate: object, **_kwargs: object) -> bool:
            nonlocal calls
            calls += 1
            if calls == 1:
                _route(hold, _document(_ARRIVED))
            else:
                hold.trail.saw_load(None)
            assert callable(predicate)
            return bool(predicate())

        with (
            mock.patch.object(pass_late_hold, "arrival_fault", return_value=None),
            mock.patch.object(
                pass_late_hold,
                "_released_once_painted",
                side_effect=[([f"{_PAGE}.js"], None), ([f"{_ARRIVED}.js"], None)],
            ),
            mock.patch.object(pass_late_hold, "poll_until", side_effect=fake_poll),
            mock.patch.object(pass_late_hold, "pause", return_value=lambda _s: None),
        ):
            held, fault = pass_late_hold.released_where_it_lands(
                cast("pass_late_hold.Page", object()),
                hold,
                "http://127.0.0.1:0",
                timeout=ROOMY_TIMEOUT,
            )
        self.assertIsNone(fault)
        self.assertEqual(held, [f"{_ARRIVED}.js"])
        self.assertEqual(calls, 2)


if __name__ == "__main__":
    unittest.main()
