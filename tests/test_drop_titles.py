import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from director.shotdeck_notices import CACHE_VERSION, REFRESH_TTL, TuesdayDrops, parse_feed
from director.shotdeck_titles import MAX_TITLES, parse_titles, valid_preview_url


NOW = 1_800_000_000
NOTICE_URL = "https://community.shotdeck.com/tuesday-drops/studio-stories/"
PREVIEW = "https://community.shotdeck.com/wp-content/uploads/2026/11/White-Christmas-768x415.jpeg"


def rss(content):
    return f'''<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
      <title>Studio stories</title><link>{NOTICE_URL}</link><pubDate>Tue, 01 Dec 2026 00:55:49 +0000</pubDate>
      <description><![CDATA[<a href="https://shotdeck.com/shots?movie=101~Ignored">Ignored</a>]]></description>
      <content:encoded><![CDATA[{content}]]></content:encoded></item></channel></rss>'''.encode()


class DropTitleTests(unittest.TestCase):
    def test_feed_deduplicates_new_and_legacy_routes_and_uses_caption_year(self):
        data = rss('''
          <a href="https://shotdeck.com/shots?movie=211~White+Christmas">White <em>Christmas</em></a>
          <a href="https://shotdeck.com/browse/stills?_gl=private#/movie/211%7EWhite+Christmas/sort/shot_time_asc">
            <img src="https://shotdeck.com/image.example" alt="Distractor"><span>Whitre Christmas (1954)</span>
          </a>
          <a href="https://shotdeck.com/shots?movie=212~Harvest+%25282025%2529&amp;utm_campaign=private">Harvest</a>
          <a href="https://shotdeck.com/shots?tv=211~Collection&amp;season=211-1~Season+1">Collection</a>
          <a href="https://shotdeck.com/browse/stills#/sort/shot_time_asc/tv/144~A+Show/season/1">A Show</a>
          <a href="https://shotdeck.com/browse/stills#/commercial/597~Travel+Together">
            <span class="parallax-gallery-title"><span>TRAVEL</span> COMMERCIAL</span>
            <span>Agency &amp; Client – “Travel Together” (2024)</span>
          </a>
          <a href="https://shotdeck.com/browse/stills#/music_video/610~2005">
            <span class="parallax-gallery-title">MUSIC VIDEO</span><span>Artist – “2005” (2025)</span>
          </a>''')
        notice, = parse_feed(data)
        self.assertEqual(notice["url"], NOTICE_URL)
        self.assertEqual(notice["titles"], [
            {"title": "White Christmas", "year": "1954", "movie_id": "211", "kind": "movie",
             "url": "https://shotdeck.com/shots?movie=211~White+Christmas"},
            {"title": "Harvest", "year": "2025", "movie_id": "212", "kind": "movie",
             "url": "https://shotdeck.com/shots?movie=212~Harvest+%282025%29"},
            {"title": "Collection", "year": "", "movie_id": "211", "kind": "tv",
             "url": "https://shotdeck.com/shots?tv=211~Collection"},
            {"title": "A Show", "year": "", "movie_id": "144", "kind": "tv",
             "url": "https://shotdeck.com/shots?tv=144~A+Show"},
            {"title": "Agency & Client – “Travel Together”", "year": "2024", "movie_id": "597",
             "kind": "commercial", "url": "https://shotdeck.com/browse/stills#/commercial/597~Travel+Together"},
            {"title": "Artist – “2005”", "year": "2025", "movie_id": "610", "kind": "music_video",
             "url": "https://shotdeck.com/browse/stills#/music_video/610~2005"},
        ])

    def test_ignores_external_links_raw_markup_and_ambiguous_ids(self):
        data = rss('''
          <a href="http://shotdeck.com/shots?movie=1~Wrong">Wrong</a>
          <a href="https://shotdeck.com.example/shots?movie=1~Wrong">Wrong</a>
          <a href="https://shotdeck.com@external.example/shots?movie=1~Wrong">Wrong</a>
          <a href="https://user@shotdeck.com/shots?movie=1~Wrong">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~Wrong&amp;movie=2~Other">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~Wrong&amp;tv=2~Other">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~Wrong%2C2%7EOther">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~Wrong%2526tv%253D2">Wrong</a>
          <a href="https://shotdeck.com/browse/stills#/movie/1~Wrong/tv/2~Other">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~Wrong" href="https://external.example/">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=1~%3Csvg%3E">Wrong</a>
          <a href="https://shotdeck.com/shots?director=Wrong">Wrong</a>
          <a href="https://shotdeck.com/shots?movie=4~First">First</a>
          <a href="https://shotdeck.com/shots?movie=4~Second">Second</a>
          <a href="https://shotdeck.com/shots?movie=5~Only+One">&lt;img&gt;Only One</a>
          <a href="https://shotdeck.com/shots?movie=6~Okay">Okay<script>bad()</script></a>''')
        self.assertEqual(parse_feed(data)[0]["titles"], [
            {"title": "Okay", "year": "", "movie_id": "6", "kind": "movie",
             "url": "https://shotdeck.com/shots?movie=6~Okay"}
        ])

    def test_bounds_title_count_and_tolerates_unusable_markup(self):
        html = "".join(f'<a href="https://shotdeck.com/shots?movie={i}~Title+{i}">Title {i}</a>'
                       for i in range(1, MAX_TITLES + 10))
        self.assertEqual(len(parse_titles(html)), MAX_TITLES)
        self.assertNotIn("titles", parse_feed(rss("<![broken declaration]>"))[0])

    def test_preview_uses_only_a_confirmed_title_anchors_unambiguous_public_image(self):
        alternate = PREVIEW.replace("768x415.jpeg", "1024x700.jpg")
        data = rss(f'''<img src="{alternate}">
          <a href="https://shotdeck.com/shots?movie=211~White+Christmas">White Christmas</a>
          <a href="https://shotdeck.com/shots?movie=211~White+Christmas">
            <img src="{PREVIEW}" srcset="{alternate} 1024w"><span>Whitre Christmas (1954)</span>
          </a>
          <a href="https://shotdeck.com/shots?movie=212~Harvest">
            <img src="{PREVIEW}"><img src="{alternate}">Harvest
          </a>
          <a href="https://shotdeck.com/shots?movie=213~Snow"><img src="{PREVIEW}?utm_source=private">Snow</a>''')
        first, second, third = parse_feed(data)[0]["titles"]
        self.assertEqual(first["preview"], PREVIEW)
        self.assertNotIn("preview", second)
        self.assertNotIn("preview", third)
        self.assertTrue(valid_preview_url(PREVIEW))
        for url in (PREVIEW + "?", PREVIEW + "#x", PREVIEW.replace("/11/", "/13/"),
                    PREVIEW.replace("/11/", "/11/../"), PREVIEW.replace("/11/", "/11/%2f"),
                    PREVIEW.replace(".jpeg", ".svg"), PREVIEW.replace("https://", "http://"),
                    PREVIEW.replace("shotdeck.com", "shotdeck.com.example.invalid")):
            with self.subTest(url=url):
                self.assertFalse(valid_preview_url(url))


class DropCacheTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "shotdeck-tuesday-drops.json"
        self.notice = {"title": "Studio stories", "date": "2026-12-01", "url": NOTICE_URL}
        self.rss = rss(f'<a href="https://shotdeck.com/shots?movie=211~White+Christmas"><img src="{PREVIEW}">'
                       'White Christmas (1954)</a>')
        self.etag = 'W/"fixture"'
        self.clock = self.enterContext(patch("director.shotdeck_notices.time", return_value=NOW))

    def write_cache(self, checked_at, notices, version=None):
        data = {"checked_at": checked_at, "notices": notices, "etag": self.etag}
        if version is not None:
            data["version"] = version
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_legacy_cache_keeps_notices_offline_and_retries_304_unconditionally_online(self):
        self.write_cache(NOW - 60, [self.notice])
        drops = TuesdayDrops(self.directory, refresh_enabled=False)
        self.assertEqual(drops.recent()["notices"], [self.notice])
        drops.refresh_enabled = True
        with patch("director.shotdeck_notices.fetch_feed", side_effect=[(None, self.etag), (self.rss, self.etag)]) as fetch:
            upgraded = drops.recent()
        self.assertEqual(fetch.call_args_list, [call(self.etag), call(None)])
        self.assertEqual(upgraded["notices"][0]["titles"][0]["year"], "1954")
        self.assertEqual(upgraded["notices"][0]["titles"][0]["preview"], PREVIEW)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["version"], CACHE_VERSION)
        self.assertEqual(TuesdayDrops(self.directory, refresh_enabled=False).recent()["notices"], upgraded["notices"])

    def test_cache_revalidates_nested_title_records(self):
        good, = parse_feed(self.rss)[0]["titles"]
        other = dict(good, movie_id="212", url=good["url"].replace("211", "212"), preview=PREVIEW + "?token=1")
        self.write_cache(NOW - 60, [dict(self.notice, titles=[
            good, other, dict(good, movie_id="212"), dict(good, url=good["url"] + "&_gl=private"),
            dict(good, title="<svg>"), dict(good, year="next week"),
            dict(good, url="https://shotdeck.com.example/shots?movie=211~White+Christmas"),
        ])], CACHE_VERSION)
        loaded = TuesdayDrops(self.directory, refresh_enabled=False).recent()["notices"]
        del other["preview"]
        self.assertEqual(loaded, [dict(self.notice, titles=[good, other])])

    def test_refresh_reads_newer_disk_cache_before_network_or_commit(self):
        self.write_cache(NOW - REFRESH_TTL - 1, [self.notice], CACHE_VERSION)
        drops = TuesdayDrops(self.directory, refresh_enabled=True)
        newer = parse_feed(self.rss)
        self.write_cache(NOW - 60, newer, CACHE_VERSION)
        with patch("director.shotdeck_notices.fetch_feed") as fetch:
            self.assertEqual(drops.recent()["notices"], newer)
            fetch.assert_not_called()

        self.clock.return_value = NOW + REFRESH_TTL
        newest = [dict(newer[0], title="Written by scheduled refresh")]

        def other_process(etag):
            self.assertEqual(etag, self.etag)
            self.clock.return_value += 1
            self.write_cache(self.clock.return_value, newest, CACHE_VERSION)
            return self.rss, self.etag

        with patch("director.shotdeck_notices.fetch_feed", side_effect=other_process):
            self.assertEqual(drops.recent()["notices"], newest)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["notices"], newest)


if __name__ == "__main__":
    unittest.main()
