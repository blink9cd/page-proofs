"""Grouped suite: screenshots as the engine takes them, and as the report records them.

`test_pass_screenshots.py` pins the name and the taking. These tests pin WHEN the engine takes
a picture, through a page that logs what it is asked: after the rendering's detectors, its
digest, and the forced-colors palette probe, and before any plant, so a picture can neither
perturb a measurement nor show a planted fault; never for a rendering refused before it; a
picture that fails as the rendering's fault; the page load alone, never the late-script load;
and `run_matrix` handing every rendering the folder and its step's time. Then what a result's
picture becomes in `report.json` and `report.md`. The real engines are
`test_pass_screenshots_live.py`'s.
"""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_engine  # noqa: E402 - the tool's private src/, via the insert above
import pass_late_load  # noqa: E402 - the tool's private src/, via the insert above
import pass_records  # noqa: E402 - the tool's private src/, via the insert above
import pass_report  # noqa: E402 - the tool's private src/, via the insert above
import pass_screenshots  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
from pass_motion import NO_MOTION  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - after the insert

_BASE_URL = "http://127.0.0.1:8123"

_PLAIN = Rendering("chromium", "/", 1280, 800, "light", "on")
_ACTIVE = Rendering("chromium", "/", 1280, 800, "light", "on", forced_colors="active")

#: What the probe answers each operation the page load asks, on a page with nothing to find.
_RECORDS: dict[str, object] = {
    "state": {
        "innerWidth": 1280,
        "innerHeight": 800,
        "clientWidth": 1280,
        "scriptingNone": False,
        "dark": False,
        "landscape": True,
        "reducedMotion": False,
    },
    "layout": {
        "overflow": 0,
        "pastRightEdge": [],
        "hiddenRendered": [],
        "smallTargets": [],
    },
    "digest": [],
}

_FACTS = pass_report.RunFacts(
    started="20261116T120000Z",
    commit="abc1234",
    tree_dirty=False,
    served="src",
    base_url=_BASE_URL,
    playwright="1.63.0",
    engines={"chromium": "153.0"},
    prove=False,
    require_csp=False,
)


def _result(rendering: Rendering, *pictures: str) -> pass_report.RenderingResult:
    """A clean result for `rendering`, with `pictures` as its picture's files."""
    late = pass_shift.LateShift(pass_shift.NOT_MEASURED)
    return pass_report.RenderingResult(
        rendering, (), {}, {}, {}, late, NO_MOTION, pictures=pictures
    )


