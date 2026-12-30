#!/usr/bin/env python3
"""Check page-proofs prerequisites (`--mode doctor`) and scaffold targets (`--mode init`).

Two modes remove manual prerequisite hunting and targets boilerplate for `browser_pass`,
`print_pass`, and `lighthouse_run`:

- `--mode doctor`: verifies Python packages (`playwright`, `pypdf`, `pdfminer`),
  Playwright browser binaries (`chromium`, `firefox`, `webkit`), `node`/`npm` plus
  `node_modules`, poppler (`pdfinfo`, `pdffonts`, `pdfimages`, `pdftoppm`), and
  Firefox + `geckodriver` (for `print_pass --engine firefox`), printing exact install
  commands for any missing item.
- `--mode init`: generates a starter `<project>_targets.toml` for `browser_pass` or
  `print_pass` (dry-run to stdout unless `--apply` is passed).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

# The shared --help formatter and UTF-8 stdio policy: each a folder beside this tool's own
# folder, named rather than searched for, so a same-named folder above the clone is never
# imported in its place, and ahead of every installed distribution, so none of the same name
# can shadow it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "help_formatter"))
sys.path.insert(1, str(Path(__file__).resolve().parent.parent / "stdio_utf8"))

import help_formatter  # noqa: E402 - follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - follows the sys.path bootstrap above

_EXIT_OK = 0
_EXIT_MISSING = 1
_EXIT_BAD_INPUT = 2

_MODES = ("doctor", "init")
_KINDS = ("browser", "print")

_PYTHON_PACKAGES = ("playwright", "pypdf", "pdfminer")
_PLAYWRIGHT_PATTERNS = (
    ("chromium", "chromium_headless_shell-[0-9]*"),
    ("firefox", "firefox-[0-9]*"),
    ("webkit", "webkit-[0-9]*"),
)
_POPPLER_TOOLS = ("pdfinfo", "pdffonts", "pdfimages", "pdftoppm")
_BROWSERS_ENV = "PLAYWRIGHT_BROWSERS_PATH"
#: Playwright's hermetic mode: the variable's value, and where it keeps the builds inside the
#: installed package.
_HERMETIC_BROWSERS = "0"
_HERMETIC_FOLDER = Path("driver", "package", ".local-browsers")
_MACOS_FIREFOX_BIN = Path("/Applications/Firefox.app/Contents/MacOS/firefox")
_PROJECT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _project_slug(value: str) -> str:
    """Validate `--project` as a safe slug for filenames and TOML strings."""
    if not _PROJECT_SLUG_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "project must start with a letter or digit and contain only "
            "letters, digits, hyphens, or underscores"
        )
    return value


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser with named options only."""
    parser = argparse.ArgumentParser(
        description=(
            "Check prerequisites for browser_pass, print_pass, and lighthouse_run, "
            "or scaffold a starter targets TOML file."
        ),
        formatter_class=help_formatter.UnsetHidingFormatter,
        epilog=(
            "Prerequisites: Python 3.12+ (standard library only for this tool).\n\n"
            "Run order: run `--mode doctor` to verify browsers, poppler, Node, and "
            "Python extras; run `--mode init --kind browser --project <name> --apply` "
            "to scaffold a starter targets file.\n\n"
            "Exit codes: 0 ready (or init succeeded) - 1 doctor found one or more "
            "missing required prerequisites - 2 invalid arguments or refusal to "
            "overwrite an existing file without --force."
        ),
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=_MODES,
        help="doctor: check prerequisites; init: scaffold a starter targets TOML file.",
    )
    parser.add_argument(
        "--browsers",
        type=Path,
        default=None,
        help=(
            f"For --mode doctor, Playwright browsers folder (falls back to "
            f"${_BROWSERS_ENV}, or Playwright's cache)."
        ),
    )
    parser.add_argument(
        "--web-root",
        type=Path,
        default=None,
        help="For --mode doctor, folder holding package.json and node_modules.",
    )
    parser.add_argument(
        "--kind",
        choices=_KINDS,
        default=None,
        help="For --mode init, which targets format to scaffold: browser or print; uses browser when omitted.",
    )
    parser.add_argument(
        "--project",
        type=_project_slug,
        default=None,
        help="For --mode init, project slug used in header and default filename; uses site when omitted.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="For --mode init with --apply, output path; falls back to <project>_targets.toml.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        default=None,
        help="For --mode init, write the starter targets file instead of printing to stdout.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=None,
        help="For --mode init with --apply, overwrite an existing output file.",
    )
    return parser


