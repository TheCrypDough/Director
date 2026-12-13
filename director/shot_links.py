"""Workspace bookmarks for exact ShotDeck URLs and their local original stills."""
import json
from pathlib import PureWindowsPath
import stat

from .catalog import visible_shot
from .shotdeck import SOURCE_SHOT, is_link


MAX_LINKS = 200
MAX_BODY = 128 * 1024
VIEWS = {"all": "1", "ready": "status = 'ready'", "waiting": "status <> 'ready'"}


def initialize(catalog):
    with catalog._db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS shotdeck_links (
            sequence INTEGER PRIMARY KEY, shotdeck_id TEXT NOT NULL UNIQUE, source_url TEXT NOT NULL)""")


def _validate_links(params):
    links = params.get("links")
    if params.keys() != {"links"} or not isinstance(links, list) or not 1 <= len(links) <= MAX_LINKS:
        raise ValueError(f"Provide a list of 1 to {MAX_LINKS} exact ShotDeck shot URLs.")
    validated = {}
    for index, url in enumerate(links, 1):
        match = SOURCE_SHOT.fullmatch(url) if isinstance(url, str) else None
        if not match:
            raise ValueError(f"Link {index} must be an exact ShotDeck shot URL.")
        validated[match[1]] = url
    return validated


def save(catalog, params):
    links = _validate_links(params)
    with catalog._db() as db:
        added = db.executemany("""INSERT INTO shotdeck_links (shotdeck_id, source_url) VALUES (?, ?)
            ON CONFLICT(shotdeck_id) DO NOTHING""", reversed(links.items())).rowcount
    return {"added": added}


def remove(catalog, params):
    links = _validate_links(params)
    with catalog._db() as db:
        removed = db.executemany("DELETE FROM shotdeck_links WHERE shotdeck_id=?", ((code,) for code in links)).rowcount
    return {"removed": removed}


def _query_integer(params, name, default, minimum, maximum):
    value = params.get(name, str(default))
    if (not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 19
            or not minimum <= int(value) <= maximum):
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}.")
    return int(value)


def page(catalog, desk_db, params):
    if params.keys() - {"view", "offset", "limit"}:
        raise ValueError("Use view, offset or limit to filter saved ShotDeck links.")
    view = params.get("view", "all")
    if view not in VIEWS:
        raise ValueError("Choose all, ready or waiting links.")
    offset = _query_integer(params, "offset", 0, 0, 2**63 - 1)
    limit = _query_integer(params, "limit", 50, 1, 100)

    try:
        media_folder = catalog.media_dir.lstat()
        local_media = stat.S_ISDIR(media_folder.st_mode) and not is_link(media_folder)
    except OSError:
        local_media = False

    def available_image(media):
        if not local_media or ":" in media or PureWindowsPath(media).name != media:
            return False
        try:
            info = (catalog.media_dir / media).lstat()
        except OSError:
            return False
        return stat.S_ISREG(info.st_mode) and not is_link(info) and info.st_size > 0

    # The unary + keeps SQLite from imposing TEXT affinity on the JSON expression,
    # allowing lookup through the existing partial ShotDeck ID index.
    # Counts and the page share one database snapshot.
    with catalog._db() as db:
        db.execute("ATTACH DATABASE ? AS desk", (str(desk_db),))
        db.create_function("available_saved_link_image", 1, available_image)
        rows = db.execute(f"""WITH candidates AS (
                SELECT link.sequence, link.shotdeck_id, link.source_url,
                    count(shot.id) AS match_count, min(shot.id) AS matched_id, min(shot.media) AS media
                FROM shotdeck_links AS link
                LEFT JOIN active_catalog_shots AS shot
                    ON json_extract(shot.payload, '$.shotdeck_id') = +link.shotdeck_id
                    AND json_extract(shot.payload, '$.provenance_kind')='shotdeck_reference'
                    AND json_extract(shot.payload, '$.shotdeck_id') IS NOT NULL
                    AND json_extract(shot.payload, '$.original_sha256')=shot.digest
                    AND json_extract(shot.payload, '$.source_url')=link.source_url
                    AND (lower(substr(shot.media,-4)) IN ('.jpg', '.png') OR lower(substr(shot.media,-5))='.jpeg')
                    AND NOT EXISTS (SELECT 1 FROM desk.clips AS clip WHERE clip.shot=shot.id)
                GROUP BY link.sequence
            ), matches AS MATERIALIZED (
                SELECT sequence, shotdeck_id, source_url, matched_id, CASE
                    WHEN match_count>1 THEN 'ambiguous'
                    WHEN match_count=1 AND available_saved_link_image(media) THEN 'ready'
                    ELSE 'waiting' END AS status
                FROM candidates
            ), totals AS (
                SELECT count(*) AS total, count(*) FILTER (WHERE status='ready') AS ready,
                    count(*) FILTER (WHERE status='waiting') AS waiting,
                    count(*) FILTER (WHERE status='ambiguous') AS ambiguous
                FROM matches
            ), selected AS (
                SELECT sequence, shotdeck_id, source_url, status, matched_id
                FROM matches WHERE {VIEWS[view]} ORDER BY sequence DESC LIMIT ? OFFSET ?
            )
            SELECT total, ready, waiting, ambiguous,
                selected.shotdeck_id, selected.source_url, selected.status, shot.payload
            FROM totals LEFT JOIN selected ON 1
            LEFT JOIN shots AS shot ON selected.status='ready' AND shot.id=selected.matched_id
            ORDER BY selected.sequence DESC""", (limit, offset)).fetchall()
    total, ready, waiting, ambiguous = rows[0][:4]
    items = [{"source_url": url, "shotdeck_id": code, "status": status,
              "shot": visible_shot(json.loads(payload)) if payload is not None else None}
             for _, _, _, _, code, url, status, payload in rows if code is not None]
    filtered_total = {"all": total, "ready": ready, "waiting": waiting + ambiguous}[view]
    next_offset = offset + len(items)
    return dict(total=total, ready=ready, waiting=waiting, ambiguous=ambiguous, items=items,
                next=next_offset if next_offset < filtered_total else None)