class MeasureTests(unittest.TestCase):
    """The page load takes its picture after every reading, and before any plant."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name) / "run" / "screenshots"

    def _measure(
        self,
        rendering: Rendering,
        *,
        folder: Path | None,
        picture: bytes | Exception = b"picture",
        matches: bool | None = None,
    ) -> tuple[pass_report.RenderingResult, list[str]]:
        """`measure`, proving, on a page that logs what it is asked; and the log, in order.

        `matches` is what the page says of `(forced-colors: active)`, the rendering's own
        value when not given; its palette probe always agrees.
        """
        log: list[str] = []
        active = rendering.forced_colors == "active"

        def probe(page: object, operation: str, **extra: object) -> object:
            log.append(operation)
            return _RECORDS[operation]

        def evaluate(expression: str) -> object:
            if expression == pass_screenshots.PAGE_SIZE:
                return [1280, 800, 1]
            if "getComputedStyle" in expression:
                log.append("palette")
                return "rgb(255, 255, 255)" if active else "rgb(1, 2, 3)"
            return active if matches is None else matches

        def screenshot(**_options: object) -> bytes:
            log.append("screenshot")
            if isinstance(picture, Exception):
                raise picture
            return picture

        def prove(*_args: object, **_options: object) -> dict[str, str]:
            log.append("prove")
            return {"page_overflow": "caught"}

        page = mock.Mock()
        page.evaluate.side_effect = evaluate
        page.screenshot.side_effect = screenshot
        with (
            mock.patch.object(pass_engine, "probe", probe),
            mock.patch.object(pass_engine, "_settle", return_value=(True, NO_MOTION)),
            mock.patch.object(pass_engine, "_prove", prove),
        ):
            result = pass_engine.measure(
                page,
                pass_engine.Listeners(page, _BASE_URL),
                rendering,
                _BASE_URL,
                timeout=2.0,
                prove=True,
                forced_colors_run=active,
                screenshots=folder,
            )
        self.page = page
        return result, log

    def test_the_picture_is_taken_after_the_readings_and_before_any_plant(self) -> None:
        result, log = self._measure(_PLAIN, folder=self.folder)
        self.assertEqual(log, ["state", "layout", "digest", "screenshot", "prove"])
        self.assertEqual(result.faults, ())
        self.assertEqual(result.verdicts, {"page_overflow": "caught"})
        name = pass_screenshots.screenshot_name(_PLAIN)
        self.assertEqual(result.screenshot, f"screenshots/{name}")
        self.assertEqual((self.folder / name).read_bytes(), b"picture")
        # The whole page, within the run's own timeout, in milliseconds.
        self.page.screenshot.assert_called_once_with(full_page=True, timeout=2000.0)

    def test_it_follows_the_forced_colors_palette_probe(self) -> None:
        # The probe's element is gone before the picture, and the plants not yet in it.
        _, log = self._measure(_ACTIVE, folder=self.folder)
        self.assertEqual(
            log, ["state", "layout", "digest", "palette", "screenshot", "prove"]
        )

    def test_a_run_without_the_option_takes_none(self) -> None:
        result, log = self._measure(_PLAIN, folder=None)
        self.assertEqual(log, ["state", "layout", "digest", "prove"])
        self.assertIsNone(result.screenshot)
        self.page.screenshot.assert_not_called()

    def test_a_rendering_refused_at_its_read_back_gets_no_picture(self) -> None:
        result, log = self._measure(_ACTIVE, folder=self.folder, matches=False)
        self.assertEqual(result.faults, ("forced-colors reads none, asked for active",))
        self.assertEqual(log, ["state"])
        self.assertIsNone(result.screenshot)
        self.assertFalse(self.folder.exists())

    def test_a_picture_that_cannot_be_taken_is_the_rendering_s_fault(self) -> None:
        failure = PlaywrightError("Timeout 2000ms exceeded.\nCall log:")
        result, log = self._measure(_PLAIN, folder=self.folder, picture=failure)
        self.assertEqual(
            result.faults,
            ("the screenshot could not be taken: Timeout 2000ms exceeded.",),
        )
        # Never a silent gap: nothing measured is kept, no plant follows, and the run is a 2.
        self.assertEqual(
            (result.findings, result.verdicts, result.digest), ({}, {}, {})
        )
        self.assertEqual(log[-1], "screenshot")
        self.assertIsNone(result.screenshot)
        self.assertEqual(pass_report.exit_code([result]), 2)

    def test_a_picture_that_cannot_be_written_is_the_rendering_s_fault(self) -> None:
        self.folder.parent.mkdir(parents=True)
        self.folder.write_bytes(b"in the way")
        result, log = self._measure(_PLAIN, folder=self.folder)
        (fault,) = result.faults
        self.assertRegex(fault, r"^the screenshot could not be written: \S")
        self.assertEqual(log[-1], "screenshot")


class _Bounds:
    """Stands in for the watchdog: bounds nothing, and keeps each rendering's bound."""

    def __init__(self) -> None:
        """No bound asked for yet."""
        self.renderings: list[float] = []

    @contextlib.contextmanager
    def bound(self, seconds: float, what: str) -> Iterator[None]:
        """Keep `seconds` when `what` is a rendering, and run the block unbounded."""
        if what.startswith("rendering"):
            self.renderings.append(seconds)
        yield


class RenderTests(unittest.TestCase):
    """`render` and `run_matrix` hand the folder on: to the page load, and to it alone."""

    def test_the_page_load_takes_the_picture_and_the_late_load_takes_none(self) -> None:
        folder = Path("run") / "screenshots"
        taken = _result(_PLAIN, "screenshots/taken.png")
        outcome = pass_late_load.LateOutcome(pass_shift.LateShift(pass_shift.MEASURED))
        with (
            mock.patch.object(pass_engine, "measure", return_value=taken) as measure,
            mock.patch.object(
                pass_late_load, "measure_late_shift", return_value=outcome
            ) as late,
        ):
            result = pass_engine.render(
                mock.Mock(),
                _PLAIN,
                _BASE_URL,
                timeout=1.0,
                prove=False,
                screenshots=folder,
            )
        self.assertEqual(measure.call_args.kwargs["screenshots"], folder)
        # The late-script load has no picture to take: nothing of the folder reaches it.
        self.assertNotIn(folder, late.call_args.args)
        self.assertNotIn(folder, late.call_args.kwargs.values())
        self.assertEqual(result.screenshot, "screenshots/taken.png")

    def test_a_rendering_by_default_is_asked_for_no_picture(self) -> None:
        with mock.patch.object(
            pass_engine, "measure", return_value=_result(_PLAIN)
        ) as measure:
            pass_engine.render(
                mock.Mock(),
                Rendering("webkit", "/", 1280, 800, "light", "on"),
                _BASE_URL,
                timeout=1.0,
                prove=False,
            )
        self.assertIsNone(measure.call_args.kwargs["screenshots"])

    def _run(self, folder: Path | None) -> tuple[list[object], list[float]]:
        """`run_matrix` with `folder`; what each `render` was handed, and each bound set."""
        handed: list[object] = []
        bounds = _Bounds()

        def render(
            _browser: object, rendering: Rendering, *_args: object, **options: object
        ) -> pass_report.RenderingResult:
            handed.append(options["screenshots"])
            return _result(rendering)

        run = partial(
            pass_engine.run_matrix,
            [_PLAIN, _ACTIVE],
            _BASE_URL,
            timeout=10.0,
            prove=False,
            scratch=Path("unused"),
            progress=lambda _result: None,
            watchdog=bounds,
        )
        with (
            mock.patch.object(
                pass_engine,
                "sync_playwright",
                lambda: contextlib.nullcontext(mock.Mock()),
            ),
            mock.patch.object(pass_engine, "launch", return_value=mock.Mock()),
            mock.patch.object(pass_engine, "render", render),
        ):
            # Left out, never passed as None: the default is what a run without it gets.
            if folder is None:
                run()
            else:
                run(screenshots=folder)
        return handed, bounds.renderings

    def test_run_matrix_hands_every_rendering_the_folder_and_its_pictures_time(
        self,
    ) -> None:
        folder = Path("run") / "screenshots"
        handed, bounds = self._run(folder)
        self.assertEqual(handed, [folder, folder])
        plain = pass_engine.rendering_bound(10.0)
        # A step's time in each page measured: its own, and one it is handed on to.
        self.assertEqual(bounds, [plain + 20.0, plain + 20.0])

    def test_run_matrix_without_the_option_changes_nothing(self) -> None:
        handed, bounds = self._run(None)
        self.assertEqual(handed, [None, None])
        plain = pass_engine.rendering_bound(10.0)
        self.assertEqual(bounds, [plain, plain])


