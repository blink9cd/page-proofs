"""Grouped suite: a picture too big for one file, taken as tiles (the cut, the names, the take).

An engine refuses a picture past its own limit (the pinned Firefox past 32,767 device pixels),
so a page past one tile (at most `pass_tiles.TILE_DEVICE_PIXELS`) is taken as consecutive clips.
These tests pin the cut (no gap, no overlap, every tile a whole number of device pixels and
none past the limit, at exact multiples, one pixel over, a page that fits, and a density of
1.5), the tiles' file names (the first named as an untiled picture is, the rest numbered, none
another rendering's or a cut name's), and the taking over a stand-in page: one picture for a
page that fits, one clip per tile for one that does not, and a size that cannot be read, or a
tile that cannot be taken or written, as a fault that leaves no file. The live boundary is
`test_pass_screenshots_live.py`'s.
"""

from __future__ import annotations

import re
import sys
from fractions import Fraction
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import _browser_pass_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import pass_screenshots  # noqa: E402 - the tool's private src/, via the insert above
import pass_tiles  # noqa: E402 - the tool's private src/, via the insert above
from pass_targets import Rendering  # noqa: E402 - the tool's private src/
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - after the insert

_LIMIT = pass_tiles.TILE_DEVICE_PIXELS
_PLAIN = Rendering("chromium", "/long.html", 1280, 800, "light", "on")
_ZOOMED = Rendering("firefox", "/long.html", 320, 200, "light", "on", zoom=400)

#: How a cut name closes: its mark, then the digest of the whole name it would have been.
_CUT_TAIL = re.compile(r"_x[0-9a-f]{16}\.png\Z")

#: How a later tile's whole name closes: its number, as a field of its own.
_TILE_TAIL = re.compile(r"__tile-[0-9]{3,}\.png\Z")

#: Every character a name may hold.
_SAFE_NAME = re.compile(r"[a-z0-9._-]+\.png")


def _rows(tiles: list[pass_tiles.Tile]) -> list[tuple[int, int]]:
    """Each distinct row of `tiles`, as its top and its height in CSS pixels."""
    return sorted({(tile.y, tile.height) for tile in tiles})


