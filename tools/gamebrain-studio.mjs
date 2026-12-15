// Dedicated GameBrain host. This runs only for the lifetime of Director.
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';
import { DatabaseSync } from 'node:sqlite';
import { createHash, randomBytes } from 'node:crypto';

const [source, directory, director] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(director)) throw Error('Expected a local Director workspace.');
const input = createInterface({input: process.stdin});
const accessKey = await new Promise(resolve => input.once('line', resolve));
const load = name => import(pathToFileURL(join(source, 'src', name + '.mjs')).href);
const {openStudio, StudioError} = await load('studio-store');
const {createStudioServer} = await load('studio-server');
const {createLibraryFiles} = await load('library-files');
const {createReviewMedia} = await load('review-media');
const {createWorkbenchFiles} = await load('workbench-files');
const {createWebBuilds} = await load('web-build');
const store = openStudio(join(directory, 'studio.sqlite'), { stateDirectory: directory });
const anchors = new DatabaseSync(join(directory, 'studio.sqlite'), {readOnly:true});
const placements = anchors.prepare('SELECT placement, native_id FROM director_bridge_placement WHERE board_id=?');
const lastImport = anchors.prepare(`SELECT v.sha256 FROM director_bridge_snapshot v
  JOIN director_bridge_sequence s ON s.board_id=v.board_id
  JOIN director_bridge_project p ON s.source_project=p.source_project
  WHERE p.project_id=? ORDER BY v.rowid DESC LIMIT 1`);

function reviewLinks(html, path) {
  const route = path.match(/^\/studio\/projects\/[a-f0-9-]+\/content\/storyboards\/([a-f0-9-]+)\/([0-9]+)$/);
  if (!route) return html;
  const match = basis.get(route[1], Number(route[2]));
  if (!match || createHash('sha256').update(match.source, 'utf8').digest('hex') !== match.sha256) return html;
  const map = new Map(placements.all(route[1]).map(row => [row.placement, row.native_id]));
  let start = 0;
  for (const {placement, frames} of JSON.parse(match.source).placements) {
    const id = map.get(placement);
    const end = start + frames;
    if (/^[a-f0-9-]{36}$/.test(id) && /^plc_[a-f0-9]{32}$/.test(placement) && Number.isInteger(frames)) {
      const marker = '<li class="panel" id="shot-' + id + '">';
      const link = director + '/#gamebrain/' + match.sha256 + '/' + placement;
      const original = match.native_version === Number(route[2]) ? '' : 'original ';
      html = html.replace(marker, marker + '<a data-director-review href="' + link + '">' +
        'Review ' + original + 'frames ' + start + '–' + (end - 1) + ' in Director</a>');
    }
    start = end;
  }
  return html;
}
// A native footage edit creates a new version. Check its order and trims
// against the most recent Director import preceding that particular version.
const basis = anchors.prepare('SELECT source, sha256, native_version FROM director_bridge_snapshot WHERE board_id=? AND native_version<=? ORDER BY native_version DESC LIMIT 1');
const createCut = store.content.fromStoryboard.bind(store.content);
store.content.fromStoryboard = (project, board, version) => {
  const selected = store.storyboards.get(project, board, version);
  const match = basis.get(board, selected.version);
  if (match) {
    if (createHash('sha256').update(match.source).digest('hex') !== match.sha256)
      throw new StudioError('Reopen the frozen Director revision before making this cut.', 409);
    const source = JSON.parse(match.source).placements;
    const ids = new Map(placements.all(board).map(row => [row.placement, row.native_id]));
    let frames = 0, start = 0;
    if (source.length !== selected.shots.length || source.some((item, index) => {
      frames += item.frames;
      const end = Math.round(frames * 1000 / 24);
      const shot = selected.shots[index];
      const mismatch = shot.id !== ids.get(item.placement) || end - start < 100 ||
        !shot.video || shot.video.end - shot.video.start !== end - start;
      start = end;
      return mismatch;
    })) throw new StudioError('Match the pinned footage trims and order to the frozen Director cut, or send a new revision.', 409);
  }
  return createCut(project, board, version);
};

const webBuilds = createWebBuilds({storageDirectory: join(directory, 'web-builds')});
const serveBuild = webBuilds.serve.bind(webBuilds);
// Native sessions use the loopback origin. The sandbox's frame ancestors and
// asset URLs must instead name the exact host that the browser authenticated.
webBuilds.serve = (req, res, build, file, origin, prefix, ancestors = [origin]) => {
  const port = server.address().port;
  const external = address => address === 'http://127.0.0.1:' + port
    ? 'http://' + browserName + ':' + port : address;
  return serveBuild(req, res, build, file, external(origin), prefix, ancestors.map(external));
};
const server = createStudioServer({
  store, accessKey, missionDispatch: false,
  libraryFiles: createLibraryFiles({storageDirectory: join(directory, 'library')}),
  reviewMedia: createReviewMedia({storageDirectory: join(directory, 'review-media')}),
  webBuilds,
  workbenchFiles: createWorkbenchFiles(join(directory, 'workbench')),
  environmentScratchRoot: join(directory, 'render-work'),
  prototypeWorkspace: join(directory, 'prototype-work'),
});

