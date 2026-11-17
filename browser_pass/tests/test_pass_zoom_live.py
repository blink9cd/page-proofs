"""Grouped suite: the live boundary for zoom (a laptop window zoomed, in the pinned engines).

A zoom level is a viewport divided and a pixel density multiplied by the same factor, and only
a real engine can say whether it honors both: a fractional density above all, which 150% asks
for. So these tests read the width, the height, and the density back from inside a real page in
Chromium, Firefox, and WebKit at each ruled level; measure and prove a zoomed rendering in each;
show a detector finding what a zoom alone brings out; reach a state at a zoom; and open a context
at the wrong density to show the guard refusing it, in the page load and in the late-script load
alike. `_live_fixtures.py` holds the setup the live suites share.
"""

# gate-serves: none (its own samples/site, gated with its tool)

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's src/ and the
# shared loopback server on sys.path for every import after it.
from _live_fixtures import TIMEOUT, LiveSite, SharedEngines

import unittest

import pass_engine
import pass_late_load
import pass_report
import pass_shift
import pass_zoom
from pass_probe import MS_PER_SECOND
from pass_targets import ENGINES, SCRIPTS, Action, Rendering, State

#: The engine launches this module may make (`LiveSite` fails it past them): one browser per
#: engine, shared by every test here.
_LAUNCH_BUDGET = {"chromium": 1, "firefox": 1, "webkit": 1}
_SITE = LiveSite(launch_budget=_LAUNCH_BUDGET)

#: The laptop window a desktop visitor zooms, and the levels a zoom pass runs: 150% is the one
#: whose density is fractional.
_BASE = (1280, 800)
_LEVELS = (150, 200, 400)

#: What the page is asked for itself, apart from the tool's own read-back.
_READ = "() => [window.innerWidth, window.innerHeight, window.devicePixelRatio]"

#: The sample page's panel opened by its button, then waited for until it shows.
_OPENED = State(
    name="opened",
    page="/popover.html?from=state",
    storage=(),
    actions=(Action("click", "#open", None), Action("wait_for", "#panel", None)),
)


def _zoomed(
    engine: str, page: str, level: int, *, scripts: str = "on", state: str | None = None
) -> Rendering:
    """`page` in `engine` at the laptop window zoomed to `level`, light."""
    width, height = pass_zoom.zoomed_size(*_BASE, level)
    return Rendering(engine, page, width, height, "light", scripts, state, level)


def setUpModule() -> None:  # noqa: N802 - unittest's own hook name
    """Point Playwright at the pinned builds and serve the sample site for the whole module."""
    _SITE.start()
    unittest.addModuleCleanup(_SITE.stop)


