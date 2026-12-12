"""Shot time ordering in browsed and searched reference results."""

import json
import tempfile
import unittest
from unittest.mock import patch

from director import search_index
from director.catalog import Catalog, _source_timecode_seconds, visible_shot


class ShotTimeSortTests(unittest.TestCase):
    filters = {"collection": "shotdeck", "film": "Field Notes", "tag": "Coastal", "sort": "shot_time",
               "page_size": 3}
    chronological_ids = ["zero", "higher-frame-faster", "lower-frame-slower", "half-at-60", "half-at-24",
                         "whole-with-frames", "whole-seconds", "hour", "missing-newer", "invalid-drop-frame",
                         "invalid-frame", "invalid-minutes", "invalid-rate", "missing-rate", "missing-older"]

    def setUp(self):
        self.catalog = Catalog(self.enterContext(tempfile.TemporaryDirectory()))
        fixtures = [
            ("missing-older", {}),
            ("whole-seconds", {"source_timecode": "00:00:10"}),
            ("half-at-24", {"source_timecode": "00:00:09:12", "source_timecode_fps": 24}),
            ("lower-frame-slower", {"source_timecode": "00:00:09:08", "source_timecode_fps": 24}),
            ("higher-frame-faster", {"source_timecode": "00:00:09:10", "source_timecode_fps": 60}),
            ("hour", {"source_timecode": "01:00:00"}),
            ("whole-with-frames", {"source_timecode": "00:00:10:00", "source_timecode_fps": 24}),
            ("half-at-60", {"source_timecode": "00:00:09:30", "source_timecode_fps": " 60 "}),
            ("missing-rate", {"source_timecode": "00:00:01:01"}),
            ("invalid-rate", {"source_timecode": "00:00:01:00", "source_timecode_fps": True}),
            ("invalid-minutes", {"source_timecode": "00:60:00"}),
            ("invalid-frame", {"source_timecode": "00:00:01:24", "source_timecode_fps": 24}),
            ("invalid-drop-frame", {"source_timecode": "00:00:05;00", "source_timecode_fps": 30}),
            ("missing-newer", {"source_timecode": None}),
            ("zero", {"source_timecode": "00:00:00"}),
            ("different-film", {"source_timecode": "00:00:01", "film": "Another Film"}),
            ("different-tag", {"source_timecode": "00:00:02", "tags": ["Interior"]}),
            ("different-collection", {"source_timecode": "00:00:03", "provenance_kind": "personal_import"}),
            ("archived", {"source_timecode": "00:00:04"}),
        ]
        rows = []
        for shot_id, metadata in fixtures:
            payload = {"id": shot_id, "title": "Harbor frame", "film": "Field Notes", "tags": ["Coastal"],
                       "shot_size": "", "provenance_kind": "shotdeck_reference", **metadata}
            rows.append((shot_id, json.dumps(payload)))
        with self.catalog._db() as db:
            db.executemany("INSERT INTO shots VALUES (?,NULL,NULL,?,'fixture.jpg')", rows)
        self.catalog.set_shot_lifecycle({"action": "archive", "ids": ["archived"]})

    @staticmethod
    def ids(result):
        return [shot["id"] for shot in result["shots"]]

    def test_browse_orders_fractional_time_before_paging_and_hydrates_only_the_page(self):
        for index in range(0, len(self.chronological_ids), 3):
            with (patch("director.catalog.visible_shot", wraps=visible_shot) as hydrate,
                  patch("director.catalog._source_timecode_seconds", wraps=_source_timecode_seconds) as time_key):
                result = self.catalog.search(dict(self.filters, page=index // 3 + 1))
            self.assertEqual(result["total"], len(self.chronological_ids))
            self.assertEqual(result["pages"], 5)
            self.assertEqual(self.ids(result), self.chronological_ids[index:index + 3])
            self.assertEqual(hydrate.call_count, 3)
            self.assertGreater(time_key.call_count, 0)
            self.assertTrue(all(isinstance(timecode, str) for (timecode, _), _ in time_key.call_args_list))

    def test_indexed_and_legacy_text_search_keep_the_same_order_across_pages(self):
        for index in range(0, len(self.chronological_ids), 3):
            params = dict(self.filters, q="harbor", page=index // 3 + 1)
            with patch("director.search_index.candidates", wraps=search_index.candidates) as candidates:
                searched = self.catalog.search(params)
            if self.catalog._search_index_enabled:
                candidates.assert_called_once()
            self.assertEqual(self.ids(searched), self.chronological_ids[index:index + 3])
            with patch.object(self.catalog, "_search_index_enabled", False):
                self.assertEqual(self.catalog.search(params), searched)

    def test_metadata_edits_and_selection_are_applied_to_the_sort(self):
        self.catalog.update_shot("missing-older", {"source_timecode": "00:00:01"})
        params = dict(self.filters, ids="missing-older,zero,whole-seconds", page_size=2)
        self.assertEqual(self.ids(self.catalog.search(params)), ["zero", "missing-older"])
        self.assertEqual(self.ids(self.catalog.search(dict(params, page=2))), ["whole-seconds"])
        self.catalog.update_shot("missing-older", {"source_timecode": ""})
        self.assertEqual(self.ids(self.catalog.search(params)), ["zero", "whole-seconds"])
        self.assertEqual(self.ids(self.catalog.search(dict(params, page=2))), ["missing-older"])
