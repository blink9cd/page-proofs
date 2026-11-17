"""Grouped suite: the live boundary for forced colors (the emulation, in the pinned engines).

Forced colors is asked of the browser context, and only a real engine can say whether it
honors that. So these tests ask a real page in Chromium, Firefox, and WebKit both halves of
the guard, for both values, scripts on and off, beside a read of their own: the color the
page's own author-colored text computes to. They measure and prove an active rendering in each
engine that forces a palette, and pin that the pinned WebKit, which matches the media query
and forces nothing, is refused; open a context without the emulation and measure it as
`active`, and the reverse, to show the guard refusing each, in the page load and in the
late-script load; hold the palette probe to a hostile page, to breaking none of its policy,
and to leaving no element behind; and record what each engine does to the paint.
`_live_fixtures.py` holds the setup the live suites share.
"""

# gate-serves: none (its own samples/site, gated with its tool)

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's src/ and the
# shared loopback server on sys.path for every import after it.
from _live_fixtures import TIMEOUT, LiveSite, SharedEngines

import unittest

import pass_engine
import pass_forced_colors
import pass_late_load
import pass_report
import pass_shift
from pass_probe import MS_PER_SECOND
from pass_targets import ENGINES, SCRIPTS, Rendering
from playwright.sync_api import Error as PlaywrightError

#: The engine launches this module may make (`LiveSite` fails it past them): one browser per
#: engine, shared by every test here.
_LAUNCH_BUDGET = {"chromium": 1, "firefox": 1, "webkit": 1}
_SITE = LiveSite(launch_budget=_LAUNCH_BUDGET)

#: What the page is asked for itself, sharing nothing with either of the tool's expressions:
#: the color its own paragraph computes to, an author color only a forced palette replaces.
_READ = '() => getComputedStyle(document.querySelector("p")).color'

#: The color the page below asks of its text.
_AUTHOR_TEXT = "rgb(0, 0, 200)"

#: A page whose author colors a forced palette would replace: a red ground, blue text.
_COLORED = (
    "data:text/html,<!doctype html><title>colored</title>"
    "<body style='background:rgb(200,0,0);color:rgb(0,0,200)'><p>text</p>"
)

#: A page set against the probe: a policy refusing everything but its own style sheet, named
#: by its nonce, so no inline style the probe could add is admitted. The sheet tells every
#: element to keep its colors and to be red, as loudly as a page can.
_HOSTILE = (
    "data:text/html,<!doctype html><title>hostile</title>"
    "<meta http-equiv='Content-Security-Policy' "
    "content=\"default-src 'none'; style-src 'nonce-hostile'\">"
    "<style nonce='hostile'>*{forced-color-adjust:none !important;"
    "color:rgb(255,0,0) !important}</style>"
    "<body><p>text</p>"
)

#: What the hostile page's own sheet makes its text: proof the policy admitted it.
_HOSTILE_TEXT = "rgb(255, 0, 0)"

#: Starts keeping every policy violation the page reports, from then on.
_WATCH_VIOLATIONS = """() => {
  window.violations = [];
  document.addEventListener("securitypolicyviolation", (event) => {
    window.violations.push(event.violatedDirective);
  });
}"""

#: The violations kept, read once any the probe caused has been dispatched: the event is
#: queued as a task, so a timer set after it runs after it.
_VIOLATIONS = """() => new Promise((resolve) => {
  setTimeout(() => resolve(window.violations), 0);
})"""

#: What the hostile page's policy refuses: an inline style attribute, which no nonce names.
_BREAK_POLICY = '() => document.body.setAttribute("style", "color: rgb(0, 0, 255)")'

#: The engines that report a policy violation as the event this suite watches for.
_REPORTS_VIOLATIONS = ("chromium", "firefox")

#: A page whose script makes every computed-style read throw, the probe's own included.
_THROWING = (
    "data:text/html,<!doctype html><title>throwing</title><body><p>text</p>"
    "<script>window.getComputedStyle = () => { throw new Error('no style'); };</script>"
)

#: The colors the colored page's text and its ground compute to.
_PALETTE = """() => [
  getComputedStyle(document.querySelector("p")).color,
  getComputedStyle(document.body).backgroundColor,
]"""

#: How many elements a page holds, the probe's transient one included while it is there.
_ELEMENTS = '() => document.querySelectorAll("*").length'

