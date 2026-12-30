"""Which pages a run measures, where that list came from, and the order they are run in.

A site keeps its own list in a targets file (`--targets`), beside the targets its other
measuring tools read, so this tool names no site's pages: with neither `--targets` nor
`--pages`, a run measures the home page alone, which every site has. The source is carried
with the pages so every run can say which it used, and a command run without the site's file
shows that it measured the default.

Entry point assumptions: the CLI's bootstrap has put the shared `loopback_site/` on
`sys.path`; its `page_path` is the one check every page passes, typed or read from a file.
"""

from __future__ import annotations

import argparse
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import loopback_site
import run_summary

#: The pages measured when neither `--targets` nor `--pages` names any: the home page, which
#: every site has. To measure a not-found page as well, name it by its file name
#: (`/404.html`): a static server answers that with 200, and Lighthouse refuses to audit a
#: page served with an error status.
DEFAULT_PAGES = ("/",)

#: The one key a targets file holds.
PAGES_KEY = "pages"

#: How a run names each source of its pages; a targets file is named by its path.
DEFAULT_ORIGIN = "the default"
PAGES_ORIGIN = "--pages"


class TargetsError(ValueError):
    """A targets file that cannot name the pages to measure."""


@dataclass(frozen=True)
class PageChoice:
    """The pages a run measures, and where they came from, as a run prints it."""

    pages: tuple[str, ...]
    origin: str


def parse_targets(document: Mapping[str, object]) -> tuple[str, ...]:
    """The pages a parsed targets document names, each passing the shared page check.

    Raises:
        TargetsError: an unknown key, no non-empty `pages` list, or a page that is not a
            server path a request can carry as typed.
    """
    unknown = sorted(set(document) - {PAGES_KEY})
    if unknown:
        raise TargetsError(f"unknown key(s): {', '.join(unknown)}")
    value = document.get(PAGES_KEY)
    if not isinstance(value, list) or not value:
        raise TargetsError(f"{PAGES_KEY} must be a non-empty list of server paths")
    checked = tuple(_checked_page(page) for page in value)
    _check_unique_slugs(checked)
    return checked


def _check_unique_slugs(pages: Sequence[str]) -> None:
    """Reject distinct pages whose `page_slug` report filenames would collide."""
    seen: dict[str, str] = {}
    for page in pages:
        slug = page_slug(page)
        key = slug.casefold()
        prior = seen.get(key)
        if prior is not None and prior != page:
            raise TargetsError(
                f"pages {prior!r} and {page!r} both map to report slug {slug!r}"
            )
        seen[key] = page


def _checked_page(page: object) -> str:
    """`page`, once it is a string the shared page check accepts."""
    if not isinstance(page, str):
        raise TargetsError(f"{PAGES_KEY} holds {page!r}, which is not a string")
    try:
        return loopback_site.page_path(page)
    except argparse.ArgumentTypeError as error:
        raise TargetsError(f"{PAGES_KEY} holds {page!r}: {error}") from None


def load_targets(path: Path) -> tuple[str, ...]:
    """The pages the targets file at `path` names.

    Raises:
        TargetsError: the file cannot be read, is not UTF-8 TOML (a stray byte reaches
            `tomllib` as a `UnicodeDecodeError`), or its content is refused; every message
            names the file.
    """
    try:
        with path.open("rb") as handle:
            document = tomllib.load(handle)
    except OSError as error:
        raise TargetsError(f"cannot read {path}: {error.strerror}") from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise TargetsError(f"{path} is not valid TOML: {error}") from error
    try:
        return parse_targets(document)
    except TargetsError as error:
        raise TargetsError(f"{path}: {error}") from None


def choose_pages(*, targets: Path | None, pages: Sequence[str] | None) -> PageChoice:
    """The pages to measure: the targets file's, else those typed, else the default.

    The command line makes the two options exclusive, so at most one is given.

    Raises:
        TargetsError: `targets` names a file `load_targets` refuses.
    """
    if targets is not None:
        return PageChoice(load_targets(targets), f"the targets file {targets}")
    if pages is not None:
        _check_unique_slugs(pages)
        return PageChoice(tuple(pages), PAGES_ORIGIN)
    return PageChoice(DEFAULT_PAGES, DEFAULT_ORIGIN)


def build_schedule(
    pages: Sequence[str], presets: Sequence[str], runs: int
) -> list[run_summary.Job]:
    """Every run in order: each round measures every page on every preset once."""
    return [
        run_summary.Job(number, page, preset)
        for number in range(1, runs + 1)
        for page in pages
        for preset in presets
    ]


def page_slug(page: str) -> str:
    """A file-name-safe name for a server path: no slashes, and `home` for the root."""
    return page.strip("/").replace("/", "_") or "home"
