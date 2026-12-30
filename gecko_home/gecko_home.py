"""The Firefox home a Gecko launch is pointed at: the folders it would find for itself, redirected.

Firefox finds its home, its application-data folders and its temporary folder from four
environment variables. A launch that redirects only some of them still reaches the others in
the reader's own home: one that left `CFFIXED_USER_HOME` and `TMPDIR` alone found a staged
Firefox update there and started the updater against the installed Firefox. So every launch
redirects all four, into one throwaway root, through this one copy:

- `make_gecko_home` names and makes the folders under a root;
- `gecko_home_env` hands the four on, set after the caller's environment so none can be undone,
  and drops Firefox's own switches, NSPR's logging and the TLS key log from that environment;
- `remove_gecko_home` removes the tree once the launch is done.

All three are plain folders and a mapping, which a test can make and read without starting a
browser. A caller's own folders (a profile root, a log) are the caller's to add under the root.

macOS makes some folders in a home it is pointed at with an everyone-deny-delete ACL, and a
plain recursive removal of the root then fails on each (measured). Two measures answer it, and
both are kept. `make_gecko_home` makes the folders macOS was seen to make first, as ordinary
folders, so that a root left behind by a run that died can still be removed by hand. And
`remove_gecko_home` strips every ACL in the tree before it removes it, since macOS may make
another such folder at any point in a session (`Documents` was first seen made as a session
stopped), and a list made ahead of time cannot be known to be whole.

The home redirect is macOS's alone: `CFFIXED_USER_HOME` is read by macOS's frameworks, and
elsewhere Firefox finds its home from `HOME`, which this module leaves as the caller set it.

Every behavior claimed here was measured on macOS, except the removal off it. The strip runs
on macOS alone: off it, `remove_gecko_home` checks the root and removes the tree with no strip.
That is reasoning, not measurement (not measured): the ACL is something macOS gives the
folders it makes in a redirected home, so elsewhere there is none to strip, and GNU's chmod has
no `-N` to strip one with.

Entry point assumptions: a library, with no CLI. Callers put this folder on `sys.path` by its
fixed path beside them. It needs the standard library and `bounded_run/` (its bounded runner),
the folder beside this one, reached the same way. The strip is macOS's own `/bin/chmod`, by
its full path.
"""

from __future__ import annotations

import itertools
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

# The shared tree-killing subprocess runner: bounded_run is the folder beside this one, at the
# repository root. It goes second, just after the entry an importer puts first, and so ahead
# of every installed distribution: none of the same name can shadow it.
sys.path.insert(1, str(Path(__file__).resolve().parent.parent / "bounded_run"))

import bounded_run

#: The four variables every Gecko launch redirects, in the order `gecko_home_env` sets them.
REDIRECTED: Final = (
    "CFFIXED_USER_HOME",
    "MOZ_APP_DATA",
    "MOZ_LOCAL_APP_DATA",
    "TMPDIR",
)

#: What the caller's environment may not hand Firefox: its own switches, its startup's, and
#: NSPR's logging, by prefix (a log file of Firefox's, a crash report's destination, its
#: content sandbox or process separation off, a profile to open, such as the reader's own
#: through `XRE_PROFILE_PATH`), and the file TLS session keys would be written to.
DROPPED_PREFIXES: Final = ("MOZ_", "NSPR_LOG_", "XRE_")
DROPPED_KEYS: Final = frozenset({"SSLKEYLOGFILE"})

#: The folders macOS was seen to make in a home it is pointed at, each with an
#: everyone-deny-delete ACL: Library and Downloads as a session starts, and Documents as one
#: stopped, in 2 of 11 measured runs. Made here first, all three stayed ordinary folders
#: through a session and its stop in the runs that checked.
_LOCKED_HOME_FOLDERS: Final = ("Library", "Downloads", "Documents")

#: The strip's command, before the paths it is handed: macOS's chmod, by its full path, since
#: `-N`, which removes every ACL entry, is its own and not GNU's; `-h` changes a symlink itself,
#: never what it points at. Not `-R`: a recursive strip also strips the ACL of whatever a
#: symlink in the tree points at, outside the tree too, and `-R` refuses `-h`. A home does
#: hold such a symlink: a print leaves one in it to the printer's description file, a system
#: file outside it (all measured). No `--` ends the options: after `-N`, this chmod takes it for
#: a path in the working directory, and exits 1 for want of one (measured). Every path it is
#: handed is absolute instead, so none begins with `-` to be read as an option.
_STRIP: Final = ("/bin/chmod", "-h", "-N")

