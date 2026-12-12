/* Isolated workspace journey. PLAYWRIGHT_MODULE and BROWSER_EXECUTABLE match browser_smoke.cjs. */
const assert = require('node:assert/strict');
const {execFileSync, spawn} = require('node:child_process');
const {once} = require('node:events');
const {existsSync} = require('node:fs');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');

const root = path.resolve(__dirname, '..');
const python = process.env.PYTHON || 'python';
const server = spawn(python, ['-B', '-c', [
  'from director.server import LocalServer',
  'from tempfile import TemporaryDirectory',
  'from threading import Thread',
  'with TemporaryDirectory(prefix="director-shotdeck-links-") as workspace, LocalServer(0, workspace, False) as server:',
  '    Thread(target=server.serve_forever, daemon=True).start()',
  '    print(server.origin, flush=True)',
  '    try: input()',
  '    finally: server.shutdown()',
].join('\n')], {cwd: root, stdio: ['pipe', 'pipe', 'inherit']});
const exited = once(server, 'exit');
const output = createInterface({input: server.stdout});
const portReady = once(output, 'line', {signal: AbortSignal.timeout(15000)});
const shelf = '/api/shotdeck/links';
const source = id => 'https://shotdeck.com/shots?shotId=' + id;
const firstCode = 'AB12CD34';
const secondCode = 'FIXTURE2';
const boardTitle = 'Saved links fixture';
const button = (scope, name) => scope.getByRole('button', {name, exact: true});