def _default_playwright_cache(environ: Mapping[str, str]) -> Path:
    """The folder a plain `playwright install` fills, by the rule Playwright itself uses.

    macOS has no variable for it; Linux honors XDG_CACHE_HOME and Windows LOCALAPPDATA, each
    falling back to its usual folder under the home folder when unset or empty.
    """
    if sys.platform == "darwin":
        cache = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        named = environ.get("LOCALAPPDATA")
        cache = Path(named) if named else Path.home() / "AppData" / "Local"
    else:
        named = environ.get("XDG_CACHE_HOME")
        cache = Path(named) if named else Path.home() / ".cache"
    return cache / "ms-playwright"


def _browsers_dir_from_env(value: str) -> Path:
    """The folder a PLAYWRIGHT_BROWSERS_PATH value names, taken literally as Playwright does.

    The hermetic value names the folder inside the installed package, or stays as given where
    that package cannot be found, so the doctor reports it missing.
    """
    if value == _HERMETIC_BROWSERS:
        spec = importlib.util.find_spec("playwright")
        if spec is not None and spec.origin is not None:
            return Path(spec.origin).parent / _HERMETIC_FOLDER
    return Path(value)


def _resolve_browsers_dir(explicit: Path | None, environ: Mapping[str, str]) -> Path:
    """Resolve the Playwright browser cache directory for doctor inspection."""
    if explicit is not None:
        return explicit.expanduser()
    from_env = environ.get(_BROWSERS_ENV)
    if from_env:
        return _browsers_dir_from_env(from_env)
    return _default_playwright_cache(environ)


def _firefox_app_exists() -> bool:  # pragma: no cover - host app probe
    """Whether the macOS Firefox application binary is present."""
    return _MACOS_FIREFOX_BIN.is_file()


def _check_python_packages() -> tuple[bool, str]:
    """Check Python runtime packages for browser_pass and print_pass."""
    absent = [pkg for pkg in _PYTHON_PACKAGES if importlib.util.find_spec(pkg) is None]
    if absent:
        install_cmd = (
            'pip install ".[browser,print]"'
            if sys.platform == "win32"
            else "pip install '.[browser,print]'"
        )
        return (
            True,
            f"[MISSING] Python packages: {', '.join(absent)} -- "
            f"install with: {install_cmd}",
        )
    return (False, f"[OK] Python packages installed: {', '.join(_PYTHON_PACKAGES)}")


def _check_playwright_browsers(browsers_dir: Path) -> tuple[bool, str]:
    """Check Playwright browser binary directories."""
    if not browsers_dir.is_dir():
        return (
            True,
            f"[MISSING] Playwright browsers folder not found: {browsers_dir} -- "
            "install with: python -m playwright install --only-shell "
            "chromium firefox webkit",
        )
    try:
        absent = [
            engine
            for engine, pattern in _PLAYWRIGHT_PATTERNS
            if not any(entry.is_dir() for entry in browsers_dir.glob(pattern))
        ]
    except OSError as error:
        detail = error.strerror or type(error).__name__
        return (
            True,
            f"[MISSING] Playwright browsers folder unreadable ({browsers_dir}): {detail}",
        )
    if absent:
        return (
            True,
            f"[MISSING] Playwright browsers in {browsers_dir}: {', '.join(absent)} -- "
            f"install with: python -m playwright install --only-shell "
            f"{' '.join(absent)}",
        )
    return (False, f"[OK] Playwright browsers present in {browsers_dir}")


def _check_node(web_root: Path) -> tuple[bool, str]:
    """Check node, npm, and web_root/node_modules."""
    missing_bins = [name for name in ("node", "npm") if shutil.which(name) is None]
    if missing_bins:
        if sys.platform == "darwin":
            node_hint = "brew install node"
        elif sys.platform == "win32":
            node_hint = "winget install OpenJS.NodeJS.LTS"
        else:
            node_hint = "your system package manager"
        return (
            True,
            f"[MISSING] Node toolchain: {', '.join(missing_bins)} not on PATH -- "
            f"install Node.js 22+ (e.g. {node_hint}), then run "
            "`npm ci --ignore-scripts`",
        )
    node_modules = web_root / "node_modules"
    if not node_modules.is_dir():
        if sys.platform == "win32":
            ci_hint = f'npm --prefix "{web_root}" ci --ignore-scripts'
        else:
            ci_hint = f"(cd {shlex.quote(str(web_root))} && npm ci --ignore-scripts)"
        return (
            True,
            f"[MISSING] node_modules missing under {web_root} -- run: {ci_hint}",
        )
    return (False, f"[OK] node/npm on PATH and node_modules ready in {web_root}")


