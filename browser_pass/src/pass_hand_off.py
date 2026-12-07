"""A page whose script hands the browser on: the documents it asked for, and what is excused.

A page can replace its own location as it loads: a site's 404 page may, at the addresses
it answers for another page. A visitor who types such an address meets the page it
hands on to, so that is the page measured, by both loads. Both see each document the main
frame asks for (`DocumentTrail`): the page load through the page's requests (`pass_listeners`),
the late-script load through the route that holds its scripts (`pass_late_load`), which holds
the arrived page's scripts too. One hand-off is followed. A second is an instrument fault
naming every address (`hops_fault`), since a page that hands on again and again is no page a
visitor could be said to land on. And a hand-off is followed only on the served site, as a
declared meta refresh is: one anywhere else is an instrument fault naming its address
(`hand_off_fault`).

The document abandoned when the page hands on had requests in flight, and the engine cancels
them as it tears that document down. Firefox and WebKit report each as a failed request, in
their own words (`CANCELED`); Chromium reports none. Only those are excused, and only for a
document a later one replaced: a real failure (a 404, a reset connection) is still a finding,
in either document, and so is a canceled request of the document measured.

Entry point assumptions: the standard library alone, so the report loads it where Playwright is
not installed. A request is anything with Playwright's `url`, `resource_type`, `frame` and
`is_navigation_request`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from pass_checks import display_url
from pass_markdown import code_span
from pass_redirects import same_origin_page

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_report import RenderingResult

#: How each engine reports a request canceled because its document was torn down, measured in
#: the pinned builds on a page whose fetch was still in flight when its script handed on:
#: Firefox's and WebKit's below. Chromium raised no failed request for it at all, there or
#: on a real site's 404 page. Matched whole, so a reworded signal leaves the request a
#: finding again, loudly, never a real failure hidden.
FIREFOX_CANCELED = "NS_BINDING_ABORTED"
WEBKIT_CANCELED = (
    "cancelled"  # spelling: allow[cancelled] WebKit's own error text, matched whole
)
WEBKIT_LINUX_CANCELED = (
    "Load request cancelled"  # spelling: allow[cancelled] Linux WebKit's own error text
)
CANCELED = frozenset({FIREFOX_CANCELED, WEBKIT_CANCELED, WEBKIT_LINUX_CANCELED})

#: How many hand-offs are followed. A page handing on more often than this is a fault.
FOLLOWED_HAND_OFFS = 1


class _Frame(Protocol):
    """The part of Playwright's frame read here."""

    @property
    def parent_frame(self) -> object | None:
        """The frame holding this one; None for the main frame."""


class Request(Protocol):
    """The part of Playwright's request read here."""

    @property
    def url(self) -> str:
        """Where it was sent."""

    @property
    def resource_type(self) -> str:
        """What it asks for: `document` for a page."""

    @property
    def frame(self) -> _Frame:
        """The frame that asked for it."""

    def is_navigation_request(self) -> bool:
        """Whether it navigates its frame."""


def opens_document(request: Request) -> bool:
    """Whether `request` is the main frame asking for a new document: the page, or a hand-off."""
    return (
        request.resource_type == "document"
        and request.is_navigation_request()
        and request.frame.parent_frame is None
    )


class DocumentTrail:
    """Every document the main frame asked for, in order, and how many loads it has fired.

    The first is the page itself; each later one is a hand-off. A load, once seen, is counted
    whichever document fired it.
    """

    def __init__(self) -> None:
        """Nothing asked for yet."""
        self.addresses: list[str] = []
        self.loads = 0

    def saw(self, request: Request) -> bool:
        """Note `request` if it opens a document; whether it did."""
        if not opens_document(request):
            return False
        self.addresses.append(request.url)
        return True

    def saw_load(self, _page: object) -> None:
        """Count one load: Playwright's `load` listener, handed the page."""
        self.loads += 1

    @property
    def handed_on(self) -> bool:
        """Whether the page asked for a document after its own."""
        return len(self.addresses) > 1

    @property
    def current(self) -> int:
        """Which document is the latest asked for, counted from one; none asked is zero."""
        return len(self.addresses)

    def arrived(self, base_url: str) -> str | None:
        """The address the page handed the browser on to, as a report names it; None if none."""
        return display_url(self.addresses[1], base_url) if self.handed_on else None


def hops_fault(trail: DocumentTrail, base_url: str) -> str | None:
    """The fault for a page that handed the browser on more than once, naming every address.

    None when it handed on once at most, which is followed.
    """
    if len(trail.addresses) <= FOLLOWED_HAND_OFFS + 1:
        return None
    chain = " to ".join(display_url(address, base_url) for address in trail.addresses)
    return (
        f"the page handed the browser on more than once, from {chain}; "
        "one hand-off is followed"
    )


def hand_off_fault(trail: DocumentTrail, base_url: str) -> str | None:
    """The fault for a hand-off not followed: a second one, or one off the served site.

    A page may hand on only where a declared meta refresh may point (`same_origin_page`),
    so a page's script cannot send the run to measure another server's page. None for a
    page that handed on to nothing, or once on the served site.
    """
    hops = hops_fault(trail, base_url)
    if hops is not None or not trail.handed_on:
        return hops
    address = trail.addresses[1]
    if same_origin_page(address, base_url) is not None:
        return None
    return (
        f"the page handed the browser on to {address}, off the served site; "
        "a hand-off is followed only on it"
    )


def abandoned(issued_in: int, trail: DocumentTrail, failure: str | None) -> bool:
    """Whether a failed request is one its torn-down document had in flight, and so excused.

    `issued_in` is which document was the latest asked for when the request was sent (counted
    from one, `DocumentTrail.current`), and `failure` the engine's text for the failure.
    Decided when the findings are read, not when the failure arrives: an engine can report
    the cancel before the hand-off's own request.
    """
    return failure in CANCELED and issued_in < trail.current


def hand_off_lines(results: Sequence[RenderingResult]) -> list[str]:
    """The report's facts line naming each hand-off followed, once; none when none was."""
    pairs = dict.fromkeys(
        (result.rendering.page, result.arrived)
        for result in results
        if result.arrived is not None
    )
    if not pairs:
        return []
    named = "; ".join(
        f"{code_span(page)} to {code_span(arrived)}" for page, arrived in pairs
    )
    return [f"- Hand-offs followed: {named}"]
