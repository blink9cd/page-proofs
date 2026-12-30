"""Which file a server path names, and the proof that a server answers with it.

Private to `loopback_site`: it lives in that folder's `src/`, and nothing outside that folder
imports it. Its name carries the tool's prefix, so it cannot shadow another tool's module
on `sys.path`. `loopback_site` re-exports `SiteServeError`, `INDEX_DOCUMENT`, `page_file` and
`confirm_serves`, which is how every caller reaches them.

This half reads the disk and fetches over HTTP; the serving itself stays in `loopback_site`.

Entry point assumptions: imported by `loopback_site` alone. Standard library only.
"""

from __future__ import annotations

import os
import stat
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.client import HTTPMessage, IncompleteRead
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "atomic_write"))
import atomic_write  # noqa: E402 - import follows the sys.path bootstrap above

#: The file a static server answers a directory url with.
INDEX_DOCUMENT = "index.html"

#: Maximum bytes read from an HTTP response before refusing it.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
#: Maximum bytes read from a local expected file via read_bytes_nofollow.
_MAX_EXPECTED_FILE_BYTES = 16 * 1024 * 1024

#: Chunk size for bounded HTTP response reads.
_READ_CHUNK_BYTES = 64 * 1024

#: Schemes allowed for `base_url` and followed redirects, with their default ports.
_DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}
_HTTP_SCHEMES = frozenset(_DEFAULT_PORTS)


class SiteServeError(RuntimeError):
    """The tree cannot be served honestly: a page answered wrong, or a not-found file is absent."""


