"""Reported shot filters across storage, browse, release details, and older writers."""
import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from director import browse_index, search_index
from director.camera_fields import CAMERA_FIELDS
from director.catalog import Catalog, browse_projection, search_projection
from director.server import LocalServer
from director.title_details import TitleDetails
from media_fixtures import JPEG


class CameraFacets(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)

    def test_categorized_private_reference_is_editable_and_reimport_preserves_its_source(self):
        catalog = Catalog(self.workspace)
        source = dict(provenance_kind="shotdeck_reference", original_filename="Reference.jpg",
                      source_url="https://shotdeck.com/shots?shotId=AbCd1234", title="Reference",
                      original_sha256=hashlib.sha256(JPEG).hexdigest(),
                      image_base64=base64.b64encode(JPEG).decode())
        original = catalog.import_shot(dict(source, people_count=0, lighting_type="  Mixed light  "))
        sid = original["id"]
        restored = catalog.import_shot(dict(source, people_count="2", lighting_type="Hard light", lens_size="Wide"))
        self.assertEqual((restored["people_count"], restored["lighting_type"], restored["lens_size"]),
                         ("0", "Mixed light", "Wide"))
        with self.assertRaisesRegex(ValueError, "People in shot"):
            catalog.update_shot(sid, {"people_count": True, "lighting_type": "Hard light"})
        with self.assertRaisesRegex(ValueError, "single-line"):
            catalog.update_shot(sid, {"lens_size": "wide\u2028angle"})
        self.assertEqual(catalog.get(sid)["lighting_type"], "Mixed light")
        catalog.update_shot(sid, {"people_count": "6+", "lighting_type": "", "film_format": "35mm"})
        catalog.import_shot(dict(source, lighting_type="Hard light", optical_format="Spherical"))

        reopened = Catalog(self.workspace)
        result = reopened.search({"collection": "shotdeck", "people_count": ["0", "6+"]})
        self.assertEqual(result["facets"]["people_count"], [{"value": "6+", "count": 1}])
        self.assertEqual(result["facets"]["lighting_type"], [])
        self.assertEqual(result["facets"]["optical_format"], [])
        self.assertEqual(result["shots"][0]["film_format"], "35mm")
        self.assertEqual(result["shots"][0]["original_provenance"], original["original_provenance"])
        self.assertEqual(reopened.media_path(sid).read_bytes(), JPEG)

    def test_facets_agree_across_indexed_search_and_fallback(self):
        catalog = Catalog(self.workspace)
        values = dict(people_count="0", lighting_type="Window light", lens_size="27mm",
                      film_format="35mm", optical_format="Spherical")
        station, _ = catalog._store(dict(values, title="North station", film="Late Night", tags=["rain"]), JPEG)
        catalog._store(dict(values, title="East platform", film="Later Night", people_count="3"), JPEG + b"east")
        catalog._store(dict(title="South stairs", film="Late Night", lens="27mm", tags=["rain"]), JPEG + b"south")
        facets = dict(values, people_count=["4", "0"], film=["late night", "later night"], tag="rain")
        self.assertEqual([shot["id"] for shot in catalog.search(facets)["shots"]], [station["id"]])
        for query in ("", "35mm", "27 mm lens", "lit by a window", "spherical", "0", "rain without handheld camera"):
            with self.subTest(query=query):
                params = dict(facets, q=query, ids=station["id"])
                indexed = catalog.search(params)
                with patch.object(catalog, "_search_index_enabled", False):
                    self.assertEqual(catalog.search(params), indexed)
                self.assertEqual([shot["id"] for shot in indexed["shots"]], [station["id"]])
        self.assertEqual(catalog.search({"q": "35mm lens"})["total"], 0)
        self.assertEqual(catalog.search({"q": "35mm"})["total"], 2)
        self.assertEqual(catalog.search({"people_count": "1"})["total"], 0)
        self.assertEqual(catalog.search({"people_count": "0", "q": "stairs"})["total"], 0)

    def test_previous_catalog_projects_camera_fields_through_reindex_and_old_writes(self):
        def old_search(raw):
            payload = json.loads(raw)
            for field in CAMERA_FIELDS:
                payload.pop(field, None)
            return search_projection(json.dumps(payload))

        old_version = search_index.INDEX_VERSION.replace("2:", "1:")
        with (patch.object(browse_index, "_initialize_camera_index"),
              patch.object(browse_index, "_flush_camera_index"),
              patch.object(search_index, "INDEX_VERSION", old_version),
              patch("director.catalog.search_projection", old_search)):
            older = Catalog(self.workspace)
            first, _ = older._store(dict(title="Mountain pass", lens_size="Wide", people_count=0), JPEG)
            second, _ = older._store(dict(title="Creek", optical_format="Spherical"), JPEG + b"second")
            with older._db() as db:
                db.execute("UPDATE shots SET payload=json_set(payload, '$.people_count', 0) WHERE id=?", (first["id"],))

        current = Catalog(self.workspace)
        sid, second_id = first["id"], second["id"]
        self.assertEqual(current.search({"q": "wide lens", "people_count": "0"})["shots"][0]["id"], sid)
        self.assertEqual(current.search({"optical_format": "spherical"})["total"], 1)
        # Simulate a still-open older process rebuilding its old text projection,
        # flushing only its original browse journal and changing active rows.
        with (patch.object(browse_index, "_initialize_camera_index"),
              patch.object(browse_index, "_flush_camera_index"),
              patch.object(search_index, "INDEX_VERSION", old_version),
              patch("director.catalog.search_projection", old_search)):
            older = Catalog(self.workspace)
            with older._db() as db:
                old_facet_fields = db.execute("SELECT DISTINCT field FROM browse_facets JOIN browse_terms USING(term)")
                self.assertTrue(set(CAMERA_FIELDS).isdisjoint(field for field, in old_facet_fields))
            older.set_shot_lifecycle({"action": "archive", "ids": [sid]})
            with older._db() as db:
                order = db.execute("SELECT rowid FROM shots WHERE id=?", (second_id,)).fetchone()[0]
                payload = dict(id="replacement", title="Corridor", film_format="IMAX")
                db.execute("INSERT OR REPLACE INTO shots(rowid,id,digest,origin,payload,media) VALUES (?,?,NULL,NULL,?,'legacy.jpg')",
                           (order, "replacement", json.dumps(payload)))
            with older._db() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM browse_changes LIMIT 1").fetchone())

        self.assertEqual(current.search({"people_count": "0"})["total"], 0)
        self.assertEqual(current.search({"optical_format": "spherical"})["facets"]["optical_format"], [])
        self.assertEqual(current.search({"film_format": "imax", "q": "imax"})["shots"][0]["id"], "replacement")
        current.set_shot_lifecycle({"action": "restore", "ids": [sid]})
        current.update_shot(sid, {"lighting_type": "Skylight"})
        reopened = Catalog(self.workspace)
        self.assertEqual(reopened.search({"q": "skylight", "people_count": "0"})["shots"][0]["id"], sid)

    def test_search_distinguishes_film_gauge_from_focal_length_and_respects_negated_labels(self):
        catalog = Catalog(self.workspace)
        catalog._store(dict(title="Format", film_format="35 mm", tags=["35mm film"]), JPEG)
        catalog._store(dict(title="Lens", lens_size="35 mm", tags=["35mm lens"]), JPEG + b"lens")
        catalog._store(dict(title="Film tag", tags=["35 mm film"]), JPEG + b"film")
        catalog._store(dict(title="Lens tag", tags=["35 mm lens"]), JPEG + b"focal")
        catalog._store(dict(title="Confirmed", lens_size="Wide", lighting_type="Backlit"), JPEG + b"confirmed")
        catalog._store(dict(title="Negated", lens="Telephoto", lens_size="Not wide", lighting_type="Not backlit"),
                       JPEG + b"negated")

        def titles(query):
            return {shot["title"] for shot in catalog.search({"q": query})["shots"]}

        self.assertEqual(titles("35mm"), {"Format", "Lens", "Film tag", "Lens tag"})
        self.assertEqual(titles("35mm lens"), {"Lens", "Lens tag"})
        self.assertEqual(titles("35mm film format"), {"Format", "Film tag"})
        self.assertEqual(titles("without 35mm lens"), {"Format", "Film tag", "Confirmed", "Negated"})
        self.assertEqual(titles("wide lens"), {"Confirmed"})
        self.assertEqual(titles("backlit"), {"Confirmed"})

    def test_title_coverage_and_shared_notes_follow_matching_frames(self):
        catalog = Catalog(self.workspace)
        base = dict(film="Night Watch", year="2025", media_type="Movie")
        matching, _ = catalog._store(dict(base, lens_size="Wide", film_format="35mm", optical_format="Spherical"), JPEG)
        catalog._store(dict(base, lens_size="Telephoto", film_format="Digital", optical_format="Anamorphic"), JPEG + b"later")
        catalog._store(dict(base, year="2026", lens_size="Wide", film_format="Digital"), JPEG + b"second")
        filters = {"lens_size": "wide", "film_format": "35mm", "optical_format": "spherical"}
        result = catalog.titles(filters=filters, include_facets=True)
        self.assertEqual(result["titles"][0]["cover"], matching["thumbnail_url"])
        self.assertEqual(result["titles"][0]["count"], 1)
        self.assertEqual(result["facets"]["film_format"], ["35mm", "Digital"])
        details = TitleDetails(catalog)
        details.save(dict(base, synopsis="Notes about the first edition.", links=[], revision=0))
        editions = details.list(dict(filters, film="Night Watch"))["editions"]
        self.assertEqual([(entry["year"], entry["cover"], entry["synopsis"]) for entry in editions],
                         [("2025", matching["thumbnail_url"], "Notes about the first edition.")])

    def test_browser_api_accepts_full_title_selection_with_reported_facets(self):
        with patch.dict(os.environ, {"DIRECTOR_HIGGSFIELD_CLIENT_ID": ""}):
            server = LocalServer(0, self.workspace, schedule=False)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.shutdown)
        values = dict(people_count="6+", lighting_type="Mixed light", lens_size="Wide",
                      film_format="35mm", optical_format="Spherical")
        shot, _ = server.catalog._store(dict(values, film="Night Watch", year="2025", media_type="Movie",
                                              camera="Camera", lens="Lens", time_period="2020s",
                                              aspect_ratio="1.85:1", tags=["night"]), JPEG)
        keys = [("film", "Night Watch"), *(("film", f"Title {i}") for i in range(73))]
        keys.extend({**values, "year": "2025", "media_type": "Movie", "camera": "Camera", "lens": "Lens",
                     "time_period": "2020s", "aspect_ratio": "1.85:1", "tag": "night", "q": "", "collection": "all",
                     "page": "1", "page_size": "5", "sort": "newest", "seed": "", "ids": shot["id"]}.items())

        def fetch(path, params):
            url = server.origin + path + "?" + urllib.parse.urlencode(params)
            with urllib.request.urlopen(url, timeout=10) as reply:
                return json.load(reply)

        self.assertEqual(len(keys), 93)
        self.assertEqual(fetch("/api/shots", keys)["shots"][0]["id"], shot["id"])
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            fetch("/api/shots", [*keys, ("film", "Extra")])
        with closing(rejected.exception) as error:
            self.assertEqual(error.code, 400)
        title_params = {key: values[key] for key in ("lens_size", "film_format", "optical_format")}
        self.assertEqual(fetch("/api/titles", dict(title_params, facets="1"))["facets"]["lens_size"], ["Wide"])
        self.assertEqual(fetch("/api/title-details", dict(title_params, film="Night Watch"))["editions"][0]["year"], "2025")
