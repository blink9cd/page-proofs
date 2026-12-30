"""Grouped suite: Windows batch-shim avoidance, cmd.exe metacharacter refusal, and non-CWD resolution."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lighthouse_run  # noqa: E402 - import follows the sys.path bootstrap above
import bounded_run  # noqa: E402 - put on sys.path by lighthouse_run's bootstrap above
import run_launcher  # noqa: E402 - tool's private src/, put on sys.path by lighthouse_run
import run_summary  # noqa: E402 - tool's private src/, put on sys.path by lighthouse_run
from _lighthouse_run_case import (  # noqa: E402 - beside this module, via the loader's top_level_dir
    ProjectCase,
)
from _lighthouse_run_fixtures import (  # noqa: E402 - beside this module, via the loader's top_level_dir
    FAKE_LIGHTHOUSE,
)


def _write_lighthouse_package(
    root: Path, *, bin_value: object, cli_rel: str = "cli/index.js", body: str = ""
) -> tuple[Path, Path]:
    """Create a `.bin/lighthouse.cmd` beside `node_modules/lighthouse/package.json`."""
    bin_cmd = root / "node_modules" / ".bin" / "lighthouse.cmd"
    bin_cmd.parent.mkdir(parents=True, exist_ok=True)
    bin_cmd.write_text("@echo off\n", encoding="utf-8", newline="\r\n")
    pkg_dir = root / "node_modules" / "lighthouse"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps({"name": "lighthouse", "bin": bin_value}),
        encoding="utf-8",
        newline="\n",
    )
    cli_path = pkg_dir / cli_rel
    cli_path.parent.mkdir(parents=True, exist_ok=True)
    cli_path.write_text(body or "console.log('ok');\n", encoding="utf-8", newline="\n")
    return bin_cmd, cli_path


def _plant_cwd_traps(folder: Path, stem: str) -> None:
    """Create Windows (.cmd/.exe) and POSIX (executable) decoy commands in `folder`."""
    folder.mkdir(exist_ok=True)
    (folder / f"{stem}.cmd").write_text("@echo off\n", encoding="utf-8", newline="\r\n")
    (folder / f"{stem}.exe").write_bytes(b"")
    posix_cmd = folder / stem
    posix_cmd.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
    posix_cmd.chmod(0o755)


class LauncherResolutionTests(unittest.TestCase):
    """Windows `.cmd`/`.bat` shims resolve to direct `node <cli.js>` when safe to do so."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_cmd_shim_resolves_package_bin_map_and_string_to_direct_node(self) -> None:
        for label, bin_value in (
            ("map", {"lighthouse": "./cli/index.js"}),
            ("string", "cli/index.js"),
        ):
            with self.subTest(label=label):
                project = self.root / label
                bin_cmd, cli_js = _write_lighthouse_package(
                    project, bin_value=bin_value
                )
                prefix = run_launcher.launch_prefix(bin_cmd, node=sys.executable)
                self.assertEqual(prefix, (sys.executable, str(cli_js.resolve())))

    def test_cmd_shim_refuses_bin_path_escaping_package_directory(self) -> None:
        project = self.root / "escape"
        outside = project / "node_modules" / "outside.js"
        outside.parent.mkdir(parents=True, exist_ok=True)
        outside.write_text("bad\n", encoding="utf-8", newline="\n")
        bin_cmd, _ = _write_lighthouse_package(project, bin_value="../outside.js")
        self.assertIsNone(run_launcher.resolve_lighthouse_js(bin_cmd))
        self.assertEqual(
            run_launcher.launch_prefix(bin_cmd, node=sys.executable), (str(bin_cmd),)
        )

    def test_falls_back_to_binary_when_not_shim_or_node_or_manifest_unusable(
        self,
    ) -> None:
        posix_bin = self.root / "node_modules" / ".bin" / "lighthouse"
        posix_bin.parent.mkdir(parents=True, exist_ok=True)
        posix_bin.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        self.assertEqual(
            run_launcher.launch_prefix(posix_bin, node=sys.executable),
            (str(posix_bin),),
        )

        project = self.root / "fallback"
        bin_cmd, _ = _write_lighthouse_package(
            project, bin_value={"lighthouse": "cli/index.js"}
        )
        # No node, or node itself is a .cmd shim.
        self.assertEqual(
            run_launcher.launch_prefix(bin_cmd, node=None), (str(bin_cmd),)
        )
        self.assertEqual(
            run_launcher.launch_prefix(bin_cmd, node=str(project / "node.cmd")),
            (str(bin_cmd),),
        )
        # Shim outside .bin has no sibling package directory.
        other_cmd = self.root / "other" / "lighthouse.cmd"
        other_cmd.parent.mkdir(parents=True, exist_ok=True)
        other_cmd.write_text("@echo off\n", encoding="utf-8", newline="\r\n")
        self.assertIsNone(run_launcher.resolve_lighthouse_js(other_cmd))

        # Invalid/missing package.json or missing bin entry or missing target file.
        for label, content in (
            ("bad-json", "{not json"),
            ("non-dict", "[]"),
            ("no-bin", json.dumps({"name": "lighthouse"})),
            ("missing-file", json.dumps({"bin": "cli/missing.js"})),
            ("non-str-bin", json.dumps({"bin": {"lighthouse": 123}})),
        ):
            with self.subTest(label=label):
                case_root = self.root / label
                cmd_path = case_root / "node_modules" / ".bin" / "lighthouse.cmd"
                cmd_path.parent.mkdir(parents=True, exist_ok=True)
                cmd_path.write_text("@echo off\n", encoding="utf-8", newline="\r\n")
                manifest = case_root / "node_modules" / "lighthouse" / "package.json"
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text(content, encoding="utf-8", newline="\n")
                self.assertIsNone(run_launcher.resolve_lighthouse_js(cmd_path))

        # Missing manifest altogether.
        no_manifest = self.root / "no-manifest" / "node_modules" / ".bin" / "lh.cmd"
        no_manifest.parent.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(run_launcher.resolve_lighthouse_js(no_manifest))


