import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const host = fileURLToPath(new URL('../tools/gamebrain-host.mjs', import.meta.url));
const source = process.env.DIRECTOR_GAMEBRAIN_TEST_SOURCE || process.env.DIRECTOR_GAMEBRAIN_ROOT;
const gamebrain = source ? resolve(source) : '';
const skip = source ? false : 'Set DIRECTOR_GAMEBRAIN_ROOT to the local GameBrain checkout.';

async function fixture(t) {
  const directory = await mkdtemp(join(tmpdir(), 'director-gamebrain-test-'));
  const stores = [];
  t.after(async () => {
    for (const store of stores) store.close();
    await rm(directory, { recursive: true, force: true });
  });
  const snapshot = await readFile(join(gamebrain, 'fixtures', 'film', 'director', 'sequence.json'), 'utf8');
  const expected = JSON.parse(await readFile(join(gamebrain, 'fixtures', 'film', 'director', 'return.json'), 'utf8'));
  const filename = join(directory, 'studio.sqlite');
  function run(request) {
    const child = spawnSync(process.execPath, [host, gamebrain, directory], { input: JSON.stringify(request), encoding: 'utf8' });
    assert.ifError(child.error);
    assert.ok(child.stdout, child.stderr);
    const result = JSON.parse(child.stdout);
    assert.equal(child.status, result.ok ? 0 : 1, child.stderr);
    return result;
  }
  function runAsync(request) {
    return new Promise((resolveResult, reject) => {
      const child = spawn(process.execPath, [host, gamebrain, directory], { stdio: ['pipe', 'pipe', 'pipe'] });
      let output = '';
      let error = '';
      child.on('error', reject);
      child.stdout.setEncoding('utf8').on('data', data => { output += data; });
      child.stderr.setEncoding('utf8').on('data', data => { error += data; });
      child.on('close', () => {
        if (!output) reject(new Error(error));
        else resolveResult(JSON.parse(output));
      });
      child.stdin.end(JSON.stringify(request));
    });
  }
  function inspect(query) {
    const db = new DatabaseSync(filename, { readOnly: true });
    try {
      return db.prepare(query).all().map(row => ({ ...row }));
    } finally {
      db.close();
    }
  }
  const { openStudio } = await import(pathToFileURL(join(gamebrain, 'src', 'studio-store.mjs')).href);
  const open = () => {
    const store = openStudio(filename, { stateDirectory: directory });
    stores.push(store);
    return store;
  };
  return { directory, filename, snapshot, expected, run, runAsync, inspect, open };
}

