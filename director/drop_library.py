"""Join public title notices to private stills only in a workspace response."""
from collections import defaultdict

from .shotdeck_notices import TuesdayDrops


MEDIA = {"movie": "Movie", "tv": "TV", "commercial": "Commercial", "music_video": "Music video"}


def local_matches(catalog, snapshot, *, previews=False):
    titles = [item for entry in snapshot["notices"] for item in entry.get("titles", ())]
    if not titles:
        return snapshot
    releases = catalog.shotdeck_releases({item["title"].casefold() for item in titles})
    candidates = defaultdict(set)
    dated = defaultdict(set)
    for item in titles:
        key = item["title"].casefold()
        identity = item.get("kind", "movie"), item["movie_id"]
        candidates[key].add(identity)
        dated[key, item.get("year", "")].add(identity)

    def annotate(item):
        if "preview" in item:
            item = {k: value for k, value in item.items() if k != "preview"}
            if previews:
                item["preview"] = True
        key = item["title"].casefold()
        editions = releases.get(key, {})
        year = item.get("year", "")
        # A yearless match must be unique on both sides. Never conflate a
        # remake, an adaptation, or an ambiguous unclassified group.
        if year and year in editions and len(dated[key, year]) == 1:
            match = editions[year]
        elif len(editions) == 1 and len(candidates[key]) == 1 and (not year or "" in editions):
            match = next(iter(editions.values()))
        else:
            return item
        kind = MEDIA.get(item.get("kind", "movie"))
        if not kind or match["types"] - {kind}:
            return item
        return {**item, "local": {k: match[k] for k in ("film", "year", "count", "cover")}}

    # Never add a cover ID, local filename or workspace count to the RSS cache.
    return {**snapshot, "notices": [
        {**entry, "titles": [annotate(item) for item in entry["titles"]]}
        if "titles" in entry else entry for entry in snapshot["notices"]
    ]}


def sync_once(catalog, due_only, tuesday_drops, index_search=False):
    """An optional announcement check is independent of image imports."""
    result = catalog.sync(due_only=due_only)
    if result["status"] == "already_running":
        return result
    if index_search:
        from .search_refresh import prepare_search
        result["search_index"] = prepare_search(catalog)
    if not tuesday_drops:
        return result
    feed = TuesdayDrops(catalog.data_dir, refresh_enabled=True)
    try:
        snapshot = feed.recent()
        releases = {(item.get("kind", "movie"), item["movie_id"])
                    for entry in snapshot["notices"] for item in entry.get("titles", ())}
        result["tuesday_drops"] = {"status": snapshot["status"], "titles": len(releases),
                                    "notices": len(snapshot["notices"])}
        return result
    finally:
        feed.close()