#: How long one strip may take: it changes a few hundred entries at most.
STRIP_TIMEOUT_SECONDS: Final = 30.0

#: The most paths one strip is handed, far inside the limit on a command's arguments.
PATHS_PER_STRIP: Final = 256


class GeckoHomeError(Exception):
    """A home that could not be made or removed; the one-line message names its root."""


class RunBounded(Protocol):
    """What runs a command to its end within a timeout: `bounded_run.run_bounded` is one."""

    def __call__(
        self, argv: Sequence[str], *, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Run `argv`, its output captured as text; `subprocess.TimeoutExpired` past `timeout`."""


@dataclass(frozen=True)
class GeckoHome:
    """The root a launch is redirected into, and each folder in it that a variable names."""

    root: Path  # TMPDIR, and the parent of every other entry
    home: Path  # CFFIXED_USER_HOME: the home macOS's frameworks resolve
    app_data: Path  # MOZ_APP_DATA: Profiles, pending pings and crash reports
    local_app_data: Path  # MOZ_LOCAL_APP_DATA: its local, cache-side counterpart


def make_gecko_home(root: Path) -> GeckoHome:
    """Name the folders under `root` and make them, the home folders macOS locks among them.

    The home folders are made before Firefox starts, and so before macOS can make them with
    its everyone-deny-delete ACL: made here, they stay ordinary folders.

    `root` must be absolute and, if it is there already, a folder that is not a symlink, as
    `remove_gecko_home` requires: so a run never makes a home that removal would refuse, nor
    makes one through a symlink, in whatever it points at. A root not there yet is made. All
    of this is checked before anything is made. Making one that exists already changes
    nothing.

    The caller passes a fresh folder, for example one from `tempfile.mkdtemp()`:
    `remove_gecko_home` removes the whole tree at `root`, including anything already in it.

    Raises:
        GeckoHomeError: `root` is relative, could not be examined, or is a symlink or not a
            folder, and nothing was made. The one-line message names `root`.
    """
    _require_real_folder(root, _not_made, missing_ok=True)
    made = GeckoHome(
        root=root,
        home=root / "home",
        app_data=root / "app-data",
        local_app_data=root / "local-app-data",
    )
    homes = (made.home / name for name in _LOCKED_HOME_FOLDERS)
    for folder in (made.app_data, made.local_app_data, *homes):
        folder.mkdir(parents=True, exist_ok=True)
    return made


def gecko_home_env(base: Mapping[str, str], home: GeckoHome) -> dict[str, str]:
    """`base`, copied, its Firefox switches dropped, and each of `REDIRECTED` set into `home`.

    Every key in `base` starting with one of `DROPPED_PREFIXES`, and each of `DROPPED_KEYS`,
    is dropped first, so none changes what Firefox does or where it writes. Each redirect is
    then set after what is kept, so nothing in the caller's environment can undo one. Nothing
    else is changed: a guard a caller sets of its own (a `MOZ_` one included) goes on after
    this returns.
    """
    kept = {
        key: value
        for key, value in base.items()
        if key not in DROPPED_KEYS and not key.startswith(DROPPED_PREFIXES)
    }
    return {
        **kept,
        "CFFIXED_USER_HOME": str(home.home),
        "MOZ_APP_DATA": str(home.app_data),
        "MOZ_LOCAL_APP_DATA": str(home.local_app_data),
        "TMPDIR": str(home.root),
    }


def remove_gecko_home(
    root: Path,
    *,
    run: RunBounded = bounded_run.run_bounded,
    remove: Callable[[Path], None] = shutil.rmtree,
    platform: str = sys.platform,
) -> None:
    """Remove the home at `root`, every ACL in it stripped first on macOS.

    `root` must be an absolute path to a real folder, never a symlink, and is checked before
    anything runs: a walk from a symlinked root, and each strip under it, would reach
    whatever it points at. On macOS (`platform` "darwin"), every entry of the tree is then
    named to the strip, a symlink as itself and never followed, a batch of paths at a time,
    each strip bounded by `STRIP_TIMEOUT_SECONDS`; then `remove` removes the tree. Nothing is
    removed unless every strip succeeded.

    On any other platform nothing is stripped and `remove` removes the tree straight after the
    check. That rests on reasoning, not measurement (not measured): the everyone-deny-delete
    ACL is something macOS gives the folders it makes in a redirected `CFFIXED_USER_HOME`, so
    elsewhere there is none to strip, and GNU's chmod has no `-N` to strip one with.

    Its precondition is that nothing writes into the home from the stop on. The strip names
    each entry by the path the walk found, so a folder swapped for a symlink in between would
    carry the strip to the link's target, and a hard link to a file outside would have that
    file's ACL stripped too. Neither can be told from here: this rests on that precondition,
    and on nothing the run starts making a hard link to a file outside, which was not
    measured.

    Raises:
        GeckoHomeError: `root` is relative, could not be examined, or is a symlink or not a
            folder; the tree could not be walked; a strip could not run, timed out or
            failed; or the removal failed. The one-line message names `root`.
    """
    _require_real_folder(root, _not_removed)
    if platform == "darwin":
        _strip_tree(root, run)
    try:
        remove(root)
    except OSError as error:
        raise _not_removed(root, _first_line(error)) from error


def _require_real_folder(
    root: Path,
    refused: Callable[[Path, str], GeckoHomeError],
    *,
    missing_ok: bool = False,
) -> None:
    """Refuse `root`, by the error `refused` gives, unless it is an absolute path to a folder.

    The folder must not be a symlink, and is examined as itself, never followed. With
    `missing_ok`, a root not there at all passes too, for `make_gecko_home` to make. A relative
    path is resolved against whatever the working directory is, so what it names would hang on
    where the run was started rather than on what it was handed.
    """
    if not root.is_absolute():
        raise refused(root, "its path is not absolute")
    try:
        mode = root.lstat().st_mode
    except OSError as error:
        if missing_ok and isinstance(error, FileNotFoundError):
            _require_folder_ancestor(root, refused)
            return
        raise refused(
            root, f"it could not be examined: {_first_line(error)}"
        ) from error
    if stat.S_ISLNK(mode):
        raise refused(root, "it is a symlink, which is never followed")
    if root.is_junction():
        raise refused(root, "it is a junction, which is never followed")
    if not stat.S_ISDIR(mode):
        raise refused(root, "it is not a folder")


def _require_folder_ancestor(
    root: Path, refused: Callable[[Path, str], GeckoHomeError]
) -> None:
    """Refuse a missing `root` whose nearest existing ancestor is not a folder.

    On Windows, `lstat` under a plain file raises `FileNotFoundError` rather than
    `NotADirectoryError`, so checking the nearest existing ancestor catches it before `mkdir`.
    """
    ancestor = root.parent
    while (
        not ancestor.exists()
        and not ancestor.is_symlink()
        and ancestor != ancestor.parent
    ):
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        raise refused(root, f"it could not be examined: {ancestor} is not a folder")


def _strip_tree(root: Path, run: RunBounded) -> None:
    """Strip every ACL from `root` and every entry under it, a batch of paths at a time."""
    try:
        entries = _every_entry(root)
    except OSError as error:
        raise _not_removed(
            root, f"it could not be walked: {_first_line(error)}"
        ) from error
    for batch in itertools.batched(entries, PATHS_PER_STRIP):
        _strip_acls(root, batch, run)


def _every_entry(root: Path) -> list[str]:
    """`root` first, then every entry under it: a symlink is named, never followed."""

    def fail(error: OSError) -> None:
        raise error

    entries = [str(root)]
    for folder, folders, files in os.walk(root, onerror=fail):
        entries.extend(os.path.join(folder, name) for name in (*folders, *files))
    return entries


def _strip_acls(root: Path, paths: tuple[str, ...], run: RunBounded) -> None:
    """Strip every ACL entry from each of `paths`, each a symlink itself, never its target."""
    tool = _STRIP[0]
    try:
        stripped = run([*_STRIP, *paths], timeout=STRIP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise _not_removed(
            root, f"{tool} hit its {STRIP_TIMEOUT_SECONDS:g} s timeout"
        ) from error
    except OSError as error:
        raise _not_removed(
            root, f"{tool} could not run: {_first_line(error)}"
        ) from error
    if stripped.returncode != 0:
        said = _first_line(stripped.stderr) or "nothing on stderr"
        raise _not_removed(root, f"{tool} exited {stripped.returncode}: {said}")


def _first_line(error: object) -> str:
    """The first line of an error's text: what a one-line message can carry of it."""
    return (str(error).splitlines() or [""])[0]


def _not_made(root: Path, reason: str) -> GeckoHomeError:
    """The error a home that was refused before any of it was made is reported with.

    The wording is the one `print_pass` has always reported its scratch folder with, so a
    caller can re-raise the message as its own error and change none of its messages.
    """
    return GeckoHomeError(f"the scratch folder {root} was not made: {reason}")


def _not_removed(root: Path, reason: str) -> GeckoHomeError:
    """The error a home that could not be removed is reported with, naming its root."""
    return GeckoHomeError(f"the scratch folder {root} was not removed: {reason}")
