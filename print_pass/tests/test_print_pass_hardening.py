"""Regression tests for print_pass Round 1 hardening fixes."""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))
sys.path.insert(0, str(_TOOL_DIR))

import gecko_network  # noqa: E402 - tool src/ via sys.path insert above
import pdf_read  # noqa: E402 - tool src/ via sys.path insert above
import print_playwright  # noqa: E402 - tool src/ via sys.path insert above
import print_probe  # noqa: E402 - tool src/ via sys.path insert above
import print_report_output  # noqa: E402 - tool src/ via sys.path insert above
import print_report_scrub  # noqa: E402 - tool src/ via sys.path insert above
from pdf_privacy import Identity  # noqa: E402 - tool src/ via sys.path insert above


class PrintPassHardeningTests(unittest.TestCase):
    """Origin backslash/userinfo, deep JSON/NaN/Inf, splitlines, and POSIX scrub."""

    def test_on_served_origin_rejects_backslash_and_userinfo(self) -> None:
        served = "http://127.0.0.1:8123"
        for url in (
            "http://evil.com\\@127.0.0.1:8123/a",
            "http://user@127.0.0.1:8123/a",
            "http://user:pass@127.0.0.1:8123/a",
        ):
            with self.subTest(url=url):
                self.assertFalse(
                    print_playwright._on_served_origin(urlsplit(url), served)
                )

    def test_pdf_read_rejects_deep_json_and_non_finite_numbers(self) -> None:
        deep = "[" * 2000 + "]" * 2000
        with self.assertRaises(pdf_read._LineFailure):
            pdf_read._result("text", deep)
        for bad in (math.nan, math.inf, -math.inf, 10**400):
            with self.subTest(bad=bad), self.assertRaises(pdf_read._MalformedReply):
                pdf_read._number(bad)

    def test_print_probe_rejects_non_finite_scalar_and_report_rejects_nan(self) -> None:
        for bad in (math.nan, math.inf, -math.inf):
            with self.subTest(bad=bad), self.assertRaises(print_probe.ProbeError):
                print_probe._scalar(bad, "read")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                print_report_output.write_report({"bad": math.nan}, Path(tmp))

    def test_gecko_network_splits_only_on_lf_not_unicode_line_separators(self) -> None:
        base = "http://127.0.0.1:8000"
        log = f"JavaScript error: {base}/a.js, line 1: first\u2028second\r\n"
        self.assertEqual(gecko_network._page_errors(log, base), ("first\u2028second",))

    def test_scrub_includes_posix_form_of_out_dir(self) -> None:
        out_dir = Path(tempfile.gettempdir()) / "print-pass-scrub-test"
        identity = Identity(home="", login="", full_name="", hostnames=())
        posix_text = f"saved at {out_dir.resolve().as_posix()}/a.pdf"
        self.assertIn(
            print_report_scrub.OUT_TOKEN,
            print_report_scrub.scrub(posix_text, out_dir=out_dir, identity=identity),
        )


if __name__ == "__main__":
    unittest.main()
