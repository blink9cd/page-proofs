"""The late-script load's hold: every script held until the page has painted, then released.

The late-script load (`pass_late_load`) decides the race between a page's first paint and its
scripts by holding every script request (`ScriptHold`) until the page has painted in its own
fonts, or at once when a held script is one the page cannot paint without, marking the release
inside the page, and only then letting them through (`hold_until_painted`).

A page that hands the browser on (`pass_hand_off`) is held again, however early it does: each
script is held for the document latest asked for when it was requested, and a release lets
through only its own document's scripts and those before it. So whether the hand-off comes
from a released script or from an inline one while the scripts are still held, the arrived
page's scripts wait, and `released_where_it_lands` waits until that page is the one shown
(`pass_arrival`), then holds and releases it the same way, marking the release in the page the
visitor lands on. A release is never marked in a document whose scripts were let through
unheld. One hand-off is followed; the hold never starts a third time, so a chain shows itself
at once rather than waiting `--timeout` out.

Entry point assumptions: Playwright is importable; the route handler is installed before the
page's navigation, and the trail's `load` listener with it.
"""

from __future__ import annotations

import time

from pass_arrival import arrival_fault
from pass_checks import first_line, poll_until
from pass_hand_off import FOLLOWED_HAND_OFFS, DocumentTrail
from pass_probe import POLL_INTERVAL_SECONDS, pause, probe
from pass_shift import HoldState, hold_state_from
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Route


class ScriptHold:
    """Holds each document's scripts until that document's release; anything else goes through.

    It also notes each document the main frame asks for (`trail`). A script is held for the
    document that was the latest asked for when it was requested, and only that document's
    release, or a later one's, lets it through: so a page that hands the browser on while its
    own scripts are still held, an inline script's hand-off, leaves the arrived page's scripts
    waiting for a release of their own. Only the documents followed (`pass_hand_off`) are held.
    """

    def __init__(self) -> None:
        """Start holding."""
        self._released_through = 0
        self._held: list[tuple[int, Route]] = []
        self.trail = DocumentTrail()

    @property
    def released_through(self) -> int:
        """The latest document released, counted from one as `DocumentTrail.current`; 0 if none."""
        return self._released_through

    def route(self, route: Route) -> None:
        """Playwright's route handler: hold a script its document's release has not come for."""
        request = route.request
        self.trail.saw(request)
        document = self.trail.current
        if request.resource_type == "script" and self._holds(document):
            self._held.append((document, route))
        else:
            route.continue_()

    def _holds(self, document: int) -> bool:
        """Whether a script asked for while `document` is the latest is held.

        Until its release, and for the documents followed alone: the hold never starts a third
        time, so a chain shows itself rather than waiting `--timeout` out.
        """
        return self._released_through < document <= FOLLOWED_HAND_OFFS + 1

    def release(self, document: int) -> list[str]:
        """Let through each script held for `document` or an earlier one, in order.

        Returns the urls of those held for `document` itself: an earlier document's were asked
        for by a page the browser has left, which is not the page measured. A script held for
        a later document stays held. The list is settled first: a released script can hand the
        browser on while the rest are let through, and the arrived page's scripts, held for
        it, wait for their own release.
        """
        self._released_through = max(self._released_through, document)
        due = [held for held in self._held if held[0] <= document]
        self._held = [held for held in self._held if held[0] > document]
        for _asked_in, route in due:
            route.continue_()
        return [route.request.url for asked_in, route in due if asked_in == document]


def released_where_it_lands(
    page: Page, hold: ScriptHold, base_url: str, *, timeout: float
) -> tuple[list[str], str | None]:
    """Release the held scripts once painted, in each document until the page stays on one.

    Returns the urls released in the page measured, and the fault that stops the load, if one
    does. Each round belongs to the document latest asked for as it starts: it waits until
    that page is the one shown (`pass_arrival`), holds until it has painted, marks the release
    and lets through that document's scripts. A round during which the page asked for a newer
    document proves nothing about where its mark landed, so the next round marks the release
    again in the newer one, whose scripts are still held, and only then lets them through. A
    third document is refused unread (`arrival_fault`), so this ends.
    """
    trail = hold.trail
    while True:
        document = trail.current
        fault = arrival_fault(page, trail, base_url, timeout=timeout, loaded=False)
        if fault is not None:
            return [], fault
        held, fault = _released_once_painted(page, hold, document, timeout=timeout)
        if trail.current != document:
            continue
        if fault is not None:
            return held, fault
        if not poll_until(
            lambda: trail.loads > 0 or trail.current != document,
            pause=pause(page),
            clock=time.monotonic,
            within=timeout,
            interval=POLL_INTERVAL_SECONDS,
        ):
            return held, f"the page did not finish loading after {timeout:g}s"
        if trail.current == document:
            return held, None


def _released_once_painted(
    page: Page, hold: ScriptHold, document: int, *, timeout: float
) -> tuple[list[str], str | None]:
    """Hold the shown page's scripts until it has painted, then release `document`'s.

    Returns the urls released, and the fault that stops the load, if one does.
    """
    try:
        held, released, state = hold_until_painted(
            page, hold, document, timeout=timeout
        )
    except PlaywrightError as error:
        fault = f"the held scripts could not be released: {first_line(error)}"
        return [], fault
    if not released and state.painted:
        # Cut short while its fonts were still arriving: a face swapping in after the release
        # would be charged to the scripts, which is what waiting for the fonts prevents.
        return held, (
            f"the page's fonts had not loaded after {timeout:g}s, so a face swapping in "
            "later cannot be told from a late script"
        )
    return held, None


def hold_until_painted(
    page: Page, hold: ScriptHold, document: int, *, timeout: float
) -> tuple[list[str], bool, HoldState]:
    """Hold the scripts until the page paints or cannot, mark the release, release `document`'s.

    Returns the held urls, whether the hold ended on its own terms rather than running out of
    `timeout`, and the last state read. A page that never painted is released anyway and left
    to `pass_shift.record_faults`, since a held script blocking the rendering makes it
    measurable; one that painted but never finished its fonts is the caller's to refuse.
    """
    state = HoldState(painted=False, fonts_loaded=False, blocked=False)

    def ended() -> bool:
        nonlocal state
        state = hold_state_from(probe(page, "holdState"))
        return state.ended

    released = poll_until(
        ended,
        pause=pause(page),
        clock=time.monotonic,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    )
    probe(page, "markRelease")
    return hold.release(document), released, state
