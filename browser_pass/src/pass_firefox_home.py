"""Firefox's home in a run's scratch folder: its environment, and its removal once it closes.

Firefox finds its home, its per-user data folders and its temporary folder for itself at
startup, even when handed a throwaway profile, and on macOS those are the machine user's real
ones: the profile store, and a staged Firefox update a launch once found there and started the
updater for. So every Firefox launch gets all four redirected into one folder in the run's
scratch folder, through the shared `gecko_home`, which also drops Firefox's own switches,
NSPR's logging and the TLS key log from what the launch inherits.

macOS locks folders it makes in a redirected home against a plain recursive removal, so the
home is removed with `remove_firefox_home`, once Firefox has closed and before the scratch
folder itself is removed. `firefox_home_removed` does that around a whole run, and never lets
a failed removal hide the error the run already had, or quietly keep a home behind.

Entry point assumptions: the standard library, and `gecko_home`, the folder beside this tool's
own that the insert below names; it builds each Firefox launch's environment.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final

# The Firefox home every Gecko launch is redirected into, a folder beside this tool's own, named
# rather than searched for, so a same-named folder above the clone is never imported in its
# place. It goes second, just after the tool's own src/ that every importer puts first, and so
# ahead of every installed distribution: none of the same name can shadow it.
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "gecko_home"))

from gecko_home import (
    GeckoHomeError,
    gecko_home_env,
    make_gecko_home,
    remove_gecko_home,
)

#: The folder, in the run's scratch folder, that Firefox's home is redirected into.
FIREFOX_HOME: Final = "firefox-home"

#: What either function raises, named here so a caller needs no import of its own for it.
FirefoxHomeError: Final = GeckoHomeError


def firefox_env(env: Mapping[str, str], scratch: Path) -> dict[str, str]:
    """`env` with Firefox's home redirected into `scratch`, the home made first.

    Made before the launch, since Firefox reads it at startup; making it again for another
    launch into the same `scratch` changes nothing.

    Raises:
        GeckoHomeError: the home could not be made; the message names its folder.
    """
    return gecko_home_env(env, make_gecko_home(scratch / FIREFOX_HOME))


def remove_firefox_home(scratch: Path) -> None:
    """Remove the Firefox home a launch made in `scratch`, if one did, and nothing else in it.

    Raises:
        GeckoHomeError: the home is there but could not be removed; the message names it.
    """
    root = scratch / FIREFOX_HOME
    if os.path.lexists(root):
        remove_gecko_home(root)


@contextmanager
def firefox_home_removed(
    scratch: Path, refusal: Callable[[str], Exception]
) -> Iterator[None]:
    """Remove Firefox's home in `scratch` once the block ends, however it ends.

    An error already leaving the block is the one raised: a failed removal is added to it as
    a note, so the cause is never masked. A block that finished but leaves the home behind is
    refused with `refusal`, given one line naming the home.
    """
    try:
        yield
    except BaseException as in_flight:
        try:
            remove_firefox_home(scratch)
        except GeckoHomeError as error:
            in_flight.add_note(f"firefox's home could not be removed: {error}")
        raise
    try:
        remove_firefox_home(scratch)
    except GeckoHomeError as error:
        raise refusal(f"cannot remove firefox's home: {error}") from error
