"""The forced-colors axis: a page as an engine renders it with a forced color palette emulated.

In forced colors a browser replaces the colors a page asks for with a small palette the user
chose, as Windows contrast themes do, and `(forced-colors: active)` matches so a stylesheet can
adapt. This axis asks the engine for that through its own emulation, Playwright's
`forced_colors` context option, set to `active` or `none`. Never a stylesheet or a policy
standing in for it: either would leave the media query unmatched, and so render a page no
visitor in the mode ever sees.

It is an emulation, not a system contrast theme. The palette is the engine's own, and no real
theme's colors are tried.

`none` is every rendering as it always was, and it is what Playwright gives a context that
asks for nothing, so a `none` rendering's context is unchanged. An `active` rendering is named
and keyed for it.

Nothing here is trusted because it was asked for. In a run that renders forced colors at all,
the axis is in play, and every rendering's page is asked two things. Before it is measured,
whether `(forced-colors: active)` matches (`forced_colors_faults`): an `active` rendering
that reads `none` and a `none` rendering that reads `active` are equally an instrument fault.
And whether the palette was forced (`palette_faults`), since an engine can match the query
and force nothing: a transient element asks for one author color, and its computed color
must have been replaced under `active`, and must be exactly that color under `none`. The
element is in the page for one evaluation, which a page's own observer could see, so the
caller asks only once everything it measures has been read, and discards the rendering on a
fault. The late-script load opens a context of its own, so its page is asked both again. A
run that never names the axis claims nothing about it, and its pages are asked nothing more
than they were.

The guard reads the media query and one computed color, and the detectors read layout. None
of them sees paint: whether content is still visible in a forced palette is a person's to
judge from the rendering's picture.

Entry point assumptions: the standard library only, and nothing of this tool's imported when it
runs, so `pass_targets` can build on it; the page is anything with Playwright's `evaluate`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_targets import Rendering

#: The value of a rendering nobody forced the colors of, and the one that forces them.
NO_FORCED_COLORS = "none"
ACTIVE = "active"

#: The values a run can render with, in the order a run of both renders them.
FORCED_COLORS = (NO_FORCED_COLORS, ACTIVE)

#: What a page is asked about itself, before anything is measured.
_READ_BACK = '() => matchMedia("(forced-colors: active)").matches'

#: The color the palette probe's element asks for: one no palette holds, so a forced palette
#: always changes it. Never compared with a palette color, which is the engine's to choose.
AUTHORED_COLOR = "rgb(1, 2, 3)"

#: What a page is asked once it is measured: the color a transient element computes to. Each
#: declaration is the element's own and important, so no rule of the page's outranks it, and
#: is set through the CSSOM, which a Content Security Policy does not govern. The element
#: takes no part in layout, shows nothing, and is removed whatever the read did.
_PALETTE_PROBE = f"""() => {{
  const span = document.createElement("span");
  const declare = (name, value) => span.style.setProperty(name, value, "important");
  declare("forced-color-adjust", "auto");
  declare("color", "{AUTHORED_COLOR}");
  declare("position", "fixed");
  declare("visibility", "hidden");
  document.documentElement.appendChild(span);
  try {{
    return getComputedStyle(span).color;
  }} finally {{
    span.remove();
  }}
}}"""


class ReadsBack(Protocol):
    """The part of Playwright's page the read-back calls: a seam the tests replace."""

    def evaluate(self, expression: str) -> object:
        """Evaluate `expression` in the page and return its value."""


def emulation(value: str) -> Literal["active", "none"]:
    """`value` as the browser context's `forced_colors` option takes it.

    Raises:
        ValueError: `value` is neither of `FORCED_COLORS`.
    """
    if value == ACTIVE:
        return "active"
    if value == NO_FORCED_COLORS:
        return "none"
    raise ValueError(f"{value!r} is not one of {', '.join(FORCED_COLORS)}")


def forced_colors_suffix(value: str) -> str:
    """What a rendering's name carries after its mode: ` forced-colors`, or nothing for `none`.

    So a `none` rendering's name stays exactly what it was.
    """
    return " forced-colors" if value == ACTIVE else ""


def in_play(renderings: Iterable[Rendering]) -> bool:
    """Whether a run of `renderings` renders forced colors anywhere, so claims the axis."""
    return any(rendering.forced_colors == ACTIVE for rendering in renderings)


def values_run(renderings: Iterable[Rendering]) -> tuple[str, ...]:
    """The values `renderings` were rendered with, each once, in the order they first ran."""
    return tuple(dict.fromkeys(rendering.forced_colors for rendering in renderings))


def forced_colors_lines(values: Sequence[str]) -> list[str]:
    """The report's facts line stating the values run, or none for a run without `active`.

    A run of `none` alone forced nothing, and its report reads as it always did.
    """
    if ACTIVE not in values:
        return []
    return [f"- Forced colors: {', '.join(values)}"]


def forced_colors_faults(
    page: ReadsBack, rendering: Rendering, *, in_play: bool
) -> list[str]:
    """Each way `rendering`'s page disagrees with the forced-colors value asked for.

    `in_play` says the run renders forced colors somewhere, so a `none` rendering is asked as
    well; an `active` one is asked whatever the run. The page is asked through the driver's
    own evaluation, which an engine runs with the page's scripts off as well.
    """
    asked = rendering.forced_colors
    if not in_play and asked != ACTIVE:
        return []
    read = page.evaluate(_READ_BACK)
    if not isinstance(read, bool):
        return [f"forced-colors: the page's read-back is {read!r}, not true or false"]
    shown = ACTIVE if read else NO_FORCED_COLORS
    if shown == asked:
        return []
    return [f"forced-colors reads {shown}, asked for {asked}"]


def palette_faults(
    page: ReadsBack, rendering: Rendering, *, in_play: bool
) -> list[str]:
    """Each way `rendering`'s page shows a palette other than the one its value asks for.

    The second half of the guard, for a page `forced_colors_faults` has passed: its media
    query agrees with the value asked for, and this asks whether an author color does. Under
    `active` the probe's color must have been replaced, by any color at all; under `none`,
    in a run where the axis is `in_play`, it must be exactly the one asked for. The probe's
    element is in the page for this one evaluation, so the caller asks once its readings are
    taken, and before it plants anything.
    """
    asked = rendering.forced_colors
    if not in_play and asked != ACTIVE:
        return []
    read = page.evaluate(_PALETTE_PROBE)
    if not isinstance(read, str):
        return [f"forced-colors: the page's color read-back is {read!r}, not a color"]
    replaced = read != AUTHORED_COLOR
    if asked == ACTIVE:
        if replaced:
            return []
        return ["forced-colors: the query matches but an author color was not replaced"]
    if not replaced:
        return []
    return [
        "forced-colors: the query does not match but an author color reads "
        f"{read}, not {AUTHORED_COLOR}"
    ]
