"""Private, lossless local production knowledge library. No network access."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlsplit

from .knowledge_relevance import ShotRelevance, shot_inputs
from .topic_skill_guides import TOPIC_SKILL_GUIDES, TOPIC_SKILL_METADATA

TOPICS = {
    'direction': ('Direction & story', ('director', 'persona', 'blocking', 'story', 'narrative'),
                  'Define the emotional turn, character objective, blocking and visual point of view before selecting a visual treatment.'),
    'cinematography': ('Camera & composition', ('cinematograph', 'lens', 'composition', 'camera', 'depth of field'),
                       'Choose shot size, lens perspective, camera height, subject distance, focus and one motivated camera movement. Explain how they express the scene beat.'),
    'lighting': ('Lighting & color', ('lighting', 'color', 'colour', 'exposure', 'temperature'),
                'Specify the motivated source, direction, softness, contrast, palette and exposure priority; keep location and time-of-day continuity explicit.'),
    'prompts': ('Image & video prompts', ('prompt', 'token', 'generation', 'negative'),
                'Separate scene intent, still appearance and temporal action. Use concrete observable language, resolve contradictory instructions and test the smallest useful shot before scaling.'),
    'continuity': ('Continuity & world building', ('consistency', 'continuity', 'world bible', 'character bible', 'canon'),
                   'Lock character, wardrobe, location, screen direction, voice and lighting references. Carry approved identifiers between shots and record deliberate changes.'),
    'production': ('Production & workflow', ('workflow', 'integration', 'production', 'manual', 'checklist'),
                   'Turn the brief into beats, a shot list, reference requirements, responsible tools, review criteria and delivery specifications. Preserve approved decisions and source provenance.'),
    'sound': ('Sound & voice', ('sound', 'voice', 'dialogue', 'lip-sync', 'acoustic'),
              'Plan dialogue, room tone, ambience, spot effects and designed sound separately. Check intelligibility, synchronization, perspective and transitions against the picture edit.'),
    'score': ('Score & music', ('score', 'music', 'leitmotif', 'composer', 'suno'),
              'Map dramatic beats to cue entrances, motif development, instrumentation, dynamics and intentional silence. Judge the cue with dialogue and effects present.'),
    'vfx': ('VFX & compositing', ('vfx', 'composit', 'practical effect', 'plate', 'digital effect'),
            'Choose practical, digital or hybrid execution from the shot requirement. Specify plate, camera, lighting, contact, scale and integration evidence before committing to an effect.'),
    'finishing': ('Editing & finishing', ('editing', 'finishing', 'grading', 'mixing', 'delivery'),
                  'Review story rhythm, action continuity, color matching, audio balance and export specifications. Inspect the exported file itself and record remaining defects.'),
    'tools': ('Platforms & model behavior', ('higgsfield', 'dzine', 'kling', 'runway', 'model', 'platform'),
              'Treat historical model limits, prices and token-effectiveness claims as research notes. Verify current official controls and capabilities before a paid or production run; retain a reproducible prompt and settings record.'),
}
TEXT_SUFFIXES = {'.md', '.txt', '.json', '.yaml', '.yml', '.csv', '.rst'}
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'}
RELEVANCE_PATH = '/api/knowledge/relevance'
PRIVATE_SOURCE_REFERENCES = '\n## Private source references\n'
# Exact generated 1.0.0 bodies, excluding each workspace's source references.
# Match these before refreshing older installed skills in the read-only view.
LEGACY_SKILL_BODIES = {
    'director-direction': '21caedd3527ab23c1a2221a340bf548e195d48c3414fe27194ff5fd886152a4a',
    'director-cinematography': '37841136fae5dff823e6454d8aeece0cff6fa849fe97e9b30374de5f17c500c6',
    'director-lighting': 'daf0acd0cdb9033d27f5ee9956f1c8855fc31a7a666e66555cff38e44d951ed9',
    'director-prompts': '0ea2373c075ace5b3fa7fef0bd6c24a2e7aa7ba2b410c51ccc3efa12dae2631b',
    'director-continuity': '29b1591b19ba2249b45224544cacdd224bdf745b5cd84f6044e4e1165920ef4b',
    'director-production': '16c0525ac18c61112173584f8fb806b096b1df9f20bdb304efefc7c273dbd97f',
    'director-sound': '57afd86bc8623d7001944acf470a3232c187e76530074bd4985ba3071a02f9b2',
    'director-score': 'eed4df4b5ff574da0b7b27ed97196f59eac305f4326dd576065c03449b9dfcd1',
    'director-vfx': '87ecc95a6cfc1b77e59c7be1d0219404b2470a24e168f33ec1910c970aa72c6d',
    'director-finishing': '489d3e0162059a353ea24c91147a65fea429e1fc6acab578602f682d314388d1',
    'director-tools': '25e9bdf637de2e9501a482e1ce36e525f0727ff98f7a4e6fb3d72726206ae6e6',
    'director-scene-beat-blocking': '07bf0975e20357f8263cb34a3c91837af225e3c51ca97a2f87fa983655027b4c',
    'director-dialogue-coverage': '1253e97637d38d223af2ef88842112d71d17ba7510fade3252ebba7d32008024',
    'director-palette-continuity': 'dab98169a16ce3f5d0fc9d5f7a4f20f427bf2e2b9b61381ecace099d05a35d40',
    'director-production-handoff': 'c7c177b0f7df8f19fd09222b22b87e1764a1f1d0699e29d5f101d3bd702097dd',
    'director-color-match-review': '113a247b9949e8d3bb9483d8690cff932be42a0f10a698f46a8ade06cada6403',
    'director-establishing-shot': 'd5defa267a059d46f0a7f06b381b3a236eb338d2b59963e0aeea706332cdf305',
    'director-action-geography': 'c87f77e6985ee73999271d798121bce2c612d9a99952aa972f12a5d419cab66b',
    'director-lens-focus-plan': 'fd055afc0caf5dad64b14cc0601cf2c989a3d262a873920db3db9c656c38f464',
    'director-motivated-lighting': '3eb8d5fbd91c4b252b29d8933567e2c32eb43de662393e2bc7c09c08e18a1e57',
    'director-still-prompt-packet': 'b11b727c2306d20d395d748b97ba445f3cd794227135d922e237ab292fc535f3',
    'director-motion-prompt-packet': '365673b6347f0ee0306e16abebf389d5f6666ceb0b42e519e77f3d566decfcfe',
    'director-negative-prompt-review': 'ff24958729ee9e210dc813fd1da3af06b9a00680c5137fb6c22d15c0d5c0b397',
    'director-token-experiment': '5b71aded313dfb746bfb479ff9e3f4342ef86ed6b93f2cce03400c1470db5d18',
    'director-character-continuity': 'b6c205077c2e9adfc00341c5bee36271ee456a1dbd4e60af5993f0c1809f2f37',
    'director-location-continuity': '9549f2ce07b4e67748d58d92a9f725cdfcde636b266ae66bc3ef3f3410586c9a',
    'director-continuity-audit': '54e3ba1a76e0326238c2b609e2ddc1d05fa55437d568955413536d21ef351406',
    'director-storyboard-shotlist': '7e8b9185ebee737e33eede69a8c439d7bce7dcb7748b61c38ef2bae97949982c',
    'director-dialogue-sync-review': 'ab3bfed6757a6415afaf81309962502543779f1ab4017836d03e3e9c0e2ce4e4',
    'director-soundscape-layers': 'db00862081c95f9e62f4382258441d8ecf62a013c41294a9aeeb8f3cf0d8f86a',
    'director-leitmotif-development': '4f4a1262a2ac79afc84950f99038d06163fa8a98d2919a9c48e5c64a2a834712',
    'director-score-spotting': 'e252dc0f3200f6650b7178060a679bbf3bb46ff34646f784200137b91b7c673d',
    'director-vfx-shot-plan': '57f6075012a7fbca1397f2d683445e9c26fb066babc5cba3f9fa7ee378aa649a',
    'director-compositing-review': 'f4c4f91996b54d3459cd3aaabc7e1641484314e34de81e717ff8598c840605eb',
    'director-edit-rhythm': '13eb00d2e0525d70b36ccc6770d6cce73c4a85996412a059b9c6f313a2392ef9',
    'director-delivery-quality-check': 'db71ddd32c3c75409510ca6dc7d6a579b785df32e5136e888f382962c7501f24',
    'director-platform-capability-check': 'd5a06dcaf55cd1ba2c89cf449bf7419bf856ae4aa388eb3dd60aa28c70fe7bf5',
}
MIND_MAP_CHECKLIST_HEADINGS = {
    'Mind Map Shot Checklist', 'Coverage', 'Source inventory', 'Checklist',
    'Stills and visual variants', 'Motion, focus, and playback', 'Sequences and worked scenes',
    'Planning guidance and exclusions',
}
MIND_MAP_REGISTER_COLUMNS = {
    'Checklist key', 'Kind', 'Label', 'Source file', 'Source line', 'Status',
    'Evidence for checklist key', 'Related reference', 'Evidence details',
}
MIND_MAP_SKILL_DESCRIPTIONS = {
    'storyboard-shotlist': 'Use to turn beats into a shot list or to reconcile requested shot variants with evidence in the private Mind Map checklist.',
    'continuity-audit': 'Use to check visual continuity across a cut or verify a timed focus or reveal requirement against the adjoining source takes.',
    'delivery-quality-check': 'Use to verify an export against delivery specs or verify file identity, measured properties, and capture provenance for a Mind Map variant.',
}
MIND_MAP_SKILL_GUIDANCE = {
    'storyboard-shotlist': """Apply this section to requests tied to the Mind Map audit. Use Continuity Audit for a cut check and Delivery Quality Check for export validation.