test('imports a private native storyboard and returns an immutable A/B/A note after relaunch', { skip }, async t => {
  const { filename, snapshot, expected, run, inspect, open } = await fixture(t);
  assert.equal(run({ action: 'status', snapshot }).status, 'missing');
  assert.equal(existsSync(filename), false);
  assert.equal(run({ action: 'init' }).status, 'ready');
  const first = run({ action: 'import', snapshot });
  assert.equal(first.ok, true, first.error);
  assert.equal(first.projectKind, 'film');
  assert.equal(first.storyboardVersion, 1);
  assert.equal(first.receipt.sha256, expected.sha256);
  assert.deepEqual(first.boundariesMs, [0, 2000, 5000, 6500]);
  assert.equal(first.frameCount, 156);
  assert.match(first.previewReasons[1], /pinned footage for The bell/u);
  assert.equal(first.previewStatus, 'blocked');
  assert.equal(first.storyboardPath, `/studio/projects/${first.projectId}/content/storyboards/${first.storyboardId}/1`);
  assert.notEqual(first.placements[0].nativeShotId, first.placements[2].nativeShotId);

  const studio = open();
  const { projectId, storyboardId } = first;
  const board = studio.storyboards.get(projectId, storyboardId);
  assert.equal(studio.projects()[0].media, 'film');
  assert.deepEqual(board.shots.map(shot => shot.title), ['The lift', 'The bell', 'The lift']);
  assert.equal(studio.storyboards.page(projectId, storyboardId).versions.length, 1);
  assert.throws(() => studio.content.fromStoryboard(projectId, storyboardId, 1), /pinned footage/u);
  assert.equal(studio.missions.list(projectId).length, 0);
  assert.equal(studio.catalog().length, 0);

  const retry = run({ action: 'import', snapshot });
  assert.equal(retry.unchanged, true);
  assert.deepEqual(retry.receipt, first.receipt);
  assert.equal(run({ action: 'status', snapshot }).storyboardPath, first.storyboardPath);
  const { placement, shot, offset, text, note } = expected;
  const review = { action: 'review', snapshot, receipt: first.receipt, placement, shot, offset, text, note };
  for (const bad of [{ text: 'Hold\x00.' }, { text: 'Hold\x0c.' }, { text: '\ud800' },
    { text: '\ufeff\t' }, { text: '🎬'.repeat(751) }, { note: null }]) {
    assert.equal(run({ ...review, ...bad }).code, 'review_text');
  }
  assert.deepEqual(inspect('SELECT body FROM project_brief'), []);
  const returned = run(review);
  assert.equal(returned.frame, 127);
  assert.deepEqual(returned.note, { ...expected, ...first.receipt });
  assert.match(inspect('SELECT body FROM project_brief')[0].body, /source frame 127/u);
  assert.equal(run(review).noteUnchanged, true);
  assert.equal(run({ ...review, text: 'Reused note with different text' }).code, 'note_conflict');
  assert.equal(run({ ...review, offset: 36 }).code, 'review_anchor');
  assert.equal(run({ ...review, shot: 'sh_p7d' }).code, 'review_anchor');
  assert.equal(run({ ...review, receipt: { ...first.receipt, version: 'v_other' } }).code, 'receipt_mismatch');
  assert.equal(inspect('SELECT count(*) n FROM project_brief')[0].n, 1);

  const later = JSON.parse(snapshot);
  later.revision = 'r05';
  later.placements.unshift(later.placements.pop());
  const reordered = JSON.stringify(later);
  const pending = run({ action: 'status', snapshot: reordered });
  assert.equal(pending.status, 'update');
  assert.equal(pending.changes.reordered, true);
  assert.equal(run({ action: 'import', snapshot: reordered }).code, 'stale_version');
  const updated = run({ action: 'import', snapshot: reordered, expectedVersion: pending.storyboardVersion });
  assert.equal(updated.storyboardVersion, 2);
  assert.equal(updated.placements[0].nativeShotId, first.placements[2].nativeShotId);
  const updateReview = run({ ...review, snapshot: reordered, receipt: updated.receipt, note: 'nt_later' });
  assert.equal(updateReview.frame, 7);
  assert.equal(run(review).frame, 127);
  assert.equal(studio.storyboards.page(projectId, storyboardId).versions.length, 2);
});

