"""Index local source passages and recommend production workflows for a shot."""
from __future__ import annotations

from collections import defaultdict
import csv
from dataclasses import dataclass
from decimal import Decimal
import heapq
import io
from math import log1p
import re
from urllib.parse import quote


REGISTER = 'Source Occurrences.csv'
MIND_MAP = 'Director Mind Map Shot Audit'
SHOT_KINDS = {'still', 'motion', 'sequence'}
MEDIA_LINK = re.compile(
    r'(?<![\w:/@.=?&#%-])(?:https?://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)?'
    r'(/media/[\w-]{1,100}|/clips/[0-9a-f]{32}\.mp4)(?:#t=(\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)?))?'
    r'(?![\w/.?#%@-])', re.ASCII,
)
URL = re.compile(r'https?://[^\s<>()]+|/(?:media|clips)/[^\s<>()]+')
MARKDOWN_LINK = re.compile(r'!?\[([^\[\]\r\n]+)\]\((?:<[^<>\r\n]+>|[^()<>\r\n]+)\)')
WORDS = re.compile(r'[^\W_]{2,40}')
STOP_WORDS = set('''above across after again also among and another any are around based because been before being below between
both but can checklist could director does down each during evidence example examples film first following for from general guide
have having here how into kind list local make map media might mind more most need next note notes only other our over
reference related same section shot should since some source still such than that their them then there these they this
through title under until use used uses very video was were what when where which while who will with within would your
all an as at be by did do had he if in is it me no nor off of on or out she so to up us we'''.split())
GENERIC_TERMS = {'camera', 'character', 'clip', 'coverage', 'frame', 'image', 'motion', 'scene', 'sequence', 'take', 'wide'}
SHOT_FIELDS = {
    'title': 3.4, 'film': 2.7, 'description': 1.5, 'notes': 1.5,
    'craft': 2.6, 'tags': 2.4, 'composition': 2.6, 'shot_size': 2.6, 'shot_type': 2.6,
    'camera_angle': 2.6, 'camera_movement': 2.6, 'movement': 2.6, 'lens': 2.6,
    'lens_size': 2.6, 'focal_length': 2.6, 'lighting': 2.6, 'lighting_type': 2.6,
    'mood': 1.8, 'framing': 2.6, 'focus': 2.6,
    'focus_depth': 2.6, 'scene': 2.3, 'scene_type': 2.3, 'location': 1.8,
    'time_of_day': 1.8, 'color': 1.8, 'subject': 1.8, 'action': 2.3,
    'camera': 2.3, 'perspective': 2.6, 'camera_height': 2.6, 'aspect_ratio': 1.4,
}
PHRASES = re.compile(r'\b(?:split (?:focus|diopter)|rack focus|focus pull|shallow (?:focus|depth of field)|'
                     r'depth of field|wide angle|close up|over the shoulder|low angle|high angle|'
                     r'low key|high key|wide establishing|establishing shot|screen direction|dialogue coverage|'
                     r'match cut|room tone|sound design|dolly zoom|whip pan|point of view)\b')
DISTINCTIVE_PHRASES = {'dolly zoom', 'focus pull', 'rack focus', 'split diopter', 'split focus', 'whip pan', 'match cut'}
# Technique names in shots that label the same craft decision as a skill.
SKILL_TECHNIQUES = {
    'lens-focus-plan': {'anamorphic', 'depth of field', 'diopter', 'dolly zoom', 'focus pull',
                        'rack focus', 'shallow depth of field', 'split diopter', 'split focus', 'telephoto', 'wide angle'},
    'establishing-shot': {'wide establishing', 'establishing shot'},
    'action-geography': {'dolly', 'tracking', 'handheld', 'screen direction', 'whip pan'},
    'dialogue-coverage': {'dialogue coverage', 'over the shoulder', 'eyeline'},
    'continuity-audit': {'match cut', 'screen direction', 'focus pull', 'rack focus'},
    'motivated-lighting': {'backlight', 'backlighting', 'backlit', 'chiaroscuro', 'low key', 'high key'},
    'soundscape-layers': {'room tone', 'sound design', 'ambience'},
}


def terms(text):
    text = clean_text(text).casefold().replace('-', ' ')
    result = set(PHRASES.findall(text))
    for word in WORDS.findall(text):
        if word.isdigit():
            continue
        if len(word) > 4 and word.endswith('s') and not word.endswith(('ss', 'us', 'is', 'as', 'os', 'ns')):
            word = word[:-1]
        if word not in STOP_WORDS:
            result.add(word)
    return result


def clean_text(value):
    return ' '.join(URL.sub('', MARKDOWN_LINK.sub(r'\1', value)).split())


def matching_timing(requested, linked):
    if not requested:
        return True
    if not linked:
        return False
    request_span = tuple(Decimal(value) for value in requested.split(','))
    source_span = tuple(Decimal(value) for value in linked.split(','))
    return request_span == source_span