1. Carry forward the source occurrence ID when supplied. Keep separate rows for differences in direction, timing, focus, edit order, or named reference.
2. Classify available footage as verified for the stated shot requirement or a related study. A study can demonstrate one visual or motion property while the required performer, take, optics, timing, or edit is still pending.
3. Record the occurrence, requirement, evidence, supported property, disposition, and specific missing evidence. If no evidence is supplied, leave verification pending.
4. Keep planning guidance and explicit prompt exclusions out of the count of demonstrated shots.

### Checklist examples

- A side dolly study shows the requested screen-right travel. The specified lead take is missing. Record movement as demonstrated by the study and request the approved lead take for the shot requirement.
- A source line reads “avoid cutting away during the reveal.” Attach the constraint to the reveal's evidence row. Count only the actual reveal shot.""",
    'continuity-audit': """1. Inspect the frames immediately before and after the cut. If a detail is occluded, record the occlusion and check the nearest readable frames in the same takes. Record the source takes and frame ranges, or identify an unavailable take.
2. Check specified movement direction, the focus handoff, and the order of reactions or dialogue against that boundary. For an effect revealed during a shot, mark the point at which the reveal first becomes visible.
3. A still may confirm composition or wardrobe. A timed change, performance match, or edit beat requires evidence from the actual adjoining takes. Ask for the missing span when an alternate take or local study cannot establish the transition.

### Checklist examples

- A passerby hides the parcel at the splice. Record the occluded frames and compare the nearest clear view on each side. Leave the exact contact point unverified if the takes cannot show it.
- The reveal still has the correct framing. The focus handoff is missing. Request the shot from the start of focus travel through the first sharp frame and identify the interval to verify.""",
    'delivery-quality-check': """1. Compare the delivered bytes with the recorded hash or approved receipt. If the file or receipt is inaccessible, request it and mark identity unverified. For a timed variant, compare decoded frame count, frame rate, native duration, and required cut span against the brief.
2. Record motion and audio that were actually inspected. Distinguish a silent study, an export with composed sound, and a take containing the required original dialogue or performance.
3. Record separate dispositions and evidence for identity, measured picture and sound properties, and capture provenance. Request the original take or capture record if the required acquisition proof is absent.

### Checklist examples

- The optical study matches the split-focus appearance. Record the viewing check as passed and leave physical-lens capture pending the approved take or camera report.
- An eight-second silent study matches the frame count. Record timing as passed and request the synced dialogue take to verify the required production audio.""",
}