// Cookies ignore ports. Give this process an unpredictable host-only .localhost
// origin. Python exchanges the access key for a short-lived, one-use entry.
const browserName = 'd-' + randomBytes(16).toString('hex') + '.localhost';
const tickets = new Map();
let lastSession = '';
const [native] = server.listeners('request');
server.off('request', native);
server.on('request', (request, response) => {
  const port = server.address().port;
  const browserHost = browserName + ':' + port;
  const loopback = '127.0.0.1:' + port;
  const internal = request.headers.host === loopback && request.method === 'POST' && request.url === '/studio/sign-in';
  if (!internal && request.headers.host !== browserHost) {
    response.writeHead(400).end('Open this studio through Director.');
    return;
  }
  if (!internal) {
    if (request.headers.origin && request.headers.origin !== 'http://' + browserHost && request.headers.origin !== 'null') {
      response.writeHead(403).end('Invalid studio origin.');
      return;
    }
    const entry = request.url.match(/^\/entry\/([a-f0-9]{64})(\/studio(?:\/projects\/[a-f0-9-]+\/(?:canvas|content\/storyboards\/[a-f0-9-]+\/\d+))?)$/);
    if (entry && request.method === 'GET') {
      const ticket = tickets.get(entry[1]);
      tickets.delete(entry[1]);
      response.setHeader('Cache-Control', 'no-store');
      response.setHeader('Referrer-Policy', 'no-referrer');
      const nonce = randomBytes(18).toString('hex');
      response.setHeader('Content-Security-Policy', `default-src 'none'; script-src 'nonce-${nonce}'; frame-ancestors 'none'; base-uri 'none'`);
      if (!ticket || ticket.expires < Date.now()) {
        response.writeHead(410).end('Link expired. Open GameBrain from Director again.');
        return;
      }
      // Finish cross-site navigation before using the native Strict cookie.
      response.writeHead(200, { 'Set-Cookie': ticket.cookie, 'Content-Type': 'text/html; charset=utf-8' })
        .end(`<!doctype html><title>Opening GameBrain</title><script nonce="${nonce}">location.replace("${entry[2]}" + (/^#shot-[a-f0-9-]{36}$/.test(location.hash) ? location.hash : ""))</script>`);
      return;
    }
    request.headers.host = loopback;
    if (request.headers.origin === 'http://' + browserHost) request.headers.origin = 'http://' + loopback;
  }
  const path = request.url.split('?')[0];
  if (path !== '/studio' && !path.startsWith('/studio/')) return native(request, response);
  const set = response.setHeader.bind(response);
  // One Director controller owns this local studio. Let native sign-in
  // revoke its previous session before creating the next one.
  if (internal) request.headers.cookie = lastSession;
  if (internal) response.setHeader = (key, value) => {
    if (key.toLowerCase() !== 'set-cookie' || !/^gb_studio=[\w-]{43}; Path=\/studio; HttpOnly; SameSite=Strict; Max-Age=\d+$/.test(value))
      return set(key, value);
    lastSession = value.split(';', 1)[0];
    tickets.clear();
    const id = randomBytes(32).toString('hex');
    tickets.set(id, {cookie: value, expires: Date.now() + 30000});
    return set('X-Director-Entry', 'http://' + browserHost + '/entry/' + id);
  };
  // Only native studio pages get a way back. Do not touch players, assets or downloads.
  const end = response.end.bind(response);
  response.end = (body, ...rest) => {
    if (typeof body === 'string' && response.getHeader('Content-Type')?.startsWith('text/html') &&
        !response.hasHeader('Content-Disposition') && !response.headersSent) {
      if (response.statusCode === 200) {
        try { body = reviewLinks(body, path); } catch { /* A missing receipt must leave the native page usable. */ }
      }
      let tools = '';
      const project = path.match(/^\/studio\/projects\/([a-f0-9-]{36})(?:\/|$)/);
      if (project && response.statusCode === 200 && body.includes('<header class="site-header">')) {
        try {
          const digest = lastImport.get(project[1])?.sha256;
          if (/^[a-f0-9]{64}$/.test(digest)) tools =
            ' <a data-director-canvas href="' + director + '/#studio-canvas/' + digest + '">Open Director canvas</a>' +
            ' <a href="' + director + '/#studio-film/' + digest + '">Finish in Director</a>';
        } catch { /* Leave the general return link available during recovery. */ }
      }
      body = body.replace('<header class="site-header">', '<nav class="shell" aria-label="Director"><div class="reply-actions">' +
        '<a href="' + director + '/#gamebrain">← Return to Director</a>' + tools + '</div></nav><header class="site-header">');
    }
    return end(body, ...rest);
  };
  return native(request, response);
});
server.on('close', () => {
  anchors.close();
  store.close();
});
function finish() {
  server.close();
  server.closeAllConnections();
}
input.once('close', finish);
process.once('SIGTERM', finish);
server.listen(0, '127.0.0.1', () => {
  if (input.closed) return finish();
  process.stdout.write(String(server.address().port) + '\n');
});
