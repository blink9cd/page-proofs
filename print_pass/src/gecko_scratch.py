"""The run's scratch folder: the folders Firefox would find for itself, redirected under one root.

`make_scratch` names and makes the folders geckodriver's environment points Firefox at (a home
for macOS's frameworks, the application-data folders, the temporary folder, and the root
geckodriver makes each session's profile in), so that what Firefox writes to each of those
lands here rather than in the reader's own, and `remove_scratch` removes it all once the run
is done. One folder is not among them: Firefox's crash helper is handed one in the system's
per-user temporary folder, which `TMPDIR` does not redirect (`gecko_command` says more).
Both are kept apart from geckodriver's process: a scratch is plain folders, which a test can
make and read without starting a browser.

The redirected home itself, its making, and its removal are the shared `gecko_home`'s, one
copy for every Gecko launch (`gecko_home.md` covers macOS's locked home folders and the ACL
strip). This module adds only
what is print_pass's own, the profiles folder and geckodriver's log under the same root, and
reports each refusal of `gecko_home`'s as an `EngineError` with the same message.

Entry point assumptions: the standard library, `gecko_home`, the folder beside this tool's
own, found by the sibling insert below, and this folder's `print_record`.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# The shared Firefox home: a folder beside this tool's own, named rather than searched for,
# so a same-named folder above the clone is never imported in its place, and put near the
# front of the path, ahead of every installed distribution, so none of the same name can
# shadow it.
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "gecko_home"))

import gecko_home
from gecko_home import GeckoHome, GeckoHomeError

# Handed on, so `gecko_command` imports it through this module, whose search above has run.
from gecko_home import gecko_home_env as gecko_home_env
from print_record import EngineError

#: The log geckodriver writes into the scratch, with Firefox's console in it.
_LOG_NAME: Final = "geckodriver.log"


@dataclass(frozen=True)
class Scratch:
    """The run's scratch folder, and each folder in it that Firefox is redirected into."""

    root: Path  # TMPDIR, and the parent of every other entry
    home: Path  # CFFIXED_USER_HOME: the home macOS's frameworks resolve
    app_data: Path  # MOZ_APP_DATA: Profiles, pending pings and crash reports
    local_app_data: Path  # MOZ_LOCAL_APP_DATA: its local, cache-side counterpart
    profiles: Path  # --profile-root: where geckodriver makes each session's profile
    log: Path  # geckodriver's output, with Firefox's console in it

    @property
    def gecko_home(self) -> GeckoHome:
        """The redirected home this scratch holds, as `gecko_home` names its folders."""
        return GeckoHome(
            root=self.root,
            home=self.home,
            app_data=self.app_data,
            local_app_data=self.local_app_data,
        )


def make_scratch(root: Path) -> Scratch:
    """Make the home `gecko_home` makes under `root`, then the profiles folder; not the log.

    `root` is checked by `make_gecko_home` before anything is made: it must be absolute and,
    if it is there already, a folder that is not a symlink. Making one that exists already
    changes nothing. The caller passes a fresh folder, for example one from
    `tempfile.mkdtemp()`: `remove_scratch` removes the whole tree at `root`.

    Raises:
        EngineError: `make_gecko_home` refused `root`, and nothing was made; the one-line
            message is its own, naming `root`.
    """
    try:
        made = gecko_home.make_gecko_home(root)
    except GeckoHomeError as error:
        raise EngineError(str(error)) from error
    scratch = Scratch(
        root=made.root,
        home=made.home,
        app_data=made.app_data,
        local_app_data=made.local_app_data,
        profiles=root / "profiles",
        log=root / _LOG_NAME,
    )
    scratch.profiles.mkdir(exist_ok=True)
    return scratch


def remove_scratch(root: Path) -> None:
    """Remove the scratch at `root` through `remove_gecko_home`, every ACL in it stripped first.

    Its precondition is `remove_gecko_home`'s: nothing writes into the scratch from the stop on.

    Raises:
        EngineError: `remove_gecko_home` refused `root`, or its strip or removal failed; the
            one-line message is its own, naming `root`.
    """
    try:
        gecko_home.remove_gecko_home(root)
    except GeckoHomeError as error:
        raise EngineError(str(error)) from error
