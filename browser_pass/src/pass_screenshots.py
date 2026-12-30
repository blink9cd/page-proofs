"""Screenshots: a picture of each rendering whose page load was measured, for the eye alone.

The detectors read layout. Whether text vanished into its background in a forced palette, or
an edge went soft at a fractional zoom, is paint, and paint is judged by eye. So a run asked
to (`--screenshots`) keeps a full-page PNG of each rendering whose page load it measured,
taken through the engine's own screenshot in the rendering's own context: its viewport, color
scheme, forced colors, pixel density, and state. A zoomed rendering's picture is therefore in
device pixels, twice as wide at 200% as the window it lays out. A page past
one tile either way (the longest whole-device-pixel length within
`pass_tiles.TILE_DEVICE_PIXELS`), its scroll size at its density as it reads them back, is
taken as consecutive tiles instead, one file each (`pass_tiles`). A density
read back that is not the one the rendering's context was opened with is refused, since a
page's script can set its own.

The picture is taken once everything measured has been read, and before any plant, so it can
neither perturb a measurement nor show a planted fault (`pass_engine.measure` holds the
order). A rendering refused before that point has none, since a picture of a state nobody
asked for would mislead; the late-script load takes none, being the same page in a second
context. A picture that cannot be taken or written is an instrument fault for its rendering
(`ScreenshotFault`), never a silent gap. Each picture is written under a temporary name in its
own folder and moved into place in one step, so no reader ever sees half of one, and a write
that fails leaves nothing behind.

The folder is written as the run goes, and the report only once every rendering is done, so a
run that dies part way through can leave a `screenshots/` folder with no report beside it.

**The file name** is the rendering's name made safe: its fields joined by a double underscore,
the five every rendering has first (engine, page, size, mode, scripting) and then the ones a
rendering may add, each marked for what it is (`z150`, `forced-colors`, `state-opened`). So a
plain rendering and its forced-colors twin sort side by side. A lowercase letter, a digit, a
dot, and a hyphen are written as themselves, and every other character as its UTF-8 bytes in
hex behind an underscore, the way a URL writes them behind a percent sign: `/index.html#top`
is `_2findex.html_23top`. That leaves no slash, colon, percent sign, or space, nothing a shell
needs quoted, and no uppercase letter, since Windows and macOS fold case; and it reads back as
exactly one rendering, since no field can hold the separator. A tiled picture's first file
has that name, and each one after it a field more, its number from 2, three digits at least so
they sort in order (`tile-002`): a field no rendering's name ends with. A name longer than
`MAX_NAME_LENGTH` is cut and closed with a digest of the whole of it, a close no whole name has.

The pictures are never read back by the tool. They show the served pages, and live only in the
run's own folder.

Entry point assumptions: the standard library alone to import, so the report and the CLI load
it where Playwright is not installed; `take` imports Playwright when it is called, for its
error type. The page is anything with Playwright's `screenshot` and `evaluate`, and the folder
is one the caller may create.
"""

from __future__ import annotations

import hashlib
import math
import os
import string
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from pass_checks import first_line
from pass_forced_colors import ACTIVE
from pass_hand_off import FOLLOWED_HAND_OFFS
from pass_tiles import TILE_DEVICE_PIXELS, Clip, Tile, page_tiles
from pass_zoom import DENSITY_TOLERANCE, PLAIN_ZOOM, scale_factor

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_targets import Rendering

#: The folder, inside a run's own folder, its pictures are written to.
SCREENSHOTS_DIR_NAME = "screenshots"

#: What every picture's file name ends with.
_SUFFIX = ".png"

#: What a picture's temporary file name ends with, while it is written.
_PART_SUFFIX = ".part"

#: What joins a name's fields, and what opens an escaped byte inside one. A field never holds
#: two underscores together, since an escape is an underscore and two hex digits.
_SEPARATOR = "__"
_ESCAPE = "_"

