"""Drive the pinned engines through Playwright: one rendering at a time, measured honestly.

Each rendering gets a fresh browser context, so no storage, cache or mode choice carries over
from the last one, and its emulation is set on the engine itself: the viewport, the color scheme,
no motion preference but on a page the targets file lists under `reduced_motion`
(`pass_reduced_motion`), scripting through the engine's own switch, forced colors
(`pass_forced_colors`), and the pixel density, which is 1 for every rendering but a zoomed one,
whose density is its zoom factor (`pass_zoom`). Then, in order:

1. **Load**, with every console error, uncaught page error, HTTP >= 400 response and failed
   request collected from the first byte (`pass_listeners`: a page with no file is excused its
   own expected 404, and nothing else), and, with scripts on, every Content Security Policy
   violation, through the collector `pass_csp` puts on the context before its page. A page
   whose script hands the browser on is measured where it lands, once that page has loaded
   (`pass_hand_off`, `pass_arrival`).
2. **Settle**: the layout signature is polled until it holds still for a quiet window. At `load`
   a scripted page can still be building itself, and an animation can still be moving. So
   before each poll every animation still running on the document's timeline, in the
   document or in any open shadow root, is brought to rest (`pass_motion`), and a paced or
   endless one is measured at rest, not in a pause.
3. **Reach the state**, for a rendering of one (`pass_states`): its actions run in order, then
   the page settles again. Its stored values were set on the context before the load.
4. **Read the emulation back** from inside the page, a zoomed rendering's density included,
   and forced colors in a run that renders them.
   Any disagreement with what was asked for is an instrument fault, and the rendering is not
   measured.
5. **Measure** the four layout detectors and the CSP detector, and take the per-element digest.
   Then, in a run that renders forced colors, probe the palette (`palette_faults`): its
   element is in the page a moment, so it waits for the readings, and a fault discards them.
   Then, in a run that keeps pictures, take this rendering's (`pass_screenshots`): after all
   it could perturb, before any plant it would show, and a failure is the rendering's fault.
6. **Prove** (with `--prove`): plant one fault per detector and read every detector again, the
   CSP plant last, so the policy it adds refuses nothing the page restyles while they are read.
   Steps 2 to 6 are one attempt: a page that hands on during any of them is measured, and
   proved, again where it lands.
7. **Load it again for late shifts** (Chromium, scripts on, never a state): in a context of its
   own, so the detectors above are neither slowed nor perturbed: see `pass_late_load`.

Each engine is launched by `pass_launch`, once for its whole run of renderings: Firefox with its
home redirected into the run's scratch folder, which `run_matrix` removes once the driver has
stopped, never letting a failed removal hide the run's own error, and every engine with what an
isolation (`pass_extension`) asks of it. `render` asks whatever was launched for its contexts
the same way, and an extension that did not load is the rendering's instrument fault.

Entry point assumptions: Playwright is importable (the repository's `browser` extra), and
`PLAYWRIGHT_BROWSERS_PATH` names the folder holding its pinned builds before `run_matrix` starts
Playwright, which reads it once at startup.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Sequence, Set
from dataclasses import replace
from functools import partial
from importlib import metadata
from pathlib import Path

import pass_csp
import pass_probe
from pass_arrival import measured_where_it_lands
from pass_bounds import rendering_bound
from pass_checks import (
    Observation,
    ProbeError,
    emulation_faults,
    findings_of,
    first_line,
    listener_plants_arrived,
    page_state_from,
    plant_took_from,
    plant_verdicts,
    poll_until,
    wait_until_settled,
)
from pass_digest import parse_digest
from pass_extension import NO_ISOLATION, Isolation
from pass_extension_launch import ExtensionFault, extra_bound
from pass_firefox_home import firefox_home_removed
from pass_forced_colors import emulation, forced_colors_faults, in_play, palette_faults
from pass_late_load import late_outcome, with_late_shift
from pass_launch import EngineError, Launched, launch
from pass_listeners import Listeners
from pass_motion import NO_MOTION, Motion, motion_from, tally
from pass_probe import MS_PER_SECOND, POLL_INTERVAL_SECONDS, pause, probe
from pass_reduced_motion import motion_preference
from pass_report import RenderingResult
from pass_screenshots import ScreenshotFault, discard_pictures, picture_bound, take
from pass_shift import NOT_MEASURED, LateShift
from pass_states import run_actions, state_for, storage_state
from pass_targets import Rendering, State, server_path
from pass_watchdog import Bounder, Watchdog
from pass_zoom import scale_factor, zoom_faults
from playwright.sync_api import (
    BrowserContext,
    Page,
    StorageState,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError

#: What a rendering's late-shift record says until its own load has run: never a zero.
_LATE_NOT_YET = LateShift(NOT_MEASURED, reason="the page load was not measured")

#: A browser that has not closed in this long has wedged.
CLOSE_BOUND_SECONDS = 60.0


def playwright_version() -> str:
    """The installed Playwright's version, as its package metadata records it."""
    return metadata.version("playwright")


