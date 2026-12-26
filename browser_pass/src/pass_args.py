"""The CLI's axis options, and its value parsers: `--timeout`'s seconds and `--zoom`'s percent.

An axis is an option every listed value of which runs: the engines, a phone's orientations, the
color schemes, scripting, the zoom levels, and forced colors. `add_axis_options` declares them on the CLI's
parser, here beside the value parsers they take.

Each value parser takes one option value as text and returns the number, or refuses it with
argparse's own error, which the parser prints as a usage error and exits `2` on.

Entry point assumptions: the standard library, `pass_targets`' axis values, and `pass_zoom`'s
bounds; called by the CLI with this `src/` already on `sys.path`.
"""

from __future__ import annotations

import argparse
import math

from pass_bounds import max_base_timeout, rendering_bound
from pass_forced_colors import FORCED_COLORS, NO_FORCED_COLORS
from pass_targets import ENGINES, MODES, ORIENTATIONS, SCRIPTS
from pass_watchdog import check_bound
from pass_zoom import MAX_ZOOM, PLAIN_ZOOM


def add_axis_options(parser: argparse.ArgumentParser) -> None:
    """Declare every axis of the matrix on `parser`: each listed value of each one runs."""
    # Literal calls, one per axis, rather than a loop over a table: cli_doc_consistency reads each
    # option's name from its add_argument literal, and a name held in a tuple is invisible to it.
    parser.add_argument(
        "--engines",
        nargs="+",
        choices=ENGINES,
        default=list(ENGINES),
        help="Engines to render in; the first is the reference the others are compared with.",
    )
    parser.add_argument(
        "--orientations",
        nargs="+",
        choices=ORIENTATIONS,
        default=list(ORIENTATIONS),
        help="Orientations of a rotating (phone) viewport; a fixed viewport always runs.",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=MODES,
        default=list(MODES),
        help="Color schemes to render in.",
    )
    parser.add_argument(
        "--scripts",
        nargs="+",
        choices=SCRIPTS,
        default=list(SCRIPTS),
        help="Scripting on, and off through the engine's own switch.",
    )
    parser.add_argument(
        "--zoom",
        nargs="+",
        type=zoom_level,
        default=[PLAIN_ZOOM],
        metavar="PERCENT",
        help="Desktop zoom levels to render at. 100 is every viewport as written; any other "
        "renders the targets file's zoom_base viewport divided, at that pixel density.",
    )
    parser.add_argument(
        "--forced-colors",
        nargs="+",
        choices=FORCED_COLORS,
        default=[NO_FORCED_COLORS],
        help="Forced colors to render with, through the engine's own emulation: none is every "
        "rendering as it always was, and active emulates a forced palette, read back.",
    )


def positive_seconds(text: str) -> float:
    """Parse `--timeout`: positive finite seconds whose rendering bound fits the watchdog."""
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a number of seconds"
        ) from error
    try:
        check_bound(value)
        check_bound(rendering_bound(value))
    except ValueError as error:
        limit = math.floor(max_base_timeout())
        raise argparse.ArgumentTypeError(
            f"--timeout must be more than 0 seconds and at most {limit}"
        ) from error
    return value


def zoom_level(text: str) -> int:
    """Parse one `--zoom` level: a whole percent from the plain level to a browser's highest."""
    try:
        level = int(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole percent") from error
    if not PLAIN_ZOOM <= level <= MAX_ZOOM:
        raise argparse.ArgumentTypeError(
            f"--zoom takes a level from {PLAIN_ZOOM} to {MAX_ZOOM}, not {level}"
        )
    return level
