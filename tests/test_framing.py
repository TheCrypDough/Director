import tempfile
from pathlib import Path
import unittest

from director.catalog import Catalog
from director.framing import PHOTOSHOP_APP13, XMP_APP1
from director.shotdeck import import_deck
from media_fixtures import JPEG, deck


def segment(marker, value):
    return bytes([255, marker]) + (len(value) + 2).to_bytes(2, "big") + value


def xmp(content):
    packet = ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
              'xmlns:dc="http://purl.org/dc/elements/1.1/" '
              'xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/">' + content + '</rdf:RDF>')
    return segment(0xe1, XMP_APP1 + packet.encode())


def iptc(*fields):
    tags = b"".join(bytes([0x1c, 2, field]) + len(value).to_bytes(2, "big") + value for field, value in fields)
    resource = b"8BIM\x04\x04\0\0" + len(tags).to_bytes(4, "big") + tags
    return segment(0xed, PHOTOSHOP_APP13 + resource + (b"\0" if len(tags) % 2 else b""))


class FramingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.catalog = Catalog(Path(tmp.name))
        self.counter = 0

    def imported(self, name, metadata=b"", defaults=None):
        self.counter += 1
        data = JPEG[:2] + segment(0xfe, str(self.counter).encode()) + metadata + JPEG[2:]
        imported = import_deck(self.catalog, deck((name, data)), defaults)
        sid, = imported["ids"]
        self.assertEqual(self.catalog.media_path(sid).read_bytes(), data)
        return self.catalog.get(sid)

    def test_structured_filename_tags_and_words(self):
        for filename, expected in [
            ("scene [Extreme_Close-Up].jpg", "Extreme close-up"),
            ("scene__shot-size=MCU__002.jpg","Medium close-up"),
            ("scene - full shot - 002.jpg","Full shot"),
            ("scene [over-the-shoulder shot].jpg","Over-the-shoulder shot"),
            ("scene__framing=POV.jpg","Point-of-view shot"),
            ("clip_07_medium_close_up.jpg","Medium close-up"),
            ("Long Shot (2019).jpg",""),
            ("Close-Up (1990) - 001.jpg",""),
            ("The-Wide-Awake-Movie.jpg",""),
            ("Logan - MCU - 003.jpg",""),
            ("The_closeupper_003.jpg",""),
            ("scene [Wide shot] [Close-up].jpg",""),
        ]:
            with self.subTest(filename=filename):
                shot = self.imported(filename)
                self.assertEqual(shot["shot_size"],expected)
                if expected:
                    self.assertTrue(shot["title"].startswith(expected + " · "))

    def test_xmp_attribute_property_and_subject_keyword(self):
        keywords = '<dc:subject><rdf:Bag><rdf:li>night</rdf:li><rdf:li>medium-wide shot</rdf:li></rdf:Bag></dc:subject>'
        for text, expected in [
            ('<rdf:Description xmpDM:shotSize="ECU"/>',"Extreme close-up"),
            ('<rdf:Description><xmpDM:shotSize>WS</xmpDM:shotSize></rdf:Description>',"Wide shot"),
            ('<rdf:Description>'+keywords+'</rdf:Description>',"Medium wide shot"),
            ('<rdf:Description><dc:description>A close-up of the actor</dc:description></rdf:Description>',""),
            ('<rdf:Description><dc:subject><rdf:Bag><rdf:li>MCU</rdf:li></rdf:Bag></dc:subject></rdf:Description>',""),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.imported("001.jpg",xmp(text))["shot_size"],expected)
        conflicting = xmp('<rdf:Description xmpDM:shotSize="CU"/>')
        self.assertEqual(self.imported("scene [full shot].jpg",conflicting)["shot_size"],"")
        self.assertEqual(self.imported("scene [full shot].jpg",conflicting,{"shot_size":"Manual framing"})["shot_size"],"Manual framing")

    def test_iptc_reads_only_whole_keywords_and_edits_survive_duplicate(self):
        packet = iptc((25,b"extreme wide shot"),(120,b"close-up"))
        shot = self.imported("frame.jpg",packet)
        self.assertEqual(shot["shot_size"],"Extreme wide shot")
        data = self.catalog.media_path(shot["id"]).read_bytes()
        self.catalog.update_shot(shot["id"],{"shot_size":"Owner framing"})
        again = import_deck(self.catalog,deck(("renamed [Full shot].jpg",data)))
        self.assertEqual(again["imported"],0)
        self.assertEqual(self.catalog.get(shot["id"])["shot_size"],"Owner framing")
        self.assertEqual(self.imported("x.jpg",iptc((25,b"medium shot / close-up")))["shot_size"],"")

    def test_malformed_or_unsafe_packets_leave_reference_usable(self):
        for packet in (
            segment(0xe1,XMP_APP1+b'<!DOCTYPE x [<!ENTITY sample "Wide shot">]><x>&sample;</x>'),
            segment(0xe1,XMP_APP1+b'<broken'),
            segment(0xe1,XMP_APP1+b'\x00invalid'),
            segment(0xed,PHOTOSHOP_APP13+b'8BIM\x04\x04\0\0\xff\xff\xff\xffbad'),
            segment(0xe1,XMP_APP1+b"<x/>")*9,
        ):
            with self.subTest(packet=packet[:32]):
                self.assertEqual(self.imported("001.jpg",packet)["shot_size"],"")