#: The characters a field holds as themselves: safe unquoted in a shell, legal on every file
#: system the tool runs on, and lowercase, so two names never differ by case alone.
_LITERAL = frozenset(string.ascii_lowercase + string.digits + ".-")

#: The longest file name written. The file systems allow 255 bytes; this leaves a Windows path,
#: 260 characters with its folders, most of its room.
MAX_NAME_LENGTH = 200

#: What closes a name that was cut: a mark no whole name ends a field with, then this many
#: hex digits of the SHA-256 of the name it would have been.
_CUT_MARK = "_x"
_DIGEST_LENGTH = 16

#: What opens a tiled picture's later file's own field, and how many digits its number has
#: at least.
_TILE_FIELD = "tile-"
_TILE_DIGITS = 3

#: What a page is asked for its size: its scroll width and height, in CSS pixels, and its
#: density, which a picture of the whole of it is painted from.
PAGE_SIZE = """() => [
  document.documentElement.scrollWidth,
  document.documentElement.scrollHeight,
  window.devicePixelRatio,
]"""

#: The fields a page's size is read as.
_SIZE_FIELDS = ("width", "height", "density")

#: What every fault from taking a picture opens with.
_UNTAKEN = "the screenshot could not be taken"


class ScreenshotFault(Exception):
    """A rendering's picture could not be taken or written; the text is its instrument fault."""


class TakesPicture(Protocol):
    """The part of Playwright's page a picture is asked of: a seam the tests replace."""

    def screenshot(
        self, *, timeout: float, full_page: bool, clip: Clip | None = None
    ) -> bytes:
        """The page as a PNG, the whole of it with `full_page` or its `clip`, in `timeout` ms."""

    def evaluate(self, expression: str) -> object:
        """Evaluate `expression` in the page and return its value."""


def encoded(text: str) -> str:
    """`text` as one field of a file name: each unsafe character as its UTF-8 bytes in hex.

    A lone surrogate, which has no UTF-8 of its own, is written as the bytes it would have, so
    any text at all makes a name.
    """
    return "".join(
        character
        if character in _LITERAL
        else "".join(
            f"{_ESCAPE}{byte:02x}"
            for byte in character.encode("utf-8", errors="surrogatepass")
        )
        for character in text
    )


# fuzz-target
def screenshot_name(rendering: Rendering) -> str:
    """The file name of `rendering`'s picture: one rendering's alone, on any file system.

    See the module docstring for the scheme. The fields every rendering has come first, so a
    name is read back by position, and each optional field says what it is.
    """
    return tile_name(rendering, 0)


def tile_name(rendering: Rendering, index: int) -> str:
    """The file name of the tile at `index` of `rendering`'s picture, from 0.

    The first is the picture's own name, whether or not it was tiled; each later one closes
    with its number, from 2.
    """
    fields = _fields(rendering)
    if index:
        fields.append(f"{_TILE_FIELD}{index + 1:0{_TILE_DIGITS}d}")
    return _fitted(_SEPARATOR.join(fields)) + _SUFFIX


def _fields(rendering: Rendering) -> list[str]:
    """`rendering`'s fields, each made safe, in the order its picture's name holds them."""
    fields = [
        encoded(rendering.engine),
        encoded(rendering.page),
        f"{rendering.width}x{rendering.height}",
        encoded(rendering.mode),
        f"scripts-{encoded(rendering.scripts)}",
    ]
    if rendering.zoom != PLAIN_ZOOM:
        fields.append(f"z{rendering.zoom}")
    if rendering.forced_colors == ACTIVE:
        fields.append("forced-colors")
    if rendering.state is not None:
        fields.append(f"state-{encoded(rendering.state)}")
    return fields