def _mind_map_checklist_ids(documents):
    checklists_by_root = {
        doc['source_root']: doc['id']
        for doc in documents
        if doc['collection'] == 'Director Mind Map Shot Audit'
        and doc['relative_path'] == 'Mind Map Shot Checklist.md'
        and MIND_MAP_CHECKLIST_HEADINGS.issubset(doc['headings'])
    }
    verified = set()
    for doc in documents:
        if doc['relative_path'] != 'Source Occurrences.csv' or doc['source_root'] not in checklists_by_root:
            continue
        header = doc['text'][:2048].partition('\n')[0]
        if MIND_MAP_REGISTER_COLUMNS.issubset(next(csv.reader([header]))):
            verified.add(checklists_by_root[doc['source_root']])
    return verified


def _with_mind_map_guidance(skill_id, text, document_ids, checklist_ids):
    # Use only the authored checklist rules. Imported document text stays local.
    guidance = MIND_MAP_SKILL_GUIDANCE.get(skill_id)
    if not guidance or checklist_ids.isdisjoint(document_ids):
        return text
    body, heading, source_links = text.partition(PRIVATE_SOURCE_REFERENCES)
    if not heading or guidance in body:
        return text
    description = _skill_description(body)
    if description:
        body = body.replace('description: ' + description, 'description: ' + MIND_MAP_SKILL_DESCRIPTIONS[skill_id], 1)
    return body.rstrip() + '\n\n## Review Mind Map evidence\n\n' + guidance + '\n' + heading + source_links


def _skill_description(text):
    metadata = text.split('---', 2)[1] if text.startswith('---\n') else ''
    return next((line.removeprefix('description: ') for line in metadata.splitlines()
                 if line.startswith('description: ')), '')


def _topic_guide_body(topic):
    title, description, purpose = TOPIC_SKILL_METADATA[topic]
    return (
        f'---\nname: director-{topic}\ndescription: {description}\n'
        f'metadata:\n  version: "1.1.0"\n  author: Director project\n  tags: [cinema, production, {topic}]\n---\n\n'
        f'# {title}\n\n## Purpose\n\n{purpose}\n\n{TOPIC_SKILL_GUIDES[topic].strip()}'
    )


