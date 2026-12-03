from contextlib import contextmanager, nullcontext
import socket
import unittest
from unittest.mock import MagicMock, patch

from director.higgsfield_media import fetch_completed_mp4


class Response:
    def __init__(self, status, headers=None, data=b""):
        self.status = status
        self.headers = headers or {}
        self.data = data

    def getheader(self, name):
        return self.headers.get(name)

    def read(self, limit):
        return self.data[:limit]


class HiggsfieldMediaTests(unittest.TestCase):
    def test_download_uses_the_validated_socket_and_tls_hostname_without_account_headers(self):
        movie = b"\x00\x00\x00\x08ftypfixture"
        endpoint = ("93.184.216.34", 443)
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", endpoint)]
        raw = MagicMock()
        tls = MagicMock()
        response = Response(200, data=movie)
        with patch("director.higgsfield_media.socket.getaddrinfo", return_value=addresses) as resolve, \
                patch("director.higgsfield_media.socket.socket", return_value=raw), \
                patch("director.higgsfield_media.ssl.create_default_context") as make_ssl, \
                patch("director.higgsfield_media.HTTPConnection") as make_http:
            make_ssl.return_value.wrap_socket.return_value = tls
            http = make_http.return_value
            http.getresponse.return_value = nullcontext(response)
            self.assertEqual(fetch_completed_mp4("https://media.example.org/video.mp4?Signature=opaque%2Ftoken"), movie)
        resolve.assert_called_once_with("media.example.org", 443, type=socket.SOCK_STREAM)
        raw.connect.assert_called_once_with(endpoint)
        make_ssl.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="media.example.org")
        self.assertIs(http.sock, tls)
        http.request.assert_called_once_with("GET", "/video.mp4?Signature=opaque%2Ftoken", headers={
            "Accept": "video/mp4, application/octet-stream", "Accept-Encoding": "identity", "Connection": "close",
        })

    def test_signatures_survive_redirects_and_transport_receives_only_the_public_destination(self):
        seen = []
        movie = b"\x00\x00\x00\x08ftypfixture"

        @contextmanager
        def response(parts, deadline):
            seen.append((parts.hostname, parts.query))
            if len(seen) == 1:
                yield Response(307, {"Location": "https://storage.example.org/video.mp4?Signature=def%2B456"})
            else:
                yield Response(200, data=movie)

        with patch("director.higgsfield_media._pinned_get", side_effect=response):
            self.assertEqual(fetch_completed_mp4("https://result.example.org/video.mp4?Signature=abc%2F123"), movie)
        self.assertEqual(seen, [("result.example.org", "Signature=abc%2F123"),
                                ("storage.example.org", "Signature=def%2B456")])

    def test_literal_private_link_and_resolved_private_host_are_denied_before_connecting(self):
        private_resolver = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with patch("director.higgsfield_media.socket.getaddrinfo", return_value=private_resolver) as resolve, \
                patch("director.higgsfield_media.socket.socket") as connect:
            with self.assertRaises(ValueError):
                fetch_completed_mp4("https://127.0.0.1/video.mp4")
            resolve.assert_not_called()
            with self.assertRaisesRegex(ValueError, "public HTTPS"):
                fetch_completed_mp4("https://storage.example.org/video.mp4")
            resolve.assert_called_once()
            connect.assert_not_called()

    def test_non_mp4_oversized_and_http_failure_are_rejected(self):
        url = "https://storage.example.org/video.mp4?Signature=keep-private"
        cases = (
            (Response(403), "HTTP 403"),
            (Response(200, {"Content-Length": str(33 * 1024 * 1024)}), "32 MiB"),
            (Response(200, {"Content-Length": "4000"}, b"0000ftypcut-short"), "download was incomplete"),
            (Response(200, data=b"<html>Access denied</html>"), "not an MP4"),
        )
        for result, message in cases:
            with self.subTest(message=message):
                with patch("director.higgsfield_media._pinned_get", return_value=nullcontext(result)):
                    with self.assertRaisesRegex(ValueError, message) as failure:
                        fetch_completed_mp4(url)
                self.assertNotIn("keep-private", str(failure.exception))