let browser;
(async () => {
  const [origin] = await Promise.race([portReady, exited.then(([code]) => {
    throw Error('Director exited before the fixture was ready (' + code + ').');
  })]);
  output.close();
  const windowsChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const executablePath = process.env.BROWSER_EXECUTABLE ||
    (process.platform === 'win32' && existsSync(windowsChrome) ? windowsChrome : undefined);
  browser = await chromium.launch({headless: true, executablePath});
  const context = await browser.newContext({viewport: {width: 1440, height: 900}});
  const outbound = [];
  const mediaRequests = [];
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {
      outbound.push(url.href);
      return route.abort();
    }
    if (url.pathname.startsWith('/media/')) mediaRequests.push(url.pathname);
    return route.continue();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const api = (endpoint, payload) => page.evaluate(async ({endpoint, payload}) => {
    const {api} = await import('/ui.js');
    return api(endpoint, payload);
  }, {endpoint, payload});
  const list = () => api(shelf + '?offset=0&limit=50&view=all');
  const response = (endpoint, method = 'POST') => page.waitForResponse(res =>
    new URL(res.url()).pathname === endpoint && res.request().method() === method);

  const libraryEntry = page.locator('#main [data-open-shot-links]');
  const drawer = page.locator('#right-panel');
  const toggle = page.locator('#open-board[data-canvas-toggle]');
  const dialog = page.getByRole('dialog', {name: 'ShotDeck links', exact: true});
  const field = dialog.getByLabel('Paste ShotDeck links', {exact: true});
  const row = id => dialog.locator('[data-saved-shot="' + id + '"]');
  const status = (id, label) => row(id).locator('[data-link-status]')
    .and(page.getByText(label, {exact: true}));
  const filter = name => dialog.getByRole('tab', {name, exact: true}).click();
  const close = () => button(dialog, 'Close').click();

  await page.goto(origin + '/#library?collection=shotdeck');
  await libraryEntry.waitFor();
  const {board} = await api('/api/studio/boards', {title: boardTitle, frames: []});
  const readPins = async () => (await api('/api/studio/boards/' + board.id)).board.frames
    .map(frame => frame.shot_id);
  await page.evaluate(id => localStorage.setItem('director.project', id), board.id);
  await page.reload();

  await libraryEntry.click();
  await field.fill('https://shotdeck.com.invalid/shots?shotId=' + firstCode);
  await button(dialog, 'Save links').click();
  await dialog.locator('[data-link-form-status]').filter({hasText: /\S/}).waitFor();
  assert.equal((await list()).total, 0, 'A lookalike host cannot create a saved link');
  await close();

  await toggle.click();
  await drawer.locator('[data-open-shot-links]').click();
  await dialog.waitFor();
  await close();
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();

  const filtered = 'https://shotdeck.com/shots?movie=1234~Test+Film&shotId=' + firstCode;
  const dropped = await page.evaluateHandle(url => {
    const transfer = new DataTransfer();
    transfer.setData('text/uri-list', url);
    return transfer;
  }, filtered);
  await toggle.dispatchEvent('dragover', {dataTransfer: dropped});
  await toggle.dispatchEvent('drop', {dataTransfer: dropped});
  await dropped.dispose();
  await field.waitFor();
  assert.equal(await field.inputValue(), source(firstCode));
  assert.equal((await list()).total, 0, 'Dropping a link leaves it in the draft until Save links is pressed');
  assert.deepEqual(await readPins(), []);

  const [droppedSave] = await Promise.all([response(shelf), button(dialog, 'Save links').click()]);
  assert(droppedSave.ok(), await droppedSave.text());
  assert.equal((await droppedSave.json()).added, 1);
  await status(firstCode, 'Waiting').waitFor();

  await field.fill([filtered, source(firstCode), source(secondCode)].join('\n'));
  const [saved] = await Promise.all([response(shelf), button(dialog, 'Save links').click()]);
  assert(saved.ok(), await saved.text());
  assert.equal((await saved.json()).added, 1);
  await status(firstCode, 'Waiting').waitFor();
  await status(secondCode, 'Waiting').waitFor();
  const waiting = await list();
  assert.deepEqual([waiting.total, waiting.ready, waiting.waiting], [2, 0, 2]);
  assert.deepEqual(waiting.items.map(item => item.source_url).sort(), [source(firstCode), source(secondCode)]);
  assert(waiting.items.every(item => item.status === 'waiting' && item.shot === null));
  const sourceLink = row(firstCode).getByRole('link', {name: 'Open source', exact: true});
  assert.equal(await sourceLink.getAttribute('href'), source(firstCode));
  assert.equal(await sourceLink.getAttribute('target'), '_blank');
  assert.equal(await button(row(firstCode), 'Pin').count(), 0);
  assert.deepEqual(mediaRequests, [], 'Saving waiting links does not request media');
  assert.deepEqual(outbound, [], 'Saving links leaves ShotDeck unopened');
  assert.equal(context.pages().length, 1);
  await close();

  const firstId = await page.evaluate(async code => {
    const {api} = await import('/ui.js');
    const canvas = document.createElement('canvas');
    canvas.width = 96;
    canvas.height = 64;
    const context = canvas.getContext('2d');
    context.fillStyle = '#186c70';
    context.fillRect(0, 0, canvas.width, canvas.height);
    const jpeg = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg'));
    const {ids} = await api('/api/shotdeck/import-jpeg?' + new URLSearchParams({filename: 'Fixture arrival_' + code + '.jpg'}), jpeg);
    return ids[0];
  }, firstCode);
  const deck = execFileSync(python, ['-B', '-c', [
    'import sys',
    'from media_fixtures import PATTERN_JPEG, deck',
    'sys.stdout.buffer.write(deck(("Fixture hill.jpg", PATTERN_JPEG)).getvalue())',
  ].join('\n')], {cwd: path.join(root, 'tests')});
  const {token} = await (await page.request.get(origin + '/api/session')).json();
  const zipImport = await page.request.post(origin + '/api/shotdeck/import', {
    headers: {'Content-Type': 'application/zip', 'Origin': origin, 'X-Director-Token': token},
    data: deck,
  });
  assert(zipImport.ok(), await zipImport.text());
  const {ids: [secondId]} = await zipImport.json();
  const ids = [firstId, secondId];
  const beforeAttach = await api('/api/shots/' + secondId);
  assert.equal((await list()).items.find(item => item.shotdeck_id === secondCode).status, 'waiting');

  await page.reload();
  await page.locator('.shot-card[data-shot="' + secondId + '"] .still [data-inspect]').click();
  const inspector = page.getByRole('dialog');
  await inspector.getByText('Attach ShotDeck link', {exact: true}).click();
  const comparison = inspector.getByRole('link', {name: 'Compare shot ' + secondCode + ' on ShotDeck', exact: true});
  await inspector.getByLabel('Shot address', {exact: true}).fill(source(secondCode));
  assert.equal(await comparison.getAttribute('href'), source(secondCode));
  const confirmation = inspector.getByRole('checkbox', {name: 'I checked that both images show this exact frame.', exact: true});
  assert(await confirmation.evaluate(control => control.validity.valueMissing));
  await confirmation.check();
  const [attached] = await Promise.all([response(shelf + '/attach'), button(inspector, 'Attach link').click()]);
  assert(attached.ok(), await attached.text());
  const attachedShot = await attached.json();
  assert.equal(attachedShot.id, secondId);
  assert.equal(attachedShot.source_url, source(secondCode));
  assert.equal(attachedShot.original_sha256, beforeAttach.original_sha256);
  await inspector.getByText('Attach ShotDeck link', {exact: true}).waitFor({state: 'hidden'});
  await button(inspector, 'Close').click();

  await libraryEntry.click();
  await status(firstCode, 'Ready').waitFor();
  await status(secondCode, 'Ready').waitFor();
  const ready = await list();
  assert.deepEqual(ready.items.map(item => item.shot.id).sort(), [...ids].sort());
  await filter('Waiting');
  await dialog.getByText('No links are waiting for an original or review.', {exact: true}).waitFor();
  await filter('Ready');
  await status(firstCode, 'Ready').waitFor();
  const pinRequest = '/api/studio/boards/pin';
  const image = row(firstCode).locator('img');
  const [dragPin] = await Promise.all([response(pinRequest), image.dragTo(dialog.locator('[data-canvas-toggle]'))]);
  assert(dragPin.ok(), await dragPin.text());
  await drawer.waitFor();
  assert.deepEqual(await readPins(), [ids[0]]);
  const [repeatDrag] = await Promise.all([response(pinRequest), image.dragTo(drawer.locator('[data-drop]'))]);
  assert.equal((await repeatDrag.json()).added, 0);
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  const [singlePin] = await Promise.all([response(pinRequest), button(row(firstCode), 'Pin').click()]);
  assert(singlePin.ok(), await singlePin.text());
  assert.deepEqual(await readPins(), [ids[0]]);
  assert.equal((await singlePin.json()).added, 0);
  for (const code of [firstCode, secondCode]) {
    await row(code).getByRole('checkbox', {name: /^Select /}).check();
  }
  const [batchPin] = await Promise.all([
    response(pinRequest), dialog.getByRole('button', {name: /^Pin selected/}).click(),
  ]);
  assert(batchPin.ok(), await batchPin.text());
  assert.equal((await batchPin.json()).added, 1);
  assert.deepEqual(await readPins(), ids, 'The batch pins the other original and preserves one copy of the first');
  await close();

  await page.setViewportSize({width: 390, height: 844});
  await libraryEntry.click();
  await status(firstCode, 'Ready').waitFor();
  assert.equal(await dialog.evaluate(node => node.scrollWidth - node.clientWidth), 0);
  const [removed] = await Promise.all([
    response(shelf + '/remove'), button(row(firstCode), 'Forget link').click(),
  ]);
  assert(removed.ok(), await removed.text());
  assert.equal((await removed.json()).removed, 1);
  await row(firstCode).waitFor({state: 'hidden'});
  await status(secondCode, 'Ready').waitFor();
  assert.deepEqual((await list()).items.map(item => item.source_url), [source(secondCode)]);
  assert.equal((await api('/api/shots/' + ids[0])).id, ids[0], 'Forgetting a link preserves the original');
  assert.deepEqual(await readPins(), ids);
  assert.deepEqual(errors, []);
  assert.deepEqual(outbound, []);
  assert.equal(context.pages().length, 1);
  console.log('PASS saved ShotDeck links from library and Canvas, canonical drop, validation, import, confirmed attachment, unique pins and mobile removal');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  if (server.pid && server.exitCode === null && server.signalCode === null) server.stdin.end('\n');
  await exited;
});