test('a game cinematic opens in a private native game project and later subsets keep its type', { skip }, async t => {
  const { snapshot, run, open, inspect } = await fixture(t);
  assert.equal(run({ action: 'status', snapshot }).projectKind, null);
  assert.equal(run({ action: 'import', snapshot, projectKind: 'content' }).code, 'invalid_project_kind');
  const cinematic = run({ action: 'import', snapshot, projectKind: 'game' });
  assert.equal(cinematic.ok, true, cinematic.error);
  assert.equal(cinematic.projectKind, 'game');
  assert.equal(cinematic.projectPath, `/studio/projects/${cinematic.projectId}/canvas`);
  assert.equal(run({ action: 'status', snapshot }).projectKind, 'game');
  assert.equal(run({ action: 'import', snapshot }).unchanged, true);
  const conflict = run({ action: 'import', snapshot, projectKind: 'film' });
  assert.equal(conflict.code, 'project_kind_conflict');
  assert.equal(conflict.projectKind, 'game');

  const source = JSON.parse(snapshot);
  const subset = JSON.stringify({ ...source, sequence: 'sq_subset', placements: source.placements.slice(1) });
  const staged = run({ action: 'status', snapshot: subset });
  assert.equal(staged.status, 'missing');
  assert.equal(staged.projectId, cinematic.projectId);
  assert.equal(staged.projectKind, 'game');
  assert.equal(staged.storyboardVersion, null);
  assert.equal(run({ action: 'import', snapshot: subset, projectKind: 'film' }).code, 'project_kind_conflict');
  assert.equal(inspect('SELECT count(*) n FROM storyboard')[0].n, 1);
  const second = run({ action: 'import', snapshot: subset });
  assert.equal(second.projectKind, 'game');
  assert.equal(second.projectId, cinematic.projectId);
  assert.notEqual(second.storyboardId, cinematic.storyboardId);

  const studio = open();
  assert.equal(studio.projects().length, 1);
  assert.equal(studio.projects()[0].media, 'game');
  assert.equal(studio.storyboards.list(cinematic.projectId).length, 2);
  assert.equal(studio.missions.list(cinematic.projectId).length, 0);
  assert.equal(studio.catalog().length, 0);

  const filmSnapshot = JSON.stringify({ ...source, project: 'pr_film',
    placements: [{ ...source.placements[0], title: 'Standalone film' }, ...source.placements.slice(1)] });
  const film = run({ action: 'import', snapshot: filmSnapshot, projectKind: 'film' });
  assert.equal(film.projectKind, 'film');
  assert.notEqual(film.projectId, cinematic.projectId);

  const { createStudioServer } = await import(pathToFileURL(join(gamebrain, 'src', 'studio-server.mjs')).href);
  const accessKey = randomUUID();
  const server = createStudioServer({ store: studio, accessKey, missionDispatch: false });
  server.listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const origin = `http://127.0.0.1:${server.address().port}`;
    const anonymous = await fetch(origin + cinematic.storyboardPath, { redirect: 'manual' });
    assert.equal(anonymous.headers.get('location'), '/studio/sign-in');
    await anonymous.arrayBuffer();
    const signedIn = await fetch(origin + '/studio/sign-in', { method: 'POST', redirect: 'manual', headers: { Origin: origin },
      body: new URLSearchParams({ key: accessKey }) });
    const cookie = signedIn.headers.get('set-cookie')?.split(';')[0];
    await signedIn.arrayBuffer();
    assert.ok(cookie, 'Expected a private GameBrain session.');
    const routes = [[cinematic.projectPath, /The lift/u], [cinematic.storyboardPath, /The bell/u],
      [film.projectPath, /Standalone film/u], [film.storyboardPath, /The bell/u]];
    for (const [path, title] of routes) {
      const page = await fetch(origin + path, { headers: { Cookie: cookie }, redirect: 'manual' });
      assert.equal(page.status, 200, path);
      assert.match(await page.text(), title);
    }
  } finally {
    server.closeAllConnections();
    await new Promise(resolveClose => server.close(resolveClose));
  }
});

