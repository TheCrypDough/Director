import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen

from director.catalog import Catalog, visible_shot
from director.server import LocalServer


class ShuffleTests(unittest.TestCase):
    first = {"sort": "random", "seed": "0123456789abcdef"}
    second = {"sort": "random", "seed": "fedcba9876543210"}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.catalog = Catalog(self.directory)
        self.addCleanup(self.catalog.stop_scheduler)
        self.rows = [
            dict(
                id=f"shot-{index:02}",
                title=f"{'Glasshouse' if index % 3 else 'Greenhouse'} {index}",
                film=("Straße", "Square", "Station")[index % 3],
                shot_size="Wide shot",
                tags=["Night" if index % 4 else "Day"],
                provenance_kind="shotdeck_reference" if index % 5 else "personal_import",
            )
            for index in range(61)
        ]
        with closing(sqlite3.connect(self.catalog.db_path)) as db, db:
            db.executemany("INSERT INTO shots VALUES (?,NULL,NULL,?,'sample.jpg')",
                           [(shot["id"], json.dumps(shot)) for shot in self.rows])
        self.catalog.search({"page_size": 1})

    @staticmethod
    def ids(response):
        return [shot["id"] for shot in response["shots"]]

    def test_seed_is_stable_across_pages_requests_and_reopen(self):
        first = self.catalog.search({**self.first, "page_size": 100})
        second = self.catalog.search({**self.second, "page_size": 100})
        self.assertEqual((first["total"], first["library_total"]), (61, 61))
        self.assertCountEqual(self.ids(first), [shot["id"] for shot in self.rows])
        self.assertCountEqual(self.ids(first), self.ids(second))
        self.assertNotEqual(self.ids(first), self.ids(second))
        paged = [sid for page in range(1, 5)
                 for sid in self.ids(self.catalog.search({**self.first, "page_size": 19, "page": page}))]
        self.assertEqual(paged, self.ids(first))
        self.assertEqual(self.ids(self.catalog.search({**self.first, "page": 10**40})), [])

        reopened = Catalog(self.directory)
        self.addCleanup(reopened.stop_scheduler)
        self.assertEqual(self.ids(reopened.search({**self.first, "page_size": 100})), paged)

    def test_facets_query_ids_collection_and_motion_preserve_relative_order(self):
        full = self.catalog.search({**self.first, "page_size": 100})
        scoped_params = {
            **self.first, "collection": "shotdeck", "film": ["STRASSE", "square"], "tag": "night",
            "ids": ",".join(shot["id"] for shot in self.rows[8:56]), "page_size": 100,
        }
        expected = [shot["id"] for shot in full["shots"]
                    if shot["provenance_kind"] == "shotdeck_reference"
                    and shot["film"] in ("Straße", "Square") and "Night" in shot["tags"]
                    and 8 <= int(shot["id"].split("-")[-1]) < 56]
        self.assertGreater(len(expected), 5)
        filtered = self.catalog.search(scoped_params)
        self.assertEqual(self.ids(filtered), expected)
        self.assertEqual(filtered["total"], len(expected))
        self.assertEqual(filtered["facets"]["film"], self.catalog.search({"collection": "shotdeck"})["facets"]["film"])

        search_params = {**scoped_params, "q": "glasshouse"}
        matching = self.ids(self.catalog.search(search_params))
        self.assertEqual(matching, [sid for sid in expected if int(sid[-2:]) % 3])
        with patch.object(self.catalog, "_search_index_enabled", False):
            self.assertEqual(self.ids(self.catalog.search(search_params)), matching)
        self.assertEqual(self.ids(self.catalog.search({**search_params, "q": "greenhouse"})),
                         [sid for sid in expected if sid not in matching])

        clips = {sid: "/motion/" + sid for sid in expected[::3]}
        response = self.catalog.search(scoped_params, motion_availability=lambda *_: (clips.keys(), clips, 13))
        self.assertEqual(self.ids(response), list(clips))
        self.assertEqual(response["motion_revision"], 13)
        self.assertEqual([shot["motion_clip_url"] for shot in response["shots"]], list(clips.values()))

    def test_browsing_hydrates_only_requested_payloads_and_excludes_archived_shots(self):
        for params in ({}, {"collection": "shotdeck"}, {"tag": "night", "film": ["Straße", "Square"]}):
            with self.subTest(params=params), patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate:
                response = self.catalog.search({**self.first, **params, "page_size": 5, "page": 2})
                self.assertEqual(len(response["shots"]), 5)
                self.assertEqual(hydrate.call_count, 5)

        before = self.ids(self.catalog.search({**self.first, "page_size": 100}))
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": before[:1]})
        self.assertEqual(self.ids(self.catalog.search({**self.first, "page_size": 100})), before[1:])
        self.catalog.set_shot_lifecycle({"action": "restore", "ids": before[:1]})
        self.assertEqual(self.ids(self.catalog.search({**self.first, "page_size": 100})), before)

    def test_missing_or_invalid_seed_uses_stable_default_and_other_sorts_ignore_seed(self):
        default = self.catalog.search({"sort": "random"})
        for seed in ("", "wrong", "0" * 17, "F" * 16, ["0" * 16], "0" * 16):
            with self.subTest(seed=seed):
                self.assertEqual(self.catalog.search({"sort": "random", "seed": seed}), default)
        self.assertEqual(self.catalog.search({"seed": self.first["seed"]}), self.catalog.search({}))

    def test_http_query_accepts_the_full_title_selection_with_shuffle_and_motion(self):
        fields = [("film", f"Title {index}") for index in range(73)] + [("film", "Square")]
        fields.extend(dict(self.first, q="Glasshouse", media_type="Unclassified",
                           motion="matched", collection="shotdeck", page=2, page_size=24).items())
        fields.extend(dict(year="2026", time_period="1980s", lens="50 mm", camera="Super 16",
                           aspect_ratio="1.66:1", tag="Collection: Night work").items())
        self.assertEqual(len(fields), 88)
        with LocalServer(0, self.directory, schedule=False) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with urlopen(f"{server.origin}/api/shots?{urlencode(fields)}", timeout=3) as response:
                    body = json.load(response)
                self.assertEqual((body["total"], body["page"], body["page_size"]), (0, 2, 24))
            finally:
                server.shutdown()
                worker.join()
