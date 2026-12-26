"""Tests for proofs_setup (--mode doctor and --mode init)."""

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

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import proofs_setup  # noqa: E402


def _make_full_browsers(root: Path) -> Path:
    browsers = root / "browsers"
    for name in (
        "chromium_headless_shell-1234",
        "firefox-1500",
        "webkit-2100",
    ):
        (browsers / name).mkdir(parents=True)
    return browsers


class ProofsSetupDoctorTest(unittest.TestCase):
    def test_doctor_all_ready_exits_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            browsers = _make_full_browsers(root)
            web_root = root / "web"
            (web_root / "node_modules").mkdir(parents=True)
            stdout = io.StringIO()
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch("importlib.util.find_spec", return_value=object()),
                mock.patch("shutil.which", return_value="/usr/bin/fake"),
                contextlib.redirect_stdout(stdout),
            ):
                code = proofs_setup.main(
                    [
                        "--mode",
                        "doctor",
                        "--browsers",
                        str(browsers),
                        "--web-root",
                        str(web_root),
                    ]
                )
            self.assertEqual(code, 0, stdout.getvalue())
            out = stdout.getvalue()
            self.assertIn("[OK] Python packages", out)
            self.assertIn("[OK] Playwright browsers", out)
            self.assertIn("[OK] node/npm", out)
            self.assertIn("[OK] poppler", out)
            self.assertIn("[OK] Firefox", out)

    def test_doctor_all_missing_exits_1_with_install_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_browsers = root / "empty_browsers"
            web_root = root / "empty_web"
            web_root.mkdir()
            stdout = io.StringIO()
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch("importlib.util.find_spec", return_value=None),
                mock.patch("shutil.which", return_value=None),
                mock.patch.object(
                    proofs_setup, "_firefox_app_exists", return_value=False
                ),
                contextlib.redirect_stdout(stdout),
            ):
                code = proofs_setup.main(
                    [
                        "--mode",
                        "doctor",
                        "--browsers",
                        str(empty_browsers),
                        "--web-root",
                        str(web_root),
                    ]
                )
            self.assertEqual(code, 1)
            out = stdout.getvalue()
            self.assertIn("pip install", out)
            self.assertIn("playwright install", out)
            self.assertIn("npm ci --ignore-scripts", out)
            self.assertIn("poppler", out)
            self.assertIn("geckodriver", out)

    def test_doctor_partial_browsers_and_node_without_node_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            browsers = root / "browsers"
            (browsers / "chromium-1234").mkdir(parents=True)
            web_root = root / "web"
            web_root.mkdir()
            stdout = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ, {"PLAYWRIGHT_BROWSERS_PATH": str(browsers)}, clear=True
                ),
                mock.patch("importlib.util.find_spec", return_value=object()),
                mock.patch(
                    "shutil.which",
                    side_effect=lambda name: (
                        f"/usr/bin/{name}" if name in ("node", "npm") else None
                    ),
                ),
                mock.patch.object(
                    proofs_setup, "_firefox_app_exists", return_value=True
                ),
                contextlib.redirect_stdout(stdout),
            ):
                code = proofs_setup.main(
                    ["--mode", "doctor", "--web-root", str(web_root)]
                )
            self.assertEqual(code, 1)
            out = stdout.getvalue()
            self.assertIn("firefox", out)
            self.assertIn("webkit", out)
            self.assertIn("node_modules missing", out)
            self.assertIn("geckodriver", out)

    def test_default_browsers_dir_env_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_dir = root / "from_env"
            self.assertEqual(
                proofs_setup._resolve_browsers_dir(
                    None, {"PLAYWRIGHT_BROWSERS_PATH": str(env_dir)}
                ),
                env_dir,
            )
        with tempfile.TemporaryDirectory() as clean_tmp:
            clean_root = Path(clean_tmp)
            with (
                mock.patch.object(Path, "home", return_value=clean_root / "home"),
                mock.patch.object(sys, "platform", "darwin"),
            ):
                darwin_cache = proofs_setup._resolve_browsers_dir(None, {})
                self.assertIn("Library/Caches/ms-playwright", darwin_cache.as_posix())
            with (
                mock.patch.object(Path, "home", return_value=clean_root / "home"),
                mock.patch.object(sys, "platform", "linux"),
            ):
                linux_cache = proofs_setup._resolve_browsers_dir(None, {})
                self.assertIn(".cache/ms-playwright", linux_cache.as_posix())

    def test_the_playwright_cache_follows_each_platforms_own_variable(self) -> None:
        home = Path("home")
        cases: tuple[tuple[str, dict[str, str], Path], ...] = (
            ("linux", {"XDG_CACHE_HOME": "xdg"}, Path("xdg")),
            ("linux", {"XDG_CACHE_HOME": ""}, home / ".cache"),
            ("win32", {"LOCALAPPDATA": "local"}, Path("local")),
            ("win32", {}, home / "AppData" / "Local"),
            ("darwin", {"XDG_CACHE_HOME": "xdg"}, home / "Library" / "Caches"),
        )
        for platform, environ, cache in cases:
            with (
                self.subTest(platform=platform, environ=environ),
                mock.patch.object(Path, "home", return_value=home),
                mock.patch.object(sys, "platform", platform),
            ):
                self.assertEqual(
                    proofs_setup._default_playwright_cache(environ),
                    cache / "ms-playwright",
                )

    def test_a_tilde_in_the_browsers_variable_is_taken_literally(self) -> None:
        with (
            mock.patch.dict(
                os.environ, {"PLAYWRIGHT_BROWSERS_PATH": "~/builds"}, clear=True
            ),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            proofs_setup.main(["--mode", "doctor"])
        self.assertIn(f"folder not found: {Path('~/builds')} --", stdout.getvalue())

    def test_hermetic_browsers_are_looked_for_inside_the_playwright_package(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "playwright"
            spec = mock.Mock(origin=str(package / "__init__.py"))
            for found, expected in (
                (spec, package / "driver" / "package" / ".local-browsers"),
                (None, Path("0")),
                (mock.Mock(origin=None), Path("0")),
            ):
                with (
                    self.subTest(expected=expected),
                    mock.patch("importlib.util.find_spec", return_value=found),
                    mock.patch.dict(
                        os.environ, {"PLAYWRIGHT_BROWSERS_PATH": "0"}, clear=True
                    ),
                    contextlib.redirect_stdout(io.StringIO()) as stdout,
                ):
                    proofs_setup.main(["--mode", "doctor"])
                self.assertIn(f"folder not found: {expected} --", stdout.getvalue())

    def test_a_browsers_folder_above_the_clone_is_never_used(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_full_browsers(root).rename(root / ".playwright-browsers")
            web_root = root / "clone"
            (web_root / "node_modules").mkdir(parents=True)
            home = root / "home"
            stdout = io.StringIO()
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch.object(Path, "home", return_value=home),
                contextlib.redirect_stdout(stdout),
            ):
                code = proofs_setup.main(
                    ["--mode", "doctor", "--web-root", str(web_root)]
                )
            self.assertEqual(code, 1)
            self.assertIn(
                f"[MISSING] Playwright browsers folder not found: {home}",
                stdout.getvalue(),
            )

    def test_check_firefox_print_geckodriver_present_firefox_absent(self) -> None:
        with (
            mock.patch(
                "shutil.which",
                side_effect=lambda name: (
                    "/usr/bin/geckodriver" if name == "geckodriver" else None
                ),
            ),
            mock.patch.object(proofs_setup, "_firefox_app_exists", return_value=False),
        ):
            line = proofs_setup._check_firefox_print()
        self.assertIn("Firefox", line)
        self.assertNotIn("geckodriver", line)

    def test_doctor_rejects_init_only_flags(self) -> None:
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as ctx,
        ):
            proofs_setup.main(["--mode", "doctor", "--apply"])
        self.assertEqual(ctx.exception.code, 2)


class ProofsSetupInitTest(unittest.TestCase):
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
            with mock.patch("shutil.which", return_value="/usr/bin/node"):
                missing, line = proofs_setup._check_node(tricky)
            self.assertTrue(missing)
            self.assertIn(f"(cd {proofs_setup.shlex.quote(str(tricky))} &&", line)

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


if __name__ == "__main__":  # pragma: no cover - test entry point
    unittest.main()
