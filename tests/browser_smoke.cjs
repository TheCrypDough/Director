/* Own-app browser regression. No provider calls, assistant config changes or installs.
 * PLAYWRIGHT_MODULE=/absolute/path/to/playwright-core node tests/browser_smoke.cjs
 * Optional: BROWSER_EXECUTABLE, PYTHON, DIRECTOR_SMOKE_OUTPUT.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = path.resolve(__dirname, '..');
const fixture = fs.mkdtempSync(path.join(os.tmpdir(), 'director-browser-smoke-'));
const hosted = path.join(fixture, 'static-output');
fs.mkdirSync(hosted);
const server = spawn(process.env.PYTHON || 'python', ['-m', 'director', '--port', '0', '--offline', '--no-browser', '--data-dir', path.join(fixture, 'private')], {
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

(async () => {
  const origin = await ready;
  const executablePath = process.env.BROWSER_EXECUTABLE || (process.platform === 'win32' && fs.existsSync('C:/Program Files/Google/Chrome/Application/chrome.exe') ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : undefined);
  browser = await chromium.launch({headless: true, executablePath});
  const context = await browser.newContext({viewport: {width: 1440, height: 1000}});
  page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await page.goto(origin);
  await page.locator('.shot-card').first().waitFor();
  const initialCount = await page.locator('.shot-card').count();
  assert(initialCount > 1, 'Starter library must load');
  check('library loads local seeded shots without external requests');
  const api = async (route, payload, method) => page.evaluate(async ({route, payload, method}) => {
    const {token} = await (await fetch('/api/session')).json();
    const response = await fetch(route, {method: method || (payload ? 'POST' : 'GET'), headers: {'X-Director-Token': token, 'Content-Type': 'application/json'}, body: payload ? JSON.stringify(payload) : undefined});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || response.status);
    return data;
  }, {route, payload, method});
  async function selectQuickFilter(name, field, value) {
    const select = page.getByRole('combobox', {name, exact: true});
    await select.waitFor({state: 'visible'});
    await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === '/api/shots' && url.searchParams.get(field) === (value || null) && response.ok();
      }),
      select.selectOption(value)
    ]);
    const chip = page.locator(`.query-chips [data-clear="${field}"]`);
    await chip.waitFor({state: value ? 'visible' : 'hidden'});
  }
  await selectQuickFilter('Film', 'film', 'Nosferatu');
  await selectQuickFilter('Shot type', 'shot_size', 'Wide shot');
  const filtered = page.locator('.shot-card');
  await filtered.first().waitFor({state: 'visible'});
  const captions = await filtered.locator('.caption p').allTextContents();
  assert(captions.length > 1 && captions.every(caption => caption.startsWith('Nosferatu ')));
  const typedTitles = await filtered.locator('.shot-title').allTextContents();
  assert(typedTitles.every(title => title.startsWith('Wide shot · ') && !title.startsWith('Wide shot · Wide shot · ')));
  check('visible Film and Shot type filters compose and render a single type prefix on each title');
  await selectQuickFilter('Shot type', 'shot_size', '');
  await selectQuickFilter('Film', 'film', '');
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
  await page.locator('#nav a[href="#library"]').click();
  await page.locator('.shot-card').first().waitFor({state: 'visible'});
  if (process.env.DIRECTOR_README_SCREENSHOT) {
    assert.equal(await page.getByRole('combobox', {name: 'Sort shots'}).inputValue(), 'featured');
    const firstPicks = await page.locator('.shot-card .caption p').allTextContents();
    assert(new Set(firstPicks.slice(0, 6)).size >= 4, 'Featured shelf should show several films');
    await page.waitForFunction(() => [...document.querySelectorAll('.shot-card img')].filter(image => {
      const bounds = image.getBoundingClientRect();
      return bounds.bottom > 0 && bounds.top < innerHeight;
    }).every(image => image.complete && image.naturalWidth > 0));
    await page.locator('#notice.visible').waitFor({state: 'hidden'});
    fs.mkdirSync(path.dirname(process.env.DIRECTOR_README_SCREENSHOT), {recursive: true});
    await page.screenshot({path: process.env.DIRECTOR_README_SCREENSHOT, animations: 'disabled'});
  }
  // Use the known CC BY 3.0 seed when exercising the public-sharing path.
  await selectQuickFilter('Film', 'film', 'Sintel');
  const licensedCard = page.locator('.shot-card').first();
  const licensedShot = await licensedCard.getAttribute('data-shot');
  assert.equal((await api('/api/shots/' + licensedShot)).license, 'CC BY 3.0');
  await licensedCard.dragTo(page.locator('#right-panel .drawer-drop'));
  await page.waitForFunction(() => document.querySelectorAll('#right-panel .mini-frame').length === 2);
  await selectQuickFilter('Film', 'film', '');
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
  const licensedFrame = afterReload.frames.find(frame => frame.shot_id === licensedShot);
  assert(licensedFrame, 'The board must contain the selected CC BY reference');
  await shareForm.locator(`[name=share-frame][value="${licensedFrame.id}"]`).check();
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
  await page.locator('#nav a[href="#library"]').click(); await page.locator('.shot-card').first().waitFor();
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
