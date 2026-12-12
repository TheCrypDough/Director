"""Offline search over the words and craft annotations supplied with a still."""
import re
from dataclasses import dataclass

from .camera_fields import CAMERA_FIELDS
from .framing import CODES, SIZES


def words(value):
    value = re.sub(r"\b(\d+)mm\b", r"\1 mm", value.casefold())
    tokens = re.findall(r"\d+\.\d+(?=\s+mm\b)|[^\W_]+", value)
    return tuple(singular(token) for token in tokens)


def annotation_words(shot, field):
    value = shot.get(field, "")
    return (words(item) for item in (value if isinstance(value, list) else (value,)) if item)


def singular(token):
    if token in ("lens", "lenses"):
        return "lens"
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us")):
        return token[:-1]
    return token


STOP = set(words("a an the and of with in on at to for from by is are some looking find me show "
                 "please shots stills scenes cinematic films frames images where that"))
RELATED_WORDS = ({"city", "urban"}, {"gray", "grey"}, {"dialogue", "dialog", "talking", "conversation"},
                 {"lit", "light", "lighting", "illuminated"},
                 {"silhouette", "silhouetted"}, {"dark", "shadow", "shadowy"})


@dataclass(frozen=True)
class Concept:
    fields: tuple
    labels: tuple
    tag_labels: tuple | None = None


LENS_FIELDS = ("lens", "lens_size")
WIDE_LENS = Concept(LENS_FIELDS, ("wide", "wide angle"))
WIDE_LENS_PHRASES = ("wide lens", "wide angle lens")
NON_WIDE_LENS = ("telephoto", "normal", "standard lens")


PEOPLE_PHRASES = {
    "0": ("no people", "zero people", "0 people"),
    "1": ("one person", "1 person"),
    "2": ("two people", "2 people", "two people in the frame", "two people in frame",
          "two people framed together"),
    "3": ("three people", "3 people"),
    "4": ("four people", "4 people"),
    "5": ("five people", "5 people"),
    "6+": ("six or more people", "6 or more people"),
}
PEOPLE_BY_PHRASE = {phrase: count for count, phrases in PEOPLE_PHRASES.items() for phrase in phrases}


def craft_phrases():
    phrases = {}

    def register(fields, labels, aliases=""):
        names = labels.split("|")
        concept = Concept(tuple(fields.split()), tuple(" ".join(words(label)) for label in names))
        for phrase in names + (aliases.split("|") if aliases else []):
            phrases[words(phrase)] = concept

    # Use the same framing vocabulary as import, including compound sizes and codes.
    for label in dict.fromkeys(SIZES.values()):
        synonyms = [alias for alias, size in SIZES.items() if size == label]
        synonyms.extend(code for code, size in CODES.items() if size == label)
        fields = "shot_size"
        if label in {"Two-shot", "Three-shot", "Over-the-shoulder shot", "Point-of-view shot"}:
            fields = "shot_size shot_type composition"
        elif label in {"Insert shot", "Establishing shot"}:
            fields = "shot_size shot_type"
        register(fields, "|".join(dict.fromkeys([label, *synonyms])))

    for count, names in PEOPLE_PHRASES.items():
        # Keep the previous two-shot interpretation for uncounted references.
        if count == "2":
            register("shot_size shot_type composition", "two shot", "|".join(names))
        elif count == "3":
            register("shot_size shot_type composition", "three shot", "|".join(names))
        else:
            register("people_count", "|".join(names))
    register("shot_size shot_type composition", "over the shoulder|over the shoulder shot|ots", "over someone's shoulder|over one shoulder")
    register("shot_size shot_type composition camera_angle", "point of view|point of view shot|pov", "through their eyes|through the character's eyes")
    register("camera_angle", "low angle", "looking up at|from below|shot from below|camera looks up at")
    register("camera_angle", "high angle|overhead|top down", "looking down on|looking down at|shot from above|from above")
    register("camera_angle", "overhead|top down|bird's eye|birds eye", "directly overhead|directly above|straight down|looking straight down")
    register("camera_angle", "dutch angle|dutch tilt|canted angle", "tilted horizon")
    register("camera_angle", "eye level", "at eye height")
    for phrase in ("wide angle", *WIDE_LENS_PHRASES):
        phrases[words(phrase)] = WIDE_LENS
    register("composition", "negative space", "empty space around the subject|lots of empty space|room around the subject")
    register("composition", "symmetrical|symmetric|symmetry", "balanced symmetrically")
    register("composition", "centered|centred|central", "subject in the middle|subject in the center")
    register("composition", "frame within a frame|frame within frame", "framed within a frame")
    register("composition lens", "shallow focus|shallow depth of field", "blurred background|blurry background")
    register("colors", "black and white|black & white|grayscale|greyscale", "black and white photography")
    register("lighting lighting_type", "backlight|backlit|backlighting|back light", "lit from behind|light from behind")
    register("lighting lighting_type", "sidelight|side light|sidelit|side lighting", "lit from the side|light from the side")
    register("lighting lighting_type", "window light|window lighting", "lit by a window|lit by window light")
    register("movement", "static|locked off|fixed camera", "camera stays still|camera doesn't move")
    register("movement", "handheld|hand held", "handheld camera")
    register("movement", "push in|dolly in", "camera moves closer|camera pushes in")
    register("movement", "pull back|dolly out|pull out", "camera pulls away|camera moves away")
    register("interior_exterior", "interior|indoor|inside", "indoors")
    register("interior_exterior", "exterior|outdoor|outside", "outdoors")
    register("time_of_day", "night|nighttime", "after dark|at night|night time")
    register("time_of_day", "day|daytime", "during the day|in the daytime")
    register("time_of_day lighting", "golden hour|golden hour light", "magic hour")
    # A warm or cool palette can be expressed by a shade. Named shades remain
    # independently searchable, so a query for blue never expands to every cool hue.
    for query, labels in (("warm", "warm|amber|gold|golden|orange"),
                          ("cool", "cool|cold|blue|teal|cyan")):
        temperature = Concept(("colors", "lighting"), tuple(labels.split("|")))
        for phrase in (query, query + " tones", query + " palette", query + " colors"):
            phrases[words(phrase)] = temperature
    return phrases


