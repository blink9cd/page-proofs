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

import math
import threading
from collections.abc import Mapping, Sequence

from pass_extension import Isolation
from pass_hand_off import FOLLOWED_HAND_OFFS
from pass_targets import Rendering, State
from pass_watchdog import check_bound

#: Milliseconds per second, for converting state `wait_ms` steps into seconds.
_MS_PER_SECOND = 1000.0

#: How many launches each engine gets to load an extension: Firefox one relaunch more.
EXTENSION_LAUNCHES: Mapping[str, int] = {"chromium": 1, "firefox": 2}

#: Contexts a rendering opens: its own, and its late-script load's.
CONTEXTS_PER_RENDERING = 2

#: A persistent context that has not closed (and its browser with it) in this long has wedged.
PERSISTENT_CLOSE_SECONDS = 60.0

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


def state_bound(state: State | None, timeout: float) -> float:
    """What reaching `state` adds to its rendering's watchdog bound, in seconds; none for a load.

    Each action may take one `timeout` (a wait takes its own length, and is given both), and so
    may the settle after the actions.
    """
    if state is None:
        return 0.0
    waits_ms = sum(action.ms or 0 for action in state.actions)
    return timeout * (len(state.actions) + 1) + waits_ms / _MS_PER_SECOND


def extension_bound(engine: str, timeout: float) -> float:
    """What loading an extension for `engine` adds to a rendering's bound, in seconds."""
    per_launch = 2 * timeout + PERSISTENT_CLOSE_SECONDS
    return CONTEXTS_PER_RENDERING * EXTENSION_LAUNCHES[engine] * per_launch


def rendering_bound(timeout: float, state: State | None = None) -> float:
    """How long one rendering may take, at `timeout` per step, before it is abandoned.

    A rendering of a `state` is given its steps' time on top (`state_bound`), in
    each page it is measured in.
    """
    return (
        RENDER_BOUND_TIMEOUTS * timeout
        + RENDER_BOUND_MARGIN_SECONDS
        + DOCUMENTS * state_bound(state, timeout)
    )


def max_base_timeout() -> float:
    """Largest `--timeout` whose base rendering bound still fits `threading.TIMEOUT_MAX`."""
    return (threading.TIMEOUT_MAX - RENDER_BOUND_MARGIN_SECONDS) / RENDER_BOUND_TIMEOUTS


def max_rendering_bound(
    timeout: float,
    renderings: Sequence[Rendering],
    states: Sequence[State],
    isolation: Isolation,
    *,
    screenshots: bool,
) -> float:
    """Worst-case per-rendering watchdog bound across `renderings`, in seconds."""
    by_name = {state.name: state for state in states}
    picture = DOCUMENTS * timeout if screenshots else 0.0
    return max(
        (
            rendering_bound(timeout, None if r.state is None else by_name[r.state])
            + (
                extension_bound(r.engine, timeout)
                if isolation.extension(r.engine) is not None
                else 0.0
            )
            + picture
            for r in renderings
        ),
        default=rendering_bound(timeout, None) + picture,
    )


def bound_problem(
    timeout: float,
    renderings: Sequence[Rendering],
    states: Sequence[State],
    isolation: Isolation,
    *,
    screenshots: bool,
) -> str | None:
    """Why `timeout` overruns `Watchdog`'s limit for this run, or `None` when it fits."""
    worst = max_rendering_bound(
        timeout, renderings, states, isolation, screenshots=screenshots
    )
    try:
        check_bound(worst)
    except ValueError:
        limit = math.floor(threading.TIMEOUT_MAX)
        return (
            f"--timeout {timeout:g}s gives a per-rendering watchdog bound of "
            f"{worst:g}s, past the platform limit of {limit}s"
        )
    return None
