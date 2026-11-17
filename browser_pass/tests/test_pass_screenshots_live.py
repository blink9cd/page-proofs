"""Grouped suite: the live boundary for screenshots (the engines' own pictures, written).

A picture is the engine's to take, and only a real engine can say what it holds. So these
tests render real pages in Chromium, Firefox, and WebKit with a screenshots folder, and read
the files back: a valid PNG of the whole page, at the rendering's own pixel density, a zoomed
rendering's picture as many device pixels wide as its zoom makes its window; scripts on and
off; a proved rendering's picture the same bytes as an unproved one's, so no plant is in it;
a state's picture the page as its actions left it; a forced-colors picture in Chromium and
Firefox differing from the plain one of the same author-colored page; a page past one tile at
400% taken as valid PNG tiles whose heights add up to its device height; and no picture at all
for a rendering the guard refuses, which the pinned WebKit's `active` rendering is.
`_live_fixtures.py` holds the setup the live suites share.
"""

# gate-serves: none (its own samples/site, gated with its tool)

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's src/ and the
# shared loopback server on sys.path for every import after it.
from _live_fixtures import LiveSite, SharedEngines, scratch

import unittest
from pathlib import Path

import loopback_site
import pass_report
import pass_screenshots
import pass_shift
import pass_tiles
from pass_targets import ENGINES, SCRIPTS, Action, Rendering, State

#: The engine launches this module may make (`LiveSite` fails it past them): one browser per
#: engine, shared by every test here.
_LAUNCH_BUDGET = {"chromium": 1, "firefox": 1, "webkit": 1}
_SITE = LiveSite(launch_budget=_LAUNCH_BUDGET)

#: What every PNG file opens with, and where its header keeps its width and its height.
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WIDTH_BYTES = slice(16, 20)
_HEIGHT_BYTES = slice(20, 24)

#: A laptop window, and each zoom level of it: the window it leaves, and its pixel density.
_WINDOW = (1280, 800)
_ZOOMED = {150: (853, 533, 1.5), 200: (640, 400, 2.0), 400: (320, 200, 4.0)}

#: A page whose author colors a forced palette replaces: a red ground, blue text.
_COLORED_PAGE = """<!doctype html><html lang="en"><head><title>colored</title></head>
<body style="background:rgb(200,0,0);color:rgb(0,0,200)"><p>text</p></body></html>
"""

#: A page 5,000 CSS pixels tall with nothing in it to find: at 400% it is 20,000 device pixels,
#: past one tile, with a last tile of its own.
_LONG_CSS_HEIGHT = 5_000
_LONG_PAGE = f"""<!doctype html><html lang="en"><head><title>long</title>
<style>body,p{{margin:0}}main{{height:{_LONG_CSS_HEIGHT}px;
background:linear-gradient(rgb(200,0,0),rgb(0,0,200))}}</style></head>
<body><main><p>top</p></main></body></html>
"""

#: The chunk every PNG file ends with, its empty data's checksum included.
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"

#: The engines that force a palette under the emulation, as measured on the pinned builds.
_FORCES = {"chromium": True, "firefox": True, "webkit": False}

#: The sample page's panel opened by its button, then waited for until it shows.
_OPENED = State(
    name="opened",
    page="/popover.html?from=state",
    storage=(),
    actions=(Action("click", "#open", None), Action("wait_for", "#panel", None)),
)


def _size(picture: bytes) -> tuple[int, int]:
    """The width and height, in device pixels, a PNG's header declares."""
    return (
        int.from_bytes(picture[_WIDTH_BYTES], "big"),
        int.from_bytes(picture[_HEIGHT_BYTES], "big"),
    )


def setUpModule() -> None:  # noqa: N802 - unittest's own hook name
    """Point Playwright at the pinned builds and serve the sample site for the whole module."""
    _SITE.start()
    unittest.addModuleCleanup(_SITE.stop)


