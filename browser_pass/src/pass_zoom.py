"""The zoom axis: a desktop window as a visitor sees it at a browser zoom level.

Zooming a desktop browser to a level L does two things to a page. Its layout gets fewer CSS
pixels, because the window's width and height are divided by L/100; and each CSS pixel is drawn
on more device pixels, because the pixel density is multiplied by L/100. So a zoomed rendering
is exactly that: a context whose viewport is the base viewport divided, and whose
`device_scale_factor` is the factor. A 1280x800 window at 200% is 640x400 at density 2, at 150%
it is 853x533 at density 1.5, and at 400% it is 320x200 at density 4. A narrowed viewport alone
would show the layout and miss the drawing; the CSS `zoom` property is another feature, which
changes what the page itself computes.

Every other rendering is a plain viewport at density 1, and that stays the rule: zoom is the
one deliberate exception to it. A level renders only from a viewport the targets file marks
`zoom_base`, a fixed window, since a phone has no zoom of this kind. The plain level, 100, is
every viewport as it always was.

Whole-number factors keep every CSS pixel on whole device pixels, so 200% and 400% never
exercise fractional-pixel drawing: a 1px line is exactly 2 or 4 device pixels. 150% is the
level that does, a 1px line being one and a half, which is why it is worth its own renderings.

Nothing here is trusted because it was asked for. Before a zoomed rendering is measured, its
page reads its own width, height, and density back (`zoom_faults`), and a disagreement is an
instrument fault: an engine that ignored the density would otherwise pass as a zoom it never
rendered. The late-script load opens a context of its own, so its page is asked again.

Entry point assumptions: the standard library only, and nothing of this tool's imported when it
runs, so `pass_targets` can build on it; the page is anything with Playwright's `evaluate`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Protocol, TypeGuard

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_targets import Rendering, Viewport

#: The level of a rendering nobody zoomed: every viewport as written, at density 1.
PLAIN_ZOOM = 100

#: The highest level a desktop browser's own zoom reaches.
MAX_ZOOM = 500

#: How far the density a page reads back may sit from the one asked for and still be it: room
#: for a float's rounding, and far less than the step between any two whole-percent levels.
DENSITY_TOLERANCE = 0.001

#: What a zoomed rendering's page is asked about itself, before anything is measured.
_READ_BACK = "() => [window.innerWidth, window.innerHeight, window.devicePixelRatio]"

#: How many values `_READ_BACK` answers with.
_READ_BACK_VALUES = 3


class ReadsBack(Protocol):
    """The part of Playwright's page the read-back calls: a seam the tests replace."""

    def evaluate(self, expression: str) -> object:
        """Evaluate `expression` in the page and return its value."""


def zoomed_size(width: int, height: int, level: int) -> tuple[int, int]:
    """A `width` by `height` viewport as `level` percent of zoom leaves it, in whole CSS pixels.

    Each side is divided by the factor and rounded to the nearest pixel, a half going up:
    whole-number arithmetic, so no float's rounding or `round`'s ties-to-even decides a size.
    """
    return _divided(width, level), _divided(height, level)


def _divided(pixels: int, level: int) -> int:
    """`pixels * 100 / level`, to the nearest whole pixel, a half rounding up."""
    return (2 * pixels * PLAIN_ZOOM + level) // (2 * level)


def scale_factor(level: int) -> float:
    """The pixel density `level` asks of a context: 1.5 for 150, and a whole 1 for the plain one.

    The plain level's is the integer it always was, so a plain context's options do not change.
    """
    return 1 if level == PLAIN_ZOOM else level / PLAIN_ZOOM


def zoom_suffix(level: int) -> str:
    """What a rendering's name carries after its size: ` @150%`, and nothing at the plain level.

    The level tells a zoomed rendering from a plain one of the same pixel size, and a plain
    rendering's name stays exactly what it was.
    """
    return "" if level == PLAIN_ZOOM else f" @{level}%"


