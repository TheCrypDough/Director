"""Select individual ShotDeck titles from the public RSS article markup."""
from difflib import SequenceMatcher
from html import unescape
from html.parser import HTMLParser
import re
from unicodedata import normalize
from urllib.parse import parse_qsl, quote_plus, unquote, unquote_plus, urlsplit

HOST = "shotdeck.com"
KINDS = {"movie", "tv", "commercial", "music_video"}
MODERN_KINDS = {"movie", "tv"}
MAX_TITLES = 100
MAX_TEXT_BYTES = 256
MAX_URL = 4096
MOVIE_ID = re.compile(r"[1-9][0-9]{0,11}")
YEAR = re.compile(r"(?:18|19|20|21)[0-9]{2}")
TITLE_YEAR = re.compile(rf"(.+?)\s*\(({YEAR.pattern})\)")
ESCAPE = re.compile(r"%[0-9a-fA-F]{2}")
TRACKING = re.compile(r"utm_[a-z_]+|_gl|_ga|gclid|fbclid")
SORT = re.compile(r"[a-z_]{1,60}")
EMBEDDED_FILTER = re.compile(r"[&?;](?:movie|tv|commercial|music_video|utm_[a-z_]+|_gl|_ga|gclid|fbclid)=")
PREVIEW_URL = re.compile(r"https://community\.shotdeck\.com/wp-content/uploads/"
                         r"[0-9]{4}/(?:0[1-9]|1[0-2])/[A-Za-z0-9][A-Za-z0-9_.-]{0,220}\.(?i:jpe?g|png)")
BLOCKS = {"script", "style", "template"}


def clean_text(value):
    if not isinstance(value, str):
        return ""
    value = normalize("NFC", " ".join(value.split()))
    if (not value or not value.isprintable() or "<" in value or ">" in value
            or len(value.encode("utf-8")) > MAX_TEXT_BYTES):
        return ""
    return value


def split_year(value):
    match = TITLE_YEAR.fullmatch(value)
    return (match[1], match[2]) if match else (value, "")


def text_key(value):
    return "".join(ch for ch in normalize("NFKD", value.casefold()) if ch.isalnum())


def canonical_url(kind, movie_id, slug):
    value = quote_plus(f"{movie_id}~{slug}")
    if kind in MODERN_KINDS:
        return f"https://{HOST}/shots?{kind}={value}"
    return f"https://{HOST}/browse/stills#/{kind}/{value}"


def valid_preview_url(value):
    return isinstance(value, str) and PREVIEW_URL.fullmatch(value) is not None and ".." not in value


def title_target(href):
    if not href or len(href) > MAX_URL or not href.isprintable():
        return None
    try:
        url = urlsplit(href)
        if url.scheme != "https" or url.netloc.lower() != HOST:
            return None
        query = [(key, value) for key, value in parse_qsl(url.query, keep_blank_values=True,
                                                        errors="strict", max_num_fields=24)
                 if not TRACKING.fullmatch(key)]
        if url.path == "/shots" and not url.fragment:
            pairs = query
            allowed_kinds = MODERN_KINDS
        elif url.path == "/browse/stills" and not query and url.fragment.startswith("/"):
            parts = url.fragment[1:].split("/")
            if len(parts) % 2 or len(parts) > 6:
                return None
            pairs = [(key, unquote_plus(value, errors="strict")) for key, value in zip(parts[::2], parts[1::2])]
            allowed_kinds = KINDS
        else:
            return None
        fields = dict(pairs)
        kinds = fields.keys() & allowed_kinds
        if len(kinds) != 1 or len(fields) != len(pairs):
            return None
        kind = kinds.pop()
        value = fields.pop(kind)
        sort, season = fields.pop("sort", None), fields.pop("season", None)
        if fields or (sort is not None and not SORT.fullmatch(sort)):
            return None
        # WordPress posts contain several layers of percent encoding in title labels.
        for _ in range(4):
            if not ESCAPE.search(value):
                break
            value = unquote(value, errors="strict")
    except (UnicodeError, ValueError):
        return None
    movie_id, separator, slug = value.partition("~")
    slug = clean_text(unescape(slug))
    if (not separator or not MOVIE_ID.fullmatch(movie_id) or not slug or "~" in slug
            or ESCAPE.search(slug) or EMBEDDED_FILTER.search(slug) or not text_key(split_year(slug)[0])):
        return None
    if season is not None and (kind != "tv" or not re.fullmatch(
            rf"[0-9]{{1,3}}|{movie_id}-[0-9]{{1,3}}~Season [0-9]{{1,3}}", season)):
        return None
    return kind, movie_id, slug


class TitleAnchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.target = None
        self.hidden = None
        self.hidden_depth = 0
        self.text = []
        self.previews = set()
        self.titles = {}

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            if tag == self.hidden:
                self.hidden_depth += 1
            return
        if tag == "a":
            self.target = None
            self.text = []
            self.previews = set()
            hrefs = [value for attr, value in attrs if attr == "href"]
            if len(hrefs) == 1:
                self.target = title_target(hrefs[0])
        elif tag in BLOCKS or (tag == "span" and "parallax-gallery-title" in
                              (dict(attrs).get("class") or "").split()):
            self.hidden = tag
            self.hidden_depth = 1
        elif tag == "br" and self.target:
            self.text.append(" ")
        elif tag == "img" and self.target:
            sources = [value for attr, value in attrs if attr == "src"]
            if len(sources) == 1 and valid_preview_url(sources[0]):
                self.previews.add(sources[0])

    def handle_startendtag(self, tag, attrs):
        if not self.hidden:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.target and not self.hidden:
            self.text.append(data)

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden == tag:
                self.hidden_depth -= 1
                if self.hidden_depth == 0:
                    self.hidden = None
            return
        if tag == "a" and self.target:
            kind, movie_id, slug = self.target
            title = clean_text("".join(self.text))
            if title:
                preview = next(iter(self.previews)) if len(self.previews) == 1 else None
                self.titles.setdefault((kind, movie_id), []).append((title, slug, preview))
            self.target = None


def select_title(kind, movie_id, labels):
    keys = {text_key(split_year(slug)[0]) for _, slug, _ in labels}
    if len(keys) != 1:
        return None
    key = keys.pop()
    candidates = []
    years = set()
    slug_years = set()
    for label, slug, preview in labels:
        slug_title, slug_year = split_year(slug)
        title, year = split_year(label)
        if title.endswith(",") and not slug_title.endswith(","):
            title = title[:-1].rstrip()
        label_key = text_key(title)
        if label_key == key:
            score = 3
        elif YEAR.fullmatch(title) and not year:
            title, year, score = slug_title, title, 1
        elif label_key and (label_key in key or key in label_key):
            # Legacy promos often use a subtitle, an edition label, or an artist credit.
            title, score = (title, 3) if kind not in MODERN_KINDS else (slug_title, 1)
        elif SequenceMatcher(None, label_key, key, autojunk=False).ratio() >= 0.88:
            # A typo in the gallery caption can still supply a year for the same title.
            title, score = slug_title, 2
        else:
            continue
        if year:
            years.add(year)
        if slug_year:
            slug_years.add(slug_year)
        candidates.append((score, title, slug, preview))
    if not candidates:
        return None
    _, title, slug, _ = max(candidates, key=lambda candidate: (
        candidate[0], sum(ch.isalpha() and not ch.isascii() for ch in candidate[1])))
    release = years or slug_years
    result = {"kind": kind, "movie_id": movie_id, "title": title,
              "year": next(iter(release)) if len(release) == 1 else "", "url": canonical_url(kind, movie_id, slug)}
    previews = {preview for _, _, _, preview in candidates if preview}
    if len(previews) == 1:
        result["preview"] = previews.pop()
    return result


def parse_titles(source):
    parser = TitleAnchors()
    parser.feed(source)
    parser.close()
    titles = []
    for (kind, movie_id), labels in parser.titles.items():
        title = select_title(kind, movie_id, labels)
        if title:
            titles.append(title)
        if len(titles) == MAX_TITLES:
            break
    return titles


def validate_cached_title(value):
    if not isinstance(value, dict):
        return None
    title, year, url = value.get("title"), value.get("year"), value.get("url")
    kind = value.get("kind", "movie")
    if (not isinstance(url, str) or not isinstance(year, str) or (year and not YEAR.fullmatch(year))
            or not clean_text(title) or title != clean_text(title)):
        return None
    target = title_target(url)
    if not target or target[:2] != (kind, value.get("movie_id")) or url != canonical_url(*target):
        return None
    entry = {"kind": kind, "movie_id": target[1], "title": title, "year": year, "url": url}
    if valid_preview_url(value.get("preview")):
        entry["preview"] = value["preview"]
    return entry