def _fitted(stem: str) -> str:
    """`stem` whole when its name fits `MAX_NAME_LENGTH`, else cut and closed with a digest.

    The digest is of the whole stem, so two long names with the same beginning still differ.
    """
    room = MAX_NAME_LENGTH - len(_SUFFIX)
    if len(stem) <= room:
        return stem
    digest = hashlib.sha256(stem.encode("ascii")).hexdigest()[:_DIGEST_LENGTH]
    return stem[: room - len(_CUT_MARK) - _DIGEST_LENGTH] + _CUT_MARK + digest


def folder_in(run_dir: Path, *, wanted: bool) -> Path | None:
    """The folder a run writing into `run_dir` keeps its pictures in, or None when it takes none."""
    return run_dir / SCREENSHOTS_DIR_NAME if wanted else None


def picture_bound(folder: Path | None, timeout: float) -> float:
    """What a picture adds to a rendering's bound, or nothing without a `folder`.

    One step's `timeout`, which its tiles share, in each page the rendering is measured in: a
    page that hands the browser on is pictured again where it lands.
    """
    return timeout * (FOLLOWED_HAND_OFFS + 1) if folder is not None else 0.0


def screenshot_lines(*, taken: bool, tiled: int = 0) -> list[str]:
    """The report's facts line saying where the pictures are, or none for a run that took none.

    `tiled` is how many renderings' pictures were taken in tiles, which the line counts.
    """
    if not taken:
        return []
    line = (
        "- Screenshots: one full-page picture of each rendering whose page load was "
        f"measured, in `{SCREENSHOTS_DIR_NAME}/` beside this report"
    )
    if tiled:
        line += (
            f"; {tiled} of them, each past one tile of at most {TILE_DEVICE_PIXELS} device "
            "pixels a side, in tiles"
        )
    return [line]