class ScreenshotsLiveTests(unittest.TestCase):
    """A picture of each measured rendering, in every engine, as the rendering was."""

    engines = SharedEngines()

    @classmethod
    def setUpClass(cls) -> None:
        """Start the class's driver; `setUpModule` has already pointed it at the builds."""
        cls.engines.start()
        cls.addClassCleanup(cls.engines.stop)

    def setUp(self) -> None:
        self.run_dir = scratch(self) / "run"
        self.folder = self.run_dir / pass_screenshots.SCREENSHOTS_DIR_NAME

    def _picture(
        self,
        rendering: Rendering,
        *,
        base_url: str | None = None,
        prove: bool = False,
        state: State | None = None,
    ) -> tuple[pass_report.RenderingResult, bytes]:
        """`rendering` rendered with the folder: its result, and the picture it recorded."""
        result = self.engines.render(
            rendering,
            base_url or _SITE.base_url,
            prove=prove,
            state=state,
            screenshots=self.folder,
        )
        self.assertEqual(result.faults, ())
        assert result.screenshot is not None
        # Recorded relative to the run folder, under the rendering's own name.
        self.assertEqual(
            result.screenshot,
            f"screenshots/{pass_screenshots.screenshot_name(rendering)}",
        )
        return result, (self.run_dir / result.screenshot).read_bytes()

    def test_a_picture_is_a_png_of_the_whole_page_scripts_on_and_off(self) -> None:
        width, height = _WINDOW
        for engine in ENGINES:
            for scripts in SCRIPTS:
                with self.subTest(engine=engine, scripts=scripts):
                    rendering = Rendering(
                        engine, "/clean.html", width, height, "light", scripts
                    )
                    _, picture = self._picture(rendering)
                    self.assertEqual(picture[:8], _PNG_SIGNATURE)
                    # As wide as the window at density 1, and the whole page tall.
                    wide, tall = _size(picture)
                    self.assertEqual(wide, width)
                    self.assertGreaterEqual(tall, height)

    def test_a_zoomed_picture_is_its_zoom_in_device_pixels(self) -> None:
        for engine in ENGINES:
            for level, (width, height, density) in _ZOOMED.items():
                with self.subTest(engine=engine, level=level):
                    rendering = Rendering(
                        engine, "/clean.html", width, height, "light", "on", zoom=level
                    )
                    _, picture = self._picture(rendering)
                    wide, tall = _size(picture)
                    # A 200% picture is twice its CSS width; 150% of 853 is a half pixel
                    # off a whole one, which an engine rounds either way.
                    self.assertAlmostEqual(wide, width * density, delta=0.5)
                    self.assertGreaterEqual(tall, int(height * density))

    def test_a_proved_rendering_s_picture_holds_no_plant(self) -> None:
        for engine in ENGINES:
            with self.subTest(engine=engine):
                rendering = Rendering(engine, "/clean.html", *_WINDOW, "light", "on")
                _, plain = self._picture(rendering)
                result, proved = self._picture(rendering, prove=True)
                # Taken before the plants, so the same picture; and the plants still took.
                self.assertEqual(proved, plain)
                verdicts = dict(result.verdicts)
                verdicts.pop(pass_shift.LATE_SHIFT)
                self.assertEqual(set(verdicts.values()), {"caught"})

    def test_a_state_s_picture_is_the_page_as_its_actions_left_it(self) -> None:
        for engine in ENGINES:
            with self.subTest(engine=engine):
                loaded = Rendering(engine, _OPENED.page, 390, 844, "light", "on")
                opened = Rendering(
                    engine, _OPENED.page, 390, 844, "light", "on", _OPENED.name
                )
                _, before = self._picture(loaded)
                _, after = self._picture(opened, state=_OPENED)
                self.assertNotEqual(after, before)

    def _colored_site(self) -> Path:
        """A scratch site holding the author-colored page alone."""
        site = scratch(self)
        (site / "colored.html").write_text(
            _COLORED_PAGE, encoding="utf-8", newline="\n"
        )
        return site

    def test_a_forced_colors_picture_differs_where_a_palette_is_forced(self) -> None:
        with loopback_site.serve_directory(self._colored_site()) as base_url:
            for engine in (engine for engine in ENGINES if _FORCES[engine]):
                with self.subTest(engine=engine):
                    plain = Rendering(engine, "/colored.html", *_WINDOW, "light", "on")
                    forced = Rendering(
                        engine,
                        "/colored.html",
                        *_WINDOW,
                        "light",
                        "on",
                        forced_colors="active",
                    )
                    _, without = self._picture(plain, base_url=base_url)
                    _, within = self._picture(forced, base_url=base_url)
                    self.assertEqual(_size(within), _size(without))
                    self.assertNotEqual(within, without)

    def test_a_page_past_one_tile_is_taken_as_tiles_that_add_up_to_it(self) -> None:
        site = scratch(self)
        (site / "long.html").write_text(_LONG_PAGE, encoding="utf-8", newline="\n")
        width, height, density = _ZOOMED[400]
        with loopback_site.serve_directory(site) as base_url:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    rendering = Rendering(
                        engine, "/long.html", width, height, "light", "on", zoom=400
                    )
                    result = self.engines.render(
                        rendering, base_url, screenshots=self.folder
                    )
                    self.assertEqual(result.faults, ())
                    pictures = [
                        (self.run_dir / path).read_bytes() for path in result.pictures
                    ]
                    self.assertEqual(len(pictures), 2)
                    self.assertEqual(
                        result.screenshot,
                        f"screenshots/{pass_screenshots.screenshot_name(rendering)}",
                    )
                    for picture in pictures:
                        self.assertEqual(picture[:8], _PNG_SIGNATURE)
                        self.assertTrue(picture.endswith(_PNG_END))
                    sizes = [_size(picture) for picture in pictures]
                    # The window's device width each, and together the page's device height.
                    self.assertEqual({wide for wide, _ in sizes}, {width * density})
                    self.assertEqual(
                        sum(tall for _, tall in sizes), _LONG_CSS_HEIGHT * density
                    )
                    self.assertEqual(sizes[0][1], pass_tiles.TILE_DEVICE_PIXELS)

    def test_a_rendering_the_guard_refuses_gets_no_picture(self) -> None:
        # The pinned WebKit forces no palette, so its active rendering is refused, after it
        # was measured and before its picture: a picture of a mode never entered is none.
        for engine in (engine for engine in ENGINES if not _FORCES[engine]):
            with self.subTest(engine=engine):
                refused = Rendering(
                    engine,
                    "/clean.html",
                    *_WINDOW,
                    "light",
                    "on",
                    forced_colors="active",
                )
                result = self.engines.render(
                    refused, _SITE.base_url, screenshots=self.folder
                )
                self.assertEqual(len(result.faults), 1)
                self.assertIsNone(result.screenshot)
                self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
