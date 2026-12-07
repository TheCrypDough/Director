import assert from 'node:assert/strict';
import test from 'node:test';
import * as knowledge from '../static/knowledge.js';

const from = 'Shot evidence/Mind Map Shot Checklist.md';
const clip = '/clips/' + 'a'.repeat(32) + '.mp4#t=2,4';

test('legacy Director evidence links use the current workspace routes', () => {
  assert.deepEqual(knowledge.referenceTarget('http://127.0.0.1:7123/media/shot-abcd', from), {
    kind: 'shot', href: '/media/shot-abcd', id: 'shot-abcd',
  });
  assert.deepEqual(knowledge.referenceTarget('http://localhost:7123' + clip, from), {
    kind: 'clip', href: clip, video: true,
  });
  assert.deepEqual(knowledge.referenceTarget('/#library?collection=all&tag=Mind+Map', from), {
    kind: 'library', href: '#library?collection=all&tag=Mind+Map',
  });
});

test('companion paths resolve relative to the imported source folder', () => {
  assert.deepEqual(knowledge.referenceTarget('Source%20Occurrences.csv', from), {
    kind: 'document', path: 'Shot evidence/Source Occurrences.csv',
  });
  assert.deepEqual(knowledge.referenceTarget('../Evidence/Other%20Map.md', from), {
    kind: 'document', path: 'Evidence/Other Map.md',
  });
});

test('link activation excludes external URLs and unapproved local destinations', () => {
  const unsafe = [
    'https://example.com/media/shot-abcd', '//127.0.0.1:7123/media/shot-abcd',
    'http://127.0.0.1:7123@outside.example/media/shot-abcd',
    'http://127.0.0.1:7123/api/session', '/media/../api/session',
    '/media/shot-abcd?secret=yes', '/#film?collection=all', '/clips/fake.mp4',
    'javascript:alert(1)', 'file:///private/map.csv', '../../private.csv',
    'C:\\private.csv', '%2Fprivate.csv', 'nested%5Cprivate.csv',
    'Source%ZZ.csv', 'Mind%20Map%20Shot%20Checklist.md',
  ];
  for (const url of unsafe) assert.equal(knowledge.referenceTarget(url, from), null, url);
});

test('large plain-text previews preserve complete rows within bounded pages', () => {
  const row = 'camera,' + 'wide frame '.repeat(30) + '\r\n';
  const text = 'shot,description\r\n' + row.repeat(22_000) + 'last,closing frame';
  const offsets = knowledge.textPageOffsets(text);
  assert.equal(offsets[0], 0);
  assert.equal(offsets.at(-1), text.length);
  assert.ok(offsets.length > 75);
  for (let i = 1; i < offsets.length; i++) {
    assert.ok(offsets[i] > offsets[i - 1]);
    assert.ok(offsets[i] - offsets[i - 1] <= 80_000);
    if (i !== offsets.length - 1) assert.equal(text.slice(offsets[i] - 2, offsets[i]), '\r\n');
  }
});

test('oversized rows use hard breaks without splitting a character or CRLF', () => {
  const boundary = 'a'.repeat(79_999);
  for (const pair of ['🎬', '\r\n']) {
    const text = boundary + pair + 'tail';
    assert.deepEqual(knowledge.textPageOffsets(text), [0, boundary.length, text.length]);
  }
  const longRow = 'a'.repeat(160_001);
  assert.deepEqual(knowledge.textPageOffsets(longRow), [0, 80_000, 160_000, 160_001]);
});

test('large Markdown previews keep a timed link whole across a long row', () => {
  const prefix = 'a'.repeat(79_995);
  const text = prefix + `[Play the clip](${clip})` + 'tail';
  assert.deepEqual(knowledge.textPageOffsets(text, true), [0, prefix.length, text.length]);
});

test('outline offsets use physical lines and preserve interior whitespace', () => {
  const title = 'Breakdown' + ' '.repeat(4000) + 'for the next scene';
  const text = '# Tracking notes\r\n[Open\u2028# In label\u2029continued](/media/shot-123)\r\n## ' + title + ' ##\r\n';
  assert.deepEqual(knowledge.documentSections(text), [
    {title: 'Tracking notes', offset: 0}, {title, offset: text.indexOf('## Breakdown')},
  ]);
});
