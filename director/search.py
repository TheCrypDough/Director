"""Offline search over the words and craft annotations supplied with a still."""
import re
from dataclasses import dataclass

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


WIDE_LENS = Concept(("lens",), ("wide", "wide angle"))
WIDE_LENS_PHRASES = ("wide lens", "wide angle lens")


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

    register("shot_size shot_type composition", "two shot", "two people|two people in the frame|two people in frame|two people framed together")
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
    register("lighting", "backlight|backlit|backlighting|back light", "lit from behind|light from behind")
    register("lighting", "sidelight|side light|sidelit|side lighting", "lit from the side|light from the side")
    register("lighting", "window light|window lighting", "lit by a window|lit by window light")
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


def phrase_score(values, labels, weight):
    return max((weight + (value == label) for value in values for label in labels
                if " " + label + " " in " " + value + " "), default=0)


class CatalogQuery:
    def __init__(self, text):
        tokens = words(text)
        self.text = " ".join(tokens)
        self.concepts = []
        self.terms = []
        pos = 0
        while pos < len(tokens):
            if tokens[pos + 1:pos + 2] == ("mm",) and re.fullmatch(r"\d+(?:\.\d+)?", tokens[pos]):
                label = tokens[pos] + " mm"
                end = pos + (3 if tokens[pos + 2:pos + 3] == ("lens",) else 2)
                self.concepts.append((Concept(("lens",), (label,)), " ".join(tokens[pos:end])))
                pos = end
                continue
            for end in range(min(len(tokens), pos + MAX_PHRASE), pos, -1):
                concept = PHRASES.get(tokens[pos:end])
                if concept:
                    self.concepts.append((concept, " ".join(tokens[pos:end])))
                    pos = end
                    break
            else:
                token = tokens[pos]
                if token not in STOP:
                    self.terms.append((token, next((group for group in RELATED_WORDS if token in group), ())))
                pos += 1

    def __bool__(self):
        return bool(self.text)

    def score(self, shot, fields):
        if not self:
            return 0
        if not self.concepts and not self.terms:
            fields = ("title", "film")
        annotations = {field: [" ".join(tokens) for tokens in annotation_words(shot, field)] for field in fields}
        if self.text in annotations["title"] or self.text in annotations["film"]:
            return 1000 + len(self.text)
        score = 0
        for concept, phrase in self.concepts:
            best = max(phrase_score(annotations[field], concept.labels, 8) for field in concept.fields)
            caption_phrases = (phrase,)
            tag_labels = concept.labels
            if concept == WIDE_LENS:
                # A shot can have wide framing on a telephoto lens. Outside
                # the lens field, only wording that names the optic is evidence.
                if not best and phrase_score(annotations["lens"], ("telephoto", "normal", "standard lens"), 1):
                    return -1
                tag_labels = caption_phrases = WIDE_LENS_PHRASES
            best = max(best, phrase_score(annotations["tags"], tag_labels, 5))
            if not best and any(phrase_score(annotations[field], caption_phrases, 2)
                                for field in ("title", "description", "film", "director", "cinematographer")):
                best = 2
            if not best:
                return -1
            score += best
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
