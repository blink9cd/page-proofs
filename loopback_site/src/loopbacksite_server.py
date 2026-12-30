"""Loopback-only HTTP server and static-file handler for `loopback_site`.

Private to `loopback_site`: lives in `src/` so callers import from `loopback_site`.
Enforces loopback `Host` origin checks, symlink containment within the served root,
dotfile blocking (with `/.well-known/` allowed), origin-form request targets, defense-in-depth
response headers, bounded concurrency, handler socket timeouts, and bounded not-found reads.

Entry point assumptions: imported by `loopback_site` alone. Standard library only.
"""

from __future__ import annotations

import io
import os
import socket
import socketserver
import sys
import threading
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, urlsplit

from loopbacksite_refresh import LOOPBACK_HOSTS

#: The Content-Type an HTML not-found file is answered with, naming UTF-8 explicitly.
NOT_FOUND_CONTENT_TYPE = "text/html; charset=utf-8"

#: How many connections may wait for the accept loop at once.
_REQUEST_QUEUE_DEPTH = 128

#: Maximum concurrent handler threads allowed on one server instance.
_MAX_CONCURRENT_REQUESTS = 64

#: Per-connection socket timeout (seconds) on `_LoopbackOnlyHandler`.
_HANDLER_TIMEOUT_SECONDS = 30.0

#: Maximum bytes read from a custom `--not-found` file before falling back to default 404.
_MAX_NOT_FOUND_BYTES = 16 * 1024 * 1024

#: Index filenames that `SimpleHTTPRequestHandler.send_head` serves for a directory.
_INDEX_NAMES = ("index.html", "index.htm")

#: Dot-prefixed top-level segment explicitly allowed (RFC 8615).
_WELL_KNOWN = ".well-known"

#: What a client hanging up mid-request raises in the handler.
_CLIENT_HANG_UPS = (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)


def _is_encodable_path(path: str) -> bool:
    """Whether `open()` could even try `path`, rather than refusing it with ValueError."""
    if "\0" in path:
        return False
    try:
        os.fsencode(path)
    # Windows encodes file names with `surrogatepass`, so a lone surrogate reaches the OS.
    except ValueError:  # pragma: only-on posix
        return False
    return True


def _is_contained(
    root: str | os.PathLike[str], candidate: str | os.PathLike[str]
) -> bool:
    """Whether `candidate` resolves inside `root` after following symlinks."""
    return Path(os.path.realpath(candidate)).is_relative_to(
        Path(os.path.realpath(root))
    )


def _has_blocked_dotfile(request_target: str) -> bool:
    """Whether `request_target` names any dot-prefixed segment outside `/.well-known/`."""
    decoded = unquote(urlsplit(request_target).path)
    segments = [
        seg
        for seg in decoded.replace("\\", "/").split("/")
        if seg not in ("", ".", "..")
    ]
    for idx, segment in enumerate(segments):
        if segment.startswith(".") and not (idx == 0 and segment == _WELL_KNOWN):
            return True
    return False


def _own_hosts(port: int) -> frozenset[str]:
    """The `Host` values a browser sends for this server: either loopback name, with its port."""
    return frozenset(f"{name}:{port}" for name in LOOPBACK_HOSTS)


def reuses_address(platform: str) -> bool:
    """Whether a server on `platform` binds with `SO_REUSEADDR`.

    On POSIX the option only lets a restarted server take back a port whose old connections
    are still closing; a port with a live listener is refused all the same. On Windows it
    would let a second server share a port in use, so there the option stays off.
    """
    return platform != "win32"


