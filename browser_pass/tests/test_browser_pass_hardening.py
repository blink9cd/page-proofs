"""Regression tests for browser_pass Round 1 hardening fixes."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))
sys.path.insert(0, str(_TOOL_DIR))

import browser_pass  # noqa: E402, F401 - bootstraps utilities onto sys.path
import pass_extension  # noqa: E402 - tool src/ via sys.path insert above
import pass_extension_launch  # noqa: E402 - tool src/ via sys.path insert above
import pass_inert  # noqa: E402 - tool src/ via sys.path insert above
import pass_report  # noqa: E402 - tool src/ via sys.path insert above
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - measure extra


class ExtensionHardeningTests(unittest.TestCase):
    """Deep JSON nesting, OSError/LargeZipFile, duplicate ZIP entries, and _gecko_id fallback."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_deeply_nested_json_refused_in_manifest_locale_and_registry(self) -> None:
        ext = self.tmp / "ext"
        ext.mkdir()
        (ext / "manifest.json").write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch.object(
            pass_extension.json, "loads", side_effect=RecursionError("too deep")
        ):
            res = pass_extension.read_unpacked(ext)
        self.assertIsInstance(res, str)
        self.assertIn("not JSON", str(res))

        # Deeply nested locale messages.json falls back to original name
        (ext / "manifest.json").write_text(
            json.dumps(
                {
                    "name": "__MSG_app__",
                    "version": "1.0",
                    "default_locale": "en",
                    "background": {"service_worker": "sw.js"},
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        loc = ext / "_locales" / "en"
        loc.mkdir(parents=True)
        (loc / "messages.json").write_text("{}", encoding="utf-8", newline="\n")
        real_loads = json.loads

        def _loads_fail_second(data: object) -> object:
            if data == b"{}":
                raise RecursionError("too deep")
            return real_loads(data)  # type: ignore[arg-type]

        with mock.patch.object(
            pass_extension.json, "loads", side_effect=_loads_fail_second
        ):
            loaded = pass_extension.read_unpacked(ext)
        self.assertIsInstance(loaded, pass_extension.Extension)
        assert isinstance(loaded, pass_extension.Extension)
        self.assertEqual(loaded.facts.name, "__MSG_app__")

        # Deeply nested Firefox extensions.json returns False
        (self.tmp / "extensions.json").write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch.object(
            pass_extension_launch.json, "loads", side_effect=RecursionError("too deep")
        ):
            self.assertFalse(pass_extension_launch.addon_active(self.tmp, "a@b"))

    def test_duplicate_zip_entries_refused_in_xpi(self) -> None:
        xpi = self.tmp / "dup.xpi"
        manifest = json.dumps(
            {
                "name": "x",
                "version": "1",
                "browser_specific_settings": {"gecko": {"id": "a@b"}},
            }
        )
        with zipfile.ZipFile(xpi, "w") as zf:
            zf.writestr("manifest.json", manifest)
            zf.writestr("manifest.json", manifest)
        res = pass_extension.read_xpi(xpi)
        self.assertIsInstance(res, str)
        self.assertIn("duplicate entries", str(res))

    def test_gecko_id_falls_back_when_browser_specific_settings_lacks_gecko(
        self,
    ) -> None:
        manifest = {
            "name": "x",
            "version": "1",
            "browser_specific_settings": {"safari": {}},
            "applications": {"gecko": {"id": "fallback@example.invalid"}},
        }
        self.assertEqual(pass_extension._gecko_id(manifest), "fallback@example.invalid")

    def test_read_unpacked_and_read_xpi_catch_os_and_large_zip_errors(self) -> None:
        ext = self.tmp / "ext_err"
        ext.mkdir()
        (ext / "manifest.json").write_text("{}", encoding="utf-8", newline="\n")
        with mock.patch.object(Path, "resolve", side_effect=OSError("bad resolve")):
            res = pass_extension.read_unpacked(ext)
        self.assertIsInstance(res, str)
        self.assertIn("bad resolve", str(res))

        with mock.patch.object(
            pass_extension, "_bounded_bytes", side_effect=OSError("read err")
        ):
            res2 = pass_extension.read_unpacked(ext)
        self.assertIsInstance(res2, str)
        self.assertIn("read err", str(res2))

        xpi = self.tmp / "err.xpi"
        xpi.write_bytes(b"x")
        with mock.patch.object(
            zipfile, "ZipFile", side_effect=zipfile.LargeZipFile("too large")
        ):
            res3 = pass_extension.read_xpi(xpi)
        self.assertIsInstance(res3, str)
        self.assertIn("too large", str(res3))


class FactsInertAndReportHardeningTests(unittest.TestCase):
    """pass_inert suppress/isascii and pass_report escaping."""

    def test_pass_inert_suppresses_playwright_errors_and_rejects_non_ascii_digits(
        self,
    ) -> None:
        session = mock.Mock()
        session.detach.side_effect = PlaywrightError("gone")
        pass_inert.close_session(session)

        session2 = mock.Mock()
        session2.send.side_effect = [
            None,  # DOM.getDocument
            PlaywrightError("list failed"),  # Runtime.evaluate
            PlaywrightError("release failed"),  # Runtime.releaseObjectGroup
        ]
        with self.assertRaises(PlaywrightError):
            pass_inert.still_inert(mock.Mock(), session2)

        session3 = mock.Mock()
        session3.send.return_value = {
            "result": [
                {"name": "0", "value": {"objectId": "obj-0"}},
                {"name": "\u00b2", "value": {"objectId": "obj-sup"}},
            ]
        }
        self.assertEqual(pass_inert._entries(session3, "arr"), ["obj-0"])

    def test_report_header_escapes_backticks_and_newlines_in_served(self) -> None:
        facts = pass_report.RunFacts(
            started="2026-01-01T00:00:00Z",
            commit="abc1234",
            tree_dirty=False,
            served="dir`with`\nnewline",
            base_url="http://127.0.0.1:8000",
            playwright="1.0",
            engines={"chromium": "1.0"},
            prove=False,
            require_csp=False,
        )
        header = pass_report._header([], facts)
        self.assertIn("``dir`with` newline``", header)


if __name__ == "__main__":
    unittest.main()
