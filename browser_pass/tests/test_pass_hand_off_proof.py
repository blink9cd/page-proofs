"""Grouped suite: the page load's picture and proof, on a page that hands the browser on.

Through stand-ins: a picture of the page left behind is removed, every tile of it, once the
page is pictured again where it lands; and the proof is held to the same "was this the same
document?" check as every other reading, so a hand-off during it is followed (or, as a second
hop, refused) rather than trusted or raised. `test_pass_hand_off_loads.py` holds the rest of
the page load's hand-off; the live boundary is `test_pass_hand_off_live.py`'s.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

# First, beside this module: it puts the tool's private src/ on sys.path for every import after it.
from _hand_off_fixtures import ARRIVED, BASE_URL, FURTHER, PAGE, Request

import pass_arrival
import pass_engine
import pass_report
import pass_screenshots
from pass_motion import NO_MOTION
from pass_targets import Rendering
from pass_tiles import TILE_DEVICE_PIXELS
from playwright.sync_api import Error as PlaywrightError

_RENDERING = Rendering("chromium", "/gone", 390, 844, "light", "on")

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

#: A page taller than one tile, so its picture is taken in two.
_TALL = [390, TILE_DEVICE_PIXELS + 1, 1]

#: A page that fits one picture.
_SHORT = [390, 844, 1]


class _HandingPage:
    """The page load's stand-in page and listeners, which hands on as a test scripts it.

    `goto` asks for `loaded` documents; the arrival read always says the page has arrived; each
    picture's size read answers the next of `sizes`, and the first picture taken asks for
    each of `while_pictured`.
    """

    def __init__(
        self,
        *loaded: str,
        sizes: tuple[list[int], ...] = (_SHORT,),
        while_pictured: tuple[str, ...] = (),
    ) -> None:
        """A page asking for `loaded` as it loads; see the class docstring for the rest."""
        self.page = mock.Mock()
        self.listeners = pass_engine.Listeners(self.page, BASE_URL)
        self._loaded = loaded
        self._sizes = list(sizes)
        self._while_pictured = list(while_pictured)
        self.page.goto.side_effect = self._goto
        self.page.evaluate.side_effect = self._evaluate
        self.page.screenshot.side_effect = self._screenshot

    def hand_on(self, *addresses: str) -> None:
        """Ask for a document at each of `addresses`, as the page's script does."""
        for address in addresses:
            self.listeners.trail.saw(Request(address))

    def _goto(self, _url: str, **_options: object) -> None:
        self.hand_on(*self._loaded)

    def _evaluate(self, expression: str, *_argument: object) -> object:
        if expression == pass_screenshots.PAGE_SIZE:
            return self._sizes.pop(0) if len(self._sizes) > 1 else self._sizes[0]
        assert expression == pass_arrival.ARRIVED, expression
        return True

    def _screenshot(self, **_options: object) -> bytes:
        self.hand_on(*self._while_pictured)
        self._while_pictured.clear()
        return b"picture"


def _measure(
    handing: _HandingPage, *, prove: bool, screenshots: Path | None = None
) -> pass_report.RenderingResult:
    """The engine's `measure` of `handing`'s page, its probe answering `_RECORDS`."""
    with (
        mock.patch.object(
            pass_engine, "probe", lambda _page, operation: _RECORDS[operation]
        ),
        mock.patch.object(pass_engine, "_settle", return_value=(True, NO_MOTION)),
    ):
        return pass_engine.measure(
            handing.page,
            handing.listeners,
            _RENDERING,
            BASE_URL,
            timeout=1.0,
            prove=prove,
            screenshots=screenshots,
        )


class PictureDiscardTests(unittest.TestCase):
    """A picture of the page left behind is removed once the arrived page is pictured."""

    def test_only_the_arrived_page_s_picture_is_left(self) -> None:
        # The page left behind is tall, so pictured in two tiles; the arrived page fits one.
        # The arrived page's picture takes the first tile's name, so the second tile would be
        # left beside it, showing no page a visitor lands on, were it not removed.
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        folder = Path(scratch.name) / "run" / "screenshots"
        handing = _HandingPage(PAGE, sizes=(_TALL, _SHORT), while_pictured=(ARRIVED,))
        result = _measure(handing, prove=False, screenshots=folder)
        name = pass_screenshots.screenshot_name(_RENDERING)
        self.assertEqual(result.faults, ())
        self.assertEqual(result.pictures, (f"screenshots/{name}",))
        self.assertEqual(sorted(path.name for path in folder.iterdir()), [name])
        self.assertEqual(handing.page.screenshot.call_count, 3)


class _Proof:
    """A stand-in proof: each call may hand the browser on, and may then raise.

    Each step is the addresses the page asks for mid-proof and whether the proof's read is
    then refused, as a read of a page torn down is. Its verdict names the call it came from.
    """

    def __init__(
        self, handing: _HandingPage, *steps: tuple[tuple[str, ...], bool]
    ) -> None:
        """Steps as the class docstring says, one per call, the last one for good."""
        self._handing = handing
        self._steps = list(steps)
        self.calls = 0

    def __call__(self, *_args: object, **_options: object) -> dict[str, str]:
        """Prove once, as the next step says."""
        self.calls += 1
        addresses, refused = (
            self._steps.pop(0) if len(self._steps) > 1 else self._steps[0]
        )
        self._handing.hand_on(*addresses)
        if refused:
            raise PlaywrightError("Execution context was destroyed")
        return {"page_overflow": f"proof {self.calls}"}


class ProofWhereItLandsTests(unittest.TestCase):
    """The proof is a reading like any other: never trusted from a document the page left."""

    def _proved(
        self, handing: _HandingPage, *steps: tuple[tuple[str, ...], bool]
    ) -> tuple[pass_report.RenderingResult, int]:
        """`measure`, proving with a `_Proof` of `steps`; the result and the proof's calls."""
        proof = _Proof(handing, *steps)
        with mock.patch.object(pass_engine, "_prove", proof):
            result = _measure(handing, prove=True)
        return result, proof.calls

    def test_a_proof_cut_short_by_a_hand_off_is_made_again_where_it_lands(
        self,
    ) -> None:
        handing = _HandingPage(PAGE)
        result, calls = self._proved(handing, ((ARRIVED,), True), ((), False))
        self.assertEqual(result.faults, ())
        self.assertEqual(result.verdicts, {"page_overflow": "proof 2"})
        self.assertEqual(calls, 2)

    def test_a_proof_the_page_handed_on_during_is_made_again_where_it_lands(
        self,
    ) -> None:
        # Not cut short: its verdict mixes two documents, so it is dropped, not trusted.
        handing = _HandingPage(PAGE)
        result, calls = self._proved(handing, ((ARRIVED,), False), ((), False))
        self.assertEqual(result.faults, ())
        self.assertEqual(result.verdicts, {"page_overflow": "proof 2"})
        self.assertEqual(calls, 2)

    def test_a_second_hand_off_during_the_proof_is_the_rendering_s_fault(
        self,
    ) -> None:
        handing = _HandingPage(PAGE, ARRIVED)
        result, _calls = self._proved(handing, ((FURTHER,), False))
        (fault,) = result.faults
        self.assertIn("/gone to /arrived.html?from=gone to /further.html", fault)
        self.assertEqual((result.findings, result.verdicts), ({}, {}))

    def test_a_proof_refused_with_no_hand_off_is_not_swallowed(self) -> None:
        handing = _HandingPage(PAGE)
        with self.assertRaises(PlaywrightError):
            self._proved(handing, ((), True))


if __name__ == "__main__":
    unittest.main()
