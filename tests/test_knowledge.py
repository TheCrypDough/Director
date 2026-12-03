import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from director.chat import Conversations
from director.knowledge import Knowledge, LEGACY_SKILL_BODIES, PRIVATE_SOURCE_REFERENCES


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'private-production'
        self.source.mkdir()
        self.reference = self.source / 'camera.md'
        self.reference.write_bytes(b'\xef\xbb\xbf# Camera guide\r\nLens composition\r\n\r\n## Private section\r\nA unique fulltext phrase: amber dolly.\r\n<script>alert(1)</script>\r\n')
        (self.source / 'duplicate.md').write_bytes(self.reference.read_bytes())
        (self.source / 'map.png').write_bytes(b'\x89PNG\r\n\x1a\nexample fixture bytes')
        (self.source / 'opaque.bin').write_bytes(bytes(range(256)))
        self.knowledge = Knowledge(self.base / 'userdata')

    def test_private_topic_upgrade_preserves_refs_and_custom_editions(self):
        self.knowledge.import_sources([self.source])
        index_path = self.knowledge.index_path
        before = index_path.read_bytes()
        skill = next(item for item in self.knowledge._index['skills'] if item['id'] == 'cinematography')
        _, _, refs = skill['text'].partition(PRIVATE_SOURCE_REFERENCES)
        legacy = '# Historical guide\n\nUse the older generic checklist.'
        skill['text'] = legacy + '\n' + PRIVATE_SOURCE_REFERENCES + refs
        skill['title'] = 'Legacy title'
        skill['description'] = 'Legacy description'
        digests = {skill['name']: hashlib.sha256(legacy.encode()).hexdigest()}
        with patch.dict(LEGACY_SKILL_BODIES, digests):
            upgraded = next(item for item in self.knowledge._private_skills() if item['id'] == 'cinematography')
            self.assertEqual(upgraded['title'], 'Camera Placement and Focus')
            self.assertIn('Use to select camera distance', upgraded['description'])
            self.assertIn(PRIVATE_SOURCE_REFERENCES + refs, upgraded['text'])
            self.assertIn(legacy, skill['text'])
            self.assertEqual(index_path.read_bytes(), before)
            skill['text'] = skill['text'].replace('older generic checklist', 'my approved checklist')
            custom = next(item for item in self.knowledge._private_skills() if item['id'] == 'cinematography')
            self.assertEqual(custom['title'], 'Legacy title')
            self.assertEqual(custom['text'], skill['text'])

    def test_lossless_import_all_files_and_restart(self):
        original = self.reference.read_bytes()
        result = self.knowledge.import_sources([self.source])
        self.assertTrue(result['ok'])
        self.assertEqual(result['documents'], 4)
        self.assertEqual(result['unique_files'], 3)
        self.assertEqual(self.reference.read_bytes(), original)
        library = Knowledge(self.base / 'userdata')
        docs = library.handle('GET', '/api/knowledge')['documents']
        for doc in docs:
            copied = library.file(doc['url']).read_bytes()
            self.assertEqual(hashlib.sha256(copied).hexdigest(), doc['sha256'])
            self.assertEqual(copied, Path(doc['original_path']).read_bytes())
        self.assertTrue(library.verify()['ok'])

    def test_full_content_search_filters_and_detail(self):
        self.knowledge.import_sources([self.source])
        results = self.knowledge.handle('GET', '/api/knowledge?q=amber+dolly&type=text&topic=cinematography&page_size=1')
        self.assertEqual(results['total'], 2)
        self.assertEqual(len(results['documents']), 1)
        second = self.knowledge.handle('GET', '/api/knowledge?q=amber+dolly&page_size=1&page=2')
        self.assertNotEqual(results['documents'][0]['id'], second['documents'][0]['id'])
        doc = self.knowledge.handle('GET', '/api/knowledge/documents/' + results['documents'][0]['id'])
        self.assertIn('<script>alert(1)</script>', doc['text'])
        self.assertEqual(doc['headings'], ['Camera guide', 'Private section'])
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?type=file')['total'], 1)
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?type=image')['total'], 1)

    def test_private_skills_reference_canonical_verified_files(self):
        self.knowledge.import_sources([self.source])
        skills = self.knowledge.handle('GET', '/api/knowledge/skills')['skills']
        skill = next(item for item in skills if item['id'] == 'cinematography')
        detail = self.knowledge.handle('GET', '/api/knowledge/skills/cinematography')
        self.assertEqual(Path(skill['path']).read_text(encoding='utf-8'), detail['text'])
        self.assertIn('name: director-cinematography', detail['text'])
        self.assertIn('SHA-256', detail['text'])
        for identity in detail['document_ids']:
            self.assertIsNotNone(self.knowledge.handle('GET', '/api/knowledge/documents/' + identity))

    def test_paths_and_mutations_are_rejected(self):
        self.knowledge.import_sources([self.source])
        for path in ['/knowledge-files/../../index.json', '/knowledge-files/%2e%2e%2findex.json', str(self.reference), '/knowledge-files/index.json']:
            self.assertIsNone(self.knowledge.file(path))
        self.assertIsNone(self.knowledge.handle('GET', '/api/knowledge/documents/missing'))
        self.assertIsNone(self.knowledge.handle('GET', '/api/knowledge/missing'))
        with self.assertRaises(ValueError):
            self.knowledge.handle('POST', '/api/knowledge', {'source': str(self.source)})
        with self.assertRaises(ValueError):
            self.knowledge.import_sources([self.base])

    def test_repeat_import_preserves_inventory_and_source_changes(self):
        self.knowledge.import_sources([self.source])
        old = self.knowledge.handle('GET', '/api/knowledge?q=amber')['documents'][0]
        old_blob = self.knowledge.file(old['url'])
        self.knowledge.import_sources([self.source])
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge/status')['documents'], 4)
        self.reference.write_text('# Updated camera\nA new lens choice.', encoding='utf-8')
        self.knowledge.import_sources([self.source])
        self.assertTrue(old_blob.exists())
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?q=new+lens')['total'], 1)
        self.assertTrue(self.knowledge.verify()['ok'])

    def test_corrupt_import_is_detected(self):
        self.knowledge.import_sources([self.source])
        doc = self.knowledge.handle('GET', '/api/knowledge')['documents'][0]
        self.knowledge.file(doc['url']).write_bytes(b'corrupted')
        self.assertFalse(self.knowledge.verify()['ok'])
        self.knowledge.import_sources([self.source])
        self.assertTrue(self.knowledge.verify()['ok'])

    def test_refresh_preserves_other_collections(self):
        self.knowledge.import_sources([self.source])
        other = self.base / 'other'
        other.mkdir()
        (other / 'sound.md').write_text('# Sound\nAcoustic world identity.', encoding='utf-8')
        self.knowledge.import_sources([other])
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge/status')['documents'], 5)
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?collection=other')['total'], 1)

    def test_bundled_skills_work_without_private_imports(self):
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge')['total'], 0)
        skills = self.knowledge.handle('GET', '/api/knowledge/skills')['skills']
        self.assertEqual(len(skills), 27)
        self.assertTrue(all(skill['scope'] == 'public' for skill in skills))
        self.assertTrue(all(not skill['document_ids'] for skill in skills))
        for skill in skills:
            detail = self.knowledge.handle('GET', '/api/knowledge/skills/' + skill['id'])
            self.assertEqual(detail['canonical_name'], skill['name'])
            self.assertEqual(detail['text'], (Path(__file__).resolve().parents[1] / skill['path']).read_text(encoding='utf-8'))

    def test_every_private_edition_has_a_browsable_detail_and_chat_choice(self):
        imported = self.knowledge.import_sources([self.source])
        skills = self.knowledge.handle('GET', '/api/knowledge/skills')['skills']
        private = [skill for skill in skills if skill['scope'] == 'private']
        self.assertEqual(imported['skills'], len(private))
        self.assertEqual(len(skills), len({skill['id'] for skill in skills}))
        self.assertEqual({skill['id'] for skill in private},
                         {skill['id'] for skill in self.knowledge.private_chat_skills()})
        public = self.knowledge.handle('GET', '/api/knowledge/skills/lens-focus-plan')
        edition = self.knowledge.handle('GET', '/api/knowledge/skills/private-lens-focus-plan')
        self.assertEqual('public', public['scope'])
        self.assertEqual('private', edition['scope'])
        self.assertEqual(Path(edition['path']).read_text(encoding='utf-8'), edition['text'])
        self.assertIn('## Private source references', edition['text'])
        self.assertEqual(public['document_ids'], edition['document_ids'])

    def test_private_chat_requires_consent_and_only_sends_selected_guidance(self):
        self.knowledge.import_sources([self.source])
        studio = Mock()
        sent = []

        def studio_response(method, path, payload):
            if method == 'POST':
                sent.append(payload)
                return {'job': {'id': 'fixture-job'}}
            if '/jobs/' in path:
                return {'job': {'status': 'completed', 'result': {'answer': 'Fixture response'}}}
            return {}

        studio.handle.side_effect = studio_response
        chat = Conversations(self.knowledge.root.parent, studio, self.knowledge)
        selected = 'private-lens-focus-plan'
        request = {'question': 'Choose the camera lens.', 'skill': selected, 'host': 'codex', 'confirm': True}
        with self.assertRaisesRegex(ValueError, 'Confirm that the selected private skill'):
            chat.handle('POST', 'fixture-board', request)
        self.assertEqual([], sent)
        chat.handle('POST', 'fixture-board', dict(request, confirm_private_skill=True))
        message = sent[0]['messages'][-1]['content']
        self.assertIn(self.knowledge.private_skill_guidance(selected), message)
        self.assertNotIn('Private source references', message)
        self.assertNotIn('camera.md', message)
        self.assertNotIn('amber dolly', message)
        self.assertNotIn(hashlib.sha256(self.reference.read_bytes()).hexdigest(), message)

    def test_private_storyboard_chat_uses_curated_audit_guidance(self):
        audit = self._storyboard_audit()
        self.knowledge.import_sources([audit])
        listing = '/api/knowledge/skills/'
        public = self.knowledge.handle('GET', listing + 'storyboard-shotlist')
        private = self.knowledge.handle('GET', listing + 'private-storyboard-shotlist')
        heading = '## Review Mind Map evidence'
        self.assertNotIn(heading, public['text'])
        self.assertIn(heading, private['text'])
        self.assertEqual(Path(private['path']).read_text(encoding='utf-8'), private['text'])

        studio = Mock()
        sent = []

        def studio_response(method, path, payload):
            if method == 'POST':
                sent.append(payload)
                return {'job': {'id': 'fixture-job'}}
            if '/jobs/' in path:
                return {'job': {'status': 'completed', 'result': {'answer': 'Fixture response'}}}
            return {}

        studio.handle.side_effect = studio_response
        chat = Conversations(self.base / 'userdata', studio, self.knowledge)
        request = {'question': 'Break the arrival into a shot list.', 'host': 'codex', 'confirm': True}
        chat.handle('POST', 'public-board', dict(request, skill='director-storyboard-shotlist'))
        private_request = dict(request, skill='private-storyboard-shotlist')
        with self.assertRaisesRegex(ValueError, 'Confirm that the selected private skill'):
            chat.handle('POST', 'private-board', private_request)
        self.assertEqual(len(sent), 1)
        chat.handle('POST', 'private-board', dict(private_request, confirm_private_skill=True))
        public_prompt, private_prompt = (payload['messages'][-1]['content'] for payload in sent)
        self.assertNotIn(heading, public_prompt)
        self.assertIn(heading, private_prompt)
        self.assertIn('related study', private_prompt)
        self.assertIn('specific missing evidence', private_prompt)
        self.assertNotIn('Private source references', private_prompt)
        self.assertNotIn('Mind Map Shot Checklist.md', private_prompt)
        self.assertNotIn('SYNTHETIC_DO_NOT_SEND', private_prompt)
        digest = hashlib.sha256((audit / 'Mind Map Shot Checklist.md').read_bytes()).hexdigest()
        self.assertNotIn(digest, private_prompt)

    def test_private_continuity_and_delivery_have_distinct_audit_guidance(self):
        self.knowledge.import_sources([self._storyboard_audit()])
        for skill, rule in [
            ('continuity-audit', 'frames immediately before and after the cut'),
            ('delivery-quality-check', 'decoded frame count'),
        ]:
            with self.subTest(skill=skill):
                public = self.knowledge.handle('GET', '/api/knowledge/skills/' + skill)
                private = self.knowledge.handle('GET', '/api/knowledge/skills/private-' + skill)
                self.assertNotIn('## Review Mind Map evidence', public['text'])
                self.assertIn(rule, private['text'])
                guidance = self.knowledge.private_skill_guidance('private-' + skill)
                self.assertIn(rule, guidance)
                self.assertNotIn('SYNTHETIC_DO_NOT_SEND', guidance)
                self.assertNotIn('Source Occurrences.csv', guidance)

    def test_named_checklist_and_register_without_expected_columns_do_not_add_guidance(self):
        audit = self._storyboard_audit()
        (audit / 'Source Occurrences.csv').write_text(
            'Unrelated column\nSYNTHETIC_DO_NOT_SEND\n', encoding='utf-8')
        self.knowledge.import_sources([audit])
        guidance = self.knowledge.private_skill_guidance('private-storyboard-shotlist')
        self.assertNotIn('## Review Mind Map evidence', guidance)

    def test_preexisting_private_storyboard_uses_audit_guidance_without_reimport(self):
        self.knowledge.import_sources([self._storyboard_audit()])
        index_path = self.knowledge.index_path
        index = json.loads(index_path.read_text(encoding='utf-8'))
        edition = next(skill for skill in index['skills'] if skill['id'] == 'storyboard-shotlist')
        skill_path = Path(edition['path'])
        public = self.knowledge.handle('GET', '/api/knowledge/skills/storyboard-shotlist')['text']
        _, delimiter, references = edition['text'].partition('\n## Private source references\n')
        edition['text'] = public + delimiter + references
        skill_path.write_text(edition['text'], encoding='utf-8')
        index_path.write_text(json.dumps(index), encoding='utf-8')
        before = index_path.read_bytes(), skill_path.read_bytes()

        reopened = Knowledge(self.base / 'userdata')
        guidance = reopened.private_skill_guidance('private-storyboard-shotlist')
        self.assertIn('## Review Mind Map evidence', guidance)
        self.assertEqual(guidance.count('## Review Mind Map evidence'), 1)
        self.assertNotIn('related study', reopened.private_skill_guidance('production'))
        self.assertEqual((index_path.read_bytes(), skill_path.read_bytes()), before)

    def test_custom_private_storyboard_stays_exact_with_checklist_available(self):
        self.knowledge.import_sources([self._storyboard_audit()])
        skill = next(item for item in self.knowledge._index['skills'] if item['id'] == 'storyboard-shotlist')
        _, heading, refs = skill['text'].partition(PRIVATE_SOURCE_REFERENCES)
        skill['text'] = '# My storyboard checklist\n\nUse my continuity notes.\n' + heading + refs
        entry = next(item for item in self.knowledge._private_skills() if item['id'] == 'private-storyboard-shotlist')
        self.assertEqual(entry['text'], skill['text'])

    def _storyboard_audit(self):
        folder = self.base / 'Director Mind Map Shot Audit'
        folder.mkdir(exist_ok=True)
        (folder / 'Mind Map Shot Checklist.md').write_text(
            '# Mind Map Shot Checklist\n\n## Coverage\n\n## Source inventory\n\n## Checklist\n\n'
            '### Stills and visual variants\n\n### Motion, focus, and playback\n\n'
            '### Sequences and worked scenes\n\n## Planning guidance and exclusions\n\n'
            'Continuity and delivery. SYNTHETIC_DO_NOT_SEND\n', encoding='utf-8')
        (folder / 'Source Occurrences.csv').write_text(
            '"Checklist key","Kind","Label","Family","Variant or context","Source file","Source line",'
            '"Exact source line","Audit excerpt","Audit input","Status","Evidence for checklist key",'
            '"Related reference","Evidence details"\n', encoding='utf-8')
        return folder

    def test_running_instance_observes_external_import_and_working_editions(self):
        external = Knowledge(self.base / 'userdata')
        external.import_sources([self.source])
        docs = self.knowledge.handle('GET', '/api/knowledge')['documents']
        self.assertEqual(len(docs), 4)
        detail = self.knowledge.handle('GET', '/api/knowledge/documents/' + docs[0]['id'])
        self.assertTrue(Path(detail['working_edition']['path']).is_file())
        self.assertIn(detail['sha256'], detail['working_edition']['text'])
        self.assertEqual(detail['text'], self.reference.read_text(encoding='utf-8-sig'))
        public = self.knowledge.handle('GET', '/api/knowledge/skills/lens-focus-plan')
        self.assertTrue(public['document_ids'])
        self.assertNotIn('## Private source references', public['text'])

    def test_visual_map_annotations_are_searchable_and_do_not_change_bytes(self):
        image = self.source / 'map.png'
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        (self.knowledge.root / 'visual-notes.json').write_text(json.dumps({digest: {'summary': 'A spatial diagram of underwater acoustic perspective.', 'correction': 'Check actual listening context.'}}), encoding='utf-8')
        self.knowledge.import_sources([self.source])
        results = self.knowledge.handle('GET', '/api/knowledge?q=underwater+acoustic')
        self.assertEqual(results['total'], 1)
        self.assertEqual(self.knowledge.file(results['documents'][0]['url']).read_bytes(), image.read_bytes())


if __name__ == '__main__':
    unittest.main()
