"""Grouped suite: `--timeout` bounds and `run_options.check_bound` validation."""

from __future__ import annotations

import contextlib
import io
import math
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lighthouse_run  # noqa: E402 - import follows the sys.path bootstrap above
import run_options  # noqa: E402 - tool's private src/, put on sys.path by lighthouse_run


class TimeoutBoundTests(unittest.TestCase):
    """`--timeout` and `check_bound` refuse non-positive, non-finite, bool, and overlong bounds."""

    def test_check_bound_refuses_invalid_values_and_accepts_valid_range(self) -> None:
        bad_values: tuple[float, ...] = (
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
        for bad in bad_values:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                run_options.check_bound(bad)
        run_options.check_bound(0.5)
        run_options.check_bound(threading.TIMEOUT_MAX)

    def test_cli_timeout_refuses_non_positive_non_finite_and_overlong(self) -> None:
        for bad in (
            "soon",
            "0",
            "-5",
            "nan",
            "inf",
            "-inf",
            "1e12",
            str(threading.TIMEOUT_MAX * 2),
        ):
            err_buf = io.StringIO()
            with (
                self.subTest(bad=bad),
                contextlib.redirect_stderr(err_buf),
                self.assertRaises(SystemExit) as caught,
            ):
                lighthouse_run.build_parser().parse_args(
                    ["--root", ".", f"--timeout={bad}"]
                )
            self.assertEqual(caught.exception.code, 2)
            if bad != "soon":
                self.assertIn(
                    str(math.floor(threading.TIMEOUT_MAX)), err_buf.getvalue()
                )
        args = lighthouse_run.build_parser().parse_args(
            ["--root", ".", "--timeout", str(threading.TIMEOUT_MAX)]
        )
        self.assertEqual(args.timeout, threading.TIMEOUT_MAX)


if __name__ == "__main__":
    unittest.main()
