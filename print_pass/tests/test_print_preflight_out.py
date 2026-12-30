"""Grouped suite: print_preflight default --out directory creation and cleanup."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))
sys.path.insert(0, str(_TOOL_DIR))

import print_pass  # noqa: E402 - tool entry point, via the insert above
import print_preflight  # noqa: E402 - the tool's private src/, via the insert above
from _print_pass_fixtures import run_main  # noqa: E402 - this folder's shared fixtures


class DefaultOutDirTest(unittest.TestCase):
    """Omitting --out creates a private temp directory outside the repository."""

    def test_default_out_dir_is_new_and_outside_git(self) -> None:
        out = print_preflight.default_out_dir()
        try:
            self.assertTrue(out.parent.is_dir())
            self.assertFalse(out.exists())
            self.assertIsNone(print_preflight.refuse_out(out))
        finally:
            shutil.rmtree(out.parent, ignore_errors=True)

    def test_main_omitting_out_prints_temp_dir_for_read_and_make(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root / "sample.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            fake_runs = mock.Mock()
            fake_runs.run_read.return_value = 0
            fake_runs.run_make.return_value = 0
            with (
                mock.patch.object(print_pass, "_load_runs", return_value=fake_runs),
                mock.patch.object(
                    print_pass.print_preflight, "refuse_out", return_value=None
                ),
                mock.patch.object(
                    print_pass.print_preflight, "missing_poppler", return_value=None
                ),
            ):
                read_out = run_main("--mode", "read", "--pdf", str(pdf))
                make_out = run_main("--mode", "make", "--serve", str(root))
            self.assertEqual(read_out.code, 0, read_out.stderr)
            self.assertIn("print_pass: output: ", read_out.stdout)
            self.assertEqual(make_out.code, 0, make_out.stderr)
            self.assertIn("print_pass: output: ", make_out.stdout)
            for plan in (
                fake_runs.run_read.call_args.args[0],
                fake_runs.run_make.call_args.args[0],
            ):
                shutil.rmtree(plan.out.parent, ignore_errors=True)

    def test_main_omitting_out_does_not_leak_temp_dir_on_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "sample.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            with (
                mock.patch.object(
                    print_pass.print_preflight,
                    "missing_poppler",
                    return_value="poppler missing",
                ),
                mock.patch.object(
                    print_pass.print_preflight, "default_out_dir"
                ) as mk_default,
            ):
                outcome = run_main("--mode", "read", "--pdf", str(pdf))
            self.assertEqual(outcome.code, 2)
            mk_default.assert_not_called()

            created: list[Path] = []
            real_default = print_preflight.default_out_dir

            def tracking_default() -> Path:
                out = real_default()
                created.append(out)
                return out

            with (
                mock.patch.object(print_pass, "_load_runs", return_value=mock.Mock()),
                mock.patch.object(
                    print_pass.print_preflight, "missing_poppler", return_value=None
                ),
                mock.patch.object(
                    print_pass.print_preflight,
                    "default_out_dir",
                    side_effect=tracking_default,
                ),
                mock.patch.object(
                    print_pass.print_preflight,
                    "refuse_out",
                    return_value="refused",
                ),
            ):
                outcome2 = run_main("--mode", "read", "--pdf", str(pdf))
            self.assertEqual(outcome2.code, 2)
            self.assertEqual(len(created), 1)
            self.assertFalse(created[0].parent.exists())

    def test_main_omitting_out_removes_empty_temp_dir_on_early_failure(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "sample.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            created: list[Path] = []
            real_default = print_preflight.default_out_dir

            def tracking_default() -> Path:
                out = real_default()
                created.append(out)
                return out

            def create_and_fail(plan: print_pass.ReadPlan) -> int:
                plan.out.mkdir()
                return print_pass.EXIT_CANNOT_MEASURE

            for mode, runs_obj in (
                ("exit2_empty", mock.Mock(run_read=mock.Mock(return_value=2))),
                ("exit2_written", mock.Mock(run_read=create_and_fail)),
                (
                    "raises_empty",
                    mock.Mock(run_read=mock.Mock(side_effect=RuntimeError("boom"))),
                ),
            ):
                created.clear()
                with (
                    self.subTest(mode=mode),
                    mock.patch.object(print_pass, "_load_runs", return_value=runs_obj),
                    mock.patch.object(
                        print_pass.print_preflight, "missing_poppler", return_value=None
                    ),
                    mock.patch.object(
                        print_pass.print_preflight, "refuse_out", return_value=None
                    ),
                    mock.patch.object(
                        print_pass.print_preflight,
                        "default_out_dir",
                        side_effect=tracking_default,
                    ),
                ):
                    outcome = run_main("--mode", "read", "--pdf", str(pdf))
                self.assertEqual(outcome.code, 2)
                self.assertEqual(len(created), 1)
                if mode == "exit2_written":
                    self.assertTrue(created[0].parent.exists())
                    shutil.rmtree(created[0].parent, ignore_errors=True)
                else:
                    self.assertFalse(created[0].parent.exists())

            with (
                mock.patch.object(
                    print_pass, "_load_runs", side_effect=RuntimeError("load boom")
                ),
                mock.patch.object(
                    print_pass.print_preflight, "missing_poppler", return_value=None
                ),
            ):
                outcome_load = run_main("--mode", "read", "--pdf", str(pdf))
            self.assertEqual(outcome_load.code, 2)


if __name__ == "__main__":
    unittest.main()
