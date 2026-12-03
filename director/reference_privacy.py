"""Recognize private ShotDeck stills and motion posters from catalog provenance."""

from urllib.parse import urlsplit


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
