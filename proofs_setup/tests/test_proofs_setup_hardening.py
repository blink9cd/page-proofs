"""Regression tests for proofs_setup Round 1 hardening fixes."""

from __future__ import annotations

import io
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR))
sys.path.insert(0, str(_TOOL_DIR.parent / "print_pass" / "src"))

import print_targets  # noqa: E402 - sibling tool src/ via sys.path insert above
import proofs_setup  # noqa: E402 - tool entry point via sys.path insert above


class ProofsSetupHardeningTests(unittest.TestCase):
    """Print target slug normalization, --force/--output without --apply, OSError on write."""

    def test_print_starter_normalizes_project_and_passes_print_targets(self) -> None:
        for project in ("My_Site", "Demo__App--", "A_B_C"):
            with self.subTest(project=project):
                text = proofs_setup._render_starter("print", project)
                parsed = print_targets.parse_targets(tomllib.loads(text))
                self.assertEqual(len(parsed.targets), 1)

    def test_init_without_apply_rejects_force_and_output(self) -> None:
        for extra in (["--force"], ["--output", "out.toml"]):
            with self.subTest(extra=extra):
                err = io.StringIO()
                with redirect_stderr(err):
                    code = proofs_setup.main(
                        ["--mode", "init", "--project", "demo", *extra]
                    )
                self.assertEqual(code, proofs_setup._EXIT_BAD_INPUT)
                self.assertIn("require --apply", err.getvalue())

    def test_init_catches_oserror_from_write_text_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "targets.toml"
            err = io.StringIO()
            with (
                mock.patch.object(
                    proofs_setup,
                    "_write_text_atomic",
                    side_effect=PermissionError(13, "denied"),
                ),
                redirect_stderr(err),
            ):
                code = proofs_setup.main(
                    [
                        "--mode",
                        "init",
                        "--project",
                        "demo",
                        "--apply",
                        "--output",
                        str(out),
                    ]
                )
            self.assertEqual(code, proofs_setup._EXIT_BAD_INPUT)
            self.assertIn("denied", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - test entry point
    unittest.main()
