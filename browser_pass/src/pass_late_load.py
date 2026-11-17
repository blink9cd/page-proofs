"""The late-script layout-shift detector's own load: every script held until the page has painted.

Whether a page visibly moves when its scripts upgrade it is a race. On a fast connection the
scripts usually arrive before the first paint and nothing moves; on a slow one the reader sees the
page, then sees it jump. An ordinary load therefore reads zero on the very page that jumps, and
throttling the network only makes the race likelier to go one way. This load decides it instead:

1. **Hold** every script request the page makes, letting everything else through
   (`pass_late_hold`).
2. **Release** them once the page has painted, or at once when a held script is one the page
   cannot paint without (`blocking="render"`, or a classic script in `<head>`), since no paint
   will come until it runs. The release time is marked inside the page. A page whose released
   script hands the browser on is held and released again in the page it lands on, which is
   the page measured (`pass_hand_off`).
3. **Wait** until the page is presentable (painted, then in its own fonts), which the page
   marks from its frames, not from its main thread: on a loaded machine the layout can be
   loaded and still before a frame has even shown it. A page refused whatever comes is not
   waited for.
4. **Settle** on the layout signature, then **read the emulation back**: this load's context
   is a second one, so its motion preference (`pass_reduced_motion`), a zoomed rendering's size
   and density, and forced colors where a run renders them, are read from this page as they
   were from the first (`pass_zoom.zoom_faults`, `pass_forced_colors.forced_colors_faults`),
   and a disagreement is this load's fault. The
   forced palette itself is probed later (`palette_faults`), once the record below and the
   CSP findings are read and before the plant, since its element is in the page a moment.
   Then **read** every layout shift a buffered observer,
   installed before any of the page's own code, recorded after the release, or after the
   page became presentable, when that came later. Unlike the page-load settle it stills only
   motion provably layout-inert (`_settled`, `pass_inert`): seeking an animation that moves
   layout would itself record a layout shift, charged to the scripts. So a page whose motion
   not provably layout-inert never pauses for the quiet window is refused here as never
   settling.
5. **Prove** (with `--prove`): plant a box, move it two frames later, and require the move to be
   reported above the threshold.

It runs in a context of its own, after the page-load detectors have finished with theirs, so they
are neither slowed nor perturbed. The verdicts are `pass_shift`'s. The caller may watch this
context for CSP violations too (`pass_csp`): what it reports is read once the load is measured,
before its plant, and the caller merges it with what the page load found, through
`with_late_shift`, which joins this load's outcome to the page load's result.

`late_outcome` is the page load's way in: it opens that context, or says why the rendering
gets no such load.

Entry point assumptions: Playwright is importable (the repository's `browser` extra); the caller opens
the context in the rendering's state, closes it after the load, and runs this only where
`pass_shift.not_measured` says the rendering is measured.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial

import pass_csp
import pass_inert
import pass_probe
from pass_checks import (
    CSP_VIOLATION,
    ProbeError,
    first_line,
    merged_findings,
    page_state_from,
    poll_until,
    wait_until_settled,
)
from pass_arrival import HandedOn, attempted_in
from pass_extension_launch import ExtensionFault
from pass_forced_colors import forced_colors_faults, palette_faults
from pass_hand_off import hand_off_fault
from pass_late_hold import ScriptHold, released_where_it_lands
from pass_motion import NO_MOTION, Motion, motion_from, tally
from pass_reduced_motion import motion_preference_faults
from pass_probe import (
    MS_PER_SECOND,
    POLL_INTERVAL_SECONDS,
    init_script,
    pause,
    probe,
)
from pass_report import RenderingResult
from pass_shift import (
    LATE_SHIFT,
    MEASURED,
    NOT_MEASURED,
    LateShift,
    awaits_presentable,
    late_findings,
    names_plant,
    not_measured,
    plant_verdict,
    record_faults,
    shift_record_from,
)
from pass_targets import Rendering
from pass_zoom import zoom_faults
from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import Error as PlaywrightError


@dataclass(frozen=True)
class LateOutcome:
    """What the late-script load produced: its record, faults, plant's verdict, CSP findings."""

    late: LateShift
    faults: tuple[str, ...] = ()
    verdict: str | None = None
    #: The CSP violations this load reported, one line each, read before its plant.
    csp: tuple[str, ...] = ()
    #: What its settle stilled or left running (`_settled`), kept when the settle ran out.
    motion: Motion = NO_MOTION


