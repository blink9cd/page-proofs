"""Grouped suite: screenshots (the file name of each picture, and the taking of one).

A run with `--screenshots` keeps one full-page picture per measured rendering, for the things
the detectors cannot see. These tests pin the pure half: the file name a rendering's picture
gets, which must be safe on every file system the tool runs on and belong to one rendering
alone, the folder the pictures go to, the report's line, and the taking itself over a stand-in
page: what is asked of the engine, where the bytes land, and each failure as a fault, never a
gap. The engine's wiring is `test_pass_screenshots_engine.py`'s, the CLI's is
`test_pass_cli_screenshots.py`'s, and the real engines take them in
`test_pass_screenshots_live.py`.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import _browser_pass_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import pass_matrix  # noqa: E402 - the tool's private src/, via the insert above
import pass_screenshots  # noqa: E402 - the tool's private src/, via the insert above
import pass_targets  # noqa: E402 - the tool's private src/, via the insert above
from pass_forced_colors import FORCED_COLORS  # noqa: E402 - the tool's private src/
from pass_targets import (  # noqa: E402 - the tool's private src/
    ENGINES,
    MODES,
    ORIENTATIONS,
    SCRIPTS,
    Rendering,
)
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - after the insert

_PLAIN = Rendering("chromium", "/clean.html", 1280, 800, "light", "on")
_ZOOMED = Rendering("firefox", "/", 853, 533, "dark", "off", zoom=150)
_FORCED_STATE = Rendering(
    "chromium",
    "/popover.html?from=state",
    390,
    844,
    "light",
    "on",
    "opened",
    forced_colors="active",
)

#: Bound on the child interpreter that imports the module without Playwright.
_CHILD_TIMEOUT_SECONDS = 60.0

#: Every character a name may hold: safe unquoted in a shell, and legal on macOS, Linux, and
#: Windows file systems, which fold case, so no uppercase letter either.
_SAFE_NAME = re.compile(r"[a-z0-9._-]+\.png")

#: How a cut name closes: its mark, then the digest of the whole name it would have been.
_CUT_TAIL = re.compile(r"_x[0-9a-f]{16}\.png\Z")

#: A longest name no name reaches, so the whole name is written uncut.
_UNBOUNDED = 1_000_000

#: A targets file with every kind of page a name must tell apart, and two states.
_DOCUMENT: dict[str, object] = {
    "pages": [
        "/",
        "/index.html",
        "/index.html#top",
        "/?panel=1",
        "/archive/",
        "/archive/2026/",
        "/a-b/",
        "/a_b/",
        "/a/b/",
        "/A/b/",
        "/a%2Fb/",
        "/a%20b/",
    ],
    "viewport": [
        {"width": 390, "height": 844, "rotates": True},
        {"width": 1280, "height": 800, "zoom_base": True},
        {"width": 640, "height": 400},
    ],
    "state": [
        {"name": "opened", "page": "/", "actions": [{"click": "#open"}]},
        {"name": "z200", "page": "/", "actions": [{"click": "#open"}]},
    ],
}


def _decoded_text(field: str) -> str:
    """The text one encoded field of a name stands for: the inverse of `encoded`."""
    raw = bytearray()
    index = 0
    while index < len(field):
        if field[index] == "_":
            raw.append(int(field[index + 1 : index + 3], 16))
            index += 3
        else:
            raw += field[index].encode("ascii")
            index += 1
    return raw.decode("utf-8")


def _decoded(name: str) -> Rendering:
    """The rendering a picture's file name stands for, read back from the name alone."""
    engine, page, size, mode, scripts, *extras = name.removesuffix(".png").split("__")
    width, height = size.split("x")
    rendering = Rendering(
        _decoded_text(engine),
        _decoded_text(page),
        int(width),
        int(height),
        _decoded_text(mode),
        _decoded_text(scripts.removeprefix("scripts-")),
    )
    values: dict[str, object] = {}
    for extra in extras:
        if extra == "forced-colors":
            values["forced_colors"] = "active"
        elif extra.startswith("state-"):
            values["state"] = _decoded_text(extra.removeprefix("state-"))
        else:
            values["zoom"] = int(extra.removeprefix("z"))
    return Rendering(**{**vars(rendering), **values})


