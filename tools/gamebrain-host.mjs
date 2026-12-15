import { createHash, randomUUID } from 'node:crypto';
import { lstat, mkdir, readFile, readdir, realpath, writeFile } from 'node:fs/promises';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

const markerName = '.director-gamebrain-workspace';
const markerValue = 'director.gamebrain.workspace/1\n';
const databaseName = 'studio.sqlite';
const opaqueId = /^[a-z][a-z0-9_]{1,47}$/u;
const reviewId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/u;
const exportName = /^[a-f0-9]{32}\.mp4$/u;
const sha256Pattern = /^[a-f0-9]{64}$/u;
const libraryVersionId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/u;
const invalidReviewText = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u;
const snapshotLimit = 64 * 1024;
const sourceFields = { title: 'title', picture: 'picture', sound: 'notes' };
const formats = { '16:9': 'landscape', '9:16': 'portrait' };

// Keep the imported version, exact source bytes and note anchors in the same
// transaction as the native storyboard. Do not change GameBrain's user_version.
const schema = `
  CREATE TABLE IF NOT EXISTS director_bridge_project (
    source_project TEXT PRIMARY KEY,
    project_id TEXT NOT NULL UNIQUE REFERENCES project(id)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS director_bridge_sequence (
    source_project TEXT NOT NULL REFERENCES director_bridge_project(source_project),
    source_sequence TEXT NOT NULL,
    board_id TEXT NOT NULL UNIQUE REFERENCES storyboard(id),
    board_token TEXT NOT NULL UNIQUE,
    latest_revision TEXT NOT NULL,
    PRIMARY KEY (source_project, source_sequence)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS director_bridge_placement (
    board_id TEXT NOT NULL REFERENCES director_bridge_sequence(board_id),
    placement TEXT NOT NULL,
    shot TEXT NOT NULL,
    native_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (board_id, placement)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS director_bridge_snapshot (
    board_id TEXT NOT NULL REFERENCES director_bridge_sequence(board_id),
    revision TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    source TEXT NOT NULL CHECK(json_valid(source)),
    native_version INTEGER NOT NULL,
    version_token TEXT NOT NULL UNIQUE,
    review_token TEXT NOT NULL UNIQUE,
    PRIMARY KEY (board_id, revision),
    FOREIGN KEY (board_id, native_version) REFERENCES storyboard_version(storyboard_id, version)
  ) STRICT;
  CREATE TABLE IF NOT EXISTS director_bridge_review (
    note TEXT PRIMARY KEY,
    board_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    brief_id TEXT NOT NULL UNIQUE REFERENCES project_brief(id),
    message TEXT NOT NULL CHECK(json_valid(message)),
    FOREIGN KEY (board_id, revision) REFERENCES director_bridge_snapshot(board_id, revision)
  ) STRICT;
  CREATE INDEX IF NOT EXISTS director_bridge_review_snapshot ON director_bridge_review(board_id, revision);
`;

class ExchangeError extends Error {
  constructor(code, message, details) {
    super(message);
    this.code = code;
    this.details = details;
  }
}

function requireExchange(condition, code, message, details) {
  if (!condition) throw new ExchangeError(code, message, details);
}

function hasKeys(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

function uniqueJson(raw) {
  const value = JSON.parse(raw);
  // JSON.parse validates syntax but accepts the last of two identical keys.
  // Scan valid JSON tokens so even escaped spellings of a key are checked.
  const stack = [];
  for (const match of raw.matchAll(/"(?:\\[\s\S]|[^"\\])*"|[{}\[\]]/gu)) {
    const [entry] = match;
    if (entry === '{') stack.push(new Set());
    else if (entry === '[') stack.push(null);
    else if (entry === '}' || entry === ']') stack.pop();
    else if (raw.slice(match.index + entry.length).trimStart().startsWith(':')) {
      const key = JSON.parse(entry);
      const keys = stack.at(-1);
      if (keys.has(key)) throw new SyntaxError('Duplicate JSON field.');
      keys.add(key);
    }
  }
  return value;
}

function timePlacements(source) {
  let cursor = 0;
  const milliseconds = frames => Math.round(frames * 1000 / 24);
  return source.placements.map(item => {
    const startFrame = cursor;
    cursor += item.frames;
    return { ...item, startFrame, startMs: milliseconds(startFrame), endMs: milliseconds(cursor) };
  });
}

