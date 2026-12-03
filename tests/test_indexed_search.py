import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from director import browse_index
from director.catalog import Catalog, browse_projection, visible_shot


class IndexedSearchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.database = self.workspace / "catalog.sqlite3"
        with closing(sqlite3.connect(self.database)) as db, db:
            if not db.execute("SELECT 1 FROM pragma_module_list WHERE name='fts5'").fetchone():
                self.skipTest("The SQLite build does not include FTS5")
            db.execute("""CREATE TABLE shots (id TEXT PRIMARY KEY, digest TEXT UNIQUE,
                origin TEXT UNIQUE, payload TEXT NOT NULL, media TEXT NOT NULL)""")
            fixtures = [
                dict(id="exact", title="City wide angle lens", lens="Telephoto", film="Straße"),
                dict(id="earlier", title="Crossing", location="Urban", lens="Wide", film="STRASSE", tags=["Street"]),
                dict(id="private", title="Straße Crossing", location="Urban", lens="Wide", film="Straße",
                     provenance_kind="shotdeck_reference", shot_size="Close-up", tags=["Street"]),
                dict(id="later", title="Warehouse", location="Urban", lens="Wide", film="STRASSE", tags=["Street"]),
                dict(id="veto", title="Corner", description="City on a wide angle lens", lens="Telephoto"),
                dict(id="credits", title="Company", attribution="unsearchablecredit"),
            ]
            fixtures.extend(dict(id=f"unused{i}", title=f"Distractor {i}", colors=["Blue"]) for i in range(128))
            db.executemany("INSERT INTO shots VALUES (?,NULL,NULL,?,'sample.jpg')",
                           [(row["id"], json.dumps(row)) for row in fixtures])
        self.catalog = Catalog(self.workspace)

    def test_indexed_query_keeps_exact_bypass_related_terms_and_collection_wide_facets(self):
        params = {"q": "city wide angle lens"}
        with patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
            response = self.catalog.search(params)
        self.assertEqual([shot["id"] for shot in response["shots"]], ["exact", "later", "private", "earlier"])
        self.assertEqual(hydrate.call_count, 5)
        self.assertEqual(response["library_total"], 134)
        self.assertEqual(response["facets"]["colors"], [{"value": "Blue", "count": 128}])
        self.assertEqual(self.catalog.search({"q": "unsearchablecredit"})["total"], 0)

    def test_indexed_and_exhaustive_responses_match(self):
        for params in (
            {"q": "city wide angle lens", "page_size": 2, "page": 2},
            {"q": "city wide angle lens", "sort": "film", "tag": ["street", "alley"]},
            {"q": "city wide angle lens", "ids": "earlier,exact"},
            {"q": "city wide angle lens", "collection": "shotdeck", "sort": "title"},
            {"q": "Straße crossing"}, {"q": "city 35.5mm"}, {"q": "missingtoken"},
            {"q": "show me"}, {"q": "wide angle lens"}, {"q": "…"},
        ):
            with self.subTest(params=params):
                actual = self.catalog.search(params)
                with patch.object(self.catalog, "_search_index_enabled", False, create=True):
                    self.assertEqual(actual, self.catalog.search(params))

    def test_lookup_above_candidate_budget_preserves_the_complete_result(self):
        params = {"q": "city wide angle lens", "page_size": 2, "page": 2}
        expected = self.catalog.search(params)
        with patch("director.search_index.MAX_CANDIDATES", 3):
            self.assertEqual(self.catalog.search(params), expected)

    def test_craft_exclusions_preserve_all_positive_anchor_evidence_paths(self):
        query = "directly overhead without handheld"
        fixtures = [
            dict(id="craft-exact", title=query, movement="Handheld"),
            dict(id="craft-film", title="Flyover", film=query, movement="Handheld"),
            dict(id="craft-field", title="Walkway", camera_angle="Bird's eye"),
            dict(id="craft-tag", title="Steps", tags=["Top down"], provenance_kind="shotdeck_reference",
                 shot_size="Close-up"),
            dict(id="craft-caption", title="Terminal", description="View from directly overhead"),
            dict(id="craft-excluded", title="Square", camera_angle="Overhead", movement="Handheld"),
            dict(id="craft-focal", title="Slate", lens="35.5mm", movement="Static"),
        ]
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("INSERT INTO shots VALUES (?,NULL,NULL,?,'sample.jpg')",
                           [(row["id"], json.dumps(row)) for row in fixtures])

        with patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
            actual = self.catalog.search({"q": query})
        self.assertEqual([shot["id"] for shot in actual["shots"]],
                         ["craft-film", "craft-exact", "craft-field", "craft-tag", "craft-caption"])
        # Journaling can project both indexes. Even during refresh, the query
        # hydrates only the six new candidates and their posting/browse deltas.
        self.assertLess(hydrate.call_count, 50)
        for params in (
            {"q": query}, {"q": query, "collection": "shotdeck"},
            {"q": query, "camera_angle": "Bird's eye", "page_size": 1},
            {"q": "35.5 mm lens without handheld"}, {"q": "wide lens without handheld"},
            {"q": "city without street"}, {"q": "without handheld", "ids": "craft-film,craft-tag"},
        ):
            with self.subTest(params=params):
                actual = self.catalog.search(params)
                with patch.object(self.catalog, "_search_index_enabled", False):
                    self.assertEqual(actual, self.catalog.search(params))
        with patch("director.search_index.candidates", side_effect=AssertionError("No positive anchor")):
            result = self.catalog.search({"q": "without handheld", "ids": "craft-film,craft-tag"})
        self.assertEqual([shot["id"] for shot in result["shots"]], ["craft-tag"])
        result = self.catalog.search({"q": "35.5 mm lens without handheld"})
        self.assertEqual([shot["id"] for shot in result["shots"]], ["craft-focal"])

    def test_reopen_rebuilds_a_previous_token_projection(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE text_search_version SET version='obsolete'")
            db.execute("INSERT INTO text_search_words(text_search_words) VALUES ('delete-all')")
        params = {"q": "city wide angle lens"}
        self.assertEqual(self.catalog.search(params)["total"], 4)
        reopened = Catalog(self.workspace)
        with patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
            self.assertEqual(reopened.search(params)["total"], 4)
        self.assertEqual(hydrate.call_count, 5)

    def test_index_catches_older_writer_changes_even_after_browse_journal_is_consumed(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE shots SET payload=json_set(payload, '$.title', 'Solstice') WHERE id='later'")
            db.execute("INSERT INTO retired_catalog_shots VALUES ('exact')")
            order = db.execute("SELECT rowid FROM shots WHERE id='earlier'").fetchone()[0]
            payload = json.dumps(dict(id="earlier", title="Monsoon"))
            db.execute("INSERT OR REPLACE INTO shots VALUES (?,NULL,NULL,?,'sample.jpg')", ("earlier", payload))
            replacement = db.execute("SELECT rowid FROM shots WHERE id='earlier'").fetchone()[0]
            self.assertNotEqual(order, replacement)
            browse_index.flush(db, browse_projection)
        self.assertEqual([shot["title"] for shot in self.catalog.search({"q": "solstice"})["shots"]], ["Solstice"])
        self.assertEqual([shot["title"] for shot in self.catalog.search({"q": "monsoon"})["shots"]], ["Monsoon"])
        self.assertEqual(
            [shot["id"] for shot in self.catalog.search({"q": "city wide angle lens"})["shots"]],
            ["later", "private"],
        )
