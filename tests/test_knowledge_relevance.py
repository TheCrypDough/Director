import csv
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from director.knowledge import Knowledge, RELEVANCE_PATH
from test_export_inbox_flow import LOOPBACK, request_json, running_workspace


FIELDS = ('Checklist key', 'Kind', 'Label', 'Family', 'Variant or context', 'Source file', 'Source line',
          'Exact source line', 'Audit excerpt', 'Status', 'Evidence for checklist key', 'Related reference',
          'Evidence details')


class ShotRelevanceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = root / 'userdata'
        self.audit = root / 'Director Mind Map Shot Audit'
        self.audit.mkdir()
        self.knowledge = Knowledge(self.workspace)

    def write_register(self, entries):
        path = self.audit / 'Source Occurrences.csv'
        with path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(FIELDS)
            writer.writerows(entries)

    def relevance(self, **payload):
        return self.knowledge.handle('POST', RELEVANCE_PATH, payload)

    def document(self, identity, query=''):
        return self.knowledge.handle('GET', f'/api/knowledge/documents/{identity}{query}')

    def test_exact_local_evidence_outranks_metadata_and_preserves_provenance(self):
        self.write_register([
            ('camera-1', 'still', 'Low angle comparison', 'Angles', '', 'comparison.md', '9',
             'A low-angle dolly zoom\nwith a foreground cue.', '', 'pending', '', '/media/fixture-shot', ''),
            ('lens-2', 'still', 'Split diopter reflection', 'Lenses', '', 'optics.md', '23',
             'Split diopter aligns the reflection and stairwell in focus.', '', 'example available',
             'http://127.0.0.1:7123/media/fixture-shot', '', ''),
            ('excluded-3', 'excluded', 'Low-angle dolly zoom', 'Motion', '', 'prompt.md', '2',
             'Do not use a dolly zoom.', '', 'excluded', '/media/fixture-shot', '', ''),
            ('external-4', 'still', 'Unrelated remote clip', 'External', '', 'web.md', '45',
             '', '', 'example available', 'https://outside.invalid/media/fixture-shot', '', ''),
        ])
        self.knowledge.import_sources([self.audit])
        matches = self.relevance(shot={'id': 'fixture-shot', 'title': 'Low-angle dolly zoom'})['references']
        self.assertEqual([item['checklist_key'] for item in matches], ['lens-2', 'camera-1'])
        self.assertEqual([item['match_type'] for item in matches], ['linked_evidence', 'linked_reference'])
        citation = matches[0]
        self.assertEqual((citation['source_file'], citation['source_line'], citation['line']), ('optics.md', '23', 4))
        self.assertEqual(citation['status'], 'example available')
        self.assertIn('reflection and stairwell', citation['excerpt'])
        self.assertEqual(citation['url'], f"#book?document={citation['document_id']}&line=4")
        preview = self.document(citation['document_id'], '?line=4')
        self.assertEqual(preview['text_line'], 4)
        self.assertIn('lens-2,still', preview['text'].split('\n')[4 - preview['text_start_line']])

    def test_clip_timestamp_and_related_evidence_are_distinct(self):
        clip = '/clips/' + 'a' * 32 + '.mp4'
        self.write_register([
            ('motion-a', 'motion', 'Rack focus from near to far', '', '', 'motion.md', '83',
             'Focus shifts from near to far.', '', 'example available', clip + '#t=3.5,8', '', ''),
            ('motion-b', 'motion', 'Low-angle tracking', '', '', 'motion.md', '102',
             '', '', 'pending', '', clip + '#t=1,2', ''),
            ('motion-c', 'motion', 'Follow movement', '', '', 'motion.md', '122',
             '', '', 'example available', clip + '#t=9,10', '', ''),
            ('motion-d', 'motion', 'Reverse angle', '', '', 'motion.md', '127',
             '', '', 'example available', clip + '#t=3.50', '', ''),
        ])
        self.knowledge.import_sources([self.audit])
        result = self.relevance(shot={'clip_url': clip + '#t=3.5,8'})
        self.assertEqual([(i['checklist_key'], i['match_type']) for i in result['references']],
                         [('motion-a', 'linked_evidence'), ('motion-b', 'linked_reference'),
                          ('motion-c', 'linked_reference'), ('motion-d', 'linked_reference')])
        self.assertEqual(result['skills'][0]['id'], 'lens-focus-plan')
        open_ended = self.relevance(shot={'clip_url': clip + '#t=3.5'})['references']
        self.assertEqual((open_ended[0]['checklist_key'], open_ended[0]['match_type']),
                         ('motion-d', 'linked_evidence'))
        self.assertEqual(next(i['match_type'] for i in open_ended if i['checklist_key'] == 'motion-a'),
                         'linked_reference')
        self.assertEqual(self.relevance(shot={'clip_url': 'https://outside.invalid' + clip})['references'], [])

    def test_register_parse_limit_retains_other_recommendations_and_the_original(self):
        self.write_register([
            ('camera-1', 'still', 'Amber split diopter', '', '', 'camera.md', '9',
             'The split diopter retains focus across the frame.', '', 'example available', '/media/fixture-shot', '', ''),
            ('camera-2', 'still', 'Optics', '', '', 'camera.md', '12',
             'long text ' * 15_000, '', 'pending', '', '', ''),
        ])
        (self.audit / 'Optics notes.md').write_text('# Optics notes\nUse a split diopter for layered composition.\n',
                                                  encoding='utf-8')
        self.assertTrue(self.knowledge.import_sources([self.audit])['ok'])
        result = self.relevance(shot={'id': 'fixture-shot', 'title': 'Split diopter'})
        self.assertIn('could not be fully searched', result['notice'])
        self.assertEqual(result['references'][0]['checklist_key'], 'camera-1')
        self.assertTrue(any(r['document_title'] == 'Optics notes' for r in result['references']))
        self.assertEqual(result['skills'][0]['id'], 'lens-focus-plan')
        register = self.document(result['references'][0]['document_id'])
        self.assertIn('long text ' * 15_000, register['text'])

    def test_unlinked_note_matches_body_and_uses_readable_link_text(self):
        note = self.audit / 'Notes.md'
        note.write_text('# Reference notes\n## Blue hour lens\nBackground context.\n'
                        'Plan a blue hour shot with the [lantern table](/media/still-8) in depth of field.\n',
                        encoding='utf-8')
        self.knowledge.import_sources([self.audit])
        reference, = self.relevance(shot={'title': 'Blue hour lens'})['references']
        self.assertEqual(reference['line'], 4)
        self.assertIn('the lantern table in depth of field', reference['excerpt'])
        self.assertNotIn('/media/', reference['excerpt'])

    def test_fresh_workspace_returns_specific_bundled_skill_without_references(self):
        self.assertEqual(self.relevance(), {'references': [], 'skills': []})
        self.assertEqual(self.relevance(shot={'description': 'xyylamzz'})['skills'], [])
        result = self.relevance(shot={'title': 'Split diopter and rack focus'})
        self.assertEqual(result['references'], [])
        skill = result['skills'][0]
        self.assertEqual((skill['name'], skill['scope']), ('director-lens-focus-plan', 'public'))
        self.assertIn('diopter', skill['matched_terms'])
        self.assertTrue(skill['deliverable'])
        self.assertNotIn('text', skill)
        self.assertNotIn('document_ids', skill)

    def test_external_import_refreshes_search_relevance_and_line_window(self):
        note = self.audit / 'Notes.md'
        result = self.relevance(shot={'title': 'Silver diopter'})
        self.assertEqual(result['references'], [])
        note.write_text('# Optics guide\n' + '\n' * 51 + 'Silver diopter is an optical technique.\n' + '\n' * 45,
                        encoding='utf-8')
        importer = Knowledge(self.workspace)
        importer.import_sources([self.audit])
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?q=silver')['total'], 1)
        source = self.relevance(shot={'title': 'Silver diopter'})['references'][0]
        identity = source['document_id']
        self.assertEqual(source['line'], 53)
        window = self.document(identity, '?line=53')
        self.assertIn('Silver diopter', window['text'].split('\n')[20])
        self.assertEqual((window['text_start_line'], window['text_end_line']), (33, 73))
        self.assertGreater(len(self.document(identity)['text']), len(window['text']))
        note.write_text('# Optics guide\nNew test: copper diopter.\n', encoding='utf-8')
        importer.import_sources([self.audit])
        self.assertEqual(self.knowledge.handle('GET', '/api/knowledge?q=silver')['total'], 0)
        self.assertEqual(self.relevance(shot={'title': 'Copper diopter'})['references'][0]['line'], 2)
        self.assertEqual(self.document(identity, '?line=999')['text_line'], 2)
        with self.assertRaisesRegex(ValueError, 'Source line'):
            self.document(identity, '?line=bad')

    def test_line_window_bounds_large_physical_line_and_compact_skill_list(self):
        note = self.audit / 'Notes.md'
        note.write_text('# Guide\n' + 'filming ' * 20_000 + '\nNext line', encoding='utf-8')
        self.knowledge.import_sources([self.audit])
        identity = self.knowledge.handle('GET', '/api/knowledge')['documents'][0]['id']
        window = self.document(identity, '?line=2')
        self.assertEqual(len(window['text']), 64_000)
        self.assertEqual((window['text_start_line'], window['text_end_line']), (2, 2))
        self.assertTrue(window['text_truncated'])
        compact = self.knowledge.handle('GET', '/api/knowledge/skills?compact=1')['skills']
        full = self.knowledge.handle('GET', '/api/knowledge/skills')['skills']
        self.assertEqual([i['id'] for i in compact], [i['id'] for i in full])
        self.assertEqual([i['reference_count'] for i in compact], [len(i['document_ids']) for i in full])
        self.assertNotIn('references', compact[0])

    def test_http_requires_session_and_rejects_invalid_arguments(self):
        with running_workspace(self.workspace) as origin:
            payload = {'shot': {'title': 'Split diopter'}}
            data = request_json(origin, RELEVANCE_PATH, payload, 'POST')
            self.assertEqual(data['skills'][0]['id'], 'lens-focus-plan')
            with self.assertRaises(HTTPError) as error:
                request_json(origin, RELEVANCE_PATH, {'shot': []}, 'POST')
            with error.exception as response:
                self.assertEqual(response.code, 400)
            request = Request(origin + RELEVANCE_PATH, data=json.dumps(payload).encode(),
                              headers={'Content-Type': 'application/json', 'Origin': origin})
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(request, timeout=5)
            with error.exception as response:
                self.assertEqual(response.code, 403)

    def test_http_trailing_slash_has_the_same_size_and_strict_json_rules(self):
        with running_workspace(self.workspace) as origin:
            suffix = RELEVANCE_PATH + '/'
            self.assertEqual(request_json(origin, suffix, {'query': 'Split diopter'}, 'POST')['skills'][0]['id'],
                             'lens-focus-plan')
            token = request_json(origin, '/api/session')['token']
            headers = {'Origin': origin, 'Content-Type': 'application/json', 'X-Director-Token': token}
            duplicate = Request(origin + suffix, data=b'{"query":"rack focus","query":"split diopter"}', headers=headers)
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(duplicate, timeout=5)
            with error.exception as response:
                self.assertEqual(response.code, 400)
            oversized = Request(origin + suffix, method='POST', headers=dict(headers, **{'Content-Length': '16385'}))
            with self.assertRaises(HTTPError) as error:
                LOOPBACK.open(oversized, timeout=5)
            with error.exception as response:
                self.assertEqual(response.code, 413)
