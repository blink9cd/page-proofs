"""Grouped suite: launching an engine, and a page that will not load, through a fake Playwright.

`pass_launch.launch` takes the started Playwright as an argument, so a stand-in for it reaches
every launch path with no engine build installed: what each engine is launched with (Firefox's
whole home redirected into the run's scratch folder, never the real profile store or a staged
update, and removed from it once Firefox has closed), and a
launch that fails, which must surface as an `EngineError` naming the engine. A page whose load
fails is driven the same way, through a page that raises as Playwright does. The live suites
launch the real builds; where none is installed they skip, and this suite still runs.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_engine  # noqa: E402 - the tool's private src/, via the insert above
import pass_firefox_home  # noqa: E402 - the tool's private src/
import pass_launch  # noqa: E402 - the tool's private src/
import gecko_home  # noqa: E402 - after pass_firefox_home, whose insert puts it on sys.path
from pass_extension import NO_ISOLATION  # noqa: E402 - the tool's private src/
from pass_motion import NO_MOTION  # noqa: E402 - the tool's private src/
from pass_probe import MS_PER_SECOND  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/
from playwright.sync_api import Error as PlaywrightError  # noqa: E402 - after the insert

_TIMEOUT = 7.0

_RENDERING = Rendering("chromium", "/", 390, 844, "light", "on")


def _fake_playwright(*, fails_with: str | None = None) -> mock.Mock:
    """A started Playwright whose every engine launches a stand-in, or fails with `fails_with`."""
    playwright = mock.Mock()
    for engine in ("chromium", "firefox", "webkit"):
        browser_type = getattr(playwright, engine)
        if fails_with is not None:
            browser_type.launch.side_effect = PlaywrightError(fails_with)
    return playwright


class LaunchTests(unittest.TestCase):
    """Each engine launches headless within the timeout; Firefox never sees a real profile."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.scratch = Path(folder.name)

    def test_chromium_launches_with_the_timeout_alone(self) -> None:
        playwright = _fake_playwright()
        browser = pass_launch.launch(
            playwright, "chromium", scratch=self.scratch, timeout=_TIMEOUT
        )
        self.assertIs(browser, playwright.chromium.launch.return_value)
        playwright.chromium.launch.assert_called_once_with(
            timeout=_TIMEOUT * MS_PER_SECOND
        )
        # Nothing of Firefox's is made for any other engine.
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_firefox_launches_with_its_data_folders_in_the_scratch(self) -> None:
        playwright = _fake_playwright()
        before = dict(os.environ)
        browser = pass_launch.launch(
            playwright, "firefox", scratch=self.scratch, timeout=_TIMEOUT
        )
        self.assertIs(browser, playwright.firefox.launch.return_value)
        options = playwright.firefox.launch.call_args.kwargs
        self.assertEqual(options["timeout"], _TIMEOUT * MS_PER_SECOND)
        self.assertEqual(options["firefox_user_prefs"], {"ui.useOverlayScrollbars": 1})
        for name in gecko_home.REDIRECTED:
            folder = Path(options["env"][name])
            self.assertTrue(folder.is_relative_to(self.scratch), name)
            # Made before the launch, since Firefox reads them at startup.
            self.assertTrue(folder.is_dir(), name)
        # The process's own environment is untouched.
        self.assertEqual(dict(os.environ), before)

    def test_a_launch_that_fails_names_the_engine_and_its_first_line(self) -> None:
        playwright = _fake_playwright(
            fails_with="Executable doesn't exist at <browsers>/webkit\nInstall it with ..."
        )
        with self.assertRaises(pass_engine.EngineError) as raised:
            pass_launch.launch(
                playwright, "webkit", scratch=self.scratch, timeout=_TIMEOUT
            )
        self.assertEqual(
            str(raised.exception),
            "cannot launch webkit: Executable doesn't exist at <browsers>/webkit",
        )
        self.assertIsInstance(raised.exception.__cause__, PlaywrightError)

    def test_a_firefox_launch_that_fails_is_refused_the_same_way(self) -> None:
        # A message opening on a blank line still names its first line of text.
        playwright = _fake_playwright(fails_with="\n  Browser closed.\nCall log: ...")
        with self.assertRaises(pass_engine.EngineError) as raised:
            pass_launch.launch(
                playwright, "firefox", scratch=self.scratch, timeout=_TIMEOUT
            )
        self.assertEqual(
            str(raised.exception), "cannot launch firefox: Browser closed."
        )

    def test_an_empty_playwright_error_falls_back_to_its_type_name(self) -> None:
        for blank in ("", "   \n  "):
            with self.subTest(blank=blank):
                playwright = _fake_playwright(fails_with=blank)
                with self.assertRaises(pass_engine.EngineError) as raised:
                    pass_launch.launch(
                        playwright, "chromium", scratch=self.scratch, timeout=_TIMEOUT
                    )
                self.assertEqual(str(raised.exception), "cannot launch chromium: Error")


