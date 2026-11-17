"""Grouped suite: the late-script load's refusals and waits, driven through a scripted page.

The live suite proves this load against real engines. What a real engine will not do on demand
is fail or lag in a particular way (a font that never arrives, a held script that cannot be
replayed, frames that trail a settled layout), so those paths are driven here through a page
that answers the probe with scripted records and raises where a browser would
(`_late_fixtures`). Each refusal must end as the fault it names, and a page measured only once
it is presentable. So is the settle's wiring: layout-inert motion stilled before every read,
and the tally kept. The page offers no DevTools session, as an engine but Chromium offers none,
so the stilling runs through the probe alone; what it reads over one is `test_pass_inert.py`'s.
A navigation, a load or a plant that fails is `test_pass_late_faults.py`'s.
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_late_load  # noqa: E402 - the tool's private src/, via the insert above
import pass_probe  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
from _late_fixtures import (  # noqa: E402 - beside this file, after the insert
    HANDS_ON_AT_HOLD,
    HANDS_ON_AT_HOLD_REFUSED,
    HANDS_ON_AT_LOAD,
    HANDS_ON_AT_RELEASE,
    NOT_YET_PRESENTABLE,
    PRESENTABLE,
    ROOMY_TIMEOUT,
    TIMEOUT,
    UNPAINTED_UNBLOCKED,
    FakePage,
    FakeRoute,
    measure,
)
from pass_motion import Motion  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/


class FontTimeoutTests(unittest.TestCase):
    """A page that painted but never finished its fonts cannot be measured honestly."""

    def test_fonts_that_never_load_are_a_fault_not_a_measurement(self) -> None:
        # Releasing here would charge the face that swaps in later to the scripts:
        # the very misattribution the fonts half of the hold exists to prevent.
        page = FakePage({"painted": True, "fontsLoaded": False, "blocked": False})
        outcome = measure(page)
        (fault,) = outcome.faults
        self.assertIn("fonts", fault)
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        self.assertFalse(page.load_waited)

    def test_a_page_that_never_paints_is_left_to_the_record(self) -> None:
        # Not this fault's business: the read-back decides, since a held script that blocks
        # rendering makes an unpainted page measurable.
        page = FakePage({"painted": False, "fontsLoaded": True, "blocked": False})
        outcome = measure(page)
        self.assertNotIn("fonts", " ".join(outcome.faults))


class ReleaseFailureTests(unittest.TestCase):
    """A held script that cannot be replayed is a fault, not a crash."""

    def test_a_route_that_refuses_to_replay_is_a_fault(self) -> None:
        # Uncaught, this would leave the run with no report at all and exit 1, the code
        # that means a detector found something.
        outcome = measure(
            FakePage(
                {"painted": True, "fontsLoaded": True, "blocked": False},
                asks_for=FakeRoute("http://127.0.0.1:0/late.js", raises=True),
            )
        )
        (fault,) = outcome.faults
        self.assertIn("could not be released", fault)
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)

    def test_a_held_script_is_replayed_when_the_page_is_still_there(self) -> None:
        held = FakeRoute("http://127.0.0.1:0/late.js")
        page = FakePage(
            {"painted": True, "fontsLoaded": True, "blocked": False}, asks_for=held
        )
        measure(page)
        self.assertTrue(held.continued)
        self.assertTrue(page.load_waited)


class SettleWindowTests(unittest.TestCase):
    """The late load settles over the window `pass_probe` holds when it runs."""

    def test_reads_the_settle_window_when_it_settles(self) -> None:
        # The live suites shorten the window through pass_probe alone; a copy taken at import
        # would keep them paying production's on every late load. A page that paints, has its
        # fonts and replays its held script reaches the settle, which is refused there.
        window = pass_probe.SETTLE_QUIET_SECONDS / 4
        page = FakePage(
            {"painted": True, "fontsLoaded": True, "blocked": False},
            asks_for=FakeRoute("http://127.0.0.1:0/late.js"),
        )
        with mock.patch.object(pass_probe, "SETTLE_QUIET_SECONDS", window):
            with mock.patch.object(
                pass_late_load, "wait_until_settled", return_value=False
            ) as settle:
                measure(page)
        self.assertEqual(settle.call_args.kwargs["quiet"], window)


class PresentableWaitTests(unittest.TestCase):
    """The record is read once the page is presentable, which its frames decide, not its load.

    A page is presentable once painted and then in its own fonts, and that moment is marked by
    frames. Under a loaded machine they can lag the page's main thread, which is what the layout
    settle watches. A read that comes first would report a page that never painted in its own
    fonts, about a page that did, a moment later.
    """

    def _blocked_page(self, *late_shifts: dict[str, object]) -> FakePage:
        """A page whose held script blocks its first paint, so the hold ends at once."""
        return FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/swap.js"),
            late_shifts=late_shifts,
        )

    def test_a_page_presentable_only_after_its_layout_settles_is_measured(self) -> None:
        # The live failure, scripted: loaded, still, and not yet shown by a frame when first
        # read. Reading once refuses it; waiting for the frames measures it, at zero, since
        # its face swapped in before the page became presentable.
        page = self._blocked_page(NOT_YET_PRESENTABLE, PRESENTABLE)
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure(page, timeout=ROOMY_TIMEOUT)

        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self.assertEqual(outcome.late.score, 0.0)

    def test_a_page_never_presentable_within_the_timeout_is_refused_unsettled(
        self,
    ) -> None:
        # Refused as a page that did not become presentable in the time it had, which is all
        # a bounded wait can know, and before the settle, which could not change that.
        page = self._blocked_page(NOT_YET_PRESENTABLE)
        with mock.patch.object(
            pass_late_load, "wait_until_settled", return_value=True
        ) as settle:
            outcome = measure(page)

        (fault,) = outcome.faults
        self.assertIn(f"had not painted in its own fonts after {TIMEOUT:g}s", fault)
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        settle.assert_not_called()

    def test_a_record_refused_whatever_comes_is_not_waited_on(self) -> None:
        # Nothing painted and nothing held blocking it: the record's own fault, at once. A
        # wait here would spend the bound and then misname the fault.
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": False},
            late_shifts=(UNPAINTED_UNBLOCKED,),
        )
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure(page)

        (fault,) = outcome.faults
        self.assertIn("did not paint", fault)


def _settle_reading(times: int, *, settles: bool) -> Callable[..., bool]:
    """A settle that reads the page `times` times, then settles or runs out of time."""

    def settle(read: Callable[[], object], **_timing: object) -> bool:
        for _ in range(times):
            read()
        return settles

    return settle


class SettleMotionTests(unittest.TestCase):
    """The late settle stills layout-inert motion before each read, and keeps what it stilled.

    Only layout-inert motion: a seek of it moves no layout, so nothing is charged to the
    scripts, while any other animation is left to run and keeps a page from settling.
    """

    def _measure(
        self, polls: tuple[Motion, ...], *, settles: bool
    ) -> tuple[pass_late_load.LateOutcome, FakePage]:
        """The late load of a page whose settle reads once per poll in `polls`."""
        page = FakePage(
            {"painted": True, "fontsLoaded": True, "blocked": False},
            asks_for=FakeRoute("http://127.0.0.1:0/late.js"),
            motions=polls,
        )
        with mock.patch.object(
            pass_late_load,
            "wait_until_settled",
            _settle_reading(len(polls), settles=settles),
        ):
            return measure(page, timeout=ROOMY_TIMEOUT), page

    def test_each_read_stills_inert_motion_first_and_the_outcome_keeps_the_tally(
        self,
    ) -> None:
        polls = (Motion(1, 1, 1), Motion(0, 1, 1), Motion(0, 0, 1))
        outcome, page = self._measure(polls, settles=True)
        settle = [
            asked for asked in page.asked if asked[0] in ("stillMotion", "signature")
        ]
        self.assertEqual(
            settle, [("stillMotion", {"layoutInertOnly": True}), ("signature", {})] * 3
        )
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        # Stilled counts sum over the polls; what ran is the last poll's (`pass_motion.tally`).
        self.assertEqual(outcome.motion, Motion(finished=1, paused=2, running=1))

    def test_a_settle_that_runs_out_of_time_keeps_what_it_stilled(self) -> None:
        # The layout-moving animation left running is what kept the page from settling, and
        # the report says so beside the fault.
        outcome, _ = self._measure((Motion(0, 1, 1), Motion(0, 0, 1)), settles=False)
        (fault,) = outcome.faults
        self.assertIn("still changing", fault)
        self.assertEqual(outcome.motion, Motion(finished=0, paused=1, running=1))


#: A laptop window at 150%: the late load's context is opened at its size and density too.
_ZOOMED = Rendering("chromium", "/", 853, 533, "light", "on", zoom=150)

_IGNORED_DENSITY = (
    "late_shift: zoom 150%: the page reads 853x533 at density 1, "
    "asked for 853x533 at density 1.5"
)


class _ZoomedPage(FakePage):
    """A presentable page that also answers the zoom read-back, the driver's own evaluation."""

    def __init__(self, read: object) -> None:
        """`read` is what the page says of its own width, height, and density."""
        super().__init__(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/swap.js"),
        )
        self._read = read
        #: How many times the page was asked for its read-back.
        self.read_backs = 0

    def evaluate(self, source: str, argument: list[object] | None = None) -> object:
        """The read-back for an evaluation with no argument; the probe's answer for the rest.

        Its planted shift never takes, which is enough to show whether the proof was reached.
        """
        if argument is None:
            self.read_backs += 1
            return self._read
        if argument[0] == "plantShift":
            self.asked.append(("plantShift", {}))
            return False
        return super().evaluate(source, argument)