function readSnapshot(raw, maxPlacements) {
  requireExchange(typeof raw === 'string' && Buffer.byteLength(raw) <= snapshotLimit &&
    !raw.startsWith('\uFEFF') && !raw.includes('\r'), 'invalid_snapshot', 'Use a frozen UTF-8 JSON sequence with LF line endings.');
  let source;
  try {
    source = uniqueJson(raw);
  } catch {
    throw new ExchangeError('invalid_snapshot', 'The frozen Director sequence is malformed or contains a duplicate field.');
  }
  requireExchange(hasKeys(source, ['schema', 'project', 'sequence', 'revision', 'fps', 'format', 'placements']) &&
    source.schema === 'director.sequence/1' && [source.project, source.sequence, source.revision]
      .every(id => typeof id === 'string' && opaqueId.test(id)) &&
    typeof source.format === 'string' && Object.hasOwn(formats, source.format) && hasKeys(source.fps, ['numerator', 'denominator']) &&
    source.fps.numerator === 24 && source.fps.denominator === 1 &&
    Array.isArray(source.placements) && source.placements.length > 0 && source.placements.length <= maxPlacements,
  'invalid_snapshot', `Choose a valid 24 fps Director sequence with one to ${maxPlacements} placements.`);

  const seen = new Set();
  for (const item of source.placements) {
    requireExchange(hasKeys(item, ['placement', 'shot', 'frames', 'title', 'picture', 'sound']) &&
      [item.placement, item.shot].every(id => typeof id === 'string' && opaqueId.test(id)) &&
      !seen.has(item.placement) && Number.isInteger(item.frames) && item.frames >= 1 && item.frames <= 1440 &&
      typeof item.title === 'string' && item.title.trim() && item.title.length <= 80 &&
      typeof item.picture === 'string' && item.picture.trim() && item.picture.length <= 380 &&
      typeof item.sound === 'string' && item.sound.length <= 240,
    'invalid_snapshot', 'Each placement needs a unique ID, a shot ID, 1–1440 frames and approved cue text within the storyboard limits.');
    seen.add(item.placement);
  }
  return { raw, source, sha256: createHash('sha256').update(raw, 'utf8').digest('hex') };
}

