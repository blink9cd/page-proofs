"""Stand-ins for browser_pass's late-script load suites: a page that answers from a script.

`test_pass_late_load.py` and `test_pass_late_faults.py` drive `pass_late_load` through
`FakePage`, handed out by `FakeContext`: it answers the probe with scripted records and raises
where a browser would. It offers no DevTools session, as an engine but Chromium offers none, so
the late settle's stilling runs through the probe alone. It can also hand the browser on, as a
page's script does: once its held script is let through, it asks for the next document, whose
record has no release marked until the load marks one in it.

Entry point assumptions: imported by a suite in this folder; it puts the tool's `src/` on
`sys.path`.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_late_load  # noqa: E402 - the tool's private src/, via the insert above
import pass_motion  # noqa: E402 - the tool's private src/, via the insert above
import pass_probe  # noqa: E402 - the tool's private src/, via the insert above
from pass_motion import NO_MOTION, Motion  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - after the insert

#: Short enough that a poll which cannot succeed gives up at once.
TIMEOUT = 0.05

#: For a poll that does succeed: long enough that a loaded machine never cuts it short between
#: two reads, and never spent, since only a poll that fails would reach it.
ROOMY_TIMEOUT = 30.0

RENDERING = Rendering("chromium", "/", 390, 844, "light", "on")

#: What the page says of itself when its state is read back, its motion preference aside.
_STATE: dict[str, object] = {
    "innerWidth": 390,
    "innerHeight": 844,
    "clientWidth": 390,
    "scriptingNone": False,
    "dark": False,
    "landscape": False,
}

#: When a `FakePage` first hands the browser on: once its held script is let through, as it
#: loads (an inline script's hand-off, while its scripts are held), or as the hold first reads
#: whether the page has painted (so the release is marked in the page handed on to).
HANDS_ON_AT_RELEASE = "release"
HANDS_ON_AT_LOAD = "load"
HANDS_ON_AT_HOLD = "hold"
#: As the hold first reads, with that read refused: the page it was asked of was torn down.
HANDS_ON_AT_HOLD_REFUSED = "hold-refused"
#: Only once the load has seen the first page's `load`, while it waits for the page to load:
#: the abandoned page's `load` came first, so the hand-off is seen after the release is done.
HANDS_ON_AT_LOADED = "loaded"
#: Just after the load's last read of its record: the measurement itself completed, and only
#: then did the page ask for another document.
HANDS_ON_AT_READ = "read"

#: How many reads of the record a load makes before its last: the wait until presentable.
_READS_BEFORE_LAST = 1

#: A render-blocking page's record before its frames have shown it: released at once, nothing
#: painted yet, so no presentable moment either.
NOT_YET_PRESENTABLE: dict[str, object] = {
    "supported": True,
    "released": 10.0,
    "paints": [],
    "presentableAt": None,
    "blockingHeld": True,
    "entries": [],
}

#: The same page once its frames came: painted at 30ms, its face swapping in at 40ms, before
#: the presentable moment at 80ms, so the swap is not the scripts' doing.
PRESENTABLE: dict[str, object] = {
    **NOT_YET_PRESENTABLE,
    "paints": [30.0],
    "presentableAt": 80.0,
    "entries": [
        {"start": 40.0, "value": 0.0238, "recentInput": False, "sources": ["body>p:1"]}
    ],
}

#: A page that never painted while its scripts were held, with nothing held blocking it: refused
#: by the record whatever comes, so nothing is worth waiting for.
UNPAINTED_UNBLOCKED: dict[str, object] = {
    **NOT_YET_PRESENTABLE,
    "released": 100.0,
    "paints": [140.0],
    "blockingHeld": False,
}

_AT_HOLD = (HANDS_ON_AT_HOLD, HANDS_ON_AT_HOLD_REFUSED)


class _FakeFrame:
    """The main frame, which has no parent."""

    parent_frame = None


class _FakeRequest:
    """A request of `resource_type` for `url`: a document's is the main frame's navigation."""

    frame = _FakeFrame()

    def __init__(self, url: str, resource_type: str) -> None:
        """A request for `url`, of `resource_type`."""
        self.url = url
        self.resource_type = resource_type

    def is_navigation_request(self) -> bool:
        """Whether this is a navigation: a document's request is the main frame's."""
        return self.resource_type == "document"


class FakeRoute:
    """One held request, which may refuse to be replayed the way a closed page's would."""

    def __init__(
        self, url: str, *, raises: bool = False, resource_type: str = "script"
    ) -> None:
        """A request for `url`, a script's unless `resource_type` says otherwise.

        With `raises`, one whose page has gone.
        """
        self.request = _FakeRequest(url, resource_type)
        self._raises = raises
        self.continued = False
        #: The page's log, which a replay is written to once the page hands this route out.
        self.log: list[str] | None = None
        #: What runs once it is replayed: a held script that hands the browser on.
        self.on_continue: Callable[[], None] | None = None

    def continue_(self) -> None:
        """Replay the request, or raise as Playwright does once its page has gone."""
        if self._raises:
            raise PlaywrightError("Route is already handled!")
        self.continued = True
        if self.log is not None:
            self.log.append(f"continue {self.request.url}")
        if self.on_continue is not None:
            self.on_continue()


