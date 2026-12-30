"""Launching one engine: what each is launched with, and a launch that fails named for its engine.

**Firefox finds its home for itself at startup even when handed a throwaway profile**, and on
macOS that is the machine user's real one. So Firefox is launched with its home redirected into
the run's scratch folder (`pass_firefox_home`), which the caller removes once the driver has
stopped. Chromium and WebKit take a throwaway profile from Playwright and need nothing extra.

**An isolation** (`pass_extension`) reaches the engines through `launch` alone: under
`--loopback-only` each engine is launched with its egress guard (`pass_guard`), and an engine
with an extension gets a `pass_extension_launch.PersistentBrowser` in place of a browser, whose
every context is a fresh persistent launch with the extension confirmed loaded.

Entry point assumptions: Playwright is importable, as `pass_engine`, the one caller, requires;
`launch` takes the started Playwright as an argument, so a stand-in reaches every launch path
with no engine build installed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pass_extension import NO_ISOLATION, Isolation
from pass_extension_launch import PersistentBrowser
from pass_firefox_home import FirefoxHomeError, firefox_env
from pass_guard import guard_options
from pass_probe import MS_PER_SECOND
from playwright.sync_api import Browser, Playwright
from playwright.sync_api import Error as PlaywrightError

#: What a trackpad Mac shows. A headless Gecko has drawn a classic 15px scrollbar, which lays a
#: 390px viewport out at 375; the read-back refuses that either way, and this avoids it.
_FIREFOX_PREFS: Mapping[str, str | float | bool] = {"ui.useOverlayScrollbars": 1}

#: What `launch` hands each engine's renderings: a browser, or one launch per context.
Launched = Browser | PersistentBrowser


class EngineError(RuntimeError):
    """An engine could not be launched, most often because its pinned build is not installed."""


def launch_options(engine: str, scratch: Path, isolation: Isolation) -> dict[str, Any]:
    """Everything `engine` is launched with but its timeout: its own needs, then its guard's.

    Raises:
        EngineError: Firefox's home in `scratch` (`pass_firefox_home`) could not be made.
    """
    options = guard_options(engine, isolation)
    if engine == "firefox":
        try:
            env = firefox_env(os.environ, scratch)
        except FirefoxHomeError as error:
            raise EngineError(f"cannot launch firefox: {error}") from error
        prefs = {**_FIREFOX_PREFS, **options.get("firefox_user_prefs", {})}
        options.update(env=env, firefox_user_prefs=prefs)
    return options


def launch(
    playwright: Playwright,
    engine: str,
    *,
    scratch: Path,
    timeout: float,
    isolation: Isolation = NO_ISOLATION,
) -> Launched:
    """Launch one engine headless; refuse with the engine's name if it cannot start.

    With an extension for `engine` in `isolation`, nothing launches yet: each context does.
    """
    browser_type = getattr(playwright, engine)
    options = launch_options(engine, scratch, isolation)
    extension = isolation.extension(engine)
    if extension is not None:
        return PersistentBrowser(
            browser_type, extension, scratch=scratch, timeout=timeout, options=options
        )
    try:
        return browser_type.launch(timeout=timeout * MS_PER_SECOND, **options)
    except PlaywrightError as error:
        lines = str(error).strip().splitlines()
        first_line = lines[0] if lines else type(error).__name__
        raise EngineError(f"cannot launch {engine}: {first_line}") from error
