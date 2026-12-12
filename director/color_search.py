"""Compare a chosen sRGB color to palettes sampled from local catalog images."""
import json
import math
import os
import re
import stat
import threading
from functools import cache, partial

from .catalog import COLLECTION_PROVENANCE, FACET_FIELDS, MAX_IMAGE
from .shotdeck import file_signature, is_link
from .studio import ffmpeg_path
from .visual_search import DecodeTimeout, VisualSearchError, _decode_still, _representative_colors


PAGE_SIZE = 32
PALETTE_VERSION = 2
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
MEDIA_NAME = re.compile(r"shot-[0-9a-f]{20}\.(?:png|jpg|webp)")
TEXT_FILTERS = {"collection", "q", "ids", "motion", "sort", "seed"}


def _oklab(color):
    def linear(channel):
        value = channel / 255
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4

    red, green, blue = (linear(int(color[offset:offset + 2], 16)) for offset in (1, 3, 5))
    light = (.4122214708 * red + .5363325363 * green + .0514459929 * blue) ** (1 / 3)
    medium = (.2119034982 * red + .6806995451 * green + .1073969566 * blue) ** (1 / 3)
    short = (.0883024619 * red + .2817188376 * green + .6299787005 * blue) ** (1 / 3)
    return (.2104542553 * light + .7936177850 * medium - .0040720468 * short,
            1.9779984951 * light - 2.4285922050 * medium + .4505937099 * short,
            .0259040371 * light + .7827717662 * medium - .8086757660 * short)


def _filters(value):
    if not isinstance(value, dict) or value.keys() - TEXT_FILTERS - FACET_FIELDS.keys():
        raise ValueError("Choose valid shot library filters.")
    for field, selected in value.items():
        if isinstance(selected, str):
            continue
        if field not in FACET_FIELDS or not isinstance(selected, list) or not all(
                isinstance(choice, str) for choice in selected):
            raise ValueError("Choose valid shot library filter values.")
    collection = value.get("collection", "")
    if collection not in ("", "all") and collection not in COLLECTION_PROVENANCE:
        raise ValueError("Choose a shot collection.")
    if value.get("motion", "") not in ("", "clip", "matched"):
        raise ValueError("Choose local clips or stills with a matching clip.")
    return dict(value, sort="newest")


class ColorSearch:
    def __init__(self, catalog, motion_availability):
        self.catalog = catalog
        self.motion_availability = motion_availability
        self.lock = threading.Lock()
        with catalog._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS color_search_palettes (
                id TEXT PRIMARY KEY, version INTEGER NOT NULL, media TEXT NOT NULL,
                identity TEXT NOT NULL, colors TEXT NOT NULL)""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS color_search_palette_delete AFTER DELETE ON shots
                BEGIN DELETE FROM color_search_palettes WHERE id=OLD.id; END""")

    def search(self, params):
        color = params.get("color")
        if params.keys() - {"color", "filters", "page"} or not isinstance(color, str) or not HEX_COLOR.fullmatch(color):
            raise ValueError("Choose a color in #RRGGBB format.")
        page = params.get("page", 1)
        if type(page) is not int or page < 1:
            raise ValueError("Choose a positive whole-number page.")
        filters = _filters(params.get("filters", {}))
        motion = filters.get("motion")
        availability = partial(self.motion_availability, motion) if motion else None
        if not self.lock.acquire(blocking=False):
            raise VisualSearchError("A color search is already running. Try again in a moment.", 409)
        try:
            candidates = self.catalog.search(dict(filters, page=page, page_size=PAGE_SIZE),
                                             motion_availability=availability)
            shots = candidates["shots"]
            matches = self._match(shots, _oklab(color)) if shots else []
            return dict(shots=matches, total=candidates["total"], skipped=len(shots) - len(matches),
                        page=page, pages=candidates["pages"])
        finally:
            self.lock.release()

    def _match(self, shots, target):
        ids = json.dumps([shot["id"] for shot in shots])
        with self.catalog._db() as db:
            rows = db.execute("""SELECT s.id, s.media, s.digest, p.identity, p.colors
                FROM json_each(?) AS wanted CROSS JOIN active_catalog_shots AS s ON s.id=wanted.value
                LEFT JOIN color_search_palettes AS p ON p.id=s.id AND p.media=s.media AND p.version=?""",
                              (ids, PALETTE_VERSION)).fetchall()

        resolve_binary = cache(ffmpeg_path)
        updates, matches = [], {}
        for row in rows:
            colors = self._palette(resolve_binary, row, updates)
            if colors:
                distance, color = min((math.dist(target, _oklab(color)), color) for color in colors)
                matches[row[0]] = dict(matched_color=color, color_distance=round(distance * 100, 3))

        # Decoder work is complete before writes or the final visibility check.
        with self.catalog._db() as db:
            if updates:
                db.executemany("""INSERT INTO color_search_palettes (id, version, media, identity, colors)
                    SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM shots WHERE id=? AND media=? AND digest IS ?)
                    ON CONFLICT(id) DO UPDATE SET version=excluded.version, media=excluded.media,
                        identity=excluded.identity, colors=excluded.colors""", updates)
            active = {sid for sid, in db.execute("""SELECT s.id FROM json_each(?) AS wanted
                CROSS JOIN active_catalog_shots AS s ON s.id=wanted.value""", (ids,))}
        active.intersection_update(matches)
        return [dict(shot, **matches[shot["id"]]) for shot in shots if shot["id"] in active]

    def _palette(self, resolve_binary, row, updates):
        sid, media, digest, cached_identity, cached = row
        try:
            if media.startswith("seed:"):
                path, data = self.catalog._legacy_seed(media[5:], digest, regular_only=True)
                if path is None:
                    return None
            elif MEDIA_NAME.fullmatch(media):
                path, data = self.catalog.media_dir / media, None
            else:
                return None
            info = path.lstat()
            if is_link(info) or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_IMAGE:
                return None
            identity = file_signature(info)
            if identity == cached_identity:
                return json.loads(cached)
            if data is None:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                flags |= getattr(os, "O_NONBLOCK", 0)
                with os.fdopen(os.open(path, flags), "rb") as source:
                    opened = os.fstat(source.fileno())
                    # Windows can report different creation times for the path and the handle.
                    if (not stat.S_ISREG(opened.st_mode) or file_signature(opened).rsplit(":", 1)[0]
                            != identity.rsplit(":", 1)[0]):
                        return None
                    data = source.read(MAX_IMAGE + 1)
        except OSError:
            return None

        binary = resolve_binary()
        if not binary:
            raise VisualSearchError("Color search needs local FFmpeg. Install FFmpeg and reopen Director.", 503)
        try:
            colors = _representative_colors(_decode_still(binary, data, "rgba", 4))
        except VisualSearchError:
            raise
        except DecodeTimeout:
            return None
        except ValueError:
            colors = []
        try:
            if file_signature(path.lstat()) != identity:
                return None
        except OSError:
            return None
        updates.append((sid, PALETTE_VERSION, media, identity, json.dumps(colors), sid, media, digest))
        return colors