def open_context(
    browser: Launched, rendering: Rendering, *, storage: StorageState | None = None
) -> BrowserContext:
    """A fresh context in exactly the state `rendering` asks for, holding `storage` if any.

    Raises:
        ExtensionFault: `browser` launches a context per call, and this one's extension did not
            load.
    """
    return browser.new_context(
        viewport={"width": rendering.width, "height": rendering.height},
        color_scheme="dark" if rendering.mode == "dark" else "light",
        reduced_motion=motion_preference(rendering),
        java_script_enabled=rendering.scripts == "on",
        device_scale_factor=scale_factor(rendering.zoom),
        forced_colors=emulation(rendering.forced_colors),
        storage_state=storage,
        service_workers="block",  # a route cannot see a page worker's fetches (browser_pass.md)
    )


def _faulted(rendering: Rendering, motion: Motion, *faults: str) -> RenderingResult:
    """A rendering that could not be measured honestly, with whatever motion it stilled first."""
    return RenderingResult(
        rendering,
        faults,
        findings={},
        verdicts={},
        digest={},
        late_shift=_LATE_NOT_YET,
        motion=motion,
    )


def measure(
    page: Page,
    listeners: Listeners,
    rendering: Rendering,
    base_url: str,
    *,
    timeout: float,
    prove: bool,
    state: State | None = None,
    forced_colors_run: bool = False,
    screenshots: Path | None = None,
) -> RenderingResult:
    """Load, settle, reach `state` if any, read back, measure and (optionally) prove.

    `forced_colors_run` says the run renders forced colors somewhere, so this page is held
    to the value `rendering` asks for, `none` included. `screenshots` is the folder the
    rendering's picture is written to (`pass_screenshots`), when the run keeps them.
    """
    try:
        page.goto(
            base_url + rendering.page,
            wait_until="load",
            timeout=timeout * MS_PER_SECOND,
        )
    except PlaywrightError as error:
        return _faulted(
            rendering, NO_MOTION, f"the page did not load: {first_line(error)}"
        )
    attempt = partial(
        _measured_once,
        page,
        listeners,
        rendering,
        timeout=timeout,
        prove=prove,
        state=state,
        forced_colors_run=forced_colors_run,
        screenshots=screenshots,
    )
    return measured_where_it_lands(
        page,
        listeners.trail,
        base_url,
        attempt,
        lambda fault: _faulted(rendering, NO_MOTION, fault),
        timeout=timeout,
        discarded=lambda made: discard_pictures(screenshots, made.pictures),
    )


def _measured_once(
    page: Page,
    listeners: Listeners,
    rendering: Rendering,
    *,
    timeout: float,
    prove: bool,
    state: State | None,
    forced_colors_run: bool,
    screenshots: Path | None,
) -> RenderingResult:
    """Settle, reach `state`, read back, measure, take the picture and, with `prove`, prove.

    One attempt, the proof inside it: a hand-off during the proof is followed as one during any
    other reading is, so no verdict is read from, or across, a document the page left.
    """
    fault, motion = _reach(page, state, timeout=timeout)
    if fault is not None:
        return _faulted(rendering, motion, fault)
    faults = emulation_faults(rendering, page_state_from(probe(page, "state")))
    faults += zoom_faults(page, rendering)
    faults += forced_colors_faults(page, rendering, in_play=forced_colors_run)
    if faults:
        return _faulted(rendering, motion, *faults)
    csp = pass_csp.findings(page, listeners.csp)
    before = listeners.observation(probe(page, "layout"), csp=csp)
    digest = parse_digest(probe(page, "digest"))
    # Only now, every reading taken and no plant in the page yet: a page's own observer
    # could see the probe's element.
    unforced = palette_faults(page, rendering, in_play=forced_colors_run)
    if unforced:
        return _faulted(rendering, motion, *unforced)
    try:
        # The picture too: after everything it could perturb, and before any plant it
        # would show.
        pictures = take(page, rendering, screenshots, timeout=timeout)
    except ScreenshotFault as untaken:
        return _faulted(rendering, motion, str(untaken))
    verdicts = (
        _prove(page, listeners, before, rendering, timeout=timeout) if prove else {}
    )
    return RenderingResult(
        rendering,
        (),
        findings_of(before),
        verdicts,
        digest,
        _LATE_NOT_YET,
        motion,
        pictures=pictures,
    )