class CmdMetacharacterRefusalTests(unittest.TestCase):
    """Any `.cmd`/`.bat` fallback rejects cmd.exe metacharacters before spawning."""

    def test_run_job_refuses_metacharacters_for_cmd_and_bat_shims(self) -> None:
        job = run_summary.Job(1, "/", "mobile")
        bad_urls = (
            "http://127.0.0.1:8000/a&calc",
            "http://127.0.0.1:8000/a|calc",
            "http://127.0.0.1:8000/a<b",
            "http://127.0.0.1:8000/a>b",
            "http://127.0.0.1:8000/a^b",
            "http://127.0.0.1:8000/a%TEMP%b",
            "http://127.0.0.1:8000/a!PATH!b",
            "http://127.0.0.1:8000/a(b)",
            'http://127.0.0.1:8000/a"b',
            "http://127.0.0.1:8000/a\nb",
            "http://127.0.0.1:8000/a\rb",
        )
        for suffix in (".cmd", ".bat", ".CMD"):
            binary = Path(f"lighthouse{suffix}")
            for url in bad_urls:
                with (
                    self.subTest(suffix=suffix, url=url),
                    mock.patch.object(
                        bounded_run,
                        "run_bounded",
                        side_effect=AssertionError("must not spawn shim"),
                    ) as spawned,
                ):
                    outcome = lighthouse_run.run_job(
                        job,
                        binary=binary,
                        base_url=url,
                        reports=Path("reports"),
                        env={},
                        timeout=10.0,
                    )
                    spawned.assert_not_called()
                    self.assertIsNotNone(outcome.error)
                    self.assertIn("cmd.exe metacharacter", outcome.error or "")

    def test_cmd_shim_refuses_metacharacters_in_shim_path_itself(self) -> None:
        job = run_summary.Job(1, "/", "mobile")
        binary = Path("dir&calc") / "lighthouse.cmd"
        with mock.patch.object(
            bounded_run,
            "run_bounded",
            side_effect=AssertionError("must not spawn shim"),
        ) as spawned:
            outcome = lighthouse_run.run_job(
                job,
                binary=binary,
                base_url="http://127.0.0.1:8000",
                reports=Path("reports"),
                env={},
                timeout=10.0,
            )
        spawned.assert_not_called()
        self.assertIn("cmd.exe metacharacter", outcome.error or "")

    def test_empty_argv_is_safe_and_direct_binary_allows_percent_encoded_url(
        self,
    ) -> None:
        self.assertIsNone(run_launcher.unsafe_cmd_token([]))
        self.assertIsNone(run_launcher.check_argv_safe([]))
        argv = lighthouse_run.lighthouse_argv(
            (sys.executable, "cli.js"),
            "https://example.invalid/caf%C3%A9/",
            "mobile",
            Path("report.json"),
        )
        self.assertIsNone(run_launcher.check_argv_safe(argv))

    def test_is_cmd_shim_normalizes_trailing_dots_spaces_ads_and_cmd_names(
        self,
    ) -> None:
        for target in (
            "lighthouse.cmd.",
            "lighthouse.bat..",
            "lighthouse.cmd ",
            r"C:\dir\lighthouse.bat . ",
            "lighthouse.cmd::$DATA",
            r"C:\dir\lighthouse.bat:stream",
            "lighthouse.cmd .::$DATA",
            "cmd",
            "cmd.exe",
            r"C:\Windows\System32\CMD.EXE",
            "cmd.exe::$DATA",
            "%COMSPEC%",
            "%comspec%",
        ):
            with self.subTest(target=target):
                self.assertTrue(run_launcher.is_cmd_shim(target))
                argv = [target, "http://127.0.0.1:8000/a&calc"]
                self.assertIn(
                    "cmd.exe metacharacter", run_launcher.check_argv_safe(argv) or ""
                )
        for safe_target in ("node.exe", "lighthouse", "", "mycmd.exe"):
            with self.subTest(safe_target=safe_target):
                self.assertFalse(run_launcher.is_cmd_shim(safe_target))

    def test_run_job_resolves_extensionless_cmd_before_checking_metacharacters(
        self,
    ) -> None:
        job = run_summary.Job(1, "/", "mobile")
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            lh_cmd = bin_dir / "lighthouse.cmd"
            lh_cmd.write_text("@echo off\n", encoding="utf-8", newline="\r\n")
            env = {"PATH": f"{bin_dir}{os.sep}", "PATHEXT": ".com;.exe;.bat;.cmd"}
            for label, binary in (
                ("bare", Path("lighthouse")),
                ("with-dir", bin_dir / "lighthouse"),
            ):
                # Python 3.13+ ntpath.isabs rejects POSIX temp dirs (/...) as drive-relative; no-op on win32.
                with (
                    self.subTest(label=label),
                    mock.patch.object(sys, "platform", "win32"),
                    mock.patch.object(run_launcher.ntpath, "isabs", os.path.isabs),
                    mock.patch.object(
                        bounded_run,
                        "run_bounded",
                        side_effect=AssertionError("must not spawn shim"),
                    ) as spawned,
                ):
                    outcome = lighthouse_run.run_job(
                        job,
                        binary=binary,
                        base_url="http://127.0.0.1:8000/a&calc",
                        reports=Path(tmp) / "reports",
                        env=env,
                        timeout=10.0,
                    )
                    spawned.assert_not_called()
                    self.assertIn("cmd.exe metacharacter", outcome.error or "")

            # When safe, run_bounded receives the resolved argv[0].
            reports = Path(tmp) / "reports"
            reports.mkdir()
            completed = mock.Mock(returncode=1, stderr="boom")
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.object(run_launcher.ntpath, "isabs", os.path.isabs),
                mock.patch.object(
                    bounded_run, "run_bounded", return_value=completed
                ) as spawned,
            ):
                lighthouse_run.run_job(
                    job,
                    binary=Path("lighthouse"),
                    base_url="http://127.0.0.1:8000",
                    reports=reports,
                    env=env,
                    timeout=10.0,
                )
            spawned.assert_called_once()
            self.assertEqual(
                os.path.normcase(spawned.call_args.args[0][0]),
                os.path.normcase(str(lh_cmd)),
            )

    def test_resolve_command_ignores_cwd_node_and_dot_path_entries(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        base = Path(tmp.name)
        cwd_dir, empty_dir, good_dir = base / "cwd", base / "empty", base / "good"
        for folder in (cwd_dir, empty_dir, good_dir):
            folder.mkdir()
        _plant_cwd_traps(cwd_dir, "node")
        good_node = good_dir / "node.exe"
        good_node.write_bytes(b"")
        os.chdir(cwd_dir)

        with mock.patch.object(run_launcher.ntpath, "isabs", os.path.isabs):
            self.assertIsNone(
                run_launcher.resolve_command(
                    "node",
                    env={"PATH": f";.;.\\;{empty_dir}{os.sep}", "PATHEXT": ".exe;.cmd"},
                    platform="win32",
                )
            )
            found = run_launcher.resolve_command(
                "node",
                env={"PATH": f".;{good_dir}{os.sep}", "PATHEXT": ".exe;.cmd"},
                platform="win32",
            )
        self.assertIsNotNone(found)
        self.assertEqual(
            os.path.normcase(found or ""), os.path.normcase(str(good_node))
        )
        # Case-insensitive PATHEXT + single_dir_env drops mixed-case Path, keeps Pathext.
        scoped = run_launcher.single_dir_env(
            r"C:\good", {"Path": r"C:\bad", "Pathext": ".EXE;.CMD"}
        )
        self.assertEqual(scoped, {"PATH": r"C:\good", "PATHEXT": ".EXE;.CMD"})
        self.assertEqual(
            run_launcher.resolve_command(
                "node",
                env=scoped,
                platform="win32",
                is_file=lambda p: p.lower() == r"c:\good\node.cmd",
            ),
            r"C:\good\node.CMD",
        )
        self.assertIsNone(
            run_launcher.resolve_command(
                "", env={"PATH": str(good_dir)}, platform="win32"
            )
        )
        self.assertIsNone(
            run_launcher.resolve_command(
                str(empty_dir / "missing"), env={"PATHEXT": ".EXE"}, platform="win32"
            )
        )
        # POSIX resolution skips empty and `.` PATH entries and honors explicit `/`.
        posix_bin = good_dir / "node"
        posix_bin.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        posix_bin.chmod(0o755)
        self.assertIsNone(
            run_launcher.resolve_command(
                "node",
                env={"PATH": ":.:/opt/empty"},
                platform="linux",
                is_file=lambda p: p == "./node",
            )
        )
        self.assertEqual(
            run_launcher.resolve_command(
                "node",
                env={"PATH": ":.:/opt/good"},
                platform="linux",
                is_file=lambda p: p == "/opt/good/node",
            ),
            "/opt/good/node",
        )
        self.assertEqual(
            run_launcher.resolve_command(
                "/usr/bin/node",
                env={},
                platform="linux",
                is_file=lambda p: p == "/usr/bin/node",
            ),
            "/usr/bin/node",
        )
        self.assertIsNone(
            run_launcher.resolve_command(
                "/usr/bin/missing", env={}, platform="linux", is_file=lambda _p: False
            )
        )
        self.assertTrue(run_launcher._is_posix_executable(str(posix_bin)))
        self.assertFalse(run_launcher._is_posix_executable(str(empty_dir / "none")))
        self.assertEqual(
            run_launcher.resolve_argv(["lighthouse", "--version"], platform="linux"),
            ["lighthouse", "--version"],
        )
        with mock.patch.dict(os.environ, {"PATH": ""}, clear=False):
            self.assertIsNone(run_launcher.resolve_command("node", platform="win32"))
            self.assertIsNone(run_launcher.resolve_command("node", platform="linux"))


class DirectNodeEndToEndTests(ProjectCase):
    """End-to-end: a `.cmd` shim with a package JS entrypoint runs directly via `node`."""

    def test_direct_node_execution_bypasses_cmd_shim_even_with_metachar_in_out_path(
        self,
    ) -> None:
        # Plant a real package manifest pointing to a Python fake Lighthouse script so
        # sys.executable (a real binary, never a .cmd shim) can run it directly as `node`.
        bin_dir = self.root / "node_modules" / ".bin"
        for existing in bin_dir.glob("lighthouse*"):
            existing.unlink()
        bin_cmd, _ = _write_lighthouse_package(
            self.root,
            bin_value={"lighthouse": "cli/index.js"},
            body=FAKE_LIGHTHOUSE,
        )
        # Put an ampersand and percent sign in `--out` that would fail/inject through cmd.exe.
        self.out = self.out / "a&b%TEMP%"
        real_resolve = run_launcher.resolve_command

        def resolve_cmd(
            cmd: str,
            env: object = None,
            *,
            platform: str | None = None,
            is_file: object = None,
        ) -> str | None:
            if (
                cmd == "lighthouse"
                and isinstance(env, dict)
                and env.get("PATH") == str(bin_dir.absolute())
            ):
                return str(bin_cmd)
            if cmd == "node":
                return sys.executable
            return real_resolve(
                cmd,
                env if isinstance(env, dict) else None,
                platform=platform,
                is_file=is_file if callable(is_file) else None,
            )

        fake_chrome = lighthouse_run.run_facts.ChromeFacts(
            path=self.chrome, version="Fake Chrome 999.0.0"
        )
        with (
            mock.patch.object(run_launcher, "resolve_command", resolve_cmd),
            mock.patch.object(
                lighthouse_run.run_facts, "chrome_facts", return_value=fake_chrome
            ),
        ):
            code, _, err = self.run_main("--pages", "/", "--presets", "mobile")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            len(self.log.read_text(encoding="utf-8").splitlines()),
            lighthouse_run.MIN_RUNS,
        )

    def test_main_ignores_cwd_node_when_path_has_no_node(self) -> None:
        cwd_dir = self.root.parent / "cwd_trap"
        _plant_cwd_traps(cwd_dir, "node")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd_dir)
        with mock.patch.dict(os.environ, {"PATH": "."}):
            code, _, err = self.run_main("--pages", "/", "--presets", "mobile")
        self.assertEqual(code, 2)
        self.assertIn("node is not on PATH", err)

    def test_lighthouse_binary_ignores_cwd_trap(self) -> None:
        cwd_dir = self.root.parent / "cwd_lh_trap"
        _plant_cwd_traps(cwd_dir, "lighthouse")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd_dir)
        expected_dir = (self.root / "node_modules" / ".bin").resolve()
        found = lighthouse_run.lighthouse_binary(self.root)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.parent.resolve(), expected_dir)
        empty_root = self.root.parent / "no_lh_project"
        (empty_root / "node_modules" / ".bin").mkdir(parents=True)
        self.assertIsNone(lighthouse_run.lighthouse_binary(empty_root))

    def test_resolve_argv_win32_keeps_unresolved_command_unchanged(self) -> None:
        self.assertEqual(
            run_launcher.resolve_argv(
                ["missing_tool", "--version"],
                env={"PATH": "", "PATHEXT": ".EXE;.CMD"},
                platform="win32",
            ),
            ["missing_tool", "--version"],
        )


if __name__ == "__main__":
    unittest.main()