def shot_inputs(payload):
    shot = payload.get('shot', {})
    query = payload.get('query', '')
    topic = payload.get('topic', '')
    if not isinstance(shot, dict) or not isinstance(query, str) or not isinstance(topic, str):
        raise ValueError('Provide a shot, query, or production topic.')
    weighted = {}
    for field, weight in SHOT_FIELDS.items():
        value = shot.get(field, '')
        values = value if isinstance(value, list) else [value]
        text = ' '.join(str(item)[:500] for item in values[:20] if isinstance(item, (str, int, float)))
        for word in terms(text):
            weighted[word] = max(weight, weighted.get(word, 0))
    for word in terms(query[:2000]):
        weighted[word] = max(3.2, weighted.get(word, 0))
    weighted = dict(sorted(weighted.items(), key=lambda entry: (-entry[1], -len(entry[0]), entry[0]))[:48])
    links = set()
    for field in ('id', 'shot_id'):
        if isinstance(identity := shot.get(field), str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', identity):
            links.add(('/media/' + identity, ''))
    for field in ('media_url', 'clip_url', 'video_url', 'thumbnail_url', 'asset_url'):
        if isinstance(value := shot.get(field), str) and (link := MEDIA_LINK.match(value)):
            links.add((link[1], link[2] or ''))
    return weighted, links, topic


@dataclass(slots=True)
class Passage:
    document: dict
    line: int
    title: str
    excerpt: str
    key: str = ''
    kind: str = ''
    status: str = ''
    source_file: str = ''
    source_line: str = ''

    def result(self, score, matched, relation):
        identity = self.document['id']
        result = {'id': f'{identity}:{self.line}', 'document_id': identity,
                  'document_title': self.document['title'], 'collection': self.document['collection'],
                  'title': self.title, 'line': self.line, 'excerpt': self.excerpt,
                  'url': f'#book?document={quote(identity, safe="")}&line={self.line}',
                  'matched_terms': matched, 'score': round(score, 2), 'match_type': relation}
        if self.key:
            result.update(checklist_key=self.key, kind=self.kind, status=self.status,
                          source_file=self.source_file, source_line=self.source_line)
        return result


class ShotRelevance:
    def __init__(self, documents, skills):
        self.passages = []
        self.terms = defaultdict(list)
        self.links = defaultdict(list)
        self.skills = []
        self.notice = ''
        for skill in skills:
            self.skills.append((skill, terms(skill['title']),
                                terms(skill['description'] + ' ' + skill.get('deliverable', '')),
                                set(skill['document_ids'])))
        for doc in documents:
            if doc['type'] != 'text' or not doc['text']:
                continue
            if doc['collection'] == MIND_MAP and doc['relative_path'] == REGISTER:
                try:
                    self._register(doc)
                except csv.Error:
                    # Keep valid passages already read and allow other notes and skills to match.
                    self.notice = 'The shot register could not be fully searched. Its original is available in the Field guide.'
            else:
                self._document(doc)

    def _add(self, passage, primary, context, evidence='', related=''):
        identity = len(self.passages)
        self.passages.append(passage)
        for word in primary:
            self.terms[word].append((identity, 1.5))
        for word in terms(context) - primary:
            self.terms[word].append((identity, 1.0))
        evidence_links = set(MEDIA_LINK.findall(evidence))
        for link, timing in evidence_links:
            self.links[link].append((identity, timing, True))
        for link, timing in set(MEDIA_LINK.findall(related)) - evidence_links:
            self.links[link].append((identity, timing, False))

    def _register(self, doc):
        reader = csv.DictReader(io.StringIO(doc['text'], newline=''))
        required = {'Checklist key', 'Kind', 'Label', 'Source file', 'Source line', 'Status',
                    'Evidence for checklist key', 'Related reference'}
        if not required.issubset(reader.fieldnames or []):
            return
        line = reader.line_num + 1
        for row in reader:
            if row['Kind'] in SHOT_KINDS and row['Status'] != 'excluded' and row['Checklist key']:
                title = clean_text(row['Label'] or row['Checklist key'])[:180]
                original = row.get('Exact source line') or row.get('Audit excerpt') or ''
                context = ' '.join(row.get(field) or '' for field in
                                   ('Exact source line', 'Audit excerpt', 'Evidence details', 'What to watch', 'Still to verify'))
                primary = ' '.join(row.get(field) or '' for field in ('Label', 'Family', 'Variant or context'))
                self._add(Passage(doc, line, title, clean_text(original)[:390], row['Checklist key'], row['Kind'],
                                  row['Status'] or '', row['Source file'] or '', row['Source line'] or ''),
                          terms(primary), context, row['Evidence for checklist key'] or '',
                          ' '.join(row.get(field) or '' for field in ('Related reference', 'Study', 'Compare A', 'Compare B')))
            line = reader.line_num + 1

    def _document(self, doc):
        heading = ''
        skipped_section = False
        for line, raw in enumerate(doc['text'].split('\n'), 1):
            text = raw.strip()[:5000]
            if not text:
                continue
            if match := re.match(r'^#{1,6}\s+(.+?)\s*#*$', text):
                heading = match[1]
                skipped_section = heading == 'Planning guidance and exclusions' and doc['collection'] == MIND_MAP
                continue
            if skipped_section:
                continue
            excerpt = clean_text(text).strip(' |')[:390]
            vocabulary = terms(excerpt)
            if not excerpt or not (vocabulary or MEDIA_LINK.search(text)):
                continue
            self._add(Passage(doc, line, doc['title'], excerpt), vocabulary, heading, related=text)

    def find(self, weighted, links, topic):
        scores = defaultdict(float)
        found_terms = defaultdict(list)
        primary_matches = set()
        relations = {}
        for word, weight in weighted.items():
            postings = self.terms.get(word, ())
            if not postings:
                continue
            rarity = min(2.7, log1p(len(self.passages) / len(postings)))
            if word in DISTINCTIVE_PHRASES:
                weight *= 3.1
            elif ' ' in word:
                weight *= 1.6
            weight *= rarity
            for identity, specificity in postings:
                scores[identity] += weight * specificity
                found_terms[identity].append(word)
                if specificity > 1:
                    primary_matches.add(identity)
        for link, requested_timing in links:
            for identity, source_timing, is_evidence in self.links.get(link, ()):
                exact = is_evidence and matching_timing(requested_timing, source_timing)
                strength, relation = (1000, 'linked_evidence') if exact else (100, 'linked_reference')
                if strength > relations.get(identity, (0, ''))[0]:
                    relations[identity] = strength, relation
                    scores.setdefault(identity, 0)

        def ranking(identity):
            passage = self.passages[identity]
            terms_bonus = min(len(found_terms.get(identity, ())), 8) * 0.6
            return (scores[identity] + relations.get(identity, (0, ''))[0] + terms_bonus,
                    bool(passage.key), passage.document['collection'] == MIND_MAP, -identity)

        def relevant(identity, score):
            if topic and topic not in self.passages[identity].document['topics']:
                return False
            if identity in relations:
                return True
            if not self.passages[identity].key and identity not in primary_matches:
                return False
            matched = found_terms[identity]
            return score >= 3 and (len(matched) > 1 or
                                   (score >= 6 and matched[0] not in GENERIC_TERMS))

        candidates = (identity for identity, score in scores.items() if relevant(identity, score))
        references = []
        counted = defaultdict(int)
        seen = set()
        excerpts = set()
        for identity in heapq.nlargest(100, candidates, key=ranking):
            passage = self.passages[identity]
            document = passage.document['id']
            # Identical excerpts are common in the checklist and occurrence register.
            fingerprint = (passage.key, passage.excerpt) if passage.key else passage.excerpt
            if (fingerprint in seen or (not passage.key and passage.excerpt in excerpts)
                    or counted[document] >= (4 if passage.key else 2)):
                continue
            seen.add(fingerprint)
            excerpts.add(passage.excerpt)
            counted[document] += 1
            score = ranking(identity)[0]
            relation = relations.get(identity, (0, 'text'))[1]
            references.append(passage.result(score, found_terms.get(identity, []), relation))
            if len(references) == 6:
                break

        result = {'references': references, 'skills': self._skills(weighted, topic, references)}
        if self.notice:
            result['notice'] = self.notice
        return result

    def _skills(self, weighted, topic, references):
        weighted = dict(weighted)
        linked = next((ref for ref in references if ref['match_type'] == 'linked_evidence'), None)
        if linked:
            for word in terms(linked['title']):
                weighted.setdefault(word, 2.1)
        source_ids = {ref['document_id'] for ref in references}
        results = []
        for skill, title, description, document_ids in self.skills:
            if topic and skill['topic'] != topic:
                continue
            techniques = SKILL_TECHNIQUES.get(skill['id'].removeprefix('private-'), ())
            matched = [word for word in weighted if word in title or word in description or word in techniques]
            score = sum(weighted[word] * (2.1 if word in title or word in techniques else 1) * (1.4 if ' ' in word else 1)
                        for word in matched)
            if (skill['scope'] == 'private' and source_ids & document_ids
                    and '## Review Mind Map evidence' in skill['text']):
                score += 1.5
            if score < 3 and not topic:
                continue
            result = {key: skill[key] for key in ('id', 'name', 'title', 'description', 'scope', 'topic')}
            result.update(deliverable=skill.get('deliverable', ''), matched_terms=matched, score=round(score, 2))
            results.append(result)
        ordered = sorted(results, key=lambda skill: (-skill['score'], skill['scope'] == 'private', skill['id']))
        primary, alternate = [], []
        names = set()
        for skill in ordered:
            (alternate if skill['name'] in names else primary).append(skill)
            names.add(skill['name'])
        selected = (primary + alternate)[:6]
        if selected and len({skill['scope'] for skill in selected}) == 1:
            other_edition = next((skill for skill in ordered if skill['scope'] != selected[0]['scope']), None)
            if other_edition:
                selected[-1] = other_edition
        return selected
