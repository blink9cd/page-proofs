"""Tiles: where a picture too big for one file is cut, in the CSS pixels a clip is asked in.

An engine refuses a picture past a limit of its own: the pinned Firefox refuses any side past
32,767 device pixels, and a long page at 400% is past that. So a page past one tile either
way is taken as consecutive clips, the same way in every engine, a tile being at most
`TILE_DEVICE_PIXELS` a side (below, why it can be less). Each pinned
engine took a 16,384-device-pixel clip whole, Firefox included, and the limit leaves Firefox's
own at twice that.

A clip is asked in CSS pixels, and an engine paints it in device pixels, the CSS ones times the
page's density. So every boundary between two tiles falls where a whole device pixel does,
and no row is painted twice or skipped: a tile is the longest whole number of CSS pixels whose
device length is whole and within the limit. Only the page's own far edge can fall inside a
device pixel, as it does in a picture of the whole page, and each engine rounds it as it rounds
that one (measured: Chromium and WebKit up, Firefox down).

Entry point assumptions: the standard library alone, so the report and the CLI load it where
Playwright is not installed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import TypedDict

#: The longest side, in device pixels, one picture file is given.
TILE_DEVICE_PIXELS = 16_384

#: The largest denominator a density is read to: a zoom level is a whole percentage.
_DENSITY_DENOMINATOR = 100


class Clip(TypedDict):
    """A tile as Playwright's `screenshot` takes it: its box, in CSS pixels."""

    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Tile:
    """One tile of a page: its top-left corner and its size, in CSS pixels."""

    x: int
    y: int
    width: int
    height: int

    def clip(self) -> Clip:
        """This tile as the clip a picture of it is asked for."""
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


def tile_length(density: float, limit: int = TILE_DEVICE_PIXELS) -> int:
    """The longest whole number of CSS pixels whose device length is whole and within `limit`.

    Raises:
        ValueError: `density` is no density a page can have.
    """
    if not math.isfinite(density) or density <= 0:
        raise ValueError(f"{density!r} is not a pixel density")
    ratio = Fraction(density).limit_denominator(_DENSITY_DENOMINATOR)
    # Positive, yet nearer nothing than a hundredth's half: no zoom level is so small.
    if ratio.numerator == 0:
        raise ValueError(f"{density!r} is not a pixel density")
    # A length is whole in device pixels when it is a multiple of the density's denominator.
    return max(1, limit // ratio.numerator) * ratio.denominator


def _spans(length: int, step: int) -> list[tuple[int, int]]:
    """`length` cut into consecutive spans of `step`, the last what is left: (start, length)."""
    return [(start, min(step, length - start)) for start in range(0, length, step)]


# fuzz-target
def page_tiles(width: int, height: int, density: float) -> list[Tile]:
    """The tiles of a page `width` by `height` CSS pixels at `density`, row by row.

    One tile, the whole page, when it fits within `TILE_DEVICE_PIXELS` both ways.

    Raises:
        ValueError: `density` is no density a page can have.
    """
    step = tile_length(density)
    return [
        Tile(x, y, wide, tall)
        for y, tall in _spans(height, step)
        for x, wide in _spans(width, step)
    ]
