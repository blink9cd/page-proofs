"""Validate an optional ``base_url`` from a ``browser_pass`` targets file.

Mirrors the host, credential, control-character, query, and fragment checks in
``lighthouse_run``'s option parser, and also rejects backslashes so Python's
``urlsplit`` and WHATWG browser URL parsers cannot disagree on the authority.
No refusal echoes the URL text, because a refused URL may hold credentials.
"""

from __future__ import annotations

import unicodedata
from typing import Final
from urllib.parse import urlsplit, urlunsplit

#: Schemes a targets file's ``base_url`` may use.
URL_SCHEMES: Final = ("http", "https")

#: Unicode category for control characters such as NUL, CR, LF, and DEL.
_CONTROL_CATEGORY: Final = "Cc"


def _holds_whitespace_or_control(text: str) -> bool:
    """Whether any character of ``text`` is whitespace or a control character."""
    return any(
        char.isspace() or unicodedata.category(char) == _CONTROL_CATEGORY
        for char in text
    )


def _host_problem(hostname: str) -> str | None:
    """Why a browser or ``urllib`` cannot safely use ``hostname``, or ``None``."""
    if "%" in hostname:
        return "base_url's host holds a percent-escape"
    if not hostname.isascii():
        return "base_url's host must be ASCII: give a non-ASCII name in xn-- form"
    try:
        hostname.encode("idna")
    except UnicodeError:
        return "base_url's host is not a valid domain name"
    return None


def base_url_problem(text: str) -> str | None:
    """Return why ``text`` is not a valid ``base_url``, or ``None`` when it is."""
    if _holds_whitespace_or_control(text):
        return "base_url holds whitespace or a control character"
    if "\\" in text:
        return "base_url cannot hold a backslash"
    try:
        parts = urlsplit(text)
    except ValueError:
        return "base_url is not well formed"
    if parts.scheme not in URL_SCHEMES:
        return "base_url must be an http:// or https:// url"
    if "@" in parts.netloc:
        return "credentials (user@) are not accepted in base_url"
    if not parts.hostname:
        return "base_url has no host"
    host_problem = _host_problem(parts.hostname)
    if host_problem is not None:
        return host_problem
    try:
        port = parts.port
    except ValueError:
        return "base_url's port is not a number in range"
    if port == 0:
        return "base_url's port is not a number in range"
    if "?" in text:
        return "base_url takes no query"
    if "#" in text:
        return "base_url takes no fragment"
    if not parts.path.isascii():
        return "base_url's path holds a non-ASCII character: percent-encode it"
    return None


def normalize_base_url(text: str) -> str:
    """Lowercase the scheme and netloc of a validated ``base_url`` and drop trailing slashes."""
    parts = urlsplit(text)
    normalized = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "", ""))
    return normalized.rstrip("/")