def _reach(
    page: Page, state: State | None, *, timeout: float
) -> tuple[str | None, Motion]:
    """Settle the loaded page; for a `state`, run its actions and settle once more.

    Returns the fault that stops the rendering, if one does, and the motion stilled on the way:
    both settles' stillings sum, and what still ran is the second's (`pass_motion.tally`).
    """
    settled, motion = _settle(page, timeout=timeout)
    if not settled:
        return f"the layout was still changing after {timeout:g}s", motion
    if state is None:
        return None, motion
    fault = run_actions(page, state, timeout=timeout)
    if fault is not None:
        return fault, motion
    settled, after = _settle(page, timeout=timeout)
    if not settled:
        fault = (
            f"state {state.name}: the layout was still changing "
            f"{timeout:g}s after its actions"
        )
    return fault, tally(motion, after)


def _settle(page: Page, *, timeout: float) -> tuple[bool, Motion]:
    """Whether the layout held still for the quiet window, and the motion stilled on the way.

    Every read stills first, then signs: an animation that starts mid-settle is caught on the
    next poll, and a seek that moves a box changes the signature, so the window restarts.
    """
    motion = NO_MOTION

    def read() -> object:
        nonlocal motion
        motion = tally(motion, motion_from(probe(page, "stillMotion")))
        return probe(page, "signature")

    settled = wait_until_settled(
        read,
        pause=pause(page),
        clock=time.monotonic,
        # Read off the module now, not copied in at import: the live suites set a shorter
        # window there, and one place is the only place to set it.
        quiet=pass_probe.SETTLE_QUIET_SECONDS,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    )
    return settled, motion


def _prove(
    page: Page,
    listeners: Listeners,
    before: Observation,
    rendering: Rendering,
    *,
    timeout: float,
) -> dict[str, str]:
    """Plant one fault per detector, wait for the reported ones to arrive, and judge each."""
    took = plant_took_from(probe(page, "plant"))
    scripts_on = rendering.scripts == "on"
    poll_until(
        lambda: listener_plants_arrived(
            listeners.observation(_NO_LAYOUT), scripts_on=scripts_on
        ),
        pause=pause(page),
        clock=time.monotonic,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    )
    after = listeners.observation(probe(page, "layout"))
    # Last, once every other plant is read: its policy then refuses no restyle they could see.
    caught = pass_csp.prove(page, listeners.csp, timeout=timeout)
    return plant_verdicts(before, after, took, scripts_on=scripts_on, csp_caught=caught)


#: A layout record with nothing in it, for polling on the listeners alone.
_NO_LAYOUT = {
    "overflow": 0,
    "pastRightEdge": [],
    "hiddenRendered": [],
    "smallTargets": [],
}


