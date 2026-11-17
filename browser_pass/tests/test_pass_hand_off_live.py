"""Grouped suite: the live boundary for a page whose script hands the browser on.

A scratch site is served the way GitHub Pages serves one, a request with no file answered with
its `404.html`, and that page's classic head script replaces the location with another page,
as a site's 404 page may at addresses it answers for another page. In Chromium the late-script load
holds the arrived page's scripts too and measures it, where it used to read the arrived page's
fresh log, which has no release in it, and end the whole run. In every engine the page load
measures the arrived page, and the requests the abandoned document had in flight, canceled
when it was torn down (Firefox and WebKit report them, each in its own words; Chromium reports
none), are no finding, while a real 404 on the arrived page still is. A second hand-off is an
instrument fault naming all three addresses, in either load. `_live_fixtures.py` holds the
setup the live suites share.
"""

# gate-serves: none (temporary trees, and its own samples/site, gated with its tool)

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's src/ and the
# shared loopback server on sys.path for every import after it.
from _live_fixtures import LiveSite, SharedEngines, scratch, served_late_load

import socket
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

import loopback_site
import pass_shift
from pass_targets import ENGINES, Rendering

#: The engine launches this module may make (`LiveSite` fails it past them): one browser per
#: engine, shared by every test here.
_LAUNCH_BUDGET = {"chromium": 1, "firefox": 1, "webkit": 1}
_SITE = LiveSite(launch_budget=_LAUNCH_BUDGET)
_ENGINES = SharedEngines()

#: The address with no file every page-load test loads, and where its 404 page hands on to.
_MISSING = "/gone"
_ARRIVED = "/arrived.html?from=hand-off"

#: The site's 404 page. Its inline script first asks a port that accepts and never answers,
#: so that request is still in flight when the hand-off tears the document down; then its
#: classic head script hands the browser on, as a site's 404 page may.
_NOT_FOUND_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>browser_pass sample: 404: Page not found</title>
    <script>fetch("http://127.0.0.1:{port}/never").catch(() => {{}});</script>
    <script src="/hand-off.js"></script>
  </head>
  <body>
    <main>
      <h1>404: Page not found</h1>
    </main>
  </body>
</html>
"""

#: A held classic head script that hands the browser on to `{to}`, at once.
_HAND_OFF = 'location.replace("{to}");\n'

#: A page between two hand-offs: its own head script hands the browser on again.
_HOP_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>browser_pass sample: one more hop</title>
    <script src="/hop.js"></script>
  </head>
  <body><p>Passing through.</p></body>
</html>
"""

#: The page a hand-off lands on, with `{extra}` in its head and `{body}` in its main content.
_ARRIVED_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>browser_pass sample: arrived</title>{extra}
  </head>
  <body>
    <main>
      <h1>Arrived</h1>
      <p>The page the hand-off lands on.</p>{body}
    </main>
  </body>
</html>
"""

#: A late script that moves what is already on screen: a banner prepended to <main>.
_LATE_SCRIPT = """const banner = document.createElement("p");
banner.style.minHeight = "120px";
banner.textContent = "A banner a late script added above everything on screen";
/** @type {HTMLElement} */ (document.querySelector("main")).prepend(banner);
"""

#: A subresource the arrived page asks for and the site does not hold, sized to move nothing.
_GONE_IMAGE = '\n      <img src="/missing.png" alt="" width="20" height="20" />'

#: The engines that echo a 404 response into the console, and the line they echo it as.
#: Firefox logs none. Spelled here rather than taken from the tool, as the not-found suite does.
_ECHOING_ENGINES = frozenset({"chromium", "webkit"})
_ECHO = "Failed to load resource: the server responded with a status of 404 (Not Found)"


def setUpModule() -> None:  # noqa: N802 - unittest's own hook name
    """Point Playwright at the pinned builds and start the shared engines.

    `LiveSite` also serves the sample site, which nothing here loads: each test serves a
    scratch site of its own.
    """
    _SITE.start()
    unittest.addModuleCleanup(_SITE.stop)
    _ENGINES.start()
    unittest.addModuleCleanup(_ENGINES.stop)


@contextmanager
def _silent_port() -> Iterator[int]:
    """A loopback port that accepts a connection and never answers it."""
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        yield silent.getsockname()[1]


@contextmanager
def _served(
    case: unittest.TestCase, files: Mapping[str, str], *, to: str = _ARRIVED
) -> Iterator[str]:
    """A scratch site holding `files` and a 404 page handing on to `to`, answering misses."""
    site = scratch(case)
    with _silent_port() as port:
        texts = {
            "404.html": _NOT_FOUND_PAGE.format(port=port),
            "hand-off.js": _HAND_OFF.format(to=to),
            **files,
        }
        for name, text in texts.items():
            (site / name).write_text(text, encoding="utf-8", newline="\n")
        with loopback_site.serve_directory(site, not_found="/404.html") as base_url:
            yield base_url


def _missing(engine: str) -> Rendering:
    """The page with no file, scripts on, at a phone's size in `engine`."""
    return Rendering(engine, _MISSING, 390, 844, "light", "on")