class ZoomLiveTests(unittest.TestCase):
    """Zoom in every engine: read back, measured, proved, and refused when it did not take."""

    engines = SharedEngines()

    @classmethod
    def setUpClass(cls) -> None:
        """Start the class's driver; `setUpModule` has already pointed it at the builds."""
        cls.engines.start()
        cls.addClassCleanup(cls.engines.stop)

    def _read_back(self, opened: Rendering) -> tuple[object, list[str]]:
        """What a page in `opened`'s context says of itself, and the guard's faults for it."""
        context = pass_engine.open_context(self.engines.browser(opened.engine), opened)
        try:
            page = context.new_page()
            page.goto(_SITE.base_url + opened.page, timeout=TIMEOUT * MS_PER_SECOND)
            return page.evaluate(_READ), pass_zoom.zoom_faults(page, opened)
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()

    def test_each_level_reads_its_size_and_density_back_in_every_engine(self) -> None:
        sizes = {150: [853, 533, 1.5], 200: [640, 400, 2], 400: [320, 200, 4]}
        for engine in ENGINES:
            for level in _LEVELS:
                # With scripts off too: the read-back is the driver's own evaluation.
                for scripts in SCRIPTS:
                    with self.subTest(engine=engine, level=level, scripts=scripts):
                        read, faults = self._read_back(
                            _zoomed(engine, "/clean.html", level, scripts=scripts)
                        )
                        self.assertEqual(read, sizes[level])
                        self.assertEqual(faults, [])

    def test_a_zoomed_rendering_is_measured_proved_and_compared_in_every_engine(
        self,
    ) -> None:
        results: list[pass_report.RenderingResult] = []
        for engine in ENGINES:
            with self.subTest(engine=engine):
                result = self.engines.render(
                    _zoomed(engine, "/clean.html", 150), _SITE.base_url, prove=True
                )
                results.append(result)
                self.assertEqual((result.faults, result.findings), ((), {}))
                verdicts = dict(result.verdicts)
                # The late-script load runs zoomed as well, where an engine reports shifts.
                shifts_seen = engine in pass_shift.SHIFT_ENGINES
                self.assertEqual(
                    verdicts.pop("late_shift"),
                    "caught" if shifts_seen else pass_shift.NOT_MEASURED,
                )
                self.assertEqual(set(verdicts.values()), {"caught"})
        comparisons = pass_report.cross_engine(results, reference=ENGINES[0])
        self.assertEqual(
            [(c.other, c.key[2:4], c.key[6]) for c in comparisons],
            [(engine, (853, 533), 150) for engine in ENGINES[1:]],
        )

    def test_a_zoom_brings_out_an_overflow_the_window_itself_does_not_have(
        self,
    ) -> None:
        # The faulty sample's 600px block fits the 1280px window and its 640px of 200%, and
        # no longer fits the 320px that 400% leaves.
        for engine in ENGINES:
            with self.subTest(engine=engine):
                fits = self.engines.render(
                    _zoomed(engine, "/faulty.html", 200), _SITE.base_url
                )
                overflows = self.engines.render(
                    _zoomed(engine, "/faulty.html", 400), _SITE.base_url
                )
                self.assertEqual((fits.faults, overflows.faults), ((), ()))
                self.assertNotIn("page_overflow", fits.findings)
                self.assertEqual(
                    overflows.findings["page_overflow"],
                    ("the page is 280px wider than the viewport",),
                )

    def test_a_state_is_reached_and_measured_at_a_zoom(self) -> None:
        result = self.engines.render(
            _zoomed("webkit", _OPENED.page, 200, state="opened"),
            _SITE.base_url,
            state=_OPENED,
        )
        self.assertEqual(result.faults, ())
        self.assertEqual(
            result.findings, {"small_target": ("body>div:1#panel>button:1 16x16",)}
        )
        self.assertEqual(result.late_shift.status, pass_shift.NOT_APPLICABLE)

    def test_a_density_the_page_does_not_report_is_a_fault(self) -> None:
        # The context is opened plain, at density 1, and measured as the 150% it is not.
        for engine in ENGINES:
            asked = _zoomed(engine, "/clean.html", 150)
            opened = Rendering(engine, "/clean.html", 853, 533, "light", "on")
            with self.subTest(engine=engine):
                context = pass_engine.open_context(self.engines.browser(engine), opened)
                try:
                    page = context.new_page()
                    listeners = pass_engine.Listeners(page, _SITE.base_url)
                    result = pass_engine.measure(
                        page,
                        listeners,
                        asked,
                        _SITE.base_url,
                        timeout=TIMEOUT,
                        prove=True,
                    )
                finally:
                    # The shared browser outlives this test, so its context must not.
                    context.close()
                self.assertEqual(
                    result.faults,
                    (
                        "zoom 150%: the page reads 853x533 at density 1, "
                        "asked for 853x533 at density 1.5",
                    ),
                )
                self.assertEqual((result.findings, result.verdicts), ({}, {}))

    def test_the_late_load_refuses_a_density_its_own_context_does_not_report(
        self,
    ) -> None:
        # The late-script load opens a context of its own, so the page load's read-back says
        # nothing of it: opened plain here, and measured as the 150% it is not.
        engine = pass_shift.SHIFT_ENGINES[0]
        opened = Rendering(engine, "/clean.html", 853, 533, "light", "on")
        context = pass_engine.open_context(self.engines.browser(engine), opened)
        try:
            outcome = pass_late_load.measure_late_shift(
                context,
                _zoomed(engine, "/clean.html", 150),
                _SITE.base_url,
                timeout=TIMEOUT,
                prove=True,
            )
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: zoom 150%: the page reads 853x533 at density 1, "
                "asked for 853x533 at density 1.5",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        self.assertIsNone(outcome.verdict)


if __name__ == "__main__":
    unittest.main()
