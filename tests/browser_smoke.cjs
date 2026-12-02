/* Own-app browser regression. No provider calls, assistant config changes or installs.
 * PLAYWRIGHT_MODULE=/absolute/path/to/playwright-core node tests/browser_smoke.cjs
 * Optional: BROWSER_EXECUTABLE, PYTHON, DIRECTOR_SMOKE_OUTPUT.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const {execFileSync, spawn} = require('node:child_process');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = path.resolve(__dirname, '..');
const fixture = fs.mkdtempSync(path.join(os.tmpdir(), 'director-browser-smoke-'));
const hosted = path.join(fixture, 'static-output');
const workspace = path.join(fixture, 'private');
fs.mkdirSync(hosted);
const python = process.env.PYTHON || 'python';
execFileSync(python, ['-c', [
  'from pathlib import Path',
  'import sys',
  'from director.catalog import Catalog',
  'catalog = Catalog(Path(sys.argv[1]))',
  'catalog.configure_sources({"sources": [{"id": source["id"], "enabled": False} for source in catalog.source_status()["sources"]]})'
].join('\n'), workspace], {cwd: root});
const server = spawn(python, ['-m', 'director', '--port', '0', '--no-browser', '--data-dir', workspace], {
  cwd: root, stdio: ['ignore', 'pipe', 'pipe'],
  env: {...process.env, DIRECTOR_SHARE_DIR: hosted, DIRECTOR_SHARE_BASE_URL: 'https://snapshot.example.invalid/'}
});
const errors = [];
let stderr = '';
let browser;
let page;
let success = false;
server.stderr.on('data', chunk => stderr += chunk.toString());
const ready = new Promise((resolve, reject) => {
  let output = '';
  const deadline = setTimeout(() => reject(Error('Director did not start: ' + stderr)), 15000);
  server.stdout.on('data', chunk => {
    output += chunk.toString();
    const match = output.match(/http:\/\/127\.0\.0\.1:\d+/);
    if (match) {clearTimeout(deadline); resolve(match[0]);}
  });
  server.on('exit', code => {clearTimeout(deadline); reject(Error(`Director exited (${code}): ${stderr}`));});
});
const checks = [];
const check = text => {checks.push(text); console.log('PASS ' + text);};

function writeDeck(file, images, stem) {
  execFileSync(python, ['-c', [
    'import base64, json, sys, zipfile',
    'with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as deck:',
    '    for index, image in enumerate(json.load(sys.stdin), 1):',
    '        deck.writestr(f"Fixture/{sys.argv[2]} {index}.jpg", base64.b64decode(image))'
  ].join('\n'), file, stem], {input: JSON.stringify(images)});
}

(async () => {
  const origin = await ready;
  const executablePath = process.env.BROWSER_EXECUTABLE || (process.platform === 'win32' && fs.existsSync('C:/Program Files/Google/Chrome/Application/chrome.exe') ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : undefined);
  browser = await chromium.launch({headless: true, executablePath});
  const context = await browser.newContext({viewport: {width: 1440, height: 1000}});
  page = await context.newPage();
  await page.clock.install();
  page.on('pageerror', error => errors.push(error.message));
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  function libraryResponse(collection, filter = {}) {
    return page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname === '/api/shots' && url.searchParams.get('collection') === collection &&
        Object.entries(filter).every(([field, value]) => url.searchParams.get(field) === value) && response.ok();
    });
  }
  async function chooseCollection(name, collection) {
    await Promise.all([libraryResponse(collection), page.getByRole('button', {name, exact: true}).click()]);
    await page.locator(`[data-reference-scope="${collection || 'all'}"][aria-pressed="true"]`).waitFor();
  }
  await Promise.all([libraryResponse('shotdeck'), page.goto(origin)]);
  await page.getByRole('heading', {name: 'Import a ShotDeck deck', exact: true}).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 0);
  assert.equal(await page.getByRole('link', {name: 'How to export a deck'}).getAttribute('href'), 'https://help.shotdeck.com/decks/export-a-deck/');
  assert.equal(await page.getByRole('link', {name: 'Browse ShotDeck'}).getAttribute('href'), 'https://shotdeck.com/');
  const newOnShotDeck = page.getByRole('link', {name: 'New on ShotDeck', exact: true});
  assert.equal(await newOnShotDeck.getAttribute('href'), 'https://community.shotdeck.com/tuesday-drops/');
  check('startup shows the empty ShotDeck library and links to the official deck export instructions');
  await chooseCollection('All references', null);
  await newOnShotDeck.waitFor({state: 'hidden'});
  await page.locator('.shot-card').first().waitFor();
  const initialCount = await page.locator('.shot-card').count();
  assert(initialCount > 1, 'Starter library must load');
  check('All references deliberately reveals the existing local library');
  const api = async (route, payload, method) => page.evaluate(async ({route, payload, method}) => {
    const {token} = await (await fetch('/api/session')).json();
    const response = await fetch(route, {method: method || (payload ? 'POST' : 'GET'), headers: {'X-Director-Token': token, 'Content-Type': 'application/json'}, body: payload ? JSON.stringify(payload) : undefined});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || response.status);
    return data;
  }, {route, payload, method});
  const originalBoard = (await api('/api/studio/boards')).boards[0];
  const firstShot = await page.locator('.shot-card').first().getAttribute('data-shot');
  const detail = await api('/api/shots/' + firstShot);
  await page.getByLabel('Search shots', {exact: true}).fill(detail.film);
  await page.waitForResponse(response => response.url().includes('/api/shots?') && response.url().includes('q='));
  assert(await page.locator('.shot-card').count() > 0);
  await page.getByLabel('Search shots', {exact: true}).fill('no-shot-can-match-this-regression-query');
  await page.getByText('No matching shots', {exact: true}).waitFor();
  await page.getByLabel('Search shots', {exact: true}).fill('');
  await page.locator('.shot-card').first().waitFor();
  check('search finds film metadata and handles empty results');
  await page.locator('.shot-card').first().locator('[data-inspect]').first().click();
  await page.locator('#dialog[open]').waitFor();
  if (await page.locator('#dialog [data-tag]').count()) {
    await page.locator('#dialog [data-tag]').first().click();
    await page.locator('.query-chips [data-clear]').first().waitFor();
    await page.locator('.query-chips [data-clear]').first().click();
    await page.locator('.shot-card').first().waitFor();
  } else await page.getByRole('button', {name: 'Close', exact: true}).click();
  const favoriteCard = page.locator('.shot-card').first();
  const favoriteShot = await favoriteCard.getAttribute('data-shot');
  await favoriteCard.locator('[data-fave]').click();
  await favoriteCard.locator('[data-fave][aria-pressed="true"]').waitFor();
  await page.locator('a[href="#favorites"]').click();
  await page.getByRole('heading', {name: 'Favorites', exact: true}).waitFor();
  await page.locator('.shot-card').first().waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  assert.equal(await page.locator('.shot-card').first().getAttribute('data-shot'), favoriteShot);
  check('detail tags filter results and favorites persist');
  await page.locator('.shot-card').first().locator('[data-pin]').click();
  await page.locator('#right-panel:not([hidden]) .mini-frame').first().waitFor();
  assert.equal((await api('/api/studio/boards/' + originalBoard.id)).board.frames.length, 1);
  await page.getByRole('button', {name: 'Close canvas', exact: true}).click();
  assert(await page.locator('#right-panel').isHidden());
  await page.locator('#open-board').click();
  await page.locator('#right-panel:not([hidden])').waitFor();
  await page.locator('.shot-card').first().dragTo(page.locator('#right-panel .drawer-drop'));
  await page.waitForFunction(() => document.querySelectorAll('#right-panel .mini-frame').length === 2);
  check('pin, retractable canvas drawer and drag-to-pin work');
  await page.locator('a[href="#canvas"]').click();
  await page.locator('.stage-frame').first().waitFor();
  const beforeMove = (await api('/api/studio/boards/' + originalBoard.id)).board.frames[0];
  const box = await page.locator('.stage-frame').first().boundingBox();
  await page.mouse.move(box.x + 30, box.y + 30);
  await page.mouse.down(); await page.mouse.move(box.x + 120, box.y + 80, {steps: 10}); await page.mouse.up();
  await page.waitForFunction(async ({id, x}) => (await (await fetch('/api/studio/boards/' + id)).json()).board.frames[0].x > x, {id: originalBoard.id, x: beforeMove.x});
  await page.locator('[data-note]').click();
  await page.locator('#dialog[open]').waitFor();
  await page.getByLabel('Direction', {exact: true}).fill('Smoke test continuity note');
  await page.getByRole('button', {name: 'Save changes', exact: true}).click();
  await page.locator('#dialog[open]').waitFor({state: 'hidden'});
  await page.getByText('Smoke test continuity note', {exact: true}).first().waitFor();
  await page.reload(); await page.locator('.stage-frame').first().waitFor();
  const afterReload = (await api('/api/studio/boards/' + originalBoard.id)).board;
  assert(afterReload.frames[0].x > beforeMove.x);
  assert(afterReload.frames.some(frame => frame.notes === 'Smoke test continuity note'));
  check('spatial moves and notes survive page reload');
  await page.getByRole('button', {name: 'Export', exact: true}).click();
  const shareForm = page.locator('[data-publish-share]');
  await shareForm.waitFor();
  async function readDownload(button) {
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', {name: button, exact: true}).click()
    ]);
    return fs.promises.readFile(await download.path(), 'utf8');
  }
  const exported = JSON.parse(await readDownload('Editable Director project'));
  assert.equal(exported.board.id, originalBoard.id);
  assert.equal(exported.board.frames.length, 3);
  const referenced = [...new Set(afterReload.frames.map(frame => frame.shot_id).filter(Boolean))].sort();
  assert.deepEqual(exported.shots.map(shot => shot.id).sort(), referenced);
  for (const shot of exported.shots) {
    assert.match(shot.data_url, /^data:image\/jpeg;base64,/);
    assert(shot.attribution && shot.license);
  }
  const contactSheet = await readDownload('Printable contact sheet (HTML / PDF)');
  assert(contactSheet.includes('Smoke test continuity note'));
  assert(contactSheet.includes('data:image/jpeg;base64,'));
  assert(!contactSheet.includes(fixture));
  check('portable project and printable contact sheet download with the selected board, images, notes and credit');
  assert.equal(await shareForm.locator('input:checked').count(), 0);
  assert.deepEqual(fs.readdirSync(hosted), []);
  await shareForm.locator('[name=share-frame]').first().check();
  const publish = shareForm.getByRole('button', {name: 'Publish selected snapshot'});
  await publish.click();
  assert.deepEqual(fs.readdirSync(hosted), []);
  await shareForm.locator('[name=public-title]').fill('Review snapshot');
  await shareForm.locator('[name=rights]').check();
  await shareForm.locator('[name=public]').check();
  await publish.click();
  const revoke = page.getByRole('button', {name: 'Revoke this link'});
  await revoke.waitFor();
  const [token] = fs.readdirSync(hosted);
  assert.match(token, /^[A-Za-z0-9_-]{32}$/);
  assert.deepEqual(fs.readdirSync(path.join(hosted, token)).sort(), ['frame-001.jpg', 'index.html', 'style.css']);
  const snapshot = fs.readFileSync(path.join(hosted, token, 'index.html'), 'utf8');
  assert(snapshot.includes('Review snapshot'));
  assert(!snapshot.includes('Smoke test continuity note'));
  page.once('dialog', dialog => dialog.dismiss());
  await revoke.click();
  assert(fs.existsSync(path.join(hosted, token, 'index.html')));
  page.once('dialog', dialog => dialog.accept());
  await revoke.click();
  await page.getByText('Revoked', {exact: true}).waitFor();
  assert.deepEqual(fs.readdirSync(hosted), []);
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  check('deliberate snapshot publication and cancel/confirm revocation work against isolated static files');
  await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await page.getByRole('button', {name: 'New project', exact: true}).click();
  await page.getByLabel('Project title', {exact: true}).fill('Isolated second project');
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  await page.getByRole('heading', {name: 'Isolated second project', exact: true}).waitFor();
  const secondBoard = (await api('/api/studio/boards')).boards.find(board => board.title === 'Isolated second project');
  assert.equal(secondBoard.frames.length, 0);
  await page.locator('#nav a[href="#library"]').click();
  await page.getByRole('heading', {name: 'Import a ShotDeck deck', exact: true}).waitFor();
  await chooseCollection('All references', null);
  await page.locator('.shot-card').first().waitFor();
  await page.locator('.shot-card').first().locator('[data-pin]').click();
  await page.locator('#right-panel .mini-frame').first().waitFor();
  assert.equal((await api('/api/studio/boards/' + secondBoard.id)).board.frames.length, 1);
  assert.equal((await api('/api/studio/boards/' + originalBoard.id)).board.frames.length, 3);
  check('new project and pinning preserve independent board contents');
  await page.locator('a[href="#film"]').click();
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  // Exercise a real local export. Never click a subscription send or remote MCP action.
  await page.getByRole('button', {name: 'Render local MP4', exact: true}).click();
  await page.locator('.production-video').waitFor({timeout: 60000});
  const filmSource = await page.locator('.production-video').getAttribute('src');
  assert.equal((await page.request.get(origin + filmSource)).status(), 200);
  const jobs = await api('/api/studio/production/status?board_id=' + secondBoard.id);
  assert(jobs.jobs.length > 0 && jobs.jobs.every(job => job.board_id === secondBoard.id));
  await page.locator('[data-project="' + originalBoard.id + '"]').click();
  await page.locator('[data-project="' + originalBoard.id + '"].chosen').waitFor();
  await page.locator('.production-video').waitFor({state: 'hidden'});
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  assert.equal(await page.locator('.production-video').count(), 0, 'Other-project film must not be displayed');
  assert.equal((await api('/api/studio/production/status?board_id=' + originalBoard.id)).jobs.length, 0);
  check('real local MP4 renders and production display does not leak another project');
  await page.locator('a[href="#book"]').click();
  await page.getByRole('heading', {name: 'Field guide', exact: true}).waitFor();
  await page.getByRole('button', {name: 'Production skills', exact: true}).click();
  await page.waitForTimeout(250);
  await page.getByRole('button', {name: 'AI chat', exact: true}).click();
  await page.locator('#left-panel .chat-compose').waitFor();
  await page.locator('#left-panel textarea').fill('Unsent fixture draft');
  await page.getByRole('button', {name: 'Close chat', exact: true}).click();
  await page.locator('#float-chat').click();
  await page.locator('#chat-float-panel:not([hidden]) .chat-compose').waitFor();
  assert.equal(await page.locator('#chat-float-panel textarea').inputValue(), 'Unsent fixture draft');
  await page.getByRole('button', {name: 'Close chat', exact: true}).click();
  check('guides and retractable/floating chat views work without provider sends');
  await page.locator('#import-button').click();
  await page.getByLabel('Reference image or clip', {exact: true}).setInputFiles({name:'unique-synthetic-fixture.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aXioAAAAASUVORK5CYII=','base64')});
  await page.getByLabel('Shot title', {exact: true}).fill('Smoke fixture image import');
  await page.getByLabel('Film or project', {exact: true}).fill('Smoke fixture');
  await page.getByRole('button', {name: 'Import into library', exact: true}).click();
  await page.locator('#dialog[open]').waitFor({state: 'hidden'});
  assert((await api('/api/shots?q=Smoke+fixture+image+import')).shots.some(shot => shot.title === 'Smoke fixture image import'));
  check('local owned-image import succeeds');

  await chooseCollection('ShotDeck', 'shotdeck');
  const fixtureImages = await page.evaluate(() => ['#126888', '#5d354f', '#5b6a33'].map(color => {
    const image = document.createElement('canvas');
    image.width = 96;
    image.height = 72;
    const drawing = image.getContext('2d');
    drawing.fillStyle = color;
    drawing.fillRect(0, 0, image.width, image.height);
    drawing.fillStyle = '#f2deb8';
    drawing.fillRect(11, 7, 61, 40);
    return image.toDataURL('image/jpeg', 0.9).split(',')[1];
  }));
  const deck = path.join(fixture, 'synthetic-deck.zip');
  writeDeck(deck, fixtureImages.slice(0, 2), 'Synthetic frame');
  await page.getByRole('button', {name: 'Choose a deck ZIP', exact: true}).click();
  await page.getByText('shotdeck-inbox', {exact: true}).waitFor();
  const fileInput = page.getByLabel('ShotDeck deck ZIP', {exact: true});
  await fileInput.setInputFiles(deck);
  const arrival = path.join(fixture, 'inbox-fixture.zip');
  writeDeck(arrival, fixtureImages.slice(2), 'Inbox frame');
  const inbox = path.join(workspace, 'shotdeck-inbox');
  fs.renameSync(arrival, path.join(inbox, path.basename(arrival)));
  const deadline = Date.now() + 20000;
  let inboxTotal = 0;
  while (!inboxTotal && Date.now() < deadline) {
    inboxTotal = (await api('/api/shotdeck/status')).total;
    if (!inboxTotal) await delay(250);
  }
  assert.equal(inboxTotal, 1);
  await page.clock.fastForward(6000);
  assert.equal(await page.locator('.shot-card').count(), 0);
  assert.equal(await fileInput.evaluate(input => input.files[0].name), 'synthetic-deck.zip');
  await page.getByRole('dialog', {name: 'Import a ShotDeck deck'}).getByRole('button', {name: 'Close', exact: true}).click();
  await page.clock.fastForward(6000);
  await page.locator('.shot-card').filter({hasText: 'Inbox frame 1'}).waitFor({timeout: 5000});
  check('the running inbox imports a new ZIP into the open library after its import dialog closes');

  await page.getByRole('button', {name: 'Import ShotDeck deck', exact: true}).click();
  await fileInput.setInputFiles(deck);
  const [deckResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/shotdeck/import'),
    page.getByRole('button', {name: 'Import deck', exact: true}).click()
  ]);
  assert.equal(deckResponse.status(), 201);
  assert.equal(await deckResponse.request().headerValue('content-type'), 'application/zip');
  const {imported, ids} = await deckResponse.json();
  assert.equal(imported, 2);
  const firstDeckCard = page.locator(`.shot-card[data-shot="${ids[0]}"]`);
  await firstDeckCard.waitFor();
  assert.equal(await page.locator('.shot-card').count(), 3);
  assert.equal(await page.getByRole('button', {name: 'Set shot type', exact: true}).count(), 3);
  const originalImage = await page.request.get(origin + await firstDeckCard.locator('img').getAttribute('src'));
  assert.deepEqual(await originalImage.body(), Buffer.from(fixtureImages[0], 'base64'));
  assert.equal(await firstDeckCard.locator('img').evaluate(image => getComputedStyle(image).objectFit), 'contain');
  await newOnShotDeck.waitFor();
  check('ShotDeck ZIP import keeps each original JPEG private and unmodified, with no inferred shot type');

  await firstDeckCard.getByRole('button', {name: 'Set shot type', exact: true}).click();
  const framingDialog = page.getByRole('dialog', {name: 'Set shot type'});
  await framingDialog.getByLabel('Shot type', {exact: true}).fill('Wide shot');
  await framingDialog.getByLabel('Film', {exact: true}).fill('Synthetic fixture film');
  await framingDialog.getByLabel('Shot title', {exact: true}).fill('A rectangular field');
  await framingDialog.getByRole('button', {name: 'Save shot type', exact: true}).click();
  await firstDeckCard.getByRole('button', {name: 'Wide shot', exact: true}).waitFor();
  assert.equal(await firstDeckCard.locator('.caption > div > :first-child').textContent(), 'Wide shot');
  assert.equal(await firstDeckCard.locator('.shot-title').textContent(), 'A rectangular field');
  assert.equal(await firstDeckCard.locator('.caption p').textContent(), 'Synthetic fixture film');
  await firstDeckCard.locator('[data-pin]').click();
  await page.locator('#right-panel .mini-frame').filter({hasText: 'Wide shot · A rectangular field'}).waitFor();
  const pinned = (await api('/api/studio/boards/' + originalBoard.id)).board.frames.find(frame => frame.shot_id === ids[0]);
  assert.equal(pinned.title, 'Wide shot · A rectangular field');
  assert.deepEqual(await page.getByRole('combobox', {name: 'Film', exact: true}).locator('option').allTextContents(), ['All films', 'Synthetic fixture film']);
  await Promise.all([
    libraryResponse('shotdeck', {shot_size: 'Wide shot'}),
    page.getByRole('combobox', {name: 'Shot type', exact: true}).selectOption('Wide shot')
  ]);
  await page.getByText('Shot type / Wide shot', {exact: true}).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  await Promise.all([
    libraryResponse('shotdeck', {q: 'Smoke fixture image import'}),
    page.getByLabel('Search shots', {exact: true}).fill('Smoke fixture image import')
  ]);
  await page.getByRole('heading', {name: 'No matching shots', exact: true}).waitFor();
  await page.locator('a[href="#titles"]').click();
  await page.getByRole('button', {name: /Synthetic fixture film/}).waitFor();
  assert.equal(await page.locator('.film-tile').count(), 1);
  check('assigned framing appears immediately below the still, with scoped filters, search and title counts');

  await page.locator('a[href="#feeds"]').click();
  const inboxStatus = page.getByRole('region', {name: 'ShotDeck inbox', exact: true});
  await inboxStatus.getByText('1 deck processed', {exact: true}).waitFor();
  fs.writeFileSync(path.join(inbox, 'retry-fixture.zip'), 'Incomplete ZIP');
  await page.getByRole('button', {name: 'Refresh now', exact: true}).click();
  await inboxStatus.getByText('1 deck processed · 1 awaiting retry', {exact: true}).waitFor();
  await inboxStatus.getByText(/retry-fixture\.zip/).waitFor();
  await page.reload();
  await inboxStatus.getByText(/retry-fixture\.zip/).waitFor();
  check('Shot sources shows the saved inbox import count and retry error after reload');

  assert.deepEqual(errors, [], 'No uncaught browser exceptions');
  if (process.env.DIRECTOR_SMOKE_OUTPUT) {
    fs.mkdirSync(process.env.DIRECTOR_SMOKE_OUTPUT, {recursive: true});
    await page.screenshot({path: path.join(process.env.DIRECTOR_SMOKE_OUTPUT, 'browser-smoke.png'), fullPage: true});
    fs.writeFileSync(path.join(process.env.DIRECTOR_SMOKE_OUTPUT, 'browser-smoke.json'), JSON.stringify({checks, errors, dataDirectory: fixture}, null, 2));
  }
  success = true;
  console.log(`PASS ${checks.length} browser journey checks`);
})().catch(async error => {
  console.error(error.stack);
  if (page) console.error('Visible application state: ' + (await page.locator('#main').innerText()).slice(0,3000));
  console.error('Browser errors: ' + JSON.stringify(errors));
  console.error('Fixture retained at ' + fixture); process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  server.kill();
  if (success) server.once('exit', () => fs.rmSync(fixture, {recursive: true, force: true}));
});