class FirefoxHomeTests(unittest.TestCase):
    """Firefox's whole home is redirected into the run's scratch folder, and removed from it.

    Each of `gecko_home.REDIRECTED` is checked, not only the two data folders: one launch that
    left the home and the temporary folder alone found a staged Firefox update in the real home
    and started the updater.
    """

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.scratch = Path(folder.name)

    def test_all_four_are_redirected_into_this_runs_scratch_each_apart(self) -> None:
        inherited = {
            "CFFIXED_USER_HOME": "/inherited/home",
            "MOZ_APP_DATA": "/inherited/app-data",
            "MOZ_LOCAL_APP_DATA": "/inherited/local-app-data",
            "TMPDIR": "/inherited/tmp",
            "MOZ_DISABLE_CONTENT_SANDBOX": "1",
            "NSPR_LOG_FILE": "/inherited/nspr.log",
            "SSLKEYLOGFILE": "/inherited/keys.log",
        }
        with mock.patch.dict(os.environ, inherited):
            options = pass_launch.launch_options("firefox", self.scratch, NO_ISOLATION)
        env = options["env"]
        folders = [Path(env[name]) for name in gecko_home.REDIRECTED]
        for name, folder in zip(gecko_home.REDIRECTED, folders, strict=True):
            self.assertTrue(folder.is_relative_to(self.scratch), name)
            # Made before the launch, since Firefox reads them at startup.
            self.assertTrue(folder.is_dir(), name)
        self.assertEqual(len(set(folders)), len(gecko_home.REDIRECTED))
        # Nothing inherited survives: no switch of Firefox's, no log, no key log.
        for name in ("MOZ_DISABLE_CONTENT_SANDBOX", "NSPR_LOG_FILE", "SSLKEYLOGFILE"):
            self.assertNotIn(name, env)

    def test_the_rest_of_the_environment_passes_through_untouched(self) -> None:
        before = dict(os.environ)
        options = pass_launch.launch_options("firefox", self.scratch, NO_ISOLATION)
        home = gecko_home.make_gecko_home(self.scratch / pass_firefox_home.FIREFOX_HOME)
        self.assertEqual(options["env"], gecko_home.gecko_home_env(before, home))
        self.assertEqual(dict(os.environ), before)

    def test_a_home_that_cannot_be_made_refuses_the_launch_naming_firefox(
        self,
    ) -> None:
        (self.scratch / pass_firefox_home.FIREFOX_HOME).write_bytes(b"")
        with self.assertRaises(pass_engine.EngineError) as raised:
            pass_launch.launch(
                _fake_playwright(), "firefox", scratch=self.scratch, timeout=_TIMEOUT
            )
        self.assertRegex(
            str(raised.exception), r"^cannot launch firefox: .*it is not a folder$"
        )
        self.assertIsInstance(raised.exception.__cause__, gecko_home.GeckoHomeError)

    def test_removal_takes_the_home_and_leaves_the_scratch(self) -> None:
        pass_launch.launch_options("firefox", self.scratch, NO_ISOLATION)
        (self.scratch / "kept").mkdir()
        pass_firefox_home.remove_firefox_home(self.scratch)
        self.assertEqual([p.name for p in self.scratch.iterdir()], ["kept"])

    def test_removal_with_no_home_made_does_nothing(self) -> None:
        pass_firefox_home.remove_firefox_home(self.scratch)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_a_home_that_cannot_be_removed_is_refused_naming_it(self) -> None:
        # A symlink in its place is never followed: what it points at stays untouched.
        root = self.scratch / pass_firefox_home.FIREFOX_HOME
        root.symlink_to(self.scratch)
        with self.assertRaises(pass_firefox_home.FirefoxHomeError) as raised:
            pass_firefox_home.remove_firefox_home(self.scratch)
        self.assertIn(str(root), str(raised.exception))
        self.assertIn("symlink", str(raised.exception))
        self.assertTrue(root.is_symlink())

    def test_a_run_removes_the_home_once_firefox_has_closed(self) -> None:
        playwright = _fake_playwright()
        home = self.scratch / pass_firefox_home.FIREFOX_HOME
        seen_at_close: list[bool] = []
        playwright.firefox.launch.return_value.close.side_effect = lambda: (
            seen_at_close.append(home.is_dir())
        )
        rendering = Rendering("firefox", "/", 390, 844, "light", "on")
        with (
            mock.patch.object(
                pass_engine,
                "sync_playwright",
                lambda: contextlib.nullcontext(playwright),
            ),
            mock.patch.object(pass_engine, "render", return_value=mock.Mock()),
        ):
            pass_engine.run_matrix(
                [rendering],
                "http://127.0.0.1:0",
                timeout=_TIMEOUT,
                prove=False,
                scratch=self.scratch,
                progress=lambda _result: None,
            )
        self.assertEqual(seen_at_close, [True])
        self.assertFalse(home.exists())
        self.assertTrue(self.scratch.is_dir())

    def _run_firefox(self, playwright: mock.Mock, render: mock.Mock) -> None:
        """Run one Firefox rendering through `playwright`, `render` standing in for it."""
        with (
            mock.patch.object(
                pass_engine,
                "sync_playwright",
                lambda: contextlib.nullcontext(playwright),
            ),
            mock.patch.object(pass_engine, "render", render),
        ):
            pass_engine.run_matrix(
                [Rendering("firefox", "/", 390, 844, "light", "on")],
                "http://127.0.0.1:0",
                timeout=_TIMEOUT,
                prove=False,
                scratch=self.scratch,
                progress=lambda _result: None,
            )

    def _home_refuses_removal(self) -> contextlib.AbstractContextManager[mock.Mock]:
        """A patch under which removing the home fails, as a locked folder would."""
        refusal = gecko_home.GeckoHomeError("cannot remove <home>: locked")
        return mock.patch.object(
            pass_firefox_home, "remove_gecko_home", side_effect=refusal
        )

    def test_a_failed_rendering_is_raised_with_a_failed_removal_noted(self) -> None:
        with self._home_refuses_removal(), self.assertRaises(ValueError) as raised:
            self._run_firefox(
                _fake_playwright(), mock.Mock(side_effect=ValueError("rendering"))
            )
        self.assertEqual(str(raised.exception), "rendering")
        self.assertEqual(
            raised.exception.__notes__,
            ["firefox's home could not be removed: cannot remove <home>: locked"],
        )

    def test_a_failed_launch_is_raised_with_a_failed_removal_noted(self) -> None:
        with (
            self._home_refuses_removal(),
            self.assertRaises(pass_engine.EngineError) as raised,
        ):
            self._run_firefox(_fake_playwright(fails_with="no build"), mock.Mock())
        self.assertEqual(str(raised.exception), "cannot launch firefox: no build")
        self.assertIn("locked", raised.exception.__notes__[0])

    def test_a_finished_run_whose_home_stays_is_refused_in_one_line(self) -> None:
        with (
            self._home_refuses_removal(),
            self.assertRaises(pass_engine.EngineError) as raised,
        ):
            self._run_firefox(_fake_playwright(), mock.Mock())
        self.assertEqual(
            str(raised.exception),
            "cannot remove firefox's home: cannot remove <home>: locked",
        )
        self.assertIsInstance(raised.exception.__cause__, gecko_home.GeckoHomeError)

    def test_a_launch_that_failed_still_has_its_home_removed(self) -> None:
        with self.assertRaises(pass_engine.EngineError):
            self._run_firefox(_fake_playwright(fails_with="no build"), mock.Mock())
        self.assertFalse((self.scratch / pass_firefox_home.FIREFOX_HOME).exists())
        self.assertTrue(self.scratch.is_dir())