def with_late_shift(result: RenderingResult, outcome: LateOutcome) -> RenderingResult:
    """`result` joined with its late-script load: record, findings, faults, verdict and motion.

    Both loads watch for CSP violations, so what each found is combined, never overwritten.
    What the page load alone holds, its picture among it, stays as it was.
    """
    late = {LATE_SHIFT: late_findings(outcome.late), CSP_VIOLATION: outcome.csp}
    verdict = {LATE_SHIFT: outcome.verdict} if outcome.verdict else {}
    return replace(
        result,
        faults=result.faults + outcome.faults,
        findings=merged_findings(result.findings, late),
        verdicts={**result.verdicts, **verdict},
        late_shift=outcome.late,
        late_motion=outcome.motion,
    )


def late_outcome(
    open_late: Callable[[], BrowserContext],
    rendering: Rendering,
    base_url: str,
    *,
    timeout: float,
    prove: bool,
    forced_colors_run: bool,
) -> LateOutcome:
    """The late-script load in a context `open_late` opens, or why this rendering gets none.

    The context is closed after the load, whatever happened. One whose extension did not load
    (`pass_extension_launch.ExtensionFault`) is this load's fault.
    """
    skipped = not_measured(rendering)
    if skipped is not None:
        return LateOutcome(skipped, verdict=skipped.status if prove else None)
    try:
        context = open_late()
    except ExtensionFault as error:
        fault = f"{LATE_SHIFT}: {error}"
        return LateOutcome(LateShift(NOT_MEASURED, reason=fault), (fault,))
    try:
        csp = pass_csp.watch(context, rendering, base_url)
        return measure_late_shift(
            context,
            rendering,
            base_url,
            timeout=timeout,
            prove=prove,
            csp=csp,
            forced_colors_run=forced_colors_run,
        )
    finally:
        context.close()


def _faulted(*faults: str, motion: Motion = NO_MOTION) -> LateOutcome:
    """A late-script load that could not be measured honestly, and the motion it stilled.

    Each of `faults` is reported, named as this load's; the first is the record's reason.
    """
    texts = tuple(f"late_shift: {fault}" for fault in faults)
    return LateOutcome(LateShift(NOT_MEASURED, reason=texts[0]), texts, motion=motion)


def measure_late_shift(
    context: BrowserContext,
    rendering: Rendering,
    base_url: str,
    *,
    timeout: float,
    prove: bool,
    csp: pass_csp.CspWatch = pass_csp.UNWATCHED,
    forced_colors_run: bool = False,
) -> LateOutcome:
    """Load `rendering` with its scripts held until the first paint, and read what moved after.

    `csp` is what the caller installed on `context` to watch its Content Security Policy.
    `forced_colors_run` says the run renders forced colors somewhere, so this page is held
    to the value `rendering` asks for, `none` included.

    A page whose script hands the browser on is measured where it lands (`pass_hand_off`).
    A record of the wrong shape, or a read the page refused, is this load's fault rather than
    an error that ends the run; so is a page that handed on more than once, or off the served
    site, whatever else the load found.
    """
    context.add_init_script(init_script("watchShifts"))
    page = pass_csp.open_page(context, csp)
    hold = ScriptHold()
    page.route("**/*", hold.route)
    page.on("load", hold.trail.saw_load)
    try:
        outcome = _measure_held(
            page,
            hold,
            rendering,
            base_url,
            csp,
            timeout=timeout,
            prove=prove,
            forced_colors_run=forced_colors_run,
        )
    except ProbeError as error:
        outcome = _faulted(f"the probe's record could not be read: {error}")
    except PlaywrightError as error:
        outcome = _faulted(f"the page could not be read: {first_line(error)}")
    hops = hand_off_fault(hold.trail, base_url)
    return outcome if hops is None else _faulted(hops, motion=outcome.motion)


