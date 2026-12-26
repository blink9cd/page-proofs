"""Serve one directory on the loopback interface, and prove what it serves.

`python3 -m http.server` binds EVERY interface unless given `--bind`, which on a laptop
publishes the working tree to the local network for as long as it runs. This binds `127.0.0.1`
only, by default on a port the operating system picks, so it can neither be reached from the
network nor collide with another server already holding a fixed port, the collision that once
had a browser silently answer from someone else's tree. A caller that needs
a fixed port (a launch configuration) names one, and a port already held is refused, exit 2.

The bind keeps other machines off the port; it does not keep off a public page open in the
viewer's own browser, which can aim a request at 127.0.0.1 and, through DNS rebinding, make it
look same-origin. So only a `Host` naming this server's own loopback port is answered. Anything
else gets 403 before a file is opened, and no response carries a CORS header.

Two ways in: the library (`serve_directory`, `page_file`, `confirm_serves`, `page_path` to
parse the pages to confirm, and `read_meta_refresh` to learn whether a page is a meta-refresh
redirect before a browser loads it) for a tool that measures through the server, and the CLI for
serving a tree to review. The CLI confirms every page byte-for-byte, prints ONE line naming
the absolute tree and the base url, and serves until SIGINT or SIGTERM. Exit codes: 0 stopped
cleanly; 2 the directory is not one, the not-found file is not in it, or a page was not
confirmed, or `--port` is already held. Flags and the run-guide live in `loopback_site.md`.

A miss is Python's own script-free error page unless the caller names a not-found file
(`not_found`, `--not-found`): then every request with no file is answered with that file and
status 404, the way GitHub Pages answers with a site's own 404 page. It is opt-in because a
caller may depend on the script-free default.

Entry point assumptions: a library caller passes an existing directory, uses the base url
`serve_directory` yields and never assumes a port. The CLI needs only the standard library and
the two folders beside this one it imports.
"""

from __future__ import annotations

import argparse
import functools
import signal
import sys
import threading
import time
import urllib.error
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import FrameType

# The shared --help formatter and UTF-8 stdio policy live in sibling folders; resolve them from
# this file's own location, not the working directory, so moving the tree needs no edit here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "stdio_utf8"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "help_formatter"))

import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above

# Which file a server path names, the proof that a server answers with it, and the reading of
# a page's meta refresh live in this tool's private src/, apart from the serving this file
# owns. The public names are re-exported here, which is where every caller reaches them.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from loopbacksite_confirm import (  # noqa: E402 - import follows the sys.path bootstrap above
    INDEX_DOCUMENT as INDEX_DOCUMENT,
    SiteServeError as SiteServeError,
    confirm_serves as confirm_serves,
    not_found_file,
    page_file as page_file,
)
from loopbacksite_refresh import (  # noqa: E402 - import follows the sys.path bootstrap above
    LOOPBACK_HOST as LOOPBACK_HOST,
    MetaRefresh as MetaRefresh,
    parse_meta_refresh as parse_meta_refresh,
    read_meta_refresh as read_meta_refresh,
)
from loopbacksite_server import (  # noqa: E402 - import follows the sys.path bootstrap above
    _DeepQueueServer,
    _LoopbackOnlyHandler,
)

#: The Content-Type a not-found file is answered with, whatever its name. The file is a site's
#: HTML 404 page, written in UTF-8, so the header names both rather than leaving the charset to
#: sniffing.
NOT_FOUND_CONTENT_TYPE = "text/html; charset=utf-8"

#: Port 0 asks the operating system for any free port; the highest a TCP port can be.
_ANY_FREE_PORT, _HIGHEST_PORT = 0, 65535

#: How long shutdown waits for the serving thread, which exits promptly once asked.
_JOIN_SECONDS = 10.0

#: How often the serving loop looks for a shutdown request.
_SHUTDOWN_POLL_SECONDS = 0.05

#: The server paths the CLI confirms when `--pages` is not given.
DEFAULT_PAGES = ("/",)