def _has_control_char(text: str) -> bool:
    """Whether `text` contains NUL, any C0 control, or DEL."""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def read_bounded(stream: IO[bytes], *, limit: int | None = None) -> bytes:
    """Read `stream` whole, in bounded chunks.

    Raises:
        SiteServeError: the body exceeds `limit`.
        http.client.IncompleteRead: the server hung up before the length it promised.
    """
    cap = MAX_RESPONSE_BYTES if limit is None else limit
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(min(_READ_CHUNK_BYTES, cap - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise SiteServeError(f"response exceeded {cap} byte limit")
        chunks.append(chunk)
    body = b"".join(chunks)
    # Unlike `read()`, a sized read never raises for a body cut short: it only leaves the
    # reply's `length`, the bytes still owed, above zero. `None` is a length never declared.
    owed = getattr(stream, "length", None)
    if isinstance(owed, int) and owed > 0:
        raise IncompleteRead(body, owed)
    return body


def page_file(directory: Path, page: str) -> Path:
    """The file under `directory` a static server answers the server path `page` with.

    Checks both lexical and resolved (symlink-following) containment so neither `..` nor a
    symlink can escape `directory`, and refuses control characters including NUL.

    Raises:
        SiteServeError: `page` contains control characters or names a file outside `directory`.
    """
    if _has_control_char(page):
        raise SiteServeError(f"the page {page!r} contains a control character")
    relative = page.lstrip("/")
    if not relative or relative.endswith("/"):
        relative += INDEX_DOCUMENT
    candidate = directory / relative
    normalized = Path(os.path.abspath(candidate))
    lexical_ok = normalized.is_relative_to(os.path.abspath(directory))
    resolved_ok = Path(os.path.realpath(normalized)).is_relative_to(
        Path(os.path.realpath(directory))
    )
    if not (lexical_ok and resolved_ok):
        raise SiteServeError(f"the page {page} names a file outside {directory.name}/")
    return candidate


def _not_found_path(directory: Path, not_found: str) -> Path:
    """The one path the server path `not_found` names under `directory`, `..` resolved lexically."""
    return Path(os.path.abspath(page_file(directory, not_found)))


def not_found_file(directory: Path, not_found: str) -> Path:
    """The file under `directory` that the server path `not_found` names.

    Raises:
        SiteServeError: it names no file, or a file outside `directory`.
    """
    try:
        candidate = _not_found_path(directory, not_found)
    except SiteServeError as error:
        raise SiteServeError(
            f"the not-found page {not_found} names no file in {directory.name}/"
        ) from error
    if not candidate.is_file():
        raise SiteServeError(
            f"the not-found page {not_found} names no file in {directory.name}/"
        )
    return candidate


class _KeepRedirects(urllib.request.HTTPRedirectHandler):
    """Hand a redirect back as the answer, rather than fetching the page it points at.

    A subclass of the redirect handler, so `build_opener` installs it in place of the one that
    follows. Every redirect status is declined before its address is read: the base handler
    parses `Location` before it would ask `redirect_request`, and a malformed address makes
    that parse raise a `ValueError` quoting part of the header. Declined, the redirect falls
    through to the opener's default, which raises it as an `HTTPError` naming its status,
    never its address.
    """

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
    ) -> None:
        """Follow nothing, and read nothing of where the redirect points."""
        return None

    # The same statuses the base handler follows, each declined the same way.
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _no_proxy() -> urllib.request.ProxyHandler:
    """A proxy handler that proxies nothing.

    `build_opener` otherwise adds one that reads `http_proxy` / `HTTP_PROXY` and the system
    proxy settings, and `proxy_bypass` does not exempt `127.0.0.1` once a proxy is set: a
    loopback read would be sent to the proxy host. An explicit empty one replaces it.
    """
    return urllib.request.ProxyHandler({})


def _origin(url: str) -> tuple[str, str, int] | None:
    """Normalized ``(scheme, host, port)`` for an http/https *url*, or ``None``."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    port = parts.port if parts.port is not None else _DEFAULT_PORTS[scheme]
    return scheme, parts.hostname.lower(), port


class _ScopedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http/https targets on the exact same origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Allow strict same-origin http/https redirects; refuse anything else."""
        try:
            orig_origin = _origin(req.full_url)
            dest_origin = _origin(newurl)
        except ValueError:
            fp.close()
            raise
        if orig_origin is None or dest_origin is None or dest_origin != orig_origin:
            fp.close()
            raise SiteServeError("redirect to a disallowed address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


#: Fetches a page without following a redirect.
NO_REDIRECTS = urllib.request.build_opener(_no_proxy(), _KeepRedirects)

#: Fetches a page following strict same-origin http/https redirects, never proxied.
FOLLOWS_REDIRECTS = urllib.request.build_opener(_no_proxy(), _ScopedRedirectHandler)

#: Why a followed page is refused when a redirect points at an address urllib cannot parse.
#: It names the page only: the parse error quotes part of the `Location` header.
_UNPARSABLE_REDIRECT = "{page}: the server answered a redirect to an unparsable address"


def _fetch_any_status(url: str, *, timeout: float) -> tuple[int, bytes]:
    """GET `url`, following no redirect; return its status and body, an error status's included."""
    try:
        with NO_REDIRECTS.open(url, timeout=timeout) as reply:
            return reply.status, read_bounded(reply)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, read_bounded(error)


def _is_redirect(status: int) -> bool:
    """Whether `status` is a 3xx: an answer pointing at another address, not the page."""
    return HTTPStatus.MULTIPLE_CHOICES <= status < HTTPStatus.BAD_REQUEST


def _fetch_refusing_redirects(url: str, page: str, *, timeout: float) -> bytes:
    """GET `url` and return its body; a redirect refuses `page` rather than being followed."""
    try:
        with NO_REDIRECTS.open(url, timeout=timeout) as reply:
            return read_bounded(reply)
    except urllib.error.HTTPError as error:
        if not _is_redirect(error.code):
            raise
        with error:
            raise SiteServeError(
                f"{page}: the server answered {error.code}, a redirect, not the page"
            ) from error


def _fetch_page(
    url: str, page: str, *, timeout: float, follow_redirects: bool
) -> bytes:
    """GET `url` and return its body, following a redirect only when told to."""
    if not follow_redirects:
        return _fetch_refusing_redirects(url, page, timeout=timeout)
    followed = _fetch_following(url, timeout=timeout)
    if followed is None:
        # Raised here, outside the `except` block, so not even `__context__` carries the header.
        raise SiteServeError(_UNPARSABLE_REDIRECT.format(page=page))
    return followed


def _fetch_following(url: str, *, timeout: float) -> bytes | None:
    """GET `url` following scoped redirects; `None` on unparsable or disallowed redirect."""
    try:
        reply = FOLLOWS_REDIRECTS.open(url, timeout=timeout)
    except ValueError:
        return None
    except urllib.error.HTTPError as error:
        if _is_redirect(error.code):
            error.close()
            return None
        raise
    with reply:
        return read_bounded(reply)


def _validate_request_target(base_url: str, page: str) -> str:
    """Require an http/https `base_url` and a `/`-rooted `page`; return their joined URL."""
    if not page.startswith("/") or _has_control_char(page):
        raise SiteServeError(f"the page {page!r} must start with /")
    if _has_control_char(base_url):
        raise SiteServeError("base_url must not contain control characters")
    parsed = urlsplit(base_url)
    if parsed.scheme not in _HTTP_SCHEMES or not parsed.netloc:
        raise SiteServeError(f"base_url {base_url!r} must be an http or https URL")
    return base_url + page


def _is_plain_regular_file(path: Path) -> bool:
    """True when *path* is an existing non-link regular file."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return not atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ) and stat.S_ISREG(info.st_mode)


def _confirm_answers_not_found(
    url: str, directory: Path, page: str, *, timeout: float, not_found: str
) -> None:
    """Require `page`, which has no file, to answer 404 with exactly the not-found file."""
    not_found_path = _not_found_path(directory, not_found)
    expected = atomic_write.read_bytes_nofollow(
        not_found_path, max_bytes=_MAX_EXPECTED_FILE_BYTES
    ).data
    status, served = _fetch_any_status(url, timeout=timeout)
    if (status, served) != (HTTPStatus.NOT_FOUND, expected):
        raise SiteServeError(
            f"{page}: the server did not answer 404 with {not_found_path.name} "
            f"from {directory.name}/ (it answered {status})"
        )


def confirm_serves(
    base_url: str,
    directory: Path,
    page: str,
    *,
    timeout: float,
    not_found: str | None = None,
    follow_redirects: bool = True,
) -> None:
    """Fetch `page` and require exactly the bytes of its file under `directory`."""
    url = _validate_request_target(base_url, page)
    expected_file = page_file(directory, page)
    if not_found is not None and not _is_plain_regular_file(expected_file):
        _confirm_answers_not_found(
            url, directory, page, timeout=timeout, not_found=not_found
        )
        return
    expected = atomic_write.read_bytes_nofollow(
        expected_file, max_bytes=_MAX_EXPECTED_FILE_BYTES
    ).data
    served = _fetch_page(url, page, timeout=timeout, follow_redirects=follow_redirects)
    if served != expected:
        raise SiteServeError(
            f"{page}: the server did not answer with {expected_file.name} "
            f"from {directory.name}/"
        )