class _DeepQueueServer(ThreadingHTTPServer):
    """A threading HTTP server with a deep listen queue, port exclusivity, and concurrency cap."""

    allow_reuse_address = reuses_address(sys.platform)
    request_queue_size = _REQUEST_QUEUE_DEPTH

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[socketserver.BaseRequestHandler] | object,
    ) -> None:
        """Initialize the server with a bounded concurrency semaphore."""
        self._request_slots = threading.BoundedSemaphore(_MAX_CONCURRENT_REQUESTS)
        super().__init__(server_address, RequestHandlerClass)  # type: ignore[arg-type]

    def process_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> None:
        """Acquire a concurrency slot before spawning a handler thread."""
        self._request_slots.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:  # pragma: no cover - thread creation failure
            self._request_slots.release()
            raise

    def process_request_thread(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> None:
        """Run one request thread and always release its concurrency slot."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def handle_error(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> None:
        """Drop a client's hang-up silently; report every other handler failure as usual."""
        if isinstance(sys.exception(), _CLIENT_HANG_UPS):
            return
        super().handle_error(request, client_address)


class _LoopbackOnlyHandler(SimpleHTTPRequestHandler):
    """A static-file handler that answers only its own loopback origin, and logs nothing."""

    timeout = _HANDLER_TIMEOUT_SECONDS

    def __init__(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
        server: socketserver.BaseServer,
        *,
        directory: str,
        not_found: Path | None,
    ) -> None:
        """Keep the not-found file FIRST: the base initializer handles the whole request."""
        self._not_found = not_found
        super().__init__(request, client_address, server, directory=directory)

    def end_headers(self) -> None:
        """Emit defense-in-depth security headers before finalizing every response."""
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def _request_hosts(self) -> list[str]:
        """All `Host` header values on this request, handling plain-dict HTTP/0.9 headers."""
        if hasattr(self.headers, "get_all"):
            return self.headers.get_all("Host") or []
        raw = self.headers.get("Host")
        return [raw] if raw is not None else []

    def _check_host(self) -> bool:
        """Verify exactly one `Host` header matching this loopback port; send 400/403 on failure."""
        hosts = self._request_hosts()
        if len(hosts) > 1:
            self.send_error(HTTPStatus.BAD_REQUEST, "duplicate Host header")
            return False
        port = self.connection.getsockname()[1]
        if not hosts or hosts[0].lower() not in _own_hosts(port):
            self.send_error(
                HTTPStatus.FORBIDDEN, "this server answers only its own loopback origin"
            )
            return False
        return True

    def _check_target_contained(self, translated: str) -> bool:
        """Return True if `translated` (and any directory index) resolves inside `self.directory`."""
        if not _is_contained(self.directory, translated):
            return False
        if os.path.isdir(translated):
            for index in _INDEX_NAMES:
                candidate = os.path.join(translated, index)
                if os.path.lexists(candidate) and not _is_contained(
                    self.directory, candidate
                ):
                    return False
        return True

    def _raw_target(self) -> str:
        """The raw request target before stdlib `parse_request` collapses leading `//`."""
        raw: bytes = getattr(self, "raw_requestline", b"")
        parts = raw.decode("iso-8859-1").split()
        return parts[1] if len(parts) >= 2 else self.path  # pragma: no branch

    def send_head(self) -> io.BytesIO | BinaryIO | None:
        """Enforce Host, target form, dotfile, and symlink containment before serving."""
        if not self._check_host():
            return None
        target = self._raw_target()
        if (
            not target.startswith("/")
            or target.startswith("//")
            or "\\" in target
            or "%5c" in target.lower()
        ):
            self.send_error(HTTPStatus.BAD_REQUEST, "invalid request target")
            return None
        if _has_blocked_dotfile(self.path):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        translated = self.translate_path(self.path)
        if not _is_encodable_path(translated) or not self._check_target_contained(
            translated
        ):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        return super().send_head()

    def _not_found_content_type(self) -> str:
        """Derive Content-Type for the not-found file, naming UTF-8 for HTML."""
        assert self._not_found is not None
        guessed = self.guess_type(str(self._not_found))
        return NOT_FOUND_CONTENT_TYPE if guessed == "text/html" else guessed

    def send_error(
        self, code: int, message: str | None = None, explain: str | None = None
    ) -> None:
        """Answer a 404 with the not-found file when there is one; any other error as usual."""
        body = self._not_found_body() if code == HTTPStatus.NOT_FOUND else None
        if body is None:
            super().send_error(code, message, explain)
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.send_header("Content-Type", self._not_found_content_type())
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def list_directory(self, path: str | os.PathLike[str]) -> io.BytesIO | None:
        """List a directory with no index as usual, unless there is a not-found file."""
        if self._not_found is None:
            return super().list_directory(path)
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def _not_found_body(self) -> bytes | None:
        """The not-found file's bytes if contained and within size cap, or None."""
        if self._not_found is None or not _is_contained(
            self.directory, self._not_found
        ):
            return None
        try:
            with self._not_found.open("rb") as handle:
                data = handle.read(_MAX_NOT_FOUND_BYTES + 1)
        except OSError:
            return None
        return None if len(data) > _MAX_NOT_FOUND_BYTES else data

    def log_message(self, format: str, *args: object) -> None:
        """Drop the access-log line; callers report what they served themselves."""