class NameTests(unittest.TestCase):
    """A picture's file name: its rendering's name, made safe, and no other rendering's."""

    def test_a_plain_rendering_s_name_reads_as_its_label_does(self) -> None:
        self.assertEqual(_PLAIN.label, "chromium /clean.html 1280x800 light scripts-on")
        self.assertEqual(
            pass_screenshots.screenshot_name(_PLAIN),
            "chromium___2fclean.html__1280x800__light__scripts-on.png",
        )

    def test_a_zoom_level_follows_as_a_field_of_its_own(self) -> None:
        self.assertEqual(
            pass_screenshots.screenshot_name(_ZOOMED),
            "firefox___2f__853x533__dark__scripts-off__z150.png",
        )

    def test_forced_colors_and_a_state_follow_too(self) -> None:
        self.assertEqual(
            pass_screenshots.screenshot_name(_FORCED_STATE),
            "chromium___2fpopover.html_3ffrom_3dstate__390x844__light__scripts-on"
            "__forced-colors__state-opened.png",
        )

    def test_a_none_rendering_and_its_active_twin_sort_side_by_side(self) -> None:
        active = Rendering(**{**vars(_PLAIN), "forced_colors": "active"})
        plain = pass_screenshots.screenshot_name(_PLAIN)
        forced = pass_screenshots.screenshot_name(active)
        self.assertEqual(
            forced.removesuffix(".png"),
            plain.removesuffix(".png") + "__forced-colors",
        )

    def test_every_unsafe_character_is_written_as_its_bytes(self) -> None:
        for text, written in (
            ("/", "_2f"),
            ("a.b-c", "a.b-c"),
            ("#top", "_23top"),
            ("?a=1&b", "_3fa_3d1_26b"),
            ("100%", "100_25"),
            ("a b", "a_20b"),
            ("a:b", "a_3ab"),
            ("a\\b", "a_5cb"),
            ("a_b", "a_5fb"),
            ("Ab", "_41b"),
            ("é", "_c3_a9"),
            ("@150%", "_40150_25"),
            ("", ""),
        ):
            with self.subTest(text=text):
                self.assertEqual(pass_screenshots.encoded(text), written)
                self.assertEqual(_decoded_text(written), text)

    def test_text_that_is_no_unicode_at_all_is_still_written(self) -> None:
        # A lone surrogate has no UTF-8 of its own, and a name is still made, never a crash.
        self.assertEqual(pass_screenshots.encoded("\ud800"), "_ed_a0_80")

    def test_pages_differing_only_in_case_get_different_names_on_any_file_system(
        self,
    ) -> None:
        upper = Rendering(**{**vars(_PLAIN), "page": "/Clean.html"})
        names = {
            pass_screenshots.screenshot_name(rendering).casefold()
            for rendering in (_PLAIN, upper)
        }
        self.assertEqual(len(names), 2)

    def test_every_name_in_a_full_matrix_is_safe_and_one_rendering_s_alone(
        self,
    ) -> None:
        renderings = pass_matrix.expand_matrix(
            pass_targets.parse_targets(_DOCUMENT),
            engines=ENGINES,
            orientations=ORIENTATIONS,
            modes=MODES,
            scripts=SCRIPTS,
            zoom=(100, 150, 200, 400),
            forced_colors=FORCED_COLORS,
        )
        self.assertEqual(len(set(renderings)), len(renderings))
        names = [pass_screenshots.screenshot_name(r) for r in renderings]
        for name in names:
            self.assertRegex(name, _SAFE_NAME)
            self.assertLessEqual(len(name), pass_screenshots.MAX_NAME_LENGTH)
        # Folded, as Windows and macOS compare names: still one name per rendering.
        self.assertEqual(len({name.casefold() for name in names}), len(renderings))
        self.assertEqual([_decoded(name) for name in names], renderings)

    def test_a_name_too_long_for_a_file_system_is_cut_and_closed_with_a_digest(
        self,
    ) -> None:
        long_a = Rendering(**{**vars(_PLAIN), "page": "/" + "a" * 400 + "/one"})
        long_b = Rendering(**{**vars(_PLAIN), "page": "/" + "a" * 400 + "/two"})
        name_a = pass_screenshots.screenshot_name(long_a)
        name_b = pass_screenshots.screenshot_name(long_b)
        for name in (name_a, name_b):
            self.assertEqual(len(name), pass_screenshots.MAX_NAME_LENGTH)
            self.assertRegex(name, _SAFE_NAME)
        # The same beginning, and still two names: the digest is of the whole name.
        self.assertTrue(name_a.startswith("chromium___2faaaa"))
        self.assertNotEqual(name_a, name_b)
        self.assertEqual(name_a, pass_screenshots.screenshot_name(long_a))

    def test_a_name_of_exactly_the_longest_length_is_kept_whole(self) -> None:
        fixed = len(pass_screenshots.screenshot_name(_PLAIN)) - len("clean.html")
        room = pass_screenshots.MAX_NAME_LENGTH - fixed
        fits = Rendering(**{**vars(_PLAIN), "page": "/" + "a" * room})
        name = pass_screenshots.screenshot_name(fits)
        self.assertEqual(len(name), pass_screenshots.MAX_NAME_LENGTH)
        self.assertEqual(_decoded(name), fits)
        over = Rendering(**{**vars(_PLAIN), "page": "/" + "a" * (room + 1)})
        cut = pass_screenshots.screenshot_name(over)
        self.assertEqual(len(cut), pass_screenshots.MAX_NAME_LENGTH)
        self.assertNotEqual(cut[:-4], name[:-4])

    @given(
        st.sampled_from(ENGINES),
        st.text(max_size=40),
        st.integers(min_value=1, max_value=9999),
        st.integers(min_value=1, max_value=9999),
        st.sampled_from(MODES),
        st.sampled_from(SCRIPTS),
        st.none() | st.from_regex(r"[a-z0-9][a-z0-9-]{0,12}", fullmatch=True),
        st.integers(min_value=100, max_value=500),
        st.sampled_from(FORCED_COLORS),
    )
    def test_fuzz_screenshot_name(
        self,
        engine: str,
        page: str,
        width: int,
        height: int,
        mode: str,
        scripts: str,
        state: str | None,
        zoom: int,
        forced_colors: str,
    ) -> None:
        rendering = Rendering(
            engine, page, width, height, mode, scripts, state, zoom, forced_colors
        )
        name = pass_screenshots.screenshot_name(rendering)
        self.assertRegex(name, _SAFE_NAME)
        self.assertLessEqual(len(name), pass_screenshots.MAX_NAME_LENGTH)
        if len(name) < pass_screenshots.MAX_NAME_LENGTH:
            # Whatever the page's text, the name reads back as this rendering and no other.
            self.assertEqual(_decoded(name), rendering)

    @given(
        st.text(max_size=300),
        st.none() | st.from_regex(r"x[0-9a-f]{0,40}", fullmatch=True),
        st.sampled_from((100, 150)),
        st.sampled_from(FORCED_COLORS),
    )
    def test_a_cut_name_is_never_a_whole_one(
        self, page: str, state: str | None, zoom: int, forced_colors: str
    ) -> None:
        # Pages and states shaped like the digest's closing, to tempt a whole name into one.
        rendering = Rendering(
            **{
                **vars(_PLAIN),
                "page": page,
                "state": state,
                "zoom": zoom,
                "forced_colors": forced_colors,
            }
        )
        name = pass_screenshots.screenshot_name(rendering)
        with mock.patch.object(pass_screenshots, "MAX_NAME_LENGTH", _UNBOUNDED):
            whole = pass_screenshots.screenshot_name(rendering)
        # No whole name, of any length, closes as a cut one does, and every cut one does:
        # so the two can never be the same name.
        self.assertIsNone(_CUT_TAIL.search(whole))
        if len(whole) > pass_screenshots.MAX_NAME_LENGTH:
            self.assertRegex(name, _CUT_TAIL)
        else:
            self.assertEqual(name, whole)