def render(
    browser: Launched,
    rendering: Rendering,
    base_url: str,
    *,
    timeout: float,
    prove: bool,
    state: State | None = None,
    require_csp: bool = False,
    missing: bool = False,
    forced_colors_run: bool = False,
    screenshots: Path | None = None,
) -> RenderingResult:
    """One rendering in its own context, closed after it whatever happened, then late shifts.

    A rendering of a `state` has its stored values in that context, and no late-script load.
    With `require_csp`, a page load declaring no policy is a finding (`pass_csp`); a payload its
    CSP collector was sent that the listener never sends is the rendering's instrument fault.
    `missing` says the page has no file, so its own 404 is expected (`pass_listeners`).
    `forced_colors_run` says the run renders forced colors somewhere: both loads then hold
    their page to the value asked for. `screenshots` is the folder the page load writes its
    picture to; the late-script load, the same page in a second context, takes none.
    """
    try:
        context = open_context(
            browser, rendering, storage=storage_state(state, base_url)
        )
    except ExtensionFault as error:
        return _faulted(rendering, NO_MOTION, str(error))
    # Kept past the load, so a rendering refused by an error still names where it arrived.
    listeners: Listeners | None = None
    try:
        csp = pass_csp.watch(context, rendering, base_url, require_csp=require_csp)
        page = pass_csp.open_page(context, csp)
        listeners = Listeners(
            page, base_url, csp, missing=rendering.page if missing else None
        )
        result = measure(
            page,
            listeners,
            rendering,
            base_url,
            timeout=timeout,
            prove=prove,
            state=state,
            forced_colors_run=forced_colors_run,
            screenshots=screenshots,
        )
    except pass_csp.CspWatchError as error:
        result = _faulted(rendering, NO_MOTION, pass_csp.csp_fault(error))
    except ProbeError as error:
        fault = f"the probe's record could not be read: {error}"
        result = _faulted(rendering, NO_MOTION, fault)
    except PlaywrightError as error:
        fault = f"the page could not be read: {first_line(error)}"
        result = _faulted(rendering, NO_MOTION, fault)
    finally:
        context.close()
    if listeners is not None:
        result = replace(result, arrived=listeners.trail.arrived(base_url))
    if result.faults:
        return result  # not measured, and neither is anything a second load would show
    late = late_outcome(
        partial(open_context, browser, rendering),
        rendering,
        base_url,
        timeout=timeout,
        prove=prove,
        forced_colors_run=forced_colors_run,
    )
    return with_late_shift(result, late)


def run_matrix(
    renderings: Sequence[Rendering],
    base_url: str,
    *,
    timeout: float,
    prove: bool,
    scratch: Path,
    progress: Callable[[RenderingResult], None],
    watchdog: Bounder | None = None,
    states: Sequence[State] = (),
    require_csp: bool = False,
    missing_pages: Set[str] = frozenset(),
    isolation: Isolation = NO_ISOLATION,
    screenshots: Path | None = None,
) -> tuple[dict[str, str], list[RenderingResult]]:
    """Every rendering, one browser launch per engine; returns each engine's version too.

    A rendering naming a state is reached in that state, found in `states` by name. With
    `require_csp`, a page load whose markup declares no policy is a finding. A rendering whose
    page's server path is in `missing_pages` has no file, so its own 404 is expected. Each
    engine is launched with `isolation`; one with an extension launches once per context, so
    its version is read once its renderings have run. With a `screenshots` folder, each
    measured rendering's picture is written there, and its bound covers that step.

    Each rendering, and each browser's close, runs inside `watchdog`'s bound (by default one
    that abandons the run), because the probe's `evaluate` and every `close` take no timeout.
    """
    bounder = watchdog or Watchdog()
    by_name = {state.name: state for state in states}
    # Once any rendering is active, every one is held to its value, `none` included.
    forced_colors_run = in_play(renderings)
    versions: dict[str, str] = {}
    results: list[RenderingResult] = []
    # The home is removed once every browser and the driver have stopped. Only a Firefox
    # launch makes one, a launch that failed included: for a run without one it does nothing.
    with (
        firefox_home_removed(scratch, EngineError),
        sync_playwright() as playwright,
    ):
        for engine, group in itertools.groupby(renderings, key=lambda r: r.engine):
            browser = launch(
                playwright,
                engine,
                scratch=scratch,
                timeout=timeout,
                isolation=isolation.serving(base_url),
            )
            try:
                for rendering in group:
                    state = state_for(rendering, by_name)
                    bound = (
                        rendering_bound(timeout, state)
                        + extra_bound(browser, timeout)
                        + picture_bound(screenshots, timeout)
                    )
                    with bounder.bound(bound, f"rendering {rendering.label}"):
                        result = render(
                            browser,
                            rendering,
                            base_url,
                            timeout=timeout,
                            prove=prove,
                            state=state,
                            require_csp=require_csp,
                            missing=server_path(rendering.page) in missing_pages,
                            forced_colors_run=forced_colors_run,
                            screenshots=screenshots,
                        )
                    progress(result)
                    results.append(result)
                versions[engine] = browser.version
            finally:
                with bounder.bound(CLOSE_BOUND_SECONDS, f"closing {engine}"):
                    browser.close()
    return versions, results