#: The characters a page to confirm may hold: printable ASCII without the space.
PAGE_CHARACTERS = frozenset(map(chr, range(ord("!"), ord("~") + 1)))

#: Bound on each fetch the CLI makes of its own server to confirm a page.
_CONFIRM_TIMEOUT_SECONDS = 10.0

#: The signals that stop the CLI.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)

#: How often the CLI checks for a requested stop.
_STOP_POLL_SECONDS = 0.2

#: Exit statuses: a clean stop, and a tree the CLI could not serve honestly.
_EXIT_STOPPED = 0
_EXIT_CANNOT_SERVE = 2


@contextmanager
def serve_directory(
    directory: Path, *, not_found: str | None = None, port: int = _ANY_FREE_PORT
) -> Iterator[str]:
    """Serve `directory` on loopback for the length of the block, yielding its base url.

    `not_found`, a server path such as "/404.html", names the file every request with no file
    is answered with, as status 404; it is checked before the server starts. `port` 0 lets the
    operating system pick one.

    Raises:
        SiteServeError: `not_found` names no file inside `directory`.
        OSError: `port` cannot be bound, most often because something already holds it.
    """
    not_found_path = None if not_found is None else not_found_file(directory, not_found)
    handler = functools.partial(
        _LoopbackOnlyHandler, directory=str(directory), not_found=not_found_path
    )
    server = _DeepQueueServer((LOOPBACK_HOST, port), handler)
    worker = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": _SHUTDOWN_POLL_SECONDS},
        daemon=True,
    )
    worker.start()
    try:
        yield f"http://{LOOPBACK_HOST}:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=_JOIN_SECONDS)


class StopFlag:
    """Records that a stop was asked for: set by a signal handler, read by the serving loop.

    A plain attribute rather than a `threading.Event`. A handler runs on the main thread between
    bytecodes, possibly while that thread holds the event's internal lock, and setting the event
    from there could deadlock.
    """

    def __init__(self) -> None:
        """Start with no stop requested."""
        self._requested = False

    def request(self, signum: int, frame: FrameType | None) -> None:
        """Ask for a stop. Shaped as a signal handler so it installs directly."""
        self._requested = True

    def is_requested(self) -> bool:
        """Whether a stop has been asked for."""
        return self._requested


def install_stop_handlers(stop: StopFlag) -> None:
    """Make each of `STOP_SIGNALS` request `stop`, whatever disposition was inherited."""
    for signum in STOP_SIGNALS:
        signal.signal(signum, stop.request)


def wait_for_stop(stop: StopFlag, poll_seconds: float = _STOP_POLL_SECONDS) -> None:
    """Block until `stop` is requested, checking every `poll_seconds`."""
    while not stop.is_requested():
        time.sleep(poll_seconds)


def _server_path(text: str) -> str:
    """Parse the `--not-found` value: a server path starting with `/` and free of controls."""
    if not text.startswith("/"):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a server path: start it with /"
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise argparse.ArgumentTypeError(
            f"{text!r} holds a control character and cannot be a server path"
        )
    return text


def page_path(text: str) -> str:
    """Parse one page to confirm: a server path a request can carry exactly as typed."""
    if not text.startswith("/"):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a server path: start it with /"
        )
    if not PAGE_CHARACTERS.issuperset(text):
        raise argparse.ArgumentTypeError(
            f"{text!r} holds a space, a control or a non-ASCII character, so it cannot be "
            "confirmed or measured: rename its file to printable ASCII without spaces"
        )
    return text


def tcp_port(text: str) -> int:
    """Parse `--port`: a whole number from 0, the operating system's pick, to 65535."""
    try:
        port = int(text)
    except ValueError:
        port = -1
    if not _ANY_FREE_PORT <= port <= _HIGHEST_PORT:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port from 0 to 65535")
    return port


