"""Local, user-authored annotations for editions in the shot catalog."""
import ipaddress
import json
import re
from unicodedata import category
from urllib.parse import quote

from . import browse_index
from .catalog import (COLLECTION_PROVENANCE, UNCLASSIFIED_MEDIA, browse_projection, https_address,
                      media_type_metadata, search_scope)


class TitleDetailsError(ValueError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def text(value, label, limit, *, required=False, multiline=False):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    value = value.strip()
    if not value and required:
        raise ValueError(f"Enter {label.lower()}.")
    if len(value) > limit:
        raise ValueError(f"{label} can contain at most {limit} characters.")
    controls = "\r\n\t" if multiline else ""
    if any((ord(char) < 32 and char not in controls) or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError(f"{label} contains unsupported characters.")
    return value


def public_https_link(value):
    message = "Use a public HTTPS link without credentials."
    if not isinstance(value, str):
        raise ValueError(message)
    url = value.strip(" ")
    if len(url) > 2048:
        raise ValueError("Link URL can contain at most 2048 characters.")
    if not url or "\\" in url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or category(c) == "Cs" for c in url):
        raise ValueError(message)
    try:
        address = https_address(url)
    except ValueError:
        raise ValueError(message) from None
    if (address.username is not None or address.password is not None
            or any(category(c) == "Cf" for c in address.hostname)):
        raise ValueError(message)
    try:
        ip = ipaddress.ip_address(address.hostname)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_multicast or ip.is_reserved or "%" in address.hostname:
            raise ValueError(message)
        return url

    # Accept syntactically public DNS names without resolving or fetching them.
    try:
        labels = address.hostname.encode("idna").decode("ascii").lower().removesuffix(".").split(".")
    except UnicodeError:
        raise ValueError(message) from None
    reserved = {"arpa", "example", "internal", "invalid", "lan", "local", "localdomain", "localhost", "onion", "test"}
    valid_label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if (len(labels) < 2 or len(".".join(labels)) > 253 or labels[-1] in reserved
            or not re.fullmatch(r"(?:[a-z]{2,63}|xn--[a-z0-9-]+)", labels[-1])
            or any(not re.fullmatch(valid_label, label) for label in labels)):
        raise ValueError(message)
    return url


def links_for(payload):
    if not isinstance(payload, list) or len(payload) > 6:
        raise ValueError("Provide up to 6 links.")
    links = []
    for link in payload:
        if not isinstance(link, dict):
            raise ValueError("Each link needs a label and a public HTTPS URL.")
        links.append(dict(label=text(link.get("label"), "Link label", 100, required=True),
                          url=public_https_link(link.get("url"))))
    return links


def _title_notes(db, film):
    # Raw spellings keep note identities independent of the runtime's Unicode version.
    # The local notes table is separate from the potentially large shot catalog.
    film_fold = film.casefold()
    return {(name, year, media_type): (synopsis, links, revision)
            for name, year, media_type, synopsis, links, revision in db.execute("""
                SELECT film_key, year_key, media_type, synopsis, links, revision FROM title_details""")
            if name.casefold() == film_fold}


def _note_key(notes, key, *, writing=False):
    if key in notes:
        return key
    _, year, media_type = key
    year_fold = year.casefold()
    aliases = [stored for stored in notes if stored[2] == media_type and stored[1].casefold() == year_fold]
    if len(aliases) == 1:
        return aliases[0]
    if aliases and writing:
        raise TitleDetailsError("Multiple saved notes match this release. Use an exact saved title and year.", 409)
    return None


class TitleDetails:
    def __init__(self, catalog):
        self.catalog = catalog
        with self.catalog._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS title_details (
                film_key TEXT NOT NULL, year_key TEXT NOT NULL, media_type TEXT NOT NULL,
                synopsis TEXT NOT NULL, links TEXT NOT NULL, revision INTEGER NOT NULL,
                PRIMARY KEY (film_key, year_key, media_type)) WITHOUT ROWID""")

    @staticmethod
    def _scope(params):
        film = text(params.get("film"), "Film title", 300, required=True)
        collection = params.get("collection", "all")
        if collection == "all":
            return film, None
        if not isinstance(collection, str) or collection not in COLLECTION_PROVENANCE:
            raise ValueError("Choose an existing reference collection.")
        return film, COLLECTION_PROVENANCE[collection]

    @staticmethod
    def _editions(db, film, provenance, facets=None):
        editions = {}
        for raw_year, raw_type, shot, framing in browse_index.film_edition_rows(db, provenance, film.casefold(), facets):
            year = str(raw_year).strip() if type(raw_year) in (str, int) else ""
            media_type = media_type_metadata(raw_type) or UNCLASSIFIED_MEDIA
            key = year.casefold(), media_type
            entry = dict(year=year, media_type=media_type, cover="/media/" + quote(shot, safe=""))
            if framing:
                entry["cover_size"] = framing
            editions.setdefault(key, entry)
        return editions

    def list(self, params):
        film, provenance = self._scope(params)
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection)
            # Technical filters narrow the frames available for each edition.
            # Shared synopsis and watch links still belong to the release.
            fields = ("time_period", "camera", "lens", "aspect_ratio", "tag")
            _, facets, _, _ = search_scope({key: params.get(key) for key in fields})
            editions = self._editions(db, film, provenance, facets)
            notes = _title_notes(db, film) if editions else {}
            for edition in editions.values():
                key = _note_key(notes, (film, edition["year"], edition["media_type"]))
                synopsis, links, revision = notes.get(key, ("", "[]", 0))
                edition.update(synopsis=synopsis, links=json.loads(links), revision=revision)
            return {"editions": list(editions.values())}

    def save(self, params):
        film, provenance = self._scope(params)
        year = text(params.get("year"), "Release year", 300)
        requested_type = text(params.get("media_type"), "Media type", 30)
        media_type = (UNCLASSIFIED_MEDIA if requested_type.casefold() == UNCLASSIFIED_MEDIA.casefold()
                      else media_type_metadata(requested_type, strict=True) or UNCLASSIFIED_MEDIA)
        synopsis = text(params.get("synopsis"), "Synopsis", 2000, multiline=True)
        links = links_for(params.get("links"))
        revision = params.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("A title details revision is required.")
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection, write=True)
            edition = self._editions(db, film, provenance).get((year.casefold(), media_type))
            if edition is None:
                raise TitleDetailsError("This edition is not in the selected collection.", 404)
            notes = _title_notes(db, film)
            key = film, year, media_type
            key = _note_key(notes, key, writing=True) or key
            row = notes.get(key)
            if revision != (row[2] if row else 0):
                raise TitleDetailsError("These title details changed in another window. Reload before saving.", 409)
            db.execute("""INSERT INTO title_details VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (film_key, year_key, media_type) DO UPDATE
                SET synopsis=excluded.synopsis, links=excluded.links, revision=excluded.revision""",
                       (*key, synopsis, json.dumps(links, ensure_ascii=False), revision + 1))
            return dict(edition, synopsis=synopsis, links=links, revision=revision + 1)
