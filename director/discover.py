"""Summarize the active catalog for Discover's title and credits shelves."""

import json
import re
from collections import Counter, deque
from dataclasses import dataclass, field

from .catalog import COLLECTION_PROVENANCE, UNCLASSIFIED_MEDIA, visible_shot


CARD_FIELDS = ("id", "title", "shot_size", "thumbnail_url", "image_url", "film", "year")
CREDIT_SHELVES = {"directors": "director", "cinematographers": "cinematographer", "performers": "tag"}
CREDIT_SEPARATOR = re.compile(r";|,(?!\s*(?:Jr\.?|Sr\.?|II|III|IV|V|VI)(?=\s*(?:[,;]|$)))", re.IGNORECASE)
RELEASE_YEAR = re.compile(r"[0-9]{4}(?![0-9])")
MISSING_LABELS = {"-", "—", "?", "n/a", "unknown", "uncredited"}
# Leave query parameters for the Library's collection, page, sort and view state.
MAX_CREDIT_FACETS = 73


def facet_label(value):
    """Keep labels the Library can match after stripping its query values."""
    label = str(value) if type(value) in (str, int) else ""
    return label if label == label.strip() else ""


def present_label(value):
    label = value.strip()
    return label if label.casefold() not in MISSING_LABELS else ""


def release_year(year):
    match = RELEASE_YEAR.match(year)
    return int(match.group()) if match else 0


def credit_names(value):
    label = facet_label(value)
    # Commas and semicolons separate credit entries. Keep other punctuation in names.
    for name in CREDIT_SEPARATOR.split(label):
        if name := present_label(name):
            yield name, label


def performer_names(tags):
    for tag in tags:
        label = facet_label(tag)
        head, _, tail = label.partition(":")
        if head.casefold() == "performer" and (name := present_label(tail)):
            yield name, label


@dataclass
class References:
    count: int = 0
    cover: dict = field(default_factory=dict)
    priority: tuple = ()

    def add(self, card, priority):
        self.count += 1
        if priority > self.priority:
            self.cover = card
            self.priority = priority


@dataclass(eq=False)
class Credit:
    name: str
    facets: dict = field(default_factory=dict)
    films: set = field(default_factory=set)
    frames: list = field(default_factory=list)


def add_people(groups, labels, priority, film_key):
    people_in_shot = set()
    for name, label in labels:
        name_key, label_key = name.casefold(), label.casefold()
        person = groups.get(name_key)
        if person is None:
            person = groups[name_key] = Credit(name)
        if len(person.facets) < MAX_CREDIT_FACETS:
            person.facets.setdefault(label_key, label)
        if label_key in person.facets and name_key not in people_in_shot:
            people_in_shot.add(name_key)
            person.frames.append(priority)
            if film_key:
                person.films.add(film_key)


def separate_covers(people):
    """Assign a different eligible shot to each credit wherever possible."""
    people.sort(key=lambda person: (len(person.frames), person.name.casefold()))
    owners = {}
    covers = {}
    for person in people:
        person.frames.sort(reverse=True)
        assign_cover(person, owners, covers, framed_only=True)
    for person in people:
        if person not in covers:
            assign_cover(person, owners, covers)
    return {person: covers.get(person, person.frames[0][-1]) for person in people}


def assign_cover(person, owners, covers, *, framed_only=False):
    pending = deque([person])
    previous = {person: None}
    while pending:
        current = pending.popleft()
        for priority in current.frames:
            framed, _, _, frame = priority
            if framed_only and not framed:
                break
            owner = owners.get(frame)
            if owner is None:
                # Reassign the credits along this path to make room for the new credit.
                while previous[current] is not None:
                    owners[frame] = current
                    covers[current] = frame
                    current, frame = previous[current]
                owners[frame] = current
                covers[current] = frame
                return
            if owner not in previous:
                previous[owner] = current, frame
                pending.append(owner)


def list_people(people, facet, selected, cards):
    ranked = sorted(people.values(), key=lambda person: (-len(person.frames), person.name.casefold()))
    return [dict(name=person.name, count=len(person.frames), titles=len(person.films),
                 shot=cards[selected[person]], filters={facet: list(person.facets.values())}) for person in ranked]


def shot_card(shot):
    card = {key: shot.get(key, "") for key in CARD_FIELDS}
    card["film"] = facet_label(card["film"])
    card["year"] = present_label(facet_label(card["year"]))
    return card


def list_titles(editions, film_media_counts):
    ranked = sorted(editions.items(), key=lambda item: (-release_year(item[0][2]), item[0]))
    cards = []
    for (film_key, media_type, year_key), frames in ranked:
        card = frames.cover
        filters = {"film": [card["film"]], "media_type": [media_type]}
        count = frames.count
        if year_key:
            filters["year"] = [card["year"]]
        else:
            # A missing year has no facet. Match the full film/media group,
            # which includes its undated frames and any dated editions.
            count = film_media_counts[film_key, media_type]
        cards.append(dict(film=card["film"], year=card["year"], media_type=media_type,
                          count=count, shot=card, filters=filters))
    return cards


def discover(catalog, collection="all"):
    if not isinstance(collection, str) or (collection != "all" and collection not in COLLECTION_PROVENANCE):
        raise ValueError("Choose an existing reference collection.")
    where, args = catalog._collection_filter(collection)
    editions = {}
    film_media_counts = Counter()
    people = {shelf: {} for shelf in CREDIT_SHELVES}
    with catalog._db() as db:
        db.execute("BEGIN")
        for raw, order in db.execute("SELECT payload, library_order FROM active_catalog_shots" + where
                                     + " ORDER BY library_order DESC", args):
            shot = visible_shot(json.loads(raw))
            card = shot_card(shot)
            film_key, year_key = card["film"].casefold(), card["year"].casefold()
            media_type = shot["media_type"] or UNCLASSIFIED_MEDIA
            priority = bool(card["shot_size"]), bool(shot.get("composition")), release_year(year_key), order
            if film_key:
                film_media_counts[film_key, media_type] += 1
                key = film_key, media_type, year_key
                if key not in editions:
                    editions[key] = References()
                editions[key].add(card, priority)
            add_people(people["directors"], credit_names(shot.get("director")), priority, film_key)
            add_people(people["cinematographers"], credit_names(shot.get("cinematographer")), priority, film_key)
            add_people(people["performers"], performer_names(shot.get("tags") or ()), priority, film_key)
        selected = separate_covers([person for shelf in people.values() for person in shelf.values()])
        covers = db.execute("""SELECT shot.rowid, shot.payload FROM json_each(?) AS cover
            CROSS JOIN shots AS shot ON shot.rowid=cover.value""", (json.dumps(sorted(set(selected.values()))),))
        cards = {order: shot_card(visible_shot(json.loads(raw))) for order, raw in covers}
    return {"titles": list_titles(editions, film_media_counts),
            **{shelf: list_people(people[shelf], facet, selected, cards) for shelf, facet in CREDIT_SHELVES.items()}}