def build_parser() -> argparse.ArgumentParser:
    """The argument parser: named options only, each optional's live default shown."""
    parser = argparse.ArgumentParser(
        description="Serve one directory on 127.0.0.1 and confirm which tree answers.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
        epilog=(
            "Listens on 127.0.0.1 only, on --port (0: one the operating system picks), and "
            "answers only a Host of 127.0.0.1:<port> or localhost:<port>. Fetches every --pages "
            "entry and requires its file's exact bytes (with --not-found, a page with no "
            "file must answer 404 with that file's), then prints one line naming the "
            "absolute tree and the base url, and serves until SIGINT or SIGTERM. Exit codes: "
            "0 = stopped cleanly, 2 = --directory is not a directory, --not-found names no "
            "file in it, a page was not confirmed, or --port is already held."
        ),
    )
    parser.add_argument(
        "--directory", required=True, type=Path, help="The directory to serve."
    )
    parser.add_argument(
        "--pages",
        nargs="+",
        type=page_path,
        default=list(DEFAULT_PAGES),
        metavar="PATH",
        help=(
            "Server paths confirmed against disk before the url is printed; each starts "
            "with / and holds only printable ASCII without spaces."
        ),
    )
    parser.add_argument(
        "--not-found",
        type=_server_path,
        default=None,
        metavar="PATH",
        help=(
            "Server path of the file every request with no file is answered with, as status "
            "404, the way GitHub Pages serves a site's own 404 page; starts with /. Unset, a "
            "miss gets Python's own error page."
        ),
    )
    parser.add_argument(
        "--port",
        type=tcp_port,
        default=_ANY_FREE_PORT,
        help="The loopback port to listen on; 0 lets the operating system pick a free one.",
    )
    return parser


def _confirm_pages(
    base_url: str, directory: Path, pages: Sequence[str], not_found: str | None
) -> bool:
    """Confirm every page against disk, reporting the first that fails; True when all pass."""
    for page in pages:
        try:
            confirm_serves(
                base_url,
                directory,
                page,
                timeout=_CONFIRM_TIMEOUT_SECONDS,
                not_found=not_found,
            )
        except (OSError, SiteServeError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            print(f"error: {page} was not confirmed: {error}", file=sys.stderr)
            return False
    return True


def main(argv: Sequence[str] | None = None, *, stop: StopFlag | None = None) -> int:
    """Serve `--directory` once every page is confirmed, until a stop signal; return the status.

    `stop` is a test seam: a flag already requested returns as soon as the tree is announced.
    """
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    directory: Path = args.directory
    if not directory.is_dir():
        print(f"error: not a directory: {directory}", file=sys.stderr)
        return _EXIT_CANNOT_SERVE
    stop = StopFlag() if stop is None else stop
    # Installed before serving, so a signal that lands while pages are being confirmed is kept
    # and honored the moment the loop starts, rather than killing the process mid-confirm.
    install_stop_handlers(stop)
    return _serve_until_stopped(directory, args, stop)


def _serve_until_stopped(
    directory: Path, args: argparse.Namespace, stop: StopFlag
) -> int:
    """Serve `directory`, confirm `args.pages`, announce the tree, and serve until `stop`."""
    pages: Sequence[str] = args.pages
    not_found: str | None = args.not_found
    with ExitStack() as serving:
        try:
            base_url = serving.enter_context(
                serve_directory(directory, not_found=not_found, port=args.port)
            )
        except SiteServeError as error:
            print(f"error: {error}", file=sys.stderr)
            return _EXIT_CANNOT_SERVE
        except OSError as error:
            where = f"{LOOPBACK_HOST}:{args.port}"
            print(f"error: cannot listen on {where}: {error}", file=sys.stderr)
            return _EXIT_CANNOT_SERVE
        if not _confirm_pages(base_url, directory, pages, not_found):
            return _EXIT_CANNOT_SERVE
        print(f"serving {directory.resolve()} at {base_url}", flush=True)
        wait_for_stop(stop)
    return _EXIT_STOPPED


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