class _SessionlessContext:
    """A page's context that refuses a DevTools session, as Playwright does but in Chromium."""

    def new_cdp_session(self, page: object) -> object:
        """Refuse, with Playwright's own error."""
        raise PlaywrightError(
            "BrowserContext.new_cdp_session: CDP session is only available in Chromium"
        )


class FakePage:
    """A page that answers the probe with scripted records and never touches a browser."""

    #: Where the late settle asks for a DevTools session, and is refused one.
    context = _SessionlessContext()

    #: Whether the page reads `prefers-reduced-motion: reduce` when its state is read back.
    reads_reduce = False

    def __init__(
        self,
        hold_state: dict[str, bool],
        *,
        asks_for: FakeRoute | None = None,
        late_shifts: tuple[dict[str, object], ...] = (PRESENTABLE,),
        motions: tuple[Motion, ...] = (NO_MOTION,),
        hands_on: tuple[str, ...] = (),
        hands_on_at: str = HANDS_ON_AT_RELEASE,
    ) -> None:
        """A page reporting `hold_state`, asking for `asks_for` as it loads, if anything.

        With `hands_on`, its held script hands the browser on to the first of those addresses
        once it is let through, and that document's own script to the next, and so on.
        `hands_on_at` moves the first hand-off: to the page's own load, as an inline script's
        would come while its scripts are held, or to the hold's first reading, so the release
        is marked in the page handed on to.
        """
        self.hold_state = hold_state
        self.asks_for = asks_for
        self.handler: Callable[[FakeRoute], None] | None = None
        self.load_waited = False
        self._loads: list[Callable[[object], None]] = []
        self._hands_on = list(hands_on)
        #: The document the page shows, and whether the load has marked a release in it.
        self.document = ""
        self._marked = False
        self._handed_on = False
        #: Each held script let through, and each release marked, in order, by document.
        self.log: list[str] = []
        if asks_for is not None:
            asks_for.log = self.log
        self._hands_on_at = hands_on_at if hands_on else HANDS_ON_AT_RELEASE
        self._shift_reads = 0
        if asks_for is not None and hands_on and hands_on_at == HANDS_ON_AT_RELEASE:
            asks_for.on_continue = self._hand_on
        # Read back in order, the last one for good: what frames still to come would change.
        self._late_shifts = list(late_shifts)
        # What each `stillMotion` reports in turn, the last one for good.
        self._motions = list(motions)
        #: Every operation asked, with what its call added to the shared configuration.
        self.asked: list[tuple[object, dict[str, object]]] = []

    def route(self, pattern: str, handler: Callable[[FakeRoute], None]) -> None:
        """Keep the route handler, which `goto` hands the page's own request."""
        self.handler = handler

    def on(self, event: str, handler: Callable[[object], None]) -> None:
        """Keep a `load` listener, which each document's load calls."""
        assert event == "load", event
        self._loads.append(handler)

    def goto(self, url: str, *, wait_until: str, timeout: float) -> None:
        """Load the page, which asks for its document, then its script while the hold is on."""
        self._open(url, self.asks_for)
        if self._hands_on_at == HANDS_ON_AT_LOAD:
            self._hand_on()

    def _open(self, url: str, script: FakeRoute | None) -> None:
        """Ask for the document at `url`, then for `script` if any, and fire its load."""
        assert self.handler is not None
        self.document = url
        self.handler(FakeRoute(url, resource_type="document"))
        if script is not None:
            self.handler(script)
        for loaded in self._loads:
            loaded(self)

    def _hand_on(self) -> None:
        """Hand the browser on, as a released script does: a new document, nothing marked."""
        address = self._hands_on.pop(0)
        script = FakeRoute(f"{address}.js")
        script.log = self.log
        if self._hands_on:
            script.on_continue = self._hand_on
        self._marked = False
        self._handed_on = True
        self._open(address, script)

    def wait_for_timeout(self, milliseconds: float) -> None:
        """A poll's pause, which costs nothing here."""

    def wait_for_load_state(self, state: str, *, timeout: float) -> None:
        """Record that the load was waited for; hand on now, when the page is to then."""
        self.load_waited = True
        if self._hands_on_at == HANDS_ON_AT_LOADED and not self._handed_on:
            self._hand_on()

    def evaluate(self, source: str, argument: list[object]) -> object:
        """Answer one probe operation from the script, logging it.

        Anything but the probe is the wait for a document the page handed the browser on to,
        which is there once it is the document shown.
        """
        if source != pass_probe.PROBE_SOURCE:
            self.asked.append(("arrived", {}))
            return argument[0] == self.document
        operation, config = argument
        assert isinstance(config, dict)
        extra = {k: v for k, v in config.items() if k not in pass_probe.PROBE_CONFIG}
        self.asked.append((operation, extra))
        if operation == "stillMotion":
            motion = (
                self._motions.pop(0) if len(self._motions) > 1 else self._motions[0]
            )
            return pass_motion.motion_record(motion)
        if operation == "holdState":
            if self._hands_on_at in _AT_HOLD and not self._handed_on:
                self._hand_on()
                if self._hands_on_at == HANDS_ON_AT_HOLD_REFUSED:
                    raise PlaywrightError("Execution context was destroyed")
            return self.hold_state
        if operation == "markRelease":
            self.log.append(f"mark {self.document}")
            self._marked = True
            return True
        if operation == "state":
            return {**_STATE, "reducedMotion": self.reads_reduce}
        if operation == "signature":
            # Held still, but this page's `--timeout` runs out before the quiet window, so a
            # load that gets this far ends as a settle fault: enough to see the release itself.
            return [0, 0, 0, "loaded", 0]
        if operation == "lateShifts":
            record = self._late_shifts[0]
            if len(self._late_shifts) > 1:
                record = self._late_shifts.pop(0)
            # A document the page handed on to starts a fresh log, its release unmarked.
            unmarked = self._handed_on and not self._marked
            answer = {**record, "released": None} if unmarked else record
            self._shift_reads += 1
            last = self._shift_reads > _READS_BEFORE_LAST
            if self._hands_on_at == HANDS_ON_AT_READ and last and not self._handed_on:
                self._hand_on()
            return answer
        raise AssertionError(f"the fake page was asked for {operation!r}")


class FakeContext:
    """Hands out one scripted page, as a browser context would."""

    def __init__(self, page: FakePage) -> None:
        """A context whose one page is `page`."""
        self.page = page
        self.init_scripts: list[str] = []

    def add_init_script(self, script: str) -> None:
        """Keep the script, as a context runs it in each page it opens."""
        self.init_scripts.append(script)

    def new_page(self) -> FakePage:
        """The one scripted page."""
        return self.page


def measure(
    page: FakePage,
    *,
    timeout: float = TIMEOUT,
    prove: bool = False,
    rendering: Rendering = RENDERING,
) -> pass_late_load.LateOutcome:
    """Run the late-script load of `rendering` against `page`, proving it with `prove`."""
    return pass_late_load.measure_late_shift(
        FakeContext(page),  # type: ignore[arg-type] # a scripted stand-in for the context
        rendering,
        "http://127.0.0.1:0",
        timeout=timeout,
        prove=prove,
    )
