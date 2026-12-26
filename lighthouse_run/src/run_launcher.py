"""Resolve and validate how `lighthouse_run` launches the pinned Lighthouse CLI.

On Windows, npm writes a `lighthouse.cmd` batch shim under `node_modules/.bin/`. Launching a
`.cmd`/`.bat` file through `CreateProcess` routes arguments through `cmd.exe`, where
metacharacters such as `&`, `|`, `%`, `!`, `^`, `<`, `>`, `(`, `)`, `"`, CR, and LF can
inject commands or corrupt arguments. Whenever `node` is a direct executable and Lighthouse's
installed `package.json` names a JS CLI entrypoint inside `node_modules/lighthouse/`, this
module replaces the `.cmd` shim with `[node, <cli.js>]` so `cmd.exe` is never invoked. Any
remaining `.cmd`/`.bat` fallback is checked before spawn and refused if any argument carries
a `cmd.exe` metacharacter.

Entry point assumptions: standard library only; pure helpers plus manifest lookup on disk.
"""

from __future__ import annotations

import json
import ntpath
import os
import posixpath
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Final

#: Windows batch shim extensions brokered through cmd.exe by CreateProcess.
CMD_SHIM_SUFFIXES: Final = (".cmd", ".bat")

#: Windows command-processor targets that route arguments through cmd.exe parsing.
_CMD_NAMES: Final = frozenset({"cmd", "cmd.exe", "%comspec%"})

#: Windows and POSIX PATH separators, independent of the host running unit tests.
_WIN_PATHSEP: Final = ";"
_POSIX_PATHSEP: Final = ":"

#: Standard Windows PATHEXT fallback when the environment omits PATHEXT.
_DEFAULT_PATHEXT: Final = ".COM;.EXE;.BAT;.CMD"

#: Characters cmd.exe interprets as command separators, redirections, or expansions in args.
CMD_METACHARS: Final = frozenset('&|<>^%!()\r\n"')

#: Metacharacters disallowed in a batch shim's own path (parentheses stay allowed for
#: standard Windows install directories such as `Program Files (x86)`).
_CMD_PATH_METACHARS: Final = frozenset('&|<>^%!\r\n"')

#: Installed npm package and bin key for the pinned Lighthouse CLI.
_LIGHTHOUSE_PACKAGE: Final = "lighthouse"


def is_cmd_shim(path: Path | str) -> bool:
    """Whether `path` targets `cmd`/`cmd.exe`, `%COMSPEC%`, or a `.bat`/`.cmd` batch shim.

    Normalizes NTFS alternate data streams, trailing dots/spaces, and case the way Windows
    resolves executable targets.
    """
    normalized = PureWindowsPath(str(path)).name.split(":", 1)[0].rstrip(" .").lower()
    return normalized in _CMD_NAMES or normalized.endswith(CMD_SHIM_SUFFIXES)


def _env_lookup(mapping: Mapping[str, str], name: str, default: str) -> str:
    """Case-insensitive environment lookup, returning `default` if absent."""
    upper = name.upper()
    for key, value in mapping.items():
        if key.upper() == upper:
            return value
    return default


