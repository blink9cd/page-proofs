"""How long one rendering may take before its watchdog abandons it, counted in `--timeout`s.

The probe's `evaluate` and every `close` take no timeout of their own, so each rendering runs
inside a watchdog's bound (`pass_watchdog`). That bound must cover the slowest honest
rendering, or a slow page trips the watchdog where it should have got the fault of the step
that ran out. Each step that waits may take one `--timeout`; the probe calls between them are
quick and the margin covers them.

A page whose script hands the browser on is measured where it lands (`pass_hand_off`), so the
steps made in each page run once per document followed: the page load is measured again in the
arrived page, and the late-script load holds, releases and measures it in its own round.

Entry point assumptions: the standard library alone, and pure arithmetic.
"""

from __future__ import annotations

from pass_hand_off import FOLLOWED_HAND_OFFS
from pass_states import state_bound
from pass_targets import State

#: How many pages one rendering can be measured in: its own, and each it is handed on to.
DOCUMENTS = FOLLOWED_HAND_OFFS + 1

#: The page load's steps made once: its navigation, its proof's wait, and its CSP plant's wait.
PAGE_LOAD_ONCE_TIMEOUTS = 3

#: The page load's steps made in each page: the wait until it is the page shown, its settle.
PAGE_LOAD_PER_DOCUMENT_TIMEOUTS = 2

#: The late-script load's step made once: its navigation.
LATE_LOAD_ONCE_TIMEOUTS = 1

#: The late-script load's steps made in each page: the wait until it is the page shown, the
#: hold until it paints, the wait for its load or a hand-off, the load itself, the wait until
#: it is presentable, its settle and its proof.
LATE_LOAD_PER_DOCUMENT_TIMEOUTS = 7

#: One rendering's bound, in `--timeout`s, before its state's steps, its picture and its margin.
RENDER_BOUND_TIMEOUTS = (
    PAGE_LOAD_ONCE_TIMEOUTS
    + LATE_LOAD_ONCE_TIMEOUTS
    + DOCUMENTS * (PAGE_LOAD_PER_DOCUMENT_TIMEOUTS + LATE_LOAD_PER_DOCUMENT_TIMEOUTS)
)

#: What one rendering's bound adds for the quick probe calls between its steps.
RENDER_BOUND_MARGIN_SECONDS = 30.0


def rendering_bound(timeout: float, state: State | None = None) -> float:
    """How long one rendering may take, at `timeout` per step, before it is abandoned.

    A rendering of a `state` is given its steps' time on top (`pass_states.state_bound`), in
    each page it is measured in.
    """
    return (
        RENDER_BOUND_TIMEOUTS * timeout
        + RENDER_BOUND_MARGIN_SECONDS
        + DOCUMENTS * state_bound(state, timeout)
    )