PHRASES = craft_phrases()
MAX_PHRASE = max(map(len, PHRASES))
EXCLUSION_MARKER = re.compile(r"(?:(?:[,;]\s*|\b(?:and|but)\s+)(?:not|without)|\bwithout)\s+", re.IGNORECASE)
CLAUSE_SEPARATOR = re.compile(r"[,;]")
EXCLUSION_TERM_STOP = STOP | {"but", "no", "not", "or", "without"}
DETERMINERS = {"a", "an", "any", "the"}
NEGATION_WORDS = {"no", "not", "without"}
IDENTITY_FIELDS = {"title", "film", "director", "cinematographer"}


def phrase_score(values, labels, weight, *, affirmative=False):
    return max((weight + (value == label) for value in values for label in labels
                if (affirmative_phrase((value,), (label,)) if affirmative else
                    " " + label + " " in " " + value + " ")), default=0)


def concept_at(tokens, pos):
    if tokens[pos + 1:pos + 2] == ("mm",) and re.fullmatch(r"\d+(?:\.\d+)?", tokens[pos]):
        size = tokens[pos] + " mm"
        if tokens[pos + 2:pos + 3] == ("lens",):
            return Concept(LENS_FIELDS, (size,), (size + " lens", "lens " + size)), pos + 3
        if tokens[pos + 2:pos + 3] == ("film",):
            end = pos + (4 if tokens[pos + 3:pos + 4] == ("format",) else 3)
            return Concept(("film_format",), (size,), (size + " film", "film " + size)), end
        return Concept(LENS_FIELDS + ("film_format", "optical_format"), (size,)), pos + 2
    for end in range(min(len(tokens), pos + MAX_PHRASE), pos, -1):
        concept = PHRASES.get(tokens[pos:end])
        if concept:
            return concept, end
    return None, pos


def split_exclusions(text, tokens):
    markers = list(EXCLUSION_MARKER.finditer(text))
    positives = []
    exclusions = []
    start = 0
    has_positive = False
    for i, marker in enumerate(markers):
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        separator = CLAUSE_SEPARATOR.search(text, marker.end(), end)
        if separator:
            end = separator.start()
        operand = words(text[marker.end():end])
        if operand and operand[0] in DETERMINERS:
            operand = operand[1:]
        if not operand:
            continue
        concept, consumed = concept_at(operand, 0)
        term = len(operand) == 1 and operand[0] not in EXCLUSION_TERM_STOP
        if consumed != len(operand) and not term:
            continue
        prefix = words(text[start:marker.start()])
        has_positive = has_positive or any(token not in STOP for token in prefix)
        # A standalone exclusion needs a recognized craft phrase. A term can
        # be excluded after positive wording, e.g. "street without rain".
        if not concept and not has_positive:
            continue
        positives.append(prefix)
        exclusions.append((concept, " ".join(operand)))
        start = end
    if not exclusions:
        return (tokens,), exclusions
    positives.append(words(text[start:]))
    return positives, exclusions