test('pending return notes are read-only, restricted to the frozen revision and paged oldest first', { skip }, async t => {
  const { filename, snapshot, expected, run } = await fixture(t);
  const pending = { action: 'pending', snapshot, knownNotes: [] };
  assert.deepEqual(run(pending), { ok: true, notes: [] });
  assert.equal(existsSync(filename), false);
  assert.equal(run({ ...pending, knownNotes: ['invalid ID'] }).code, 'invalid_known_notes');
  assert.equal(run({ ...pending, after: 'invalid cursor' }).code, 'invalid_notes_cursor');
  const first = run({ action: 'import', snapshot });
  assert.equal(first.ok, true, first.error);
  const { placement, shot, offset } = expected;
  const review = { action: 'review', snapshot, receipt: first.receipt, placement, shot, offset, text: 'Review the bell.' };
  const saved = Array.from({ length: 26 }, (_, index) => {
    const note = index === 0 ? 'QA-manual_A' : `nt_saved_${index}`;
    const result = run({ ...review, note, text: 'Review the bell. 🎬\nThen hold.' });
    assert.equal(result.ok, true, result.error);
    return result.note;
  });

  const revised = JSON.stringify({ ...JSON.parse(snapshot), revision: 'r05' });
  assert.deepEqual(run({ ...pending, snapshot: revised }), { ok: true, notes: [] });
  const next = run({ action: 'import', snapshot: revised, expectedVersion: first.storyboardVersion });
  const extra = run({ ...review, snapshot: revised, receipt: next.receipt, note: 'nt_new_cut' }).note;
  const before = await readFile(filename);
  const page = run(pending);
  assert.deepEqual(page.notes, saved.slice(0, 25));
  assert.deepEqual(run({ ...pending, knownNotes: page.notes.map(note => note.note) }).notes, saved.slice(25));
  assert.deepEqual(run({ ...pending, knownNotes: saved.map(note => note.note) }).notes, []);
  assert.deepEqual(run({ ...pending, snapshot: revised }).notes, [extra]);
  const cursorPage = run({ action: 'pending', snapshot, after: null });
  assert.deepEqual(cursorPage, { ok: true, notes: saved.slice(0, 25), after: saved[24].note, more: true });
  assert.deepEqual(run({ action: 'pending', snapshot, after: cursorPage.after }), {
    ok: true, notes: saved.slice(25), after: saved[25].note, more: false,
  });
  assert.deepEqual(run({ action: 'pending', snapshot, after: saved[25].note }), {
    ok: true, notes: [], after: saved[25].note, more: false,
  });
  assert.deepEqual(run({ action: 'pending', snapshot: revised, after: cursorPage.after }), {
    ok: true, notes: [extra], after: extra.note, more: false,
  });
  assert.equal(run({ ...pending, snapshot: snapshot + '\n' }).code, 'revision_conflict');
  assert.deepEqual(await readFile(filename), before);
});

test('overlapping cue changes preserve native edits, media and all stored versions', { skip }, async t => {
  const { snapshot, run, inspect, open } = await fixture(t);
  const first = run({ action: 'import', snapshot });
  assert.equal(first.ok, true, first.error);
  const { projectId, storyboardId } = first;
  const studio = open();
  const asset = studio.library.save(null, { title: 'Synthetic lift take', label: 'Test video' }, {
    id: randomUUID(), filename: 'wide.mp4', kind: 'video', preview: 'video/mp4', size: 1, sha256: 'a'.repeat(64),
  });
  studio.library.pin(projectId, asset.assetId, asset.versionId);
  const native = studio.storyboards.get(projectId, storyboardId);
  studio.storyboards.update(projectId, storyboardId, 'save', native.shots[0].id,
    { ...native.shots[0], expected: '1', videoId: asset.versionId, start: '0', end: '2' });
  const bell = native.shots[1];
  studio.storyboards.update(projectId, storyboardId, 'save', bell.id, { ...bell, expected: '2', notes: 'Local hum.' });
  const latest = run({ action: 'status', snapshot });
  assert.equal(latest.storyboardVersion, 1);
  assert.equal(latest.latestStoryboardVersion, 3);
  assert.equal(latest.latestStoryboardPath, `/studio/projects/${projectId}/content/storyboards/${storyboardId}/3`);
  assert.equal(latest.placements[0].hasFootage, false);
  assert.equal(latest.latestPlacements[0].hasFootage, true);

  const later = JSON.parse(snapshot);
  later.placements[1].sound = 'Director bell.';
  assert.equal(run({ action: 'import', snapshot: JSON.stringify(later) }).code, 'revision_conflict');
  later.revision = 'r05';
  const updated = JSON.stringify(later);
  const before = inspect('SELECT * FROM storyboard_version ORDER BY version');
  const conflict = run({ action: 'status', snapshot: updated });
  assert.equal(conflict.status, 'conflict');
  assert.deepEqual(conflict.conflicts.map(({ placement, field }) => ({ placement, field })),
    [{ placement: 'plc_j4r', field: 'sound' }]);
  assert.equal(run({ action: 'import', snapshot: updated, expectedVersion: 3 }).code, 'import_conflict');
  assert.deepEqual(inspect('SELECT * FROM storyboard_version ORDER BY version'), before);
  assert.equal(inspect('SELECT count(*) n FROM director_bridge_snapshot')[0].n, 1);

  later.placements[1].sound = 'Hold the silence.';
  later.placements[0].picture = 'Wide, with the ceiling visible.';
  const safe = run({ action: 'import', snapshot: JSON.stringify(later), expectedVersion: 3 });
  assert.equal(safe.storyboardVersion, 4);
  const saved = studio.storyboards.get(projectId, storyboardId);
  assert.equal(saved.shots[0].video.id, asset.versionId);
  assert.equal(saved.shots[1].notes, 'Local hum.');
  assert.equal(saved.shots[0].picture, later.placements[0].picture);
});

