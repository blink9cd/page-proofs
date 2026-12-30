"""Regression tests for csp_watch Round 1 hardening fixes."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR))

import csp_watch  # noqa: E402 - tool entry point via sys.path insert above


class CspWatchHardeningTests(unittest.TestCase):
    """Unexpected extra keys in violation_from are bounded in count and length."""

    def test_extra_keys_are_bounded_in_count_and_length(self) -> None:
        payload: dict[str, object] = {
            "directive": "script-src",
            "blocked": "inline",
            "document": "https://example.invalid/",
            "sample": "",
        }
        for i in range(20):
            payload[f"extra_{i:02d}_" + "x" * 200] = "v"
        with self.assertRaises(csp_watch.CspWatchError) as caught:
            csp_watch.violation_from(payload)
        msg = str(caught.exception)
        self.assertIn("(+12 more)", msg)
        self.assertLess(len(msg), 1000)


if __name__ == "__main__":
    unittest.main()