def concept_score(concept, phrase, annotations):
    best = max(phrase_score(annotations[field], concept.labels, 8, affirmative=field in CAMERA_FIELDS)
               for field in concept.fields)
    caption_phrases = (phrase,)
    tag_labels = concept.tag_labels or concept.labels
    if concept == WIDE_LENS:
        # Wide framing can be captured on a telephoto lens. Outside the lens
        # field, only wording that names the optic is evidence.
        if not best and any(phrase_score(annotations[field], NON_WIDE_LENS, 1, affirmative=field in CAMERA_FIELDS)
                            for field in LENS_FIELDS):
            return 0
        tag_labels = caption_phrases = WIDE_LENS_PHRASES
    best = max(best, phrase_score(annotations["tags"], tag_labels, 5, affirmative=concept.tag_labels is not None))
    if not best and any(phrase_score(annotations[field], caption_phrases, 2, affirmative=concept.tag_labels is not None)
                        for field in ("title", "description", "film", "director", "cinematographer")):
        best = 2
    return best


def affirmative_phrase(values, labels):
    phrases = [label.split() for label in labels]
    for value in values:
        tokens = value.split()
        for phrase in phrases:
            for start in range(len(tokens) - len(phrase) + 1):
                if tokens[start:start + len(phrase)] != phrase:
                    continue
                previous = start - 1
                if previous >= 0 and tokens[previous] in DETERMINERS:
                    previous -= 1
                if previous < 0 or tokens[previous] not in NEGATION_WORDS:
                    return True
    return False


def exclusion_matches(concept, phrase, annotations):
    if not concept:
        return any(affirmative_phrase(values, (phrase,)) for field, values in annotations.items()
                   if field not in IDENTITY_FIELDS)
    if any(affirmative_phrase(annotations[field], concept.labels) for field in concept.fields):
        return True
    if concept == WIDE_LENS:
        if any(affirmative_phrase(annotations[field], NON_WIDE_LENS) for field in LENS_FIELDS):
            return False
        return affirmative_phrase(annotations["tags"], WIDE_LENS_PHRASES)
    return affirmative_phrase(annotations["tags"], concept.tag_labels or concept.labels)


class CatalogQuery:
    def __init__(self, text):
        tokens = words(text)
        self.text = " ".join(tokens)
        self.concepts = []
        self.terms = []
        positive_parts, self.exclusions = split_exclusions(text, tokens)
        for part in positive_parts:
            self._parse_positive(part)

    def _parse_positive(self, tokens):
        pos = 0
        while pos < len(tokens):
            concept, end = concept_at(tokens, pos)
            if concept:
                self.concepts.append((concept, " ".join(tokens[pos:end])))
                pos = end
            else:
                token = tokens[pos]
                if token not in STOP:
                    self.terms.append((token, next((group for group in RELATED_WORDS if token in group), ())))
                pos += 1

    def anchor_groups(self):
        for token, related in self.terms:
            yield (token, *related)
        for concept, phrase in self.concepts:
            # Any field or tag match contains a label. A caption or exact
            # title/film match contains the original phrase. The wide-lens
            # exceptions use the same first token as its lens labels.
            anchors = tuple(label.split()[0] for label in (*concept.labels, phrase))
            count = PEOPLE_BY_PHRASE.get(phrase)
            yield anchors + (count.rstrip("+"),) if count else anchors

    def __bool__(self):
        return bool(self.text)

    def score(self, shot, fields):
        if not self:
            return 0
        if not (self.concepts or self.terms or self.exclusions):
            fields = ("title", "film")
        annotations = {field: [" ".join(tokens) for tokens in annotation_words(shot, field)] for field in fields}
        if self.text in annotations["title"] or self.text in annotations["film"]:
            return 1000 + len(self.text)
        score = 0
        count = shot.get("people_count")
        for concept, phrase in self.concepts:
            if count and phrase in PEOPLE_BY_PHRASE:
                if count != PEOPLE_BY_PHRASE[phrase]:
                    return -1
                score += 10
                continue
            best = concept_score(concept, phrase, annotations)
            if not best:
                return -1
            score += best
        for concept, phrase in self.exclusions:
            if count and phrase in PEOPLE_BY_PHRASE:
                if count == PEOPLE_BY_PHRASE[phrase]:
                    return -1
                continue
            if exclusion_matches(concept, phrase, annotations):
                return -1
        if self.terms:
            weights = {}
            for field, values in annotations.items():
                weight = {"title": 5, "description": 2, "tags": 4, "colors": 4}.get(field, 3)
                for value in values:
                    for token in value.split():
                        weights[token] = max(weight, weights.get(token, 0))
            for token, related in self.terms:
                best = max(weights.get(token, 0), max((weights.get(w, 0) - 1 for w in related), default=0))
                if best <= 0:
                    return -1
                score += best
        return score