class HandOffLiveTests(unittest.TestCase):
    """The arrived page is the one measured, by both loads, and the abandoned one excused."""

    def test_the_late_load_holds_the_arrived_page_and_catches_its_late_move(
        self,
    ) -> None:
        arrived = _ARRIVED_PAGE.format(
            extra='\n    <script type="module" src="/late.js"></script>', body=""
        )
        files = {"arrived.html": arrived, "late.js": _LATE_SCRIPT}
        with _served(self, files) as base_url:
            result = _ENGINES.render(_missing("chromium"), base_url, missing=True)
        self.assertEqual(result.faults, ())
        self.assertEqual(result.arrived, _ARRIVED)
        self.assertEqual(result.late_shift.status, pass_shift.MEASURED)
        self.assertGreater(result.late_shift.score, pass_shift.THRESHOLD)
        self.assertIn("late_shift", result.findings)

    def test_canceled_requests_are_excused_and_a_real_404_is_not(self) -> None:
        files = {"arrived.html": _ARRIVED_PAGE.format(extra="", body=_GONE_IMAGE)}
        with _served(self, files) as base_url:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    result = _ENGINES.render(_missing(engine), base_url, missing=True)
                    expected = {"http_error": ("404 /missing.png",)}
                    if engine in _ECHOING_ENGINES:
                        expected["console_error"] = (_ECHO,)
                    self.assertEqual(result.faults, ())
                    self.assertEqual(dict(result.findings), expected)
                    self.assertEqual(result.arrived, _ARRIVED)

    def test_a_second_hand_off_in_the_page_load_is_a_fault_naming_all_three(
        self,
    ) -> None:
        files = {
            "hop.html": _HOP_PAGE,
            "hop.js": _HAND_OFF.format(to="/arrived.html"),
            "arrived.html": _ARRIVED_PAGE.format(extra="", body=""),
        }
        with _served(self, files, to="/hop.html") as base_url:
            for engine in ENGINES:
                with self.subTest(engine=engine):
                    result = _ENGINES.render(_missing(engine), base_url, missing=True)
                    self.assertEqual(
                        result.faults,
                        (
                            "the page handed the browser on more than once, from "
                            "/gone to /hop.html to /arrived.html; one hand-off is followed",
                        ),
                    )

    def test_a_second_hand_off_in_the_late_load_is_a_fault_naming_all_three(
        self,
    ) -> None:
        outcome = served_late_load(
            self,
            _ENGINES,
            {
                "start.html": _HOP_PAGE.replace("/hop.js", "/first.js"),
                "first.js": _HAND_OFF.format(to="/hop.html"),
                "hop.html": _HOP_PAGE,
                "hop.js": _HAND_OFF.format(to="/arrived.html"),
                "arrived.html": _ARRIVED_PAGE.format(extra="", body=""),
            },
            timeout=10.0,
        )
        self.assertEqual(
            outcome.faults,
            (
                "late_shift: the page handed the browser on more than once, from "
                "/start.html to /hop.html to /arrived.html; one hand-off is followed",
            ),
        )
        self.assertEqual(outcome.late.status, pass_shift.NOT_MEASURED)


if __name__ == "__main__":
    unittest.main()
