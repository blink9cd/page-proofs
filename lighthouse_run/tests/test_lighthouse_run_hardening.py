"""Regression tests for lighthouse_run Round 1 hardening fixes."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))
sys.path.insert(0, str(_TOOL_DIR))

import audit_summary  # noqa: E402 - tool src/ via sys.path insert above
import lighthouse_audits  # noqa: E402 - tool src/ via sys.path insert above
import lighthouse_report  # noqa: E402 - tool src/ via sys.path insert above
import lighthouse_run  # noqa: E402, F401 - bootstraps utilities onto sys.path
import run_facts  # noqa: E402 - tool src/ via sys.path insert above
import run_launcher  # noqa: E402 - tool src/ via sys.path insert above
import run_pages  # noqa: E402 - tool src/ via sys.path insert above
import run_summary  # noqa: E402 - tool src/ via sys.path insert above


class LighthouseRunHardeningTests(unittest.TestCase):
    """Slug collision refusal, chrome_facts argv safety, origin case, finiteness, cells, PATH."""

    def test_colliding_page_slugs_are_rejected(self) -> None:
        for pair in (
            ("/", "/home"),
            ("/a/b", "/a_b"),
            ("/a", "/a/"),
            ("/About", "/about"),
        ):
            with self.subTest(pair=pair):
                with self.assertRaisesRegex(run_pages.TargetsError, "report slug"):
                    run_pages.parse_targets({"pages": list(pair)})
                with self.assertRaisesRegex(run_pages.TargetsError, "report slug"):
                    run_pages.choose_pages(targets=None, pages=list(pair))

    def test_chrome_facts_refuses_unsafe_argv_for_node_and_chrome(self) -> None:
        with (
            mock.patch.object(
                run_facts.run_launcher, "check_argv_safe", return_value="unsafe node"
            ),
            self.assertRaisesRegex(run_facts.FactError, "unsafe node"),
        ):
            run_facts.chrome_facts(Path("."), node="node", timeout=5.0)
        fake = mock.Mock(returncode=0, stdout="chrome.cmd\n", stderr="")
        with (
            mock.patch.object(
                run_facts.run_launcher,
                "check_argv_safe",
                side_effect=[None, "unsafe chrome"],
            ),
            mock.patch.object(run_facts.bounded_run, "run_bounded", return_value=fake),
            self.assertRaisesRegex(run_facts.FactError, "unsafe chrome"),
        ):
            run_facts.chrome_facts(Path("."), node="node", timeout=5.0)

    def test_origin_lowercases_netloc_and_cache_rejects_overflow(self) -> None:
        self.assertEqual(
            lighthouse_audits._origin(
                lighthouse_audits._split("https://EXAMPLE.INVALID:8443/x")
            ),
            "https://example.invalid:8443",
        )
        audit = {
            "details": {
                "items": [
                    {"url": "https://example.invalid/a", "wastedBytes": 1e308},
                    {"url": "https://example.invalid/b", "wastedBytes": 1e308},
                ]
            }
        }
        self.assertEqual(
            lighthouse_audits._cache(audit, "https://example.invalid"),
            {"wasted_bytes": None, "first_party_wasted_bytes": None},
        )

    def test_font_bytes_by_rejects_non_finite_sum(self) -> None:
        reqs = [
            {"resourceType": "Font", "networkEndTime": 1.0, "transferSize": 1e308},
            {"resourceType": "Font", "networkEndTime": 1.0, "transferSize": 1e308},
        ]
        with self.assertRaisesRegex(lighthouse_report.ReportError, "not finite"):
            lighthouse_report._font_bytes_by(reqs, 0.0, 10_000.0)

    def test_table_cells_escape_pipes_and_newlines(self) -> None:
        res = run_summary.PageResult(page="/a|b\nc", preset="mob\rile", outcomes=())
        row = run_summary.format_table([res])[-1]
        self.assertIn("/a\\|b c", row)
        self.assertIn("mob ile", row)
        audit_row = audit_summary.format_table([("/x|y\nz", "desk\rtop", None)])[-1]
        self.assertIn("/x\\|y z", audit_row)
        self.assertIn("desk top", audit_row)

    def test_resolve_command_skips_relative_path_entries(self) -> None:
        seen: list[str] = []

        def fake_is_file(path: str) -> bool:
            seen.append(path)
            return False

        run_launcher.resolve_command(
            "lh",
            env={"PATH": "rel/bin:./sub:/abs/bin"},
            platform="linux",
            is_file=fake_is_file,
        )
        self.assertEqual(seen, ["/abs/bin/lh"])
        seen.clear()
        run_launcher.resolve_command(
            "lh.exe",
            env={"PATH": r"rel\bin;.\sub;C:\abs\bin"},
            platform="win32",
            is_file=fake_is_file,
        )
        self.assertEqual(seen, [r"C:\abs\bin\lh.exe"])


if __name__ == "__main__":
    unittest.main()