def _measure_held(
    page: Page,
    hold: ScriptHold,
    rendering: Rendering,
    base_url: str,
    csp: pass_csp.CspWatch,
    *,
    timeout: float,
    prove: bool,
    forced_colors_run: bool,
) -> LateOutcome:
    """Load the page with `hold` on its scripts, through any hand-off, and measure it."""
    try:
        page.goto(
            base_url + rendering.page,
            wait_until="commit",
            timeout=timeout * MS_PER_SECOND,
        )
    except PlaywrightError as error:
        return _faulted(f"the page did not load: {first_line(error)}")
    measured = partial(
        _measure_released,
        page,
        rendering=rendering,
        csp=csp,
        timeout=timeout,
        prove=prove,
        forced_colors_run=forced_colors_run,
    )
    while True:
        held, fault = released_where_it_lands(page, hold, base_url, timeout=timeout)
        if fault is not None:
            return _faulted(fault)
        # The document whose release was marked: a reading made once the page asked for a
        # later one is not trusted, and that page, its scripts still held, is followed.
        document = hold.released_through
        try:
            outcome, stayed = attempted_in(
                document, hold.trail, partial(measured, held)
            )
        except HandedOn:
            continue
        if stayed:
            return outcome


def _measure_released(
    page: Page,
    held: list[str],
    *,
    rendering: Rendering,
    csp: pass_csp.CspWatch,
    timeout: float,
    prove: bool,
    forced_colors_run: bool,
) -> LateOutcome:
    """Measure the page whose scripts `held` were released, once it has loaded.

    The caller measures it again where it lands when the page asked for a newer document
    meanwhile (`pass_arrival.attempted_in`): its scripts are still held, so it is followed rather
    than its predecessor's reading trusted.
    """
    try:
        page.wait_for_load_state("load", timeout=timeout * MS_PER_SECOND)
    except PlaywrightError as error:
        return _faulted(f"the page did not finish loading: {first_line(error)}")
    return _measure_loaded(
        page,
        held,
        rendering,
        csp,
        timeout=timeout,
        prove=prove,
        forced_colors_run=forced_colors_run,
    )


def _measure_loaded(
    page: Page,
    held: list[str],
    rendering: Rendering,
    csp: pass_csp.CspWatch,
    *,
    timeout: float,
    prove: bool,
    forced_colors_run: bool,
) -> LateOutcome:
    """Measure the loaded page whose scripts `held` were released: presentable, settled, read."""
    if not _wait_until_presentable(page, held, timeout=timeout):
        return _faulted(
            f"the page had not painted in its own fonts after {timeout:g}s, so a face "
            "swapping in later cannot be told from a late script"
        )
    settled, motion = _settled(page, timeout=timeout)
    if not settled:
        return _faulted(
            f"the layout was still changing after {timeout:g}s", motion=motion
        )
    untaken = _emulation_faults(page, rendering, forced_colors_run)
    if untaken:
        return _faulted(*untaken, motion=motion)
    record = shift_record_from(probe(page, "lateShifts", heldUrls=held))
    faults = record_faults(record)
    if faults:
        late = LateShift(NOT_MEASURED, reason=faults[0])
        return LateOutcome(late, tuple(faults), motion=motion)
    late = LateShift(MEASURED, shifts=record.shifts)
    unforced = partial(palette_faults, page, rendering, in_play=forced_colors_run)
    outcome = _measured(page, late, held, csp, unforced, timeout=timeout, prove=prove)
    return replace(outcome, motion=motion)


def _emulation_faults(
    page: Page, rendering: Rendering, forced_colors_run: bool
) -> list[str]:
    """Each way this load's own page disagrees with the emulation `rendering` asks for.

    The page load read its context back; this one is another, opened from the same options,
    and nothing is trusted because it was asked for.
    """
    reads_reduce = page_state_from(probe(page, "state")).reduced_motion
    return [
        *motion_preference_faults(reads_reduce, rendering),
        *zoom_faults(page, rendering),
        *forced_colors_faults(page, rendering, in_play=forced_colors_run),
    ]