class ReportTests(unittest.TestCase):
    """The record keeps each rendering's picture by its path; the page says where they are."""

    def test_a_rendering_s_record_names_its_picture_or_null(self) -> None:
        taken = pass_records.rendering_record(_result(_PLAIN, "screenshots/a.png"))
        self.assertEqual(taken["screenshot"], "screenshots/a.png")
        self.assertEqual(taken["screenshot_files"], ["screenshots/a.png"])
        none = json.loads(json.dumps(pass_records.rendering_record(_result(_PLAIN))))
        self.assertIn("screenshot", none)
        self.assertIsNone(none["screenshot"])
        self.assertEqual(none["screenshot_files"], [])

    def test_a_tiled_picture_s_record_lists_every_file_the_first_its_own(
        self,
    ) -> None:
        tiles = ("screenshots/a.png", "screenshots/a__tile-002.png")
        record = pass_records.rendering_record(_result(_PLAIN, *tiles))
        self.assertEqual(record["screenshot"], "screenshots/a.png")
        self.assertEqual(record["screenshot_files"], list(tiles))

    def test_the_page_counts_the_renderings_taken_in_tiles(self) -> None:
        facts = pass_report.RunFacts(**{**vars(_FACTS), "screenshots": True})
        results = [
            _result(_PLAIN, "screenshots/a.png", "screenshots/a__tile-002.png"),
            _result(_PLAIN, "screenshots/b.png"),
        ]
        markdown = pass_report.report_markdown(results, [], facts)
        self.assertIn(
            "in `screenshots/` beside this report; 1 of them, each past one tile of at "
            "most 16384 device pixels a side, in tiles\n",
            markdown,
        )

    def test_the_facts_and_the_page_say_so_only_when_pictures_were_taken(self) -> None:
        self.assertIs(_FACTS.screenshots, False)
        plain = pass_report.report_markdown([_result(_PLAIN)], [], _FACTS)
        self.assertNotIn("screenshot", plain.lower())
        facts = pass_report.RunFacts(**{**vars(_FACTS), "screenshots": True})
        results = [_result(_PLAIN, "screenshots/a.png")]
        markdown = pass_report.report_markdown(results, [], facts)
        self.assertIn(
            "\n- Screenshots: one full-page picture of each rendering whose page load "
            "was measured, in "
            "`screenshots/` beside this report\n- Renderings: 1\n",
            markdown,
        )
        document = json.loads(
            json.dumps(pass_report.report_document(results, [], facts))
        )
        self.assertIs(document["facts"]["screenshots"], True)
        self.assertEqual(
            [r["screenshot"] for r in document["renderings"]], ["screenshots/a.png"]
        )

    def test_a_late_fault_keeps_the_page_load_s_picture(self) -> None:
        # The picture is of the page load, which was measured: the late-script load's own
        # fault, in its own context, takes nothing from it.
        fault = "late_shift: the page did not load: gone"
        late = pass_shift.LateShift(pass_shift.NOT_MEASURED, reason=fault)
        outcome = pass_late_load.LateOutcome(late, (fault,))
        joined = pass_engine.with_late_shift(
            _result(_PLAIN, "screenshots/a.png"), outcome
        )
        self.assertEqual(joined.faults, (fault,))
        self.assertEqual(joined.screenshot, "screenshots/a.png")


if __name__ == "__main__":
    unittest.main()
