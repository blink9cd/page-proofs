"""Grouped suite: static HTML gallery generated for browser_pass screenshot runs."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pass_gallery  # noqa: E402 - tool's private src/, via insert above


def _sample_document() -> dict[str, object]:
    """Minimal browser_pass report.json structure covering clean and faulted renderings."""
    return {
        "tool": "browser_pass",
        "exit_code": 0,
        "verdict": "CLEAN",
        "facts": {
            "started": "2026-12-17T00:00:00Z",
            "base_url": "http://127.0.0.1:8080/",
            "commit": "abc1234",
            "tree_dirty": False,
            "engines": {"chromium": "1.0", "webkit": "2.0"},
        },
        "renderings": [
            {
                "engine": "chromium",
                "page": "/",
                "state": "menu-open",
                "width": 1280,
                "height": 800,
                "zoom": 150,
                "orientation": "landscape",
                "mode": "light",
                "scripts": "on",
                "forced_colors": "active",
                "faults": [],
                "findings": {"overflow": ["10px right"]},
                "screenshot": "screenshots/a tile-001.png",
                "screenshot_files": [
                    "screenshots/a tile-001.png",
                    "screenshots/a tile-002.png",
                ],
            },
            {
                "engine": "webkit",
                "page": "/<script>alert(1)</script>",
                "state": None,
                "width": 390,
                "height": 844,
                "zoom": 100,
                "orientation": "portrait",
                "mode": "dark",
                "scripts": "off",
                "forced_colors": "none",
                "faults": ["timed out <waiting>"],
                "findings": {},
                "screenshot": None,
                "screenshot_files": [],
            },
            {
                "engine": "firefox",
                "page": "/clean",
                "state": None,
                "width": 1024,
                "height": 768,
                "zoom": 100,
                "orientation": "landscape",
                "mode": "light",
                "scripts": "on",
                "forced_colors": "none",
                "faults": [],
                "findings": {},
                "screenshot": "screenshots/ff.png",
                "screenshot_files": ["screenshots/ff.png"],
            },
        ],
        "cross_engine": [
            {
                "page": "/",
                "state": "menu-open",
                "width": 1280,
                "height": 800,
                "zoom": 150,
                "mode": "light",
                "scripts": "on",
                "forced_colors": "active",
                "reference": "chromium",
                "other": "webkit",
                "summary": {},
                "differences": [["body", "width", 4]],
            }
        ],
    }


class PassGalleryTests(unittest.TestCase):
    """Rendering, escaping, and atomic writing of browser_pass index.html."""

    def test_render_includes_metadata_tiles_badges_and_cross_engine(self) -> None:
        html = pass_gallery.render_gallery(_sample_document())
        self.assertTrue(html.startswith("<!doctype html>\n"))
        self.assertIn('http-equiv="Content-Security-Policy"', html)
        self.assertIn("CLEAN", html)
        self.assertIn("report.md", html)
        self.assertIn("report.json", html)
        self.assertIn("screenshots/a%20tile-001.png", html)
        self.assertIn("screenshots/a%20tile-002.png", html)
        self.assertIn("state: menu-open", html)
        self.assertIn("150%", html)
        self.assertIn("forced-colors: active", html)
        self.assertIn("overflow", html)
        self.assertIn("No screenshot captured", html)
        self.assertIn("Cross-engine differences", html)
        self.assertIn("chromium vs webkit", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("timed out &lt;waiting&gt;", html)

    def test_render_without_cross_engine_or_commit(self) -> None:
        doc = _sample_document()
        doc["verdict"] = "FINDINGS"
        doc["facts"] = {
            "started": "2026-12-17T00:00:00Z",
            "base_url": "http://127.0.0.1:8080/",
            "commit": None,
            "tree_dirty": True,
            "engines": {},
        }
        doc["renderings"] = []
        doc["cross_engine"] = []
        html = pass_gallery.render_gallery(doc)
        self.assertIn("unknown", html)
        self.assertIn("dirty", html)
        self.assertIn("No renderings recorded", html)
        self.assertNotIn("Cross-engine differences", html)

    def test_write_gallery_writes_atomically_and_cleans_up_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            path = pass_gallery.write_gallery(run_dir, _sample_document())
            self.assertEqual(path, run_dir / pass_gallery.GALLERY_NAME)
            self.assertIn("<!doctype html>", path.read_text(encoding="utf-8"))

            fail_dir = Path(tmp) / "fail"
            with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    pass_gallery.write_gallery(fail_dir, _sample_document())
            self.assertEqual(list(fail_dir.iterdir()), [])

    def test_cross_engine_omits_zero_diff_and_shows_axes(self) -> None:
        doc = _sample_document()
        doc["cross_engine"] = [
            {
                "page": "/same",
                "state": None,
                "width": 1280,
                "height": 800,
                "zoom": 100,
                "mode": "light",
                "scripts": "on",
                "forced_colors": "none",
                "reference": "chromium",
                "other": "webkit",
                "summary": {},
                "differences": [],
            },
            {
                "page": "/diff",
                "state": "open",
                "width": 390,
                "height": 844,
                "zoom": 125,
                "mode": "dark",
                "scripts": "off",
                "forced_colors": "active",
                "reference": "chromium",
                "other": "firefox",
                "summary": {},
                "differences": [["main", "height", 8]],
            },
        ]
        html = pass_gallery.render_gallery(doc)
        self.assertNotIn("/same", html)
        self.assertIn("/diff", html)
        self.assertIn("390x844", html)
        self.assertIn("dark", html)
        self.assertIn("scripts-off", html)
        self.assertIn("state: open", html)

        doc["cross_engine"] = [doc["cross_engine"][0]]  # type: ignore[index]
        self.assertNotIn("Cross-engine differences", pass_gallery.render_gallery(doc))

    def test_failed_proof_verdicts_do_not_show_clean_badge(self) -> None:
        for verdict in ("not planted", "missed"):
            with self.subTest(verdict=verdict):
                doc = _sample_document()
                doc["renderings"] = [
                    {
                        "engine": "chromium",
                        "page": "/proof",
                        "state": None,
                        "width": 1024,
                        "height": 768,
                        "zoom": 100,
                        "mode": "light",
                        "scripts": "on",
                        "forced_colors": "none",
                        "faults": [],
                        "findings": {},
                        "verdicts": {"overflow": verdict},
                        "screenshot_files": [],
                    }
                ]
                html = pass_gallery.render_gallery(doc)
                self.assertNotIn('<p class="badge badge-clean">clean</p>', html)
                self.assertIn(f"proof: {verdict}", html)

    def test_href_normalizes_and_write_closes_fd_on_fdopen_error(self) -> None:
        self.assertEqual(
            pass_gallery._href(r"//evil.example\a b.png"), "evil.example/a%20b.png"
        )
        with tempfile.TemporaryDirectory() as tmp:
            uncreated = Path(tmp) / "never"
            with mock.patch.object(
                pass_gallery, "render_gallery", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    pass_gallery.write_gallery(uncreated, _sample_document())
            self.assertFalse(uncreated.exists())

            fd_dir = Path(tmp) / "fd"
            with (
                mock.patch.object(os, "fdopen", side_effect=OSError("bad fd")),
                mock.patch.object(os, "close", wraps=os.close) as close_mock,
            ):
                with self.assertRaises(OSError):
                    pass_gallery.write_gallery(fd_dir, _sample_document())
            close_mock.assert_called_once()
            self.assertEqual(list(fd_dir.iterdir()), [])

    def test_write_gallery_escapes_lone_surrogates(self) -> None:
        doc = _sample_document()
        renderings = doc["renderings"]
        assert isinstance(renderings, list)
        first = renderings[0]
        assert isinstance(first, dict)
        first["faults"] = ["bad \ud800 text"]
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            path = pass_gallery.write_gallery(run_dir, doc)
            written = path.read_text(encoding="utf-8")
            self.assertIn("bad \\ud800 text", written)


if __name__ == "__main__":
    unittest.main()