def _latest_private_skill_text(skill, catalog_root):
    text = skill['text']
    expected = LEGACY_SKILL_BODIES.get(skill['name'])
    if not expected:
        return text
    body, heading, links = text.partition(PRIVATE_SOURCE_REFERENCES)
    if not heading or hashlib.sha256(body.rstrip().encode('utf-8')).hexdigest() != expected:
        return text
    if skill['kind'] == 'topic-guide' and skill['id'] in TOPIC_SKILL_GUIDES:
        upgraded = _topic_guide_body(skill['id'])
    elif skill['kind'] == 'task-skill':
        path = catalog_root / skill['name'] / 'SKILL.md'
        if not path.is_file():
            return text
        upgraded = path.read_text(encoding='utf-8')
    else:
        return text
    return upgraded.rstrip() + '\n' + heading + links


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    info = temp.stat()
    os.replace(temp, path)
    return info


def _hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


class Knowledge:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir).resolve() / 'knowledge'
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / 'index.json'
        self.lock = threading.RLock()
        self._relevance_lock = threading.Lock()
        self._set_index(*self._load())

    @staticmethod
    def _index_stamp(info):
        return info.st_mtime_ns, info.st_size, info.st_ino

    def _set_index(self, index, stamp):
        self._index = index
        self._loaded_stamp = stamp
        self._document_ids = {doc['id']: doc for doc in index['documents']}
        self._search_text = {}
        self._line_offsets = {}
        self._skill_catalog = None
        self._relevance_cache = (None, None)

    def _refresh(self):
        """Notice a local CLI import without requiring an application restart."""
        try:
            stamp = self._index_stamp(self.index_path.stat())
        except FileNotFoundError:
            stamp = None
        if stamp != self._loaded_stamp:
            self._set_index(*self._load())

    def _load(self):
        try:
            with self.index_path.open(encoding='utf-8') as stream:
                index = json.load(stream)
                return index, self._index_stamp(os.fstat(stream.fileno()))
        except FileNotFoundError:
            return {'version': 1, 'documents': [], 'skills': [], 'imported_at': None, 'sources': []}, None

    def import_sources(self, sources):
        """Copy every regular file; never modify sources or silently follow symlinks."""
        roots = [Path(p).expanduser().resolve() for p in sources]
        if not roots or any(not p.is_dir() for p in roots):
            raise ValueError('Every source must be an existing directory.')
        if len(set(roots)) != len(roots):
            raise ValueError('Choose each source folder once.')
        for root in roots:
            if root == self.root or self.root.is_relative_to(root) or root.is_relative_to(self.root):
                raise ValueError('The knowledge data directory cannot contain or be a source folder.')
        documents, errors = [], []
        with self.lock:
            self._refresh()
            visual_notes_path = self.root / 'visual-notes.json'
            visual_notes = json.loads(visual_notes_path.read_text(encoding='utf-8')) if visual_notes_path.is_file() else {}
            for root in roots:
                for path in sorted(root.rglob('*')):
                    if path.is_symlink():
                        errors.append({'path': str(path), 'error': 'Symbolic links are not imported.'})
                        continue
                    if not path.is_file():
                        continue
                    relative = path.relative_to(root).as_posix()
                    try:
                        digest = _hash(path)
                        ext = path.suffix.lower()
                        filename = digest + ext
                        target = self.root / 'originals' / filename
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if not target.exists() or _hash(target) != digest:
                            temp = target.with_suffix(target.suffix + '.tmp')
                            with path.open('rb') as src, temp.open('wb') as dst:
                                for block in iter(lambda: src.read(1024 * 1024), b''):
                                    dst.write(block)
                            if _hash(temp) != digest or _hash(path) != digest:
                                raise ValueError('Source changed during import; retry with stable files.')
                            os.replace(temp, target)
                        text = target.read_text(encoding='utf-8-sig', errors='replace') if ext in TEXT_SUFFIXES else ''
                        headings = re.findall(r'^#{1,4}\s+(.+?)\s*#*$', text, re.M)
                        title = re.sub(r'[*_`]', '', headings[0]) if headings and len(headings[0]) < 180 else path.stem.replace('_', ' ')
                        annotation = visual_notes.get(digest, {})
                        content = (relative + '\n' + text + '\n' + annotation.get('summary', '')).lower()
                        topics = [key for key, (_, terms, _) in TOPICS.items() if any(term in content for term in terms)]
                        identity = hashlib.sha256((str(root) + '/' + relative).encode()).hexdigest()[:24]
                        documents.append({'id': identity, 'title': title, 'filename': path.name,
                                          'relative_path': relative, 'source_root': str(root), 'original_path': str(path),
                                          'collection': root.name, 'category': path.parent.name if path.parent != root else 'General resources',
                                          'sha256': digest, 'bytes': target.stat().st_size, 'stored_file': 'originals/' + filename,
                                          'type': 'text' if ext in TEXT_SUFFIXES else 'image' if ext in IMAGE_SUFFIXES else 'file',
                                          'mime_type': mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                                          'topics': topics, 'headings': headings, 'text': text, 'visual_notes': annotation or None,
                                          'modified_at': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()})
                    except (OSError, ValueError) as exc:
                        errors.append({'path': str(path), 'error': str(exc)})
            # Keep existing unrelated imports when refreshing one source collection.
            imported_roots = {str(p) for p in roots}
            documents += [doc for doc in self._index['documents'] if doc['source_root'] not in imported_roots]
            self._generate_editions(documents)
            index = {'version': 1, 'documents': documents, 'skills': [], 'imported_at': _now(),
                     'sources': sorted({doc['source_root'] for doc in documents}), 'import_errors': errors}
            index['skills'] = self._generate_skills(documents)
            info = _write_json(self.index_path, index)
            self._set_index(index, self._index_stamp(info))
            self._write_readme()
            return self.verify()

    def _write_readme(self):
        docs = self._index['documents']
        lines = ['# Director private knowledge library\n', f"Current import: {self._index['imported_at']}\n",
                 f"{len(docs)} original source paths; {len({doc['stored_file'] for doc in docs})} unique preserved files; {len(self._index['skills'])} source-linked skills.\n",
                 '- `index.json`: canonical searchable inventory and extracted text.',
                 '- `originals/`: byte-identical SHA-256-addressed originals, retained for provenance.',
                 '- `editions/`: one current improved working companion per source entry.',
                 '- `skills/`: current private topic guides and focused task skill copies.',
                 '- `visual-notes.json`: optional agent visual inspection notes keyed by original SHA-256.',
                 '- `evaluation/`: local NVIDIA evaluator evidence, including historical baseline and current results.\n',
                 'Private originals, derived editions, source paths and reports must remain outside public Git history. No automatic deletion or pruning occurs.\n',
                 '## Source inventory\n']
        lines += [f"- {doc['collection']}/{doc['relative_path']} — {doc['bytes']:,} bytes — SHA-256 `{doc['sha256']}`" for doc in docs]
        (self.root / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def _generate_editions(self, documents):
        """Keep a practical, explicitly editorial companion beside each original."""
        editions = self.root / 'editions'
        editions.mkdir(parents=True, exist_ok=True)
        for doc in documents:
            lines = [f"# Working companion: {doc['title']}\n", 'Version 1.0 · Director editorial synthesis · 2026-12-01\n',
                     'This is a current working guide linked to the preserved source, not a claim that historical tool descriptions or effectiveness rankings have been independently verified.\n',
                     '## Apply this reference\n']
            for key in doc['topics']:
                title, _, guidance = TOPICS[key]
                lines.append(f'### {title}\n\n{guidance}\n')
            if not doc['topics']:
                lines.append('Inspect the original reference and relate it to the current scene brief before making production decisions.\n')
            lines += ['## Production-ready use\n',
                      '1. State the immediate scene beat and the decision this reference will support.',
                      '2. Select only relevant source sections; translate named aesthetics and equipment into observable framing, light, movement, sound or editorial choices.',
                      '3. Preserve locked character, location, voice and style references; record an intentional override rather than silently changing them.',
                      '4. Separate still appearance, temporal action, sound and editing requirements; attach acceptance checks to the output of each step.',
                      '5. Validate a small representative shot or cue before repeating the approach. Keep the settings and failed attempts needed to explain the result.\n',
                      '## Corrections and evidence limits\n',
                      '- An archive phrase in a prompt does not establish access to an archive, retrieve a licensed still, or prove a source was used.',
                      '- Camera names, file extensions and quality tokens describe intended appearance; actual output properties come from the selected tool and exported file.',
                      '- Token rankings and deterministic claims about prompt effects are hypotheses until tested with controlled comparisons on the actual model.',
                      '- Negative prompts cannot establish copyright clearance, consent or likeness rights, and do not guarantee defect-free outputs.',
                      '- Historical model names, supported features, prices and timing estimates need current official verification before they determine production cost or scope.\n',
                      '## Source coverage\n']
            lines += [f'- {heading}' for heading in doc['headings'][:30]]
            if len(doc['headings']) > 30:
                lines.append(f"- The complete original outline contains {len(doc['headings'])} sections; use the document viewer for the full outline.")
            if doc['type'] == 'image':
                lines.append('- Original visual map retained at full resolution. Image contents have not been transcribed by OCR.')
                if doc.get('visual_notes'):
                    lines += ['\n## Visual inspection notes\n', doc['visual_notes']['summary'],
                              '\nInspection: ' + doc['visual_notes'].get('reviewed_at', 'undated'),
                              '\nEditorial correction: ' + doc['visual_notes'].get('correction', '')]
            lines += ['\n## Provenance\n', f"Original file: {doc['filename']}", f"Original source: {doc['original_path']}",
                      f"SHA-256: {doc['sha256']}", f"Canonical original: ../{doc['stored_file']}",
                      'The source bytes are preserved unchanged. This companion is original editorial guidance, not a replacement source or a verified platform manual.']
            text = '\n'.join(lines) + '\n'
            (editions / (doc['id'] + '.md')).write_text(text, encoding='utf-8')
            doc['working_edition'] = {'version': '1.0', 'path': str(editions / (doc['id'] + '.md')), 'text': text}

    def _generate_skills(self, documents):
        skills = []
        for key, (title, description, _) in TOPIC_SKILL_METADATA.items():
            refs = [doc for doc in documents if key in doc['topics']]
            if not refs:
                continue
            folder = self.root / 'skills' / ('director-' + key)
            folder.mkdir(parents=True, exist_ok=True)
            body = _topic_guide_body(key) + '\n' + PRIVATE_SOURCE_REFERENCES + '\n'
            body += '\n'.join(f"- [{doc['filename']}](../../{doc['stored_file']}) — SHA-256 `{doc['sha256']}`" for doc in refs) + '\n'
            path = folder / 'SKILL.md'
            path.write_text(body, encoding='utf-8')
            skills.append({'id': key, 'title': title, 'name': 'director-' + key,
                           'description': description, 'document_ids': [doc['id'] for doc in refs],
                           'path': str(path), 'text': body, 'topic': key, 'kind': 'topic-guide'})
        # Public-safe, original task skills are canonical; local copies add private provenance.
        catalog_root = Path(__file__).resolve().parents[1] / 'skills'
        manifest = catalog_root / 'manifest.json'
        if manifest.is_file():
            checklist_ids = _mind_map_checklist_ids(documents)
            for spec in json.loads(manifest.read_text(encoding='utf-8')):
                refs = [doc for doc in documents if spec['topic'] in doc['topics']]
                if not refs:
                    continue
                document_ids = [doc['id'] for doc in refs]
                source = catalog_root / spec['name'] / 'SKILL.md'
                body = source.read_text(encoding='utf-8')
                body += PRIVATE_SOURCE_REFERENCES + '\n'
                body += '\n'.join(f"- [{doc['filename']}](../../{doc['stored_file']}) — SHA-256 `{doc['sha256']}`" for doc in refs) + '\n'
                body = _with_mind_map_guidance(spec['id'], body, document_ids, checklist_ids)
                folder = self.root / 'skills' / spec['name']
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / 'SKILL.md'
                path.write_text(body, encoding='utf-8')
                skills.append({'id': spec['id'], 'name': spec['name'], 'title': spec['title'],
                               'description': _skill_description(body) or spec['description'],
                               'topic': spec['topic'], 'kind': 'task-skill',
                               'document_ids': document_ids, 'path': str(path), 'text': body})
        return skills

    def _all_skills(self):
        """Bundled skills work on a fresh install; private topic guides add context."""
        if self._skill_catalog is None:
            self._skill_catalog = self._make_skill_catalog()
        return self._skill_catalog

    def _make_skill_catalog(self):
        catalog_root = Path(__file__).resolve().parents[1] / 'skills'
        manifest = catalog_root / 'manifest.json'
        specs = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else []
        specs.append({'id': 'reference-workflow', 'name': 'director-reference-workflow',
                      'title': 'Reference workflow', 'topic': 'production',
                      'description': 'Use when an unresolved creative choice depends on comparing or adapting an observed technique from visual or sound references.'})
        skills = []
        for spec in specs:
            path = catalog_root / spec['name'] / 'SKILL.md'
            if not path.is_file():
                continue
            refs = [doc for doc in self._index['documents'] if spec['topic'] in doc['topics']]
            skills.append({'id': spec['id'], 'name': spec['name'], 'canonical_name': spec['name'],
                           'title': spec['title'], 'description': spec['description'],
                           'deliverable': spec.get('deliverable', ''),
                           'topic': spec['topic'], 'kind': 'task-skill', 'scope': 'public',
                           'document_ids': [doc['id'] for doc in refs],
                           'references': [{'id': doc['id'], 'filename': doc['filename'], 'title': doc['title']} for doc in refs],
                           'path': 'skills/' + spec['name'] + '/SKILL.md',
                           'text': path.read_text(encoding='utf-8')})
        deliverables = {skill['name']: skill['deliverable'] for skill in skills}
        return skills + [dict(skill, deliverable=deliverables.get(skill['name'], ''))
                         for skill in self._private_skills()]

    def _private_skills(self):
        entries = []
        catalog_root = Path(__file__).resolve().parents[1] / 'skills'
        checklist_ids = _mind_map_checklist_ids(self._index['documents'])
        for skill in self._index['skills']:
            entry = dict(skill, scope='private', text=_latest_private_skill_text(skill, catalog_root))
            if skill.get('kind') == 'task-skill':
                entry['id'] = 'private-' + skill['id']
                if skill['id'] in MIND_MAP_SKILL_GUIDANCE and not checklist_ids.isdisjoint(skill['document_ids']):
                    path = catalog_root / ('director-' + skill['id']) / 'SKILL.md'
                    body = entry['text'].partition(PRIVATE_SOURCE_REFERENCES)[0].rstrip()
                    if path.is_file() and body == path.read_text(encoding='utf-8').rstrip():
                        entry['text'] = _with_mind_map_guidance(skill['id'], entry['text'], skill['document_ids'], checklist_ids)
            if entry['text'] != skill['text']:
                entry['description'] = _skill_description(entry['text']) or skill['description']
                if skill.get('kind') == 'topic-guide':
                    entry['title'] = TOPIC_SKILL_METADATA[skill['id']][0]
            reference_ids = set(skill['document_ids'])
            entry['references'] = [{'id': doc['id'], 'filename': doc['filename'], 'title': doc['title']}
                                   for doc in self._index['documents'] if doc['id'] in reference_ids]
            entries.append(entry)
        return entries

    def private_chat_skills(self):
        with self.lock:
            self._refresh()
            return [{'id': skill['id'], 'title': skill['title']} for skill in self._all_skills()
                    if skill['scope'] == 'private']

    def private_skill_guidance(self, identity):
        with self.lock:
            self._refresh()
            skill = next((entry for entry in self._all_skills()
                          if entry['scope'] == 'private' and entry['id'] == identity), None)
            if skill is None:
                raise ValueError('Choose an available production skill.')
            guidance, heading, _ = skill['text'].partition(PRIVATE_SOURCE_REFERENCES)
            if not heading:
                raise ValueError('Re-import the source folders to update this private skill before using it in chat.')
            return guidance.rstrip()

    def verify(self):
        with self.lock:
            failures = []
            docs = self._index['documents']
            for doc in docs:
                path = self.root / doc['stored_file']
                if not path.is_file() or _hash(path) != doc['sha256']:
                    failures.append(doc['id'])
            return {'ok': not failures and not self._index.get('import_errors'), 'documents': len(docs),
                    'unique_files': len({doc['stored_file'] for doc in docs}),
                    'bytes': sum(doc['bytes'] for doc in {d['stored_file']: d for d in docs}.values()),
                    'failures': failures, 'import_errors': self._index.get('import_errors', []),
                    'skills': len(self._index['skills']), 'imported_at': self._index['imported_at']}

    def _public_doc(self, doc, full=False):
        result = {k: v for k, v in doc.items() if k not in {'text', 'stored_file', 'working_edition'}}
        result['url'] = '/knowledge-files/' + doc['id']
        result['excerpt'] = doc['text'][:280]
        if full:
            result['text'] = doc['text']
            result['working_edition'] = doc.get('working_edition')
        return result

    def _document_window(self, doc, raw_line):
        try:
            line = int(raw_line)
        except (TypeError, ValueError):
            raise ValueError('Source line must be an integer.') from None
        result = self._public_doc(doc)
        identity, text = doc['id'], doc['text']
        if identity not in self._line_offsets:
            self._line_offsets[identity] = [0] + [match.end() for match in re.finditer(r'\n(?!\Z)', text)]
        offsets = self._line_offsets[identity]
        line = min(len(offsets), max(1, line))
        first = max(0, line - 21)
        last = min(len(offsets), line + 20)
        target_end = offsets[line] if line < len(offsets) else len(text)
        end = offsets[last] if last < len(offsets) else len(text)
        while first < line - 1 and end - offsets[first] > 64_000:
            first += 1
        while last > line and end - offsets[first] > 64_000:
            last -= 1
            end = offsets[last]
        end = min(end, offsets[first] + 64_000)
        section = text[offsets[first]:end]
        return dict(result, text=section, text_line=line, text_start_line=first + 1, text_end_line=last,
                    line_count=len(offsets), text_truncated=target_end > end)

    def _matches(self, doc, terms):
        identity = doc['id']
        if identity not in self._search_text:
            notes = ' '.join(str(value) for value in (doc.get('visual_notes') or {}).values())
            self._search_text[identity] = f"{doc['title']} {doc['relative_path']} {doc['text']} {notes}".casefold()
        searchable = self._search_text[identity]
        return all(term in searchable for term in terms)

    def relevance(self, payload):
        weighted, links, topic = shot_inputs(payload)
        if topic and topic not in TOPICS:
            raise ValueError('Choose a production topic.')
        if not (weighted or links or topic):
            return {'references': [], 'skills': []}
        with self._relevance_lock:
            with self.lock:
                self._refresh()
                index = self._index
                cached_index, matcher = self._relevance_cache
                skills = self._all_skills() if cached_index is not index else None
            if skills is not None:
                matcher = ShotRelevance(index['documents'], skills)
                with self.lock:
                    if self._index is index:
                        self._relevance_cache = (index, matcher)
        return matcher.find(weighted, links, topic)

    def handle(self, method: str, path: str, payload: dict | None = None):
        parsed = urlsplit(path)
        endpoint = parsed.path.rstrip('/')
        params = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        params.update(payload or {})
        if method.upper() == 'POST' and endpoint == RELEVANCE_PATH:
            return self.relevance(params)
        with self.lock:
            self._refresh()
            if method.upper() != 'GET':
                raise ValueError('Knowledge API is read-only. Use the desktop importer or local CLI.')
            if endpoint == '/api/knowledge/status':
                docs = self._index['documents']
                skills = self._all_skills()
                return {'documents': len(docs), 'skills': len(skills),
                        'private_skills': len(self._index['skills']),
                        'bundled_skills': sum(skill['scope'] == 'public' for skill in skills),
                        'images': sum(doc['type'] == 'image' for doc in docs),
                        'collections': sorted({doc['collection'] for doc in docs}),
                        'imported_at': self._index['imported_at'], 'private': True,
                        'data_directory': str(self.root), 'import_errors': self._index.get('import_errors', [])}
            if endpoint == '/api/knowledge/topics':
                return {'topics': [{'id': key, 'title': title, 'guidance': guidance,
                                    'count': sum(key in doc['topics'] for doc in self._index['documents'])}
                                   for key, (title, _, guidance) in TOPICS.items()]}
            if endpoint == '/api/knowledge/skills':
                compact = params.get('compact') == '1'
                exclude = {'text', 'references', 'document_ids', 'path'} if compact else {'text'}
                skills = [{k: v for k, v in skill.items() if k not in exclude} for skill in self._all_skills()]
                if compact:
                    for summary, skill in zip(skills, self._all_skills()):
                        summary['reference_count'] = len(skill['document_ids'])
                return {'skills': skills,
                        'topics': [{'id': key, 'title': value[0]} for key, value in TOPICS.items()]}
            if endpoint.startswith('/api/knowledge/skills/'):
                identity = unquote(endpoint.rsplit('/', 1)[-1])
                return next((dict(skill) for skill in self._all_skills() if skill['id'] == identity or skill['name'] == identity), None)
            if endpoint.startswith('/api/knowledge/documents/'):
                identity = unquote(endpoint.rsplit('/', 1)[-1])
                doc = self._document_ids.get(identity)
                if doc is None:
                    return None
                if params.get('line') is not None and doc['type'] == 'text':
                    return self._document_window(doc, params['line'])
                return self._public_doc(doc, True)
            if endpoint != '/api/knowledge':
                return None
            docs = self._index['documents']
            matches = docs
            for key in ('collection', 'category', 'type'):
                if params.get(key):
                    matches = [doc for doc in matches if doc[key] == params[key]]
            if params.get('topic'):
                matches = [doc for doc in matches if params['topic'] in doc['topics']]
            terms = str(params.get('q', '')).casefold().split()
            if terms:
                matches = [doc for doc in matches if self._matches(doc, terms)]
            try:
                page = max(1, int(params.get('page', 1)))
                page_size = min(100, max(1, int(params.get('page_size', 50))))
            except (TypeError, ValueError):
                raise ValueError('page and page_size must be integers.') from None
            start = (page - 1) * page_size
            return {'documents': [self._public_doc(doc) for doc in matches[start:start + page_size]],
                    'total': len(matches), 'page': page, 'page_size': page_size,
                    'facets': {key: sorted({doc[key] for doc in docs}) for key in ('collection', 'category', 'type')},
                    'topics': [{'id': key, 'title': value[0]} for key, value in TOPICS.items()]}

    def file(self, path: str):
        """Resolve only an indexed opaque ID; arbitrary filesystem paths never work."""
        identity = unquote(urlsplit(path).path).removeprefix('/knowledge-files/')
        with self.lock:
            self._refresh()
            doc = self._document_ids.get(identity)
            if not doc:
                return None
            target = (self.root / doc['stored_file']).resolve()
            if not target.is_relative_to(self.root) or not target.is_file():
                return None
            return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['import', 'verify'])
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'userdata')
    parser.add_argument('--source', action='append', default=[], type=Path)
    args = parser.parse_args(argv)
    knowledge = Knowledge(args.data_dir)
    result = knowledge.import_sources(args.source) if args.command == 'import' else knowledge.verify()
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
