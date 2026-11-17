"""The matrix: every rendering a run's targets and axes expand to, in the order they run.

A targets file names pages, viewports, and states (`pass_targets`); a run names its axes: the
engines, the orientations a rotating viewport takes, the color schemes, scripting on and off,
the zoom levels (`pass_zoom`), and forced colors (`pass_forced_colors`). This module
multiplies them out. The engine is outermost,
so one browser launch serves a contiguous run of renderings, and a size reached twice, a phone
on its side that another viewport already names, renders once.

Entry point assumptions: pure functions over a parsed `Targets`; nothing here touches a
browser, the network, or a file.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from pass_forced_colors import NO_FORCED_COLORS
from pass_targets import STATE_SCRIPTS, Rendering, Targets, Viewport
from pass_zoom import PLAIN_ZOOM, zoom_sizes


def viewport_sizes(
    viewports: Iterable[Viewport], orientations: Sequence[str]
) -> list[tuple[int, int]]:
    """Every (width, height) to render, in file order; each size once however it was reached.

    `orientations` filters rotating viewports only: a fixed viewport always runs as written.
    """
    sizes: dict[tuple[int, int], None] = {}
    for viewport in viewports:
        if not viewport.rotates:
            sizes[(viewport.width, viewport.height)] = None
            continue
        short, long = sorted((viewport.width, viewport.height))
        shapes = {"portrait": (short, long), "landscape": (long, short)}
        for orientation in orientations:
            sizes[shapes[orientation]] = None
    return list(sizes)


def expand_matrix(
    targets: Targets,
    *,
    engines: Sequence[str],
    orientations: Sequence[str],
    modes: Sequence[str],
    scripts: Sequence[str],
    zoom: Sequence[int] = (PLAIN_ZOOM,),
    forced_colors: Sequence[str] = (NO_FORCED_COLORS,),
) -> list[Rendering]:
    """Every rendering, engine outermost, so one browser launch serves a contiguous run.

    Within an engine the pages come first, then the states, each at every size and mode. A
    state renders with `STATE_SCRIPTS` only, so a run whose `scripts` leaves that out renders
    none of them. Each `zoom` level adds its sizes after the last one's: the plain level every
    viewport, any other the `zoom_base` viewports zoomed (`pass_zoom.zoom_sizes`). Every
    `forced_colors` value runs in each mode, before the next mode, as a rendering's name reads,
    and a value listed twice runs once. A page `reduced_motion` lists asks for less motion in
    each of its renderings, a state's of that page included.
    """
    plain = viewport_sizes(targets.viewports, orientations)
    sizes = zoom_sizes(targets.viewports, zoom, plain)
    state_scripts = [STATE_SCRIPTS] if STATE_SCRIPTS in scripts else []
    readings: list[tuple[str, str | None, Sequence[str]]] = [
        *((page, None, scripts) for page in targets.pages),
        *((state.page, state.name, state_scripts) for state in targets.states),
    ]
    reduced = frozenset(targets.reduced_motion)
    return [
        Rendering(
            engine,
            page,
            width,
            height,
            mode,
            script,
            state,
            level,
            forced,
            reduced_motion=page in reduced,
        )
        for engine in engines
        for page, state, scripting in readings
        for width, height, level in sizes
        for mode in modes
        for forced in dict.fromkeys(forced_colors)
        for script in scripting
    ]