class CutTests(unittest.TestCase):
    """Where a page is cut: whole device pixels, no tile past the limit, no gap, no overlap."""

    def test_a_page_shorter_than_one_tile_is_one_tile(self) -> None:
        self.assertEqual(
            pass_tiles.page_tiles(1280, 3600, 1.0),
            [pass_tiles.Tile(0, 0, 1280, 3600)],
        )

    def test_a_page_exactly_one_tile_tall_is_one_tile(self) -> None:
        self.assertEqual(
            pass_tiles.page_tiles(320, _LIMIT // 4, 4.0),
            [pass_tiles.Tile(0, 0, 320, _LIMIT // 4)],
        )

    def test_a_page_of_exact_multiples_is_cut_into_full_tiles(self) -> None:
        self.assertEqual(
            pass_tiles.page_tiles(1280, 2 * _LIMIT, 1.0),
            [
                pass_tiles.Tile(0, 0, 1280, _LIMIT),
                pass_tiles.Tile(0, _LIMIT, 1280, _LIMIT),
            ],
        )

    def test_one_pixel_over_is_a_tile_one_pixel_tall(self) -> None:
        self.assertEqual(
            pass_tiles.page_tiles(1280, _LIMIT + 1, 1.0),
            [
                pass_tiles.Tile(0, 0, 1280, _LIMIT),
                pass_tiles.Tile(0, _LIMIT, 1280, 1),
            ],
        )

    def test_at_a_density_of_one_and_a_half_a_tile_is_whole_device_pixels(
        self,
    ) -> None:
        # 10,922 CSS pixels are 16,383 device pixels; 10,923 would be 16,384.5, past it.
        self.assertEqual(pass_tiles.tile_length(1.5), 10_922)
        self.assertEqual(
            pass_tiles.page_tiles(320, 12_001, 1.5),
            [
                pass_tiles.Tile(0, 0, 320, 10_922),
                pass_tiles.Tile(0, 10_922, 320, 1_079),
            ],
        )

    def test_a_page_past_one_tile_is_tiled_though_within_the_limit(self) -> None:
        # A tile is the longest whole-device-pixel length, 13,104 CSS pixels at 1.25: a page
        # one pixel taller is two tiles at 16,381.25 device pixels, under the limit itself.
        self.assertEqual(pass_tiles.tile_length(1.25), 13_104)
        self.assertEqual(len(pass_tiles.page_tiles(320, 13_105, 1.25)), 2)

    def test_a_page_too_wide_is_cut_into_columns_row_by_row(self) -> None:
        self.assertEqual(
            pass_tiles.page_tiles(5_000, 5_000, 4.0),
            [
                pass_tiles.Tile(0, 0, 4_096, 4_096),
                pass_tiles.Tile(4_096, 0, 904, 4_096),
                pass_tiles.Tile(0, 4_096, 4_096, 904),
                pass_tiles.Tile(4_096, 4_096, 904, 904),
            ],
        )

    def test_a_tile_s_clip_is_what_playwright_takes(self) -> None:
        self.assertEqual(
            pass_tiles.Tile(0, 10, 320, 20).clip(),
            {"x": 0, "y": 10, "width": 320, "height": 20},
        )

    def test_a_density_no_page_can_have_is_refused(self) -> None:
        # The last two are positive, yet below the half-percent a zoom level is read to: as a
        # fraction of a hundredth they are no density at all, never a division by zero.
        for density in (0.0, -1.0, float("nan"), float("inf"), 0.004, 1e-9):
            with self.subTest(density), self.assertRaises(ValueError):
                pass_tiles.tile_length(density)

    @given(st.floats())
    def test_any_density_is_a_tile_length_or_refused(self, density: float) -> None:
        try:
            length = pass_tiles.tile_length(density)
        except ValueError:
            return
        self.assertGreaterEqual(length, 1)

    @given(
        st.integers(min_value=1, max_value=200_000),
        st.integers(min_value=1, max_value=200_000),
        # Every whole percentage from 1% to 400%: the densities a zoom level asks for.
        st.integers(min_value=1, max_value=400),
    )
    def test_fuzz_page_tiles(self, width: int, height: int, percent: int) -> None:
        density = Fraction(percent, 100)
        tiles = pass_tiles.page_tiles(width, height, percent / 100)
        # Every CSS pixel of the page in exactly one tile.
        self.assertEqual(sum(t.width * t.height for t in tiles), width * height)
        rows = _rows(tiles)
        self.assertEqual(rows[0][0], 0)
        for (top, tall), (below, _) in zip(rows, rows[1:]):
            self.assertEqual(top + tall, below)
        self.assertEqual(rows[-1][0] + rows[-1][1], height)
        for tile in tiles:
            self.assertLessEqual(tile.width * density, _LIMIT)
            self.assertLessEqual(tile.height * density, _LIMIT)
            # Every boundary but the page's own end falls on a whole device pixel.
            for edge in (tile.x, tile.y):
                self.assertEqual(edge * density, int(edge * density))
        if width * density <= _LIMIT and height * density <= _LIMIT:
            self.assertEqual(tiles, [pass_tiles.Tile(0, 0, width, height)])


class TileNameTests(unittest.TestCase):
    """A tile's file name: the first as an untiled picture's, the rest numbered after it."""

    def test_the_first_tile_is_named_as_an_untiled_picture_is(self) -> None:
        self.assertEqual(
            pass_screenshots.tile_name(_PLAIN, 0),
            pass_screenshots.screenshot_name(_PLAIN),
        )

    def test_the_rest_are_numbered_after_it_and_sort_in_order(self) -> None:
        names = [pass_screenshots.tile_name(_ZOOMED, index) for index in range(12)]
        self.assertEqual(
            names[1],
            "firefox___2flong.html__320x200__light__scripts-on__z400__tile-002.png",
        )
        self.assertEqual(sorted(names[1:]), names[1:])
        self.assertEqual(len(set(names)), len(names))

    @given(
        st.text(max_size=300),
        st.none() | st.from_regex(r"(x|tile-)[0-9a-f]{0,40}", fullmatch=True),
        st.integers(min_value=0, max_value=1_200),
    )
    def test_no_tile_s_name_is_another_picture_s(
        self, page: str, state: str | None, index: int
    ) -> None:
        rendering = Rendering(**{**vars(_PLAIN), "page": page, "state": state})
        name = pass_screenshots.tile_name(rendering, index)
        self.assertRegex(name, _SAFE_NAME)
        self.assertLessEqual(len(name), pass_screenshots.MAX_NAME_LENGTH)
        self.assertNotEqual(name, pass_screenshots.tile_name(rendering, index + 1))
        with mock.patch.object(pass_screenshots, "MAX_NAME_LENGTH", 1_000_000):
            whole = pass_screenshots.tile_name(rendering, index)
            untiled = pass_screenshots.screenshot_name(rendering)
        # Uncut, no name closes as a cut one does; a later tile's closes with its number,
        # which no rendering's own name ever does: so a tile is never another picture.
        self.assertIsNone(_CUT_TAIL.search(whole))
        self.assertIsNone(_TILE_TAIL.search(untiled))
        if index:
            self.assertRegex(whole, _TILE_TAIL)
        if len(whole) > pass_screenshots.MAX_NAME_LENGTH:
            self.assertRegex(name, _CUT_TAIL)
        else:
            self.assertEqual(name, whole)


class _TallPage:
    """A page `size` CSS pixels big at `density`, whose pictures are scripted bytes."""

    def __init__(
        self,
        size: object,
        *,
        fails_at: int | None = None,
        takes: float = 0.0,
    ) -> None:
        """`size` answers the size read; the picture `fails_at` (by count) raises.

        Each picture takes `takes` seconds on the page's own clock, `now`.
        """
        self._size = size
        self._fails_at = fails_at
        self._takes = takes
        self.now = 0.0
        self.asked: list[dict[str, object]] = []

    def clock(self) -> float:
        """The page's clock, which only its pictures move."""
        return self.now

    def evaluate(self, expression: str) -> object:
        """Answer the size read, or raise what was scripted for it."""
        assert expression == pass_screenshots.PAGE_SIZE
        if isinstance(self._size, Exception):
            raise self._size
        return self._size

    def screenshot(
        self, *, timeout: float, full_page: bool, clip: object = None
    ) -> bytes:
        """The scripted picture of the clip asked for, logging how it was asked."""
        self.asked.append({"full_page": full_page, "clip": clip, "timeout": timeout})
        self.now += self._takes
        if self._fails_at == len(self.asked):
            raise PlaywrightError("Timeout 7500ms exceeded.")
        return f"picture {len(self.asked)}".encode()


class TakeTilesTests(unittest.TestCase):
    """One picture for a page that fits, one clip per tile for one that does not."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name) / "run" / pass_screenshots.SCREENSHOTS_DIR_NAME

    def _take(self, page: _TallPage, rendering: Rendering = _ZOOMED) -> tuple[str, ...]:
        """`take` of `rendering` from `page` into the folder, on the page's clock."""
        return pass_screenshots.take(
            page, rendering, self.folder, timeout=7.5, clock=page.clock
        )

    def test_the_tiles_share_one_timeout_each_given_what_is_left_of_it(self) -> None:
        # One step of the rendering's bound covers the picture however many tiles it has,
        # so a slow one is its own fault, never the watchdog's.
        page = _TallPage([320, 12_000, 4], takes=3.0)
        self._take(page)
        self.assertEqual(
            [asked["timeout"] for asked in page.asked], [7500.0, 4500.0, 1500.0]
        )

    def test_tiles_past_the_one_timeout_are_a_fault_naming_it_and_no_picture(
        self,
    ) -> None:
        page = _TallPage([320, 16_000, 4], takes=3.0)
        with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
            self._take(page)
        self.assertEqual(
            str(raised.exception),
            "the screenshot could not be taken: its 4 tiles took longer than 7.5s",
        )
        self.assertEqual(len(page.asked), 3)
        self.assertFalse(self.folder.exists())

    def test_a_page_that_fits_is_one_whole_page_picture_as_ever(self) -> None:
        page = _TallPage([320, 4_096, 4])
        taken = self._take(page)
        name = pass_screenshots.screenshot_name(_ZOOMED)
        self.assertEqual(taken, (f"screenshots/{name}",))
        self.assertEqual(
            page.asked, [{"full_page": True, "clip": None, "timeout": 7500.0}]
        )

    def test_a_page_too_tall_is_one_clip_per_tile(self) -> None:
        page = _TallPage([320, 5_000, 4])
        taken = self._take(page)
        names = [pass_screenshots.tile_name(_ZOOMED, index) for index in range(2)]
        self.assertEqual(taken, tuple(f"screenshots/{name}" for name in names))
        self.assertEqual(
            [asked["clip"] for asked in page.asked],
            [
                {"x": 0, "y": 0, "width": 320, "height": 4_096},
                {"x": 0, "y": 4_096, "width": 320, "height": 904},
            ],
        )
        self.assertEqual(
            [(self.folder / name).read_bytes() for name in names],
            [b"picture 1", b"picture 2"],
        )

    def test_a_size_that_cannot_be_read_is_a_fault_and_no_picture(self) -> None:
        sizes = (
            PlaywrightError("Execution context was destroyed"),
            [320],
            None,
            # Three values, and still no size: a side of none, one that is no number, and a
            # density no page can have.
            [320, 0, 4],
            [True, 5_000, 4],
            [320, 5_000, "4"],
            [320, 5_000, float("nan")],
        )
        for size in sizes:
            with self.subTest(repr(size)):
                page = _TallPage(size)
                with self.assertRaisesRegex(
                    pass_screenshots.ScreenshotFault,
                    r"^the screenshot could not be taken: the page's size ",
                ):
                    self._take(page)
                self.assertEqual(page.asked, [])

    def test_a_density_the_rendering_did_not_ask_for_is_a_fault_and_no_picture(
        self,
    ) -> None:
        # A page can set its own devicePixelRatio: read as the density, a tiny one divided
        # by zero and ended the run, and a huge one asked for millions of tiles.
        for rendering, read in (
            (_PLAIN, 0.004),
            (_PLAIN, 2),
            (_PLAIN, 1e6),
            (_ZOOMED, 1),
            (_ZOOMED, 4.01),
        ):
            with self.subTest(f"{rendering.zoom}% reads {read}"):
                page = _TallPage([320, 5_000, read])
                with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
                    self._take(page, rendering)
                asked = 1 if rendering.zoom == 100 else 4
                self.assertEqual(
                    str(raised.exception),
                    "the screenshot could not be taken: the page reads density "
                    f"{read:g}, its rendering asks for {asked:g}",
                )
                self.assertEqual(page.asked, [])

    def test_a_plain_rendering_s_own_density_is_pictured(self) -> None:
        page = _TallPage([1280, 800, 1])
        self.assertEqual(len(self._take(page, _PLAIN)), 1)

    def test_a_tile_that_cannot_be_taken_leaves_no_file(self) -> None:
        page = _TallPage([320, 5_000, 4], fails_at=2)
        with self.assertRaisesRegex(
            pass_screenshots.ScreenshotFault,
            "^the screenshot could not be taken: Timeout 7500ms exceeded.$",
        ):
            self._take(page)
        self.assertFalse(self.folder.exists())

    def test_a_tile_that_cannot_be_written_takes_the_others_with_it(self) -> None:
        real = pass_screenshots.os.replace
        moves: list[object] = []

        def second_fails(source: Path, target: Path) -> None:
            moves.append(target)
            if len(moves) == 2:
                raise OSError(28, "No space left on device")
            real(source, target)

        with mock.patch.object(
            pass_screenshots.os, "replace", side_effect=second_fails
        ):
            with self.assertRaisesRegex(
                pass_screenshots.ScreenshotFault, "could not be written: No space left"
            ):
                self._take(_TallPage([320, 5_000, 4]))
        self.assertEqual(list(self.folder.iterdir()), [])


class ReportLineTests(unittest.TestCase):
    """The report's line counts the renderings taken in tiles, and says nothing of none."""

    def test_the_line_counts_them_only_when_there_are_some(self) -> None:
        (plain,) = pass_screenshots.screenshot_lines(taken=True)
        self.assertEqual(
            pass_screenshots.screenshot_lines(taken=True, tiled=0), [plain]
        )
        self.assertEqual(
            pass_screenshots.screenshot_lines(taken=True, tiled=3),
            [
                f"{plain}; 3 of them, each past one tile of at most {_LIMIT} device "
                "pixels a side, in tiles"
            ],
        )


class DiscardTests(unittest.TestCase):
    """A picture of a page the browser was handed on from is removed, every tile of it."""

    def test_each_file_of_a_discarded_picture_is_removed_and_no_other(self) -> None:
        with tempfile.TemporaryDirectory() as run:
            folder = Path(run) / pass_screenshots.SCREENSHOTS_DIR_NAME
            folder.mkdir()
            names = [pass_screenshots.tile_name(_PLAIN, index) for index in range(3)]
            for name in names:
                (folder / name).write_bytes(b"png")
            kept = folder / pass_screenshots.screenshot_name(_ZOOMED)
            kept.write_bytes(b"png")
            pictures = tuple(f"{folder.name}/{name}" for name in names)
            pass_screenshots.discard_pictures(folder, pictures)
            self.assertEqual(sorted(folder.iterdir()), [kept])

    def test_a_run_taking_no_pictures_has_none_to_discard(self) -> None:
        # Nothing is asked of the file system: there is no folder to remove anything from.
        with mock.patch.object(Path, "unlink") as unlink:
            pass_screenshots.discard_pictures(None, ())
        unlink.assert_not_called()


if __name__ == "__main__":
    unittest.main()