def _measured(
    page: Page,
    late: LateShift,
    held: list[str],
    csp: pass_csp.CspWatch,
    unforced: Callable[[], list[str]],
    *,
    timeout: float,
    prove: bool,
) -> LateOutcome:
    """A measured load's outcome: its CSP findings read first, then its plant's verdict.

    A payload the collector was sent that its listener never sends is a fault, never a finding.
    Between the two, `unforced` probes the palette (`pass_forced_colors.palette_faults`) and
    answers with each fault: its element is one a page's own observer could see, so it comes
    only once the shift record and the CSP findings are read, and before any plant. A fault
    there is this load's, and nothing it read is counted.
    """
    try:
        found = pass_csp.violations(csp)
    except pass_csp.CspWatchError as error:
        fault = pass_csp.csp_fault(error)
        return LateOutcome(LateShift(NOT_MEASURED, reason=fault), (fault,))
    faults = unforced()
    if faults:
        return _faulted(*faults)
    verdict = _prove(page, held, timeout=timeout) if prove else None
    return LateOutcome(late, verdict=verdict, csp=found)


def _wait_until_presentable(page: Page, held: list[str], *, timeout: float) -> bool:
    """Wait until the page's record no longer awaits its presentable moment; False on timeout.

    That moment (painted, then in its own fonts) is marked by the page's frames, which a
    loaded machine can leave behind its main thread: measured with frames stalled at `load`,
    the layout was loaded and still while the timeline held no paint at all, and the page
    became presentable as soon as frames resumed. Read before then, its record refuses as
    never painted in its own fonts a page that was a moment from it. A record refused
    whatever comes is not waited on, so its own fault is reported at once.
    """

    def arrived() -> bool:
        record = shift_record_from(probe(page, "lateShifts", heldUrls=held))
        return not awaits_presentable(record)

    return poll_until(
        arrived,
        pause=pause(page),
        clock=time.monotonic,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    )


def _settled(page: Page, *, timeout: float) -> tuple[bool, Motion]:
    """Whether the layout holds still for the quiet window, and the motion stilled on the way.

    Each read first stills provably layout-inert motion alone: an animation naming at least one
    property, every one of them in the class `LAYOUT_INERT_PROPERTIES` in
    `page_probe_motion.js` holds: a CSS animation's names read, over a DevTools session, from
    the `@keyframes` rule Chromium's style resolver applies to it (`pass_inert`), since its
    `getKeyframes()` leaves custom properties out. A seek of it moves no layout, so the Layout
    Instability API reports nothing for it and the scripts are charged with nothing, while left
    running, an endless transform changes the signature every frame and the page never
    settles. Any other animation, and one whose names are unknown, is left running, since a
    seek that moved layout would be a shift charged to the scripts. So a page whose layout
    never stops moving is still refused, as a reader would feel it move.
    """
    motion = NO_MOTION
    session = pass_inert.open_session(page)

    def read() -> object:
        nonlocal motion
        still = pass_inert.still_inert(page, session)
        motion = tally(motion, motion_from(still))
        return probe(page, "signature")

    try:
        settled = wait_until_settled(
            read,
            pause=pause(page),
            clock=time.monotonic,
            # Read off the module now, not copied in at import, so a window set on pass_probe
            # (the live suites set a shorter one) reaches this settle as well.
            quiet=pass_probe.SETTLE_QUIET_SECONDS,
            within=timeout,
            interval=POLL_INTERVAL_SECONDS,
        )
    finally:
        # However the settle ended, a read that failed included, the session ends with it.
        pass_inert.close_session(session)
    return settled, motion


def _prove(page: Page, held: list[str], *, timeout: float) -> str:
    """Plant a shift, wait for it to be reported, and judge whether the detector caught it."""
    if probe(page, "plantShift") is not True:
        return plant_verdict(took=False, moved=False, after=LateShift(MEASURED))

    def reported() -> LateShift:
        record = shift_record_from(probe(page, "lateShifts", heldUrls=held))
        return LateShift(MEASURED, shifts=record.shifts)

    poll_until(
        lambda: names_plant(reported()),
        pause=pause(page),
        clock=time.monotonic,
        within=timeout,
        interval=POLL_INTERVAL_SECONDS,
    )
    moved = probe(page, "plantMoved") is True
    return plant_verdict(took=True, moved=moved, after=reported())
