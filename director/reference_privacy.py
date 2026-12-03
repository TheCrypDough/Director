"""Recognize private ShotDeck stills and motion posters from catalog provenance."""

import re
from urllib.parse import parse_qs, urlsplit


SHOTDECK_SOURCES = {
    "shotdeck",
    "shotdeck official motion export",
    "shotdeck official motion export + private comparison edit",
}
SHOTDECK_HOSTS = {"shotdeck.com", "www.shotdeck.com"}
PRIVATE_SHOTDECK_FIELD = "private_shotdeck_reference"


def _has_shotdeck_source(provenance):
    source_name = provenance.get("source_name")
    if isinstance(source_name, str) and source_name.strip().casefold() in SHOTDECK_SOURCES:
        return True
    source_url = provenance.get("source_url")
    if not isinstance(source_url, str):
        return False
    try:
        parsed = urlsplit(source_url.strip())
    except ValueError:
        return False
    return parsed.scheme in {"https", "http"} and parsed.hostname in SHOTDECK_HOSTS


def retained_shotdeck_source(shot):
    # Motion posters were stored as personal imports with editable source fields.
    # The original credit survives edits in the catalog's provenance records.
    for field in ("original_provenance", "prior_provenance"):
        provenance = shot.get(field)
        if isinstance(provenance, dict) and _has_shotdeck_source(provenance):
            return provenance
    return None


def is_private_shotdeck_reference(shot):
    return (shot.get("provenance_kind") == "shotdeck_reference"
            or shot.get(PRIVATE_SHOTDECK_FIELD) is True
            or _has_shotdeck_source(shot)
            or retained_shotdeck_source(shot) is not None)


def exact_motion_source_id(shot):
    """Read the exact shot link saved with a private motion import."""
    provenance = retained_shotdeck_source(shot)
    if not provenance:
        return None
    source = provenance.get("source_url")
    if not isinstance(source, str):
        return None
    try:
        parsed = urlsplit(source.strip())
        if parsed.scheme != "https" or parsed.netloc not in SHOTDECK_HOSTS or parsed.path != "/shots":
            return None
        ids = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=32).get("shotId", [])
    except ValueError:
        return None
    return ids[0] if len(ids) == 1 and re.fullmatch(r"[A-Za-z0-9]{8,32}", ids[0]) else None
