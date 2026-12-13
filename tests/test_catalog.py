import base64
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from director.catalog import Catalog, PublicRedirect, public_url, visible_shot
from media_fixtures import JPEG


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = Catalog(Path(self.tmp.name))
        self.image = JPEG

    def tearDown(self):
        self.catalog.stop_scheduler()
        self.tmp.cleanup()

    def test_missing_framing_filter_follows_edits_without_writing_a_label(self):
        def add(label, film, suffix):
            image = base64.b64encode(self.image + suffix).decode()
            return self.catalog.import_shot(dict(title="Ferry terminal", film=film, shot_size=label,
                                                image_base64=image))

        a = add("", "Crossing", b"a")
        b = add("Wide shot", "Crossing", b"b")
        add("Close-up", "Crossing", b"c")
        add("", "Low tide", b"d")
        reader = Catalog(Path(self.tmp.name))
        params = {"shot_size": "Needs shot type", "film": "Crossing"}
        for extra in ({}, {"q": "terminal"}, {"ids": a["id"] + "," + b["id"]}):
            result = reader.search({**params, **extra})
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["shots"][0]["id"], a["id"])
            self.assertEqual(result["shots"][0]["shot_size"], "")
            self.assertEqual(result["facets"]["shot_size"][0], {"value": "Needs shot type", "count": 2})
        mixed = {**params, "shot_size": ["NEEDS SHOT TYPE", "wide shot"]}
        self.assertEqual({s["id"] for s in reader.search(mixed)["shots"]}, {a["id"], b["id"]})
        self.assertEqual(reader.search({**mixed, "q": "terminal"})["total"], 2)
        self.catalog.update_shot(a["id"], {"shot_size": "Medium shot"})
        self.assertEqual(reader.search(params)["total"], 0)
        self.assertEqual(reader.search({"collection": "shotdeck"})["facets"]["shot_size"], [])
        self.catalog.update_shot(b["id"], {"shot_size": ""})
        self.assertEqual(reader.search(params)["shots"][0]["id"], b["id"])

    def only_feed(self):
        with patch("director.catalog.public_url", side_effect=lambda u: u):
            self.catalog.configure_sources({"sources": [
                {"id": "test", "kind": "json", "url": "https://example.org/feed.json"}]})

    def remote_row(self, name="A new still"):
        return dict(title=name, image_url="https://example.org/image.jpg", source_url="https://example.org/film",
                    license="CC BY 4.0", attribution="Example film author")

    def feed(self, catalog=None):
        return next(source for source in (catalog or self.catalog).source_status()["sources"] if source["id"] == "test")

    def test_reimport_restores_missing_source_metadata_and_preserves_local_edits(self):
        original = self.catalog.import_shot({"image_base64": base64.b64encode(self.image).decode()})
        payload = {"image_base64": base64.b64encode(self.image).decode(),
                   "media_type": "Movie", "source_timecode": "00:01:04:23", "source_timecode_fps": 24}
        with self.assertRaisesRegex(ValueError, "source timecode"):
            self.catalog.import_shot(dict(payload, source_timecode="00:01:04;23"))
        restored = self.catalog.import_shot(payload)
        self.assertEqual(restored["id"], original["id"])
        self.assertEqual(self.catalog.get(original["id"])["source_timecode"], "00:01:04:23")
        self.assertEqual(restored["source_timecode_fps"], 24)
        self.assertEqual(restored["media_type"], "Movie")
        self.catalog.update_shot(original["id"], {"media_type": "TV", "source_timecode": ""})
        restored = self.catalog.import_shot(payload)
        self.assertFalse(restored.get("source_timecode"))
        self.assertEqual(restored["media_type"], "TV")
        self.assertEqual(self.catalog.count(), 1)

    def test_feed_timecode_survives_reopen_and_never_overwrites_edits(self):
        self.only_feed()
        row = dict(self.remote_row(), source_timecode="00:00:04:23", source_timecode_fps=24)
        shot, imported = self.catalog._store(row, self.image, source=self.feed())
        self.assertTrue(imported)
        reopened = Catalog(self.catalog.data_dir).get(shot["id"])
        self.assertEqual(reopened["source_timecode"], row["source_timecode"])
        self.assertEqual(reopened["source_timecode_fps"], 24)
        self.catalog.update_shot(shot["id"], {"source_timecode": "00:00:01"})
        saved, imported = self.catalog._store(row, self.image, source=self.feed())
        self.assertFalse(imported)
        self.assertEqual(saved["source_timecode"], "00:00:01")
        self.assertNotIn("source_timecode_fps", saved)

    def test_provider_timecode_in_an_unknown_format_does_not_block_feed_storage(self):
        self.only_feed()
        shot, imported = self.catalog._store(
            dict(self.remote_row(), source_timecode="00:01:00;02"), self.image, source=self.feed())
        self.assertTrue(imported)
        self.assertFalse(shot.get("source_timecode"))

    def test_new_and_reopened_workspace_have_no_shots_or_remote_sources(self):
        for catalog in (self.catalog, Catalog(Path(self.tmp.name))):
            self.assertEqual(catalog.count(), 0)
            self.assertEqual(catalog.search({})["total"], 0)
            self.assertEqual(catalog.source_status()["sources"], [])
            with patch.object(catalog, "_fetch", side_effect=AssertionError("Unexpected network request")):
                self.assertEqual(catalog.sync(), {"status":"complete","imported":0,"sources":[]})

    def add_search_fixtures(self):
        ids = []
        for i in range(4):
            data = self.image[:2] + b"\xff\xfe\x00\x03" + bytes([i]) + self.image[2:]
            row = dict(film="Test film", title=f"City shadows {i}", time_of_day="Night",
                       interior_exterior="Interior", colors=["Warm"], image_base64=base64.b64encode(data).decode())
            ids.append(self.catalog.import_shot(row)["id"])
        return ids

    def test_search_filters_facets_and_pagination(self):
        ids = self.add_search_fixtures()
        result = self.catalog.search({"q": "warm night interiors", "page_size": "2"})
        self.assertEqual(result["total"], 4)
        self.assertEqual(len(result["shots"]), 2)
        self.assertTrue(all(s["interior_exterior"] == "Interior" and s["time_of_day"] == "Night" for s in result["shots"]))
        self.assertEqual(self.catalog.search({"film": "Test film"})["total"], 4)
        self.assertEqual(self.catalog.search({"q": ids[0]})["total"], 0)
        self.assertEqual(self.catalog.search({"q": "shots of a city with shadows"})["total"], 4)

    def test_unfiltered_browse_only_hydrates_requested_page(self):
        ids = self.add_search_fixtures()
        for sort in ("newest", "relevance"):
            with self.subTest(sort=sort), patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
                result = self.catalog.search({"page_size": 2, "sort": sort, "q": "…"})
                self.assertEqual(hydrate.call_count, 2)
                self.assertEqual([shot["id"] for shot in result["shots"]], ids[-1:-3:-1])
                self.assertEqual((result["total"], result["library_total"], result["pages"]), (4, 4, 2))
                self.assertEqual(result["facets"]["colors"], [{"value": "Warm", "count": 4}])
        self.assertEqual(self.catalog.search({"page": 10**40})["shots"], [])
        self.assertEqual(self.catalog.search({"ids": ""})["shots"], [])

    def test_indexed_browse_matches_existing_facet_and_id_semantics(self):
        fixtures = [
            dict(id="first", title="First", film="Straße", tags=["Été", "ÉTÉ"], provenance_kind="shotdeck_reference", shot_size="Wide shot"),
            dict(id="second", title="Second", film="STRASSE", tags=["Winter"], provenance_kind="director_original"),
            dict(id="third", title="Third", film="Straße", tags=["Autumn"], provenance_kind="shotdeck_reference", shot_size="Close-up"),
            dict(id="fourth", title="Fourth", film="Other", tags=["Été"], media_type="Movie"),
            dict(id="fifth", title="Fifth", film="Straße", tags=["Été"], provenance_kind="director_original"),
            dict(id="hidden", title="Hidden", film="Straße", tags=["Été"], provenance_kind="shotdeck_reference", shot_size="Wide shot"),
        ]
        with self.catalog._db() as db:
            db.executemany("INSERT INTO shots VALUES (?, NULL, NULL, ?, 'reference.jpg')",
                           [(fixture["id"], json.dumps(fixture)) for fixture in fixtures])
            db.execute("INSERT INTO retired_catalog_shots VALUES ('hidden')")
        cases = (
            {"film": " STRASSE ", "tag": ["été", "winter"], "media_type": "unclassified", "page_size": 2},
            {"film": "strasse", "tag": ["hiver", "winter", "été"], "page_size": 2, "page": 2, "sort": "relevance"},
            {"tag": "été", "page_size": 2},
            {"tag": "e\u0301te\u0301"},
            {"collection": "shotdeck", "film": "strasse", "tag": "été", "page_size": 1},
            {"collection": "director_originals", "ids": "first,second,fifth,fifth,hidden", "tag": "été"},
            {"ids": "first,hidden,first,missing"},
            {"ids": ",".join(["first", *(f"missing{i}" for i in range(1100))])},
            {"ids": "second,third", "film": ["strasse", "other"], "page": 10**40},
            {"ids": ""},
            {"film": ["other", "missing"], "tag": "unknown"},
        )
        for params in cases:
            with self.subTest(params=params):
                expected = self.catalog.search(dict(params, sort="existing-order"))
                with patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
                    actual = self.catalog.search(params)
                self.assertEqual(actual, expected)
                self.assertEqual(hydrate.call_count, len(expected["shots"]))

    def test_newest_facets_backfill_older_terms_and_refresh_across_writers(self):
        first = self.catalog._store(dict(title="Initial", film="Straße"), self.image)[0]
        with closing(sqlite3.connect(self.catalog.db_path)) as db, db:
            if any(col[1] == "folded" for col in db.execute("PRAGMA table_info(browse_terms)")):
                db.execute("DROP INDEX browse_terms_folded")
                db.execute("DROP INDEX browse_terms_unfolded")
                db.execute("ALTER TABLE browse_terms DROP COLUMN folded")
        upgrade = Catalog(Path(self.tmp.name))
        self.assertEqual(upgrade.search({"film": "STRASSE"})["shots"][0]["id"], first["id"])
        writer = Catalog(Path(self.tmp.name))
        writer.update_shot(first["id"], {"film": "İstanbul"})
        self.assertEqual(upgrade.search({"film": "STRASSE"})["total"], 0)
        self.assertEqual(upgrade.search({"film": "I\u0307STANBUL"})["shots"][0]["id"], first["id"])
        self.assertEqual(upgrade.search({"film": "ISTANBUL"})["total"], 0)
        with closing(sqlite3.connect(self.catalog.db_path)) as db, db:
            db.execute("UPDATE browse_terms SET folded=NULL WHERE field='film' AND value=?", ("İstanbul",))
        self.assertEqual(upgrade.search({"film": "I\u0307STANBUL"})["shots"][0]["id"], first["id"])

    def test_facets_preserve_runtime_casefold_across_projection_versions(self):
        shot = self.catalog._store(dict(title="Initial", film="Straße"), self.image)[0]
        workspace = Path(self.tmp.name)
        with patch("director.browse_index.FOLD_VERSION", "different-unicode", create=True):
            newer = Catalog(workspace)
            with closing(sqlite3.connect(newer.db_path)) as db, db:
                db.execute("UPDATE browse_terms SET folded='different-fold' WHERE field='film' AND value='Straße'")

        params = {"film": "STRASSE"}
        self.assertEqual([shot["id"]], [row["id"] for row in self.catalog.search(params)["shots"]])

        self.catalog.update_shot(shot["id"], {"film": "İstanbul"})
        with closing(sqlite3.connect(newer.db_path)) as db:
            folded = db.execute("SELECT folded FROM browse_terms WHERE field='film' AND value='İstanbul'").fetchone()[0]
        self.assertIsNone(folded)
        with patch("director.browse_index.FOLD_VERSION", "different-unicode", create=True):
            self.assertEqual(newer.search({"film": "I\u0307STANBUL"})["total"], 1)

        reopened = Catalog(workspace)
        with closing(sqlite3.connect(reopened.db_path)) as db:
            folded = db.execute("SELECT folded FROM browse_terms WHERE field='film' AND value='Straße'").fetchone()[0]
        self.assertEqual(folded, "strasse")

    def test_shot_lifecycle_upgrades_existing_indexes_and_tracks_an_external_writer(self):
        active = self.catalog._store(dict(title="Clockwork lamp", film="Old title"), self.image)[0]["id"]
        retired = self.catalog._store(dict(title="Retired frame"), self.image + b"legacy")[0]["id"]
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET media='seed:legacy.jpg', payload=json_remove(payload, '$.provenance_kind') WHERE id=?",
                       (retired,))
            db.execute("INSERT INTO retired_catalog_shots VALUES (?)", (retired,))
            db.execute("UPDATE shots SET payload=json_set(payload, '$.lifecycle_state', 'trashed') WHERE id=?", (active,))

        # Keep complete pre-feature browse/text indexes, but reproduce their original active view.
        with closing(sqlite3.connect(self.catalog.db_path)) as db, db:
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='shot_lifecycle'").fetchall():
                db.execute(f'DROP TRIGGER "{name}"')
            db.execute("DROP VIEW active_catalog_shots")
            db.execute("DROP TABLE IF EXISTS shot_lifecycle")
            db.execute("""CREATE VIEW active_catalog_shots AS SELECT rowid AS library_order, * FROM shots
                WHERE id NOT IN (SELECT id FROM retired_catalog_shots)""")
        catalog = Catalog(Path(self.tmp.name))
        self.assertEqual(catalog.count(), 1)
        self.assertNotIn("lifecycle_state", catalog.get(active))
        self.assertEqual(catalog.search({"q": "clockwork"})["total"], 1)

        def external(action):
            subprocess.run([sys.executable, "-B", "-c", """
import sqlite3
import sys
from contextlib import closing
from director import browse_index
from director.catalog import browse_projection

path, sid, action = sys.argv[1:]
with closing(sqlite3.connect(path)) as db, db:
    if action == "archive":
        db.execute("INSERT INTO shot_lifecycle VALUES (?, 'archived', '2026-12-03T00:00:00+00:00')", (sid,))
        db.execute("UPDATE shots SET payload=json_set(payload, '$.title', 'Clocktower lamp') WHERE id=?", (sid,))
    else:
        db.execute("DELETE FROM shot_lifecycle WHERE id=?", (sid,))
    browse_index.flush(db, browse_projection)
""", str(catalog.db_path), active, action], check=True, capture_output=True, timeout=10)

        external("archive")
        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.search({"q": "clockwork"})["total"], 0)
        self.assertEqual(catalog.get(active)["title"], "Clocktower lamp")
        self.assertEqual(Catalog(Path(self.tmp.name)).shot_lifecycle_page({"state": "archived"})["total"], 1)
        external("restore")
        self.assertEqual(catalog.search({"q": "clocktower"})["shots"][0]["id"], active)
        self.assertEqual(catalog.search({"q": "clockwork"})["total"], 0)
        self.assertEqual(catalog.count(), 1)
        self.assertEqual(catalog.set_shot_lifecycle({"action": "restore", "ids": [retired]})["changed"], 0)
        self.assertEqual(catalog.count(), 1)

    def test_browse_projection_migrates_and_tracks_edits_and_retirement_across_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "catalog.sqlite3"
            with closing(sqlite3.connect(file)) as db, db:
                db.execute("CREATE TABLE shots (id TEXT PRIMARY KEY, digest TEXT UNIQUE, origin TEXT UNIQUE, payload TEXT NOT NULL, media TEXT NOT NULL)")
                db.execute("CREATE TABLE retired_catalog_shots (id TEXT PRIMARY KEY)")
                fixtures = [
                    dict(id="early", title="Early", film="STRASSE", media_type="invalid", tags=["night", "Night", "Night"]),
                    dict(id="shotdeck", title="Another", film="Straße", shot_size="Close-up", provenance_kind="shotdeck_reference"),
                    dict(id="original", title="Last", film="STRASSE", media_type=" TV ", provenance_kind="director_original"),
                    dict(id="retired", title="Retired", film="Hidden"),
                ]
                db.executemany("INSERT INTO shots VALUES (?, NULL, NULL, ?, 'reference.jpg')",
                               [(fixture["id"], json.dumps(fixture)) for fixture in fixtures])
                db.execute("INSERT INTO retired_catalog_shots VALUES ('retired')")
            reader, writer = Catalog(root), Catalog(root)
            initial = reader.search({})
            self.assertEqual([shot["id"] for shot in initial["shots"]], ["original", "shotdeck", "early"])
            self.assertEqual(initial["facets"]["tags"], [{"value": "night", "count": 1}, {"value": "Night", "count": 2}])
            self.assertEqual(initial["facets"]["film"], [{"value": "STRASSE", "count": 2}, {"value": "Straße", "count": 1}])
            self.assertEqual(initial["facets"]["media_type"], [{"value": "TV", "count": 1}, {"value": "Unclassified", "count": 2}])
            self.assertEqual(reader.search({"collection": "shotdeck"})["shots"][0]["title"], "Close-up · Another")
            self.assertEqual(reader.count("director_originals"), 1)
            writer.update_shot("original", {"film": "Different"})
            self.assertEqual(reader.search({})["facets"]["film"], [
                {"value": "Different", "count": 1}, {"value": "Straße", "count": 1}, {"value": "STRASSE", "count": 1}])
            with self.assertRaises(RuntimeError), writer._db() as db:
                db.execute("INSERT INTO retired_catalog_shots VALUES ('original')")
                raise RuntimeError("Roll back retirement")
            self.assertEqual(reader.count("director_originals"), 1)
            with writer._db() as db:
                db.execute("INSERT INTO retired_catalog_shots VALUES ('early')")
            with closing(sqlite3.connect(file)) as db, db:
                db.execute("DELETE FROM retired_catalog_shots WHERE id = 'retired'")
            current = reader.search({})
            self.assertEqual(current, Catalog(root).search({}))
            self.assertEqual([shot["id"] for shot in current["shots"]], ["retired", "original", "shotdeck"])
            self.assertEqual(current["facets"]["tags"], [])
            self.assertEqual(current["facets"], reader.search({"ids": "shotdeck"})["facets"])
            with closing(sqlite3.connect(file)) as db, db:
                order = db.execute("SELECT rowid FROM shots WHERE id='shotdeck'").fetchone()[0]
                db.execute("INSERT OR REPLACE INTO shots(rowid,id,digest,origin,payload,media) VALUES (?,?,NULL,NULL,?,'reference.jpg')",
                           (order, "replacement", json.dumps(dict(id="replacement", title="New", film="Nearby"))))
            updated = reader.search({})
            self.assertEqual([shot["id"] for shot in updated["shots"]], ["retired", "original", "replacement"])
            self.assertEqual(reader.count("shotdeck"), 0)
            self.assertEqual(updated["facets"], reader.search({"ids": "replacement"})["facets"])

    def test_stopword_only_query_ranks_exact_title_or_film_first(self):
        self.catalog._store(dict(title="And", film="Where"), self.image + b"older")
        self.catalog._store(dict(title="Warehouse"), self.image + b"newer")
        for text in ("And", "WHERE"):
            with self.subTest(text=text):
                self.assertEqual(self.catalog.search({"q": text, "page_size": 1})["shots"][0]["title"], "And")
        for text in ("show me", ""):
            with self.subTest(text=text):
                shots = self.catalog.search({"q": text})["shots"]
                self.assertEqual([shot["title"] for shot in shots], ["Warehouse", "And"])

    def test_favorites_filter_applies_before_pagination(self):
        ids = self.add_search_fixtures()[:3]
        result = self.catalog.search({"ids": ",".join(ids), "page": "2", "page_size": "2"})
        self.assertEqual(3, result["total"])
        self.assertEqual(1, len(result["shots"]))
        self.assertEqual(0, self.catalog.search({"ids": ""})["total"])

    def test_descriptive_queries_combine_craft_fields_subject_and_facets(self):
        self.catalog._store(dict(title="Crossing", camera_angle="Overhead", interior_exterior="Exterior",
                                 time_of_day="Night", lighting="Soft backlight", tags=["pedestrian"]),
                            self.image + b"street")
        self.catalog._store(dict(title="Station", camera_angle="High angle", interior_exterior="Exterior",
                                 time_of_day="Night", tags=["pedestrian"]), self.image + b"platform")
        self.catalog._store(dict(title="Tower", camera_angle="Low angle", interior_exterior="Exterior",
                                 time_of_day="Night", lighting="Soft backlight"), self.image + b"tower")
        def titles(query, **filters):
            return [s["title"] for s in self.catalog.search(dict(q=query, **filters))["shots"]]
        self.assertEqual(titles("Show me pedestrians shot from above outside after dark"),
                         ["Station", "Crossing"])
        self.assertEqual(titles("pedestrians shot from above outside after dark", camera_angle="Overhead"),
                         ["Crossing"])
        self.assertEqual(titles("pedestrians looking straight down lit from behind"), ["Crossing"])
        self.assertEqual(titles("submarines shot from above outside after dark"), [])
        self.assertEqual(titles("from above", camera_angle="from above"), [])

    def test_reported_counts_take_priority_over_framing_in_people_queries(self):
        for index, count in enumerate(("0", "1", "2", "3", "4", "5", "6+", "")):
            self.catalog._store(dict(title=f"Table {index}", people_count=count,
                                     shot_size="Two-shot" if count in ("3", "") else "Wide shot",
                                     time_of_day="Night"), self.image + bytes([index]))

        def counts(text):
            return [s["people_count"] for s in self.catalog.search({"q": text})["shots"]]

        self.assertEqual(counts("two people after dark"), ["2", ""])
        self.assertEqual(counts("2 people"), ["2", ""])
        self.assertEqual(set(counts("two-shot")), {"3", ""})
        self.assertEqual(set(counts("night without two people")), {"0", "1", "3", "4", "5", "6+"})
        for query, expected in (("no people", "0"), ("one person", "1"), ("three people", "3"),
                                ("4 people", "4"), ("five people", "5"), ("six or more people", "6+")):
            self.assertEqual(counts(query), [expected])

    def test_concept_ranking_and_field_boundaries(self):
        target = dict(title="Street study", shot_size="Medium two-shot", lens="35 mm",
                      movement="Dolly in", colors=["Grayscale"], tags=["Dialogue", "Shallow focus"])
        self.catalog._store(target, self.image + b"dialogue")
        self.catalog._store(dict(title="Rehearsal", tags=["two-shot", "dialogue"]), self.image + b"tags")
        self.catalog._store(dict(title="Couple", composition="Two-shot"), self.image + b"silence")
        # Terms in unrelated fields, separate tags, and URL/credit text do not infer a camera angle.
        self.catalog._store(dict(title="High Street", film="Low Angle", composition="Wide shot",
                                 tags=["Dutch", "angle", "wide"], source_url="https://example.org/overhead"),
                            self.image + b"decoy")
        def titles(q):
            return [shot["title"] for shot in self.catalog.search({"q": q})["shots"]]
        self.assertEqual(titles("two people talking"), ["Street study", "Rehearsal"])
        self.assertEqual(titles("two people framed together on a 35mm lens"), ["Street study"])
        self.assertEqual(titles("camera moves closer"), ["Street study"])
        self.assertEqual(titles("black and white with a blurred background"), ["Street study"])
        self.assertEqual(titles("camera looks up at"), [])
        self.assertEqual(titles("tilted horizon"), [])
        self.assertEqual(titles("wide angle lens"), [])
        self.assertEqual(titles("directly overhead"), [])
        self.assertEqual(titles("Low Angle"), ["High Street"])  # Search by film name still works.

    def test_shot_classifications_round_trip_independently_of_framing_and_title(self):
        reference = self.catalog.import_shot(dict(title="Arrival", film="Journey", shot_size="Extreme wide shot",
                              provenance_kind="shotdeck_reference", shot_type=["Establishing shot", "Clean single"],
                              image_base64=base64.b64encode(self.image).decode()))
        second, _ = self.catalog._store(dict(title="Door", shot_type="Over the shoulder, Clean single"),
                                        self.image + b"door")
        legacy, _ = self.catalog._store(dict(title="Old frame", shot_size="Establishing shot"), self.image + b"old")
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=json_remove(payload, '$.shot_type') WHERE id=?", (legacy["id"],))
        self.assertEqual(self.catalog.get(legacy["id"])["shot_type"], [])
        query = self.catalog.search({"shot_type": ["establishing shot", "over the shoulder"]})
        self.assertEqual({shot["id"] for shot in query["shots"]}, {reference["id"], second["id"]})
        self.assertIn({"value": "Clean single", "count": 2}, query["facets"]["shot_type"])
        self.assertEqual(self.catalog.search({"shot_type": "establishing"})["total"], 0)
        self.assertEqual(self.catalog.search({"shot_type": "Clean single", "shot_size": "Extreme wide shot"})["total"], 1)
        self.assertEqual(self.catalog.search({"q": "over one shoulder"})["shots"][0]["id"], second["id"])

        edited = self.catalog.update_shot(reference["id"], {"shot_type": "Point of view, Cutaway, Cutaway"})
        self.assertEqual(edited["shot_type"], ["Point of view", "Cutaway"])
        self.assertEqual(edited["title"], "Extreme wide shot · Arrival")
        self.assertEqual(edited["subject_title"], "Arrival")
        restored_catalog = Catalog(Path(self.tmp.name) / "restored")
        portable = json.loads(json.dumps(self.catalog.get(reference["id"])))
        portable["data_url"] = "data:image/jpeg;base64," + base64.b64encode(self.image).decode()
        restored = restored_catalog.import_shot(portable)
        for key in ("subject_title", "title", "shot_type", "shot_size", "provenance_kind"):
            self.assertEqual(restored[key], edited[key])
        self.assertEqual(self.catalog.update_shot(reference["id"], {"shot_type": []})["title"], edited["title"])
        self.assertEqual(self.catalog.search({"shot_type": "Cutaway"})["total"], 0)

    def test_media_type_filters_include_legacy_records_without_classifying_them(self):
        movie, _ = self.catalog._store(dict(title="Street", film="Crossing", media_type=" movie "), self.image + b"movie")
        tv, _ = self.catalog._store(dict(title="Station", film="crossing", media_type="TV"), self.image + b"tv")
        self.catalog._store(dict(title="Launch", film="Other title", media_type="Commercial"), self.image + b"ad")
        legacy, _ = self.catalog._store(dict(title="Old frame", film="Crossing"), self.image + b"legacy")
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET payload=json_remove(payload, '$.media_type') WHERE id=?", (legacy["id"],))

        def ids(**filters):
            return {shot["id"] for shot in self.catalog.search(filters)["shots"]}

        self.assertEqual(movie["media_type"], "Movie")
        self.assertEqual(self.catalog.get(legacy["id"])["media_type"], "")
        self.assertEqual(ids(film="Crossing"), {movie["id"], tv["id"], legacy["id"]})
        self.assertEqual(ids(film="Crossing", media_type=["movie", "TV", "Commercial"]), {movie["id"], tv["id"]})
        self.assertEqual(ids(film="Crossing", media_type="Unclassified"), {legacy["id"]})
        self.assertEqual(self.catalog.search({})["facets"]["media_type"], [
            {"value": value, "count": 1} for value in ("Commercial", "Movie", "TV", "Unclassified")
        ])
        with self.assertRaisesRegex(ValueError, "Media type"):
            self.catalog.update_shot(movie["id"], {"media_type": "video/mp4"})
        self.assertEqual(self.catalog.get(movie["id"])["media_type"], "Movie")

    def test_title_media_variants_use_matching_covers_counts_and_credits(self):
        movie, _ = self.catalog._store(dict(title="Arrival", film="Crossing", media_type="Movie",
                                           year="1994", genre="Drama", director="First filmmaker"), self.image + b"movie")
        tv, _ = self.catalog._store(dict(title="Station", film="crossing", media_type="TV",
                                        year="2024", genre="Mystery", director="Second filmmaker"), self.image + b"tv")
        self.catalog._store(dict(title="Back road", film="Crossing", media_type="Movie"), self.image + b"movie-two")
        legacy, _ = self.catalog._store(dict(title="Old frame", film="Crossing"), self.image + b"legacy")

        title, = self.catalog.titles()["titles"]
        self.assertEqual((title["title"], title["count"], title["cover"]), ("Crossing", 4, legacy["thumbnail_url"]))
        variants = title["by_media_type"]
        self.assertEqual(set(variants), {"Movie", "TV", "Unclassified"})
        self.assertEqual(variants["Movie"]["count"], 2)
        self.assertEqual(variants["Movie"]["year"], "1994")
        self.assertEqual(variants["Movie"]["genres"], ["Drama"])
        self.assertEqual(variants["TV"]["count"], 1)
        self.assertEqual(variants["TV"]["cover"], tv["thumbnail_url"])
        self.assertEqual(variants["TV"]["directors"], ["Second filmmaker"])
        self.assertLess(variants["TV"]["recent_order"], variants["Movie"]["recent_order"])
        self.assertEqual(variants["Unclassified"]["count"], 1)
        self.assertIn(movie["id"], {shot["id"] for shot in self.catalog.search({"film": title["title"], "media_type": "Movie"})["shots"]})

    def test_edited_media_type_survives_portable_import_and_can_be_cleared(self):
        image = base64.b64encode(self.image).decode()
        original = self.catalog.import_shot(dict(title="Rain", film="Practice reel", image_base64=image,
                                                 provenance_kind="director_original"))
        self.assertEqual(original["media_type"], "")
        edited = self.catalog.update_shot(original["id"], {"media_type": "music video"})
        self.assertEqual(edited["media_type"], "Music video")
        self.assertEqual(self.catalog.search({"collection": "director_originals", "media_type": "Music video"})["shots"], [edited])
        portable = json.loads(json.dumps(dict(edited, data_url="data:image/jpeg;base64," + image)))
        restored = Catalog(Path(self.tmp.name) / "restored").import_shot(portable)
        self.assertEqual(restored["media_type"], "Music video")
        self.assertEqual(restored["provenance_kind"], "director_original")
        self.assertEqual(self.catalog.update_shot(original["id"], {"media_type": ""})["media_type"], "")
        self.assertEqual(self.catalog.search({"media_type": "Unclassified"})["total"], 1)

    def test_descriptive_exclusions_use_stored_craft_evidence(self):
        closeup = dict(shot_size="Close-up", time_of_day="Night")
        pair = dict(shot_type=["Two-shot"], interior_exterior="Exterior", time_of_day="Night")
        fixtures = [
            dict(closeup, title="Locked", movement="Static"),
            dict(closeup, title="Unlabeled"),
            dict(closeup, title="Handheld metadata", movement="Hand held"),
            dict(closeup, title="Handheld tag", tags=["Handheld"]),
            dict(closeup, title="Caption", description="Captured on a handheld camera"),
            dict(closeup, title="Negated caption", movement="Static", description="No handheld camera was used"),
            dict(closeup, title="Unrelated film", film="Handheld Camera"),
            dict(closeup, title="Negated tag", tags=["No handheld", "Without a handheld camera"]),
            dict(closeup, title="Day", time_of_day="Day"),
            dict(pair, title="Street pair", lighting="Window light"),
            dict(pair, title="Tagged pair", tags=["Backlighting"]),
            dict(pair, title="Underlit pair"),
            dict(pair, title="Negated lighting", lighting="Not backlit"),
            dict(pair, title="Front lit pair", lighting="Front light", description="The subjects are not backlit"),
            dict(pair, title="Interior pair", interior_exterior="Interior"),
        ]
        for i, metadata in enumerate(fixtures):
            self.catalog._store(metadata, self.image + bytes([i]))

        closeups = self.catalog.search({"q": "Show me close-up at night without a handheld camera"})
        self.assertEqual({shot["title"] for shot in closeups["shots"]},
                         {"Locked", "Unlabeled", "Caption", "Negated caption", "Unrelated film", "Negated tag"})
        self.assertEqual(closeups["query_exclusions"], ["handheld camera"])
        pairs = self.catalog.search({"q": "two people outside after dark, not backlit"})
        self.assertEqual({shot["title"] for shot in pairs["shots"]},
                         {"Street pair", "Underlit pair", "Negated lighting", "Front lit pair"})
        self.assertEqual(pairs["query_exclusions"], ["backlit"])
        self.assertEqual(self.catalog.search({"q": "without handheld camera", "shot_size": "Close-up"})["total"], 7)
        self.assertEqual(self.catalog.search({"q": "close-up at night", "movement": "Hand held"})["total"], 1)
        self.assertEqual(self.catalog.search({"q": "close-up at night without handheld", "movement": "Hand held"})["total"], 0)

    def test_exclusion_grammar_preserves_exact_titles_and_limits_literal_terms(self):
        fixtures = [
            dict(title="No Country for Old Men"),
            dict(title="Not Fade Away"),
            dict(title="Without a Clue"),
            dict(title="World Without End"),
            dict(title="close-up at night without handheld camera", movement="Handheld"),
            dict(title="London", film="street but not rain", tags=["Rain"]),
            dict(title="Street one", description="An evening street"),
            dict(title="Street two", description="A street with rain"),
            dict(title="Street three", description="A street in shadow", lighting="Backlit"),
            dict(title="Street four", description="An evening street", tags=["Rainfall"]),
            dict(title="Street five", description="An evening street with no rain and a dry pavement"),
            dict(title="Street six", description="A street without any rain"),
            dict(title="Street seven", description="No rain at first. Rain covers a street at dusk."),
            dict(title="Street after Rain", film="Rain", director="Rain", cinematographer="Rain"),
        ]
        for i, metadata in enumerate(fixtures):
            self.catalog._store(metadata, self.image + bytes([i]))

        for query in ("No Country for Old Men", "Not Fade Away", "Without a Clue", "World Without End",
                      "close-up at night without handheld camera"):
            with self.subTest(query=query):
                result = self.catalog.search({"q": query})
                self.assertEqual(result["shots"][0]["title"], query)
        exact_film = self.catalog.search({"q": "street but not rain"})
        self.assertEqual(exact_film["shots"][0]["film"], "street but not rain")
        result = self.catalog.search({"q": "street without rain and not backlit"})
        self.assertEqual(result["query_exclusions"], ["rain", "backlit"])
        self.assertEqual({shot["title"] for shot in result["shots"]},
                         {"Street one", "Street four", "Street five", "Street six", "Street after Rain"})
        for query in ("not backlit", "no rain", "street without heavy rain", "without rain"):
            with self.subTest(query=query):
                self.assertNotIn("query_exclusions", self.catalog.search({"q": query}))

    def test_wide_lens_search_requires_lens_specific_evidence(self):
        fixtures = [
            dict(title="Recorded", lens="Wide"),
            dict(title="Tagged", tags=["Wide-angle lens"]),
            dict(title="Captioned", description="Photographed with a wide lens."),
            dict(title="Framing only", tags=["Wide angle shot"]),
            dict(title="Framing and lens", tags=["Wide angle shot"], lens="Telephoto"),
            dict(title="Conflicting", tags=["Wide angle lens"], lens="Telephoto"),
        ]
        for i, metadata in enumerate(fixtures):
            self.catalog._store(metadata, self.image + bytes([i]))
        for text in ("wide angle lens", "wide lens"):
            with self.subTest(text=text):
                shots = self.catalog.search({"q": text})["shots"]
                self.assertEqual([shot["title"] for shot in shots], ["Recorded", "Tagged", "Captioned"])

    def historical_row(self, number, *, seed="", origin=None, **metadata):
        image = self.image[:2] + b"\xff\xfe\x00\x03" + bytes([number]) + self.image[2:]
        shot = self.catalog.import_shot({"title":f"Earlier reference {number}", "image_base64":base64.b64encode(image).decode()})
        shot.update(provenance_kind="licensed_source")
        shot.update(metadata)
        media = self.catalog.media_path(shot["id"])
        if seed:
            media.unlink()
        with self.catalog._db() as db:
            db.execute("UPDATE shots SET origin=?, media=?, payload=? WHERE id=?",
                       (origin, "seed:"+seed if seed else media.name, json.dumps(shot), shot["id"]))
        return shot["id"], image

    def test_upgrade_retires_identifiable_defaults_and_recovers_original_pixels(self):
        self.only_feed()
        defaults = ({"id":"commons-stills","kind":"commons","category":"Film stills"},
                    {"id":"commons-screenshots","kind":"commons","category":"Film screenshots"},
                    {"id":"director-film-editions","kind":"editions"})
        with self.catalog._db() as db:
            for source in defaults:
                self.catalog._write_source(db, dict(source, enabled=True))
        seed, image = self.historical_row(1,seed="old.jpg",film="Earlier references")
        archive, _ = self.historical_row(2,collection="bundled/early-color.zip",film="Earlier references")
        default_feed, _ = self.historical_row(3,origin="commons:42", source_name="Wikimedia Commons",
                        metadata_origin="Wikimedia file metadata; cinematic tags unreviewed",film="Earlier references")
        edited, _ = self.historical_row(4,collection="bundled/silent-classics.zip", metadata_edited_at="2026-01-01")
        personal, _ = self.historical_row(5,collection="bundled/silent-classics.zip",provenance_kind="personal_import")
        owner_pack, _ = self.historical_row(6,collection="workspace/sound-cinema.zip",metadata_origin="Owner's own labels")
        root = Path(self.tmp.name)
        previous = root/"previous-install"; previous.mkdir()
        (previous/"old.jpg").write_bytes(image)
        with patch("director.catalog.SEED_DIR", previous):
            upgraded = Catalog(root)
        self.assertEqual({s["id"] for s in upgraded.search({})["shots"]},{edited,personal,owner_pack})
        self.assertEqual(upgraded.search({"film":"Earlier references"})["total"],0)
        self.assertNotIn("Earlier references",{item["value"] for item in upgraded.search({})["facets"]["film"]})
        self.assertEqual([s["id"] for s in upgraded.source_status()["sources"]],["test"])
        self.assertEqual(upgraded.count(),3)
        for sid in (seed,archive,default_feed):
            self.assertEqual(upgraded.get(sid)["id"],sid)
            self.assertTrue(upgraded.media_path(sid).is_file())
        self.assertEqual(upgraded.media_path(seed).parent,upgraded.media_dir)
        self.assertEqual(hashlib.sha256(upgraded.media_path(seed).read_bytes()).digest(),hashlib.sha256(image).digest())
        self.assertEqual((previous/"old.jpg").read_bytes(),image)
        self.assertEqual(Catalog(root).count(),3)
        upgraded.update_shot(archive,{"title":"Retain my own note"})
        retained = upgraded.import_shot({"image_base64":base64.b64encode(image).decode()})
        self.assertEqual(retained["id"],seed)
        self.assertEqual(Catalog(root).count(),5)

    def test_missing_or_mismatched_recovery_can_retry_and_custom_feed_ids_are_preserved(self):
        root = Path(self.tmp.name)
        sid, expected = self.historical_row(1,seed="unavailable.jpg")
        self.catalog.configure_sources({"sources":[{"id":"commons-stills","kind":"json","url":"https://example.org/my-source"},
                                                   {"id":"director-film-editions","kind":"json","url":"https://example.org/my-editions"}]})
        recovery = root/"legacy-seeds"; recovery.mkdir()
        (recovery/"unavailable.jpg").write_bytes(b"unrelated file")
        current = Catalog(root)
        self.assertIsNone(current.media_path(sid))
        self.assertEqual(current.get(sid)["id"],sid)
        self.assertEqual(current.count(),0)
        self.assertEqual({s["id"] for s in current.source_status()["sources"]},{"commons-stills","director-film-editions"})
        (recovery/"unavailable.jpg").write_bytes(expected)
        reopened = Catalog(root)
        self.assertEqual(reopened.media_path(sid).read_bytes(),expected)
        self.assertEqual(reopened.count(),0)

    def test_local_import_rejects_svg_and_deduplicates_image(self):
        existing = self.catalog.import_shot({"title": "Duplicate", "image_base64": base64.b64encode(self.image).decode()})
        self.catalog.import_shot({"image_base64": base64.b64encode(self.image).decode()})
        self.assertEqual(1, self.catalog.search({})["total"])
        self.assertIsNotNone(self.catalog.get(existing["id"]))
        with self.assertRaisesRegex(ValueError, "PNG, JPEG, or WebP"):
            self.catalog.import_shot({"image_base64": base64.b64encode(b"<svg onload='bad'/>").decode()})
        with self.assertRaises(ValueError):
            self.catalog.import_shot({"image_base64": "!notbase64"})
        self.assertIsNone(self.catalog.media_path("../../anything"))

    def test_matching_import_restores_missing_media_without_changing_identity(self):
        for number, old_seed in ((20, "missing-old-seed.jpg"), (21, "")):
            with self.subTest(old_seed=old_seed):
                sid, data = self.historical_row(number, seed=old_seed, origin=f"https://example.org/frame/{number}")
                if not old_seed:
                    self.catalog.media_path(sid).unlink()
                self.assertIsNone(self.catalog.media_path(sid))
                self.catalog._store({"origin":f"https://example.org/frame/{number}"}, JPEG)
                self.assertIsNone(self.catalog.media_path(sid))
                restored = self.catalog.import_shot({"title":"Imported reference", "provenance_kind":"shotdeck_reference",
                                                     "image_base64":base64.b64encode(data).decode()})
                self.assertEqual(restored["id"], sid)
                self.assertEqual(restored["provenance_kind"], "shotdeck_reference")
                self.assertEqual(restored["title"], f"Earlier reference {number}")
                self.assertEqual(self.catalog.media_path(sid).read_bytes(), data)

    def test_failed_deck_restores_previous_media_mapping_and_provenance(self):
        from media_fixtures import deck
        from director.shotdeck import import_deck
        sid, data = self.historical_row(22, seed="missing.jpg",film="Personal film name")
        previous = self.catalog.get(sid)
        with self.assertRaises(ValueError):
            import_deck(self.catalog,deck(("first.jpg",data),("bad.jpg",b"invalid")))
        self.assertEqual(self.catalog.get(sid),previous)
        self.assertIsNone(self.catalog.media_path(sid))
        self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
        with self.catalog._db() as db:
            self.assertEqual(db.execute("SELECT media FROM shots WHERE id=?",(sid,)).fetchone()[0],"seed:missing.jpg")

    def test_restart_pagination_and_download_failure_preserves_checkpoint(self):
        self.only_feed()
        page = {"shots": [self.remote_row()], "next": "https://example.org/page2.json"}
        # Unique JPEG bytes preserve the valid image signature.
        with patch.object(self.catalog, "_json", return_value=page), patch.object(self.catalog, "_fetch", return_value=(self.image + b"new", {})):
            self.assertEqual(1, self.catalog.sync()["imported"])
        restarted = Catalog(Path(self.tmp.name))
        feed = next(s for s in restarted.source_status()["sources"] if s["id"] == "test")
        self.assertEqual(page["next"], feed["cursor"]["next"])
        later = self.remote_row("Later still")
        later["image_url"] += "?v=2"
        with patch.object(restarted, "_json", return_value={"shots": [later]}), patch.object(restarted, "_fetch", side_effect=OSError("offline")):
            result = restarted.sync()
        self.assertEqual("partial", result["status"])
        feed = next(s for s in restarted.source_status()["sources"] if s["id"] == "test")
        self.assertEqual(page["next"], feed["cursor"]["next"])
        self.assertIn("offline", feed["last_error"])

    def test_rate_limit_retry_after_is_respected(self):
        self.only_feed()
        error = urllib.error.HTTPError("https://example.org", 429, "Rate limited", {"Retry-After": "1200"}, None)
        with patch.object(self.catalog, "_json", side_effect=error):
            self.catalog.sync()
        feed = next(s for s in self.catalog.source_status()["sources"] if s["id"] == "test")
        self.assertGreater(feed["next_run"], time.time() + 1190)
        with patch.object(self.catalog, "_json") as fetch:
            self.catalog.sync()
            fetch.assert_not_called()

    def test_feed_checksum_mismatch_can_retry_with_original_bytes(self):
        self.only_feed()
        row = dict(self.remote_row(), sha256=hashlib.sha256(self.image).hexdigest().upper())
        with patch.object(self.catalog, "_json", return_value={"shots": [row]}), patch.object(
            self.catalog, "_fetch", side_effect=[(self.image + b"different", {}), (self.image, {})]
        ):
            first = self.catalog.sync()
            self.assertEqual((first["status"], first["imported"]), ("partial", 0))
            self.assertIn("SHA-256", first["sources"][0]["error"])
            self.assertEqual(self.catalog.count(), 0)
            self.assertEqual(list(self.catalog.media_dir.iterdir()), [])
            self.assertEqual(self.feed()["imported"], 0)
            with patch("director.catalog.time.time", return_value=self.feed()["next_run"] + 1):
                second = self.catalog.sync(due_only=True)

        self.assertEqual((second["status"], second["imported"]), ("complete", 1))
        self.assertEqual(self.feed()["imported"], 1)
        shot = self.catalog.search({})["shots"][0]
        self.assertEqual(self.catalog.media_path(shot["id"]).read_bytes(), self.image)

    def test_feed_rejects_malformed_declared_checksums_before_fetching_images(self):
        self.only_feed()
        for digest in (None, "", "0" * 63, "g" * 64):
            with self.subTest(digest=digest):
                page = {"shots": [dict(self.remote_row(), sha256=digest)]}
                with (
                    patch.object(self.catalog, "_json", return_value=page),
                    patch.object(self.catalog, "_fetch") as fetch,
                    patch("director.catalog.time.time", return_value=self.feed()["next_run"] + 1),
                ):
                    result = self.catalog.sync()
                fetch.assert_not_called()
                self.assertEqual((result["status"], result["imported"]), ("partial", 0))
                self.assertIn("SHA-256", result["sources"][0]["error"])

    def test_commons_requires_reusable_license_and_image_mime(self):
        source = {"id":"my-archive", "kind":"commons", "category":"Film screenshots"}
        metadata = {"LicenseShortName": {"value": "All rights reserved"}}
        image = {"mime": "image/jpeg", "url": "https://example.org/a.jpg",
                 "descriptionurl": "https://commons.wikimedia.org/wiki/File:A_still.jpg", "extmetadata": metadata}
        page = {"pageid": 1, "title": "File:A still.jpg", "imageinfo": [image]}
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}, "continue": {"gcmcontinue": "checkpoint"}}):
            rows, cursor = self.catalog._commons_page(source)
        self.assertEqual([], rows)
        self.assertEqual({"gcmcontinue": "checkpoint"}, cursor)
        metadata["LicenseShortName"]["value"] = "CC BY-SA 4.0"
        with patch.object(self.catalog, "_json", return_value={"query": {"pages": {"1": page}}}):
            self.assertEqual([], self.catalog._commons_page(source)[0])
            metadata.update(Artist={"value": "<b>Example film author</b>"}, Credit={"value": "Film archive"},
                            LicenseUrl={"value": "https://creativecommons.org/licenses/by-sa/4.0/"})
            rows, _ = self.catalog._commons_page(source)
            self.assertEqual("Example film author · Film archive", rows[0]["attribution"])
            self.assertEqual(image["descriptionurl"], rows[0]["source_url"])
            self.assertEqual(metadata["LicenseUrl"]["value"], rows[0]["license_url"])
            image["mime"] = "image/svg+xml"
            self.assertEqual([], self.catalog._commons_page(source)[0])

    def test_overlapping_sync_is_not_started(self):
        self.catalog._sync_lock.acquire()
        try:
            self.assertEqual("already_running", self.catalog.sync()["status"])
        finally:
            self.catalog._sync_lock.release()

    def test_private_sources_are_rejected(self):
        for url in ("http://example.org/feed", "https://user:secret@example.org/feed", "https://127.0.0.1/feed", "https://[::1]/feed"):
            with self.assertRaises(ValueError):
                public_url(url)

    def test_custom_feed_pagination_and_redirects_stay_on_source_host(self):
        self.only_feed()
        with patch.object(self.catalog, "_json", return_value={"shots": [], "next": "https://other.example/page2"}):
            with self.assertRaisesRegex(ValueError, "pagination must stay"):
                self.catalog._feed_page(self.feed())
        request = urllib.request.Request("https://example.org/feed.json")
        with patch("director.catalog.public_url", return_value="https://example.org/page2") as validate_url:
            redirect = PublicRedirect("example.org")
            with self.assertRaisesRegex(ValueError, "redirects must stay"):
                redirect.redirect_request(request, None, 302, "Found", {}, "https://other.example/page2")
            validate_url.assert_not_called()
            target = redirect.redirect_request(request, None, 302, "Found", {}, "https://example.org/page2")
            validate_url.assert_called_once_with("https://example.org/page2")
            self.assertEqual("https://example.org/page2", target.full_url)

    def test_edit_descriptive_metadata_preserves_provider_provenance_and_asset(self):
        self.only_feed()
        original, _ = self.catalog._store(self.remote_row(), self.image, source=self.feed())
        media = self.catalog.media_path(original["id"])
        updated = self.catalog.update_shot(original["id"], {"title": "My lighting study", "lighting": "Soft window light", "camera": "Unknown production camera", "lens": "Perspective study", "camera_angle": "Low angle", "tags": "Edited, Study"})
        self.assertEqual(original["id"], updated["id"])
        self.assertEqual(media, self.catalog.media_path(updated["id"]))
        self.assertEqual(original["attribution"], updated["attribution"])
        self.assertEqual("Soft window light", self.catalog.get(updated["id"])["lighting"])
        self.assertEqual(1, self.catalog.search({"tag": "Edited"})["total"])
        for forbidden in ({"id": "other"}, {"license": "Mine"}, {"attribution": "Someone else"}, {"source_url": "https://other.example"}, {"original_provenance": {}}):
            with self.assertRaises(ValueError):
                self.catalog.update_shot(original["id"], forbidden)
        self.assertEqual(original["license"], self.catalog.get(original["id"])["license"])

    def test_personal_metadata_edits_are_durable_without_mutating_image(self):
        personal = self.catalog.import_shot({"title": "My own frame", "image_base64": base64.b64encode(self.image + b"personal").decode()})
        self.assertEqual("personal_import", personal["provenance_kind"])
        edited = self.catalog.update_shot(personal["id"], {"camera": "Owner's camera", "lighting": "Window light", "license": "Copyright owner", "attribution": "My credit", "colors": ["Blue"]})
        restarted = Catalog(Path(self.tmp.name))
        self.assertEqual("Owner's camera", restarted.get(edited["id"])["camera"])
        self.assertEqual("Copyright owner", restarted.get(edited["id"])["license"])
        self.assertEqual(personal["original_provenance"], edited["original_provenance"])
        with self.assertRaises(KeyError):
            self.catalog.update_shot("missing", {"title": "x"})

    def test_fresh_head_is_checked_before_independent_backfill_finishes(self):
        self.only_feed()
        def row(name):
            return dict(self.remote_row(name), image_url='https://example.org/' + name + '.jpg')
        version = [1]
        calls = []
        def page(url):
            calls.append(url)
            if url.endswith('feed.json'):
                return {'shots': [row('first' if version[0] == 1 else 'new-head')],
                        'next': 'https://example.org/page2.json' if version[0] == 1 else 'https://example.org/fresh-tail.json'}
            if url.endswith('fresh-tail.json'):
                return {'shots': [row('first')], 'next': 'https://example.org/page2.json'}
            if url.endswith('page2.json'):
                return {'shots': [row('backfill')], 'next': 'https://example.org/page3.json'}
            raise AssertionError(url)
        with patch('director.catalog.public_url', side_effect=lambda u: u), patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch', side_effect=lambda u: (self.image + u.encode(), {})):
            self.assertEqual(self.catalog.sync()['imported'], 1)
            version[0] = 2
            calls.clear()
            result = self.catalog.sync()
        self.assertEqual(calls, ['https://example.org/feed.json', 'https://example.org/fresh-tail.json', 'https://example.org/page2.json'])
        self.assertEqual(result['imported'], 2)
        self.assertEqual(self.catalog.count(), 3)
        self.assertEqual(self.catalog.search({'q': 'new-head'})['total'], 1)
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(source['cursor'], {'next': 'https://example.org/page3.json'})
        self.assertEqual(source['fresh_cursors'], [])

    def test_partial_fresh_page_retries_without_losing_tail_or_double_counting(self):
        self.only_feed()
        row = lambda name: dict(self.remote_row(name), image_url='https://example.org/' + name + '.jpg')
        self.catalog._save_progress(self.feed(), initialized=True, cursor={"next": "https://example.org/backlog.json"})
        def page(url):
            if url.endswith('feed.json'):
                return {'shots': [row('new-one'), row('new-two')], 'next': 'https://example.org/tail.json'}
            if url.endswith('tail.json'):
                return {'shots': [row('new-three')]}
            if url.endswith('backlog.json'):
                return {'shots': [row('old-one')], 'next': 'https://example.org/backlog2.json'}
            raise AssertionError(url)
        fail = [True]
        def image(url):
            if url.endswith('new-two.jpg') and fail[0]:
                raise OSError('transient image failure')
            return self.image + url.encode(), {}
        with patch('director.catalog.public_url', side_effect=lambda u: u), patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch', side_effect=image):
            first = self.catalog.sync()
            self.assertEqual(first['status'], 'partial')
            self.assertEqual(first['imported'], 1)
            checkpoint = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
            self.assertEqual(checkpoint['cursor'], {'next': 'https://example.org/backlog.json'})
            self.assertEqual(checkpoint['fresh_cursors'], [{'next': 'https://example.org/tail.json'}])
            fail[0] = False
            with patch('director.catalog.time.time', return_value=checkpoint['next_run'] + 1):
                second = self.catalog.sync()
        self.assertEqual(second['status'], 'complete')
        self.assertEqual(second['imported'], 3)
        self.assertEqual(self.catalog.count(), 4)
        final = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(final['imported'], 4)
        self.assertEqual(final['cursor'], {'next': 'https://example.org/backlog2.json'})
        self.assertEqual(final['fresh_cursors'], [])

    def test_concurrent_config_disable_is_not_overwritten_by_inflight_sync(self):
        self.only_feed()
        entered, release = threading.Event(), threading.Event()
        def page(url):
            entered.set()
            self.assertTrue(release.wait(4))
            return {'shots': [self.remote_row()]}
        results = []
        with patch.object(self.catalog, '_json', side_effect=page), patch.object(self.catalog, '_fetch') as download:
            worker = threading.Thread(target=lambda: results.append(self.catalog.sync()))
            worker.start()
            try:
                self.assertTrue(entered.wait(4))
                other = Catalog(Path(self.tmp.name))
                with patch('director.catalog.public_url', side_effect=lambda u: u):
                    other.configure_sources({'sources': [{'id': 'test', 'enabled': False, 'name': 'Owner choice', 'interval_hours': 12}]})
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            download.assert_not_called()
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertFalse(source['enabled'])
        self.assertEqual(source['name'], 'Owner choice')
        self.assertEqual(source['interval_hours'], 12)
        self.assertEqual(source['cursor'], {})
        self.assertEqual(results[0]['sources'][0]['status'], 'Configuration changed')

    def test_source_counts_exclude_concurrent_personal_imports(self):
        self.only_feed()
        def fetch(url):
            self.catalog.import_shot({'image_base64': base64.b64encode(self.image + b'personal-during-sync').decode()})
            return self.image + b'remote-during-sync', {}
        with patch.object(self.catalog, '_json', return_value={'shots': [self.remote_row()]}), patch.object(self.catalog, '_fetch', side_effect=fetch):
            self.assertEqual(self.catalog.sync()['imported'], 1)
        self.assertEqual(self.catalog.count(), 2)
        source = next(s for s in self.catalog.source_status()['sources'] if s['id'] == 'test')
        self.assertEqual(source['imported'], 1)

    def test_different_source_urls_with_identical_bytes_retain_origin_aliases(self):
        self.only_feed()
        rows = [dict(self.remote_row(), image_url='https://example.org/' + str(index) + '.jpg') for index in range(2)]
        with patch.object(self.catalog, '_json', return_value={'shots': rows}), patch.object(self.catalog, '_fetch', return_value=(self.image + b'shared', {})) as download:
            self.assertEqual(self.catalog.sync()['imported'], 1)
            self.assertEqual(download.call_count, 2)
            download.reset_mock()
            self.assertEqual(self.catalog.sync()['imported'], 0)
            download.assert_not_called()

    def test_another_catalog_instance_and_process_cannot_overlap_sync(self):
        self.only_feed()
        other = Catalog(Path(self.tmp.name))
        self.assertTrue(self.catalog._sync_lease.acquire())
        try:
            self.assertEqual(other.sync()['status'], 'already_running')
            self.assertTrue(other.source_status()['syncing'])
            child = subprocess.run([sys.executable, "-m", "director", "--sync", "--data-dir", self.tmp.name],
                                   cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15, check=True)
            self.assertEqual(json.loads(child.stdout)['status'], 'already_running')
        finally:
            self.catalog._sync_lease.release()
        self.assertFalse(other.source_status()['syncing'])

    def test_interruption_after_insert_keeps_source_count_across_restart(self):
        self.only_feed()
        store = self.catalog._store

        def interrupted_store(*args, **kwargs):
            store(*args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(self.catalog, "_json", return_value={"shots": [self.remote_row()]}), \
             patch.object(self.catalog, "_fetch", return_value=(self.image + b"saved-before-interruption", {})), \
             patch.object(self.catalog, "_store", side_effect=interrupted_store):
            with self.assertRaises(KeyboardInterrupt):
                self.catalog.sync()

        restarted = Catalog(Path(self.tmp.name))
        self.assertEqual(1, restarted.count())
        self.assertEqual(1, self.feed(restarted)["imported"])
        with patch.object(restarted, "_json", return_value={"shots": [self.remote_row()]}), \
             patch.object(restarted, "_fetch") as download:
            self.assertEqual(0, restarted.sync()["imported"])
            download.assert_not_called()
        self.assertEqual(1, self.feed(restarted)["imported"])

    def test_source_edit_after_download_keeps_committed_image_and_rejects_stale_image(self):
        self.only_feed()
        other = Catalog(Path(self.tmp.name))
        first = self.remote_row("First image")
        second = dict(self.remote_row("Second image"), image_url="https://example.org/two.jpg")

        def fetch(url):
            if url == second["image_url"]:
                other.configure_sources({"sources": [{"id": "test", "enabled": False, "interval_hours": 12}]})
            return self.image + url.encode(), {}

        with patch.object(self.catalog, "_json", return_value={"shots": [first, second]}), \
             patch.object(self.catalog, "_fetch", side_effect=fetch):
            result = self.catalog.sync()
        self.assertEqual("partial", result["status"])
        self.assertEqual(1, result["imported"])
        self.assertEqual("Configuration changed", result["sources"][0]["status"])
        self.assertEqual(1, self.catalog.count())
        self.assertEqual(1, self.feed()["imported"])
        self.assertFalse(self.feed()["enabled"])
        self.assertEqual(12, self.feed()["interval_hours"])

    def test_source_switch_clears_progress_and_owner_edits_preserve_it(self):
        self.only_feed()
        with patch.object(self.catalog, "_json", return_value={"shots": [self.remote_row()], "next": "page2.json"}), \
             patch.object(self.catalog, "_fetch", return_value=(self.image + b"old-source", {})):
            self.assertEqual(1, self.catalog.sync()["imported"])
        before_edit = self.feed()
        with patch("director.catalog.socket.getaddrinfo", side_effect=OSError("offline")):
            self.catalog.configure_sources({"sources": [{"id": "test", "name": "Renamed", "interval_hours": 4}]})
        edited = self.feed()
        self.assertEqual(before_edit["cursor"], edited["cursor"])
        self.assertEqual(before_edit["imported"], edited["imported"])
        self.assertAlmostEqual(7200, before_edit["next_run"] - edited["next_run"], places=1)
        self.catalog.configure_sources({"sources": [{"id": "test", "name": "Renamed", "interval_hours": 4}]})
        self.assertEqual(edited, self.feed())
        self.catalog.configure_sources({"sources": [{"id": "test", "url": "https://example.org/new-feed.json"}]})
        changed = self.feed()
        self.assertFalse(changed["initialized"])
        self.assertEqual({}, changed["cursor"])
        self.assertEqual(0, changed["imported"])
        self.assertNotIn("last_success", changed)
        self.assertEqual(1, self.catalog.count())


if __name__ == "__main__":
    unittest.main()
