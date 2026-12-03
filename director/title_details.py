"""Local, user-authored annotations for editions in the shot catalog."""
import ipaddress
import json
import re
from urllib.parse import quote

from . import browse_index
from .catalog import COLLECTION_PROVENANCE, UNCLASSIFIED_MEDIA, browse_projection, https_address, media_type_metadata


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
    if not url or "\\" in url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError(message)
    try:
        address = https_address(url)
    except ValueError:
        raise ValueError(message) from None
    if address.username is not None or address.password is not None:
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
        film_key = text(params.get("film"), "Film title", 300, required=True).casefold()
        collection = params.get("collection", "all")
        if collection == "all":
            return film_key, None
        if not isinstance(collection, str) or collection not in COLLECTION_PROVENANCE:
            raise ValueError("Choose an existing reference collection.")
        return film_key, COLLECTION_PROVENANCE[collection]

    @staticmethod
    def _editions(db, film_key, provenance):
        editions = {}
        for raw_year, raw_type, shot in browse_index.film_edition_rows(db, provenance, film_key):
            year = str(raw_year).strip() if type(raw_year) in (str, int) else ""
            media_type = media_type_metadata(raw_type) or UNCLASSIFIED_MEDIA
            key = year.casefold(), media_type
            editions.setdefault(key, dict(year=year, media_type=media_type, cover="/media/" + quote(shot, safe="")))
        return editions

    def list(self, params):
        film_key, provenance = self._scope(params)
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection)
            editions = self._editions(db, film_key, provenance)
            for edition in editions.values():
                edition.update(synopsis="", links=[], revision=0)
            for year, media_type, synopsis, links, revision in db.execute("""
                SELECT year_key, media_type, synopsis, links, revision
                FROM title_details WHERE film_key=?""", (film_key,)):
                if (year, media_type) in editions:
                    editions[year, media_type].update(synopsis=synopsis, links=json.loads(links), revision=revision)
            return {"editions": list(editions.values())}

    def save(self, params):
        film_key, provenance = self._scope(params)
        year = text(params.get("year"), "Release year", 300).casefold()
        requested_type = text(params.get("media_type"), "Media type", 30)
        media_type = (UNCLASSIFIED_MEDIA if requested_type.casefold() == UNCLASSIFIED_MEDIA.casefold()
                      else media_type_metadata(requested_type, strict=True) or UNCLASSIFIED_MEDIA)
        synopsis = text(params.get("synopsis"), "Synopsis", 2000, multiline=True)
        links = links_for(params.get("links"))
        revision = params.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("A title details revision is required.")
        key = film_key, year, media_type
        with self.catalog._db() as db:
            browse_index.snapshot(db, browse_projection, write=True)
            edition = self._editions(db, film_key, provenance).get((year, media_type))
            if edition is None:
                raise TitleDetailsError("This edition is not in the selected collection.", 404)
            row = db.execute("""
                SELECT revision FROM title_details WHERE film_key=? AND year_key=? AND media_type=?""", key).fetchone()
            if revision != (row[0] if row else 0):
                raise TitleDetailsError("These title details changed in another window. Reload before saving.", 409)
            db.execute("""INSERT INTO title_details VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (film_key, year_key, media_type) DO UPDATE
                SET synopsis=excluded.synopsis, links=excluded.links, revision=excluded.revision""",
                       (*key, synopsis, json.dumps(links, ensure_ascii=False), revision + 1))
            return dict(edition, synopsis=synopsis, links=links, revision=revision + 1)