class ZoomReadBackTests(unittest.TestCase):
    """The late load's own context is read back too: a zoom it did not take is never measured.

    The page load's read-back speaks for the page load's context alone. This load opens a
    second one, and a late shift measured in a context that ignored the density would be
    counted on trust.
    """

    def _measure(
        self, read: object, *, settles: bool = True
    ) -> tuple[pass_late_load.LateOutcome, _ZoomedPage]:
        """The late load of `_ZOOMED`, proving, on a page that reads `read` back."""
        page = _ZoomedPage(read)
        with mock.patch.object(
            pass_late_load, "wait_until_settled", return_value=settles
        ):
            outcome = measure(
                page, timeout=ROOMY_TIMEOUT, prove=True, rendering=_ZOOMED
            )
        return outcome, page

    def test_a_faithful_read_back_is_measured(self) -> None:
        outcome, page = self._measure([853, 533, 1.5])
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self.assertEqual(page.read_backs, 1)
        # Past the read-back, the proof is reached.
        self.assertEqual(outcome.verdict, "not planted")

    def test_a_density_the_context_ignored_is_a_fault_and_nothing_is_measured(
        self,
    ) -> None:
        outcome, page = self._measure([853, 533, 1])
        self.assertEqual(outcome.faults, (_IGNORED_DENSITY,))
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        self.assertEqual(outcome.late.reason, _IGNORED_DENSITY)
        # Refused at the read-back: no plant, no verdict, and no CSP finding kept.
        self.assertIsNone(outcome.verdict)
        self.assertEqual(outcome.csp, ())
        self.assertNotIn("plantShift", [operation for operation, _ in page.asked])

    def test_the_read_back_comes_after_the_settle(self) -> None:
        # A page that never settles is refused for that, before it is asked anything more.
        outcome, page = self._measure([853, 533, 1], settles=False)
        (fault,) = outcome.faults
        self.assertIn("still changing", fault)
        self.assertEqual(page.read_backs, 0)

    def test_a_plain_rendering_is_not_asked(self) -> None:
        page = _ZoomedPage(None)
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure(page, timeout=ROOMY_TIMEOUT)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(page.read_backs, 0)