test('rejected or interrupted work leaves no partial import and exact timing survives retries', { skip }, async t => {
  const { directory, filename, snapshot, run, runAsync, inspect } = await fixture(t);
  const variants = [snapshot.replace('"project"', '"project":"extra","\\u0070roject"'), snapshot.replaceAll('\n', '\r\n'),
    snapshot.replace('"picture":', '"path":"private","picture":')];
  for (const invalid of variants) assert.equal(run({ action: 'import', snapshot: invalid }).code, 'invalid_snapshot');
  assert.equal(existsSync(filename), false);
  const unrelated = join(directory, 'owner-data.txt');
  await writeFile(unrelated, 'User data');
  assert.equal(run({ action: 'init' }).code, 'unsafe_workspace');
  assert.equal(await readFile(unrelated, 'utf8'), 'User data');
  await rm(unrelated);

  assert.equal(run({ action: 'init' }).ok, true);
  const db = new DatabaseSync(filename);
  try {
    db.exec(`CREATE TRIGGER abort_import BEFORE INSERT ON director_bridge_snapshot
      BEGIN SELECT RAISE(ABORT, 'Simulated interruption'); END;`);
    assert.equal(run({ action: 'import', snapshot }).ok, false);
    for (const table of ['project', 'storyboard', 'storyboard_version', 'director_bridge_snapshot', 'director_bridge_placement']) {
      assert.equal(inspect(`SELECT count(*) n FROM ${table}`)[0].n, 0);
    }
    db.exec('DROP TRIGGER abort_import');
  } finally {
    db.close();
  }

  const short = JSON.parse(snapshot);
  for (const item of short.placements) item.frames = 1;
  const first = run({ action: 'import', snapshot: JSON.stringify(short) });
  assert.deepEqual(first.boundariesMs, [0, 42, 83, 125]);
  assert.equal(first.previewReasons.filter(reason => reason.includes('100 ms')).length, 3);
  const [a, b] = await Promise.all(['r05', 'r06'].map(revision => runAsync({ action: 'import',
    expectedVersion: 1, snapshot: JSON.stringify({ ...short, revision }) })));
  assert.equal([a, b].filter(result => result.ok).length, 1);
  assert.equal([a, b].find(result => !result.ok).code, 'stale_version');
  assert.equal(inspect('SELECT count(*) n FROM storyboard_version')[0].n, 2);
  assert.equal(inspect('SELECT count(*) n FROM director_bridge_snapshot')[0].n, 2);
  const sha256 = createHash('sha256').update(JSON.stringify(short)).digest('hex');
  assert.equal(first.receipt.sha256, sha256);
});