def zoom_sizes(
    viewports: Iterable[Viewport],
    levels: Sequence[int],
    plain: Iterable[tuple[int, int]],
) -> list[tuple[int, int, int]]:
    """Every (width, height, level) to render, level by level in the order given, each once.

    The plain level renders the `plain` sizes, which the caller has already filtered by
    orientation; any other renders each `zoom_base` viewport at its zoomed size, and no other.
    """
    bases = [viewport for viewport in viewports if viewport.zoom_base]
    plain_sizes = list(plain)
    sizes: dict[tuple[int, int, int], None] = {}
    for level in levels:
        if level == PLAIN_ZOOM:
            sizes.update(dict.fromkeys((*size, level) for size in plain_sizes))
            continue
        for base in bases:
            sizes[(*zoomed_size(base.width, base.height, level), level)] = None
    return list(sizes)


def unzoomable(viewports: Iterable[Viewport], levels: Sequence[int]) -> str | None:
    """Why `levels` cannot all run from `viewports`, or None when they can.

    A level above the plain one renders only from a `zoom_base` viewport, so with none it would
    render nothing at all: refused, saying so, never a pass that silently measured no zoom. And
    a base so small that a level divides a side of it to no pixels is no viewport an engine can
    open: refused as well, naming the level and the base.
    """
    zoomed = [level for level in levels if level != PLAIN_ZOOM]
    bases = [viewport for viewport in viewports if viewport.zoom_base]
    if not zoomed:
        return None
    if not bases:
        return (
            f"--zoom {' '.join(map(str, zoomed))} has no viewport to zoom: mark the desktop "
            "window's [[viewport]] table in the targets file with zoom_base = true"
        )
    for level in zoomed:
        for base in bases:
            refusal = _no_pixels(base, level)
            if refusal is not None:
                return refusal
    return None


def _no_pixels(base: Viewport, level: int) -> str | None:
    """Why `base` cannot render at `level`, when the level leaves a side of it no pixels."""
    width, height = zoomed_size(base.width, base.height, level)
    if width > 0 and height > 0:
        return None
    return (
        f"--zoom {level} leaves the {base.width}x{base.height} zoom_base viewport "
        f"{width}x{height}: a viewport needs a whole pixel each way"
    )


def levels_run(renderings: Iterable[Rendering]) -> tuple[int, ...]:
    """The zoom levels `renderings` were rendered at, each once, in the order they first ran."""
    return tuple(dict.fromkeys(rendering.zoom for rendering in renderings))


def zoom_lines(levels: Sequence[int]) -> list[str]:
    """The report's facts line stating the zoom levels run, or none for a plain run.

    A run at the plain level alone zoomed nothing, and its report reads as it always did.
    """
    if all(level == PLAIN_ZOOM for level in levels):
        return []
    return [f"- Zoom levels: {', '.join(f'{level}%' for level in levels)}"]


def zoom_faults(page: ReadsBack, rendering: Rendering) -> list[str]:
    """Each way a zoomed `rendering`'s page disagrees with the size and density asked for.

    The page is asked through the driver's own evaluation, which an engine runs with the page's
    scripts off as well. A plain rendering is not asked: it is no zoom, and none is claimed.
    """
    if rendering.zoom == PLAIN_ZOOM:
        return []
    read = page.evaluate(_READ_BACK)
    density = scale_factor(rendering.zoom)
    where = f"zoom {rendering.zoom}%"
    if not _is_read_back(read):
        return [
            f"{where}: the page's read-back is {read!r}, "
            "not a width, a height, and a density"
        ]
    width, height, shown = read
    took = (width, height) == (rendering.width, rendering.height)
    if took and abs(shown - density) <= DENSITY_TOLERANCE:
        return []
    return [
        f"{where}: the page reads {width:g}x{height:g} at density {shown:g}, "
        f"asked for {rendering.width}x{rendering.height} at density {density:g}"
    ]


def _is_read_back(read: object) -> TypeGuard[list[float]]:
    """Whether `read` is the three numbers `_READ_BACK` answers with; a bool is no number."""
    return (
        isinstance(read, list)
        and len(read) == _READ_BACK_VALUES
        and all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in read
        )
    )