def single_dir_env(
    folder: Path | str, base_env: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Minimal environment restricting `PATH` to `folder` while preserving `PATHEXT`."""
    source: Mapping[str, str] = os.environ if base_env is None else base_env
    return {
        "PATH": str(folder),
        "PATHEXT": _env_lookup(source, "PATHEXT", _DEFAULT_PATHEXT),
    }


def _is_posix_executable(path: str) -> bool:
    """Whether `path` is an existing executable regular file on POSIX."""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _resolve_win32_cmd(
    cmd: str,
    env: Mapping[str, str] | None,
    is_file: Callable[[str], bool],
) -> str | None:
    """Resolve `cmd` via `PATH`/`PATHEXT` on Windows without implicit CWD lookup."""
    source: Mapping[str, str] = os.environ if env is None else env
    pathext_env = _env_lookup(source, "PATHEXT", _DEFAULT_PATHEXT)
    exts = [ext for ext in pathext_env.split(_WIN_PATHSEP) if ext]
    _, suffix = ntpath.splitext(cmd)
    has_ext = suffix.lower() in {ext.lower() for ext in exts}
    candidates = [cmd] if has_ext else [cmd + ext for ext in exts]
    if ntpath.dirname(cmd):
        for candidate in candidates:
            if is_file(candidate):
                return candidate
        return None
    path_env = _env_lookup(source, "PATH", "")
    for raw_entry in path_env.split(_WIN_PATHSEP):
        entry = raw_entry.strip().strip('"')
        if not entry or ntpath.normpath(entry) == ".":
            continue
        for candidate in candidates:
            full = ntpath.join(entry, candidate)
            if is_file(full):
                return full
    return None


def _resolve_posix_cmd(
    cmd: str,
    env: Mapping[str, str] | None,
    is_file: Callable[[str], bool],
) -> str | None:
    """Resolve `cmd` via `PATH` on POSIX, skipping empty and `.` entries."""
    if "/" in cmd:
        return cmd if is_file(cmd) else None
    source: Mapping[str, str] = os.environ if env is None else env
    path_env = source.get("PATH", "")
    for entry in path_env.split(_POSIX_PATHSEP):
        if not entry or posixpath.normpath(entry) == ".":
            continue
        full = posixpath.join(entry, cmd)
        if is_file(full):
            return full
    return None


def resolve_command(
    cmd: str,
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    is_file: Callable[[str], bool] | None = None,
) -> str | None:
    """Resolve executable `cmd` via `PATH`/`PATHEXT` without searching the current directory."""
    if not cmd:
        return None
    target = sys.platform if platform is None else platform
    if target == "win32":
        return _resolve_win32_cmd(
            cmd, env, os.path.isfile if is_file is None else is_file
        )
    return _resolve_posix_cmd(
        cmd, env, _is_posix_executable if is_file is None else is_file
    )


def resolve_argv(
    argv: Sequence[str],
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    is_file: Callable[[str], bool] | None = None,
) -> list[str]:
    """Return `argv` with `argv[0]` resolved via `PATH`/`PATHEXT` on Windows (no CWD search)."""
    target = sys.platform if platform is None else platform
    args = list(argv)
    if target == "win32" and args:
        resolved = resolve_command(args[0], env, platform=target, is_file=is_file)
        if resolved is not None:
            args[0] = resolved
    return args


def unsafe_cmd_token(argv: Sequence[str]) -> str | None:
    """First `argv` token containing a `cmd.exe` metacharacter, or `None` if safe."""
    if not argv:
        return None
    if any(ch in _CMD_PATH_METACHARS for ch in argv[0]):
        return argv[0]
    for token in argv[1:]:
        if any(ch in CMD_METACHARS for ch in token):
            return token
    return None


def resolve_lighthouse_js(binary: Path) -> Path | None:
    """Resolve the installed Lighthouse JS CLI beside a `.bin/` shim, or `None`.

    Reads `node_modules/lighthouse/package.json` relative to `binary`'s `.bin` parent and
    refuses any `bin` path that escapes the package directory or does not name a file.
    """
    if binary.parent.name != ".bin":
        return None
    pkg_dir = binary.parent.parent / _LIGHTHOUSE_PACKAGE
    try:
        data: object = json.loads(
            (pkg_dir / "package.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):  # fmt: skip
        return None
    if not isinstance(data, dict):
        return None
    bin_field = data.get("bin")
    entry: str | None = None
    if isinstance(bin_field, str):
        entry = bin_field
    elif isinstance(bin_field, dict):
        named = bin_field.get(_LIGHTHOUSE_PACKAGE)
        if isinstance(named, str):
            entry = named
    if not entry:
        return None
    pkg_root = pkg_dir.resolve()
    candidate = (pkg_root / entry).resolve()
    if not candidate.is_relative_to(pkg_root) or not candidate.is_file():
        return None
    return candidate


def launch_prefix(binary: Path, *, node: str | None) -> tuple[str, ...]:
    """Command prefix for launching `binary`: `[node, cli.js]` over a `.cmd` shim when safe."""
    if is_cmd_shim(binary) and node is not None and not is_cmd_shim(node):
        script = resolve_lighthouse_js(binary)
        if script is not None:
            return (node, str(script))
    return (str(binary),)


def build_argv(
    binary: Path | Sequence[str], url: str, report_path: Path, flags: Sequence[str]
) -> list[str]:
    """Assemble the command line for one Lighthouse invocation."""
    prefix = [str(binary)] if isinstance(binary, Path) else list(binary)
    return [*prefix, url, f"--output-path={report_path}", *flags]


def check_argv_safe(argv: Sequence[str]) -> str | None:
    """Refusal reason when `argv` passes a `cmd.exe` metacharacter to a batch shim, else `None`."""
    if argv and is_cmd_shim(argv[0]):
        bad = unsafe_cmd_token(argv)
        if bad is not None:
            return (
                f"refusing to pass cmd.exe metacharacter in {bad!r} to "
                f"Windows batch shim {argv[0]!r}"
            )
    return None