#: The page a held script hands the browser on to, and the one a second hand-off reaches.
_ARRIVED = "http://127.0.0.1:0/arrived.html?from=hand-off"
_FURTHER = "http://127.0.0.1:0/further.html"


class HandOffTests(unittest.TestCase):
    """A page whose released script hands the browser on: the arrived page is held and measured.

    The release marked in the first document is lost with it, and the arrived one starts a
    log of its own with no release in it. Read as it was, that log ended the whole run.
    """

    def _measure(
        self, *hands_on: str, at: str = HANDS_ON_AT_RELEASE
    ) -> tuple[pass_late_load.LateOutcome, FakePage]:
        """The late load of a page whose held head script hands the browser on, settling.

        `at` says when it first does (`_late_fixtures.HANDS_ON_AT_RELEASE` and its kin).
        """
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/hand-off.js"),
            hands_on=hands_on,
            hands_on_at=at,
        )
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            return measure(page, timeout=ROOMY_TIMEOUT), page

    def test_the_arrived_page_is_held_released_and_measured(self) -> None:
        outcome, page = self._measure(_ARRIVED)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        asked = [operation for operation, _ in page.asked]
        # One release marked in each document, the second only once the arrived page is the
        # one shown: a release marked in a document whose scripts were never held is the
        # raced reading this load exists to prevent.
        self.assertEqual(asked.count("markRelease"), 2)
        self.assertLess(
            asked.index("arrived"), len(asked) - asked[::-1].index("markRelease")
        )
        self.assertEqual(page.document, _ARRIVED)
        self._assert_held_until_marked_there(page)

    def test_a_hand_off_while_the_scripts_are_held_waits_for_its_own_release(
        self,
    ) -> None:
        # An inline script hands on before the first release: the release then belongs to the
        # page handed on from, and the arrived page's scripts still wait for their own.
        outcome, page = self._measure(_ARRIVED, at=HANDS_ON_AT_LOAD)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self._assert_held_until_marked_there(page)

    def test_a_release_marked_in_the_arrived_page_is_marked_again_before_its_own(
        self,
    ) -> None:
        # The first mark lands in the arrived page while its scripts are still held; the
        # release that lets them through is marked there again, the time the record keeps.
        outcome, page = self._measure(_ARRIVED, at=HANDS_ON_AT_HOLD)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self._assert_held_until_marked_there(page)
        self.assertEqual(page.log.count(f"mark {_ARRIVED}"), 2)

    def test_a_hold_read_refused_as_the_page_hands_on_is_read_again_there(
        self,
    ) -> None:
        # The page asked first was torn down under the read: that is the hand-off, never a
        # fault, and the arrived page is held, marked and released in its own right.
        outcome, page = self._measure(_ARRIVED, at=HANDS_ON_AT_HOLD_REFUSED)
        self.assertEqual(outcome.faults, ())
        self.assertEqual(outcome.late.status, pass_shift.MEASURED)
        self._assert_held_until_marked_there(page)

    def _assert_held_until_marked_there(self, page: FakePage) -> None:
        """The arrived page's script waited for a release marked in the arrived page.

        Counting the marks alone passes with the arrived script run unheld, so the order in
        which the page saw them is read, and the urls the record was read with.
        """
        arrived_script = f"continue {_ARRIVED}.js"
        self.assertIn(arrived_script, page.log)
        last_mark = max(
            index for index, event in enumerate(page.log) if event.startswith("mark")
        )
        self.assertEqual(page.log[last_mark], f"mark {_ARRIVED}")
        self.assertGreater(page.log.index(arrived_script), last_mark)
        held = [extra["heldUrls"] for op, extra in page.asked if op == "lateShifts"]
        self.assertEqual(held[-1], [f"{_ARRIVED}.js"])

    def test_a_second_hand_off_is_a_fault_naming_all_three_addresses(self) -> None:
        outcome, _page = self._measure(_ARRIVED, _FURTHER)
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: the page handed the browser on more than once, from / to "
                "/arrived.html?from=hand-off to /further.html; one hand-off is followed",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)

    def test_a_hand_off_off_the_served_site_is_a_fault_naming_it(self) -> None:
        outcome, _page = self._measure("http://203.0.113.9/elsewhere")
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: the page handed the browser on to "
                "http://203.0.113.9/elsewhere, off the served site; a hand-off is "
                "followed only on it",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)


class ProbeRecordTests(unittest.TestCase):
    """A record of the wrong shape is this load's fault, never a crash that loses the report."""

    def test_a_malformed_record_is_a_fault_naming_it(self) -> None:
        page = FakePage(
            {"painted": False, "fontsLoaded": True, "blocked": True},
            asks_for=FakeRoute("http://127.0.0.1:0/swap.js"),
            late_shifts=({**PRESENTABLE, "released": "soon"},),
        )
        with mock.patch.object(pass_late_load, "wait_until_settled", return_value=True):
            outcome = measure(page, timeout=ROOMY_TIMEOUT)
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: the probe's record could not be read: "
                "the probe's released is 'soon', not a number",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)


if __name__ == "__main__":
    unittest.main()
