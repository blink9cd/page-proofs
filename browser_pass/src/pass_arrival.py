"""Waiting for the page a script handed the browser on to: in the browser's hands, until it is.

Once a page has asked for the document it hands on to (`pass_hand_off.DocumentTrail`), the
browser is between two documents, and anything read from the page then may be read from the
one being torn down. So both loads wait until the document shown is the one asked for, as
its own navigation entry names it (whatever the page later writes into its address bar with
`history.replaceState`, which leaves that entry alone), and the page load waits for its
`load` as well. A read made while the old document is torn down fails, and the next poll reads
the new one. One hand-off is followed, on the served site only; a page that handed on more
than once, or anywhere else, is refused here (`pass_hand_off.hand_off_fault`).

A page can hand on after either load has started reading it, too, so neither trusts a reading
made while the page asked for a later document (`attempted_in`): the page load makes its whole
measurement again where the page lands (`measured_where_it_lands`), and the late-script load
follows the arrived page through its own release (`pass_late_load`).

The address is compared whole, its fragment aside. A hand-off the server answers with a
redirect therefore never arrives, and is refused once `--timeout` runs out, naming it.

Entry point assumptions: Playwright is importable; the page is anything with its `evaluate`
and `wait_for_timeout`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from pass_checks import ProbeError, display_url, poll_until
from pass_hand_off import DocumentTrail, hand_off_fault
from pass_probe import POLL_INTERVAL_SECONDS, pause
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

#: Whether the document shown is the one at `address` (and, with `loaded`, has fired `load`),
#: as its own navigation entry names it.
ARRIVED = """([address, loaded]) => {
  const [entry] = performance.getEntriesByType("navigation");
  const whole = (url) => url.split("#")[0];
  return entry !== undefined && whole(entry.name) === whole(address) &&
    (!loaded || document.readyState === "complete");
}"""

#: What an attempt made where the page lands produces: the page load's result, or the
#: late-script load's outcome.
T = TypeVar("T")


class HandedOn(Exception):
    """An attempt was cut short by the page handing the browser on: its read hit a page gone."""


def arrival_fault(
    page: Page, trail: DocumentTrail, base_url: str, *, timeout: float, loaded: bool
) -> str | None:
    """Wait for the page `trail` says the browser was handed on to; the fault if it never came.

    None at once for a page that handed on to nothing. With `loaded`, the arrived page must
    have fired `load` too. A page that handed on more than once, or off the served site, is
    its own fault, and is not waited for.
    """
    if not trail.handed_on:
        return None
    refused = hand_off_fault(trail, base_url)
    if refused is not None:
        return refused
    address = trail.addresses[1]
    if poll_until(
        lambda: _shows(page, address, loaded=loaded),
        pause=pause(page),
        clock=time.monotonic,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    ):
        return None
    reached = "loaded" if loaded else "opened"
    return (
        f"the page handed the browser on to {display_url(address, base_url)}, which "
        f"had not {reached} after {timeout:g}s"
    )


def measured_where_it_lands(
    page: Page,
    trail: DocumentTrail,
    base_url: str,
    attempt: Callable[[], T],
    refused: Callable[[str], T],
    *,
    timeout: float,
    discarded: Callable[[T], None] = lambda _outcome: None,
) -> T:
    """`attempt` the page load's measurement where the page lands; `refused` names a fault.

    `load` can be the abandoned document's when it finishes before the hand-off's request is
    even seen, and a hand-off can come at any point after: measured so, an engine destroyed the
    page's context mid-settle and ended the run, and what was read after a settle belonged to
    no page a visitor lands on. So an attempt the page handed on during, cut short by that or
    not, is made again in the arrived page, and what it made is `discarded`. Each round needs a
    document more, and a third is refused unread (`arrival_fault`), so this ends.
    """
    while True:
        # Noted before the wait: a hand-off asked for during it is followed as well.
        document = trail.current
        fault = arrival_fault(page, trail, base_url, timeout=timeout, loaded=True)
        if fault is not None:
            return refused(fault)
        try:
            outcome, stayed = attempted_in(document, trail, attempt)
        except HandedOn:
            continue
        if stayed:
            return outcome
        discarded(outcome)


def attempted_in(
    document: int, trail: DocumentTrail, attempt: Callable[[], T]
) -> tuple[T, bool]:
    """`attempt`'s outcome, and whether `document` is still the latest the page asked for.

    `document` is counted from one, as `DocumentTrail.current` counts it. Whatever an attempt
    read once the page asked for a later one may be read from the page being torn down.

    Raises:
        HandedOn: the attempt was cut short, the page having asked for a later document: by a
            read of the page being torn down, or by a record of the wrong shape, as a page
            arrived at reads with no release marked in it yet. It is measured where it lands.
        PlaywrightError: a read was refused with no hand-off to account for it.
        ProbeError: a record was of the wrong shape with no hand-off to account for it.
    """
    try:
        outcome = attempt()
    except (PlaywrightError, ProbeError) as error:
        if trail.current == document:
            raise
        raise HandedOn from error
    return outcome, trail.current == document


def _shows(page: Page, address: str, *, loaded: bool) -> bool:
    """Whether `page` shows the document at `address` (loaded, with `loaded`)."""
    try:
        return page.evaluate(ARRIVED, [address, loaded]) is True
    except PlaywrightError:
        # Read while the old document was torn down: its context went with it. The next poll
        # reads the new one, and a page that never arrives runs out the bound and is refused.
        return False
