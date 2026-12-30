"""Grouped suite: security and hardening checks for loopback_site.

Covers symlink containment, dotfile blocking and .well-known allowlist, duplicate and
case-insensitive Host headers, handler timeout, concurrency cap, and bounded reads, redirect
origin scoping and URL validation, non-origin-form target rejection, defense-in-depth headers
and not-found MIME derivation, port exclusivity on Windows alone, not_found_file wording, and
HTTPError stream closure in _confirm_pages.
"""

# gate-serves: none (serves only temporary trees built at test time)

from __future__ import annotations

import argparse
import http.client
import io
import os
import socket
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import loopback_site  # noqa: E402 - import follows the sys.path bootstrap above
import loopbacksite_confirm  # noqa: E402 - private src/ added by loopback_site
from _fixtures import TIMEOUT, scratch_tree  # noqa: E402 - beside this module
from test_redirects import _redirect_server  # noqa: E402 - beside this module


def _raw_http(base_url: str, raw_request: bytes) -> bytes:
    """Send raw HTTP bytes to `base_url` and return the raw response."""
    port = urlsplit(base_url).port
    chunks = bytearray()
    with socket.create_connection(
        (loopback_site.LOOPBACK_HOST, port), timeout=TIMEOUT
    ) as sock:
        sock.sendall(raw_request)
        while chunk := sock.recv(65536):
            chunks += chunk
    return bytes(chunks)


def _get_headers(
    base_url: str, page: str, host: str | None = None
) -> tuple[int, bytes, http.client.HTTPMessage]:
    """GET `page` at `base_url`, optionally overriding Host."""
    port = urlsplit(base_url).port
    conn = http.client.HTTPConnection(
        loopback_site.LOOPBACK_HOST, port, timeout=TIMEOUT
    )
    try:
        hdrs = {} if host is None else {"Host": host}
        conn.request("GET", page, headers=hdrs)
        reply = conn.getresponse()
        return reply.status, reply.read(), reply.headers
    finally:
        conn.close()


class SymlinkContainmentTests(unittest.TestCase):
    """Symlinks escaping the served directory are refused everywhere."""

    def setUp(self) -> None:
        self.tree = scratch_tree(self)
        self.secret = self.tree.parent / "outside_secret.txt"
        self.secret.write_bytes(b"top-secret-outside\n")

    @unittest.skipIf(os.name == "nt", "symlinks may require elevation on Windows")
    def test_symlink_escape_file_is_refused_by_server_and_helpers(self) -> None:
        escape = self.tree / "escape.html"
        escape.symlink_to(self.secret)
        with self.assertRaises(loopback_site.SiteServeError):
            loopback_site.page_file(self.tree, "/escape.html")
        with self.assertRaisesRegex(loopback_site.SiteServeError, "not-found"):
            loopbacksite_confirm.not_found_file(self.tree, "/escape.html")
        with loopback_site.serve_directory(self.tree) as base_url:
            status, body, _ = _get_headers(base_url, "/escape.html")
            self.assertEqual(status, 404)
            self.assertNotIn(b"top-secret-outside", body)

    @unittest.skipIf(os.name == "nt", "symlinks may require elevation on Windows")
    def test_symlink_index_escape_is_refused(self) -> None:
        sub = self.tree / "sub"
        sub.mkdir()
        (sub / "index.html").symlink_to(self.secret)
        with loopback_site.serve_directory(self.tree) as base_url:
            status, body, _ = _get_headers(base_url, "/sub/")
            self.assertEqual(status, 404)
            self.assertNotIn(b"top-secret-outside", body)

    @unittest.skipIf(os.name == "nt", "symlinks may require elevation on Windows")
    def test_not_found_replaced_by_escaping_symlink_falls_back(self) -> None:
        nf = self.tree / "404.html"
        with loopback_site.serve_directory(self.tree, not_found="/404.html") as base:
            nf.unlink()
            nf.symlink_to(self.secret)
            status, body, _ = _get_headers(base, "/missing")
            self.assertEqual(status, 404)
            self.assertNotIn(b"top-secret-outside", body)

    def test_check_target_contained_refuses_escaped_target_and_index(self) -> None:
        import loopbacksite_server

        handler = object.__new__(loopback_site._LoopbackOnlyHandler)
        handler.directory = str(self.tree)
        self.assertFalse(handler._check_target_contained(str(self.secret)))
        with mock.patch.object(
            loopbacksite_server,
            "_is_contained",
            side_effect=lambda _root, path: path == str(self.tree),
        ):
            self.assertFalse(handler._check_target_contained(str(self.tree)))


