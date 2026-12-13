"""Only opt-in, bounded publisher thumbnails can cross the local preview route."""
from base64 import b64encode
import struct
from unittest import TestCase
from unittest.mock import patch

from director.drop_previews import MAX_BYTES, fetch_thumbnail
from media_fixtures import JPEG


IMAGE = "https://community.shotdeck.com/wp-content/uploads/2026/12/quiet-768x512.jpeg"


class ThumbnailTests(TestCase):
    def setUp(self):
        mock = patch("director.drop_previews.HTTPSConnection")
        self.connection = mock.start()
        self.addCleanup(mock.stop)
        self.client = self.connection.return_value
        self.response = self.client.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.getheader.return_value = "image/jpeg"
        self.response.read.return_value = JPEG

    def test_direct_get_reuses_neither_host_headers_nor_credentials(self):
        self.assertEqual(fetch_thumbnail(IMAGE), "data:image/jpeg;base64," + b64encode(JPEG).decode())
        self.assertEqual(self.connection.call_args.args, ("community.shotdeck.com",))
        self.client.request.assert_called_once_with("GET", "/wp-content/uploads/2026/12/quiet-768x512.jpeg",
                                                   headers={"Accept": "image/jpeg, image/png"})
        self.response.read.assert_called_once_with(MAX_BYTES+1)
        self.client.close.assert_called_once()

    def test_bad_links_do_not_open_a_connection(self):
        for bad in (IMAGE.replace("community.", "other."), IMAGE + "?url=private", IMAGE + "#fragment",
                    IMAGE.replace("quiet", "../other"), IMAGE.replace("quiet", "%2e%2e%2Fother")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fetch_thumbnail(bad)
        self.connection.assert_not_called()

    def test_rejects_redirects_bad_images_large_bodies_and_large_dimensions(self):
        giant = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 8000, 8000) + bytes(30) + b"IEND\xaeB\x60\x82"
        for status, mime, body in ((302, "image/jpeg", JPEG), (403, "image/jpeg", JPEG),
                                   (200, "image/svg+xml", JPEG), (200, "image/png", giant),
                                   (200, "image/png", JPEG), (200, "image/jpeg", b"<html>"),
                                   (200, "image/jpeg", bytes(MAX_BYTES+1))):
            self.response.status = status
            self.response.getheader.return_value = mime
            self.response.read.return_value = body
            with self.subTest(status=status, mime=mime), self.assertRaises(ValueError):
                fetch_thumbnail(IMAGE)
