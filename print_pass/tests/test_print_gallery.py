"""Grouped suite: static HTML gallery generated for print_pass runs."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import print_gallery  # noqa: E402 - tool's private src/, via insert above


def _make_report() -> dict[str, object]:
    """Minimal print_pass make report with PDF, render, text, problems, and comparisons."""
    return {
        "tool": "print_pass",
        "schema": 2,
        "mode": "make",
        "totals": {"states": 1, "pdfs": 2, "findings": 1, "warnings": 0},
        "pdfs": [
            {
                "file": "pdfs/home page.pdf",
                "text": {"file": "text/home page.txt"},
                "renders": {"dpi": 96, "files": ["renders/home page-1.png"]},
                "problems": [{"severity": "finding", "what": "bad <tag>"}],
            },
            {
                "file": "pdfs/empty.pdf",
                "text": None,
                "renders": {"dpi": 96, "files": []},
                "problems": [],
            },
        ],
        "comparisons": [
            {
                "a": "pdfs/a.pdf",
                "b": "pdfs/b.pdf",
                "identical": False,
                "page_count": [1, 1],
                "pages": [
                    {
                        "page": 1,
                        "identical": False,
                        "differing_pixels": 42,
                        "bbox_pt": [1.0, 2.0, 3.0, 4.0],
                    }
                ],
            },
            {
                "a": "pdfs/c.pdf",
                "b": "pdfs/d.pdf",
                "identical": True,
                "page_count": [1, 1],
                "pages": [
                    {
                        "page": 1,
                        "identical": True,
                        "differing_pixels": 0,
                        "bbox_pt": None,
                    }
                ],
            },
        ],
    }


class PrintGalleryTests(unittest.TestCase):
    """Rendering, escaping, and atomic writing of print_pass index.html."""

    def test_render_make_report_includes_pdfs_renders_text_and_comparisons(
        self,
    ) -> None:
        html = print_gallery.render_gallery(_make_report())
        self.assertTrue(html.startswith("<!doctype html>\n"))
        self.assertIn("print_pass", html)
        self.assertIn("make", html)
        self.assertIn("report.json", html)
        self.assertIn("pdfs/home%20page.pdf", html)
        self.assertIn("text/home%20page.txt", html)
        self.assertIn("renders/home%20page-1.png", html)
        self.assertIn("bad &lt;tag&gt;", html)
        self.assertNotIn("bad <tag>", html)
        self.assertIn("No rendered pages", html)
        self.assertIn("Differs", html)
        self.assertIn("Identical", html)
        self.assertIn("42", html)
        self.assertIn("1.0, 2.0, 3.0, 4.0", html)

    def test_render_compare_only_report_omits_pdfs_and_totals(self) -> None:
        report: dict[str, object] = {
            "tool": "print_pass",
            "schema": 2,
            "mode": "compare",
            "comparisons": _make_report()["comparisons"],
        }
        html = print_gallery.render_gallery(report)
        self.assertIn("compare", html)
        self.assertNotIn("<h2>PDFs</h2>", html)
        self.assertIn("<h2>Comparisons</h2>", html)

    def test_render_empty_read_report(self) -> None:
        report: dict[str, object] = {
            "tool": "print_pass",
            "schema": 2,
            "mode": "read",
            "totals": {"states": 0, "pdfs": 0, "findings": 0, "warnings": 0},
            "pdfs": [],
        }
        html = print_gallery.render_gallery(report)
        self.assertIn("No PDFs recorded", html)
        self.assertNotIn("<h2>Comparisons</h2>", html)

    def test_render_read_report_does_not_link_external_pdf(self) -> None:
        report: dict[str, object] = {
            "tool": "print_pass",
            "schema": 2,
            "mode": "read",
            "totals": {"pdfs": 1, "findings": 0, "warnings": 0},
            "pdfs": [
                {
                    "file": "external.pdf",
                    "text": {"file": "text/external.txt"},
                    "renders": {"dpi": 96, "files": []},
                    "problems": [],
                }
            ],
        }
        html = print_gallery.render_gallery(report)
        self.assertIn("<code>external.pdf</code>", html)
        self.assertNotIn('href="external.pdf"', html)
        self.assertIn('href="text/external.txt"', html)

    def test_render_comparison_formats_none_differing_pixels_as_na(self) -> None:
        report: dict[str, object] = {
            "tool": "print_pass",
            "schema": 2,
            "mode": "compare",
            "comparisons": [
                {
                    "a": "a.pdf",
                    "b": "b.pdf",
                    "identical": False,
                    "page_count": [1, 2],
                    "pages": [
                        {
                            "page": 2,
                            "identical": False,
                            "differing_pixels": None,
                            "bbox_pt": None,
                        }
                    ],
                }
            ],
        }
        html = print_gallery.render_gallery(report)
        self.assertIn("<td>n/a</td>", html)
        self.assertNotIn("<td>None</td>", html)

    def test_write_gallery_writes_atomically_and_cleans_up_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            path = print_gallery.write_gallery(_make_report(), out_dir)
            self.assertEqual(path, out_dir / print_gallery.GALLERY_NAME)
            self.assertIn("<!doctype html>", path.read_text(encoding="utf-8"))

            fail_dir = Path(tmp) / "fail"
            fail_dir.mkdir()
            with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    print_gallery.write_gallery(_make_report(), fail_dir)
            self.assertEqual(list(fail_dir.iterdir()), [])

    def test_render_state_and_redirect_problems(self) -> None:
        report: dict[str, object] = {
            "mode": "make",
            "totals": {"states": 1, "pdfs": 0, "findings": 2, "warnings": 0},
            "redirects": [
                {
                    "target": "old",
                    "problems": [{"severity": "finding", "what": "off-loopback"}],
                }
            ],
            "states": [
                {
                    "target": "home",
                    "state": "default",
                    "problems": [{"severity": "finding", "what": "action failed"}],
                }
            ],
            "pdfs": [],
        }
        html = print_gallery.render_gallery(report)
        self.assertIn("State and redirect problems", html)
        self.assertIn("old", html)
        self.assertIn("off-loopback", html)
        self.assertIn("home/default", html)
        self.assertIn("action failed", html)

    def test_empty_totals_has_no_dangling_middot(self) -> None:
        html = print_gallery.render_gallery({"mode": "read", "totals": {}, "pdfs": []})
        self.assertIn('<a href="report.json">report.json</a></p>', html)

    def test_href_normalizes_and_write_closes_fd_on_fdopen_error(self) -> None:
        self.assertEqual(print_gallery._href(r"//host\a b.pdf"), "host/a%20b.pdf")
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            with mock.patch.object(
                print_gallery, "render_gallery", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    print_gallery.write_gallery(_make_report(), out_dir)
            self.assertEqual(list(out_dir.iterdir()), [])

            with (
                mock.patch.object(os, "fdopen", side_effect=OSError("bad fd")),
                mock.patch.object(os, "close", wraps=os.close) as close_mock,
            ):
                with self.assertRaises(OSError):
                    print_gallery.write_gallery(_make_report(), out_dir)
            close_mock.assert_called_once()
            self.assertEqual(list(out_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
