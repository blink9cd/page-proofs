"""Grouped suite: proofs_setup --mode init, atomic writes, and quoting."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR))

import proofs_setup  # noqa: E402 - tool entry point via sys.path insert above


class ProofsSetupInitTest(unittest.TestCase):
    """Tests for --mode init, atomic output writes, and shell-quoting edge cases."""

    def test_init_browser_dry_run_prints_valid_toml(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = proofs_setup.main(
                ["--mode", "init", "--kind", "browser", "--project", "demo"]
            )
        self.assertEqual(code, 0)
        text = stdout.getvalue()
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["pages"], ["/"])
        self.assertGreaterEqual(len(parsed["viewport"]), 2)

    def test_init_print_dry_run_prints_valid_toml(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = proofs_setup.main(
                ["--mode", "init", "--kind", "print", "--project", "demo"]
            )
        self.assertEqual(code, 0)
        parsed = tomllib.loads(stdout.getvalue())
        self.assertEqual(parsed["backgrounds"], "both")
        self.assertEqual(parsed["target"][0]["page"], "/")

    def test_init_apply_writes_refuses_overwrite_and_allows_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "sub" / "demo_targets.toml"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = proofs_setup.main(
                    [
                        "--mode",
                        "init",
                        "--kind",
                        "browser",
                        "--project",
                        "demo",
                        "--output",
                        str(out_file),
                        "--apply",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out_file.is_file())
            self.assertIn("wrote", stdout.getvalue())

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code2 = proofs_setup.main(
                    [
                        "--mode",
                        "init",
                        "--output",
                        str(out_file),
                        "--apply",
                    ]
                )
            self.assertEqual(code2, 2)
            self.assertIn("--force", stderr.getvalue())

            with contextlib.redirect_stdout(io.StringIO()):
                code3 = proofs_setup.main(
                    [
                        "--mode",
                        "init",
                        "--kind",
                        "print",
                        "--output",
                        str(out_file),
                        "--apply",
                        "--force",
                    ]
                )
            self.assertEqual(code3, 0)
            parsed = tomllib.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(parsed["backgrounds"], "both")

    def test_init_apply_default_filename_uses_project_slug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig = Path.cwd()
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()):
                    code = proofs_setup.main(
                        ["--mode", "init", "--project", "acme", "--apply"]
                    )
                self.assertEqual(code, 0)
                self.assertTrue((Path(tmp) / "acme_targets.toml").is_file())
            finally:
                os.chdir(orig)

    def test_atomic_write_cleans_up_temp_file_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "targets.toml"
            with (
                mock.patch("os.replace", side_effect=OSError("boom")),
                self.assertRaises(OSError),
            ):
                proofs_setup._write_text_atomic(target, "pages = ['/']\n")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_init_apply_refuses_dangling_symlink_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "dangling_targets.toml"
            link.symlink_to(Path(tmp) / "nonexistent_target.toml")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = proofs_setup.main(
                    ["--mode", "init", "--output", str(link), "--apply"]
                )
            self.assertEqual(code, 2)
            self.assertIn("--force", stderr.getvalue())
            self.assertTrue(os.path.islink(link))

    def test_init_rejects_unsafe_project_slugs(self) -> None:
        for bad in ("../evil", 'bad"quote', "line\nbreak", "-leading", ""):
            with (
                self.subTest(project=bad),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                proofs_setup.main(["--mode", "init", "--project", bad])
            self.assertEqual(ctx.exception.code, 2)

    def test_check_node_quotes_web_root_with_spaces_or_shell_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tricky = Path(tmp) / "my web's root"
            tricky.mkdir()
            with (
                mock.patch.object(sys, "platform", "linux"),
                mock.patch("shutil.which", return_value="/usr/bin/node"),
            ):
                missing, line = proofs_setup._check_node(tricky)
            self.assertTrue(missing)
            self.assertIn(f"(cd {proofs_setup.shlex.quote(str(tricky))} &&", line)
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch("shutil.which", return_value="C:\\node.exe"),
            ):
                missing_w, line_w = proofs_setup._check_node(tricky)
            self.assertTrue(missing_w)
            self.assertIn(f'npm --prefix "{tricky}" ci --ignore-scripts', line_w)

    def test_atomic_write_closes_fd_and_cleans_up_on_fdopen_or_base_exception(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "targets.toml"
            closed_fds: list[int] = []
            real_close = os.close

            def spy_close(fd: int) -> None:
                closed_fds.append(fd)
                real_close(fd)

            with (
                mock.patch("os.fdopen", side_effect=KeyboardInterrupt("cancel")),
                mock.patch("os.close", side_effect=spy_close),
                self.assertRaises(KeyboardInterrupt),
            ):
                proofs_setup._write_text_atomic(target, "pages = ['/']\n")
            self.assertEqual(len(closed_fds), 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_init_apply_refuses_directory_target_even_with_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target_dir = Path(tmp) / "existing_dir"
            target_dir.mkdir()
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = proofs_setup.main(
                    [
                        "--mode",
                        "init",
                        "--output",
                        str(target_dir),
                        "--apply",
                        "--force",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("directory", stderr.getvalue())

    def test_init_rejects_doctor_only_flags(self) -> None:
        for flag in (["--browsers", "builds"], ["--web-root", "web"]):
            with (
                self.subTest(flag=flag),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                proofs_setup.main(["--mode", "init", *flag])
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":  # pragma: no cover - test entry point
    unittest.main()
