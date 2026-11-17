"""A page measured as a reader asking for less motion: the targets key, the read-back, the line.

Every page is measured with no motion preference, as most readers' browsers send. A page the
targets file lists under `reduced_motion` is measured asking for less motion instead, in both
its loads: one whose motion never ends, a script-drawn animation that is its own content, never
settles, and asked for less it draws one still frame a reader who asks for that sees. Only the
pages listed are, so every other page is still measured as most readers meet it.

What was asked is never trusted: each load reads the preference back from inside its page,
and a page that reads anything else is an instrument fault (`motion_preference_faults`). The
report's facts name each page so measured (`reduced_motion_lines`), and each rendering's
record carries its preference.

Entry point assumptions: the standard library alone, so the targets file, the report and the
CLI load it where Playwright is not installed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, Literal

from pass_markdown import code_span

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_report import RenderingResult
    from pass_targets import Rendering

#: A motion preference, as the engine is asked for it and the media feature reads it.
MotionPreference = Literal["reduce", "no-preference"]

#: The two motion preferences.
REDUCE: Final[MotionPreference] = "reduce"
NO_PREFERENCE: Final[MotionPreference] = "no-preference"

#: The targets file's key, named in each of its refusals.
_KEY = "reduced_motion"


def parse_reduced_motion(value: object, *, pages: Sequence[str]) -> tuple[str, ...]:
    """The optional `reduced_motion`: pages the targets file also lists, each once.

    Raises:
        TargetsError: naming the key, and the page when one is at fault.
    """
    # Deferred: pass_targets reads this parser, and pass_checks, which it can load first, the
    # rest of this module, so at import pass_targets may not have defined its names yet.
    from pass_targets import TargetsError  # noqa: PLC0415 - see the comment above

    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(page, str) for page in value):
        raise TargetsError(f"{_KEY} must be a list of pages, each one pages lists")
    for number, page in enumerate(value):
        if page not in pages:
            raise TargetsError(f"{_KEY} holds {page!r}, which pages does not list")
        if page in value[:number]:
            raise TargetsError(f"{_KEY} holds {page!r} twice")
    return tuple(value)


def motion_preference(rendering: Rendering) -> MotionPreference:
    """The motion preference `rendering` is measured with: `REDUCE` or `NO_PREFERENCE`."""
    return REDUCE if rendering.reduced_motion else NO_PREFERENCE


def motion_preference_faults(reads_reduce: bool, rendering: Rendering) -> list[str]:
    """The fault for a page whose preference, `reads_reduce` or not, is not the one asked."""
    read = REDUCE if reads_reduce else NO_PREFERENCE
    asked = motion_preference(rendering)
    if read == asked:
        return []
    return [f"prefers-reduced-motion reads {read}, asked for {asked}"]


def reduced_motion_lines(results: Sequence[RenderingResult]) -> list[str]:
    """The report's facts line naming each page measured asking for less motion; none if none."""
    pages = dict.fromkeys(
        result.rendering.page for result in results if result.rendering.reduced_motion
    )
    if not pages:
        return []
    named = ", ".join(code_span(page) for page in pages)
    return [f"- Reduced motion asked for: {named}; every other page with no preference"]
