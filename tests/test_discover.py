import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from director.catalog import Catalog
from director.discover import CARD_FIELDS, MAX_CREDIT_FACETS, discover
from director.server import LocalServer
from media_fixtures import JPEG


def import_frame(catalog, number, **metadata):
    jpeg = JPEG[:2] + b"\xff\xfe\x00\x04" + number.to_bytes(2, "big") + JPEG[2:]
    return catalog.import_shot(dict(title=f"Reference {number}", image_base64=base64.b64encode(jpeg).decode(),
                                    **metadata))


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = Catalog(Path(temp.name))

    def add(self, number, **metadata):
        return import_frame(self.catalog, number, **metadata)

    def assert_linked_filters_match(self, result, collection="all"):
        for cards in result.values():
            for card in cards:
                matched = self.catalog.search(dict(collection=collection, page_size=100, **card["filters"]))
                self.assertEqual(matched["total"], card["count"], card["filters"])
                self.assertIn(card["shot"]["id"], [shot["id"] for shot in matched["shots"]])
                self.assertEqual(set(card["shot"]), set(CARD_FIELDS))

    def test_title_editions_rank_by_year_and_choose_framed_covers(self):
        cover = self.add(1, film="Tide Line", year="2026", media_type="Movie", shot_size="Wide shot")
        self.add(2, film="TIDE LINE", year="2026", media_type="Movie")
        self.add(3, film="Tide Line", year="2011", media_type="Movie")
        self.add(4, film="Tide Line", media_type="Movie")
        self.add(5, film="Tide Line", year="2026")
        self.add(6, film="Tide Line", year="2025", media_type="TV")
        self.add(7, film="Unknown", year="2011", media_type="Movie")
        self.add(8, year="2030")

        result = discover(self.catalog)
        titles = result["titles"]
        self.assertEqual([(entry["film"], entry["year"], entry["media_type"], entry["count"]) for entry in titles], [
            ("Tide Line", "2026", "Movie", 2),
            ("Tide Line", "2026", "Unclassified", 1),
            ("Tide Line", "2025", "TV", 1),
            ("Tide Line", "2011", "Movie", 1),
            ("Unknown", "2011", "Movie", 1),
            ("Tide Line", "", "Movie", 4),
        ])
        self.assertEqual(titles[0]["shot"]["id"], cover["id"])
        self.assertNotIn("year", titles[-1]["filters"])
        self.assert_linked_filters_match(result)

    def test_credit_filters_reuse_combined_catalog_values_and_explicit_tags(self):
        cover = self.add(1, film="First title", year="2026", shot_size="Close-up",
                         director="Renata Álvarez, Alex Dean, Jr.; Film & Company",
                         cinematographer="Alma Bright, Orrin Cho, III",
                         tags=["Performer: Edith Camp", "PERFORMER: edith camp", "Performer: Zane Poe",
                               "Actor: No entry", "Subject performer: No entry", "Performer:", "Performer: Unknown"])
        self.add(2, film="Second title", year="2024", director="RENATA ÁLVAREZ", cinematographer="Alma Bright",
                 tags=["Performer:edith camp", "Unknown performer"])
        self.add(3, film="SECOND TITLE", director="Renata Álvarez; Renata Álvarez", cinematographer="Uncredited")
        self.add(4, director="Film & Company", cinematographer="Pat Black", tags=["Performer: Alma Bright"])

        result = discover(self.catalog)
        directors = result["directors"]
        self.assertEqual([(entry["name"], entry["count"], entry["titles"]) for entry in directors], [
            ("Renata Álvarez", 3, 2), ("Film & Company", 2, 1), ("Alex Dean, Jr.", 1, 1),
        ])
        self.assertEqual(directors[-1]["shot"]["id"], cover["id"])
        self.assertEqual(set(directors[0]["filters"]["director"]), {
            "Renata Álvarez, Alex Dean, Jr.; Film & Company", "RENATA ÁLVAREZ", "Renata Álvarez; Renata Álvarez",
        })
        self.assertEqual([entry["name"] for entry in result["cinematographers"]],
                         ["Alma Bright", "Orrin Cho, III", "Pat Black"])
        self.assertEqual([(entry["name"], entry["count"], entry["titles"]) for entry in result["performers"]], [
            ("edith camp", 2, 2), ("Alma Bright", 1, 0), ("Zane Poe", 1, 1),
        ])
        self.assertEqual(set(result["performers"][0]["filters"]["tag"]),
                         {"Performer: Edith Camp", "Performer:edith camp"})
        self.assert_linked_filters_match(result)

    def test_credit_covers_use_distinct_framed_shots_where_available(self):
        first = self.add(1, film="Tide Line", director="Aster Gray", shot_size="Close-up",
                         provenance_kind="shotdeck_reference")
        second = self.add(2, film="Tide Line", director="Aster Gray", cinematographer="Brim Hall",
                          tags=["Performer: Cecil Page"], shot_size="Wide shot", provenance_kind="shotdeck_reference")
        third = self.add(3, film="Tide Line", cinematographer="Brim Hall", tags=["Performer: Cecil Page"],
                         shot_size="Full shot", provenance_kind="shotdeck_reference")
        result = discover(self.catalog, "shotdeck")
        self.assertEqual(result["directors"][0]["shot"]["id"], first["id"])
        self.assertEqual({result[shelf][0]["shot"]["id"] for shelf in ("cinematographers", "performers")},
                         {second["id"], third["id"]})
        self.assert_linked_filters_match(result, "shotdeck")

        framed = self.add(4, film="Docks", director="Aster Gray", cinematographer="Brim Hall",
                          tags=["Performer: Cecil Page"], shot_size="Full shot", provenance_kind="director_original")
        unframed = self.add(5, film="Docks", director="Aster Gray", provenance_kind="director_original")
        result = discover(self.catalog, "director_originals")
        self.assertEqual(result["directors"][0]["shot"]["id"], unframed["id"])
        self.assertTrue(all(result[shelf][0]["shot"]["id"] == framed["id"]
                            for shelf in ("cinematographers", "performers")))
        self.assert_linked_filters_match(result, "director_originals")

    def test_uses_only_active_shots_in_the_requested_collection(self):
        self.add(1, film="Same title", director="Shared", tags=["Performer: Shared"],
                 provenance_kind="shotdeck_reference")
        self.add(2, film="Same title", director="Shared", tags=["Performer: Shared"],
                 provenance_kind="director_original")
        self.add(3, film="Personal", director="Personal", tags=["Performer: Personal"])
        archived = self.add(4, film="Archived", director="Hidden", provenance_kind="shotdeck_reference")
        trashed = self.add(5, film="Trashed", director="Hidden", provenance_kind="director_original")
        retired = self.add(6, film="Retired", director="Hidden")
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": [archived["id"]]})
        self.catalog.set_shot_lifecycle({"action": "trash", "ids": [trashed["id"]]})
        with self.catalog._db() as db:
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (retired["id"],))

        for collection, count, films in [("all", 2, {"Personal", "Same title"}),
                                         ("shotdeck", 1, {"Same title"}),
                                         ("director_originals", 1, {"Same title"})]:
            with self.subTest(collection=collection):
                result = discover(self.catalog, collection)
                self.assertEqual({entry["film"] for entry in result["titles"]}, films)
                directors = {person["name"]: person["count"] for person in result["directors"]}
                self.assertEqual(directors, {"Shared": count, **({"Personal": 1} if collection == "all" else {})})
                self.assert_linked_filters_match(result, collection)

    def test_large_credit_group_fits_a_library_query_with_correct_count(self):
        for number in range(MAX_CREDIT_FACETS + 3):
            self.add(number, director=f"Shared Name; Collaborator {number}")
        result = discover(self.catalog)
        shared, *collaborators = result["directors"]
        self.assertEqual(len(collaborators), MAX_CREDIT_FACETS + 3)
        self.assertEqual(shared["count"], MAX_CREDIT_FACETS)
        self.assertEqual(len(shared["filters"]["director"]), MAX_CREDIT_FACETS)
        self.assert_linked_filters_match({"directors": [shared]})

    def test_http_route_defaults_to_all_and_accepts_repeated_credit_filters(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        server = LocalServer(0, Path(temp.name), schedule=False)
        self.addCleanup(server.server_close)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        self.addCleanup(server.shutdown)

        def fetch(path):
            with urlopen(server.origin + path, timeout=5) as response:
                return json.load(response)

        self.assertTrue(all(cards == [] for cards in fetch("/api/discover").values()))
        import_frame(server.catalog, 1, director="Lead Name; Cowriter", provenance_kind="shotdeck_reference")
        import_frame(server.catalog, 2, director="Lead Name", provenance_kind="shotdeck_reference")
        import_frame(server.catalog, 3, director="Lead Name", provenance_kind="director_original")
        director = fetch("/api/discover?collection=shotdeck")["directors"][0]
        query = urlencode(dict(collection="shotdeck", **director["filters"]), doseq=True)
        self.assertEqual(fetch("/api/shots?" + query)["total"], director["count"])
        self.assertEqual(fetch("/api/discover")["directors"][0]["count"], 3)
        with self.assertRaises(HTTPError) as invalid:
            fetch("/api/discover?collection=unknown")
        self.assertEqual(invalid.exception.code, 400)
        invalid.exception.close()
