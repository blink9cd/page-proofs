"""Grouped suite: a reply that ends before its promised length is never read as whole."""

# gate-serves: none (serves only temporary trees built at test time)

from __future__ import annotations

import http.client
import io
import sys
import threading
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import loopback_site  # noqa: E402 - import follows the sys.path bootstrap above
import loopbacksite_confirm  # noqa: E402 - private src/ added by loopback_site
from _fixtures import TIMEOUT, scratch_tree  # noqa: E402 - beside this module

_SENT = b"<!doctype html><title>half</title>"
_MISSING = 100


class _CutShort(BaseHTTPRequestHandler):
    """Promises `_MISSING` more bytes than it sends, then hangs up."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
        """Answer 404 for /absent and 200 otherwise, each cut short."""
        absent = self.path == "/absent"
        self.send_response(HTTPStatus.NOT_FOUND if absent else HTTPStatus.OK)
        self.send_header("Content-Length", str(len(_SENT) + _MISSING))
        self.end_headers()
        self.wfile.write(_SENT)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - inherited
        """Keep the suite's output clean."""


@contextmanager
def _cut_short_server() -> Iterator[str]:
    """The base url of a server whose every reply is cut short."""
    server = HTTPServer((loopback_site.LOOPBACK_HOST, 0), _CutShort)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://{loopback_site.LOOPBACK_HOST}:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=TIMEOUT)
        server.server_close()


class CutShortReplyTest(unittest.TestCase):
    """A sized read hides a short body, so `read_bounded` has to look for one."""

    def test_a_page_cut_short_is_refused_as_that(self) -> None:
        # The file holds exactly what arrived: comparing bytes alone would pass it.
        tree = scratch_tree(self)
        (tree / "index.html").write_bytes(_SENT)
        for follow in (True, False):
            with self.subTest(follow_redirects=follow), _cut_short_server() as base:
                with self.assertRaises(http.client.IncompleteRead) as caught:
                    loopback_site.confirm_serves(
                        base, tree, "/", timeout=TIMEOUT, follow_redirects=follow
                    )
                self.assertEqual(caught.exception.partial, _SENT)
                self.assertEqual(caught.exception.expected, _MISSING)

    def test_a_not_found_page_cut_short_is_refused_too(self) -> None:
        tree = scratch_tree(self)
        (tree / "404.html").write_bytes(_SENT)
        with _cut_short_server() as base:
            with self.assertRaises(http.client.IncompleteRead):
                loopback_site.confirm_serves(
                    base, tree, "/absent", timeout=TIMEOUT, not_found="404.html"
                )

    def test_a_stream_with_no_declared_length_is_read_to_its_end(self) -> None:
        self.assertEqual(loopbacksite_confirm.read_bounded(io.BytesIO(_SENT)), _SENT)


if __name__ == "__main__":  # pragma: no cover - test entry point
    unittest.main()