class _Page:
    """Stands in for a page one window big: answers `screenshot` with scripted bytes, or raises."""

    def __init__(self, answer: bytes | Exception) -> None:
        """`answer` is the picture, or what taking it raises."""
        self._answer = answer
        self.asked: list[dict[str, object]] = []

    def evaluate(self, expression: str) -> object:
        """The page's size, a laptop window at a density of 1, as the size read asks."""
        assert expression == pass_screenshots.PAGE_SIZE
        return [1280, 800, 1]

    def screenshot(
        self, *, timeout: float, full_page: bool, clip: object = None
    ) -> bytes:
        """The scripted picture, logging how it was asked for."""
        self.asked.append({"timeout": timeout, "full_page": full_page, "clip": clip})
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


class TakeTests(unittest.TestCase):
    """Taking one picture: the engine's own, written under the rendering's name, or a fault."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.run_dir = Path(scratch.name) / "20261116T120000Z"
        self.folder = self.run_dir / pass_screenshots.SCREENSHOTS_DIR_NAME

    def test_write_whole_does_not_follow_predictable_part_symlink(self) -> None:
        self.folder.mkdir(parents=True)
        victim = self.run_dir / "victim.bin"
        victim.write_bytes(b"keep")
        (self.folder / ".shot.png.part").symlink_to(victim)
        pass_screenshots._write_whole(self.folder, "shot.png", b"PNG")
        self.assertEqual(victim.read_bytes(), b"keep")
        self.assertEqual((self.folder / "shot.png").read_bytes(), b"PNG")

    def test_the_picture_is_the_engine_s_own_full_page_within_the_timeout(
        self,
    ) -> None:
        page = _Page(b"\x89PNG picture")
        taken = pass_screenshots.take(page, _PLAIN, self.folder, timeout=7.5)
        # One call, the whole page, bounded by the run's own timeout in milliseconds.
        self.assertEqual(
            page.asked, [{"timeout": 7500.0, "full_page": True, "clip": None}]
        )
        name = pass_screenshots.screenshot_name(_PLAIN)
        self.assertEqual((self.folder / name).read_bytes(), b"\x89PNG picture")
        # Recorded relative to the run folder, with a forward slash on every platform.
        self.assertEqual(taken, (f"screenshots/{name}",))
        self.assertEqual(self.run_dir / taken[0], self.folder / name)

    def test_a_run_that_takes_none_asks_the_page_for_nothing(self) -> None:
        page = _Page(b"unused")
        self.assertEqual(pass_screenshots.take(page, _PLAIN, None, timeout=7.5), ())
        self.assertEqual(page.asked, [])
        self.assertFalse(self.run_dir.exists())

    def test_a_picture_the_engine_cannot_take_is_a_fault(self) -> None:
        page = _Page(PlaywrightError("Timeout 7500ms exceeded.\nCall log:\n  - more"))
        with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
            pass_screenshots.take(page, _PLAIN, self.folder, timeout=7.5)
        self.assertEqual(
            str(raised.exception),
            "the screenshot could not be taken: Timeout 7500ms exceeded.",
        )
        self.assertFalse(self.folder.exists())

    def test_a_picture_that_cannot_be_written_is_a_fault(self) -> None:
        # A file where the folder should be: no picture can be written under it.
        self.run_dir.mkdir()
        self.folder.write_bytes(b"in the way")
        with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
            pass_screenshots.take(_Page(b"picture"), _PLAIN, self.folder, timeout=7.5)
        self.assertRegex(
            str(raised.exception), r"^the screenshot could not be written: \S"
        )
        # The reason, and no path of this machine's: a report is read elsewhere.
        self.assertNotIn(str(self.run_dir), str(raised.exception))

    def test_a_picture_is_written_whole_or_not_at_all(self) -> None:
        # Moved into place in one step: a reader never sees half a picture, and a move that
        # fails leaves neither the picture nor its temporary file behind.
        moved: list[tuple[Path, Path]] = []

        def refuse(source: Path, target: Path) -> None:
            moved.append((Path(source), Path(target)))
            raise OSError(28, "No space left on device")

        with mock.patch.object(pass_screenshots.os, "replace", side_effect=refuse):
            with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
                pass_screenshots.take(
                    _Page(b"picture"), _PLAIN, self.folder, timeout=7.5
                )
        self.assertEqual(
            str(raised.exception),
            "the screenshot could not be written: No space left on device",
        )
        ((source, target),) = moved
        self.assertEqual(source.parent, self.folder)
        self.assertEqual(target, self.folder / pass_screenshots.screenshot_name(_PLAIN))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_an_engine_error_with_no_text_is_still_a_fault_naming_it(self) -> None:
        for message in ("", "  \n "):
            with self.subTest(repr(message)):
                page = _Page(PlaywrightError(message))
                with self.assertRaises(pass_screenshots.ScreenshotFault) as raised:
                    pass_screenshots.take(page, _PLAIN, self.folder, timeout=7.5)
                self.assertEqual(
                    str(raised.exception),
                    "the screenshot could not be taken: Error, with no message",
                )


class RunTests(unittest.TestCase):
    """What a run with screenshots adds: a folder, a step's time, and a line in the report."""

    def test_the_folder_is_in_the_run_folder_only_when_asked_for(self) -> None:
        run_dir = Path("runs") / "20261116T120000Z"
        self.assertEqual(
            pass_screenshots.folder_in(run_dir, wanted=True), run_dir / "screenshots"
        )
        self.assertIsNone(pass_screenshots.folder_in(run_dir, wanted=False))

    def test_the_report_loads_it_where_playwright_is_not_installed(self) -> None:
        # The CLI refuses cleanly without Playwright, so nothing it imports may need it.
        # None in sys.modules makes every import of the name fail, as an absent package does.
        code = (
            "import sys\n"
            "sys.modules['playwright'] = None\n"
            f"sys.path.insert(0, {str(_TOOL_DIR / 'src')!r})\n"
            "import pass_report, pass_screenshots\n"
        )
        # Nothing captured: the exit code is the answer, and a failing child's traceback
        # goes straight to this run's own stderr.
        done = subprocess.run(
            [sys.executable, "-c", code], timeout=_CHILD_TIMEOUT_SECONDS, check=False
        )
        self.assertEqual(done.returncode, 0)

    def test_a_picture_is_one_more_step_of_a_rendering_s_bound_in_each_page(
        self,
    ) -> None:
        # Its tiles share one step's time (`TakeTilesTests`), and a page that hands the
        # browser on is pictured again where it lands.
        self.assertEqual(pass_screenshots.picture_bound(Path("shots"), 30.0), 60.0)
        self.assertEqual(pass_screenshots.picture_bound(None, 30.0), 0.0)

    def test_the_report_says_where_the_pictures_are_only_when_some_were_taken(
        self,
    ) -> None:
        self.assertEqual(pass_screenshots.screenshot_lines(taken=False), [])
        self.assertEqual(
            pass_screenshots.screenshot_lines(taken=True),
            [
                "- Screenshots: one full-page picture of each rendering whose page load was "
                "measured, in "
                "`screenshots/` beside this report"
            ],
        )

    def test_write_whole_closes_fd_and_cleans_up_on_fdopen_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (
                mock.patch("os.fdopen", side_effect=KeyboardInterrupt("cancel")),
                self.assertRaises(KeyboardInterrupt),
            ):
                pass_screenshots._write_whole(folder, "shot.png", b"png")
            self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
