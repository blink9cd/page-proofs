"""Grouped suite: the whole CLI over a page with no file whose 404 page hands the browser on.

A scratch site answers a miss with its `404.html`, whose classic head script replaces the
location with another page, as a site's 404 page may at addresses it answers for another page. Before
the fix the run died in Chromium's late-script load with a traceback and wrote no report: the
release it marked was lost with the 404 document, and the arrived page's log has none. Now it
exits 0 having measured the arrived page, and the report names the hand-off.
`_live_fixtures.py` holds the setup the live suites share.
"""

from __future__ import annotations

# First, beside this module via the loader's top_level_dir: it puts the tool's src/ and the
# shared loopback server on sys.path for every import after it.
from _live_fixtures import TOOL_DIR, LiveSite, scratch

import contextlib
import io
import json
import os
import sys
import unittest

import pass_facts
from pass_report import JSON_NAME, MARKDOWN_NAME

sys.path.insert(0, str(TOOL_DIR))

import browser_pass  # noqa: E402 - the CLI, via the insert above

#: The engine launches this module may make (`LiveSite` fails it past them): its one run
#: launches Chromium once.
_LAUNCH_BUDGET = {"chromium": 1}
_SITE = LiveSite(launch_budget=_LAUNCH_BUDGET)

#: The site's 404 page, whose head script hands the browser on.
_NOT_FOUND_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>browser_pass sample: 404: Page not found</title>
    <script src="/hand-off.js"></script>
  </head>
  <body>
    <main><h1>404: Page not found</h1></main>
  </body>
</html>
"""

#: The page it hands on to: clean, so a run that measures it exits 0.
_ARRIVED_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>browser_pass sample: arrived</title>
  </head>
  <body>
    <main><h1>Arrived</h1><p>The page the hand-off lands on.</p></main>
  </body>
</html>
"""

#: One page with no file, one phone size.
_TARGETS = """pages = ["/gone"]
not_found = "/404.html"

[[viewport]]
width = 390
height = 844
"""


def setUpModule() -> None:  # noqa: N802 - unittest's own hook name
    """Point Playwright at the pinned builds for the whole module."""
    _SITE.start()
    unittest.addModuleCleanup(_SITE.stop)


class HandOffCliTests(unittest.TestCase):
    """The CLI over a 404 page that hands on: a report, never a traceback."""

    def test_the_run_measures_the_arrived_page_and_names_the_hand_off(self) -> None:
        root = scratch(self)
        site = root / "site"
        site.mkdir()
        files = {
            "404.html": _NOT_FOUND_PAGE,
            "hand-off.js": 'location.replace("/arrived.html?from=gone");\n',
            "arrived.html": _ARRIVED_PAGE,
        }
        for name, text in files.items():
            (site / name).write_text(text, encoding="utf-8", newline="\n")
        targets = root / "targets.toml"
        targets.write_text(_TARGETS, encoding="utf-8", newline="\n")
        out = root / "runs"
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = browser_pass.main(
                [
                    *("--targets", str(targets), "--serve", str(site)),
                    *("--engines", "chromium", "--modes", "light", "--scripts", "on"),
                    *("--browsers", os.environ[pass_facts.BROWSERS_ENV]),
                    *("--out", str(out)),
                ]
            )
        self.assertNotIn("Traceback", err.getvalue())
        self.assertEqual(code, 0, err.getvalue())
        (run_dir,) = out.iterdir()
        document = json.loads((run_dir / JSON_NAME).read_text(encoding="utf-8"))
        (rendering,) = document["renderings"]
        self.assertEqual(rendering["page"], "/gone")
        self.assertEqual(rendering["arrived"], "/arrived.html?from=gone")
        self.assertIn(
            "- Hand-offs followed: `/gone` to `/arrived.html?from=gone`",
            (run_dir / MARKDOWN_NAME).read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