def take(
    page: TakesPicture,
    rendering: Rendering,
    folder: Path | None,
    *,
    timeout: float,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[str, ...]:
    """Take `rendering`'s picture of `page` into `folder`; return its files' paths, if any.

    One path for a page that fits one picture, one per tile, in order, for one that does not;
    none without a `folder`, when the run takes no pictures and the page is asked for nothing.
    Each is relative to the run folder holding `folder`, with a forward slash on every
    platform, as `report.json` records it. The engine's calls share `timeout`, in seconds, read
    on `clock`.

    Raises:
        ScreenshotFault: the page's size could not be read, the engine could not take a
            picture or ran out of `timeout`, or one could not be written. No file of it is
            left.
    """
    if folder is None:
        return ()
    # Deferred: the report and the CLI read this module's names and lines, and both must load
    # where Playwright is not installed. Only taking a picture needs it.
    from playwright.sync_api import Error as PlaywrightError  # noqa: PLC0415 - see the comment above

    try:
        size = page.evaluate(PAGE_SIZE)
    except PlaywrightError as error:
        raise ScreenshotFault(_unread(first_line(error))) from error
    tiles = page_tiles(*_page_size(size, scale_factor(rendering.zoom)))
    try:
        pictures = _pictures(page, tiles, timeout=timeout, clock=clock)
    except PlaywrightError as error:
        raise ScreenshotFault(f"{_UNTAKEN}: {first_line(error)}") from error
    names = [tile_name(rendering, index) for index in range(len(pictures))]
    try:
        _write_all(folder, names, pictures)
    except OSError as error:
        # The reason alone: the error's own text names a path on this machine.
        reason = error.strerror or type(error).__name__
        raise ScreenshotFault(
            f"the screenshot could not be written: {reason}"
        ) from error
    return tuple(f"{folder.name}/{name}" for name in names)


def discard_pictures(folder: Path | None, pictures: tuple[str, ...]) -> None:
    """Remove `pictures`, paths as `take` returned them, from the run folder holding `folder`.

    A picture of a page the browser was handed on from after it was taken shows no page a
    visitor lands on; the page is pictured again where it lands, and a tile of the first that
    the second has no tile for would otherwise be left beside it.
    """
    if folder is None:
        return
    for picture in pictures:
        (folder.parent / picture).unlink(missing_ok=True)


def _unread(reason: str) -> str:
    """The fault for a page whose size could not be read, for `reason`."""
    return f"{_UNTAKEN}: the page's size could not be read: {reason}"


def _page_size(raw: object, asked: float) -> tuple[int, int, float]:
    """The page's scroll width and height, in CSS pixels, and its density, from `raw`.

    `asked` is the density the rendering's context was opened with (`pass_zoom.scale_factor`).
    A page's script can set its own `devicePixelRatio`, so the one read is trusted only when
    it is that one: a tiny one would cut no tile at all, and a huge one millions.

    Raises:
        ScreenshotFault: `raw` is not two positive whole numbers and a positive finite one,
            or its density is not `asked`.
    """
    if isinstance(raw, list) and len(raw) == len(_SIZE_FIELDS):
        width, height, density = raw
        sides_whole = all(type(side) is int and side > 0 for side in (width, height))
        if sides_whole and type(density) in (int, float) and 0 < density < math.inf:
            if abs(density - asked) > DENSITY_TOLERANCE:
                raise ScreenshotFault(
                    f"{_UNTAKEN}: the page reads density {density:g}, "
                    f"its rendering asks for {asked:g}"
                )
            return width, height, float(density)
    raise ScreenshotFault(_unread(f"it read {raw!r}"))


def _pictures(
    page: TakesPicture,
    tiles: list[Tile],
    *,
    timeout: float,
    clock: Callable[[], float],
) -> list[bytes]:
    """The picture of each of `tiles` of `page`, all of them within `timeout` seconds.

    A page that is one tile is asked for the whole page, as an untiled picture always was. The
    tiles share the one `timeout`, each given what is left of it, so a rendering's bound
    covers its picture however many tiles it has (`picture_bound`).

    Raises:
        ScreenshotFault: the tiles ran out of `timeout` before the last was taken.
    """
    from pass_probe import MS_PER_SECOND  # noqa: PLC0415 - see `take`'s deferred imports

    if len(tiles) == 1:
        return [page.screenshot(full_page=True, timeout=timeout * MS_PER_SECOND)]
    deadline = clock() + timeout
    pictures: list[bytes] = []
    for tile in tiles:
        left = deadline - clock()
        if left <= 0:
            raise ScreenshotFault(
                f"{_UNTAKEN}: its {len(tiles)} tiles took longer than {timeout:g}s"
            )
        clip = tile.clip()
        pictures.append(
            page.screenshot(full_page=True, clip=clip, timeout=left * MS_PER_SECOND)
        )
    return pictures


def _write_all(folder: Path, names: list[str], pictures: list[bytes]) -> None:
    """Write each of `pictures` under its name in `names`: all of them, or none.

    Raises:
        OSError: one could not be written; those already written are removed first.
    """
    written: list[Path] = []
    try:
        for name, picture in zip(names, pictures, strict=True):
            _write_whole(folder, name, picture)
            written.append(folder / name)
    except OSError:
        for path in written:
            path.unlink(missing_ok=True)
        raise


def _write_whole(folder: Path, name: str, picture: bytes) -> None:
    """Write `picture` to `folder` / `name` in one step: whole, or not at all.

    The bytes go to a temporary file beside the picture, on the same file system, and are moved
    into place by `os.replace`, which no reader sees half done. Its name is the picture's own
    behind a dot, which no picture's name starts with, so it is never another picture. A
    failure removes it and raises.

    Raises:
        OSError: the folder, the temporary file, or the move failed.
    """
    folder.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=folder, prefix=f".{name}.", suffix=_PART_SUFFIX)
    try:
        try:
            stream = os.fdopen(handle, "wb")
        except BaseException:
            os.close(handle)
            raise
        with stream:
            stream.write(picture)
        os.replace(temp, folder / name)
    finally:
        Path(temp).unlink(missing_ok=True)