#: The engines that force a palette under the emulation, as measured on the pinned builds:
#: an author color is replaced, and the paint changes. WebKit matches the media query, and
#: computes and paints the author's colors all the same, so the guard refuses its `active`.
_FORCES = {"chromium": True, "firefox": True, "webkit": False}

_NOT_REPLACED = "forced-colors: the query matches but an author color was not replaced"


def _palette_faults(engine: str, value: str) -> list[str]:
    """What the guard's palette half says of `value` in `engine`, on the pinned builds."""
    return [] if value == "none" or _FORCES[engine] else [_NOT_REPLACED]


def _rendering(
    engine: str, forced_colors: str, *, scripts: str = "on", page: str = "/clean.html"
) -> Rendering:
    """`page` in `engine` at a laptop window, light, with `forced_colors`."""
    return Rendering(
        engine, page, 1280, 800, "light", scripts, forced_colors=forced_colors
    )


def setUpModule() -> None:  # noqa: N802 - unittest's own hook name
    """Point Playwright at the pinned builds and serve the sample site for the whole module."""
    _SITE.start()
    unittest.addModuleCleanup(_SITE.stop)


class ForcedColorsLiveTests(unittest.TestCase):
    """Forced colors in every engine: read back, measured, proved, and refused when not taken."""

    engines = SharedEngines()

    @classmethod
    def setUpClass(cls) -> None:
        """Start the class's driver; `setUpModule` has already pointed it at the builds."""
        cls.engines.start()
        cls.addClassCleanup(cls.engines.stop)

    def _guard(
        self, opened: Rendering, url: str
    ) -> tuple[object, list[str], list[str]]:
        """A page at `url` in `opened`'s context: its own read, and the guard's two halves."""
        context = pass_engine.open_context(self.engines.browser(opened.engine), opened)
        try:
            page = context.new_page()
            page.goto(url, timeout=TIMEOUT * MS_PER_SECOND)
            query = pass_forced_colors.forced_colors_faults(page, opened, in_play=True)
            palette = pass_forced_colors.palette_faults(page, opened, in_play=True)
            return page.evaluate(_READ), query, palette
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()

    def test_each_value_reads_back_in_every_engine_scripts_on_and_off(self) -> None:
        for engine in ENGINES:
            for value in pass_forced_colors.FORCED_COLORS:
                # With scripts off too: both halves are the driver's own evaluation.
                for scripts in SCRIPTS:
                    with self.subTest(engine=engine, value=value, scripts=scripts):
                        own, query, palette = self._guard(
                            _rendering(engine, value, scripts=scripts), _COLORED
                        )
                        # Every engine matches the media query as asked, WebKit included.
                        self.assertEqual(query, [])
                        # The suite's own read: the page's author color stands, or does not.
                        forced = value == "active" and _FORCES[engine]
                        self.assertIs(own != _AUTHOR_TEXT, forced)
                        self.assertEqual(palette, _palette_faults(engine, value))

    def _palette(self, engine: str, mode: str) -> object:
        """The text and ground colors the colored page computes to, forced, in `mode`."""
        opened = Rendering(engine, "/", 1280, 800, mode, "on", forced_colors="active")
        context = pass_engine.open_context(self.engines.browser(engine), opened)
        try:
            page = context.new_page()
            page.goto(_COLORED, timeout=TIMEOUT * MS_PER_SECOND)
            return page.evaluate(_PALETTE)
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()

    def test_chromium_s_palette_follows_the_mode_and_firefox_s_does_not(self) -> None:
        # What the doc says of the two emulated palettes: the guard never names a palette
        # color, and this is why it must not.
        black, white = "rgb(0, 0, 0)", "rgb(255, 255, 255)"
        self.assertEqual(self._palette("chromium", "light"), [black, white])
        self.assertEqual(self._palette("chromium", "dark"), [white, black])
        self.assertEqual(
            self._palette("firefox", "light"), self._palette("firefox", "dark")
        )

    def test_a_hostile_page_cannot_turn_the_palette_probe(self) -> None:
        # A policy refusing everything, and rules telling every element to keep its colors:
        # the probe's own important declarations outrank them, in both directions.
        for engine in ENGINES:
            for value in pass_forced_colors.FORCED_COLORS:
                with self.subTest(engine=engine, value=value):
                    own, query, palette = self._guard(
                        _rendering(engine, value), _HOSTILE
                    )
                    # The page's own sheet applied: the policy is hostile, not broken.
                    self.assertEqual(own, _HOSTILE_TEXT)
                    self.assertEqual(query, [])
                    self.assertEqual(palette, _palette_faults(engine, value))

    def test_the_palette_probe_breaks_no_policy_of_the_page_s(self) -> None:
        # Set through the CSSOM, which no policy governs: so a page refusing every inline
        # style, its own sheet admitted by nonce, reports nothing while the probe runs.
        for engine in _REPORTS_VIOLATIONS:
            for value in pass_forced_colors.FORCED_COLORS:
                with self.subTest(engine=engine, value=value):
                    opened = _rendering(engine, value)
                    context = pass_engine.open_context(
                        self.engines.browser(engine), opened
                    )
                    # The shared browser outlives this test, so its context must not.
                    self.addCleanup(context.close)
                    page = context.new_page()
                    page.goto(_HOSTILE, timeout=TIMEOUT * MS_PER_SECOND)
                    page.evaluate(_WATCH_VIOLATIONS)
                    pass_forced_colors.palette_faults(page, opened, in_play=True)
                    self.assertEqual(page.evaluate(_VIOLATIONS), [])
                    # The watch is live: an inline style attribute is refused, and reported.
                    page.evaluate(_BREAK_POLICY)
                    self.assertNotEqual(page.evaluate(_VIOLATIONS), [])

    def test_the_palette_probe_leaves_no_element_behind(self) -> None:
        for engine in ENGINES:
            for url, throws in ((_COLORED, False), (_THROWING, True)):
                with self.subTest(engine=engine, throws=throws):
                    opened = _rendering(engine, "none")
                    context = pass_engine.open_context(
                        self.engines.browser(engine), opened
                    )
                    # The shared browser outlives this test, so its context must not.
                    self.addCleanup(context.close)
                    page = context.new_page()
                    page.goto(url, timeout=TIMEOUT * MS_PER_SECOND)
                    before = page.evaluate(_ELEMENTS)
                    if throws:
                        # The read throws inside the page, and the element still goes.
                        with self.assertRaisesRegex(PlaywrightError, "no style"):
                            pass_forced_colors.palette_faults(
                                page, opened, in_play=True
                            )
                    else:
                        faults = pass_forced_colors.palette_faults(
                            page, opened, in_play=True
                        )
                        self.assertEqual(faults, [])
                    self.assertEqual(page.evaluate(_ELEMENTS), before)

    def test_an_active_rendering_is_measured_proved_and_compared_where_it_is_forced(
        self,
    ) -> None:
        results: list[pass_report.RenderingResult] = []
        forcing = [engine for engine in ENGINES if _FORCES[engine]]
        for engine in forcing:
            with self.subTest(engine=engine):
                result = self.engines.render(
                    _rendering(engine, "active"),
                    _SITE.base_url,
                    prove=True,
                    forced_colors_run=True,
                )
                results.append(result)
                self.assertEqual((result.faults, result.findings), ((), {}))
                verdicts = dict(result.verdicts)
                # The late-script load runs emulated as well, where an engine reports shifts.
                shifts_seen = engine in pass_shift.SHIFT_ENGINES
                self.assertEqual(
                    verdicts.pop("late_shift"),
                    "caught" if shifts_seen else pass_shift.NOT_MEASURED,
                )
                # Every planted fault is caught: the detectors fire in an active rendering.
                self.assertEqual(set(verdicts.values()), {"caught"})
        comparisons = pass_report.cross_engine(results, reference=forcing[0])
        self.assertEqual(
            [(c.other, c.key[-1]) for c in comparisons],
            [(engine, "active") for engine in forcing[1:]],
        )

    def test_an_engine_that_forces_no_palette_is_refused_its_active_rendering(
        self,
    ) -> None:
        # The pinned WebKit matches the media query and replaces no color, so its active
        # rendering was never in the mode: measured, then discarded as an instrument fault.
        for engine in (engine for engine in ENGINES if not _FORCES[engine]):
            with self.subTest(engine=engine):
                result = self.engines.render(
                    _rendering(engine, "active"),
                    _SITE.base_url,
                    prove=True,
                    forced_colors_run=True,
                )
                self.assertEqual(result.faults, (_NOT_REPLACED,))
                self.assertEqual((result.findings, result.verdicts), ({}, {}))
                self.assertEqual(pass_report.exit_code([result]), 2)

    def test_a_none_rendering_is_clean_in_every_engine_with_the_axis_in_play(
        self,
    ) -> None:
        # WebKit among them: what it cannot render is `active`, and its `none` is honest.
        for engine in ENGINES:
            with self.subTest(engine=engine):
                result = self.engines.render(
                    _rendering(engine, "none"), _SITE.base_url, forced_colors_run=True
                )
                self.assertEqual((result.faults, result.findings), ((), {}))

    def test_a_detector_finds_a_page_s_own_fault_in_an_active_rendering(self) -> None:
        for engine in (engine for engine in ENGINES if _FORCES[engine]):
            with self.subTest(engine=engine):
                result = self.engines.render(
                    _rendering(engine, "active", page="/faulty.html"), _SITE.base_url
                )
                self.assertEqual(result.faults, ())
                (found,) = result.findings["small_target"]
                self.assertTrue(found.endswith(" 16x16"), found)

    def _measured_as(self, asked: Rendering, opened: Rendering) -> tuple[str, ...]:
        """The faults of measuring `asked` in a context opened for `opened`, with the axis in play."""
        context = pass_engine.open_context(self.engines.browser(asked.engine), opened)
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
                forced_colors_run=True,
            )
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()
        self.assertEqual((result.findings, result.verdicts), ({}, {}))
        return result.faults

    def test_a_context_without_the_emulation_measured_as_active_is_a_fault(
        self,
    ) -> None:
        for engine in ENGINES:
            with self.subTest(engine=engine):
                faults = self._measured_as(
                    _rendering(engine, "active"), _rendering(engine, "none")
                )
                self.assertEqual(
                    faults, ("forced-colors reads none, asked for active",)
                )

    def test_a_context_with_the_emulation_measured_as_none_is_a_fault(self) -> None:
        for engine in ENGINES:
            with self.subTest(engine=engine):
                faults = self._measured_as(
                    _rendering(engine, "none"), _rendering(engine, "active")
                )
                self.assertEqual(
                    faults, ("forced-colors reads active, asked for none",)
                )

    def test_the_late_load_refuses_an_emulation_its_own_context_does_not_report(
        self,
    ) -> None:
        # The late-script load opens a context of its own: opened here without the
        # emulation, and measured as the active rendering it is not.
        engine = pass_shift.SHIFT_ENGINES[0]
        context = pass_engine.open_context(
            self.engines.browser(engine), _rendering(engine, "none")
        )
        try:
            outcome = pass_late_load.measure_late_shift(
                context,
                _rendering(engine, "active"),
                _SITE.base_url,
                timeout=TIMEOUT,
                prove=True,
                forced_colors_run=True,
            )
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()
        self.assertEqual(
            outcome.faults, ("late_shift: forced-colors reads none, asked for active",)
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)
        self.assertIsNone(outcome.verdict)

    def _shot(self, engine: str, forced_colors: str, scripts: str) -> bytes:
        """A screenshot of the colored page in `engine` with `forced_colors` and `scripts`."""
        context = pass_engine.open_context(
            self.engines.browser(engine),
            _rendering(engine, forced_colors, scripts=scripts),
        )
        try:
            page = context.new_page()
            page.goto(_COLORED, timeout=TIMEOUT * MS_PER_SECOND)
            return page.screenshot(timeout=TIMEOUT * MS_PER_SECOND)
        finally:
            # The shared browser outlives this test, so its context must not.
            context.close()

    def test_which_engines_repaint_under_the_emulation_is_as_recorded(self) -> None:
        # The guard reads a computed color, never the paint. This pins what the doc says of
        # each pinned build, scripts on and off, so a build that starts or stops repainting
        # fails here.
        for engine in ENGINES:
            for scripts in SCRIPTS:
                with self.subTest(engine=engine, scripts=scripts):
                    plain = self._shot(engine, "none", scripts)
                    # The control: the same page twice is the same bytes, so a difference
                    # below is the emulation's doing.
                    self.assertEqual(plain, self._shot(engine, "none", scripts))
                    repainted = plain != self._shot(engine, "active", scripts)
                    self.assertIs(repainted, _FORCES[engine])


if __name__ == "__main__":
    unittest.main()