def _check_poppler() -> tuple[bool, str]:
    """Check poppler CLI readers on PATH."""
    absent = [tool for tool in _POPPLER_TOOLS if shutil.which(tool) is None]
    if absent:
        if sys.platform == "darwin":
            install_hint = "brew install poppler"
        elif sys.platform == "win32":
            install_hint = (
                "winget install oschwartz10612.Poppler "
                "(or install poppler and add its bin folder to PATH)"
            )
        else:
            install_hint = "sudo apt-get install poppler-utils"
        return (
            True,
            f"[MISSING] poppler tools: {', '.join(absent)} -- "
            f"install with: {install_hint}",
        )
    return (False, f"[OK] poppler tools on PATH: {', '.join(_POPPLER_TOOLS)}")


def _check_firefox_print() -> str:
    """Check Firefox + geckodriver availability for print_pass --engine firefox."""
    if sys.platform != "darwin":
        return "[INFO] print_pass --engine firefox is macOS-only (skipped on this platform)"
    has_gecko = shutil.which("geckodriver") is not None
    has_firefox = shutil.which("firefox") is not None or _firefox_app_exists()
    if has_gecko and has_firefox:
        return "[OK] Firefox and geckodriver ready for print_pass --engine firefox"
    parts: list[str] = []
    if not has_gecko:
        parts.append("geckodriver (`brew install geckodriver`)")
    if not has_firefox:
        parts.append("Firefox (`brew install --cask firefox`)")
    return (
        f"[WARN] Firefox print engine optional prerequisites missing: "
        f"{', '.join(parts)}"
    )


def _run_doctor(browsers_arg: Path | None, web_root_arg: Path | None) -> int:
    """Run all prerequisite checks and print actionable install commands."""
    web_root = (
        web_root_arg.expanduser()
        if web_root_arg is not None
        else Path(__file__).resolve().parent.parent
    )
    browsers_dir = _resolve_browsers_dir(browsers_arg, os.environ)
    checks = [
        _check_python_packages(),
        _check_playwright_browsers(browsers_dir),
        _check_node(web_root),
        _check_poppler(),
    ]
    missing = any(is_missing for is_missing, _line in checks)
    for _is_missing, line in checks:
        print(line)
    print(_check_firefox_print())
    return _EXIT_MISSING if missing else _EXIT_OK


def _render_starter(kind: str, project: str) -> str:
    """Render a starter browser_pass or print_pass targets TOML document."""
    if kind == "print":
        slug = re.sub(r"[-_]+", "-", project.lower()).strip("-")
        return (
            f"# Starter print_pass targets for {project}.\n"
            'backgrounds = "both"\n\n'
            "[[target]]\n"
            f'name = "{slug}-home"\n'
            'page = "/"\n\n'
            "[[target.state]]\n"
            'name = "default"\n\n'
            "[[target.state]]\n"
            'name = "reduced"\n'
            'reduced_motion = "reduce"\n'
        )
    return (
        f"# Starter browser_pass targets for {project}.\n"
        'pages = ["/"]\n\n'
        "[[viewport]]\n"
        "width = 390\n"
        "height = 844\n"
        "rotates = true\n\n"
        "[[viewport]]\n"
        "width = 1280\n"
        "height = 800\n"
        "rotates = false\n"
    )


def _write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 text with LF newlines atomically to `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _run_init(
    kind: str, project: str, output: Path | None, *, apply: bool, force: bool
) -> int:
    """Print or write a starter targets TOML file."""
    text = _render_starter(kind, project)
    if not apply:
        if force or output is not None:
            print(
                "proofs_setup: --force and --output require --apply",
                file=sys.stderr,
            )
            return _EXIT_BAD_INPUT
        print(text, end="")
        return _EXIT_OK
    target = (
        output.expanduser() if output is not None else Path(f"{project}_targets.toml")
    )
    if os.path.lexists(target) and not force:
        print(
            f"proofs_setup: {target} already exists; pass --force to overwrite",
            file=sys.stderr,
        )
        return _EXIT_BAD_INPUT
    if target.is_dir():
        print(
            f"proofs_setup: {target} is a directory; pass a file path to --output",
            file=sys.stderr,
        )
        return _EXIT_BAD_INPUT
    try:
        _write_text_atomic(target, text)
    except OSError as error:
        detail = error.strerror or type(error).__name__
        print(f"proofs_setup: cannot write {target}: {detail}", file=sys.stderr)
        return _EXIT_BAD_INPUT
    print(f"proofs_setup: wrote {target}")
    return _EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for `--mode doctor` and `--mode init`."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.mode == "doctor":
        if (
            args.apply
            or args.force
            or args.output is not None
            or args.kind is not None
            or args.project is not None
        ):
            parser.error(
                "--kind, --project, --apply, --force, and --output are valid only with --mode init"
            )
        return _run_doctor(args.browsers, args.web_root)
    if args.browsers is not None or args.web_root is not None:
        parser.error("--browsers and --web-root are valid only with --mode doctor")
    return _run_init(
        args.kind or "browser",
        args.project or "site",
        args.output,
        apply=bool(args.apply),
        force=bool(args.force),
    )


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