async function statIfExists(path) {
  try {
    return await lstat(path);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
}

function isWithin(parent, candidate) {
  const difference = relative(parent, candidate);
  return difference === '' || (difference !== '..' && !difference.startsWith('..' + sep) && !isAbsolute(difference));
}

async function workspace(sourceRoot, directory, initialize) {
  requireExchange(!isWithin(sourceRoot, directory) && !isWithin(directory, sourceRoot),
    'unsafe_workspace', 'Choose an isolated GameBrain workspace outside the GameBrain source checkout.');
  const stat = await statIfExists(directory);
  if (!stat && !initialize) return;
  if (!stat) await mkdir(directory, { recursive: true, mode: 0o700 });
  requireExchange(!stat || stat.isDirectory(), 'unsafe_workspace', 'Choose a dedicated GameBrain workspace directory.');
  const actualDirectory = await realpath(directory);
  requireExchange(!isWithin(sourceRoot, actualDirectory) && !isWithin(actualDirectory, sourceRoot),
    'unsafe_workspace', 'Choose an isolated GameBrain workspace outside the GameBrain source checkout.');
  const marker = join(actualDirectory, markerName);
  const existing = await statIfExists(marker);
  if (!existing) {
    requireExchange((await readdir(actualDirectory)).length === 0, 'unsafe_workspace',
      'Choose an empty workspace for this Director and GameBrain pairing.');
    if (!initialize) return;
    try {
      await writeFile(marker, markerValue, { flag: 'wx', mode: 0o600 });
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
  }
  requireExchange((await lstat(marker)).isFile() && await readFile(marker, 'utf8') === markerValue,
    'unsafe_workspace', 'The workspace belongs to another GameBrain setup.');
  const filename = join(actualDirectory, databaseName);
  const database = await statIfExists(filename);
  requireExchange(!database || (database.isFile() && database.nlink === 1), 'unsafe_workspace',
    'The isolated Studio database must be a regular workspace file.');
  return { directory: actualDirectory, filename, database };
}

function transaction(db, write, operation) {
  db.exec(write ? 'BEGIN IMMEDIATE' : 'BEGIN');
  try {
    const result = operation();
    db.exec('COMMIT');
    return result;
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}

function token(prefix) {
  return prefix + '_' + randomUUID().replaceAll('-', '');
}

function projectPath(projectId) {
  return `/studio/projects/${projectId}`;
}

function projectInfo(owner) {
  return owner ? { projectKind: owner.project_kind, projectId: owner.project_id,
    projectPath: `${projectPath(owner.project_id)}/canvas` } : { projectKind: null };
}

function storyboardPath(link, version) {
  return `${projectPath(link.project_id)}/content/storyboards/${link.board_id}/${version}`;
}

function nativeText(item, toolkit) {
  return {
    title: toolkit.required(item.title, 'Shot name', 80),
    picture: toolkit.required(item.picture, 'Framing and action', 380),
    notes: item.sound.trim() ? toolkit.required(item.sound, 'Sound or transition notes', 240) : '',
  };
}

function mergeField(base, native, next, conflict) {
  if (native === base || native === next) return next;
  if (next === base) return native;
  conflict();
  return native;
}

function makeStore(db, toolkit) {
  const readProject = id => db.prepare('SELECT id FROM project WHERE id = ?').get(id);
  const inBatch = operation => operation();
  const boards = toolkit.createStoryboardStore(db, inBatch, readProject, () => undefined);
  const library = toolkit.createLibraryStore(db, inBatch, readProject);
  const owner = project => db.prepare(`SELECT b.project_id, p.media AS project_kind FROM director_bridge_project b
    JOIN project p ON p.id = b.project_id WHERE b.source_project = ?`).get(project);
  const pairing = (project, sequence) => db.prepare(`SELECT s.*, b.project_id, p.media AS project_kind FROM director_bridge_sequence s
    JOIN director_bridge_project b USING(source_project) JOIN project p ON p.id = b.project_id
    WHERE s.source_project = ? AND s.source_sequence = ?`).get(project, sequence);
  const saved = (boardId, revision) => db.prepare(
    'SELECT * FROM director_bridge_snapshot WHERE board_id = ? AND revision = ?').get(boardId, revision);
  const placements = boardId => new Map(db.prepare('SELECT * FROM director_bridge_placement WHERE board_id = ?')
    .all(boardId).map(item => [item.placement, item]));

  function insertBoardVersion(id, version, content) {
    db.prepare('INSERT INTO storyboard_version (storyboard_id, version, content, saved_at) VALUES (?, ?, ?, ?)')
      .run(id, version, JSON.stringify(content), new Date().toISOString());
  }

  function plan(incoming, link) {
    const { source } = incoming;
    if (!link) return { status: 'missing', owner: owner(source.project), conflicts: [] };
    const prior = saved(link.board_id, source.revision);
    if (prior) {
      requireExchange(prior.sha256 === incoming.sha256 && prior.source === incoming.raw, 'revision_conflict',
        'This Director revision is already bound to different frozen bytes.');
    }
    const current = boards.get(link.project_id, link.board_id);
    const mapping = placements(link.board_id);
    if (prior) return { status: 'imported', link, current, target: prior, mapping, conflicts: [] };

    const baseline = JSON.parse(saved(link.board_id, link.latest_revision).source);
    const baseShots = new Map(baseline.placements.map(item => [item.placement, item]));
    const currentShots = new Map(current.shots.map(shot => [shot.id, shot]));
    const baseIds = [...baseShots.keys()];
    const nextIds = source.placements.map(item => item.placement);
    const identities = new Map([...mapping.values()].map(item => [item.native_id, item.placement]));
    const currentIds = current.shots.map(shot => identities.get(shot.id));
    const conflicts = [];
    const changes = { added: nextIds.filter(id => !baseShots.has(id)), removed: baseIds.filter(id => !nextIds.includes(id)),
      reordered: false };
    const nextRetained = nextIds.filter(id => baseShots.has(id));
    changes.reordered = !isDeepStrictEqual(nextRetained, baseIds.filter(id => nextIds.includes(id)));
    const structuralChange = !isDeepStrictEqual(baseIds, nextIds);

    if (currentIds.length !== baseIds.length || !baseIds.every(id => currentIds.includes(id))) {
      conflicts.push({ field: 'placements', reason: 'The GameBrain team added or removed storyboard shots.' });
    } else if (structuralChange && !isDeepStrictEqual(currentIds, baseIds) && !isDeepStrictEqual(currentIds, nextIds)) {
      conflicts.push({ field: 'order', reason: 'The shot order changed in both studios.' });
    }

    for (const id of changes.removed) {
      const old = nativeText(baseShots.get(id), toolkit);
      const shot = currentShots.get(mapping.get(id).native_id);
      if (shot && (shot.still || shot.video || Object.values(sourceFields).some(field => old[field] !== shot[field]))) {
        conflicts.push({ placement: id, field: 'removal', reason: 'This placement has GameBrain changes or attached media.' });
      }
    }

    const nextFormat = mergeField(formats[baseline.format], current.format, formats[source.format], () => {
      conflicts.push({ field: 'format', reason: 'The frame format changed in both studios.' });
    });
    const nextShots = new Map();
    for (const item of source.placements) {
      const id = item.placement;
      const old = baseShots.get(id);
      const identity = mapping.get(id);
      if (identity && (!old || identity.shot !== item.shot)) {
        conflicts.push({ placement: id, field: 'shot', reason: 'A reserved placement ID was reused. Add a new placement ID for this shot.' });
      }
      const next = nativeText(item, toolkit);
      const shot = currentShots.get(identity?.native_id);
      const merged = { ...shot, ...next };
      if (old && shot) {
        const base = nativeText(old, toolkit);
        for (const [field, nativeField] of Object.entries(sourceFields)) {
          merged[nativeField] = mergeField(base[nativeField], shot[nativeField], next[nativeField], () => {
            conflicts.push({ placement: id, field, reason: `Both studios changed the ${field} cue.` });
          });
        }
      }
      nextShots.set(id, merged);
    }

    const order = structuralChange ? nextIds : currentIds;
    return { status: conflicts.length ? 'conflict' : 'update', link, current, mapping, conflicts, changes,
      nextFormat, nextShots, order };
  }

  function pendingStatus(incoming, state) {
    const { current, conflicts, changes, link, mapping } = state;
    const timed = timePlacements(incoming.source);
    // An update receipt can be committed only against the native version the
    // creator just inspected, even when its imported version is older.
    const media = new Map(current?.shots.map(shot => [shot.id, shot]));
    return {
      status: state.status, conflicts, changes,
      storyboardVersion: current?.version ?? null, latestStoryboardVersion: current?.version ?? null,
      ...projectInfo(link ?? state.owner),
      ...(link && { storyboardId: link.board_id, storyboardPath: storyboardPath(link, current.version) }),
      ...preview(timed, item => media.get(mapping?.get(item.placement)?.native_id), toolkit),
    };
  }

  function receipt(incoming, link, target) {
    const { project, sequence, revision } = incoming.source;
    return { project, sequence, revision, sha256: incoming.sha256, storyboard: link.board_token,
      version: target.version_token, review: target.review_token };
  }

  function importedStatus(incoming, state, unchanged) {
    const { link, current, target, mapping } = state;
    const page = boards.page(link.project_id, link.board_id, target.native_version);
    const nativeShots = new Map(page.selected.shots.map(shot => [shot.id, shot]));
    const pins = new Map(page.footage.map(take => [take.id, take.sha256]));
    const timed = timePlacements(incoming.source);
    const original = preview(timed, item => nativeShots.get(mapping.get(item.placement).native_id), toolkit, pins);
    const currentShots = new Map(current.shots.map(shot => [shot.id, shot]));
    const latest = current.version === target.native_version ? original
      : preview(timed, item => currentShots.get(mapping.get(item.placement).native_id), toolkit, pins);
    const matchesOrder = isDeepStrictEqual(timed.map(item => mapping.get(item.placement).native_id), [...currentShots.keys()]);
    const latestPreviewReasons = matchesOrder ? latest.previewReasons
      : ['The current GameBrain shot order differs from this frozen Director revision.', ...latest.previewReasons];
    return { status: 'imported', unchanged, receipt: receipt(incoming, link, target),
      ...projectInfo(link), storyboardId: link.board_id, storyboardVersion: target.native_version,
      latestStoryboardVersion: current.version,
      storyboardPath: storyboardPath(link, target.native_version), latestStoryboardPath: storyboardPath(link, current.version),
      ...original, latestPlacements: latest.placements, latestPreviewReasons,
      latestPreviewStatus: latestPreviewReasons.length ? 'blocked' : 'ready',
    };
  }

  function importSnapshot(incoming, state, { expectedVersion, projectKind }) {
    const existingKind = (state.link ?? state.owner)?.project_kind;
    requireExchange(!existingKind || projectKind === undefined || projectKind === existingKind,
      'project_kind_conflict', 'This Director project is already paired with a different GameBrain project type.',
      { projectKind: existingKind });
    if (state.status === 'imported') return importedStatus(incoming, state, true);
    requireExchange(!state.conflicts.length, 'import_conflict',
      'Director and GameBrain changes overlap. Review the conflicts before importing.', { conflicts: state.conflicts });
    requireExchange(!state.current || expectedVersion === state.current.version || expectedVersion === String(state.current.version),
      'stale_version', 'The GameBrain storyboard changed. Refresh its latest version before importing.',
      { latestStoryboardVersion: state.current?.version });

    const { source, raw, sha256 } = incoming;
    let { link, mapping } = state;
    const time = new Date().toISOString();
    const nativeVersion = (state.current?.version ?? 0) + 1;
    const media = existingKind ?? projectKind ?? 'film';
    const intent = media === 'game' ? 'Develop the picture and sound cues for a private game cinematic.'
      : 'Develop the picture and sound cues in this private Director storyboard.';
    if (!link) {
      let projectId = state.owner?.project_id;
      if (!projectId) {
        projectId = randomUUID();
        // Studio's top-level project operation owns its own transaction. Use its
        // required-field and creator-profile helpers in this atomic batch instead.
        const creator = 'Director';
        db.prepare('INSERT INTO project (id, title, media, creator, description, created_at) VALUES (?, ?, ?, ?, ?, ?)')
          .run(projectId, toolkit.required(source.placements[0].title, 'Title', 120), media, creator, intent, time);
        toolkit.ensureCreatorProfile(db, creator);
        db.prepare('INSERT INTO director_bridge_project (source_project, project_id) VALUES (?, ?)').run(source.project, projectId);
      }
      const boardId = randomUUID();
      db.prepare('INSERT INTO storyboard (id, project_id) VALUES (?, ?)').run(boardId, projectId);
      db.prepare(`INSERT INTO director_bridge_sequence (source_project, source_sequence, board_id, board_token, latest_revision)
        VALUES (?, ?, ?, ?, ?)`).run(source.project, source.sequence, boardId, token('sb'), source.revision);
      link = pairing(source.project, source.sequence);
      mapping = new Map();
    }

    for (const item of source.placements) {
      if (mapping.has(item.placement)) continue;
      const nativeId = randomUUID();
      db.prepare('INSERT INTO director_bridge_placement (board_id, placement, shot, native_id) VALUES (?, ?, ?, ?)')
        .run(link.board_id, item.placement, item.shot, nativeId);
      mapping.set(item.placement, { native_id: nativeId });
    }
    const { id, version, saved_at, ...native } = state.current ?? {};
    const shots = state.current ? state.order.map(placement => ({ still: null, video: null, ...state.nextShots.get(placement),
      id: mapping.get(placement).native_id })) : source.placements.map(item => ({ id: mapping.get(item.placement).native_id,
      ...nativeText(item, toolkit), still: null, video: null }));
    // Native single-shot operations each save a version. Store the whole batch in
    // one native version so an interrupted import cannot expose partial choices.
    const content = { title: source.placements[0].title.trim(), intent, ...native,
      format: state.nextFormat ?? formats[source.format], shots };
    insertBoardVersion(link.board_id, nativeVersion, content);
    db.prepare(`INSERT INTO director_bridge_snapshot (board_id, revision, sha256, source, native_version, version_token, review_token)
      VALUES (?, ?, ?, ?, ?, ?, ?)`).run(link.board_id, source.revision, sha256, raw, nativeVersion, token('v'), token('rv'));
    db.prepare('UPDATE director_bridge_sequence SET latest_revision = ? WHERE board_id = ?').run(source.revision, link.board_id);
    return importedStatus(incoming, plan(incoming, link), false);
  }

  function returnReview(request, incoming, state) {
    const { link, target, mapping } = state;
    requireExchange(state.status === 'imported', 'unknown_snapshot', 'Import this frozen revision before reviewing it.');
    const bound = receipt(incoming, link, target);
    requireExchange(isDeepStrictEqual(request.receipt, bound), 'receipt_mismatch', 'Open the saved GameBrain storyboard receipt before reviewing.');
    const { placement, shot, offset, text } = request;
    const item = timePlacements(incoming.source).find(entry => entry.placement === placement);
    requireExchange(item && item.shot === shot && Number.isInteger(offset) && offset >= 0 && offset < item.frames,
      'review_anchor', 'Choose the matching shot placement and an integer frame within it.');
    const noteId = Object.hasOwn(request, 'note') ? request.note : token('nt');
    requireExchange(typeof noteId === 'string' && reviewId.test(noteId) && typeof text === 'string' && text.trim() &&
      text.length <= toolkit.noteLimit && !invalidReviewText.test(text),
    'review_text', `Enter a valid note ID and 1–${toolkit.noteLimit} characters of approved review text.`);
    boards.shot(link.project_id, link.board_id, target.native_version, mapping.get(placement).native_id);
    const note = { schema: 'gamebrain.review/1', note: noteId, ...bound, placement, shot, offset, text };
    const frame = item.startFrame + offset;
    const existing = db.prepare('SELECT message FROM director_bridge_review WHERE note = ?').get(noteId);
    if (existing) {
      requireExchange(isDeepStrictEqual(JSON.parse(existing.message), note), 'note_conflict', 'This note ID already has different contents.');
    } else {
      const briefId = randomUUID();
      // The storyboard has no screened film revision yet. Its human-readable
      // note is a private Canvas post, with the exact anchor in the receipt.
      const body = `Director storyboard v${target.native_version} · source frame ${frame} (zero-based)\n${text}`;
      db.prepare('INSERT INTO project_brief (id, project_id, body, created_at) VALUES (?, ?, ?, ?)')
        .run(briefId, link.project_id, body, new Date().toISOString());
      db.prepare('INSERT INTO director_bridge_review (note, board_id, revision, brief_id, message) VALUES (?, ?, ?, ?, ?)')
        .run(noteId, link.board_id, target.revision, briefId, JSON.stringify(note));
    }
    return { ...importedStatus(incoming, state, true), note, frame, noteUnchanged: Boolean(existing) };
  }

  function pendingReviews(knownNotes, after, state) {
    const paged = after !== undefined;
    if (state.status !== 'imported') return paged ? { notes: [], after: null, more: false } : { notes: [] };
    const board = state.link.board_id;
    const revision = state.target.revision;
    const cursor = after && db.prepare(`SELECT rowid FROM director_bridge_review
      WHERE board_id = ? AND revision = ? AND note = ?`).get(board, revision, after);
    const rows = db.prepare(`SELECT note, message FROM director_bridge_review WHERE board_id = ? AND revision = ?
      AND rowid > ? AND note NOT IN (SELECT value FROM json_each(?)) ORDER BY rowid LIMIT 26`)
      .all(board, revision, cursor?.rowid ?? 0, JSON.stringify(knownNotes));
    const page = rows.slice(0, 25);
    const notes = page.map(row => JSON.parse(row.message));
    if (!paged) return { notes };
    return { notes, after: page.at(-1)?.note ?? (cursor ? after : null), more: rows.length > 25 };
  }

  function renderTarget(incoming, { expectedVersion, mediaSha256 }) {
    const { project, sequence, revision, format } = incoming.source;
    const state = plan(incoming, pairing(project, sequence));
    requireExchange(state.status === 'imported', 'unknown_snapshot', 'Import this frozen storyboard before pinning its render.');
    const { link, current, mapping } = state;
    requireExchange(link.latest_revision === revision, 'stale_snapshot', 'Open the latest imported Director revision before pinning footage.');
    requireExchange(current.version === expectedVersion, 'stale_version',
      'The GameBrain storyboard changed. Refresh its latest version before pinning footage.',
      { latestStoryboardVersion: current.version });

    const timed = timePlacements(incoming.source);
    const expectedOrder = timed.map(item => mapping.get(item.placement).native_id);
    requireExchange(isDeepStrictEqual(expectedOrder, current.shots.map(shot => shot.id)) && current.format === formats[format],
      'render_order', 'Restore the frozen Director shot order and frame format before pinning this render.');
    const trims = timed.map(({ startMs, endMs }) => {
      try {
        return toolkit.clipTimes({ start: String(startMs / 1000), end: String(endMs / 1000) });
      } catch {
        throw new ExchangeError('render_trim', 'Each frozen placement needs at least 100 ms for a GameBrain footage trim.');
      }
    });

    const videos = current.shots.map(shot => shot.video);
    const first = videos[0];
    let existing;
    if (videos.some(Boolean)) {
      requireExchange(first && videos.every((video, index) => video && video.id === first.id && video.sha256 === mediaSha256 &&
        video.start === trims[index][0] && video.end === trims[index][1]), 'render_conflict',
      'The storyboard already has different or partial footage. Keep the existing takes or clear them before using this render.');
      existing = library.videoSource(link.project_id, first.id, { optional: true });
      requireExchange(existing?.sha256 === mediaSha256 && libraryVersionId.test(existing.version_id), 'render_conflict',
        'The matching footage is no longer pinned to this GameBrain project.');
    }
    return { state, trims, existing };
  }

  function attachApprovedRender(incoming, target, snapshot) {
    const { state, trims } = target;
    const { link, current } = state;
    const { id, version, saved_at, ...content } = current;
    const title = 'Director render · ' + current.title;
    const saved = library.save(null, { title: title.slice(0, 120), label: 'Approved Director render', tool: 'Director' }, snapshot);
    library.pin(link.project_id, saved.assetId, saved.versionId);
    const video = boards.page(link.project_id, link.board_id, version).footage.find(take => take.id === saved.versionId);
    requireExchange(video, 'render_conflict', 'GameBrain could not pin the approved render to this project.');
    const shots = content.shots.map((shot, index) => ({ ...shot, video: { ...video, start: trims[index][0], end: trims[index][1] } }));
    // Native save/add operations create one version per shot. Save every trim
    // together in the transaction that creates and pins the Library version.
    insertBoardVersion(id, version + 1, { ...content, shots });
    return { ...saved, status: { ...importedStatus(incoming, { ...state, current: boards.get(link.project_id, id) }, false),
      renderUnchanged: false } };
  }

  return { pairing, plan, pendingStatus, importedStatus, importSnapshot, returnReview, pendingReviews, renderTarget, attachApprovedRender };
}

function preview(timed, nativeShot, toolkit, pins) {
  const previewReasons = [];
  const placements = timed.map(item => {
    const shot = nativeShot(item);
    const take = shot?.video;
    const hasFootage = Boolean(take) && (!pins || pins.get(take.id) === take.sha256);
    const duration = item.endMs - item.startMs;
    try {
      toolkit.clipTimes({ start: '0', end: String(duration / 1000) });
    } catch {
      previewReasons.push(`${item.title} is shorter than the 100 ms rough-cut minimum.`);
    }
    if (!hasFootage) previewReasons.push(`Choose pinned footage for ${item.title} before creating a rough cut.`);
    else if (take.end - take.start !== duration) {
      previewReasons.push(`The pinned trim for ${item.title} differs from the frozen Director timing.`);
    }
    return { ...item, nativeShotId: shot?.id ?? null, hasFootage };
  });
  const frameCount = timed.reduce((count, item) => count + item.frames, 0);
  return { placements, frameCount, boundariesMs: [0, ...timed.map(item => item.endMs)],
    previewStatus: previewReasons.length ? 'blocked' : 'ready', previewReasons };
}

async function verifyDirectory(path, allowMissing, error) {
  const info = await statIfExists(path);
  if (!info && allowMissing) return;
  if (!info?.isDirectory() || relative(path, await realpath(path)) !== '') throw error;
}

function openRenderFile(path, toolkit, error) {
  return toolkit.regularFile(path).catch(() => { throw error; });
}

async function pinRender(db, toolkit, directory, incoming, request) {
  const store = makeStore(db, toolkit);
  const lookup = () => store.renderTarget(incoming, request);
  const before = transaction(db, false, lookup);
  const exports = join(dirname(directory), 'exports');
  const filename = basename(request.mediaPath);
  const renderPath = join(exports, filename);
  const invalidPath = new ExchangeError('render_path', 'Choose a finished MP4 in this Director workspace’s exports folder.');
  requireExchange(exportName.test(filename) && relative(renderPath, request.mediaPath) === '', 'render_path', invalidPath.message);
  await verifyDirectory(exports, false, invalidPath);
  const { handle, info } = await openRenderFile(renderPath, toolkit, invalidPath);
  const storageDirectory = join(directory, 'library');
  const mismatch = new ExchangeError('render_integrity', 'The render bytes no longer match the approved SHA-256.');

  try {
    requireExchange(info.nlink === 1, 'render_path', invalidPath.message);
    requireExchange(info.size > 0 && info.size <= toolkit.maxLibraryFileBytes, 'render_size', 'Use a non-empty MP4 up to 512 MiB.');
    const invalidLibrary = new ExchangeError('render_storage', 'The private GameBrain Library storage is unavailable.');
    await verifyDirectory(storageDirectory, !before.existing, invalidLibrary);
    if (before.existing) {
      const stored = await openRenderFile(join(storageDirectory, before.existing.version_id), toolkit, invalidLibrary);
      try {
        requireExchange(stored.info.nlink === 1 && stored.info.size === info.size && stored.info.size === before.existing.size,
          'render_storage', invalidLibrary.message);
        const selected = await toolkit.fingerprintFile(handle, info);
        const retained = await toolkit.fingerprintFile(stored.handle, stored.info);
        if (selected.sha256 !== request.mediaSha256) throw mismatch;
        requireExchange(retained.sha256 === request.mediaSha256, 'render_storage', invalidLibrary.message);
      } finally {
        await stored.handle.close();
      }
      return transaction(db, false, () => ({ ...store.importedStatus(incoming, lookup().state, true), renderUnchanged: true }));
    }

    const files = toolkit.createLibraryFiles({ storageDirectory });
    // The native file intake verifies identity/size and hashes the copy before
    // invoking the transaction. It discards the copy if the transaction fails.
    const id = process.env.DIRECTOR_PIN_VERSION ?? randomUUID();
    requireExchange(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(id),
      'render_storage', 'Could not reserve the private Library version.');
    const pinned = await files.retainRender(handle, info, { id, type: 'video/mp4', sha256: request.mediaSha256 },
      snapshot => transaction(db, true, () => store.attachApprovedRender(incoming, lookup(), snapshot)), 'director-render.mp4');
    return pinned.status;
  } catch (error) {
    if (error instanceof toolkit.StudioError && error.status === 409) throw mismatch;
    throw error;
  } finally {
    await handle.close();
  }
}

async function loadToolkit(sourceRoot) {
  const load = file => import(pathToFileURL(join(sourceRoot, 'src', file)).href);
  const [studio, boards, content, fields, creator, canvas, library, files, studioFiles, media] = await Promise.all([
    'studio-store.mjs', 'storyboard-store.mjs', 'content-store.mjs', 'studio-fields.mjs', 'creator-store.mjs', 'live-canvas.mjs',
    'library-store.mjs', 'library-files.mjs', 'studio-files.mjs', 'private-media.mjs'].map(load));
  return { openStudio: studio.openStudio, createStoryboardStore: boards.createStoryboardStore,
    maxStoryboardShots: boards.maxStoryboardShots, clipTimes: content.clipTimes,
    required: fields.required, ensureCreatorProfile: creator.ensureCreatorProfile, noteLimit: canvas.noteLimit, StudioError: fields.StudioError,
    createLibraryStore: library.createLibraryStore, createLibraryFiles: files.createLibraryFiles, maxLibraryFileBytes: files.maxLibraryFileBytes,
    regularFile: studioFiles.regularFile, fingerprintFile: media.fingerprintFile };
}

async function main(sourceArgument, workspaceArgument, request) {
  requireExchange(typeof sourceArgument === 'string' && isAbsolute(sourceArgument) &&
    typeof workspaceArgument === 'string' && isAbsolute(workspaceArgument), 'configuration',
  'Provide absolute paths to the GameBrain source and isolated workspace.');
  requireExchange(request && ['init', 'status', 'import', 'review', 'pending', 'pinRender'].includes(request.action), 'unknown_action',
    'Choose a studio exchange action.');
  requireExchange(request.action !== 'import' || request.projectKind === undefined || ['film', 'game'].includes(request.projectKind),
    'invalid_project_kind', 'Choose a private standalone film or game cinematic.');
  if (request.action === 'pending') {
    requireExchange(request.knownNotes === undefined || (Array.isArray(request.knownNotes) &&
      request.knownNotes.every(id => typeof id === 'string' && reviewId.test(id))),
    'invalid_known_notes', 'Pass the acknowledged note IDs for this frozen Director revision.');
    requireExchange(request.after == null || (typeof request.after === 'string' && reviewId.test(request.after)),
      'invalid_notes_cursor', 'Pass the last review note ID for this frozen Director revision.');
  }
  if (request.action === 'pinRender') {
    requireExchange(Number.isSafeInteger(request.expectedVersion) && request.expectedVersion > 0, 'invalid_version',
      'Open the current GameBrain storyboard version before pinning footage.');
    requireExchange(typeof request.mediaPath === 'string' && isAbsolute(request.mediaPath), 'render_path',
      'Choose a finished MP4 in this Director workspace’s exports folder.');
    requireExchange(typeof request.mediaSha256 === 'string' && sha256Pattern.test(request.mediaSha256), 'render_integrity',
      'Supply the approved render’s SHA-256.');
  }
  const sourceRoot = await realpath(sourceArgument);
  const toolkit = await loadToolkit(sourceRoot);
  const incoming = request.snapshot === undefined && ['init', 'status'].includes(request.action)
    ? undefined : readSnapshot(request.snapshot, toolkit.maxStoryboardShots);
  const initialize = request.action === 'init' || request.action === 'import';
  const readOnly = request.action === 'status' || request.action === 'pending';
  const target = await workspace(sourceRoot, resolve(workspaceArgument), initialize);
  const missing = () => request.action === 'pending'
    ? (request.after === undefined ? { notes: [] } : { notes: [], after: null, more: false })
    : { status: 'missing', projectKind: null, storyboardVersion: null, latestStoryboardVersion: null,
      ...(incoming && preview(timePlacements(incoming.source), () => undefined, toolkit)) };
  if (!target?.database && !initialize) {
    const message = request.action === 'pinRender' ? 'Import this frozen storyboard before pinning its render.'
      : 'Import this frozen revision before reviewing it.';
    requireExchange(readOnly, 'unknown_snapshot', message);
    return missing();
  }
  if (!target.database) toolkit.openStudio(target.filename, { stateDirectory: target.directory }).close();
  const db = new DatabaseSync(target.filename, { readOnly });
  try {
    db.exec('PRAGMA busy_timeout = 3000');
    const hasBridge = () => db.prepare("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'director_bridge_sequence'").get();
    if (request.action === 'pinRender') {
      requireExchange(hasBridge(), 'unknown_snapshot', 'Import this frozen storyboard before pinning its render.');
      return await pinRender(db, toolkit, target.directory, incoming, request);
    }
    return transaction(db, !readOnly, () => {
      const initialized = hasBridge();
      if (!initialized && !initialize) {
        requireExchange(readOnly, 'unknown_snapshot', 'Import this frozen revision before reviewing it.');
        return missing();
      }
      if (initialize && !initialized) db.exec(schema);
      if (request.action === 'init') return { status: 'ready' };
      const store = makeStore(db, toolkit);
      let snapshot = incoming;
      if (!snapshot) {
        const head = db.prepare(`SELECT s.source FROM director_bridge_snapshot s
          JOIN director_bridge_sequence b ON b.board_id = s.board_id AND b.latest_revision = s.revision
          ORDER BY s.rowid DESC LIMIT 1`).get();
        if (!head) return missing();
        snapshot = readSnapshot(head.source, toolkit.maxStoryboardShots);
      }
      const state = store.plan(snapshot, store.pairing(snapshot.source.project, snapshot.source.sequence));
      if (request.action === 'import') return store.importSnapshot(snapshot, state, request);
      if (request.action === 'review') return store.returnReview(request, snapshot, state);
      if (request.action === 'pending') return store.pendingReviews(request.knownNotes ?? [], request.after, state);
      return state.status === 'imported' ? store.importedStatus(snapshot, state, true) : store.pendingStatus(snapshot, state);
    });
  } finally {
    db.close();
  }
}

try {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    requireExchange(size <= 2 * snapshotLimit, 'request_size', 'This studio exchange request is too large.');
    chunks.push(chunk);
  }
  let request;
  try {
    request = uniqueJson(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)));
  } catch {
    throw new ExchangeError('invalid_request', 'Send one UTF-8 JSON exchange request.');
  }
  const response = await main(...process.argv.slice(2, 4), request);
  console.log(JSON.stringify({ ok: true, ...response }));
} catch (error) {
  const known = error instanceof ExchangeError;
  if (!known) console.error(error);
  console.log(JSON.stringify({ ok: false, code: known ? error.code : 'studio_unavailable',
    error: known ? error.message : 'The isolated GameBrain workspace is unavailable.', ...error.details }));
  process.exitCode = 1;
}
