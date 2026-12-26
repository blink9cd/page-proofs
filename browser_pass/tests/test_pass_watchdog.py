"""Grouped suite: the watchdog that bounds the engine calls Playwright gives no timeout."""

from __future__ import annotations

import contextlib
import errno
import io
import math
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))
# The shared runner, a folder beside this tool's own, named rather than searched for, so a
# same-named folder above the clone is never imported in its place, and put just after src/,
# ahead of every installed distribution, so none of the same name can shadow it.
sys.path.insert(1, str(_TOOL_DIR.parent / "bounded_run"))

import bounded_run  # noqa: E402 - a folder beside the tool's, via the insert above
import pass_watchdog  # noqa: E402 - the tool's private src/, via the insert above

#: Long enough that a step inside it never overruns on a loaded machine.
_GENEROUS = 30.0

#: Short enough that a test waiting past it stays quick.
_SHORT = 0.05


class _ProcessEndedError(Exception):
    """Raised by the stand-in for `os._exit`, because the real call never returns."""


class _BrokenStderr(io.StringIO):
    """A stderr whose `write` or `flush` fails as a closed fd 2 or broken pipe does."""

    def __init__(self, failing_step: str) -> None:
        super().__init__()
        self._failing_step = failing_step

    def write(self, text: str) -> int:
        if self._failing_step == "write":
            raise OSError(errno.EPIPE, os.strerror(errno.EPIPE))
        return super().write(text)

    def flush(self) -> None:
        if self._failing_step == "flush":
            raise OSError(errno.EBADF, os.strerror(errno.EBADF))
        super().flush()


def _abandon_recording_exits(what: str, stderr: io.StringIO | None) -> list[int]:
    """Run `abandon(what)` against `stderr`; return each code `os._exit` was called with."""
    exits: list[int] = []

    def end_process(code: int) -> None:
        exits.append(code)
        raise _ProcessEndedError

    with (
        mock.patch.object(os, "_exit", side_effect=end_process),
        contextlib.redirect_stderr(stderr),
        contextlib.suppress(_ProcessEndedError),
    ):
        pass_watchdog.abandon(what)
    return exits


class BoundTests(unittest.TestCase):
    """A step that finishes in time is left alone; one that overruns is abandoned."""

    def test_a_step_that_finishes_in_time_never_fires(self) -> None:
        fired: list[str] = []
        watchdog = pass_watchdog.Watchdog(on_expire=fired.append)
        with watchdog.bound(_GENEROUS, "a quick step"):
            pass
        self.assertEqual(fired, [])

    def test_a_step_that_overruns_fires_once_naming_the_step(self) -> None:
        fired = threading.Event()
        names: list[str] = []

        def expire(what: str) -> None:
            names.append(what)
            fired.set()

        watchdog = pass_watchdog.Watchdog(on_expire=expire)
        with watchdog.bound(_SHORT, "the probe's layout"):
            self.assertTrue(fired.wait(timeout=_GENEROUS))
        self.assertEqual(names, ["the probe's layout"])

    def test_the_watch_ends_with_the_step(self) -> None:
        fired = threading.Event()
        watchdog = pass_watchdog.Watchdog(on_expire=lambda _what: fired.set())
        with watchdog.bound(_SHORT, "a quick step"):
            pass
        # Wait well past the bound: a watch still running would fire within it.
        self.assertFalse(fired.wait(timeout=_SHORT * 4))

    def test_invalid_bounds_are_refused_before_starting_a_watch(self) -> None:
        bad_bounds: tuple[float, ...] = (
            0.0,
            -1.0,
            math.nan,
            math.inf,
            -math.inf,
            True,
            False,
            1e12,
            threading.TIMEOUT_MAX * 2,
        )
        for seconds in bad_bounds:
            with self.subTest(seconds=seconds):
                with self.assertRaises(ValueError):
                    pass_watchdog.check_bound(seconds)
                fired: list[str] = []
                watchdog = pass_watchdog.Watchdog(on_expire=fired.append)
                before = set(threading.enumerate())
                bounded = watchdog.bound(seconds, "a bad bound")
                with self.assertRaises(ValueError):
                    bounded.__enter__()
                new_watches = [
                    t
                    for t in threading.enumerate()
                    if t not in before and "a bad bound" in t.name
                ]
                self.assertEqual(new_watches, [])
                self.assertEqual(fired, [])

    def test_longest_lock_bound_is_accepted(self) -> None:
        fired: list[str] = []
        watchdog = pass_watchdog.Watchdog(on_expire=fired.append)
        with watchdog.bound(threading.TIMEOUT_MAX, "the longest bound"):
            pass
        self.assertEqual(fired, [])


class AbandonTests(unittest.TestCase):
    """The default expiry ends the whole process with exit 2 and says why."""

    def test_abandon_exits_two_naming_the_step(self) -> None:
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); import pass_watchdog; "
            "pass_watchdog.abandon('closing webkit'); print('still running')"
        )
        done = bounded_run.run_bounded(
            [sys.executable, "-c", script, str(_TOOL_DIR / "src")], timeout=_GENEROUS
        )
        self.assertEqual(done.returncode, pass_watchdog.EXIT_ABANDONED)
        self.assertIn("closing webkit", done.stderr)
        self.assertNotIn("still running", done.stdout)

    def test_the_default_watchdog_abandons(self) -> None:
        self.assertIs(pass_watchdog.Watchdog().on_expire, pass_watchdog.abandon)

    def test_exit_two_is_the_cannot_measure_code(self) -> None:
        self.assertEqual(pass_watchdog.EXIT_ABANDONED, 2)

    def test_abandon_exits_when_stderr_write_flush_closed_or_missing(self) -> None:
        closed = io.StringIO()
        closed.close()
        cases: tuple[tuple[str, io.StringIO | None], ...] = (
            ("write-error", _BrokenStderr("write")),
            ("flush-error", _BrokenStderr("flush")),
            ("closed", closed),
            ("none", None),
        )
        for label, stream in cases:
            with self.subTest(label=label):
                self.assertEqual(
                    _abandon_recording_exits("closing webkit", stream),
                    [pass_watchdog.EXIT_ABANDONED],
                )

    def test_abandon_writes_flushes_and_exits_in_order(self) -> None:
        events: list[str] = []

        class _RecordingStream(io.StringIO):
            def write(self, text: str) -> int:
                events.append("write")
                return super().write(text)

            def flush(self) -> None:
                events.append("flush")
                super().flush()

        stream = _RecordingStream()
        with (
            mock.patch.object(
                os, "_exit", side_effect=lambda code: events.append(f"exit {code}")
            ),
            contextlib.redirect_stderr(stream),
        ):
            pass_watchdog.abandon("closing webkit")
        self.assertIn("closing webkit", stream.getvalue())
        self.assertEqual(
            events, ["write", "flush", f"exit {pass_watchdog.EXIT_ABANDONED}"]
        )

    def test_abandon_exits_two_in_child_with_fd_2_closed(self) -> None:
        script = (
            "import os, sys; os.close(2); sys.path.insert(0, sys.argv[1]); "
            "import pass_watchdog; pass_watchdog.abandon('closing webkit'); "
            "print('still running')"
        )
        done = bounded_run.run_bounded(
            [sys.executable, "-c", script, str(_TOOL_DIR / "src")], timeout=_GENEROUS
        )
        self.assertEqual(done.returncode, pass_watchdog.EXIT_ABANDONED)
        self.assertNotIn("still running", done.stdout)


if __name__ == "__main__":
    unittest.main()