class PlaywrightVersionTests(unittest.TestCase):
    """The version reported is the installed Playwright package's own."""

    def test_reads_the_playwright_package_metadata(self) -> None:
        with mock.patch.object(
            pass_engine.metadata, "version", return_value="0.0.1"
        ) as version:
            self.assertEqual(pass_engine.playwright_version(), "0.0.1")
        version.assert_called_once_with("playwright")


class PageLoadFailureTests(unittest.TestCase):
    """A page that does not load is the rendering's fault, and nothing is read from it."""

    def test_a_failed_navigation_is_a_fault_with_its_first_line(self) -> None:
        page = mock.Mock()
        page.goto.side_effect = PlaywrightError(
            "net::ERR_CONNECTION_REFUSED at http://127.0.0.1:0/\nCall log: ..."
        )
        listeners = mock.Mock()
        result = pass_engine.measure(
            page,
            listeners,
            _RENDERING,
            "http://127.0.0.1:0",
            timeout=_TIMEOUT,
            prove=True,
        )
        self.assertEqual(
            result.faults,
            (
                "the page did not load: "
                "net::ERR_CONNECTION_REFUSED at http://127.0.0.1:0/",
            ),
        )
        self.assertEqual(result.findings, {})
        self.assertEqual(result.verdicts, {})
        self.assertEqual(result.motion, NO_MOTION)
        # Neither probed nor proved: the page is never evaluated, the listeners never read.
        page.evaluate.assert_not_called()
        self.assertEqual(listeners.mock_calls, [])
        page.goto.assert_called_once_with(
            "http://127.0.0.1:0/", wait_until="load", timeout=_TIMEOUT * MS_PER_SECOND
        )

    def test_a_failed_navigation_with_no_text_is_still_a_fault_naming_it(self) -> None:
        page = mock.Mock()
        page.goto.side_effect = PlaywrightError("")
        result = pass_engine.measure(
            page,
            mock.Mock(),
            _RENDERING,
            "http://127.0.0.1:0",
            timeout=_TIMEOUT,
            prove=False,
        )
        self.assertEqual(
            result.faults, ("the page did not load: Error, with no message",)
        )


if __name__ == "__main__":
    unittest.main()
