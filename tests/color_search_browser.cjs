/* Isolated workspace journey. PLAYWRIGHT_MODULE and BROWSER_EXECUTABLE match browser_smoke.cjs. */
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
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
  'with TemporaryDirectory(prefix="director-color-search-") as workspace, LocalServer(0, workspace, False) as server:',
  '    Thread(target=server.serve_forever, daemon=True).start()',
  '    print(server.origin, flush=True)',
  '    try: input()',
  '    finally: server.shutdown()',
].join('\n')], {cwd: root, stdio: ['pipe', 'pipe', 'inherit']});
const exited = once(server, 'exit');
const output = createInterface({input: server.stdout});
const originReady = once(output, 'line', {signal: AbortSignal.timeout(15000)});
const endpoint = '/api/color-search';
const red = '#b5243c';
const wide = 'Wide shot';
const closeup = 'Close-up';

let browser;
(async () => {
  const [origin] = await Promise.race([originReady, exited.then(([code]) => {
    throw Error('Director exited before the fixture was ready (' + code + ').');
  })]);
  output.close();
  const windowsChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const executablePath = process.env.BROWSER_EXECUTABLE ||
    (process.platform === 'win32' && existsSync(windowsChrome) ? windowsChrome : undefined);
  browser = await chromium.launch({headless: true, executablePath});
  const context = await browser.newContext({viewport: {width: 1440, height: 900}});
  const outbound = [];
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    outbound.push(url.href);
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const api = (endpoint, payload) => page.evaluate(async ({endpoint, payload}) => {
    const {api} = await import('/ui.js');
    return api(endpoint, payload);
  }, {endpoint, payload});
  const requestTo = (endpoint, method = 'POST', candidatePage) => page.waitForResponse(response => {
    const request = response.request();
    return new URL(response.url()).pathname === endpoint && request.method() === method &&
      (candidatePage === undefined || request.postDataJSON().page === candidatePage);
  });
  const readResponse = async response => {
    assert(response.ok(), await response.text());
    return response.json();
  };
  const byDistance = result => result.shots.slice().sort((a, b) => a.color_distance - b.color_distance);

  const importFixtures = fixtures => page.evaluate(async fixtures => {
    const {api} = await import('/ui.js');
    const shots = [];
    for (const {film, color, size, code, width, height} of fixtures) {
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      const drawing = canvas.getContext('2d');
      drawing.fillStyle = color;
      drawing.fillRect(0, 0, width, height);
      if (code) {
        const jpeg = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 1));
        const params = new URLSearchParams({filename: film + '_' + code + '.jpg', shot_size: size});
        const {ids} = await api('/api/shotdeck/import-jpeg?' + params, jpeg);
        shots.push(await api('/api/shots/' + ids[0]));
      } else {
        shots.push(await api('/api/shots', {
          title: film, film, shot_size: size, data_url: canvas.toDataURL(),
        }));
      }
    }
    return shots;
  }, fixtures);

  await page.goto(origin + '/#library?collection=shotdeck');
  await page.getByRole('heading', {name: 'Import ShotDeck references'}).waitFor();
  const [scarlet, burgundy, blue, peach, personal] = await importFixtures([
    {film: 'Scarlet arch', color: red, size: wide, code: 'COLOR001', width: 96, height: 64},
    {film: 'Burgundy studio', color: '#a82e41', size: wide, code: 'COLOR002', width: 128, height: 80},
    {film: 'Blue harbor', color: '#245bc1', size: wide, code: 'COLOR003', width: 128, height: 80},
    {film: 'Peach room', color: '#be3d51', size: closeup, code: 'COLOR004', width: 72, height: 96},
    {film: 'Personal color fixture', color: red, size: wide, width: 100, height: 70},
  ]);
  const {board} = await api('/api/studio/boards', {title: 'Color search fixture', frames: []});
  await page.evaluate(id => localStorage.setItem('director.project', id), board.id);
  await page.reload();

  const entry = page.locator('#color-search');
  const dialog = page.getByRole('dialog');
  const form = dialog.locator('[data-color-form]');
  const picker = form.locator('input[type=color]');
  const hexInput = form.getByLabel('Hex value', {exact: true});
  const keepFilters = form.getByLabel('Keep library filters', {exact: true});
  const submit = form.locator('[data-color-submit]');
  const status = dialog.locator('[data-color-status]');
  const results = dialog.locator('[data-color-results]');
  const matches = results.locator('button[data-color-match]');
  const close = () => dialog.getByRole('button', {name: 'Close', exact: true}).click();
  const shotType = page.locator('[data-quick=shot_size]');
  const scarletCard = page.locator('.shot-card[data-shot="' + scarlet.id + '"]');

  await scarletCard.waitFor();
  await entry.focus();
  await entry.press('Enter');
  await picker.waitFor();
  assert(await picker.isEnabled());
  const deepRedGel = form.getByRole('button', {name: 'Deep red', exact: true});
  await deepRedGel.press('Enter');
  assert.equal(await deepRedGel.getAttribute('aria-pressed'), 'true');
  assert.equal(await picker.inputValue(), '#a72f44');
  await hexInput.fill('#vermilion');
  assert.equal(await hexInput.getAttribute('aria-invalid'), 'true');
  assert(await submit.isDisabled());
  await picker.fill(red);
  assert.equal(await picker.inputValue(), red);
  assert.equal((await hexInput.inputValue()).toLowerCase(), red);
  const [initialResponse] = await Promise.all([requestTo(endpoint), submit.press('Enter')]);
  const initial = await readResponse(initialResponse);
  assert.equal(initialResponse.request().postDataJSON().color.toLowerCase(), red);
  assert.equal(initialResponse.request().postDataJSON().filters.collection, 'shotdeck');
  assert.equal(initialResponse.request().postDataJSON().page, 1);
  assert.equal(byDistance(initial)[0].id, scarlet.id, 'The closest local color has the smallest distance');
  assert.deepEqual(initial.shots.map(shot => shot.id).sort(),
    [scarlet.id, burgundy.id, blue.id, peach.id].sort());
  assert(!initial.shots.some(shot => shot.id === personal.id), 'The ShotDeck scope excludes personal imports');
  await matches.first().filter({hasText: scarlet.film}).waitFor();
  assert.match(await matches.first().innerText(), /Wide shot/);
  assert(await matches.first().evaluate(node => node.draggable));

  const boardPath = '/api/studio/boards/' + board.id;
  const [pinResponse] = await Promise.all([
    requestTo(boardPath, 'PUT'),
    matches.first().dragTo(dialog.locator('[data-canvas-toggle]')),
  ]);
  await readResponse(pinResponse);
  assert.deepEqual((await api(boardPath)).board.frames.map(frame => frame.shot_id), [scarlet.id]);
  const drawer = page.locator('#right-panel');
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  await close();
  await shotType.selectOption(wide);
  await page.locator('[data-clear=shot_size]').waitFor();

  await page.setViewportSize({width: 390, height: 844});
  await entry.click();
  assert(await keepFilters.isChecked());
  await hexInput.fill(red);
  const [filteredResponse] = await Promise.all([requestTo(endpoint), submit.click()]);
  assert.deepEqual([].concat(filteredResponse.request().postDataJSON().filters.shot_size), [wide]);
  const filtered = await readResponse(filteredResponse);
  const ranked = byDistance(filtered);
  assert.deepEqual(ranked.map(shot => shot.id), [scarlet.id, burgundy.id, blue.id]);
  assert.deepEqual([filtered.total, filtered.skipped, filtered.page, filtered.pages], [3, 0, 1, 1]);
  assert(ranked.every((shot, index) =>
    /^#[a-f0-9]{6}$/i.test(shot.matched_color) && Number.isFinite(shot.color_distance) &&
    (!index || shot.color_distance > ranked[index - 1].color_distance)));
  await matches.first().filter({hasText: scarlet.film}).waitFor();
  assert.equal(await matches.count(), 3);
  const captions = await matches.allInnerTexts();
  assert(captions[1].includes(burgundy.film) && captions[2].includes(blue.film));
  assert.match(await status.innerText(), /\b3\b/);
  for (const width of [320, 390]) {
    await page.setViewportSize({width, height: 844});
    for (const surface of [dialog, form, results, page.locator('body')]) {
      assert.equal(await surface.evaluate(node => node.scrollWidth - node.clientWidth), 0,
        'Color search fits at ' + width + ' CSS pixels');
    }
  }

  const closeColors = dialog.getByLabel('Close colors only', {exact: true});
  await closeColors.check();
  assert.equal(await matches.count(), 2, 'The near-color filter excludes the blue frame');
  await closeColors.uncheck();
  assert.equal(await matches.count(), 3);

  await matches.first().press('Enter');
  await dialog.getByRole('heading', {name: scarlet.title, exact: true}).waitFor();
  await dialog.locator('[data-calculate-palette]').click();
  const swatch = dialog.locator('[data-palette-swatches] li button').first();
  await swatch.waitFor();
  const color = (await swatch.innerText()).match(/#[a-f0-9]{6}/i)[0].toLowerCase();
  assert.equal(color, ranked[0].matched_color.toLowerCase());
  const [swatchResponse] = await Promise.all([requestTo(endpoint), swatch.press('Enter')]);
  assert.equal(swatchResponse.request().postDataJSON().color.toLowerCase(), color);
  const fromSwatch = await readResponse(swatchResponse);
  assert.equal(byDistance(fromSwatch)[0].id, scarlet.id);
  assert.equal(await picker.inputValue(), color);
  await matches.first().filter({hasText: scarlet.film}).waitFor();
  await page.keyboard.press('Escape');
  await dialog.waitFor({state: 'hidden'});
  assert.equal(await shotType.inputValue(), wide);

  const extra = await importFixtures(Array.from({length: 30}, (_, index) => ({
    film: 'Blue study ' + (index + 1), color: '#245bc1', size: closeup,
    code: 'PAGE' + String(index + 1).padStart(4, '0'), width: 64 + index, height: 48,
  })));
  await page.setViewportSize({width: 1440, height: 900});
  await entry.click();
  await keepFilters.uncheck();
  await hexInput.fill(red);
  const [firstPageResponse, secondPageResponse] = await Promise.all([
    requestTo(endpoint, 'POST', 1),
    requestTo(endpoint, 'POST', 2),
    submit.click(),
  ]);
  assert.deepEqual(firstPageResponse.request().postDataJSON().filters, {collection: 'shotdeck'});
  const [firstPage, secondPage] = await Promise.all([readResponse(firstPageResponse), readResponse(secondPageResponse)]);
  assert(!firstPage.shots.some(shot => shot.id === scarlet.id));
  assert(secondPage.shots.some(shot => shot.id === scarlet.id));
  await matches.first().filter({hasText: scarlet.film}).waitFor();
  assert.equal(await matches.count(), 24);
  await dialog.getByRole('button', {name: 'Show more shots', exact: true}).click();
  const ids = await matches.evaluateAll(cards => cards.map(card => card.dataset.colorMatch));
  assert.deepEqual(ids.sort(), [scarlet, burgundy, blue, peach, ...extra].map(shot => shot.id).sort(),
    'Show more reveals every scoped result exactly once');
  assert(await matches.nth(24).evaluate(node => document.activeElement === node));
  await close();
  assert.equal(await shotType.inputValue(), wide);

  assert.deepEqual(outbound, [], 'Color matching runs locally');
  assert.deepEqual(errors, []);
  console.log('PASS local color ranking across pages, ShotDeck scope and shot type, result captions, Canvas drag, keyboard, inspector swatch and mobile layout');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  if (server.pid && server.exitCode === null && server.signalCode === null) server.stdin.end('\n');
  await exited;
});