class DotfileAndHeadersTests(unittest.TestCase):
    """Dotfiles, Host headers, origin-form targets, defense headers, and port reuse."""

    def setUp(self) -> None:
        self.tree = scratch_tree(self)
        (self.tree / ".env").write_bytes(b"SECRET=1\n")
        git_dir = self.tree / ".git"
        git_dir.mkdir()
        (git_dir / "config").write_bytes(b"[core]\n")
        wk = self.tree / ".well-known"
        wk.mkdir()
        (wk / "security.txt").write_bytes(b"Contact: security@example.com\n")
        (wk / ".hidden").write_bytes(b"nope\n")

    def test_dotfiles_are_blocked_except_well_known(self) -> None:
        with loopback_site.serve_directory(self.tree) as base_url:
            for blocked in ("/.env", "/.git/config", "/%2eenv", "/.well-known/.hidden"):
                with self.subTest(blocked=blocked):
                    status, body, _ = _get_headers(base_url, blocked)
                    self.assertEqual(status, 404)
                    self.assertNotIn(b"SECRET=1", body)
            status, body, _ = _get_headers(base_url, "/.well-known/security.txt")
            self.assertEqual(status, 200)
            self.assertEqual(body, b"Contact: security@example.com\n")

    def test_duplicate_host_header_returns_400(self) -> None:
        with loopback_site.serve_directory(self.tree) as base_url:
            port = urlsplit(base_url).port
            req = (
                f"GET / HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Host: evil.example:{port}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("ascii")
            reply = _raw_http(base_url, req)
            self.assertTrue(reply.startswith(b"HTTP/1.0 400 "), reply[:64])

    def test_uppercase_localhost_host_header_is_accepted(self) -> None:
        with loopback_site.serve_directory(self.tree) as base_url:
            port = urlsplit(base_url).port
            status, _, _ = _get_headers(base_url, "/", host=f"LOCALHOST:{port}")
            self.assertEqual(status, 200)

    def test_non_origin_form_request_target_returns_400(self) -> None:
        with loopback_site.serve_directory(self.tree) as base_url:
            port = urlsplit(base_url).port
            for target in (
                "//evil.example",
                "/\\evil.example",
                "/%5cevil.example",
                "/%5C.env",
                "http://evil.example/",
            ):
                with self.subTest(target=target):
                    req = (
                        f"GET {target} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n"
                    ).encode("ascii")
                    reply = _raw_http(base_url, req)
                    self.assertTrue(reply.startswith(b"HTTP/1.0 400 "), reply[:64])

    def test_has_blocked_dotfile_normalizes_backslashes(self) -> None:
        import loopbacksite_server

        self.assertTrue(loopbacksite_server._has_blocked_dotfile("/foo\\.env"))
        self.assertTrue(loopbacksite_server._has_blocked_dotfile("/%5c.git/config"))

    def test_defense_in_depth_headers_and_not_found_mime(self) -> None:
        (self.tree / "404.txt").write_bytes(b"not here\n")
        with loopback_site.serve_directory(self.tree, not_found="/404.txt") as base_url:
            status, _, hdrs = _get_headers(base_url, "/")
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(hdrs.get("Cross-Origin-Resource-Policy"), "same-origin")
            self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")

            nf_status, nf_body, nf_hdrs = _get_headers(base_url, "/missing")
            self.assertEqual(nf_status, 404)
            self.assertEqual(nf_body, b"not here\n")
            self.assertIn("text/plain", nf_hdrs.get("Content-Type", ""))

    def test_address_reuse_is_off_only_where_it_would_share_a_live_port(self) -> None:
        """Windows alone lets a second server take a port in use, so only it goes without."""
        import loopbacksite_server

        self.assertFalse(loopbacksite_server.reuses_address("win32"))
        for platform in ("darwin", "linux"):
            with self.subTest(platform=platform):
                self.assertTrue(loopbacksite_server.reuses_address(platform))
        self.assertEqual(
            loopback_site._DeepQueueServer.allow_reuse_address,
            loopbacksite_server.reuses_address(sys.platform),
        )

    def test_a_stopped_server_restarts_on_its_port_while_old_connections_linger(
        self,
    ) -> None:
        """A site stopped and served again keeps its origin, even just after a request.

        Regression: with address reuse off everywhere, the lingering connection held the
        port on POSIX and the restart failed as already in use.
        """
        tree = scratch_tree(self)
        with loopback_site.serve_directory(tree) as base:
            port = urlsplit(base).port or 0
            client = socket.create_connection(
                (loopback_site.LOOPBACK_HOST, port), timeout=TIMEOUT
            )
            self.addCleanup(client.close)
            client.sendall(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            self.assertTrue(client.recv(1))
        with loopback_site.serve_directory(tree, port=port) as again:
            self.assertEqual(again, base)

    def test_server_sets_handler_timeout(self) -> None:
        self.assertIsNotNone(loopback_site._LoopbackOnlyHandler.timeout)
        assert loopback_site._LoopbackOnlyHandler.timeout is not None
        self.assertGreater(loopback_site._LoopbackOnlyHandler.timeout, 0)

    def test_plain_dict_headers_and_oversized_not_found_body(self) -> None:
        handler = object.__new__(loopback_site._LoopbackOnlyHandler)
        handler.headers = {"Host": "127.0.0.1:8080"}  # type: ignore[assignment]
        self.assertEqual(handler._request_hosts(), ["127.0.0.1:8080"])
        handler.headers = {}  # type: ignore[assignment]
        self.assertEqual(handler._request_hosts(), [])

        import loopbacksite_server

        with (
            mock.patch.object(loopbacksite_server, "_MAX_NOT_FOUND_BYTES", 4),
            loopback_site.serve_directory(self.tree, not_found="/404.html") as base_url,
        ):
            status, body, _ = _get_headers(base_url, "/missing")
            self.assertEqual(status, 404)
            self.assertNotEqual(body, (self.tree / "404.html").read_bytes())


class ConfirmAndRefreshHardeningTests(unittest.TestCase):
    """Confirm-serves validation, timeouts, redirects, and HTTPError stream closure."""

    def setUp(self) -> None:
        self.tree = scratch_tree(self)

    def test_confirm_serves_rejects_bad_page_and_non_http_base_url(self) -> None:
        with self.assertRaises(loopback_site.SiteServeError):
            loopback_site.confirm_serves(
                "http://127.0.0.1:8080", self.tree, "@evil.example/x", timeout=TIMEOUT
            )
        with self.assertRaises(loopback_site.SiteServeError):
            loopback_site.confirm_serves(
                "file:///etc/passwd", self.tree, "/", timeout=TIMEOUT
            )
        with self.assertRaises(loopback_site.SiteServeError):
            loopback_site.confirm_serves(
                "http://127.0.0.1:8080\r\n", self.tree, "/", timeout=TIMEOUT
            )

    def test_redirect_to_external_origin_or_file_scheme_is_refused(self) -> None:
        for location in ("http://example.com/p", "file:///etc/passwd"):
            with (
                self.subTest(location=location),
                _redirect_server(302, location) as base_url,
            ):
                with self.assertRaises(loopback_site.SiteServeError) as caught:
                    loopback_site.confirm_serves(
                        base_url, self.tree, "/", timeout=TIMEOUT
                    )
                self.assertNotIn("example.com", str(caught.exception))
                self.assertNotIn("/etc/passwd", str(caught.exception))

    def test_redirect_from_public_https_to_loopback_is_refused(self) -> None:
        handler = loopbacksite_confirm._ScopedRedirectHandler()
        for orig_url, dest_url in (
            ("https://example.com/page", "http://127.0.0.1:8080/secret"),
            ("http://127.0.0.1:8080/page", "file:///etc/passwd"),
        ):
            with self.subTest(orig_url=orig_url, dest_url=dest_url):
                req = urllib.request.Request(orig_url)
                fp = io.BytesIO(b"")
                with self.assertRaises(loopback_site.SiteServeError):
                    handler.redirect_request(
                        req,
                        fp,
                        302,
                        "Found",
                        http.client.HTTPMessage(),
                        dest_url,
                    )
                self.assertTrue(fp.closed)

    def test_redirect_across_loopback_ports_is_refused(self) -> None:
        with (
            loopback_site.serve_directory(self.tree) as other_port_url,
            _redirect_server(302, f"{other_port_url}/") as base_url,
        ):
            with self.assertRaises(loopback_site.SiteServeError):
                loopback_site.confirm_serves(base_url, self.tree, "/", timeout=TIMEOUT)

    def test_redirect_normalizes_default_http_and_https_ports(self) -> None:
        handler = loopbacksite_confirm._ScopedRedirectHandler()
        for orig_url, dest_url in (
            ("http://example.com/a", "http://example.com:80/b"),
            ("https://example.com/a", "https://example.com:443/b"),
            ("http://[::1]/a", "http://[::1]:80/b"),
            ("https://[::1]/a", "https://[::1]:443/b"),
            ("http://[2001:DB8::1]:8080/a", "http://[2001:db8::1]:8080/b"),
            ("HTTP://EXAMPLE.COM:80/a", "http://example.com/b"),
        ):
            with self.subTest(orig_url=orig_url, dest_url=dest_url):
                req = urllib.request.Request(orig_url)
                next_req = handler.redirect_request(
                    req,
                    io.BytesIO(b""),
                    302,
                    "Found",
                    http.client.HTTPMessage(),
                    dest_url,
                )
                self.assertIsNotNone(next_req)
                assert next_req is not None
                self.assertEqual(next_req.full_url, dest_url)

    def test_redirect_refuses_cross_port_family_scheme_non_http_and_bad_port(
        self,
    ) -> None:
        handler = loopbacksite_confirm._ScopedRedirectHandler()
        for orig_url, dest_url in (
            ("http://[::1]:8080/a", "http://[::1]:8081/b"),
            ("http://127.0.0.1:8080/a", "http://[::1]:8080/b"),
            ("http://127.0.0.1:8080/a", "https://127.0.0.1:8080/b"),
            ("http://127.0.0.1:8080/a", "ftp://127.0.0.1/a"),
            ("http://127.0.0.1:8080/a", "data:text/plain,hi"),
            ("http://127.0.0.1:8080/a", "http:///path"),
        ):
            with self.subTest(orig_url=orig_url, dest_url=dest_url):
                fp = io.BytesIO(b"")
                with self.assertRaises(loopback_site.SiteServeError):
                    handler.redirect_request(
                        urllib.request.Request(orig_url),
                        fp,
                        302,
                        "Found",
                        http.client.HTTPMessage(),
                        dest_url,
                    )
                self.assertTrue(fp.closed)

        fp = io.BytesIO(b"")
        with self.assertRaises(ValueError):
            handler.redirect_request(
                urllib.request.Request("http://127.0.0.1:8080/a"),
                fp,
                302,
                "Found",
                http.client.HTTPMessage(),
                "http://127.0.0.1:99999/",
            )
        self.assertTrue(fp.closed)

    def test_non_redirect_http_error_propagates_when_following_redirects(self) -> None:
        (self.tree / "only-local.html").write_bytes(b"local\n")
        other = scratch_tree(self, "other-empty")
        with loopback_site.serve_directory(other) as base_url:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                loopback_site.confirm_serves(
                    base_url, self.tree, "/only-local.html", timeout=TIMEOUT
                )
            caught.exception.close()

    def test_bounded_reads_reject_oversized_responses(self) -> None:
        with loopback_site.serve_directory(self.tree) as base_url:
            with mock.patch.object(loopbacksite_confirm, "MAX_RESPONSE_BYTES", 4):
                with self.assertRaises(loopback_site.SiteServeError):
                    loopback_site.confirm_serves(
                        base_url, self.tree, "/", timeout=TIMEOUT
                    )
                with self.assertRaises(loopback_site.SiteServeError):
                    loopback_site.read_meta_refresh(f"{base_url}/", timeout=TIMEOUT)

    def test_control_chars_rejected_in_server_path_page_file_and_refresh(self) -> None:
        for bad in ("/a\x00b", "/a\rb", "/a\nb"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    loopback_site._server_path(bad)
                with self.assertRaises(loopback_site.SiteServeError):
                    loopback_site.page_file(self.tree, bad)
        for bad_url in (
            "http://127.0.0.1:8080/\r\nX-Injected: 1",
            "http://127.0.0.1:8080/\x00",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    loopback_site.read_meta_refresh(bad_url, timeout=TIMEOUT)

    def test_not_found_file_uses_not_found_wording_on_escape(self) -> None:
        with self.assertRaisesRegex(loopback_site.SiteServeError, "the not-found page"):
            loopbacksite_confirm.not_found_file(self.tree, "/../outside.html")

    def test_confirm_pages_closes_http_error_stream(self) -> None:
        closed = False

        class _TrackingError(urllib.error.HTTPError):
            def close(self) -> None:
                nonlocal closed
                closed = True
                super().close()

        err = _TrackingError(
            "http://127.0.0.1:1/", 500, "boom", mock.MagicMock(), io.BytesIO(b"")
        )
        with (
            mock.patch.object(loopback_site, "confirm_serves", side_effect=err),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            ok = loopback_site._confirm_pages(
                "http://127.0.0.1:1", self.tree, ("/",), None
            )
        self.assertFalse(ok)
        self.assertTrue(closed)

    def test_check_target_contained_rejects_uncontained_target_and_index(self) -> None:
        import loopbacksite_server

        handler = object.__new__(loopbacksite_server._LoopbackOnlyHandler)
        handler.directory = str(self.tree)
        with mock.patch.object(
            loopbacksite_server, "_is_contained", return_value=False
        ):
            self.assertFalse(handler._check_target_contained(str(self.tree)))
        with mock.patch.object(
            loopbacksite_server, "_is_contained", side_effect=[True, False]
        ):
            self.assertFalse(handler._check_target_contained(str(self.tree)))
