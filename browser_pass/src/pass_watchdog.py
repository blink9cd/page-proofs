"""A watchdog for the engine calls Playwright gives no timeout: abandon the run, never hang.

`page.evaluate`, `BrowserContext.close` and `Browser.close` take no timeout, and Playwright's
synchronous API may only be called from the thread that started it, so a stalled renderer cannot
be interrupted from another thread either. What a second thread can do is watch the clock. Each
bounded step runs inside `Watchdog.bound`; if it overruns, the watchdog calls `on_expire` from
its own thread. The default, `abandon`, names the step on stderr and ends the process with exit 2
(the tool's "could not measure honestly"), which also closes Playwright's driver pipe, and the
driver then closes its browsers. A hung run therefore fails fast instead of producing nothing.

Entry point assumptions: none beyond the standard library.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Protocol

#: The exit status of an abandoned run: the tool's "could not measure honestly".
EXIT_ABANDONED = 2

#: How long the step's end waits for its watch thread to notice and exit.
_WATCH_JOIN_SECONDS = 5.0


class Bounder(Protocol):
    """Anything that can run a step inside a time bound (the engine accepts a stand-in)."""

    def bound(self, seconds: float, what: str) -> AbstractContextManager[None]:
        """A context manager running its block inside `seconds`, naming the step `what`."""
        ...  # pragma: no cover - a protocol has no body to run


def abandon(what: str) -> None:
    """Report the overrun step and end the process at once with `EXIT_ABANDONED`.

    The report is best effort; the exit happens even when stderr cannot take it.
    """
    try:
        sys.stderr.write(
            f"browser_pass: {what} did not finish in time; abandoning the run\n"
        )
        # os._exit skips the interpreter's shutdown, its flush of buffered streams
        # included, so the message is flushed here or it could die with the process.
        sys.stderr.flush()
    finally:
        # Unconditional, because the exit is the point: a stderr that is closed, a broken
        # pipe or None raises above, and an error escaping here would end only the watch
        # thread, silently, leaving the call it watches hung for good.
        os._exit(EXIT_ABANDONED)


def check_bound(seconds: float) -> None:
    """Refuse a bound the watch thread could not wait out, before any step runs.

    Zero, a negative number, a bool, and NaN are refused; a bound past `threading.TIMEOUT_MAX`
    (infinity included) raises inside the watch thread's first wait, which would kill the
    thread silently and leave the step unbounded.

    Raises:
        ValueError: `seconds` is a bool, or not more than 0 and at most
            `threading.TIMEOUT_MAX`.
    """
    if isinstance(seconds, bool) or not 0 < seconds <= threading.TIMEOUT_MAX:
        raise ValueError(
            "a bound must be more than 0 and at most "
            f"{threading.TIMEOUT_MAX} seconds, not {seconds!r}"
        )


class Watchdog:
    """Runs `on_expire(what)` from a watch thread when a bounded step overruns."""

    def __init__(self, on_expire: Callable[[str], None] = abandon) -> None:
        """Keep the expiry action; the default abandons the whole run."""
        self.on_expire = on_expire

    @contextmanager
    def bound(self, seconds: float, what: str) -> Iterator[None]:
        """Run the block; if it is still running after `seconds`, call `on_expire(what)`.

        Raises `ValueError` on entry, before the block runs, for a bound that is not
        positive or is longer than a lock can wait.
        """
        check_bound(seconds)
        finished = threading.Event()

        def watch() -> None:
            if not finished.wait(timeout=seconds):
                self.on_expire(what)

        watcher = threading.Thread(target=watch, name=f"watchdog: {what}", daemon=True)
        watcher.start()
        try:
            yield
        finally:
            finished.set()
            watcher.join(timeout=_WATCH_JOIN_SECONDS)
