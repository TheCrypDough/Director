/* Own-app browser regression. No provider calls, assistant config changes or installs.
 * PLAYWRIGHT_MODULE=/absolute/path/to/playwright-core node tests/browser_smoke.cjs
 * Pass --tuesday-drops or --clip-content to run just that journey.
 * Optional: BROWSER_EXECUTABLE, PYTHON, DIRECTOR_SMOKE_OUTPUT.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const {execFileSync, spawn} = require('node:child_process');
const {createHash} = require('node:crypto');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = path.resolve(__dirname, '..');
const fixture = fs.mkdtempSync(path.join(os.tmpdir(), 'director-browser-smoke-'));
const hosted = path.join(fixture, 'static-output');
const workspace = path.join(fixture, 'private');
const inbox = path.join(fixture, 'Decks cinéma');
const noticesFixture = path.join(fixture, 'tuesday-drops.xml');
fs.mkdirSync(hosted);
fs.mkdirSync(inbox);
fs.copyFileSync(path.join(__dirname, 'fixtures', 'shotdeck_tuesday_drops.xml'), noticesFixture);
const python = process.env.PYTHON || 'python';
execFileSync(python, ['desktop_launcher.py', '--set-shotdeck-inbox', inbox, '--data-dir', workspace], {cwd: root});
const launchFixtureServer = [
  'import sys',
  'from pathlib import Path',
  'from director import shotdeck_notices',
  'fixture = Path(sys.argv.pop(1))',
  'shotdeck_notices.fetch_feed = lambda etag: (fixture.read_bytes(), None)',
  'shotdeck_notices.REFRESH_TTL = 1',
  'from director.server import main',
  'main()',
].join('\n');
const server = spawn(python, ['-c', launchFixtureServer, noticesFixture, '--port', '0', '--no-browser', '--data-dir', workspace], {
  cwd: root, stdio: ['ignore', 'pipe', 'pipe'],
  env: {...process.env, HIGGSFIELD_MCP_ACCESS_TOKEN: '', DIRECTOR_HIGGSFIELD_CLIENT_ID: '',
    DIRECTOR_HIGGSFIELD_REDIRECT_URI: '', DIRECTOR_SHARE_DIR: hosted,
    DIRECTOR_SHARE_BASE_URL: 'https://snapshot.example.invalid/'}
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
  page.on('pageerror', error => errors.push(error.stack || error.message));
  const externalRequests = [];
  const chatSends = [];
  const hostRuns = [];
  const higgsfieldCalls = [];
  await context.route('**/*', route => {
    const request = route.request();
    const requestUrl = new URL(request.url());
    if (requestUrl.pathname.startsWith('/api/chat/') && request.method() === 'POST') {
      chatSends.push(requestUrl.pathname);
      return route.abort();
    }
    if (/^\/api\/studio\/boards\/[^/]+\/host-run$/.test(requestUrl.pathname) && request.method() === 'POST') {
      hostRuns.push(requestUrl.pathname);
      return route.abort();
    }
    if ((requestUrl.pathname.startsWith('/api/studio/higgsfield/') ||
        requestUrl.pathname.endsWith('/import-higgsfield-clip')) && request.method() === 'POST') {
      higgsfieldCalls.push(requestUrl.pathname);
      return route.abort();
    }
    if (requestUrl.origin === origin) return route.continue();
    externalRequests.push(requestUrl.origin);
    return route.abort();
  });
  const api = async (route, payload, method) => page.evaluate(async ({route, payload, method}) => {
    const {token} = await (await fetch('/api/session')).json();
    const response = await fetch(route, {method: method || (payload ? 'POST' : 'GET'), headers: {'X-Director-Token': token, 'Content-Type': 'application/json'}, body: payload ? JSON.stringify(payload) : undefined});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || response.status);
    return data;
  }, {route, payload, method});
  function libraryResponse(collection, filter = {}) {
    return page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname === '/api/shots' && url.searchParams.get('collection') === collection &&
        Object.entries(filter).every(([field, value]) => Array.isArray(value)
          ? JSON.stringify(url.searchParams.getAll(field)) === JSON.stringify(value)
          : url.searchParams.get(field) === value) && response.ok();
    });
  }
  async function chooseCollection(name, collection) {
    await Promise.all([libraryResponse(collection), page.getByRole('button', {name, exact: true}).click()]);
    await page.locator(`[data-reference-scope="${collection || 'all'}"][aria-pressed="true"]`).waitFor();
  }
  async function finish() {
    assert.deepEqual(errors, [], 'No uncaught browser exceptions');
    assert.deepEqual(externalRequests, [], 'Browser requests stay on the Director loopback origin');
    assert.deepEqual(chatSends, [], 'No chat send requests');
    assert.deepEqual(hostRuns, [], 'No subscription host-run request bypasses its fixture');
    assert.deepEqual(higgsfieldCalls, [], 'No Higgsfield requests');
    if (process.env.DIRECTOR_SMOKE_OUTPUT) {
      fs.mkdirSync(process.env.DIRECTOR_SMOKE_OUTPUT, {recursive: true});
      await page.screenshot({path: path.join(process.env.DIRECTOR_SMOKE_OUTPUT, 'browser-smoke.png'), fullPage: true});
      fs.writeFileSync(path.join(process.env.DIRECTOR_SMOKE_OUTPUT, 'browser-smoke.json'), JSON.stringify({checks, errors, dataDirectory: fixture}, null, 2));
    }
    success = true;
    console.log(`PASS ${checks.length} browser journey checks`);
  }
  async function testTuesdayDropsTitles() {
    await page.goto(origin + '/?tuesday-drops-smoke#library');
    const [image, previewData] = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 48;
      canvas.height = 36;
      const drawing = canvas.getContext('2d');
      drawing.fillStyle = '#416d90';
      drawing.fillRect(0, 0, 48, 36);
      drawing.fillStyle = '#e7cf93';
      drawing.fillRect(8, 8, 7, 12);
      const localStill = canvas.toDataURL('image/jpeg').split(',')[1];
      canvas.width = 640;
      canvas.height = 360;
      drawing.fillStyle = '#cfbf9e';
      drawing.fillRect(0, 0, 640, 360);
      drawing.fillStyle = '#425361';
      drawing.fillRect(96, 48, 448, 144);
      return [localStill, canvas.toDataURL('image/png')];
    });
    const film = 'The Lantern & the Sea';
    const filmUrl = 'https://shotdeck.com/shots?movie=800001~the-lantern-and-the-sea';
    const local = await api('/api/shots', {
      image_base64: image, title: 'Lantern reflected in water', film, year: '2024',
      provenance_kind: 'shotdeck_reference', source_url: 'https://shotdeck.com/shots?shotId=TUDROP01',
      original_sha256: createHash('sha256').update(Buffer.from(image, 'base64')).digest('hex'),
    });
    const initialShotCount = (await api('/api/shots')).total;
    const filmTitle = {
      title: film, kind: 'movie', year: '2024', movie_id: '800001', url: filmUrl,
      preview: true,
      local: {film, year: '2024', count: 1, cover: local.id},
    };
    const seriesTitle = {
      title: 'The Lantern Keepers', kind: 'tv', year: '', movie_id: '800001',
      url: 'https://shotdeck.com/shots?tv=800001~the-lantern-keepers',
    };
    const newFilm = {
      title: 'Cedar Fog', kind: 'movie', year: '2025', movie_id: '800002',
      url: 'https://shotdeck.com/shots?movie=800002~cedar-fog',
    };
    const dropsPath = '**/api/shotdeck/tuesday-drops';
    const previewPath = '**/api/shotdeck/tuesday-drops/preview';
    const previewRequests = [];
    const serveDrops = route => {
      assert.equal(route.request().method(), 'POST');
      return route.fulfill({json: {status: 'fresh', refresh_after: null, notices: [
        {title: 'Winter screenings', date: '2026-12-08', url: 'https://community.shotdeck.com/tuesday-drops/winter/', titles: [filmTitle, seriesTitle]},
        {title: 'More December releases', date: '2026-12-01', url: 'https://community.shotdeck.com/tuesday-drops/december/', titles: [filmTitle, newFilm]},
      ]}});
    };
    const servePreview = route => {
      assert.equal(route.request().method(), 'POST');
      previewRequests.push(route.request().postDataJSON());
      return route.fulfill({json: {data_url: previewData}});
    };
    await page.route(dropsPath, serveDrops);
    await page.route(previewPath, servePreview);
    try {
      await page.locator('a[href="#feeds"]').click();
      const drops = page.getByRole('region', {name: 'ShotDeck Tuesday Drops', exact: true});
      const search = drops.locator('#shotdeck-drops-search');
      const year = drops.locator('#shotdeck-drops-year');
      const kind = drops.locator('#shotdeck-drops-kind');
      const notice = drops.locator('#shotdeck-drops-notice');
      const availability = drops.locator('#shotdeck-drops-availability');
      const rows = drops.locator('.shotdeck-drops-title');
      const titleLink = name => rows.getByRole('link', {name, exact: true});
      const filmLink = titleLink(film);
      const seriesLink = titleLink(seriesTitle.title);
      const newFilmLink = titleLink(newFilm.title);
      await filmLink.waitFor();
      assert.equal(await rows.count(), 3);
      assert.equal(await filmLink.count(), 1);
      await seriesLink.waitFor();
      await newFilmLink.waitFor();
      assert.equal(await filmLink.getAttribute('href'), filmUrl);
      assert.equal(await filmLink.getAttribute('target'), '_blank');
      assert.match(await filmLink.getAttribute('rel'), /\bnoreferrer\b/);
      await search.fill('  LANTERN  ');
      await newFilmLink.waitFor({state: 'hidden'});
      assert.equal(await rows.count(), 2);
      await kind.selectOption('tv');
      await seriesLink.waitFor();
      assert.equal(await rows.count(), 1);
      await kind.selectOption('all');
      await search.fill('');
      await year.selectOption('2025');
      await newFilmLink.waitFor();
      assert.equal(await rows.count(), 1);
      await year.selectOption('all');
      await notice.selectOption('2026-12-01');
      await seriesLink.waitFor({state: 'hidden'});
      await filmLink.waitFor();
      await newFilmLink.waitFor();
      assert.equal(await rows.count(), 2);
      await availability.selectOption('new');
      await filmLink.waitFor({state: 'hidden'});
      assert.equal(await rows.count(), 1);
      await search.fill('No title uses this phrase');
      assert.equal(await rows.count(), 0);
      await search.fill('lantern');
      await availability.selectOption('local');
      await filmLink.waitFor();
      assert.equal(await rows.count(), 1);
      check('Tuesday Drops finds titles by search, media kind, year, article and local availability, and deduplicates releases');

      const previewsToggle = drops.getByRole('checkbox', {name: 'Show article images', exact: true});
      const previewSlot = drops.locator('.shotdeck-drops-preview');
      const articlePreview = previewSlot.getByRole('img', {name: 'Article preview', exact: true});
      await filmLink.scrollIntoViewIfNeeded();
      assert.equal(await previewsToggle.isChecked(), false);
      assert.equal(await articlePreview.count(), 0);
      assert.deepEqual(previewRequests, []);
      await previewsToggle.check();
      await previewSlot.scrollIntoViewIfNeeded();
      await articlePreview.waitFor();
      assert.deepEqual(previewRequests, [{kind: 'movie', movie_id: '800001'}]);
      assert.equal(await articlePreview.getAttribute('src'), previewData);
      await articlePreview.evaluate(image => image.decode());
      assert.equal(await articlePreview.evaluate(image => image.draggable), false);
      const thumbnailWidth = await articlePreview.evaluate(image => image.getBoundingClientRect().width);
      const enlarge = previewSlot.getByRole('button', {name: `Enlarge article preview for ${film}`, exact: true});
      await enlarge.click();
      const viewer = page.getByRole('dialog', {name: 'Article preview', exact: true});
      const enlargedImage = viewer.getByRole('img', {name: 'Article preview', exact: true});
      await enlargedImage.waitFor();
      assert.equal(await enlargedImage.getAttribute('src'), previewData);
      assert(await enlargedImage.evaluate(async (image, inlineWidth) => {
        await image.decode();
        return image.getBoundingClientRect().width > inlineWidth;
      }, thumbnailWidth));
      await page.keyboard.press('Escape');
      await viewer.waitFor({state: 'hidden'});
      await enlarge.and(page.locator(':focus')).waitFor();
      await search.fill('No title uses this phrase');
      await articlePreview.waitFor({state: 'detached'});
      await search.fill('lantern');
      await previewSlot.scrollIntoViewIfNeeded();
      await articlePreview.waitFor();
      await previewsToggle.uncheck();
      await articlePreview.waitFor({state: 'detached'});
      assert.equal((await api('/api/shots')).total, initialShotCount);
      assert.deepEqual(externalRequests, [], 'Article previews do not request remote media in the browser');
      check('Tuesday Drops article images load on opt-in, enlarge in a dialog that closes with Escape, clear on filter or toggle, and stay out of the library');

      await page.setViewportSize({width: 390, height: 844});
      const localLink = drops.getByRole('link', {name: '1 local shot', exact: true});
      await localLink.scrollIntoViewIfNeeded();
      for (const control of [search, year, kind, notice, availability, filmLink, localLink]) {
        assert(await control.evaluate(element => {
          const {left, right} = element.getBoundingClientRect();
          return left >= 0 && right <= innerWidth + 1;
        }));
      }
      const [response] = await Promise.all([libraryResponse('shotdeck', {film, year: '2024'}), localLink.click()]);
      assert.deepEqual((await response.json()).shots.map(shot => shot.id), [local.id]);
      await page.locator(`.shot-card[data-shot="${local.id}"]`).waitFor();
      assert.deepEqual(externalRequests, [], 'Listing and filtering drops do not fetch ShotDeck title pages');
      check('Tuesday Drops title links stay external and its mobile local link opens the matching ShotDeck film and year');
    } finally {
      await page.unroute(previewPath, servePreview);
      await page.unroute(dropsPath, serveDrops);
      await page.setViewportSize({width: 1440, height: 1000});
    }
  }
  if (process.argv.includes('--tuesday-drops')) {
    await testTuesdayDropsTitles();
    return finish();
  }
  async function testClipContentSearch() {
    const framing = 'Medium shot';
    const query = 'a moving blue shape with no caption';
    await page.setViewportSize({width: 390, height: 844});
    await page.goto(origin + '/#library?collection=shotdeck&shot_size=' + encodeURIComponent(framing));
    const jpeg = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 43;
      canvas.height = 31;
      const drawing = canvas.getContext('2d');
      drawing.fillStyle = '#aac8db';
      drawing.fillRect(0, 0, 43, 31);
      return canvas.toDataURL('image/jpeg').split(',')[1];
    });
    await api('/api/shots', {
      title: 'Clip search scope still', shot_size: framing, image_base64: jpeg, provenance_kind: 'shotdeck_reference',
      original_sha256: createHash('sha256').update(Buffer.from(jpeg, 'base64')).digest('hex'),
      source_url: 'https://shotdeck.com/shots?shotId=CLIPSRC1',
    });
    const renderer = execFileSync(python, ['-c', 'from director.studio import ffmpeg_path; print(ffmpeg_path() or "")'], {
      cwd: root, encoding: 'utf8', env: {...process.env, PYTHONIOENCODING: 'utf-8'},
    }).trim();
    const fixtures = [
      ['testsrc2', 'Clip content fixture Amber', 1.75],
      ['smptebars', 'Clip content fixture Blue', 3.25],
    ];
    const results = [];
    for (const [pattern, title, matchSeconds] of fixtures) {
      const movie = path.join(fixture, pattern + '.mp4');
      execFileSync(renderer, ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
        pattern + '=size=160x90:rate=24:duration=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', movie]);
      const shot = await api('/api/desk/import-clip', {
        title, shot_size: framing, video_base64: fs.readFileSync(movie).toString('base64'),
      });
      results.push({...shot, match_seconds: matchSeconds});
    }
    const catalog = await api('/api/shots?collection=all&motion=clip');
    const storedClips = (await api('/api/desk/state')).clips;
    const modelRoute = '**/api/semantic-model';
    const searchRoute = '**/api/clip-content-search';
    const queries = [];
    const observedRequests = [];
    const observe = request => observedRequests.push(request);
    const serveModel = route => route.fulfill({json: {model_state: 'ready', model_bytes: 154944345, message: ''}});
    let completed = false;
    const serveClips = route => {
      assert.equal(route.request().method(), 'POST');
      const body = route.request().postDataJSON();
      queries.push(body);
      const state = body.indexed_only ? 'partial' : completed ? 'ready' : 'indexing';
      const shots = state === 'ready' ? results : state === 'partial' ? results.slice(0, 1) : [];
      return route.fulfill({json: {
        ...catalog, shots, total: shots.length, page: 1, page_size: 24, pages: 1,
        semantic: {state, indexed: completed ? 2 : 1, eligible: 2, skipped: 0},
      }});
    };
    page.on('request', observe);
    await page.route(modelRoute, serveModel);
    await page.route(searchRoute, serveClips);
    try {
      await page.reload();
      const mode = page.getByRole('combobox', {name: 'Search mode', exact: true});
      const search = page.getByRole('searchbox', {name: 'Search shots', exact: true});
      const scopeLink = page.locator('[data-clip-all-references]');
      const indexing = page.locator('[data-clip-index-toggle]');
      const cards = page.locator('.shot-card');
      const matches = page.locator('[data-clip-match-time]');
      const framingChip = page.locator('[data-clear="shot_size"]');
      const sort = page.getByRole('combobox', {name: 'Sort shots', exact: true});
      const inspector = page.locator('#dialog[open]');
      const waitForMatch = (source, seconds) => page.waitForFunction(({source, seconds}) => {
        const player = document.querySelector('#dialog[open] .inspection-media video');
        return player?.currentSrc.startsWith(source) && player.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
          !player.seeking && Math.abs(player.currentTime - seconds) < 0.08;
      }, {source, seconds});

      await mode.selectOption({label: 'Clip content'});
      assert.equal(await mode.inputValue(), 'clip');
      await page.locator('[data-clip-search-hint]').waitFor();
      await search.fill(query);
      await search.press('Enter');
      await scopeLink.waitFor();
      assert.equal(queries.length, 0, 'The ShotDeck stills collection does not start a clip search');
      for (const control of [mode, search, scopeLink]) {
        assert(await control.evaluate(element => {
          const {left, right} = element.getBoundingClientRect();
          return left >= 0 && right <= innerWidth + 1;
        }), 'Clip search controls fit on mobile');
      }
      await scopeLink.click();
      await page.locator('[data-reference-scope="all"][aria-pressed="true"]').waitFor();
      await page.getByText(/Indexing clips.*1 of 2/).waitFor();
      assert.equal(await search.inputValue(), query);
      assert.equal(await matches.count(), 0);
      assert.equal(queries.at(-1).q, query);
      assert.equal(queries.at(-1).collection, 'all');
      assert.deepEqual(queries.at(-1).shot_size, [framing]);
      assert.equal(Object.hasOwn(queries.at(-1), 'motion'), false);
      await framingChip.waitFor();

      await indexing.click();
      await matches.first().waitFor();
      assert.equal(await matches.count(), 1);
      assert.equal(queries.at(-1).indexed_only, true);
      assert(await sort.isDisabled());
      await indexing.filter({hasText: 'Resume indexing'}).waitFor();
      completed = true;
      await indexing.click();
      await matches.nth(1).waitFor();
      assert.notEqual(queries.at(-1).indexed_only, true);
      assert.deepEqual(await matches.allTextContents(), ['Best match · 00:01.750', 'Best match · 00:03.250']);
      assert.deepEqual(await cards.evaluateAll(items => items.map(item => item.dataset.shot)), results.map(shot => shot.id));
      await cards.first().locator('.caption').getByRole('button', {name: framing, exact: true}).click();
      const clipFraming = page.getByRole('dialog', {name: 'Set shot type'});
      assert.equal(await clipFraming.getByLabel('Shot type', {exact: true}).inputValue(), framing);
      assert.equal(await clipFraming.getByRole('button', {name: 'Suggest shot type', exact: true}).count(), 0);
      await clipFraming.getByRole('button', {name: 'Close', exact: true}).click();
      check('clip cards still open the manual shot type editor without still suggestions');
      for (const [index, shot] of results.entries()) {
        await cards.nth(index).locator('.still img').evaluate(image => image.decode());
        await cards.nth(index).locator('.still [data-inspect]').click();
        await waitForMatch(origin + storedClips[shot.id], shot.match_seconds);
        assert.equal(await inspector.locator('[data-clip-match-position]').textContent(), index === 0 ? '00:01.750' : '00:03.250');
        if (index === 0) {
          await inspector.getByRole('button', {name: 'Make playable preview', exact: true}).click();
          await waitForMatch('blob:', shot.match_seconds);
        }
        await page.locator('#close-dialog').click();
      }
      await framingChip.click();
      await framingChip.waitFor({state: 'detached'});
      await matches.nth(1).waitFor();
      assert.equal(queries.at(-1).shot_size, undefined);
      assert.equal(queries.at(-1).q, query);
      assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('q'), null);
      assert(!observedRequests.some(request => [...new URL(request.url()).searchParams.values()].includes(query)),
        'The clip content query never appears in a request URL');

      await mode.selectOption({label: 'Metadata'});
      assert.equal(await search.inputValue(), '');
      await sort.and(page.locator('select:enabled')).waitFor();
      await matches.first().waitFor({state: 'detached'});
      const [metadata] = await Promise.all([
        libraryResponse(null, {q: results[0].title}),
        search.fill(results[0].title).then(() => search.press('Enter')),
      ]);
      assert.deepEqual((await metadata.json()).shots.map(shot => shot.id), [results[0].id]);
      assert(!observedRequests.some(request => new URL(request.url()).pathname === '/api/semantic-search'));
      check('Clip content shows ranked and partial matches on mobile, seeks real clips and compatible previews, and keeps its text out of metadata search and browser history');
    } finally {
      await page.unroute(searchRoute, serveClips);
      await page.unroute(modelRoute, serveModel);
      page.off('request', observe);
      await page.setViewportSize({width: 1440, height: 1000});
    }
  }
  if (process.argv.includes('--clip-content')) {
    await testClipContentSearch();
    return finish();
  }
  const [startupResponse] = await Promise.all([libraryResponse('shotdeck'), page.goto(origin)]);
  assert.equal((await startupResponse.json()).total, 0);
  assert.deepEqual((await api('/api/sources')).sources, []);
  await page.getByRole('heading', {name: 'Import ShotDeck references', exact: true}).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 0);
  assert.equal(await page.getByRole('link', {name: 'How to export a deck'}).getAttribute('href'), 'https://help.shotdeck.com/decks/export-a-deck/');
  assert.equal(await page.getByRole('link', {name: 'Browse ShotDeck'}).getAttribute('href'), 'https://shotdeck.com/');
  const newOnShotDeck = page.getByRole('link', {name: 'New on ShotDeck', exact: true});
  assert.equal(await newOnShotDeck.getAttribute('href'), 'https://community.shotdeck.com/tuesday-drops/');
  await chooseCollection('All references', null);
  await newOnShotDeck.waitFor({state: 'hidden'});
  assert.equal((await api('/api/shots')).total, 0);
  assert.equal(await page.locator('.shot-card').count(), 0);
  check('pristine ShotDeck and All references start empty with zero default feeds and official export links');
  await chooseCollection('Director originals', 'director_originals');
  await page.getByRole('heading', {name: 'No Director originals yet', exact: true}).waitFor();

  const [firstPersonal, secondPersonal, ...fixtureImages] = await page.evaluate(() => [
    '#263853', '#875222', '#126888', '#5d354f', '#5b6a33',
  ].map(color => {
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
  const personalShots = [];
  for (const [image, title, film, shotSize] of [
    [firstPersonal, 'A chart in the entryway', 'Synthetic rehearsal', 'Wide shot'],
    [secondPersonal, 'Squares on a desk', 'Synthetic lighting study', 'Close-up'],
  ]) {
    personalShots.push(await api('/api/shots', {
      image_base64: image, title, film, shot_size: shotSize, tags: ['Generated chart'],
      year: image === firstPersonal ? '2026' : '2025',
      genre: image === firstPersonal ? 'Documentary' : 'Drama, Mystery',
      media_type: image === firstPersonal ? 'Movie' : 'Commercial',
      source_timecode: image === firstPersonal ? '00:01:04' : '01:14:10',
      colors: image === firstPersonal ? ['Navy', 'Warm white'] : ['Ochre', 'Warm white'],
      attribution: 'Generated browser fixture', license: 'CC0',
    }));
  }
  await chooseCollection('ShotDeck', 'shotdeck');
  await page.getByRole('heading', {name: 'Import ShotDeck references', exact: true}).waitFor();
  await chooseCollection('All references', null);
  await page.locator('.shot-card').first().waitFor();
  const visibleIds = await page.locator('.shot-card').evaluateAll(cards => cards.map(card => card.dataset.shot));
  assert.deepEqual(visibleIds.sort(), personalShots.map(shot => shot.id).sort());
  check('only the two explicitly imported synthetic JPEGs appear in All references');

  const shotLayout = page.getByRole('combobox', {name: 'Shot layout', exact: true});
  const shotResults = page.locator('#shot-results');
  assert.equal(await shotLayout.inputValue(), 'contact');
  await page.getByRole('button', {name: 'Select', exact: true}).click();
  const selectedShot = shotResults.locator('.shot-card').first().getByRole('checkbox', {name: /^Select /});
  await selectedShot.check();
  await shotLayout.selectOption('large');
  await shotResults.and(page.locator('[data-layout="large"]')).waitFor();
  await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/desk/shot-layout') &&
      response.request().postDataJSON().layout === 'list' && response.ok()),
    shotLayout.selectOption('list'),
  ]);
  await shotResults.and(page.locator('[data-layout="list"]')).waitFor();
  assert(await selectedShot.isChecked());
  const selectionPages = await readPresentation();
  assert(selectionPages >= 1);
  await page.locator('#dialog').getByText('Presentation PDF downloaded.', {exact: true}).waitFor();
  await page.locator('#close-dialog').click();
  assert(await selectedShot.isChecked());
  check('a library selection downloads directly as PDF and remains selected');
  assert.equal(await shotResults.getAttribute('data-layout'), 'list');
  assert(await shotResults.locator('.shot-card').first().evaluate(card => {
    const frame = card.querySelector('.still').getBoundingClientRect();
    const label = card.querySelector('.shot-type').getBoundingClientRect();
    return label.top >= frame.bottom && Math.abs(label.left - frame.left) < 1;
  }));
  await page.getByRole('button', {name: 'Done', exact: true}).click();
  await page.getByRole('button', {name: 'Select', exact: true}).waitFor();
  await page.reload();
  await shotResults.waitFor();
  assert.equal(await shotLayout.inputValue(), 'list');
  const fullScreen = page.getByRole('button', {name: 'Full screen', exact: true});
  await fullScreen.click();
  const exitFullScreen = page.getByRole('button', {name: 'Exit full screen', exact: true});
  await exitFullScreen.waitFor();
  assert(await page.evaluate(() => document.fullscreenElement === document.documentElement));
  await page.locator('#open-board').click();
  await page.locator('#right-panel').waitFor();
  assert.equal(await shotResults.evaluate(grid => getComputedStyle(grid).gridTemplateColumns.trim().split(' ').length), 1);
  await page.locator('#open-board').click();
  await page.getByRole('link', {name: 'Production', exact: true}).click();
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  await exitFullScreen.waitFor();
  await exitFullScreen.click();
  await exitFullScreen.waitFor({state: 'hidden'});
  await page.getByRole('link', {name: 'Shot library', exact: true}).click();
  await chooseCollection('All references', null);
  await fullScreen.waitFor();
  await page.setViewportSize({width: 1024, height: 800});
  await page.locator('#open-board').click();
  await page.locator('#right-panel').waitFor();
  await shotLayout.selectOption('contact');
  const frameWidth = () => shotResults.locator('.still').first().evaluate(frame => frame.getBoundingClientRect().width);
  const contactWidth = await frameWidth();
  let allowLayoutSave;
  const layoutSaveMayFinish = new Promise(resolve => {allowLayoutSave = resolve;});
  const layoutPath = '**/api/desk/shot-layout';
  const delayLayout = async route => {
    if (route.request().postDataJSON().layout === 'large') await layoutSaveMayFinish;
    await route.continue();
  };
  await page.route(layoutPath, delayLayout);
  try {
    await shotLayout.focus();
    const [layoutRequest] = await Promise.all([
      page.waitForRequest(request => request.url().endsWith('/api/desk/shot-layout') &&
        request.postDataJSON().layout === 'large'),
      shotLayout.selectOption('large'),
    ]);
    assert(await shotLayout.evaluate(control => control === document.activeElement));
    assert((await frameWidth()) > contactWidth * 1.3);
    await page.getByRole('link', {name: 'Favorites', exact: true}).click();
    await shotResults.and(page.locator('[data-layout="large"]')).waitFor();
    allowLayoutSave();
    assert((await layoutRequest.response()).ok());
    assert.equal(await shotLayout.inputValue(), 'large');
  } finally {
    allowLayoutSave();
    await page.unroute(layoutPath, delayLayout);
  }
  await page.locator('#open-board').click();
  await page.getByRole('link', {name: 'Shot library', exact: true}).click();
  await chooseCollection('All references', null);
  await page.setViewportSize({width: 390, height: 844});
  await shotLayout.selectOption('large');
  await shotResults.and(page.locator('[data-layout="large"]')).waitFor();
  assert.equal(await shotResults.evaluate(grid => getComputedStyle(grid).gridTemplateColumns.trim().split(' ').length), 1);
  assert(await shotLayout.evaluate(control => control.getBoundingClientRect().right <= innerWidth));
  await page.setViewportSize({width: 1440, height: 1000});
  await shotLayout.selectOption('contact');
  await shotResults.and(page.locator('[data-layout="contact"]')).waitFor();
  check('shot layouts keep framing, selection and focus, persist across navigation and keep Canvas and the full-screen exit available');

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
  const shotPalette = page.getByRole('region', {name: 'Still palette', exact: true});
  assert.equal(await shotPalette.locator('[data-palette-swatches] li').count(), 0);
  assert.equal(await page.locator('[data-source-timecode]').textContent(), detail.source_timecode);
  const paletteReply = page.waitForResponse(response => new URL(response.url()).pathname === '/api/shot-palette' && response.ok());
  await shotPalette.getByRole('button', {name: 'Calculate still palette', exact: true}).click();
  const palette = (await (await paletteReply).json()).colors;
  await shotPalette.getByText('Select a color to find similar shots.', {exact: true}).waitFor();
  assert(palette.length >= 2 && palette.length <= 5);
  assert(palette.every(color => /^#[0-9A-F]{6}$/.test(color)));
  assert.deepEqual(await shotPalette.locator('[data-palette-swatches] code').allTextContents(), palette);
  assert(await shotPalette.getByText(/Catalog colors/).isVisible());
  check('the inspector shows source timecode and opt-in image-derived swatches separately from catalog colors');
  if (await page.locator('#dialog [data-tag]').count()) {
    await page.locator('#dialog [data-tag]').first().click();
    await page.locator('.query-chips [data-clear]').first().waitFor();
    await page.locator('.query-chips [data-clear]').first().click();
    await page.locator('.shot-card').first().waitFor();
  } else await page.getByRole('button', {name: 'Close', exact: true}).click();
  const favoriteCard = page.locator('.shot-card').first();
  const favoriteShot = await favoriteCard.getAttribute('data-shot');
  let releaseDeskSnapshot, recordDeskSnapshot;
  const deskMayRefresh = new Promise(resolve => { releaseDeskSnapshot = resolve; });
  const deskSnapshotReady = new Promise(resolve => { recordDeskSnapshot = resolve; });
  const deskStatePath = '**/api/desk/state';
  const holdDeskSnapshot = async route => {
    const oldDesk = await route.fetch();
    recordDeskSnapshot((await oldDesk.json()).shot_layout);
    await deskMayRefresh;
    await route.fulfill({response: oldDesk});
  };
  await page.route(deskStatePath, holdDeskSnapshot, {times: 1});
  try {
    await favoriteCard.locator('[data-fave]').click();
    assert.equal(await deskSnapshotReady, 'contact');
    await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/desk/shot-layout') && response.ok()),
      shotLayout.selectOption('large'),
    ]);
    const rebuiltGallery = page.waitForResponse(response => new URL(response.url()).pathname === '/api/shots');
    releaseDeskSnapshot();
    await rebuiltGallery;
    await favoriteCard.locator('[data-fave][aria-pressed="true"]').waitFor();
    assert.equal(await shotLayout.inputValue(), 'large');
    await shotLayout.selectOption('contact');
  } finally {
    releaseDeskSnapshot();
    await page.unroute(deskStatePath, holdDeskSnapshot);
  }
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
  async function readPresentation(notesExpected = false) {
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', {name: 'Download presentation PDF', exact: true}).click()
    ]);
    assert.match(download.suggestedFilename(), /\.pdf$/i);
    const bytes = await fs.promises.readFile(await download.path());
    // A Latin-1 character occupies one byte, so object offsets can be checked directly.
    const pdf = bytes.toString('latin1');
    assert(pdf.startsWith('%PDF-'));
    const trailer = pdf.match(/startxref\s+(\d+)\s+%%EOF\s*$/);
    assert(trailer);
    const [xref, range, free, ...entries] = pdf.slice(Number(trailer[1])).trim().split(/\r?\n/);
    assert.equal(xref, 'xref');
    assert.match(range, /^0 \d+$/);
    assert.match(free, /^0000000000 65535 f/);
    const count = Number(range.split(' ')[1]);
    assert(count > 3);
    for (let index = 1; index < count; index++) {
      const offset = Number(entries[index - 1].slice(0, 10));
      assert(pdf.startsWith(index + ' 0 obj', offset), 'broken PDF object ' + index);
    }
    assert(!pdf.includes(fixture));
    assert(!pdf.includes('/JavaScript'));
    assert(!pdf.includes('/Launch'));
    assert(!pdf.includes('/EmbeddedFile'));
    assert.match(pdf, /\/Type \/Outlines\b/);
    const noteText = Buffer.from('Smoke test continuity note', 'utf16le').swap16().toString('hex');
    assert.equal(pdf.includes(noteText), notesExpected, 'include notes only when requested');
    return (pdf.match(/\/Type\s*\/Page\b/g) || []).length;
  }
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
  const contactSheet = await readDownload('Download contact sheet (HTML)');
  assert(contactSheet.includes('Smoke test continuity note'));
  assert(contactSheet.includes('data:image/jpeg;base64,'));
  assert(!contactSheet.includes(fixture));
  check('portable project and printable contact sheet download with the selected board, images, notes and credit');
  const withNotes = await readPresentation(true);
  assert(withNotes >= exported.board.frames.length);
  const sheetControls = page.getByRole('group', {name: 'Contact sheet'});
  await sheetControls.getByLabel('Columns').selectOption('3', {timeout: 3000});
  await sheetControls.getByLabel('Paper orientation').selectOption('landscape');
  await page.locator('#dialog').getByLabel('Include project and frame notes').uncheck();
  const withoutNotes = await readPresentation();
  assert(withoutNotes >= exported.board.frames.filter(frame => frame.shot_id).length);
  assert(withoutNotes < withNotes, 'note-only cards must be removed');
  check('canvas downloads a valid presentation PDF with or without the note card');
  const adjustedSheet = await readDownload('Download contact sheet (HTML)');
  assert(adjustedSheet.includes('size: landscape'));
  assert(adjustedSheet.includes('repeat(3, minmax(0, 1fr))'));
  assert(!adjustedSheet.includes('Smoke test continuity note'));
  assert(adjustedSheet.includes(exported.shots[0].attribution));
  assert(adjustedSheet.includes(exported.shots[0].license));
  const [sheetPreview] = await Promise.all([
    context.waitForEvent('page'),
    sheetControls.getByRole('button', {name: 'Open print preview'}).click()
  ]);
  const printSheet = sheetPreview.getByRole('button', {name: 'Print contact sheet'});
  await printSheet.waitFor();
  await sheetPreview.waitForFunction(() => [...document.images].length > 0 && [...document.images].every(image => image.complete && image.naturalWidth));
  assert.equal(await sheetPreview.evaluate(() => window.opener), null);
  const pdf = (await sheetPreview.pdf({preferCSSPageSize: true})).toString('latin1');
  const [, width, height] = pdf.match(/\/MediaBox\s*\[0\s+0\s+([\d.]+)\s+([\d.]+)\]/);
  assert(Number(width) > Number(height));
  await sheetPreview.evaluate(() => { window.print = () => { window.didPrintContactSheet = true; }; });
  await printSheet.click();
  assert(await sheetPreview.evaluate(() => window.didPrintContactSheet));
  await sheetPreview.close();
  check('contact sheet exports chosen columns and landscape paper, hides notes, retains rights and prints from a loaded preview');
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
  const rotate = page.getByRole('button', {name: 'Replace link', exact: true});
  page.once('dialog', dialog => dialog.accept());
  await rotate.click();
  await page.getByText('Revoked', {exact: true}).waitFor();
  const [replacement] = fs.readdirSync(hosted);
  assert.notEqual(replacement, token);
  assert(!fs.existsSync(path.join(hosted, token, 'index.html')));
  assert.equal(fs.readFileSync(path.join(hosted, replacement, 'index.html'), 'utf8'), snapshot);
  page.once('dialog', dialog => dialog.dismiss());
  await revoke.click();
  assert(fs.existsSync(path.join(hosted, replacement, 'index.html')));
  page.once('dialog', dialog => dialog.accept());
  await revoke.click();
  await revoke.waitFor({state: 'detached'});
  assert.deepEqual(fs.readdirSync(hosted), []);
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  check('snapshot publication, link replacement, and cancel/confirm revocation work against isolated static files');
  await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await page.getByRole('button', {name: 'New project', exact: true}).click();
  await page.getByLabel('Project title', {exact: true}).fill('Isolated second project');
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  await page.getByRole('heading', {name: 'Isolated second project', exact: true}).waitFor();
  const secondBoard = (await api('/api/studio/boards')).boards.find(board => board.title === 'Isolated second project');
  assert.equal(secondBoard.frames.length, 0);
  await page.locator('#nav a[href="#library"]').click();
  await page.getByRole('heading', {name: 'Import ShotDeck references', exact: true}).waitFor();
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
  const localRender = page.getByRole('button', {name: 'Render local MP4', exact: true});
  const includeClipAudio = page.getByRole('checkbox', {name: 'Include audio from clips', exact: true});
  assert.equal(await includeClipAudio.isChecked(), false);
  await localRender.click();
  await page.locator('.production-video').waitFor({timeout: 60000});
  await page.getByText(/Silent export/).waitFor();
  const filmSource = await page.locator('.production-video').getAttribute('src');
  assert.equal((await page.request.get(origin + filmSource)).status(), 200);
  const framingSelect = page.getByRole('combobox', {name: 'Framing', exact: true});
  assert.equal(await framingSelect.inputValue(), 'fill');
  await framingSelect.selectOption('fit');
  await page.getByText(/Stills hold steady/).waitFor();
  await includeClipAudio.check();
  const [audioRequest] = await Promise.all([
    page.waitForRequest(request => new URL(request.url()).pathname === `/api/studio/boards/${secondBoard.id}/render`),
    localRender.click(),
  ]);
  assert.equal(audioRequest.postDataJSON().include_clip_audio, true);
  assert.equal(audioRequest.postDataJSON().framing, 'fit');
  await page.getByText(/No source audio available/).waitFor({timeout: 60000});
  const audioFilmSource = await page.locator('.production-video').getAttribute('src');
  assert.notEqual(audioFilmSource, filmSource);
  assert.equal((await page.request.get(origin + audioFilmSource)).status(), 200);
  const jobs = await api('/api/studio/production/status?board_id=' + secondBoard.id);
  assert(jobs.jobs.length > 0 && jobs.jobs.every(job => job.board_id === secondBoard.id));
  await page.locator('[data-project="' + originalBoard.id + '"]').click();
  await page.locator('[data-project="' + originalBoard.id + '"].chosen').waitFor();
  await page.locator('.production-video').waitFor({state: 'hidden'});
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  assert.equal(await page.locator('.production-video').count(), 0, 'Other-project film must not be displayed');
  assert.equal((await api('/api/studio/production/status?board_id=' + originalBoard.id)).jobs.length, 0);
  check('real local MP4 renders with default silence and opt-in audio, and production stays project-scoped');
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
  const deck = path.join(fixture, 'synthetic-deck.zip');
  writeDeck(deck, fixtureImages.slice(0, 2), 'Synthetic frame');
  await page.getByRole('button', {name: 'Choose JPEGs or ZIPs', exact: true}).click();
  await page.getByText(/save exported deck ZIPs to your ShotDeck inbox/).waitFor();
  const fileInput = page.getByLabel('ShotDeck JPEGs or deck ZIPs', {exact: true});
  await fileInput.setInputFiles(deck);
  const arrival = path.join(fixture, 'inbox-fixture.zip');
  writeDeck(arrival, fixtureImages.slice(2), 'Inbox frame');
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
  await page.getByRole('dialog', {name: 'Import ShotDeck references'}).getByRole('button', {name: 'Close', exact: true}).click();
  await page.clock.fastForward(6000);
  const inboxCard = page.locator('.shot-card').filter({hasText: 'Inbox frame 1'});
  await inboxCard.getByRole('button', {name: 'Set shot type', exact: true}).waitFor({timeout: 5000});
  check('the scheduled refresh imports a ZIP from the chosen folder into the open library after its import dialog closes');

  const inboxShotId = await inboxCard.getAttribute('data-shot');
  const openLibrary = await page.locator('#library-body').elementHandle();
  const libraryUrl = page.url();
  const statusUrl = origin + '/api/shotdeck/status';
  const beforeMetadata = await (await page.request.get(statusUrl)).json();
  const {token: syncToken} = await (await page.request.get(origin + '/api/session')).json();
  const inboxImage = Buffer.from(fixtureImages[2], 'base64');
  const inboxDigest = createHash('sha256').update(inboxImage).digest('hex');
  const inboxSource = 'https://shotdeck.com/shots?shotId=INBOX123';
  const sidecar = `${arrival}.metadata.json`;
  fs.writeFileSync(sidecar, JSON.stringify({
    [inboxDigest]: {source_url: inboxSource, shot_size: 'Close-up', shot_type: ['Profile']},
  }));
  fs.renameSync(sidecar, path.join(inbox, path.basename(sidecar)));
  const sync = await page.request.post(origin + '/api/sync', {headers: {'X-Director-Token': syncToken}, data: {}});
  assert.equal(sync.ok(), true);
  assert.equal((await sync.json()).imported, 0);
  await page.clock.fastForward(6000);
  await inboxCard.getByRole('button', {name: 'Close-up', exact: true}).waitFor({timeout: 20000});
  await inboxCard.getByText('Profile', {exact: true}).waitFor();
  assert.equal(await inboxCard.getAttribute('data-shot'), inboxShotId);
  assert.equal(await page.locator('.shot-card').count(), 1);
  assert.equal(page.url(), libraryUrl);
  assert.equal(await openLibrary.evaluate(element => element.isConnected), true);
  const afterMetadata = await (await page.request.get(statusUrl)).json();
  assert.equal(afterMetadata.total, beforeMetadata.total);
  assert.notEqual(afterMetadata.revision, beforeMetadata.revision);
  const enrichedShot = await (await page.request.get(origin + '/api/shots/' + inboxShotId)).json();
  assert.equal(enrichedShot.source_url, inboxSource);
  assert.equal(enrichedShot.original_sha256, inboxDigest);
  const originalInboxImage = await page.request.get(origin + enrichedShot.image_url);
  assert.deepEqual(await originalInboxImage.body(), inboxImage);
  check('late inbox metadata updates the open ShotDeck gallery with the same count, shot ID and original JPEG');

  await page.getByRole('button', {name: 'Import from ShotDeck', exact: true}).click();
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
  assert.equal(await page.getByRole('button', {name: 'Set shot type', exact: true}).count(), 2);
  const originalImage = await page.request.get(origin + await firstDeckCard.locator('img').getAttribute('src'));
  assert.deepEqual(await originalImage.body(), Buffer.from(fixtureImages[0], 'base64'));
  assert.equal(await firstDeckCard.locator('img').evaluate(image => getComputedStyle(image).objectFit), 'contain');
  await newOnShotDeck.waitFor();
  check('ShotDeck ZIP import keeps each original JPEG private and unmodified, with no inferred shot type');

  const initialFraming = firstDeckCard.locator('.caption').getByRole('button', {name: 'Set shot type', exact: true});
  const framingDialog = page.getByRole('dialog', {name: 'Set shot type'});
  const shotTypeInput = framingDialog.getByLabel('Shot type', {exact: true});
  const suggestShotType = framingDialog.getByRole('button', {name: 'Suggest shot type', exact: true});
  const shotTypeOptions = framingDialog.locator('[data-shot-type-suggestions]');
  const shotTypeLabels = ['Medium shot', 'Wide shot', 'Close-up'];
  const wideShotSuggestion = shotTypeOptions.getByRole('button', {name: 'Wide shot', exact: true});
  const suggestionsPath = '**/api/framing-suggestions';
  const suggestionRequests = [];
  const suggestionError = 'Could not read the still. Enter a shot type manually.';
  let releaseSuggestion;
  const holdSuggestion = new Promise(resolve => { releaseSuggestion = resolve; });
  const viewport = page.viewportSize();
  await page.route(suggestionsPath, async route => {
    const request = route.request();
    suggestionRequests.push([request.method(), request.postDataJSON()]);
    if (suggestionRequests.length === 1) return route.fulfill({status: 422, json: {error: suggestionError}});
    if (suggestionRequests.length === 3) {
      await holdSuggestion;
      return route.fulfill({status: 422, json: {error: suggestionError}});
    }
    return route.fulfill({json: {suggestions: shotTypeLabels}});
  });
  try {
    assert.equal(await page.getByRole('button', {name: 'Suggest shot type', exact: true}).count(), 0);
    const originalShot = await api('/api/shots/' + ids[0]);
    await initialFraming.click();
    const preview = framingDialog.locator('.shot-framing-preview img');
    await preview.waitFor();
    assert.equal(await preview.getAttribute('src'), originalShot.image_url);
    await preview.evaluate(image => image.decode());
    assert.deepEqual(suggestionRequests, [], 'Opening the editor does not request suggestions');

    await suggestShotType.click();
    await framingDialog.getByText(suggestionError, {exact: true}).waitFor();
    assert.equal(await shotTypeInput.isEditable(), true);
    await suggestShotType.click();
    await wideShotSuggestion.waitFor();
    assert.deepEqual(await shotTypeOptions.getByRole('button').allTextContents(), shotTypeLabels);
    assert.equal(await framingDialog.getByText(suggestionError, {exact: true}).count(), 0);
    await wideShotSuggestion.click();
    assert.equal(await shotTypeInput.inputValue(), 'Wide shot');
    assert.equal((await api('/api/shots/' + ids[0])).shot_size, originalShot.shot_size);
    await framingDialog.getByRole('button', {name: 'Close', exact: true}).click();
    await initialFraming.waitFor();

    await initialFraming.click();
    const [pendingSuggestion] = await Promise.all([
      page.waitForRequest(request => new URL(request.url()).pathname === '/api/framing-suggestions'),
      suggestShotType.click(),
    ]);
    await Promise.all([
      page.waitForEvent('requestfailed', request => request === pendingSuggestion),
      framingDialog.getByRole('button', {name: 'Close', exact: true}).click(),
    ]);
    releaseSuggestion();

    await initialFraming.click();
    await page.setViewportSize({width: 390, height: 844});
    assert.equal(await shotTypeInput.inputValue(), originalShot.shot_size);
    assert.equal(await wideShotSuggestion.count(), 0);
    assert.equal(await framingDialog.getByText(suggestionError, {exact: true}).count(), 0);
    await suggestShotType.click();
    await wideShotSuggestion.waitFor();
    for (const control of [preview, suggestShotType, wideShotSuggestion]) {
      assert(await control.evaluate(el => {
        const {left, right} = el.getBoundingClientRect();
        const dialog = el.closest('dialog');
        return left >= 0 && right <= innerWidth + 1 && dialog.scrollWidth <= dialog.clientWidth + 1;
      }), 'The still preview and suggestion controls fit at 390 pixels');
    }
    await wideShotSuggestion.click();
    await framingDialog.getByLabel('Film', {exact: true}).fill('Synthetic fixture film');
    await framingDialog.getByLabel('Shot title', {exact: true}).fill('A rectangular field');
    await framingDialog.getByRole('button', {name: 'Save shot type', exact: true}).click();
    await framingDialog.waitFor({state: 'hidden'});
    assert.equal((await api('/api/shots/' + ids[0])).shot_size, 'Wide shot');
    assert.deepEqual(suggestionRequests, Array.from({length: 4}, () => ['POST', {id: ids[0]}]));
  } finally {
    releaseSuggestion();
    await page.unroute(suggestionsPath);
    await page.setViewportSize(viewport);
  }
  check('still shot type suggestions show the chosen image, recover from an error, and persist only with Save at narrow width');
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
  await page.getByRole('button', {name: 'Synthetic fixture film 1 shot', exact: true}).waitFor();
  assert.equal(await page.locator('.film-tile').count(), 1);
  check('assigned framing appears immediately below the still, with scoped filters, search and title counts');

  await page.locator('a[href="#canvas"]').click();
  await page.getByRole('button', {name: 'Export', exact: true}).click();
  const privatePacket = JSON.parse(await readDownload('Editable Director project'));
  const privateShot = privatePacket.shots.find(shot => shot.id === ids[0]);
  assert.equal(privateShot.provenance_kind, 'shotdeck_reference');
  assert.equal(privateShot.shot_size, 'Wide shot');
  assert.equal(privateShot.data_url, `data:image/jpeg;base64,${fixtureImages[0]}`);
  privatePacket.board.title = 'Restored synthetic private project';
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('button', {name: 'Import project', exact: true}).click();
  await page.getByLabel('Project file', {exact: true}).setInputFiles({
    name: 'synthetic-private-project.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(privatePacket)),
  });
  await page.getByRole('button', {name: 'Import as new project', exact: true}).click();
  await page.getByRole('heading', {name: privatePacket.board.title, exact: true, level: 1}).waitFor();
  const restored = (await api('/api/studio/boards')).boards.find(board => board.title === privatePacket.board.title);
  assert.notEqual(restored.id, privatePacket.board.id);
  const restoredPin = restored.frames.find(frame => frame.shot_id === ids[0]);
  assert.equal(restoredPin.title, 'Wide shot · A rectangular field');
  assert.equal((await api('/api/shots/' + ids[0])).provenance_kind, 'shotdeck_reference');
  assert.equal((await api('/api/shots?collection=shotdeck')).total, 3);
  check('private editable JSON round-trips through the local project picker with the ShotDeck bytes, label and privacy intact');

  const canvasToggle = page.locator('#open-board');
  const drawer = page.locator('#right-panel');
  if (await drawer.isHidden()) await canvasToggle.click();
  await drawer.waitFor();
  await page.locator('a[href="#film"]').click();
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  await drawer.waitFor();
  await page.locator('a[href="#book"]').click();
  await page.getByRole('heading', {name: 'Field guide', exact: true}).waitFor();
  assert.equal(await canvasToggle.getAttribute('aria-expanded'), 'true');
  const dragPin = drawer.locator(`.mini-frame[data-edit="${restoredPin.id}"][draggable="true"]`);
  const unpinTarget = page.locator('#unpin-drop');
  await unpinTarget.waitFor({state: 'hidden'});
  await dragPin.scrollIntoViewIfNeeded();
  const pinBox = await dragPin.boundingBox();
  const x = pinBox.x + pinBox.width / 2;
  const y = pinBox.y + pinBox.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  try {
    await page.mouse.move(x - 24, y, {steps: 4});
    await unpinTarget.waitFor();
    const targetBox = await unpinTarget.boundingBox();
    await page.mouse.move(targetBox.x + targetBox.width / 2, targetBox.y + targetBox.height / 2, {steps: 8});
  } finally {
    await page.mouse.up();
  }
  await dragPin.waitFor({state: 'detached'});
  const afterUnpin = (await api('/api/studio/boards/' + restored.id)).board;
  assert.deepEqual(afterUnpin.frames.map(frame => frame.id), restored.frames.filter(frame => frame.id !== restoredPin.id).map(frame => frame.id));
  assert.equal((await api('/api/shots/' + ids[0])).id, ids[0]);
  assert((await api('/api/studio/boards/' + originalBoard.id)).board.frames.some(frame => frame.id === pinned.id));
  check('the canvas drawer stays open across Canvas, Production and Field guide, where dragging a pin out removes it from only that project');

  await page.locator('a[href="#favorites"]').click();
  await page.getByRole('heading', {name: 'Favorites', exact: true}).waitFor();
  await page.getByRole('button', {name: 'Filters', exact: true}).click();
  await page.getByRole('button', {name: 'Reset filters', exact: true}).click();
  const savedCard = page.locator(`.shot-card[data-shot="${favoriteShot}"]`);
  await savedCard.waitFor();
  await canvasToggle.click();
  await drawer.waitFor({state: 'hidden'});
  const favoritePinCount = afterUnpin.frames.filter(frame => frame.shot_id === favoriteShot).length;
  await savedCard.dragTo(canvasToggle);
  await drawer.waitFor();
  assert.equal((await api('/api/studio/boards/' + restored.id)).board.frames.filter(frame => frame.shot_id === favoriteShot).length, favoritePinCount + 1);
  await page.getByRole('link', {name: 'Shot library', exact: true}).click();
  await page.getByRole('heading', {name: 'Shot library', exact: true}).waitFor();
  await drawer.waitFor();
  assert.equal(await canvasToggle.count(), 1);
  assert.equal(await canvasToggle.getAttribute('aria-expanded'), 'true');
  check('dragging a favorite onto the collapsed masthead Canvas opens the drawer and persists the new pin across library navigation');

  await canvasToggle.click();
  await drawer.waitFor({state: 'hidden'});
  await firstDeckCard.locator('.still [data-inspect]').click();
  const details = page.getByRole('dialog', {name: 'Wide shot · A rectangular field', exact: true});
  const modalToggle = details.getByRole('button', {name: 'Canvas', exact: true});
  assert.equal(await modalToggle.getAttribute('aria-expanded'), 'false');
  await modalToggle.click();
  const modalDrawer = details.locator('#right-panel:not([hidden])');
  await modalDrawer.waitFor();
  await details.locator('img.detail-image[draggable="true"]').dragTo(modalDrawer.locator('.drawer-drop'));
  await modalDrawer.locator('.mini-frame').filter({hasText: 'Wide shot · A rectangular field'}).waitFor();
  assert(await details.isVisible());
  const afterDetails = (await api('/api/studio/boards/' + restored.id)).board;
  const modalPin = afterDetails.frames.find(frame => frame.shot_id === ids[0]);
  assert.equal(modalPin.title, 'Wide shot · A rectangular field');
  await details.getByRole('button', {name: 'Close', exact: true}).click();
  await details.waitFor({state: 'hidden'});
  await page.locator('body > #right-panel:not([hidden])').waitFor();
  check('the detail modal Canvas control opens the drawer and accepts a still drag without closing the detail');

  await page.getByRole('button', {name: 'AI chat', exact: true}).click();
  const draft = page.locator('#left-panel').getByRole('textbox', {name: 'Message', exact: true});
  const chatRoute = '/api/chat/' + restored.id;
  const {turns} = await api(chatRoute);
  await draft.fill('Compare this framing');
  await drawer.locator(`.mini-frame[data-edit="${modalPin.id}"]`).dragTo(draft);
  assert.equal(await draft.inputValue(), `Compare this framing\n${modalPin.title}`);
  assert.deepEqual((await api(chatRoute)).turns, turns);
  assert.deepEqual((await api('/api/studio/boards/' + restored.id)).board.frames, afterDetails.frames);
  check('dragging a drawer pin into the unsent AI chat draft appends its title and leaves the project and chat history intact');

  await page.locator('a[href="#canvas"]').click();
  const stageTransfer = page.locator(`[data-frame="${modalPin.id}"] [data-stage-transfer][draggable="true"]`);
  await stageTransfer.waitFor();
  await draft.fill('Review this shot');
  await stageTransfer.dragTo(draft);
  assert.equal(await draft.inputValue(), `Review this shot\n${modalPin.title}`);
  assert.deepEqual((await api(chatRoute)).turns, turns);
  assert.deepEqual((await api('/api/studio/boards/' + restored.id)).board.frames, afterDetails.frames);
  await Promise.all([
    assert.rejects(page.waitForRequest(request => request.method() === 'PUT' &&
      new URL(request.url()).pathname === `/api/studio/boards/${restored.id}`, {timeout: 600}), {name: 'TimeoutError'}),
    stageTransfer.dragTo(page.locator(`[data-frame="${modalPin.id}"]`), {targetPosition: {x: 18, y: 20}}),
  ]);
  assert.deepEqual((await api('/api/studio/boards/' + restored.id)).board.frames, afterDetails.frames);
  check('the full Canvas transfer handle copies into chat and a release back onto the stage leaves the frame in place');
  await page.getByRole('button', {name: 'Close chat', exact: true}).click();

  const projectPath = '/api/studio/boards/' + restored.id;
  const savedReply = 'Let the light travel across the rectangular field before the cut.';
  const earlierBrief = 'Keep the continuity from the previous setup.';
  const earlierPrompt = 'Hold the camera steady.';
  const projectForReply = (await api(projectPath)).board;
  projectForReply.notes = earlierBrief;
  projectForReply.frames.find(frame => frame.id === modalPin.id).prompt = earlierPrompt;
  await api(projectPath, {board: projectForReply, expected_revision: projectForReply.revision}, 'PUT');
  // Seed one saved response in the disposable chat database, without invoking a subscription host.
  execFileSync(python, ['-c', [
    'import sqlite3, sys',
    'with sqlite3.connect(sys.argv[1]) as db:',
    '    db.execute("INSERT INTO turns(board,question,job,answer,host) VALUES (?,?,?,?,?)", (sys.argv[2], "Synthetic production question", "saved-reply-fixture", sys.argv[3], "codex"))',
  ].join('\n'), path.join(workspace, 'chat.sqlite3'), restored.id, savedReply]);
  await page.getByRole('button', {name: 'AI chat', exact: true}).click();
  const useReply = page.locator('#left-panel').getByRole('button', {name: 'Use in production', exact: true});
  const replyEditor = page.getByRole('dialog', {name: 'Use in production', exact: true});
  const destination = replyEditor.getByRole('combobox', {name: 'Save to', exact: true});
  const preview = replyEditor.getByRole('textbox', {name: 'Reviewed text', exact: true});
  const saveReply = replyEditor.getByRole('button', {name: 'Save and open Production', exact: true});
  const shotPrompt = destination.locator('option').filter({hasText: 'Wide shot · A rectangular field · Motion prompt'});
  await useReply.click();
  assert.equal(await preview.inputValue(), `${earlierBrief}\n\n${savedReply}`);
  await destination.selectOption(await shotPrompt.getAttribute('value'));
  assert.equal(await preview.inputValue(), `${earlierPrompt}\n\n${savedReply}`);
  const reviewedPrompt = `${earlierPrompt}\n\nMove the light across the set, then cut.`;
  await preview.fill(reviewedPrompt);
  await destination.selectOption('0');
  await destination.selectOption(await shotPrompt.getAttribute('value'));
  assert.equal(await preview.inputValue(), reviewedPrompt);

  const newer = (await api(projectPath)).board;
  const newerBrief = `${earlierBrief}\nMatch the previous window light.`;
  newer.notes = newerBrief;
  await api(projectPath, {board: newer, expected_revision: newer.revision}, 'PUT');
  await saveReply.click();
  const replyError = replyEditor.getByRole('alert');
  await replyError.waitFor();
  assert.equal(await replyError.textContent(), 'This board changed in another window. Reload before saving.');
  assert.equal(await preview.inputValue(), reviewedPrompt);
  const afterConflict = (await api(projectPath)).board;
  assert.equal(afterConflict.notes, newerBrief);
  assert.equal(afterConflict.frames.find(frame => frame.id === modalPin.id).prompt, earlierPrompt);
  await replyEditor.getByRole('button', {name: 'Close', exact: true}).click();
  check('reviewing a saved AI reply keeps destination edits and leaves the board unchanged on a revision conflict');

  await useReply.click();
  assert.equal(await preview.inputValue(), `${newerBrief}\n\n${savedReply}`);
  await destination.selectOption(await shotPrompt.getAttribute('value'));
  await preview.fill(reviewedPrompt);
  await saveReply.click();
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  await useReply.click();
  assert.equal(await preview.inputValue(), `${newerBrief}\n\n${savedReply}`);
  await saveReply.click();
  await replyEditor.waitFor({state: 'hidden'});
  const reviewSaved = (await api(projectPath)).board;
  assert.equal(reviewSaved.notes, `${newerBrief}\n\n${savedReply}`);
  assert.equal(reviewSaved.frames.find(frame => frame.id === modalPin.id).prompt, reviewedPrompt);
  const handoff = await api(projectPath + '/handoff', {});
  const handedOff = JSON.parse(handoff.prompt.slice(handoff.prompt.indexOf('\n\n{') + 2));
  assert.equal(handedOff.notes, reviewSaved.notes);
  assert.equal(handedOff.shots.find(shot => shot.id === modalPin.id).prompt, reviewedPrompt);
  assert.deepEqual((await api('/api/studio/boards/' + originalBoard.id)).board.frames.find(frame => frame.id === pinned.id), pinned);
  await page.getByRole('button', {name: 'Close chat', exact: true}).click();
  check('reviewed reply text saves to the selected shot motion prompt or project brief and is carried into the Higgsfield handoff');

  await canvasToggle.click();
  await drawer.waitFor({state: 'hidden'});
  await page.setViewportSize({width: 390, height: 844});
  assert(await canvasToggle.evaluate(toggle => {
    const bounds = toggle.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth && bounds.top >= 0 && bounds.bottom <= innerHeight;
  }));
  await canvasToggle.click();
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  await drawer.waitFor({state: 'hidden'});
  await page.setViewportSize({width: 1440, height: 1000});
  check('the masthead Canvas button remains in reach on desktop and at a 390-pixel viewport');

  await page.locator('a[href="#feeds"]').click();
  const inboxStatus = page.getByRole('region', {name: 'ShotDeck inbox', exact: true});
  const filenameImports = inboxStatus.getByRole('checkbox', {name: 'Import by filename', exact: true});
  await inboxStatus.getByText('Decks cinéma', {exact: true}).waitFor();
  assert.equal(await filenameImports.isChecked(), false);
  assert(!(await inboxStatus.textContent()).includes(fixture));
  await inboxStatus.getByText('1 deck processed', {exact: true}).waitFor();
  const notices = page.getByRole('region', {name: 'ShotDeck Tuesday Drops', exact: true});
  const showDropArticles = async () => {
    const articles = notices.locator('details').filter({hasText: 'Drop articles'});
    if (!(await articles.evaluate(element => element.open))) await articles.locator('summary').click();
  };
  await showDropArticles();
  const dropArticles = notices.locator('#shotdeck-notices-list');
  const latestNotice = dropArticles.getByRole('link', {name: 'Studio stories & screen tests', exact: true});
  await latestNotice.waitFor();
  assert.equal(await latestNotice.getAttribute('href'), 'https://community.shotdeck.com/tuesday-drops/studio-stories/');
  assert.equal(await dropArticles.locator('time').first().getAttribute('datetime'), '2026-12-01');
  assert.equal(await dropArticles.locator('li').count(), 2);
  assert.equal(await dropArticles.locator('img').count(), 0);
  assert(!(await dropArticles.textContent()).includes('Article-only description.'));
  const statusFailure = 'Fixture source status unavailable.';
  await page.route('**/api/sources', route => route.fulfill({status: 503, json: {error: statusFailure}}), {times: 1});
  await page.getByRole('button', {name: 'Refresh now', exact: true}).click();
  await page.getByText(statusFailure, {exact: true}).waitFor();
  fs.unlinkSync(noticesFixture);
  await delay(1100);
  await page.clock.fastForward(2000);
  await notices.getByText('Showing the last saved notices.', {exact: true}).waitFor();
  await latestNotice.waitFor();
  fs.writeFileSync(path.join(inbox, 'retry-fixture.zip'), 'Incomplete ZIP');
  await page.getByRole('button', {name: 'Refresh now', exact: true}).click();
  await inboxStatus.getByText('1 deck processed · 1 awaiting retry', {exact: true}).waitFor();
  await inboxStatus.getByText(/retry-fixture\.zip/).waitFor();
  await page.reload();
  await inboxStatus.getByText(/retry-fixture\.zip/).waitFor();
  await notices.getByText('Showing the last saved notices.', {exact: true}).waitFor();
  await showDropArticles();
  await latestNotice.waitFor();
  check('Shot sources refreshes dated ShotDeck notices after a failed panel reload and preserves them through feed failure');
  check('Shot sources shows the selected folder name, import count, and retry error after reload');
  fs.unlinkSync(path.join(inbox, 'retry-fixture.zip'));

  const originalBytes = await page.evaluate(() => {
    const image = document.createElement('canvas');
    image.width = 80;
    image.height = 60;
    const drawing = image.getContext('2d');
    drawing.fillStyle = '#bb8a46';
    drawing.fillRect(0, 0, 80, 60);
    return image.toDataURL('image/png').split(',')[1];
  });
  const directorOriginal = await api('/api/shots', {
    image_base64: originalBytes, provenance_kind: 'director_original', title: 'Lantern in the corridor',
    film: 'The Lantern Room', shot_size: 'Wide shot', lighting: 'Practical light', colors: ['Amber'],
    shot_type: ['Establishing shot'],
    director: 'Dana Fuji', genre: 'Drama',
  });
  await Promise.all([libraryResponse('shotdeck'), page.goto(origin + '/?originals-check#library')]);
  await page.locator('[data-reference-scope="shotdeck"][aria-pressed="true"]').waitFor();
  assert.equal(await page.locator(`.shot-card[data-shot="${directorOriginal.id}"]`).count(), 0);
  await chooseCollection('Director originals', 'director_originals');
  await page.locator('[data-reference-scope="director_originals"][aria-pressed="true"]').waitFor();
  const originalCard = page.locator(`.shot-card[data-shot="${directorOriginal.id}"]`);
  await originalCard.getByText('The Lantern Room · Director originals', {exact: true}).waitFor();
  await originalCard.getByText('Establishing shot', {exact: true}).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  await Promise.all([libraryResponse('director_originals', {q: 'lantern'}), page.getByLabel('Search shots').fill('lantern')]);
  await originalCard.getByRole('button', {name: 'Inspect Lantern in the corridor', exact: true}).click();
  await page.getByText(/AI-generated with OpenAI ImageGen/).waitFor();
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  await page.locator('a[href="#titles"]').click();
  await page.getByText('1 project', {exact: true}).waitFor();
  await Promise.all([libraryResponse('director_originals', {film: 'The Lantern Room'}), page.getByRole('button', {name: 'The Lantern Room 1 shot', exact: true}).click()]);
  await originalCard.locator('[data-pin]').click();
  await page.getByText('Wide shot · Lantern in the corridor', {exact: true}).waitFor();
  await page.locator('a[href="#canvas"]').click();
  await page.getByRole('button', {name: 'Export', exact: true}).click();
  const originalsPacket = JSON.parse(await readDownload('Editable Director project'));
  const exportedOriginal = originalsPacket.shots.find(shot => shot.id === directorOriginal.id);
  assert.equal(exportedOriginal.provenance_kind, 'director_original');
  assert.deepEqual(exportedOriginal.shot_type, ['Establishing shot']);
  assert.equal(exportedOriginal.source_name, 'Director originals');
  assert.equal(exportedOriginal.data_url, `data:image/png;base64,${originalBytes}`);
  originalsPacket.board.title = 'Restored originals smoke test';
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('button', {name: 'Import project', exact: true}).click();
  await page.getByLabel('Project file', {exact: true}).setInputFiles({
    name: 'originals-smoke-test.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(originalsPacket)),
  });
  await page.getByRole('button', {name: 'Import as new project', exact: true}).click();
  await page.getByRole('heading', {name: originalsPacket.board.title, exact: true, level: 1}).waitFor();
  const restoredOriginals = (await api('/api/studio/boards')).boards.find(board => board.title === originalsPacket.board.title);
  assert.equal(restoredOriginals.frames.find(frame => frame.shot_id === directorOriginal.id).title, 'Wide shot · Lantern in the corridor');
  assert.equal((await api('/api/shots?collection=director_originals')).total, 1);
  assert.equal((await api('/api/shots/' + directorOriginal.id)).provenance_kind, 'director_original');
  check('ShotDeck opens first in a mixed workspace and originals remain available for search, titles, pinning and project restore');

  const moreOriginals = await page.evaluate(() => ['#657981', '#b98045'].map(color => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 24;
    const drawing = canvas.getContext('2d');
    drawing.fillStyle = color;
    drawing.fillRect(0, 0, 24, 24);
    return canvas.toDataURL('image/png').split(',')[1];
  }));
  for (const [index, [title, light, color]] of [
    ['Silhouette at the gate', 'Backlight', 'Silver'],
    ['Bright corridor edge', 'Hard light', 'Amber'],
  ].entries()) {
    await api('/api/shots', {image_base64: moreOriginals[index], provenance_kind: 'director_original', title,
      film: 'The Lantern Room', lighting: light, colors: [color], media_type: index === 1 ? 'Movie' : ''});
  }
  await page.getByRole('link', {name: 'Shot library', exact: true}).click();
  const shotSearch = page.getByLabel('Search shots', {exact: true});
  await Promise.all([libraryResponse('director_originals', {q: 'lit from behind'}), shotSearch.fill('lit from behind')]);
  await page.getByRole('button', {name: 'Inspect Silhouette at the gate', exact: true}).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  await Promise.all([libraryResponse('director_originals', {q: null}), shotSearch.fill('')]);
  await page.getByRole('button', {name: 'Filters', exact: true}).click();
  const lightingFilter = page.getByRole('combobox', {name: 'Lighting', exact: true});
  const chip = (name, value) => page.getByRole('button', {name: `Remove ${name} filter ${value}`, exact: true});
  await lightingFilter.selectOption('Practical light');
  await chip('Lighting', 'Practical light').waitFor();
  await lightingFilter.selectOption('Backlight');
  await chip('Lighting', 'Backlight').waitFor();
  assert.equal(await page.locator('.shot-card').count(), 2);
  await page.getByRole('button', {name: 'Save search', exact: true}).click();
  const savedLighting = page.locator('[data-load]').filter({hasText: 'Practical light / Backlight'});
  await savedLighting.waitFor();
  await page.getByRole('button', {name: 'Reset filters', exact: true}).click();
  await chip('Lighting', 'Backlight').waitFor({state: 'detached'});
  await savedLighting.click();
  await chip('Lighting', 'Backlight').waitFor();
  await page.getByRole('combobox', {name: 'Color', exact: true}).selectOption('Amber');
  await chip('Color', 'Amber').waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  await chip('Lighting', 'Practical light').click();
  await page.getByRole('heading', {name: 'No matching shots', exact: true}).waitFor();
  await chip('Lighting', 'Backlight').waitFor();
  await page.goBack();
  await chip('Lighting', 'Practical light').waitFor();
  await originalCard.waitFor();
  const restoredFilters = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
  assert.deepEqual(restoredFilters.getAll('lighting'), ['Practical light', 'Backlight']);
  await page.getByRole('button', {name: 'Filters', exact: true}).click();
  await lightingFilter.selectOption('');
  await chip('Lighting', 'Backlight').waitFor({state: 'detached'});
  await chip('Color', 'Amber').waitFor();
  assert.equal(await page.locator('.shot-card').count(), 2);
  check('repeated craft filters combine within and across facets and survive saved search, browser Back, and independent clearing');

  await page.getByRole('link', {name: 'Discover', exact: true}).click();
  const recent = page.getByRole('region', {name: 'Recently added', exact: true});
  await recent.getByRole('button', {name: 'Lantern in the corridor Wide shot', exact: true}).click();
  const inspection = page.getByRole('navigation', {name: 'Browse shots', exact: true});
  await inspection.getByRole('button', {name: 'Previous shot', exact: true}).click();
  await page.getByRole('heading', {name: 'Silhouette at the gate', exact: true}).waitFor();
  await inspection.getByRole('button', {name: 'Next shot', exact: true}).press('ArrowRight');
  await page.getByRole('heading', {name: 'Lantern in the corridor', exact: true}).waitFor();
  await page.getByRole('button', {name: 'More from this title', exact: true}).click();
  const sameTitle = page.locator('[data-inspection-results]');
  await sameTitle.getByRole('button', {name: 'Inspect Silhouette at the gate', exact: true}).waitFor();
  assert.equal(await sameTitle.getByRole('button', {name: 'Inspect Lantern in the corridor', exact: true}).count(), 0);
  assert.equal(await sameTitle.getByRole('button', {name: 'Inspect Bright corridor edge', exact: true}).count(), 0);
  await sameTitle.getByRole('button', {name: 'Inspect Silhouette at the gate', exact: true}).click();
  await page.getByRole('heading', {name: 'Silhouette at the gate', exact: true}).waitFor();
  await page.getByRole('button', {name: 'Back to inspected shot', exact: true}).click();
  await page.getByRole('heading', {name: 'Lantern in the corridor', exact: true}).waitFor();
  check('the shot inspector compares an exact-title peer and restores the original browsing context');
  await page.getByRole('button', {name: 'Find visually similar stills', exact: true}).click();
  const matching = page.getByRole('dialog', {name: 'Visual matches', exact: true});
  const visualResults = matching.locator('#dialog-body');
  await matching.getByRole('button', {name: /Bright corridor edge/}).waitFor();
  await matching.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('link', {name: 'Titles', exact: true}).click();
  await page.getByLabel('Find a title', {exact: true}).fill('Dana Fuji');
  await page.getByRole('button', {name: 'Details for The Lantern Room', exact: true}).click();
  const titleDetails = page.getByRole('dialog', {name: 'The Lantern Room', exact: true});
  await titleDetails.getByText('Dana Fuji', {exact: true}).waitFor();
  await titleDetails.getByRole('button', {name: 'Browse 3 shots', exact: true}).click();
  await page.locator('[data-quick="media_type"]').selectOption('Movie');
  await chip('Media type', 'Movie').waitFor();
  await page.getByRole('button', {name: 'Find by image', exact: true}).click();
  await page.getByLabel('Reference image', {exact: true}).setInputFiles({
    name: 'fixture.png', mimeType: 'image/png', buffer: Buffer.from(originalBytes, 'base64'),
  });
  await page.getByRole('button', {name: 'Find matches', exact: true}).click();
  await visualResults.getByRole('button', {name: /Lantern in the corridor/}).click();
  assert.equal((await api('/api/shots?collection=director_originals')).total, 3);
  await page.getByRole('button', {name: 'More from this title', exact: true}).click();
  await sameTitle.getByRole('button', {name: 'Inspect Silhouette at the gate', exact: true}).waitFor();
  assert.equal(await sameTitle.getByRole('button', {name: 'Inspect Bright corridor edge', exact: true}).count(), 0);
  await page.locator('#close-dialog').click();
  await chip('Media type', 'Movie').click();
  await page.getByRole('button', {name: 'All references', exact: true}).click();
  await originalCard.getByRole('button', {name: 'Inspect Lantern in the corridor', exact: true}).click();
  const crossCollection = page.waitForRequest(request => new URL(request.url()).pathname === '/api/visual-search');
  await page.getByRole('button', {name: 'Find visually similar stills', exact: true}).click();
  assert.equal((await crossCollection).postDataJSON().collection, 'all');
  await matching.getByRole('button', {name: /Bright corridor edge/}).waitFor();
  await matching.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('button', {name: 'Director originals', exact: true}).click();
  await originalCard.waitFor();
  check('recent shots, inspector navigation, visual search and title credits work end to end with private uploads');

  const discoverLink = page.getByRole('link', {name: 'Discover', exact: true});
  const visibleShotIds = () => page.locator('.shot-card').evaluateAll(nodes => nodes.map(node => node.dataset.shot));
  await originalCard.locator('[data-inspect]').first().click();
  await page.getByRole('button', {name: 'Edit shot metadata', exact: true}).click();
  await page.getByLabel('Performers in this shot', {exact: true}).fill('Aída North\nRey Park, Jr.');
  await page.locator('#dialog [name=collections]').fill('Glass, smoke\nAfter dark');
  await page.locator('#dialog [name=time_period]').fill('1940s');
  await page.locator('#dialog [name=camera]').fill('Studio camera');
  await page.locator('#dialog [name=lens]').fill('45 mm');
  const optics = {lens_size: 'Medium', optical_format: 'Anamorphic', film_format: '35 mm'};
  for (const [field, value] of Object.entries({...optics, lighting_type: 'Practical'}))
    await page.locator(`#dialog [name=${field}]`).fill(value);
  await page.locator('#dialog [name=people_count]').selectOption('2');
  await page.locator('#dialog [name=aspect_ratio]').fill('1.85:1');
  await page.getByRole('button', {name: 'Save metadata', exact: true}).click();
  await page.locator('[data-appearances]').getByText('Rey Park, Jr.', {exact: true}).waitFor();
  await page.locator('[data-memberships]').getByText('Glass, smoke', {exact: true}).waitFor();
  await page.locator('#dialog .specs').getByText('Anamorphic', {exact:true}).waitFor();
  await page.locator('#close-dialog').click();
  await page.locator('#filters').click();
  const filterFinder = page.getByRole('searchbox', {name:'Find a filter'});
  await filterFinder.fill('unknown option test');
  await page.getByText('No matches. Try a filter name or another value.', {exact:true}).waitFor();
  await filterFinder.fill('anamorp');
  assert.deepEqual(await page.locator('[data-filter]:visible').evaluateAll(els => els.map(el => el.dataset.filter)), ['optical_format']);
  await page.locator('[data-filter=optical_format]').selectOption('Anamorphic');
  await chip('Optical format', 'Anamorphic').waitFor();
  assert.equal(await filterFinder.inputValue(), 'anamorp');
  await filterFinder.fill('people');
  await page.locator('[data-filter=people_count]').selectOption('2');
  await chip('Number of people', '2').waitFor();
  await filterFinder.fill('lighting type');
  const [litResults] = await Promise.all([
    libraryResponse('director_originals', {optical_format:'Anamorphic', people_count:'2', lighting_type:'Practical'}),
    page.locator('[data-filter=lighting_type]').selectOption('Practical'),
  ]);
  assert.deepEqual((await litResults.json()).shots.map(shot => shot.id), [directorOriginal.id]);
  await chip('Lighting type', 'Practical').waitFor();
  await page.reload();
  await chip('Number of people', '2').waitFor();
  assert.deepEqual(await visibleShotIds(), [directorOriginal.id]);
  await page.locator('#filters').click();
  await page.locator('.filter-drawer [data-reset]').click();
  await chip('Number of people', '2').waitFor({state:'detached'});
  check('Filter lookup finds labels and values, persists selections through reload and clears them together');
  await page.getByRole('link', {name: 'Titles', exact: true}).click();
  const titleFilters = {camera: 'Studio camera', lens: '45 mm', 'aspect-ratio': '1.85:1',
    'lens-size': 'Medium', 'optical-format': 'Anamorphic', 'film-format': '35 mm',
    'time-period': '1940s', collections: 'Collection: Glass, smoke'};
  for (const [field, option] of Object.entries(titleFilters)) {
    await page.locator('#title-' + field).selectOption(option);
    await page.locator('#title-results:not([aria-busy]) .film-tile').first().waitFor();
  }
  assert.equal(await page.locator('.film-tile .title-cover-size').innerText(), 'Wide shot');
  const opticalRelease = libraryResponse('director_originals', {...optics,film:'The Lantern Room'});
  await page.getByRole('button', {name: 'Details for The Lantern Room', exact: true}).click();
  assert.equal((await (await opticalRelease).json()).total, 1);
  const releaseFrame = page.locator('[data-release-frame]');
  await releaseFrame.waitFor();
  assert.equal(await releaseFrame.getAttribute('data-release-frame'), directorOriginal.id);
  const [scopedRelease] = await Promise.all([
    libraryResponse('director_originals', {...optics, camera: 'Studio camera', lens: '45 mm', aspect_ratio: '1.85:1',
      time_period: '1940s', tag: 'Collection: Glass, smoke'}),
    page.getByRole('button', {name: 'Browse 1 shot', exact: true}).click(),
  ]);
  assert.deepEqual((await scopedRelease.json()).shots.map(shot => shot.id), [directorOriginal.id]);
  await page.goBack();
  await page.locator('[data-reset-title-filters]').click();
  await page.getByRole('button', {name: 'The Lantern Room 3 shots', exact: true}).waitFor();
  await page.getByRole('link', {name: 'Shot library', exact: true}).click();
  await originalCard.waitFor();
  check('Titles scopes covers, release frames and shot results by camera, lens, aspect ratio, story period and collection');
  await discoverLink.click();
  await page.locator('[data-discover-title="The Lantern Room"]').first().waitFor();
  assert.equal(new URL(page.url()).hash, '#discover?collection=director_originals');
  await page.reload();
  await page.locator('[data-discover-role="performers"]').click();
  await page.locator('#discover-people-search').fill('aida');
  const person = page.locator('[data-discover-person]');
  assert.equal(await person.count(), 1);
  assert.equal(await person.locator('.discover-framing').innerText(), 'Wide shot');
  await person.click();
  await originalCard.waitFor();
  assert.deepEqual(await visibleShotIds(), [directorOriginal.id]);
  await discoverLink.click();
  await page.locator('[data-discover-role="directors"]').click();
  await page.locator('[data-discover-person="Dana Fuji"]').click();
  await originalCard.waitFor();
  await discoverLink.click();
  await page.locator('[data-discover-title="The Lantern Room"]').filter({hasText: '2 shots'}).click();
  await originalCard.waitFor();
  assert.equal((await visibleShotIds()).length, 2);
  check('Discover keeps the collection across reload and finds titles, directors and shot-specific performers');

  await chooseCollection('All references', null);
  await chooseCollection('Director originals', 'director_originals');
  await page.locator('#sort').selectOption('random');
  await page.locator('#shuffle-again').waitFor();
  const randomHash = new URL(page.url()).hash;
  assert.match(randomHash, /[?&]seed=[a-f0-9]{16}(&|$)/);
  const randomOrder = await visibleShotIds();
  assert.equal(randomOrder.length, 3);
  await page.reload();
  await originalCard.waitFor();
  assert.deepEqual(await visibleShotIds(), randomOrder);
  await page.locator('#shuffle-again').click();
  await page.waitForFunction(hash => location.hash !== hash, randomHash);
  await originalCard.waitFor();
  assert.deepEqual((await visibleShotIds()).sort(), randomOrder.sort());
  check('Random order survives reload and Shuffle again preserves all references');

  await page.getByRole('button', {name: 'Projects', exact: true}).click();
  const projects = page.locator('#left-panel');
  await projects.getByRole('button', {name: 'New folder', exact: true}).click();
  await page.getByLabel('Folder name', {exact: true}).fill('Look development');
  await page.getByRole('button', {name: 'Create folder', exact: true}).click();
  await projects.getByText('Look development', {exact: true}).waitFor();
  const folder = (await api('/api/studio/boards')).folders.find(item => item.title === 'Look development');
  await projects.getByRole('button', {name: 'New project', exact: true}).click();
  await page.getByLabel('Project title', {exact: true}).fill('Interior selects');
  await page.getByLabel('Location', {exact: true}).selectOption(folder.id);
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  await projects.getByRole('button', {name: 'Interior selects', exact: true}).waitFor();
  const interior = (await api('/api/studio/boards')).boards.find(item => item.title === 'Interior selects');
  assert.equal(interior.parent_id, folder.id);
  await projects.locator(`[data-project="${restoredOriginals.id}"]`).click();
  await originalCard.getByRole('button', {name: 'Inspect Lantern in the corridor', exact: true}).click();
  await page.getByRole('button', {name: 'Add to project…', exact: true}).click();
  const addProject = page.getByRole('dialog', {name: 'Add to project or deck', exact: true});
  const destinationSearch = addProject.getByRole('searchbox', {name: 'Find a project or deck', exact: true});
  const interiorName = 'Look development › Interior selects';
  await destinationSearch.fill('interior');
  await addProject.getByRole('checkbox', {name: interiorName, exact: true}).check();
  await addProject.getByRole('button', {name: 'Add shot', exact: true}).click();
  await addProject.waitFor({state: 'hidden'});
  assert.deepEqual((await api('/api/studio/boards/' + interior.id)).board.frames.map(frame => frame.shot_id), [directorOriginal.id]);
  await projects.locator(`[data-project="${restoredOriginals.id}"].chosen`).waitFor();

  await page.locator('#multi').click();
  await page.getByLabel('Select Lantern in the corridor', {exact: true}).check();
  await page.getByLabel('Select Silhouette at the gate', {exact: true}).check();
  await page.getByRole('button', {name: 'Add selected to project…', exact: true}).click();
  await addProject.getByRole('button', {name: 'Create a new deck…', exact: true}).click();
  await addProject.getByLabel('Deck title', {exact: true}).fill('Late light');
  await addProject.getByLabel('Location', {exact: true}).selectOption(interior.id);
  await addProject.getByRole('button', {name: 'Add 2 shots', exact: true}).click();
  await addProject.waitFor({state: 'hidden'});
  const lateLight = (await api('/api/studio/boards')).boards.find(item => item.title === 'Late light');
  assert.equal(lateLight.parent_id, interior.id);
  assert.equal(lateLight.frames.length, 2);
  assert.equal((await api('/api/studio/boards/' + restoredOriginals.id)).board.frames.length, restoredOriginals.frames.length);

  await page.locator('#multi').click();
  await page.getByLabel('Select Silhouette at the gate', {exact: true}).check();
  await page.getByLabel('Select Bright corridor edge', {exact: true}).check();
  await page.getByRole('button', {name: 'Add selected to project…', exact: true}).click();
  await destinationSearch.fill('interior');
  await addProject.getByRole('checkbox', {name: interiorName, exact: true}).check();
  await destinationSearch.fill('late light');
  assert.equal(await addProject.getByRole('checkbox', {name: interiorName, exact: true}).count(), 0);
  const lateLightName = `${interiorName} › Late light`;
  await addProject.getByRole('checkbox', {name: lateLightName, exact: true}).check();
  await destinationSearch.fill('');
  assert.equal(await addProject.getByRole('checkbox', {name: interiorName, exact: true}).isChecked(), true);
  assert.equal(await addProject.getByRole('checkbox', {name: lateLightName, exact: true}).isChecked(), true);
  await addProject.getByRole('button', {name: 'Add 2 shots', exact: true}).click();
  await addProject.waitFor({state: 'hidden'});
  await projects.locator(`[data-project="${restoredOriginals.id}"].chosen`).waitFor();
  const updatedLateLight = (await api('/api/studio/boards/' + lateLight.id)).board;
  const updatedInterior = (await api('/api/studio/boards/' + interior.id)).board;
  const expectedShots = (await api('/api/shots?collection=director_originals')).shots.map(shot => shot.id).sort();
  assert.deepEqual(updatedLateLight.frames.map(frame => frame.shot_id).sort(), expectedShots);
  assert.deepEqual(updatedInterior.frames.map(frame => frame.shot_id).sort(), expectedShots);
  assert.deepEqual((await api('/api/studio/boards/' + restoredOriginals.id)).board.frames, restoredOriginals.frames);
  check('one shot selection adds to multiple destinations across picker searches without duplicates or a canvas switch');

  const childRow = projects.locator(`[data-project-item="${lateLight.id}"]`);
  const targetRow = projects.locator(`[data-project-item="${restoredOriginals.id}"]`);
  await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/studio/boards/' + lateLight.id) && response.request().method() === 'PUT' && response.ok()),
    childRow.dragTo(targetRow),
  ]);
  await page.reload();
  await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await targetRow.locator('..').getByRole('button', {name: 'Late light', exact: true}).waitFor();
  const reordered = (await api('/api/studio/boards/' + lateLight.id)).board;
  assert.equal(reordered.parent_id, restoredOriginals.id);
  assert.deepEqual(reordered.frames, updatedLateLight.frames);
  check('folders and sub-decks keep stable canvases through moves, and single or bulk shots can be added without changing the active project');

  await page.getByRole('button', {name: 'Inspect Bright corridor edge', exact: true}).click();
  await page.getByRole('button', {name: 'Add to project…', exact: true}).click();
  await addProject.getByRole('checkbox', {name: 'Restored originals smoke test', exact: true}).check();
  let releasePinReply, acknowledgePin;
  const holdPinReply = new Promise(resolve => { releasePinReply = resolve; });
  const pinCommitted = new Promise(resolve => { acknowledgePin = resolve; });
  await page.route('**/api/studio/boards/pin', async route => {
    const response = await route.fetch();
    acknowledgePin(response.ok());
    await holdPinReply;
    await route.fulfill({response});
  }, {times: 1});
  try {
    await addProject.getByRole('button', {name: 'Add shot', exact: true}).click();
    assert.equal(await pinCommitted, true);
    if (!(await drawer.isVisible())) await addProject.getByRole('button', {name: 'Canvas', exact: true}).click();
    await drawer.getByRole('button', {name: 'Open full canvas', exact: true}).click();
    await page.getByText(`${restoredOriginals.frames.length} items on canvas`, {exact: true}).waitFor();
  } finally {
    releasePinReply();
  }
  await page.getByText(`${restoredOriginals.frames.length + 1} items on canvas`, {exact: true}).waitFor();
  await page.locator('.stage').getByRole('button', {name: /Bright corridor edge/}).waitFor();
  check('the full canvas refreshes when an in-flight destination pin completes after navigation');

  await page.goto(origin + '/#library?collection=shotdeck');
  await page.getByRole('button', {name: 'Import from ShotDeck', exact: true}).click();
  const batchImages = await page.evaluate(() => ['#123456', '#56789a'].map(color => {
    const canvas = document.createElement('canvas');
    canvas.width = 100;
    canvas.height = 52;
    const drawing = canvas.getContext('2d');
    drawing.fillStyle = color;
    drawing.fillRect(0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg').split(',')[1];
  }));
  const batchFirst = path.join(fixture, 'first-valid.zip');
  const batchBad = path.join(fixture, 'corrupt-deck.zip');
  const batchLast = path.join(fixture, 'last-valid.zip');
  writeDeck(batchFirst, batchImages.slice(0, 1), 'Batch first');
  fs.writeFileSync(batchBad, 'incomplete ZIP');
  writeDeck(batchLast, batchImages, 'Batch last');
  const statuses = [];
  const isDeckRequest = request => new URL(request.url()).pathname === '/api/shotdeck/import';
  let active = 0, peak = 0;
  function started(request) { if (isDeckRequest(request)) peak = Math.max(peak, ++active); }
  function responded(response) {
    if (!isDeckRequest(response.request())) return;
    active--;
    statuses.push(response.status());
  }
  page.on('request', started);
  page.on('response', responded);
  const batch = page.getByRole('dialog', {name: 'Import ShotDeck references'});
  await batch.getByLabel('ShotDeck JPEGs or deck ZIPs').setInputFiles([batchFirst, batchBad, batchLast]);
  await batch.getByRole('button', {name: 'Import 3 decks', exact: true}).click();
  await batch.getByText('2 frames added. 1 deck needs attention.', {exact: true}).waitFor();
  await batch.getByText(/corrupt-deck\.zip/).waitFor();
  assert.deepEqual(statuses, [201, 400, 201]);
  assert.equal(peak, 1);
  const [retry] = await Promise.all([
    page.waitForResponse(response => isDeckRequest(response.request())),
    batch.getByRole('button', {name: 'Retry failed deck', exact: true}).click(),
  ]);
  assert.equal(retry.status(), 400);
  await batch.getByRole('button', {name: 'View ShotDeck library', exact: true}).click();
  assert.deepEqual(statuses, [201, 400, 201, 400]);
  page.off('request', started);
  page.off('response', responded);
  const batchShots = await api('/api/shots?collection=shotdeck&q=Batch');
  assert.equal(batchShots.total, 2);
  for (const shot of batchShots.shots) {
    const index = shot.original_filename.startsWith('Batch first') ? 0 : 1;
    const image = await page.request.get(origin + shot.image_url);
    assert.deepEqual(await image.body(), Buffer.from(batchImages[index], 'base64'));
  }
  check('multiple ShotDeck ZIPs import sequentially, preserve successful originals, and retry only the failed deck');

  await page.locator('a[href="#canvas"]').click();
  await page.getByRole('heading', {name: restoredOriginals.title, level: 1, exact: true}).waitFor();
  if (!(await projects.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await page.getByRole('button', {name: 'Project settings', exact: true}).click();
  const lifecycleDialog = page.getByRole('dialog', {name: 'Project settings', exact: true});
  await lifecycleDialog.getByRole('button', {name: 'Archive project', exact: true}).click();
  await lifecycleDialog.waitFor({state: 'hidden'});
  await targetRow.waitFor({state: 'detached'});
  await childRow.waitFor({state: 'detached'});
  let lifecycleListing = await api('/api/studio/boards');
  assert(!lifecycleListing.active_board_ids.includes(restoredOriginals.id));
  assert(!lifecycleListing.active_board_ids.includes(lateLight.id));
  assert.equal(lifecycleListing.boards.find(item => item.id === restoredOriginals.id).lifecycle, 'archived');
  assert.deepEqual(lifecycleListing.boards.find(item => item.id === lateLight.id).frames, updatedLateLight.frames);
  await projects.getByRole('button', {name: 'Archive', exact: true}).click();
  await projects.getByRole('button', {name: `Restore ${restoredOriginals.title}`, exact: true}).click();
  await projects.getByText('No archived projects.', {exact: true}).waitFor();
  await projects.getByRole('button', {name: 'Active', exact: true}).click();
  await targetRow.locator('..').getByRole('button', {name: 'Late light', exact: true}).waitFor();
  await targetRow.getByRole('button', {name: restoredOriginals.title, exact: true}).click();
  await page.getByRole('heading', {name: restoredOriginals.title, level: 1, exact: true}).waitFor();
  await page.getByRole('button', {name: 'Project settings', exact: true}).click();
  await lifecycleDialog.getByRole('button', {name: 'Move to Trash', exact: true}).click();
  await lifecycleDialog.waitFor({state: 'hidden'});

  lifecycleListing = await api('/api/studio/boards');
  const remainingIds = new Set(lifecycleListing.active_board_ids);
  for (const board of lifecycleListing.boards.filter(item => remainingIds.has(item.id))) {
    await api(`/api/studio/boards/${board.id}/lifecycle`, {status: 'archived', expected_revision: board.revision});
  }
  await page.reload();
  await page.getByRole('heading', {name: 'Canvas', level: 1, exact: true}).waitFor();
  await page.locator('#main').getByRole('button', {name: 'New project', exact: true}).waitFor();
  assert.deepEqual((await api('/api/studio/boards')).active_board_ids, []);
  await page.setViewportSize({width: 390, height: 844});
  await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await projects.getByRole('button', {name: 'Trash', exact: true}).click();
  const restoreProject = projects.getByRole('button', {name: `Restore ${restoredOriginals.title}`, exact: true});
  assert(await restoreProject.evaluate(button => {
    const bounds = button.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth;
  }));
  await restoreProject.click();
  await projects.getByText('No projects in Trash.', {exact: true}).waitFor();
  await projects.getByRole('button', {name: 'Close projects', exact: true}).click();
  await page.getByRole('heading', {name: restoredOriginals.title, level: 1, exact: true}).waitFor();
  await page.setViewportSize({width: 1440, height: 1000});
  assert.deepEqual((await api('/api/studio/boards/' + lateLight.id)).board.frames, updatedLateLight.frames);
  check('archive and trash protect nested canvases, restore their locations, and recover the last active project on mobile');

  await page.goto(origin + '/#titles?collection=all');
  await page.getByRole('button', {name: 'List', exact: true}).click();
  await page.getByRole('combobox', {name: 'Release year'}).selectOption('2026');
  await page.getByRole('checkbox', {name: 'Select Synthetic rehearsal', exact: true}).check();
  await page.getByRole('combobox', {name: 'Release year'}).selectOption('');
  await page.getByRole('combobox', {name: 'Genre', exact: true}).selectOption('mystery');
  await page.getByRole('checkbox', {name: 'Select Synthetic lighting study', exact: true}).check();
  const titleLayout = page.getByRole('group', {name: 'Title layout', exact: true});
  await titleLayout.getByRole('button', {name: 'Text', exact: true}).click();
  assert.equal(await page.locator('#title-results').getAttribute('data-title-view'), 'text');
  assert.equal(await page.locator('#title-results img:visible').count(), 0);
  assert(await page.getByRole('checkbox', {name: 'Select Synthetic lighting study', exact: true}).isChecked());
  const [titlesSelection] = await Promise.all([
    libraryResponse(null, {film: ['Synthetic rehearsal', 'Synthetic lighting study']}),
    page.getByRole('button', {name: 'Browse selected', exact: true}).click(),
  ]);
  assert.equal((await titlesSelection.json()).total, 2);
  await page.goBack();
  await titleLayout.getByRole('button', {name: 'Text', exact: true, pressed: true}).waitFor();
  assert.equal(await page.getByRole('combobox', {name: 'Genre', exact: true}).inputValue(), 'mystery');
  await page.getByRole('checkbox', {name: 'Select Synthetic lighting study', exact: true}).waitFor();
  assert.equal(await page.getByRole('checkbox', {name: 'Select Synthetic lighting study', exact: true}).isChecked(), true);
  check('title facets and text layout preserve multi-title selections across visits and open the combined shot library');

  const mediaType = page.locator('#title-media-type');
  await mediaType.selectOption('Commercial');
  const commercialTitle = page.getByRole('checkbox', {name: 'Select Synthetic lighting study', exact: true});
  await commercialTitle.waitFor();
  assert.equal(await page.getByRole('checkbox', {name: 'Select Synthetic rehearsal', exact: true}).count(), 0);
  assert.equal(await commercialTitle.isChecked(), false);
  await commercialTitle.check();
  const [mediaSelection] = await Promise.all([
    libraryResponse(null, {film: ['Synthetic lighting study'], media_type: ['Commercial']}),
    page.getByRole('button', {name: 'Browse selected', exact: true}).click(),
  ]);
  assert.deepEqual((await mediaSelection.json()).shots.map(shot => shot.media_type), ['Commercial']);
  await page.goBack();
  await commercialTitle.waitFor();
  assert.equal(await mediaType.inputValue(), 'Commercial');
  assert.equal(await commercialTitle.isChecked(), true);
  check('a media type scopes title counts and selections and survives the trip to the shot library and back');

  const secondReleaseImage = await page.evaluate(() => {
    const image = document.createElement('canvas');
    image.width = 96;
    image.height = 72;
    const drawing = image.getContext('2d');
    drawing.fillStyle = '#46534c';
    drawing.fillRect(0, 0, 96, 72);
    drawing.fillStyle = '#eddc9d';
    drawing.fillRect(58, 13, 18, 35);
    return image.toDataURL('image/jpeg', 0.9).split(',')[1];
  });
  const alternateRelease = await api('/api/shots', {image_base64: secondReleaseImage, title: 'A lamp by the window',
    film: 'Synthetic lighting study', year: '2026', media_type: 'Movie', shot_size: 'Medium shot', genre: 'Mystery'});
  await page.reload();
  await mediaType.selectOption('');
  const releaseButton = page.getByRole('button', {name: 'Details for Synthetic lighting study', exact: true});
  await releaseButton.click();
  const releaseDialog = page.locator('#dialog[open]');
  const release = releaseDialog.getByRole('combobox', {name: 'Release', exact: true});
  await release.selectOption({label: '2025 (Commercial)'});
  await releaseDialog.getByRole('button', {name: 'Add synopsis or links'}).click();
  const synopsis = releaseDialog.getByRole('textbox', {name: 'Synopsis'});
  await synopsis.fill('A 2025 lens study. <b>Focus holds</b>.');
  await releaseDialog.getByRole('button', {name: 'Add link', exact: true}).click();
  await releaseDialog.getByRole('textbox', {name: 'Link name'}).fill('Official listing');
  await releaseDialog.getByRole('textbox', {name: 'HTTPS address'}).fill('https://example.com/listing');
  await releaseDialog.getByRole('button', {name: 'Save changes'}).click();
  const official = releaseDialog.getByRole('link', {name: 'Official listing', exact: true});
  await official.waitFor();
  assert.equal(await official.getAttribute('href'), 'https://example.com/listing');
  assert.equal(await official.getAttribute('rel'), 'noopener noreferrer');
  await releaseDialog.getByText('A 2025 lens study. <b>Focus holds</b>.', {exact: true}).waitFor();
  await release.selectOption({label: '2026 (Movie)'});
  await releaseDialog.locator(`[data-release-frame="${alternateRelease.id}"]`).waitFor();
  assert.equal(await releaseDialog.locator('[data-release-frame]').count(), 1);
  assert.equal(await official.count(), 0);
  assert.equal(await releaseDialog.locator('img.detail-image').getAttribute('src'), alternateRelease.image_url);
  const [editionLibrary] = await Promise.all([
    libraryResponse(null, {film: ['Synthetic lighting study'], media_type: ['Movie'], year: ['2026']}),
    releaseDialog.getByRole('button', {name: 'Browse this release'}).click(),
  ]);
  assert.deepEqual((await editionLibrary.json()).shots.map(shot => shot.id), [alternateRelease.id]);
  await page.goBack();
  await releaseButton.click();
  await page.setViewportSize({width: 390, height: 844});
  await release.selectOption({label: '2025 (Commercial)'});
  assert.equal(await releaseDialog.locator('img.title-release-cover').getAttribute('src'), personalShots[1].image_url);
  await releaseDialog.getByRole('button', {name: 'Edit release details'}).click();
  await synopsis.fill('A pending local draft.');
  await api('/api/title-details', {collection: 'all', film: 'Synthetic lighting study', year: '2025',
    media_type: 'Commercial', synopsis: 'A more recent saved edit.', links: [], revision: 1});
  const [staleTitleSave] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/title-details') && response.status() === 409),
    releaseDialog.getByRole('button', {name: 'Save changes'}).click(),
  ]);
  const staleTitleError = await staleTitleSave.json();
  await releaseDialog.getByRole('status').getByText(staleTitleError.error, {exact: true}).waitFor();
  assert.equal(await synopsis.inputValue(), 'A pending local draft.');
  assert.equal(await releaseDialog.evaluate(dialog => dialog.scrollWidth > dialog.clientWidth), false);
  const compareTitle = releaseDialog.getByRole('button', {name: 'Compare saved version'});
  assert.equal(await compareTitle.evaluate(button => button === document.activeElement), true);
  await compareTitle.click();
  await releaseDialog.getByText('A more recent saved edit.', {exact: true}).waitFor();
  assert.equal(await synopsis.inputValue(), 'A pending local draft.');
  await releaseDialog.getByRole('textbox', {name: 'Link name'}).fill('Updated official listing');
  await releaseDialog.getByRole('button', {name: 'Replace saved details'}).click();
  await releaseDialog.getByText('A pending local draft.', {exact: true}).waitFor();
  await page.evaluate(() => {location.hash = '#discover';});
  await releaseDialog.waitFor({state: 'hidden'});
  await page.goBack();
  await page.reload();
  await releaseButton.click();
  await release.selectOption({label: '2025 (Commercial)'});
  await releaseDialog.getByText('A pending local draft.', {exact: true}).waitFor();
  await releaseDialog.getByRole('link', {name: 'Updated official listing'}).waitFor();
  await releaseDialog.getByRole('button', {name: 'Close', exact: true}).click();
  await page.setViewportSize({width: 1440, height: 1000});
  check('release-specific synopsis and official links persist, show the correct cover, and preserve a mobile stale draft');

  const titleBoardPath = `/api/studio/boards/${restoredOriginals.id}`;
  async function dropTitleCover(source, target, shot) {
    assert.equal(await source.getAttribute('src'), shot.image_url);
    const [saved] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === titleBoardPath &&
        response.request().method() === 'PUT' && response.ok(), {timeout: 6000}),
      source.dragTo(target),
    ]);
    const {board} = await saved.json();
    const frame = board.frames.at(-1);
    assert.equal(frame.shot_id, shot.id);
    await drawer.locator(`.mini-frame[data-edit="${frame.id}"]`).waitFor();
  }
  const titleTile = page.locator('.film-tile').filter({hasText: 'Synthetic lighting study'});
  const tileCover = titleTile.locator('img');
  await titleLayout.getByRole('button', {name: 'Grid', exact: true}).click();
  if (await drawer.isVisible()) await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  await dropTitleCover(tileCover, canvasToggle, alternateRelease);
  await titleLayout.getByRole('button', {name: 'List', exact: true}).click();
  await dropTitleCover(tileCover, drawer.locator('.drawer-drop'), alternateRelease);
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();

  await releaseButton.click();
  await dropTitleCover(releaseDialog.locator('img.detail-image'),
    releaseDialog.getByRole('button', {name: 'Canvas', exact: true}), alternateRelease);
  await release.selectOption({label: '2025 (Commercial)'});
  await dropTitleCover(releaseDialog.locator('img.title-release-cover'),
    releaseDialog.locator('#right-panel .drawer-drop'), personalShots[1]);
  await releaseDialog.getByRole('heading', {name: 'Synthetic lighting study', exact: true}).waitFor();
  await releaseDialog.getByRole('button', {name: 'Close', exact: true}).click();
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();

  const titleCount = (await api(titleBoardPath)).board.frames.length;
  let finishDelayedCoverDrop;
  const delayedCoverDrop = new Promise(resolve => { finishDelayedCoverDrop = resolve; });
  const titleBoardUrl = origin + titleBoardPath;
  await page.route(titleBoardUrl, async route => {
    if (route.request().method() === 'PUT') await delayedCoverDrop;
    await route.continue();
  });
  try {
    await Promise.all([
      page.waitForRequest(request => request.url() === titleBoardUrl && request.method() === 'PUT'),
      tileCover.dragTo(canvasToggle),
    ]);
    await page.getByRole('link', {name: 'Canvas', exact: true}).click();
    await page.getByText(`${titleCount} items on canvas`, {exact: true}).waitFor();
    finishDelayedCoverDrop();
    await page.getByText(`${titleCount + 1} items on canvas`, {exact: true}).waitFor();
    await drawer.waitFor();
  } finally {
    finishDelayedCoverDrop();
    await page.unroute(titleBoardUrl);
  }
  await page.goBack();
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  const [coverClickLibrary] = await Promise.all([
    libraryResponse(null, {film: ['Synthetic lighting study']}),
    tileCover.click(),
  ]);
  assert.equal((await coverClickLibrary.json()).total, 2);
  check('grid, list and both release dialog covers pin their exact shots by drag and still open the title library by click');
  check('the full Canvas updates when a pending cover drop finishes after navigation');

  const recoveryFirst = personalShots[0];
  const recoverySecond = personalShots[1];
  const {board: recoveryBoard} = await api('/api/studio/boards', {title: 'Shot recovery fixture'});
  await api('/api/studio/boards/pin', {project_ids: [recoveryBoard.id], shot_ids: [recoveryFirst.id]});
  await api('/api/desk/favorite', {id: recoverySecond.id, saved: true});
  await page.goto(origin + '/#library?collection=all&film=Synthetic+rehearsal');
  const cardFor = shot => page.locator(`.shot-card[data-shot="${shot.id}"]`);
  await page.getByRole('button', {name: 'Select', exact: true}).click();
  await cardFor(recoveryFirst).getByRole('checkbox').check();
  await page.getByRole('link', {name: 'Favorites', exact: true}).click();
  await page.getByRole('button', {name: 'Remove Film filter Synthetic rehearsal', exact: true}).click();
  await page.getByRole('button', {name: 'Select', exact: true}).click();
  await cardFor(recoverySecond).getByRole('checkbox').check();
  await page.getByText('Organize selected (1)', {exact: true}).click();
  await page.getByRole('button', {name: 'Move to Trash', exact: true}).click();
  await cardFor(recoverySecond).waitFor({state: 'hidden'});
  assert.equal((await api('/api/shots?' + new URLSearchParams({ids: recoveryFirst.id}))).total, 1);
  const archiveLink = page.getByRole('button', {name: 'Archive & Trash', exact: true});
  await archiveLink.click();
  const archiveHeading = page.getByRole('heading', {name: 'Shot archive and trash', exact: true});
  await archiveHeading.waitFor();
  assert.equal(await archiveHeading.evaluate(heading => heading === document.activeElement), true);
  await page.getByRole('button', {name: 'Trash (1)', exact: true}).click();
  await page.setViewportSize({width: 390, height: 844});
  await page.getByRole('button', {name: `Inspect ${recoverySecond.title}`, exact: true}).click();
  const recoveryDialog = page.locator('#dialog[open]');
  await recoveryDialog.getByRole('button', {name: 'Edit shot metadata', exact: true}).click();
  await recoveryDialog.getByRole('textbox', {name: 'Description', exact: true}).fill('Edited while in Trash.');
  await recoveryDialog.getByRole('button', {name: 'Save metadata', exact: true}).click();
  await recoveryDialog.getByText('Edited while in Trash.', {exact: true}).waitFor();
  assert.equal(await recoveryDialog.getByText('Organize shot', {exact: true}).count(), 0);
  await recoveryDialog.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('button', {name: `Restore ${recoverySecond.title}`, exact: true}).click();
  await page.getByRole('heading', {name: 'No shots in Trash', exact: true}).waitFor();
  await page.getByRole('button', {name: 'Back to Favorites', exact: true}).click();
  await cardFor(recoverySecond).waitFor();
  assert.equal(await archiveLink.evaluate(button => button === document.activeElement), true);
  await page.setViewportSize({width: 1440, height: 1000});

  await page.goto(origin + '/#library?collection=all&film=Synthetic+rehearsal');
  await cardFor(recoveryFirst).locator('[data-inspect]').first().click();
  await recoveryDialog.getByText('Organize shot', {exact: true}).click();
  await recoveryDialog.getByRole('button', {name: 'Archive', exact: true}).click();
  await cardFor(recoveryFirst).waitFor({state: 'hidden'});
  await archiveLink.click();
  await page.getByRole('button', {name: 'Archive (1)', exact: true}).click();
  const retained = await api('/api/studio/boards/' + recoveryBoard.id);
  assert.equal(retained.board.frames[0].shot_id, recoveryFirst.id);
  const originalAfterArchive = await page.request.get(origin + recoveryFirst.image_url);
  assert.deepEqual(await originalAfterArchive.body(), Buffer.from(firstPersonal, 'base64'));
  await page.getByRole('button', {name: `Restore ${recoveryFirst.title}`, exact: true}).click();
  await page.getByRole('heading', {name: 'No archived shots', exact: true}).waitFor();
  await page.getByRole('button', {name: 'Back to shot library', exact: true}).click();
  await cardFor(recoveryFirst).waitFor();
  check('individual shot Archive and Trash restore media and pins, keep metadata editing scoped, and clear selection across routes');

  const evidenceVideo = await (await page.request.get(origin + filmSource)).body();
  const sample = await api('/api/desk/import-clip', {
    title: 'Rendered evidence clip',
    media_type: 'Music video',
    source_timecode: '00:01:04',
    video_base64: evidenceVideo.toString('base64')
  });
  assert.equal(sample.source_timecode, '00:01:04');
  const evidenceClips = (await api('/api/desk/state')).clips;
  const clipPath = evidenceClips[sample.id];
  const clipRange = '#t=0.5,1.5';
  const missingClip = '/clips/ffffffffffffffffffffffffffffffff.mp4';
  const references = path.join(fixture, 'Evidence references');
  fs.mkdirSync(references);
  fs.writeFileSync(path.join(references, 'Evidence index.md'), [
    '# Evidence index', '', `[Open reference still](http://127.0.0.1:7123/media/${ids[0]})`,
    `[Open timed example](http://127.0.0.1:7123${clipPath}${clipRange})`,
    '[Missing reference still](/media/nonexistent-field-guide-fixture)',
    `[Missing reference clip](${missingClip})`,
    `[External clip link](https://example.invalid${clipPath})`,
    '[Unsafe link](<javascript:alert()>)',
    'Early reference row with camera notes and related evidence.\n'.repeat(1350),
    ('A long source note that wraps in the preview. '.repeat(22) + '\n').repeat(16),
    '## Source notes', 'Later reference row with timecodes and lens notes.\n'.repeat(80),
    '[Open source rows](Source%20Rows.csv)', ''
  ].join('\n'));
  fs.writeFileSync(path.join(references, 'Source Rows.csv'), 'row,evidence\r\n' +
    Array.from({length: 9500}, (_, index) => `${index},local source excerpt for verification\r\n`).join(''));
  fs.writeFileSync(path.join(references, 'Oversized Link.md'),
    '[outer](<' + 'x'.repeat(80010) + ` [Inactive nested still](/media/${ids[0]})>)`);
  execFileSync(python, ['-m','director.knowledge','import','--data-dir',workspace,'--source',references], {cwd: root});
  await page.goto(origin + '/#book');
  await page.getByRole('heading', {name: 'Field guide', exact: true}).waitFor();
  const projectsToggle = page.getByRole('button', {name: 'Projects', exact: true});
  if (await projectsToggle.getAttribute('aria-expanded') !== 'true') await projectsToggle.click();
  await projects.getByRole('button', {name: 'New project', exact: true}).click();
  await page.getByLabel('Project title', {exact: true}).fill('Field guide pin fixture');
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  await page.locator('#dialog[open]').waitFor({state: 'hidden'});
  const guideBoard = (await api('/api/studio/boards')).boards.find(board => board.title === 'Field guide pin fixture');
  const guideBoardPath = `/api/studio/boards/${guideBoard.id}`;
  if (await projectsToggle.getAttribute('aria-expanded') === 'true') await projectsToggle.click();
  if (await drawer.isVisible()) await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  await page.getByRole('button', {name: 'Documents & maps', exact: true}).click();
  await page.locator('.knowledge-card').filter({hasText:'Evidence index'}).click();
  const documentText = page.locator('.knowledge-detail .knowledge-content');
  const documentPages = page.getByRole('navigation', {name:'Document preview pages',exact:true});
  await documentPages.getByText('Page 1 of 2', {exact:true}).waitFor();
  assert((await documentText.textContent()).length <= 80000);
  const inspector = page.locator('#dialog[open]');
  const guideStill = documentText.getByRole('link', {name: 'Open reference still', exact: true});
  const guideClip = documentText.getByRole('link', {name: 'Open timed example', exact: true});
  await guideStill.and(page.locator('[draggable="true"]')).waitFor();
  await guideClip.and(page.locator('[draggable="true"]')).waitFor();
  const savedGuideFrames = async (pin, expectedShotIds) => {
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === guideBoardPath &&
        response.request().method() === 'PUT', {timeout: 6000}),
      pin(),
    ]);
    assert(response.ok());
    const {board} = await response.json();
    assert.deepEqual(board.frames.map(frame => frame.shot_id), expectedShotIds);
    await drawer.locator(`.mini-frame[data-edit="${board.frames.at(-1).id}"]`).waitFor();
    return board.frames;
  };
  await savedGuideFrames(() => guideStill.dragTo(canvasToggle), [ids[0]]);
  await savedGuideFrames(() => guideClip.dragTo(drawer.locator('.drawer-drop')), [ids[0], sample.id]);
  assert.equal(await inspector.count(), 0);
  assert.equal(await guideClip.getAttribute('href'), clipPath + clipRange);
  await guideStill.click();
  await inspector.getByRole('button', {name:'Pin to canvas',exact:true}).waitFor();
  await page.locator('#close-dialog').click();
  await guideClip.click();
  const guideDownload = inspector.getByRole('link', {name: 'Download clip', exact: true});
  const guidePreview = inspector.getByRole('button', {name: 'Make playable preview', exact: true});
  await guideDownload.waitFor();
  const waitForGuideClipStart = source => page.waitForFunction(({source, clipRange}) => {
    const player = document.querySelector('#dialog[open] video');
    return player?.currentSrc.startsWith(source) && player.currentSrc.endsWith(clipRange) &&
      !player.seeking && Math.abs(player.currentTime - 0.5) < 0.03;
  }, {source, clipRange});
  await waitForGuideClipStart(origin + clipPath);
  assert.equal(await guideDownload.getAttribute('href'), clipPath);
  const [previewResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/desk/clip-preview' &&
      response.request().method() === 'POST', {timeout: 60000}),
    guidePreview.click(),
  ]);
  assert.equal(previewResponse.status(), 200);
  assert.deepEqual(previewResponse.request().postDataJSON(), {id: sample.id});
  await waitForGuideClipStart('blob:');
  assert.equal(await guideDownload.getAttribute('href'), clipPath);
  const keptGuideFrames = await savedGuideFrames(() =>
    inspector.getByRole('button', {name: 'Pin to canvas', exact: true}).click(), [ids[0], sample.id, sample.id]);
  await inspector.waitFor({state: 'hidden'});
  const savedClips = (await api('/api/desk/state')).clips;
  assert.deepEqual(savedClips, evidenceClips);
  const savedClipPath = savedClips[keptGuideFrames.at(-1).shot_id];
  assert.equal(savedClipPath, clipPath);
  assert.deepEqual(await (await page.request.get(origin + savedClipPath)).body(), evidenceVideo);
  check('stale local Field guide links drag to Canvas and a playable timed preview still pins the full original clip');

  for (const label of ['Unsafe link', 'External clip link']) {
    assert((await documentText.textContent()).includes(`[${label}]`));
    assert.equal(await documentText.getByRole('link', {name: label, exact: true}).count(), 0);
  }
  const unavailableStill = documentText.getByRole('link', {name: 'Missing reference still', exact: true});
  const unavailableClip = documentText.getByRole('link', {name: 'Missing reference clip', exact: true});
  for (const link of [unavailableStill, unavailableClip]) {
    assert.equal(await link.evaluate(element => element.draggable), false);
    await link.dragTo(drawer.locator('.drawer-drop'));
  }
  await unavailableStill.click();
  await page.getByText('Shot not found.', {exact: true}).waitFor();
  assert.equal(await inspector.count(), 0);
  await unavailableClip.click();
  await guideDownload.waitFor();
  assert.equal(await inspector.getByRole('button', {name: 'Pin to canvas', exact: true}).count(), 0);
  assert.equal(await guidePreview.count(), 0);
  await page.locator('#close-dialog').click();
  assert.deepEqual((await api(guideBoardPath)).board.frames, keptGuideFrames);
  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  check('missing Field guide media cannot be pinned and untrusted links remain text');
  await page.getByText('Document outline · 2 sections', {exact:true}).click();
  await page.getByRole('button', {name:'Source notes',exact:true}).click();
  await documentPages.getByText('Page 2 of 2', {exact:true}).waitFor();
  assert(await documentText.evaluate(pre => {
    const heading = pre.querySelector('[data-section-offset]');
    const offset = heading?.getBoundingClientRect().top - pre.getBoundingClientRect().top;
    return offset >= 0 && offset < 2 * parseFloat(getComputedStyle(pre).lineHeight);
  }));
  await page.getByRole('button', {name:'Open source rows',exact:true}).click();
  await page.locator('.knowledge-detail h2').getByText('Source Rows',{exact:true}).waitFor();
  const firstRows = await documentText.textContent();
  assert(firstRows.startsWith('row,evidence'));
  assert(firstRows.length <= 80000);
  await page.getByRole('button', {name:'Next page',exact:true}).click();
  const nextRows = await documentText.textContent();
  assert(nextRows.length <= 80000 && nextRows !== firstRows);
  await page.getByRole('button', {name:'Back to Evidence index',exact:true}).click();
  await documentPages.getByText('Page 2 of 2', {exact:true}).waitFor();
  await page.getByRole('button', {name:'Open source rows',exact:true}).waitFor();
  assert((await documentText.evaluate(pre => pre.scrollTop)) > 0);
  await page.getByRole('button', {name:'Read improved working companion',exact:true}).click();
  await page.getByText('Document outline · 2 sections', {exact:true}).waitFor({state:'hidden'});
  await documentPages.waitFor({state:'hidden'});
  assert.equal(await documentText.getAttribute('aria-label'), 'Improved working companion');
  await page.getByRole('button', {name:'Read complete preserved original',exact:true}).click();
  await page.getByText('Document outline · 2 sections', {exact:true}).waitFor();
  await documentPages.getByText('Page 2 of 2', {exact:true}).waitFor();
  const jumpToDocumentPage = documentPages.getByRole('spinbutton', {name:'Jump to document page',exact:true});
  await jumpToDocumentPage.fill('1');
  await jumpToDocumentPage.press('Enter');
  await page.getByRole('link', {name:'Open timed example',exact:true}).click();
  await inspector.getByRole('link', {name:'Download clip',exact:true}).waitFor();
  await page.locator('#close-dialog').click();
  await page.locator('.knowledge-card').filter({hasText:'Oversized Link'}).click();
  await page.locator('.knowledge-detail').getByRole('heading', {name:'Oversized Link',exact:true}).waitFor();
  await documentPages.getByText('Page 1 of 2', {exact:true}).waitFor();
  await documentPages.getByRole('button', {name:'Next page',exact:true}).click();
  await documentPages.getByText('Page 2 of 2', {exact:true}).waitFor();
  assert.match(await documentText.textContent(), /\[Inactive nested still\]/);
  assert.equal(await page.getByRole('link', {name:'Inactive nested still',exact:true}).count(), 0);
  check('Field guide opens timed clips, pages large Markdown and CSV files, and restores the prior page and scroll');

  await projectsToggle.click();
  await projects.locator(`[data-project="${restoredOriginals.id}"]`).click();
  await projects.locator(`[data-project="${restoredOriginals.id}"].chosen`).waitFor();
  await projectsToggle.click();

  const toneClip = path.join(fixture, 'synthetic-tone.mp4');
  const renderer = execFileSync(python, ['-c', 'from director.studio import ffmpeg_path; print(ffmpeg_path() or "")'], {
    cwd: root, encoding: 'utf8', env: {...process.env, PYTHONIOENCODING: 'utf-8'},
  }).trim();
  assert(renderer, 'Director must have FFmpeg to run the local production check');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=24:duration=1',
    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=1', '-c:v', 'libx264', '-c:a', 'aac', toneClip]);
  const soundShot = await api('/api/desk/import-clip', {
    title: 'Synthetic sound reference', video_base64: fs.readFileSync(toneClip).toString('base64'),
    source_url: 'https://shotdeck.com/shots?search=Sound+reference&shotId=FIXCLIP8',
  });
  const {board: soundBoard} = await api('/api/studio/boards', {title: 'Audio export check'});
  soundBoard.frames.push({id: 'audio-frame', shot_id: soundShot.id, duration: 1});
  await api(`/api/studio/boards/${soundBoard.id}`, {board: soundBoard, expected_revision: soundBoard.revision}, 'PUT');
  const {board: otherPlanBoard} = await api('/api/studio/boards', {title: 'Separate plan scope check'});
  await page.setViewportSize({width: 1440, height: 1000});
  await page.goto(origin + '/#film');
  await page.reload();
  const soundProject = page.locator(`[data-project="${soundBoard.id}"]`);
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  if (!(await soundProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await soundProject.click();
  await page.locator(`[data-project="${soundBoard.id}"].chosen`).waitFor();

  const planBoardPath = `/api/studio/boards/${soundBoard.id}`;
  const planStatusRoute = '**/api/studio/production/status?*';
  const planStartRoute = `**${planBoardPath}/host-run`;
  const planJobRoute = '**/api/studio/jobs/fixture-production-plan*?*';
  const planText = 'Hold the moving chart on the cue for one second.';
  const reviewedPlanText = 'Use the first second of the saved chart on the cue.';
  const planJob = {id: 'fixture-production-plan', kind: 'subscription-host', board_id: soundBoard.id, status: 'queued'};
  const planRequests = [];
  const planChecks = [];
  let planOutsideRecentJobs = false;
  const earlierPlan = {...planJob, id: `${planJob.id}-earlier`, status: 'running'};
  const laterPlan = {...planJob, id: `${planJob.id}-later`, status: 'running'};
  const earlierPlanText = 'The earlier request finished last. Hold on the white chart.';
  const laterPlanText = 'The later request finished first. Cut on the chart cue.';
  const planError = 'The subscription request failed.';
  const failures = Array.from({length: 20}, (_, i) => ({
    id: 'fixture-failed-plan-' + i, kind: 'subscription-host', board_id: soundBoard.id,
    status: 'failed', error: planError,
  }));
  let concurrentPlans;
  let deferPlanPoll;
  await page.route(planStartRoute, route => {
    planRequests.push(route.request().postDataJSON());
    return route.fulfill({json: {job: planJob}});
  });
  await page.route(planJobRoute, async route => {
    const url = new URL(route.request().url());
    const boardId = url.searchParams.get('board_id');
    const id = url.pathname.split('/').at(-1);
    if (id !== planJob.id) {
      assert.equal(boardId, soundBoard.id);
      assert.equal(url.searchParams.get('include_plan_status'), '1');
      const reply = {job: id === earlierPlan.id ? earlierPlan : laterPlan, plan_status: concurrentPlans};
      if (deferPlanPoll) await deferPlanPoll();
      return route.fulfill({json: reply});
    }
    planChecks.push(boardId);
    if (planChecks.length === 1) return route.fulfill({status: 503, json: {error: 'Temporary read failure'}});
    return route.fulfill({json: {job: planJob}});
  });
  await page.route(planStatusRoute, async route => {
    const response = await route.fetch();
    const result = await response.json();
    const params = new URL(route.request().url()).searchParams;
    if (params.get('board_id') === soundBoard.id && params.get('job_kind') === 'subscription-host') {
      result.hosts = {codex: true};
      if (planOutsideRecentJobs) {
        result.jobs = failures;
        Object.assign(result, concurrentPlans ?? {latest_completed_plan: planJob, latest_plan_attempt: failures.at(-1)});
      } else if (planRequests.length) {
        result.jobs.push(planJob);
        result.latest_completed_plan = planJob.status === 'completed' ? planJob : null;
        result.active_plan = planJob.status === 'completed' ? null : planJob;
        result.latest_plan_attempt = planJob;
      }
    }
    return route.fulfill({response, json: result});
  });
  const planButton = page.getByRole('button', {name: 'Plan with my subscription', exact: true});
  const usePlan = page.getByRole('button', {name: 'Use plan in production', exact: true});
  try {
    await page.reload();
    const beforePlan = (await api(planBoardPath)).board;
    await planButton.click();
    await page.getByRole('status').getByText('Confirm sending this board to your subscription host first.', {exact: true}).waitFor();
    assert.equal(planRequests.length, 0);
    await page.getByLabel('Send this board and notes to my selected host', {exact: true}).check();
    await planButton.click();
    await page.getByText('Your subscription host is preparing a text plan…', {exact: true}).waitFor();
    const retryPlan = page.getByRole('button', {name: 'Check plan status again', exact: true});
    await retryPlan.waitFor();
    assert(await planButton.isDisabled());
    await retryPlan.click();
    await page.getByText('Your subscription host is preparing a text plan…', {exact: true}).waitFor();
    assert.deepEqual(planChecks, [soundBoard.id, soundBoard.id]);
    await page.locator('a[href="#canvas"]').click();
    await page.waitForURL('**/#canvas');
    Object.assign(planJob, {status: 'completed', result: {text: planText, url: '/exports/fixture-production-plan.txt'}});
    const otherProject = page.locator(`[data-project="${otherPlanBoard.id}"]`);
    if (!(await otherProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
    await otherProject.click();
    await page.locator(`[data-project="${otherPlanBoard.id}"].chosen`).waitFor();
    await page.locator('a[href="#film"]').click();
    await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
    assert.equal(await usePlan.count(), 0);
    await soundProject.click();
    await page.locator(`[data-project="${soundBoard.id}"].chosen`).waitFor();
    await usePlan.waitFor();
    assert.equal(await page.getByRole('link', {name: 'Download plan', exact: true}).getAttribute('href'), planJob.result.url);
    const beforeReview = (await api(planBoardPath)).board;
    assert.deepEqual(beforeReview, beforePlan);
    await usePlan.click();
    await replyEditor.waitFor();
    assert.equal(await preview.inputValue(), planText);
    const planTarget = destination.locator('option').filter({hasText: 'Motion prompt'});
    await destination.selectOption(await planTarget.getAttribute('value'));
    await preview.fill(reviewedPlanText);
    assert.deepEqual((await api(planBoardPath)).board, beforeReview);
    await saveReply.click();
    await replyEditor.waitFor({state: 'hidden'});
    await usePlan.waitFor();
    const afterReview = (await api(planBoardPath)).board;
    assert.equal(afterReview.frames[0].prompt, reviewedPlanText);
    assert.equal(afterReview.notes, beforeReview.notes);
    const {prompt: planHandoff} = await api(planBoardPath + '/handoff', {});
    assert.equal(JSON.parse(planHandoff.slice(planHandoff.indexOf('\n\n{') + 2)).shots[0].prompt, reviewedPlanText);
    assert.equal(planRequests.length, 1);
    planOutsideRecentJobs = true;
    await page.reload();
    await page.getByText(planError, {exact: true}).waitFor();
    await usePlan.waitFor();
    assert.equal(await page.getByRole('link', {name: 'Download plan', exact: true}).getAttribute('href'), planJob.result.url);
    assert.equal(planRequests.length, 1, 'Restoring a completed plan must never call the host');

    const pending = page.getByText('Your subscription host is preparing a text plan…', {exact: true});
    concurrentPlans = {latest_completed_plan: planJob, active_plan: earlierPlan, latest_plan_attempt: failures.at(-1)};
    await page.reload();
    await pending.waitFor();
    await page.getByText(planError, {exact: true}).waitFor();
    assert(await planButton.isDisabled());
    assert(await usePlan.isVisible());

    const newerPoll = page.waitForRequest(request => new URL(request.url()).pathname.endsWith(`/jobs/${laterPlan.id}`));
    concurrentPlans = {...concurrentPlans, active_plan: laterPlan, latest_plan_attempt: laterPlan};
    await newerPoll;
    const lastResult = {...earlierPlan, status: 'completed', result: {text: earlierPlanText}};
    const firstResult = {...laterPlan, status: 'completed', result: {text: laterPlanText}};
    concurrentPlans = {latest_completed_plan: firstResult, active_plan: earlierPlan, latest_plan_attempt: firstResult};
    await page.getByText(laterPlanText, {exact: true}).waitFor();
    await pending.waitFor();
    assert(await planButton.isDisabled());
    concurrentPlans = {latest_completed_plan: lastResult, active_plan: null, latest_plan_attempt: firstResult};
    await page.getByText(earlierPlanText, {exact: true}).waitFor();
    assert(await planButton.isEnabled());

    let releasePoll;
    const pollHeld = new Promise(resolve => {
      deferPlanPoll = () => new Promise(release => { releasePoll = release; resolve(); });
    });
    concurrentPlans = {latest_completed_plan: lastResult, active_plan: earlierPlan, latest_plan_attempt: firstResult};
    try {
      await page.reload();
      await pending.waitFor();
      await pollHeld;
      if (!(await otherProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
      await otherProject.click();
      await page.locator(`[data-project="${otherPlanBoard.id}"].chosen`).waitFor();
      const staleResponse = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(`/jobs/${earlierPlan.id}`));
      releasePoll();
      await staleResponse;
      assert.equal(await usePlan.count(), 0);
      assert.equal(await pending.count(), 0);
    } finally {
      releasePoll?.();
      deferPlanPoll = null;
    }
    concurrentPlans = {latest_completed_plan: lastResult, active_plan: null, latest_plan_attempt: firstResult};
    if (!(await soundProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
    await soundProject.click();
    await page.getByText(earlierPlanText, {exact: true}).waitFor();
    assert.equal(planRequests.length, 1, 'Polling concurrent plans must never start a host run');
  } finally {
    await page.unroute(planStartRoute);
    await page.unroute(planJobRoute);
    await page.unroute(planStatusRoute);
  }

  await includeClipAudio.check();
  await localRender.click();
  await page.getByText(/Clip audio included/).waitFor({timeout: 60000});
  const exportedManifest = await page.getByRole('link', {name: 'Render manifest'}).getAttribute('href');
  const audioManifest = await (await page.request.get(origin + exportedManifest)).json();
  assert.equal(audioManifest.audio, 'source-clips');
  assert.equal(audioManifest.clips_with_audio, 1);
  assert.equal(audioManifest.board.id, soundBoard.id);
  assert.equal(audioManifest.board.frames[0].prompt, reviewedPlanText);
  assert(await usePlan.isVisible());
  check('Production restores its completed subscription plan after navigation and carries the reviewed text into the handoff and local film manifest');
  check('Production keeps the last successful plan visible when the recent attempts all failed');
  check('Production follows concurrent plan transitions, restores the last completion and ignores another project’s stale poll');
  check('an imported clip with sound renders from Production and records its source audio in the manifest');

  const soundtrackPath = path.join(fixture, 'synthetic-soundtrack.wav');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
    'sine=frequency=660:sample_rate=48000:duration=0.75', '-c:a', 'pcm_s16le', soundtrackPath]);
  const localPicture = page.locator('.production-section').filter({
    has: page.getByRole('heading', {name: 'Local motion picture', exact: true}),
  });
  await localPicture.getByText('Add a soundtrack', {exact: true}).click();
  const soundtrackFile = localPicture.getByLabel('Soundtrack file', {exact: true});
  await soundtrackFile.setInputFiles(soundtrackPath);
  await localPicture.getByRole('button', {name: 'Remove soundtrack', exact: true}).click();
  assert.equal(await soundtrackFile.inputValue(), '');
  await soundtrackFile.setInputFiles(soundtrackPath);
  await localPicture.getByRole('slider', {name: 'Soundtrack level', exact: true}).fill('35');
  const [soundtrackRequest] = await Promise.all([
    page.waitForRequest(request => request.method() === 'POST' &&
      new URL(request.url()).pathname === `/api/studio/boards/${soundBoard.id}/render`),
    localRender.click(),
  ]);
  const soundtrackInput = soundtrackRequest.postDataJSON();
  assert.equal(soundtrackInput.include_clip_audio, true);
  assert.equal(soundtrackInput.soundtrack_name, path.basename(soundtrackPath));
  assert.equal(soundtrackInput.soundtrack_volume, 0.35);
  assert.equal(soundtrackInput.soundtrack_base64, fs.readFileSync(soundtrackPath).toString('base64'));
  await page.getByText(/Soundtrack and clip audio included/).waitFor({timeout: 60000});
  const mixedManifestPath = await page.getByRole('link', {name: 'Render manifest', exact: true}).getAttribute('href');
  assert.notEqual(mixedManifestPath, exportedManifest);
  const mixedManifestResponse = await page.request.get(origin + mixedManifestPath);
  assert(mixedManifestResponse.ok());
  const mixedManifest = await mixedManifestResponse.json();
  assert.equal(mixedManifest.board.id, soundBoard.id);
  assert.equal(mixedManifest.audio, 'mixed');
  assert.equal(mixedManifest.clips_with_audio, 1);
  assert.deepEqual(mixedManifest.soundtrack, {name: path.basename(soundtrackPath), volume: 0.35});
  const mixedPlayer = page.locator('.production-video');
  assert(await mixedPlayer.evaluate(async video => {
    video.muted = true;
    await video.play();
    return video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA;
  }));
  await mixedPlayer.evaluate(video => video.pause());
  const [soundtrackDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', {name: 'Download MP4', exact: true}).click(),
  ]);
  const downloadedFilm = await fs.promises.readFile(await soundtrackDownload.path());
  const mixedFilmPath = await mixedPlayer.getAttribute('src');
  const playedFilm = await page.request.get(origin + mixedFilmPath);
  assert(playedFilm.ok());
  assert.deepEqual(downloadedFilm, await playedFilm.body());
  check('a local WAV can be removed and reattached, mixed with source audio, played, and downloaded from Production');

  const craftFilm = 'Synthetic craft exclusion study';
  const craftRows = [
    {title: 'Mug on a shelf', shot_size: 'Close-up', time_of_day: 'Night', movement: 'Static', colors: ['Amber']},
    {title: 'Key on a hook', shot_size: 'Close-up', time_of_day: 'Night', movement: 'Handheld', colors: ['Amber']},
    {title: 'Book on a desk', shot_size: 'Close-up', time_of_day: 'Night', movement: 'Static', colors: ['Blue']},
    {title: 'Coat on a chair', shot_size: 'Close-up', time_of_day: 'Day', movement: 'Static', colors: ['Amber']},
    {title: 'Hat in a hallway', shot_size: 'Wide shot', time_of_day: 'Night', movement: 'Static', colors: ['Amber']},
  ];
  const craftImages = await page.evaluate(count => Array.from({length: count}, (_, index) => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 32;
    const drawing = canvas.getContext('2d');
    drawing.fillStyle = '#132534';
    drawing.fillRect(0, 0, 32, 32);
    drawing.fillStyle = '#f1b970';
    drawing.fillRect(4, 4, 5 + 3 * index, 16);
    return canvas.toDataURL('image/png').split(',')[1];
  }), craftRows.length);
  const craftShots = [];
  for (const [index, row] of craftRows.entries()) {
    craftShots.push(await api('/api/shots', {...row, film: craftFilm, image_base64: craftImages[index]}));
  }
  const [lockedAmber, handheldAmber, lockedBlue] = craftShots;
  const craftRoute = origin + '/#library?' + new URLSearchParams({collection: 'all', film: craftFilm});
  const craftFilter = {film: craftFilm};
  await page.setViewportSize({width: 1440, height: 1000});
  await Promise.all([libraryResponse(null, craftFilter), page.goto(craftRoute)]);
  async function expectCraftResults(shots) {
    const ids = shots.map(shot => shot.id).sort();
    await page.waitForFunction(expected => {
      const actual = [...document.querySelectorAll('#shot-results .shot-card')].map(card => card.dataset.shot).sort();
      return actual.length === expected.length && expected.every((id, index) => actual[index] === id);
    }, ids);
  }
  async function searchCraft(query, shots) {
    const [response] = await Promise.all([libraryResponse(null, {...craftFilter, q: query}), shotSearch.fill(query)]);
    const result = await response.json();
    assert.deepEqual(result.shots.map(shot => shot.id).sort(), shots.map(shot => shot.id).sort(), query);
    await expectCraftResults(shots);
  }
  await expectCraftResults(craftShots);
  const exclusionNote = page.getByText('Excluding handheld camera', {exact: true});
  await searchCraft('close-up at night', [lockedAmber, handheldAmber, lockedBlue]);
  assert.equal(await exclusionNote.count(), 0);
  await searchCraft('close-up at night, not handheld camera', [lockedAmber, lockedBlue]);
  await exclusionNote.waitFor();
  const craftQuery = 'close-up at night without handheld camera';
  await searchCraft(craftQuery, [lockedAmber, lockedBlue]);
  await page.getByRole('button', {name: 'Filters', exact: true}).click();
  const amberCraft = {...craftFilter, q: craftQuery, color: ['Amber']};
  await Promise.all([
    libraryResponse(null, amberCraft),
    page.getByRole('combobox', {name: 'Color', exact: true}).selectOption('Amber'),
  ]);
  await expectCraftResults([lockedAmber]);
  await Promise.all([libraryResponse(null, {...craftFilter, q: craftQuery, color: null}), page.goBack()]);
  await expectCraftResults([lockedAmber, lockedBlue]);
  await Promise.all([libraryResponse(null, amberCraft), page.goForward()]);
  await chip('Color', 'Amber').waitFor();
  await exclusionNote.waitFor();
  assert.equal(await shotSearch.inputValue(), craftQuery);
  await expectCraftResults([lockedAmber]);
  await cardFor(lockedAmber).locator('.still [data-inspect]').click();
  await inspector.getByRole('heading', {name: lockedAmber.title, exact: true}).waitFor();
  await page.locator('#close-dialog').click();
  check('natural-language search excludes handheld close-ups, combines with Color, and restores its results through browser history');

  await page.goto(origin + '/#feeds');
  await page.setViewportSize({width: 390, height: 844});
  const processInbox = page.getByRole('button', {name: 'Process inbox', exact: true});
  await processInbox.waitFor();
  const processUrl = origin + '/api/shotdeck/inbox/process';
  const unauthorizedProcess = await page.request.post(processUrl, {data: {}});
  assert.equal(unauthorizedProcess.status(), 403);
  const beforeManualInbox = (await api('/api/sources')).shotdeck_inbox;
  const watchedMotion = path.join(inbox, 'Watched motion.mp4');
  fs.copyFileSync(toneClip, watchedMotion);
  fs.writeFileSync(`${watchedMotion}.metadata.json`, JSON.stringify({
    original_sha256: createHash('sha256').update(fs.readFileSync(toneClip)).digest('hex'),
    source_url: 'https://shotdeck.com/shots?shotId=FIXCLIP8',
  }));
  for (let index = 0; index < 3; index++) {
    fs.copyFileSync(path.join(inbox, path.basename(arrival)), path.join(inbox, `Manual deck ${index}.zip`));
  }
  const [processResponse] = await Promise.all([
    page.waitForResponse(response => response.url() === processUrl),
    processInbox.press('Enter'),
  ]);
  assert(processResponse.ok());
  const manualResult = await processResponse.json();
  assert.equal(manualResult.status, 'complete');
  assert.deepEqual(manualResult.sources, []);
  assert.equal(manualResult.shotdeck_inbox.queued, 0);
  assert.equal(manualResult.shotdeck_inbox.imported_decks, beforeManualInbox.imported_decks + 3);
  await page.getByText('1 clip processed', {exact: true}).waitFor();
  await page.getByRole('link', {name: 'View stills with matching clips', exact: true}).waitFor();
  assert((await api('/api/desk/state')).clips[soundShot.id]);
  assert.equal(await processInbox.evaluate(button => document.activeElement === button), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await processInbox.press('Enter');
  await page.getByText('No new inbox exports.', {exact: true}).waitFor();
  await page.setViewportSize({width: 1440, height: 1000});
  check('one local inbox action on mobile handles a batch of decks and hash-bound motion and repeats without changes');

  await page.goto(origin + '/#library?collection=all&q=Synthetic+sound+reference');
  const motionAvailability = page.getByRole('combobox', {name: 'Motion availability', exact: true});
  await cardFor(soundShot).waitFor();
  await Promise.all([
    libraryResponse(null, {motion: 'clip', q: 'Synthetic sound reference'}),
    motionAvailability.selectOption({label: 'Local clips'}),
  ]);
  await page.getByRole('button', {name: 'Remove Motion availability filter Local clips', exact: true}).waitFor();
  assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('collection'), 'all');
  await page.reload();
  const directPreview = cardFor(soundShot).getByRole('button', {name: 'Preview clip', exact: true});
  await directPreview.waitFor();
  assert.equal(await motionAvailability.inputValue(), 'clip');
  assert.equal(await shotSearch.inputValue(), 'Synthetic sound reference');
  assert.equal(await page.locator('.shot-card').count(), 1);
  await directPreview.click();
  assert(await cardFor(soundShot).locator('.tile-video').evaluate(video => {
    video.loop = true;
    return video.play().then(() => video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA);
  }));
  await cardFor(soundShot).locator('.tile-video').evaluate(video => video.pause());
  check('Local clips composes with text search, survives a reload and plays real MP4 bytes');

  await cardFor(soundShot).locator('.shot-title[data-inspect]').click();
  await inspector.locator('[data-frame-toggle]').click();
  const capture = inspector.locator('[data-frame-form]');
  const moment = capture.locator('[data-frame-seek]').nth(1);
  await moment.click();
  const selectedMs = Number(await moment.getAttribute('data-frame-seek'));
  assert.equal(Number(await capture.locator('[name=time_ms]').inputValue()), selectedMs);
  await capture.locator('[name=shot_size]').fill('Extreme close-up');
  await capture.locator('[name=title]').fill('Interval test chart');
  const savedFrameReply = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/shots/' + soundShot.id + '/frame');
  await capture.locator('[data-frame-submit]').click();
  const captured = await (await savedFrameReply).json();
  assert.equal(captured.created, true, captured.error);
  assert.equal(captured.shot.source_clip_id, soundShot.id);
  assert.equal(captured.shot.source_clip_time_ms, selectedMs);
  assert.equal(captured.shot.shot_size, 'Extreme close-up');
  assert.equal(captured.shot.private_shotdeck_reference, true);
  assert.equal(captured.shot.provenance_kind, 'clip_frame');
  await capture.locator('[data-frame-open]').click();
  await inspector.getByRole('heading', {name: /Interval test chart/}).first().waitFor();
  assert.equal(await inspector.locator('[data-frame-toggle]').count(), 0);
  await page.locator('#close-dialog').click();
  await inspector.waitFor({state:'hidden'});
  check('a filmstrip preview saves and opens a typed private still with its original clip and playhead position');

  await Promise.all([
    libraryResponse('shotdeck', {motion: 'clip', q: null}),
    page.getByRole('button', {name: 'ShotDeck', exact: true}).click(),
  ]);
  await page.getByText('Choose All references to find local clips across collections, or clear this filter to see ShotDeck stills.', {exact: true}).waitFor();
  assert.equal(await motionAvailability.inputValue(), 'clip');
  await Promise.all([
    libraryResponse(null, {motion: 'clip', q: null}),
    page.getByRole('button', {name: 'All references', exact: true}).click(),
  ]);
  await cardFor(soundShot).waitFor();
  assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('motion'), 'clip');
  check('the ShotDeck empty state directs users to local clips and preserves motion availability across collections');

  const linkedStill = await api('/api/shots', {
    title: 'Synthetic still with matching clip', image_base64: firstPersonal,
    original_sha256: createHash('sha256').update(Buffer.from(firstPersonal, 'base64')).digest('hex'),
    source_url: 'https://shotdeck.com/shots?shotId=FIXCLIP8', provenance_kind: 'shotdeck_reference',
  });
  const lateStill = await api('/api/shots', {
    title: 'Synthetic still awaiting motion', image_base64: secondPersonal,
    original_sha256: createHash('sha256').update(Buffer.from(secondPersonal, 'base64')).digest('hex'),
    source_url: 'https://shotdeck.com/shots?shotId=LATECLIP7', provenance_kind: 'shotdeck_reference',
  });
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(origin + '/#library?collection=shotdeck');
  await Promise.all([
    libraryResponse('shotdeck', {motion: 'matched'}),
    motionAvailability.selectOption({label: 'Stills with matching clips'}),
  ]);
  await page.getByRole('button', {name: 'Remove Motion availability filter Stills with matching clips', exact: true}).waitFor();
  await cardFor(linkedStill).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 1);
  const matchedUrl = page.url();
  const shotDeckMotionStatus = '/api/library-size?collection=shotdeck&motion=matched';
  const beforeMotion = await api(shotDeckMotionStatus);
  const {board: beforeMotionBoard} = await api(`/api/studio/boards/${soundBoard.id}`);
  const lateClip = path.join(fixture, 'synthetic-late-tone.mp4');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-i', toneClip, '-c', 'copy',
    '-metadata', 'title=Late motion fixture', lateClip]);
  await api('/api/desk/import-clip', {
    title: 'Synthetic late motion reference', video_base64: fs.readFileSync(lateClip).toString('base64'),
    source_url: 'https://shotdeck.com/shots?shotId=LATECLIP7',
  });
  const afterMotion = await api(shotDeckMotionStatus);
  assert.equal(afterMotion.count, beforeMotion.count);
  assert.notEqual(afterMotion.motion_revision, beforeMotion.motion_revision);
  await page.clock.fastForward(6000);
  await cardFor(lateStill).waitFor();
  assert.equal(await page.locator('.shot-card').count(), 2);
  assert.equal(page.url(), matchedUrl);
  assert.equal(await page.locator('[data-reference-scope="shotdeck"]').getAttribute('aria-pressed'), 'true');
  assert.deepEqual((await api(`/api/studio/boards/${soundBoard.id}`)).board, beforeMotionBoard);
  check('matching motion arrives in the selected collection at the same URL and leaves the Canvas board intact');

  await cardFor(linkedStill).locator('.still [data-inspect]').click();
  const showMotion = inspector.getByRole('button', {name: 'Show clip', exact: true});
  await showMotion.waitFor();
  assert.equal(await inspector.locator('.inspection-media img').getAttribute('src'), linkedStill.image_url);
  await showMotion.click();
  const video = inspector.locator('.inspection-media video');
  await video.waitFor();
  assert.equal(await video.getAttribute('src'), (await api('/api/desk/state')).clips[soundShot.id]);
  await inspector.getByRole('button', {name: 'Show still', exact: true}).click();
  await inspector.locator('.inspection-media img').waitFor();
  await showMotion.click();
  const playing = await video.elementHandle();
  await playing.evaluate(element => { element.loop = true; element.muted = true; return element.play(); });
  assert.equal(await playing.evaluate(element => element.paused), false);
  await page.keyboard.press('Escape');
  await inspector.waitFor({state: 'hidden'});
  await page.waitForFunction(element => element.paused, playing);
  await cardFor(linkedStill).locator('.still [data-inspect]').click();
  await inspector.getByRole('button', {name: 'Open clip details', exact: true}).click();
  await inspector.getByRole('heading', {name: 'Export clip', exact: true}).waitFor();
  await page.locator('#close-dialog').click();
  check('an exact ShotDeck still opens its local matching clip and returns to the original JPEG on mobile');

  await page.setViewportSize({width: 1440, height: 1000});
  const activeProject = `/api/studio/boards/${soundBoard.id}`;
  const pinFromShotView = async (source, target, shot) => {
    await source.waitFor();
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === activeProject &&
        response.request().method() === 'PUT', {timeout: 6000}),
      source.dragTo(target),
    ]);
    assert(response.ok(), `Saving the pin for ${shot.title} succeeds`);
    const {board} = await response.json();
    const frame = board.frames.at(-1);
    assert.equal(frame.shot_id, shot.id);
    await drawer.locator(`.mini-frame[data-edit="${frame.id}"]`).waitFor();
    return frame;
  };

  const additionalVersionPath = path.join(fixture, 'synthetic-matching-version.mp4');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-i', toneClip, '-c', 'copy',
    '-metadata', 'title=Second exact clip fixture', additionalVersionPath]);
  const additionalVersion = await api('/api/desk/import-clip', {
    title: 'Synthetic second matching clip', video_base64: fs.readFileSync(additionalVersionPath).toString('base64'),
    source_url: 'https://shotdeck.com/shots?shotId=FIXCLIP8',
  });
  await cardFor(linkedStill).locator('.still [data-inspect]').click();
  const matchingCanvas = inspector.getByRole('button', {name: 'Canvas', exact: true});
  if ((await matchingCanvas.getAttribute('aria-expanded')) === 'true') await matchingCanvas.click();
  const versionChoice = inspector.getByRole('combobox', {name: 'Choose a clip', exact: true});
  await versionChoice.selectOption({label: soundShot.title});
  await showMotion.click();
  await versionChoice.selectOption({label: additionalVersion.title});
  assert.equal(await video.getAttribute('src'), (await api('/api/desk/state')).clips[additionalVersion.id]);
  await pinFromShotView(inspector.getByRole('button', {name: 'Pin clip to canvas', exact: true}), matchingCanvas, additionalVersion);
  await inspector.getByRole('heading', {name: linkedStill.title, exact: true}).waitFor();
  await versionChoice.selectOption({label: soundShot.title});
  await inspector.getByRole('button', {name: 'Open clip details', exact: true}).click();
  await inspector.getByRole('heading', {name: 'Export clip', exact: true}).waitFor();
  await pinFromShotView(inspector.getByRole('button', {name: 'Pin to canvas', exact: true}),
    inspector.locator('#right-panel .drawer-drop'), soundShot);
  await page.locator('#close-dialog').click();
  check('the matching clip picker and the clip inspector drag their own MP4s into Canvas while video playback stays available');

  const previewRoute = '**/api/desk/clip-preview';
  const makePreview = inspector.getByRole('button', {name: 'Make playable preview', exact: true});
  const originalDownload = inspector.getByRole('link', {name: 'Download original clip', exact: true});
  const clipUrls = (await api('/api/desk/state')).clips;
  const soundClipUrl = origin + clipUrls[soundShot.id];
  const {token: previewToken} = await (await page.request.get(origin + '/api/session')).json();
  const previewRequests = [];
  const conversionError = 'Fixture could not make a playable preview.';
  const previewBytes = fs.readFileSync(toneClip);
  await page.route(previewRoute, route => {
    const request = route.request();
    previewRequests.push({method: request.method(), body: request.postDataJSON(),
      authenticated: request.headers()['x-director-token'] === previewToken});
    return previewRequests.length === 1
      ? route.fulfill({status: 422, json: {error: conversionError}})
      : route.fulfill({contentType: 'video/mp4', body: previewBytes});
  });
  async function waitForInspectorVideo(source) {
    await page.waitForFunction(source => {
      const player = document.querySelector('#dialog[open] .inspection-media video');
      return player?.currentSrc.startsWith(source) && player.readyState >= HTMLMediaElement.HAVE_METADATA;
    }, source);
  }
  async function playInspectorVideo(source) {
    await waitForInspectorVideo(source);
    return video.evaluate(async player => {
      player.loop = true;
      player.muted = true;
      await player.play();
      return player.currentSrc;
    });
  }
  async function checkPreviewAccess(url, expected) {
    // The document allows blob video playback but blocks blob fetch requests.
    // Probe a fresh media element before AND after releasing the player.
    const readable = await page.evaluate(url => new Promise(resolve => {
      const probe = document.createElement('video');
      probe.preload = 'metadata';
      probe.onloadedmetadata = () => resolve(true);
      probe.onerror = () => resolve(false);
      probe.src = url;
    }), url);
    assert.equal(readable, expected, expected ? 'Preview must load before cleanup' : 'Preview URL must be released');
  }
  try {
    await page.goto(origin + '/#library?collection=all&motion=clip&q=Synthetic+sound+reference');
    await cardFor(soundShot).locator('.still [data-inspect]').click();
    await playInspectorVideo(soundClipUrl);
    assert.equal(previewRequests.length, 0, 'A supported library clip plays without converting');
    await makePreview.click();
    await inspector.getByRole('status').filter({hasText: conversionError}).waitFor();
    assert.equal(await originalDownload.getAttribute('href'), clipUrls[soundShot.id]);
    await makePreview.click();
    const ordinaryPreview = await playInspectorVideo('blob:');
    await checkPreviewAccess(ordinaryPreview, true);
    assert.equal(await originalDownload.getAttribute('href'), clipUrls[soundShot.id]);
    await page.keyboard.press('Escape');
    await inspector.waitFor({state: 'hidden'});
    await checkPreviewAccess(ordinaryPreview, false);
    check('a library clip plays natively, retries an explicit preview conversion, and releases its playable preview on close');

    await page.route(soundClipUrl, route => route.fulfill({contentType: 'video/mp4', body: 'Invalid fixture MP4'}));
    await page.goto(matchedUrl);
    await cardFor(linkedStill).locator('.still [data-inspect]').click();
    await versionChoice.selectOption({label: soundShot.title});
    await showMotion.click();
    await makePreview.waitFor();
    assert.equal(previewRequests.length, 2, 'A matched clip decode error waits for an explicit preview request');
    await makePreview.click();
    const matchedPreview = await playInspectorVideo('blob:');
    await checkPreviewAccess(matchedPreview, true);
    await versionChoice.selectOption({label: additionalVersion.title});
    await waitForInspectorVideo(origin + clipUrls[additionalVersion.id]);
    await checkPreviewAccess(matchedPreview, false);
    assert.equal(await makePreview.isVisible(), false);
    // Simulate a browser which accepted the sound stream but dropped video.
    const audioOnly = path.join(fixture, 'audio-stream-only.mp4');
    execFileSync(renderer, ['-v', 'error', '-nostdin', '-i', toneClip, '-map', '0:a', '-c', 'copy', audioOnly]);
    await page.unroute(soundClipUrl);
    await page.route(soundClipUrl, route => route.fulfill({contentType: 'video/mp4', body: fs.readFileSync(audioOnly)}));
    await versionChoice.selectOption({label: soundShot.title});
    await makePreview.waitFor();
    assert.equal(await video.evaluate(v => v.videoWidth), 0);
    await page.locator('#close-dialog').click();
    assert.deepEqual(previewRequests, Array.from({length: 3}, () => ({
      method: 'POST', body: {id: soundShot.id}, authenticated: true,
    })));
    check('a matched still recovers from an unplayable clip on request and releases the preview when switching clips');
  } finally {
    await page.unroute(soundClipUrl);
    await page.unroute(previewRoute);
  }

  await page.goto(craftRoute);
  await cardFor(lockedAmber).locator('.still [data-inspect]').click();
  const shotView = page.getByRole('dialog', {name: lockedAmber.title, exact: true});
  const shotCanvas = shotView.getByRole('button', {name: 'Canvas', exact: true});
  if ((await shotCanvas.getAttribute('aria-expanded')) === 'true') await shotCanvas.click();
  await shotView.getByRole('button', {name: 'More from this title', exact: true}).click();
  const titleMatch = shotView.getByRole('button', {name: `Inspect ${handheldAmber.title}`, exact: true});
  await pinFromShotView(titleMatch, shotCanvas, handheldAmber);
  const inspectionDrawer = shotView.locator('#right-panel');
  await inspectionDrawer.waitFor();
  await shotView.getByRole('button', {name: 'Find related shots', exact: true}).click();
  const relatedMatch = shotView.getByRole('button', {name: `Inspect ${lockedBlue.title}`, exact: true});
  const relatedPin = await pinFromShotView(relatedMatch.locator('img'), inspectionDrawer.locator('.drawer-drop'), lockedBlue);
  await shotView.getByRole('heading', {name: lockedAmber.title, exact: true}).waitFor();
  check('same-title and related shot cards drag to the collapsed Canvas control and open drawer without replacing the inspected shot');

  await shotView.getByRole('button', {name: 'Find visually similar stills', exact: true}).click();
  const visualMatch = matching.getByRole('button', {name: /Coat on a chair/});
  await pinFromShotView(visualMatch.locator('img'), matching.locator('#right-panel .drawer-drop'), craftShots[3]);
  await matching.getByRole('button', {name: 'Close', exact: true}).click();
  await page.locator('body > #right-panel:not([hidden])').waitFor();
  check('dragging a Visual matches thumbnail pins that shot without opening its inspector');

  await page.locator('#float-chat').click();
  const floatingChat = page.getByRole('complementary', {name: 'Floating AI chat'});
  const floatingDraft = floatingChat.getByRole('textbox', {name: 'Message', exact: true});
  await floatingDraft.fill('Review these references');
  for (const width of [1440, 1024]) {
    await page.setViewportSize({width, height: 1000});
    const chatBox = await floatingChat.boundingBox();
    const drawerBox = await drawer.boundingBox();
    assert(chatBox && drawerBox, `Both panels are visible at ${width}px`);
    assert(chatBox.x >= 0 && chatBox.y >= 0 && chatBox.y + chatBox.height <= 1000 &&
      chatBox.x + chatBox.width <= drawerBox.x, `Floating chat is fully in view beside Canvas at ${width}px`);
  }
  const framesBeforeDraft = (await api(activeProject)).board.frames;
  const {turns: floatingTurns} = await api(`/api/chat/${soundBoard.id}`);
  await drawer.locator(`.mini-frame[data-edit="${relatedPin.id}"]`).dragTo(floatingDraft);
  assert.equal(await floatingDraft.inputValue(), `Review these references\n${relatedPin.title}`);
  for (const width of [650, 390]) {
    await page.setViewportSize({width, height: 844});
    const chatBox = await floatingChat.boundingBox();
    const drawerBox = await drawer.boundingBox();
    assert(chatBox && drawerBox && drawerBox.y + drawerBox.height <= chatBox.y,
      `Canvas stays above the floating chat at ${width}px`);
  }
  await floatingDraft.fill('Review the narrow layout');
  await drawer.locator(`.mini-frame[data-edit="${relatedPin.id}"]`).dragTo(floatingDraft);
  assert.equal(await floatingDraft.inputValue(), `Review the narrow layout\n${relatedPin.title}`);
  await page.setViewportSize({width: 600, height: 320});
  const shortChat = await floatingChat.boundingBox();
  const shortDrawer = await drawer.boundingBox();
  assert(shortChat && shortDrawer && shortChat.x + shortChat.width <= shortDrawer.x &&
    shortDrawer.height > 200, 'Short windows give the pin list a reachable column beside chat');
  await floatingDraft.fill('Review the short layout');
  await drawer.locator(`.mini-frame[data-edit="${relatedPin.id}"]`).dragTo(floatingDraft);
  assert.equal(await floatingDraft.inputValue(), `Review the short layout\n${relatedPin.title}`);
  assert.deepEqual((await api(activeProject)).board.frames, framesBeforeDraft);
  assert.deepEqual((await api(`/api/chat/${soundBoard.id}`)).turns, floatingTurns);
  await floatingChat.getByRole('button', {name: 'Close chat', exact: true}).click();
  await page.setViewportSize({width: 1440, height: 1000});
  check('floating chat stays clear of Canvas at wide and compact widths and both layouts accept a pin into its unsent draft');

  await drawer.getByRole('button', {name: 'Close canvas', exact: true}).click();
  await drawer.waitFor({state: 'hidden'});
  const catalogPage = await api('/api/shots?collection=all');
  const visualRequests = [];
  let releaseReadyResult;
  const holdReadyResult = new Promise(resolve => { releaseReadyResult = resolve; });
  let installedSearchModel = false;
  await page.route('**/api/semantic-model', route => route.fulfill({json: {
    model_state: installedSearchModel ? 'ready' : 'missing', model_bytes: 154944345, message: '',
  }}));
  await page.route('**/api/semantic-model/install', async route => {
    assert.deepEqual(route.request().postDataJSON(), {confirmed: true});
    installedSearchModel = true;
    await route.fulfill({json: {model_state: 'ready', model_bytes: 154944345, message: ''}});
  });
  await page.route('**/api/semantic-search', async route => {
    const body = route.request().postDataJSON();
    visualRequests.push(body);
    const indexing = visualRequests.length === 1;
    if (visualRequests.length === 2) await holdReadyResult;
    await route.fulfill({json: {
      ...catalogPage, shots: indexing ? [] : [lockedAmber], total: indexing ? 0 : 1, page: 1,
      page_size: 24, pages: 1, semantic: {state: indexing ? 'indexing' : 'ready', indexed: indexing ? 1 : 2, eligible: 2, skipped: 0},
    }});
  });
  await page.goto(origin + '/#library?collection=all&shot_size=' + encodeURIComponent(lockedAmber.shot_size));
  await page.setViewportSize({width: 390, height: 844});
  const mode = page.getByRole('combobox', {name: 'Search mode', exact: true});
  await mode.selectOption({label: 'Image content'});
  const localModel = page.getByRole('button', {name: 'Download search model', exact: true});
  await localModel.waitFor();
  const prompt = 'a warm field with a small figure';
  await shotSearch.fill(prompt);
  await shotSearch.press('Enter');
  await localModel.waitFor();
  assert.equal(visualRequests.length, 0);
  let startedImageSearches = 0;
  const backgroundSearch = page.waitForRequest(request =>
    request.url().endsWith('/api/semantic-search') && ++startedImageSearches === 2);
  try {
    await localModel.click();
    await page.getByText('Indexing stills. 1 of 2 checked.', {exact: true}).waitFor();
    const pending = await backgroundSearch;
    await page.getByRole('button', {name: 'Find by image', exact: true}).click();
    const pendingResult = page.waitForResponse(response => response.request() === pending);
    releaseReadyResult();
    await (await pendingResult).finished();
    // Let the browser process the background response while the modal blocks refreshes.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.equal(await page.locator('.shot-card').count(), 0);
  } finally {
    releaseReadyResult();
  }
  await page.locator('#close-dialog').click();
  await cardFor(lockedAmber).waitFor({timeout: 6000});
  assert.equal(visualRequests.length, 3);
  assert.equal(await page.locator('.shot-card').count(), 1);
  assert.equal(visualRequests.at(-1).q, prompt);
  assert.deepEqual(visualRequests.at(-1).shot_size, [lockedAmber.shot_size]);
  assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('q'), null);
  assert.equal(await page.getByRole('combobox', {name: 'Sort shots', exact: true}).isDisabled(), true);
  await mode.selectOption({label: 'Metadata'});
  assert.equal(await shotSearch.inputValue(), '');
  await page.getByRole('combobox', {name: 'Sort shots', exact: true}).and(page.locator('select:enabled')).waitFor();
  check('Image content prompts for a model download, resumes indexing after a dialog closes, preserves facets and keeps visual text out of browser history');

  const {board: clipBoard} = await api('/api/studio/boards', {title: 'Completed clip fixture'});
  await page.setViewportSize({width: 1440, height: 1000});
  await page.goto(origin + '/#film');
  await page.reload();
  const clipProject = page.locator(`[data-project="${clipBoard.id}"]`);
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  if (!(await clipProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await clipProject.click();
  await page.locator(`[data-project="${clipBoard.id}"].chosen`).waitFor();
  await page.getByText('Add completed MP4', {exact: true}).click();
  const clipSource = page.getByRole('combobox', {name: 'Clip source', exact: true});
  assert.equal(await clipSource.inputValue(), 'file');
  assert.deepEqual(await clipSource.locator('option').allTextContents(), ['Local MP4', 'Library clip']);
  await clipSource.selectOption('library');
  await page.getByText('Pin a shot to your storyboard before linking a library clip.', {exact: true}).waitFor();
  assert(await page.getByRole('searchbox', {name: 'Search library clips', exact: true}).isVisible(),
    'The Library picker must be available before the first shot is pinned');
  assert.equal(await page.getByRole('button', {name: 'Link take to shot', exact: true}).count(), 0);
  await clipSource.selectOption('file');
  const completedMP4 = page.getByLabel('MP4 from your computer', {exact: true});
  const addClip = page.getByRole('button', {name: 'Add clip to project', exact: true});
  await completedMP4.setInputFiles(toneClip);
  await page.getByLabel('Higgsfield job ID (optional)', {exact: true}).fill('fixture-pool-job');
  await addClip.click();
  await page.getByText('Clip added to Completed clip fixture.', {exact: true}).waitFor();

  const clipBoardPath = '/api/studio/boards/' + clipBoard.id;
  const {board: importedBoard} = await api(clipBoardPath);
  assert.deepEqual(importedBoard.frames.map(frame => [frame.shot_id, frame.higgsfield_job_id]), [[soundShot.id, 'fixture-pool-job']]);
  const importRoute = '**' + clipBoardPath + '/import-clip';
  let releaseClipReceipt;
  const holdClipReceipt = new Promise(resolve => { releaseClipReceipt = resolve; });
  await page.route(importRoute, async route => {
    const response = await route.fetch();
    await holdClipReceipt;
    await route.fulfill({response});
  });
  try {
    await completedMP4.setInputFiles(toneClip);
    const duplicateRequest = page.waitForRequest(request => request.url().endsWith('/import-clip'));
    await addClip.click();
    const pending = await duplicateRequest;
    await page.getByRole('link', {name: 'Canvas', exact: true}).click();
    await page.locator('#main .stage-frame').waitFor();
    const stage = await page.locator('#main .stage').elementHandle();
    const rail = await page.locator('#nav .rail-pages').elementHandle();
    const clipReceipt = page.waitForResponse(response => response.request() === pending);
    releaseClipReceipt();
    const {added, board} = await (await clipReceipt).json();
    assert.equal(added, 0);
    assert.equal(board.revision, importedBoard.revision);
    await page.waitForFunction(previous => !previous.isConnected, rail);
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert(await stage.evaluate(element => element.isConnected), 'An unchanged board must preserve the open canvas stage');
    assert.equal(new URL(page.url()).hash, '#canvas');
  } finally {
    releaseClipReceipt();
    await page.unroute(importRoute);
  }
  check('a completed MP4 adds the local clip and a duplicate receipt preserves the canvas and project revision');

  const plannedFrameId = 'planned-courtyard';
  const {board: takeBoard} = await api('/api/studio/boards', {title: 'Linked take fixture', frames: [
    {id: plannedFrameId, type: 'shot', shot_id: lockedAmber.id, image_url: lockedAmber.thumbnail_url,
      title: 'Planned courtyard shot', notes: 'Hold until the subject stops', prompt: 'Slow push toward the doorway',
      duration: 2.5, x: 345, y: 62, width: 284, height: 160},
    {id: 'continuity-note', type: 'note', title: 'Continuity', notes: 'Keep the eyeline'},
    {id: 'same-reference', type: 'shot', shot_id: lockedAmber.id, title: 'Alternate framing', duration: 1.2},
  ]});
  const takeBoardPath = '/api/studio/boards/' + takeBoard.id;
  await page.goto(origin + '/#film');
  await page.reload();
  const takeProject = page.locator(`[data-project="${takeBoard.id}"]`);
  await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
  if (!(await takeProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
  await takeProject.click();
  await page.locator(`[data-project="${takeBoard.id}"].chosen`).waitFor();
  await page.getByText('Add completed MP4', {exact: true}).click();
  const takeTarget = page.getByRole('combobox', {name: 'Use clip for', exact: true});
  const chosenTarget = takeTarget.locator('option:checked');
  assert.equal(await chosenTarget.textContent(), 'Add as new shot');
  assert.equal(await takeTarget.locator('option').filter({hasText: 'Continuity'}).count(), 0);
  const submitTake = async (label, expectedRevision) => {
    await takeTarget.selectOption({label});
    await completedMP4.setInputFiles(toneClip);
    await page.getByLabel('Higgsfield job ID (optional)', {exact: true}).fill('fixture-courtyard-job');
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === `${takeBoardPath}/import-clip`),
      page.getByRole('button', {name: 'Link take to shot', exact: true}).click(),
    ]);
    const result = await response.json();
    assert(response.ok(), result.error);
    const payload = response.request().postDataJSON();
    assert.equal(payload.frame_id, plannedFrameId);
    assert.equal(payload.expected_revision, expectedRevision);
    return result.board;
  };
  const linkedTakeBoard = await submitTake('1. Planned courtyard shot', takeBoard.revision);
  const linkedTake = {shot_id: soundShot.id, higgsfield_job_id: 'fixture-courtyard-job'};
  assert.equal(linkedTakeBoard.revision, takeBoard.revision + 1);
  assert.deepEqual(linkedTakeBoard.frames, [
    {...takeBoard.frames[0], production_take: linkedTake}, ...takeBoard.frames.slice(1),
  ]);
  const linkedTargetLabel = '1. Planned courtyard shot · Take linked';
  await page.getByText('Take linked to Planned courtyard shot.', {exact: true}).waitFor();
  assert.equal(await takeTarget.inputValue(), plannedFrameId);
  assert.equal(await chosenTarget.textContent(), linkedTargetLabel);
  const repeatedTakeBoard = await submitTake(linkedTargetLabel, linkedTakeBoard.revision);
  assert.deepEqual(repeatedTakeBoard, linkedTakeBoard);

  await page.getByRole('link', {name: 'Canvas', exact: true}).click();
  const plannedCard = page.locator(`#main [data-frame="${plannedFrameId}"]`);
  assert.equal(await plannedCard.locator('img').getAttribute('src'), lockedAmber.thumbnail_url);
  await plannedCard.click();
  const takePath = (await api('/api/desk/state')).clips[soundShot.id];
  assert.equal(await page.getByRole('link', {name: 'Play linked take', exact: true}).getAttribute('href'), takePath);
  await page.getByRole('link', {name: 'Play linked take', exact: true}).click();
  await page.locator('dialog[open] video').waitFor();
  const [convertedTake] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/desk/clip-preview'),
    page.getByRole('button', {name: 'Make playable preview', exact: true}).click(),
  ]);
  assert.equal(convertedTake.status(), 200);
  assert.deepEqual(convertedTake.request().postDataJSON(), {id: soundShot.id});
  await page.waitForFunction(() => {
    const v = document.querySelector('dialog[open] video');
    return v?.currentSrc.startsWith('blob:') && v.readyState >= HTMLMediaElement.HAVE_METADATA;
  });
  const canvasPreviewUrl = await page.locator('dialog[open] video').evaluate(async v => {
    v.muted = true;
    await v.play();
    return v.currentSrc;
  });
  await checkPreviewAccess(canvasPreviewUrl, true);
  await page.locator('#close-dialog').click();
  await checkPreviewAccess(canvasPreviewUrl, false);
  check('a linked Canvas take plays a real locally encoded preview and releases it on close');
  await page.getByRole('button', {name: 'Export', exact: true}).click();
  const takePacket = JSON.parse(await readDownload('Editable Director project'));
  assert.deepEqual(takePacket.board.frames[0].production_take, linkedTake);
  assert(takePacket.shots.some(shot => shot.id === lockedAmber.id), 'The editable project contains the planned reference');
  const packetClip = takePacket.shots.find(shot => shot.id === soundShot.id);
  assert.equal(packetClip?.video_base64, fs.readFileSync(toneClip).toString('base64'));
  await page.locator('#close-dialog').click();

  // Simulate a clip ID assigned by a different workspace without changing the clip's bytes.
  const foreignClipId = 'shot-' + 'f'.repeat(20);
  packetClip.id = foreignClipId;
  takePacket.board.frames[0].production_take.shot_id = foreignClipId;
  takePacket.board.title = 'Reopened take fixture';
  await page.getByRole('button', {name: 'Import project', exact: true}).click();
  await page.getByLabel('Project file', {exact: true}).setInputFiles({
    name: 'linked-take.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(takePacket)),
  });
  await page.getByRole('button', {name: 'Import as new project', exact: true}).click();
  await page.getByRole('heading', {name: takePacket.board.title, exact: true, level: 1}).waitFor();
  const restoredTakeBoard = (await api('/api/studio/boards')).boards.find(board => board.title === takePacket.board.title);
  assert.deepEqual(restoredTakeBoard.frames.map(frame => frame.id), takeBoard.frames.map(frame => frame.id));
  assert.equal(restoredTakeBoard.frames[0].shot_id, lockedAmber.id);
  assert.deepEqual(restoredTakeBoard.frames[0].production_take, linkedTake);

  await page.getByRole('link', {name: 'Production', exact: true}).click();
  await takeProject.click();
  await page.locator(`[data-project="${takeBoard.id}"].chosen`).waitFor();
  await page.getByText('Add completed MP4', {exact: true}).click();
  await takeTarget.selectOption({label: linkedTargetLabel});
  const [unlinkResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === takeBoardPath && response.request().method() === 'PUT'),
    page.getByRole('button', {name: 'Unlink take', exact: true}).click(),
  ]);
  assert(unlinkResponse.ok(), 'Unlinking saves the selected canvas');
  assert.equal(unlinkResponse.request().postDataJSON().expected_revision, linkedTakeBoard.revision);
  await takeTarget.locator('option').filter({hasText: /^1\. Planned courtyard shot$/}).waitFor({state: 'attached'});
  const {board: unlinkedTakeBoard} = await api(takeBoardPath);
  assert.equal(unlinkedTakeBoard.revision, linkedTakeBoard.revision + 1);
  assert.deepEqual(unlinkedTakeBoard.frames, takeBoard.frames);
  const retainedTakePath = (await api('/api/desk/state')).clips[soundShot.id];
  const retainedTake = await page.request.get(origin + retainedTakePath);
  assert(retainedTake.ok());
  assert.deepEqual(await retainedTake.body(), fs.readFileSync(toneClip));
  check('Production links one saved shot, keeps its plan through retries and a portable round trip, and unlinks without deleting the clip');

  const providerImportRequests = [];
  const recentVideoRequests = [];
  const providerJob = 'fixture-completed-video';
  const providerStatusRoute = '**/api/studio/production/status?*';
  const providerImportRoute = `**${takeBoardPath}/import-higgsfield-clip`;
  const recentVideosRoute = '**/api/studio/higgsfield/recent-videos';
  const providerTakeBoard = structuredClone(unlinkedTakeBoard);
  providerTakeBoard.revision += 1;
  providerTakeBoard.frames[0].production_take = {shot_id: soundShot.id, higgsfield_job_id: providerJob};
  await page.route(providerStatusRoute, route => route.fulfill({json: {
    ffmpeg_available: true, hosts: {}, jobs: [], higgsfield: {remote_token_configured: true},
  }}));
  await page.route(providerImportRoute, route => {
    const payload = route.request().postDataJSON();
    providerImportRequests.push(payload);
    if (!payload.frame_id) return route.fulfill({status: 409, json: {error: 'This Higgsfield job is still in progress.'}});
    return route.fulfill({json: {board: providerTakeBoard, shot: soundShot, added: 0, linked: true}});
  });
  await page.route(recentVideosRoute, route => {
    assert.equal(route.request().method(), 'POST');
    const payload = route.request().postDataJSON();
    recentVideoRequests.push(payload);
    if (recentVideoRequests.length === 1) return route.fulfill({status: 502, json: {error: 'Fixture failure'}});
    if (!payload.cursor && recentVideoRequests.length === 2) {
      return route.fulfill({json: {videos: [], next_cursor: 'fixture-more'}});
    }
    if (!payload.cursor && recentVideoRequests.length === 4) {
      return route.fulfill({json: {videos: [{job_id: 'expired-page-video', model: 'Previous page model',
        created_at: null, duration: null}], next_cursor: 'expired-page'}});
    }
    if (payload.cursor === 'expired-page') return route.fulfill({status: 409, json: {
      error: 'The Higgsfield history page expired. Close the picker and browse again.',
    }});
    if (!payload.cursor) return route.fulfill({json: {videos: [], next_cursor: null}});
    return route.fulfill({json: {videos: [{
      job_id: providerJob, model: 'Fixture video model', created_at: '2026-12-04T12:34:56Z', duration: 6.5,
    }], next_cursor: null}});
  });
  try {
    await page.reload();
    await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
    if (!(await takeProject.isVisible())) await page.getByRole('button', {name: 'Projects', exact: true}).click();
    await takeProject.click();
    await page.locator(`[data-project="${takeBoard.id}"].chosen`).waitFor();
    await page.getByText('Add completed MP4', {exact: true}).click();
    await clipSource.waitFor();
    assert.equal(await clipSource.inputValue(), 'file');
    assert(await completedMP4.isVisible());
    await clipSource.selectOption({label: 'Completed Higgsfield job'});
    assert.equal(await completedMP4.isVisible(), false);
    const providerJobId = page.getByLabel('Higgsfield job ID', {exact: true});
    const importProviderClip = page.getByRole('button', {name: 'Import completed Higgsfield clip', exact: true});
    assert(await importProviderClip.isDisabled());
    await providerJobId.fill(` ${providerJob} `);
    await page.getByLabel('Clip title (optional)', {exact: true}).fill(' Courtyard rushes ');
    await importProviderClip.click();
    await page.getByText('This Higgsfield job is still in progress.', {exact: true}).waitFor();
    await takeTarget.selectOption({label: '1. Planned courtyard shot'});
    const browse = page.getByRole('button', {name: 'Browse recent completed videos', exact: true});
    assert.deepEqual(recentVideoRequests, [], 'Choosing the source and typing a job ID does not read history');
    await providerJobId.fill('earlier-manual-id');
    await browse.press('Enter');
    await page.getByText('Couldn’t load completed videos. Try again or enter a job ID.', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Try again', exact: true}).press('Enter');
    await page.getByText('No completed videos on this page.', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Load more videos', exact: true}).press('Enter');
    const recentVideo = page.getByRole('button', {name: /Fixture video model.*6[.,]5 s/});
    await recentVideo.waitFor();
    assert(await recentVideo.evaluate(button => document.activeElement === button));
    const desktopViewport = page.viewportSize();
    try {
      await page.setViewportSize({width: 390, height: 844});
      assert(await recentVideo.evaluate(button => {
        const bounds = button.getBoundingClientRect();
        return bounds.left >= 0 && bounds.right <= innerWidth && button.scrollWidth <= button.clientWidth;
      }), 'The recent-video row fits the narrow Production panel');
    } finally {
      await page.setViewportSize(desktopViewport);
    }
    await recentVideo.press('Enter');
    await browse.waitFor();
    assert.equal(await browse.getAttribute('aria-expanded'), 'false');
    assert.equal(await providerJobId.inputValue(), providerJob);
    assert(await providerJobId.evaluate(input => document.activeElement === input));
    assert.equal(await takeTarget.inputValue(), plannedFrameId);
    assert.equal(providerImportRequests.length, 1, 'Choosing a video only fills the Job ID');
    await page.getByRole('button', {name: 'Link completed Higgsfield take', exact: true}).click();
    await page.getByText('Take linked to Planned courtyard shot.', {exact: true}).waitFor();
    assert.deepEqual(providerImportRequests, [
      {title: 'Courtyard rushes', higgsfield_job_id: providerJob},
      {title: 'Courtyard rushes', higgsfield_job_id: providerJob,
        frame_id: plannedFrameId, expected_revision: unlinkedTakeBoard.revision},
    ]);
    await takeTarget.locator('option').filter({hasText: '1. Planned courtyard shot · Take linked'}).waitFor({state: 'attached'});
    await browse.click();
    await page.getByRole('button', {name: 'Previous page model expired-page-video', exact: true}).waitFor();
    await page.getByRole('button', {name: 'Load more videos', exact: true}).press('Enter');
    await page.getByText('This video list expired. Close it and browse again.', {exact: true}).waitFor();
    assert.equal(await page.getByRole('button', {name: 'Load more videos', exact: true}).count(), 0);
    await page.getByRole('button', {name: 'Hide recent completed videos', exact: true}).press('Enter');
    await browse.press('Enter');
    await page.getByText('No recent completed videos. Enter a job ID or choose Local MP4.', {exact: true}).waitFor();
    assert.deepEqual(recentVideoRequests, [{}, {}, {cursor: 'fixture-more'}, {}, {cursor: 'expired-page'}, {}]);
    await clipSource.selectOption({label: 'Local MP4'});
    assert(await completedMP4.isVisible());
    assert.equal(await page.getByRole('button', {name: 'Hide recent completed videos'}).isVisible(), false);
  } finally {
    await page.unroute(providerImportRoute);
    await page.unroute(providerStatusRoute);
    await page.unroute(recentVideosRoute);
  }
  check('Completed Higgsfield import sends only the chosen job ID and clip destination, handles a pending job, and keeps local MP4 import available');
  check('Recent completed videos load on opt-in, recover from failed, empty and expired pages, and fill the job ID without importing');

  const oauthPrefix = '/api/studio/higgsfield/oauth/';
  const oauthRoute = url => url.origin === origin && url.pathname.startsWith(oauthPrefix);
  const authorizationUrl = 'https://higgsfield.ai/_clerk/oauth/authorize?response_type=code&state=director-smoke';
  const oauthCalls = [];
  let oauthState = 'idle';
  const oauthStatus = () => ({configured: true, state: oauthState});
  await page.route(providerStatusRoute, route => route.fulfill({json: {
    ffmpeg_available: true, hosts: {}, jobs: [],
    higgsfield: {remote_token_configured: false, oauth: oauthStatus()},
  }}));
  await page.route(oauthRoute, route => {
    const request = route.request();
    const action = new URL(request.url()).pathname.slice(oauthPrefix.length);
    const call = `${request.method()} ${action}`;
    oauthCalls.push(call);
    if (call === 'GET status') return route.fulfill({json: {status: oauthStatus()}});
    if (call === 'POST start' && oauthState === 'idle') {
      oauthState = 'pending';
      return route.fulfill({json: {authorization_url: authorizationUrl, status: oauthStatus()}});
    }
    if (call === 'POST disconnect' && oauthState === 'connected') {
      oauthState = 'idle';
      return route.fulfill({json: {status: oauthStatus()}});
    }
    return route.fulfill({status: 409, json: {error: 'Unexpected fixture sign-in action.'}});
  });
  try {
    await page.reload();
    await page.getByRole('heading', {name: 'Higgsfield account', exact: true}).waitFor();
    const signIn = page.getByRole('button', {name: 'Sign in to Higgsfield', exact: true});
    const continueSignIn = page.getByRole('link', {name: 'Continue on Higgsfield', exact: true});
    const directPanel = page.getByText('Generate video in Higgsfield', {exact: true});
    const remoteClipOption = clipSource.locator('option').filter({hasText: /^Completed Higgsfield job$/});
    await page.getByText('Add completed MP4', {exact: true}).click();
    assert.equal(await remoteClipOption.count(), 0);
    assert.equal(await directPanel.isVisible(), false);
    assert(await completedMP4.isVisible());

    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    try {
      const initialTabs = context.pages().length;
      await signIn.click();
      await continueSignIn.waitFor();
      assert.equal(await continueSignIn.getAttribute('href'), authorizationUrl);
      assert.equal(context.pages().length, initialTabs);
      await page.getByRole('button', {name: 'Cancel sign-in', exact: true}).waitFor();
      assert.equal(await remoteClipOption.count(), 0);
      assert.equal(await directPanel.isVisible(), false);
      assert.deepEqual(oauthCalls, ['POST start']);

      const poll = async () => {
        const [response] = await Promise.all([
          page.waitForResponse(response => new URL(response.url()).pathname === oauthPrefix + 'status' &&
            response.request().method() === 'GET'),
          page.clock.runFor(1500),
        ]);
        assert(response.ok());
        assert.deepEqual((await response.json()).status, oauthStatus());
      };
      await poll();
      assert(await continueSignIn.isVisible());
      oauthState = 'connected';
      await poll();
      await page.getByText('Connected to Higgsfield.', {exact: true}).waitFor();
      await continueSignIn.waitFor({state: 'hidden'});
      await clipSource.selectOption({label: 'Completed Higgsfield job'});
      await page.getByLabel('Higgsfield job ID', {exact: true}).waitFor();
      assert.equal(await completedMP4.isVisible(), false);
      await directPanel.click();
      const discoverModels = page.getByRole('button', {name: 'Discover live video models', exact: true});
      const discoveryRoute = '**/api/studio/higgsfield/discover';
      const toolRoute = '**/api/studio/higgsfield/call';
      let catalogTools = ['models_explore', 'models_list'];
      const modelRequests = [];
      const quoteRequests = [];
      const generationRequests = [];
      let holdCatalogRefresh;
      const heldRefresh = new Promise(resolve => { holdCatalogRefresh = resolve; });
      let pauseCatalogRefresh = false;
      const seedance = name => ({
        id: 'seedance_2_5', name, output_type: 'video', tags: ['text-to-video'],
        parameters: [
          {name: 'mode', type: 'string', required: 'optional', options: ['t2v', 'omni_reference'], default: 't2v'},
          {name: 'duration', type: 'number', required: 'optional', min: 4, max: 30, default: 5, description: 'Whole number.'},
          {name: 'resolution', type: 'string', required: 'optional', options: ['720p', '1080p'], default: '720p'},
        ],
        aspect_ratios: ['16:9', '9:16'],
      });
      const genjutsu = {id: 'media-only', name: 'Media-only motion model', output_type: 'video',
        tags: ['motion-control'], parameters: [], medias: [{type: 'image', roles: ['image_references']}]};
      let holdQuote;
      const delayedQuote = new Promise(resolve => { holdQuote = resolve; });
      const quoteReply = {quote_id: 'fixture-guided-quote', credits: 12,
        generation_arguments: {params: {ref: 'fixture-provider-ref'}},
        result: {structuredContent: ['not-a-structured-object'], content: [
          {type: 'text', text: '[]'},
          {type: 'text', text: JSON.stringify({adjustments: [{parameter: 'duration', requested: 6, used: 5}]})},
        ]}};
      const toolDiscovery = () => ({tools: catalogTools.map(name => ({name}))});
      await page.route(discoveryRoute, route => pauseCatalogRefresh
        ? holdCatalogRefresh(route) : route.fulfill({json: toolDiscovery()}));
      await page.route(toolRoute, route => {
        const payload = route.request().postDataJSON();
        if (payload.name === 'estimate_video_cost') {
          quoteRequests.push(payload);
          if (quoteRequests.length === 1) return holdQuote(route);
          return route.fulfill({json: quoteReply});
        }
        if (payload.name === 'generate_video') {
          generationRequests.push(payload);
          return route.fulfill({json: {result: {structuredContent: {jobs: [{job_id: 'fixture-never-submitted'}]}}}});
        }
        if (payload.name === 'jobs_wait') {
          return route.fulfill({json: {result: {structuredContent: {state: 'fixture-completed-job'}}}});
        }
        modelRequests.push(payload);
        const next = payload.arguments.after === 'fixture-next-page';
        const data = next
          ? {items: [{...seedance('Fixture page two model'), id: 'second-model'}], has_more: false}
          : {items: [seedance(`Fixture ${payload.name}`), genjutsu], has_more: true, next_page_token: 'fixture-next-page'};
        const result = payload.name === 'models_explore'
          ? {structuredContent: data} : {content: [{type: 'text', text: JSON.stringify(data)}]};
        return route.fulfill({json: {result}});
      });
      try {
        const model = page.getByRole('combobox', {name: 'Video model', exact: true});
        const quoteVideo = page.getByRole('button', {name: 'Quote these video parameters', exact: true});
        const sendVideo = page.getByRole('button', {name: 'Submit approved video job', exact: true});
        const approveVideo = page.getByLabel('I approve the exact quoted parameters and credit cost', {exact: true});
        const prompt = page.getByRole('textbox', {name: 'Video prompt', exact: true});
        assert(await quoteVideo.isDisabled());
        await discoverModels.click();
        await model.getByRole('option', {name: 'Fixture models_explore', exact: true}).waitFor({state: 'attached'});
        assert.equal(await model.getByRole('option', {name: 'Media-only motion model', exact: true}).count(), 0);
        catalogTools = ['models_list'];
        await discoverModels.click();
        await model.getByRole('option', {name: 'Fixture models_list', exact: true}).waitFor({state: 'attached'});
        const moreVideo = page.getByRole('button', {name: 'Load more video models', exact: true});
        pauseCatalogRefresh = true;
        await discoverModels.click();
        const refreshingCatalog = await heldRefresh;
        assert(await moreVideo.isDisabled());
        await refreshingCatalog.fulfill({json: toolDiscovery()});
        await moreVideo.click();
        await model.getByRole('option', {name: 'Fixture page two model', exact: true}).waitFor({state: 'attached'});
        assert.deepEqual(modelRequests, [
          {name: 'models_explore', arguments: {action: 'list', type: 'video', limit: 20}},
          {name: 'models_list', arguments: {type: 'video', limit: 20}},
          {name: 'models_list', arguments: {type: 'video', limit: 20}},
          {name: 'models_list', arguments: {type: 'video', limit: 20, after: 'fixture-next-page'}},
        ]);
        await model.selectOption('seedance_2_5');
        await prompt.fill('An unsent draft');
        await page.getByRole('combobox', {name: 'Canvas shot (optional)', exact: true}).selectOption(plannedFrameId);
        assert.equal(await prompt.inputValue(), 'An unsent draft');
        await page.getByRole('button', {name: 'Use saved motion prompt', exact: true}).click();
        assert.equal(await prompt.inputValue(), takeBoard.frames[0].prompt);
        const duration = page.getByRole('spinbutton', {name: 'Duration (seconds)', exact: true});
        await duration.fill('31');
        assert(await quoteVideo.isDisabled());
        await duration.fill('6');
        await page.getByRole('combobox', {name: 'Resolution', exact: true}).selectOption({label: '1080p'});
        await page.getByRole('combobox', {name: 'Aspect ratio', exact: true}).selectOption({label: '9:16'});
        await quoteVideo.click();
        const obsoleteQuoteRoute = await delayedQuote;
        await prompt.fill('A revised courtyard prompt.');
        await obsoleteQuoteRoute.fulfill({json: quoteReply});
        await sendVideo.waitFor({state: 'hidden'});
        await quoteVideo.click();
        await page.getByText(/12 credits · Review/).waitFor();
        await page.getByText(/"provider_adjustments"/).waitFor();
        assert(await sendVideo.isDisabled());
        assert.deepEqual(quoteRequests[1], {name: 'estimate_video_cost', confirm_reference_upload: false,
          arguments: {params: {model: 'seedance_2_5', prompt: 'A revised courtyard prompt.',
            duration: 6, resolution: '1080p', aspect_ratio: '9:16'}}});
        await approveVideo.check();
        await sendVideo.click();
        await page.getByText(/Provider response received/).waitFor();
        assert.deepEqual(generationRequests, [{name: 'generate_video', arguments: {params: {ref: 'fixture-provider-ref'}},
          quote_id: 'fixture-guided-quote', confirm_spend: true}]);
        await page.getByLabel('Existing video job', {exact: true}).fill('fixture-never-submitted');
        await page.getByRole('button', {name: 'Check job status', exact: true}).click();
        await page.getByText(/fixture-completed-job/).waitFor();
        await page.getByLabel('Use advanced video parameters', {exact: true}).check();
        assert.equal(await model.isVisible(), false);
        const rawArgs = {params: {model: 'other-mode', prompt: 'Raw fixture',
          medias: [{role: 'start_image', value: 'https://example.invalid/fixture.jpg'}]}};
        await page.getByLabel('Video parameters · use the live schema and model IDs', {exact: true}).fill(JSON.stringify(rawArgs));
        await page.getByLabel('I authorize Higgsfield to import any HTTPS media references when quoting', {exact: true}).check();
        await quoteVideo.click();
        await page.getByText(/12 credits · Review/).waitFor();
        assert.deepEqual(quoteRequests[2], {name: 'estimate_video_cost', arguments: rawArgs, confirm_reference_upload: true});
        await page.getByLabel('Use advanced video parameters', {exact: true}).uncheck();
        await sendVideo.waitFor({state: 'hidden'});
        assert.equal(generationRequests.length, 1);
      } finally {
        await page.unroute(discoveryRoute);
        await page.unroute(toolRoute);
      }
      await page.getByRole('button', {name: 'Quote these video parameters', exact: true}).waitFor();

      let holdHistory;
      const heldHistory = new Promise(resolve => { holdHistory = resolve; });
      await page.route(recentVideosRoute, route => holdHistory(route));
      try {
        await page.getByRole('button', {name: 'Browse recent completed videos', exact: true}).click();
        const historyRoute = await heldHistory;
        await page.getByText('Loading completed videos…', {exact: true}).waitFor();
        await page.getByRole('button', {name: 'Disconnect Director', exact: true}).click();
        await signIn.waitFor();
        assert.equal(await clipSource.inputValue(), 'file');
        assert.equal(await remoteClipOption.count(), 0);
        assert(await completedMP4.isVisible());
        assert.equal(await directPanel.isVisible(), false);
        const [lateHistory] = await Promise.all([
          page.waitForResponse(response => response.url().endsWith('/higgsfield/recent-videos')),
          historyRoute.fulfill({json: {videos: [{job_id: 'earlier-account-job', model: 'Earlier account model',
            created_at: null, duration: null}], next_cursor: null}}),
        ]);
        await lateHistory.finished();
        await page.clock.runFor(2400);
        assert.equal(await page.locator('.production-video-choice').filter({hasText: 'Earlier account model'}).count(), 0);
      } finally {
        await page.unroute(recentVideosRoute);
      }
      assert.deepEqual(oauthCalls, ['POST start', 'GET status', 'GET status', 'POST disconnect']);
      assert.equal(context.pages().length, initialTabs);

      const reconnect = 'Higgsfield rejected the connection. Sign in again to continue.';
      const rejectedConnection = {status: 409, json: {error: reconnect, code: 'higgsfield_reconnect_required'}};
      const connect = async () => {
        await signIn.click();
        await continueSignIn.waitFor();
        oauthState = 'connected';
        await poll();
        await clipSource.selectOption({label: 'Completed Higgsfield job'});
      };
      await connect();
      let holdRejectedPage;
      const heldRejectedPage = new Promise(resolve => { holdRejectedPage = resolve; });
      let holdOldDiscovery;
      const heldOldDiscovery = new Promise(resolve => { holdOldDiscovery = resolve; });
      const unexpectedCatalogCalls = [];
      await page.route(recentVideosRoute, route => holdRejectedPage(route));
      await page.route(discoveryRoute, route => holdOldDiscovery(route));
      await page.route(toolRoute, route => {
        unexpectedCatalogCalls.push(route.request().postDataJSON());
        return route.fulfill({json: {result: {models: ['unexpected-account-model']}}});
      });
      try {
        await page.getByRole('button', {name: 'Browse recent completed videos', exact: true}).click();
        const rejectedPage = await heldRejectedPage;
        await discoverModels.click();
        const oldDiscovery = await heldOldDiscovery;
        await page.getByRole('button', {name: 'Disconnect Director', exact: true}).click();
        await signIn.waitFor();
        await connect();
        const [lateRejection] = await Promise.all([
          page.waitForResponse(response => response.url().endsWith('/higgsfield/recent-videos')),
          rejectedPage.fulfill(rejectedConnection),
        ]);
        await lateRejection.finished();
        const [lateDiscovery] = await Promise.all([
          page.waitForResponse(response => response.url().endsWith('/higgsfield/discover')),
          oldDiscovery.fulfill({json: {tools: [{name: 'models_explore'}]}}),
        ]);
        await lateDiscovery.finished();
        await page.clock.runFor(2400);
        assert(await page.getByText('Connected to Higgsfield.', {exact: true}).isVisible());
        assert.equal(await clipSource.inputValue(), 'higgsfield');
        assert.equal(await page.getByText(reconnect, {exact: true}).count(), 0);
        assert.deepEqual(unexpectedCatalogCalls, []);
      } finally {
        await page.unroute(recentVideosRoute);
        await page.unroute(discoveryRoute);
        await page.unroute(toolRoute);
      }
      let rejectionRequests = 0;
      await page.route(recentVideosRoute, route => {
        rejectionRequests += 1;
        oauthState = 'failed';
        return route.fulfill(rejectedConnection);
      });
      try {
        const previousCalls = [...oauthCalls];
        await page.getByRole('button', {name: 'Browse recent completed videos', exact: true}).click();
        await page.getByText(reconnect, {exact: true}).waitFor();
        assert(await signIn.evaluate(button => document.activeElement === button));
        assert.equal(await remoteClipOption.count(), 0);
        assert.equal(await directPanel.isVisible(), false);
        assert(await completedMP4.isVisible());
        assert.equal(await page.getByRole('button', {name: 'Try again', exact: true}).count(), 0);
        await page.clock.runFor(2400);
        assert.equal(rejectionRequests, 1);
        assert.deepEqual(oauthCalls, previousCalls);
      } finally {
        await page.unroute(recentVideosRoute);
      }
    } finally {
      await page.clock.resume();
    }
  } finally {
    await page.unroute(oauthRoute);
    await page.unroute(providerStatusRoute);
  }
  check('opt-in Higgsfield sign-in polls locally, unlocks account tools only when connected, and restores Local MP4 on disconnect');
  check('Live model pages, saved canvas prompts, model controls and manual parameters share the exact provider quote gate');
  check('Higgsfield disconnect discards a recent-video response from the previous account');
  check('A previous Higgsfield connection’s late rejection and discovery cannot affect a newly signed-in account');
  check('A rejected Higgsfield picker request clears account controls and focuses sign-in without a retry');

  const allLibraryClips = url => url.pathname === '/api/shots' && url.searchParams.get('collection') === 'all' &&
    url.searchParams.get('motion') === 'clip' && url.searchParams.get('q') === '';
  // Exercise paging over the existing real fixture clips with a smaller server page size.
  await page.route(allLibraryClips, async route => {
    const url = new URL(route.request().url());
    assert(Number(url.searchParams.get('page_size')) > 0);
    url.searchParams.set('page_size', '1');
    await route.fulfill({response: await route.fetch({url: url.href})});
  });
  try {
    await page.setViewportSize({width: 390, height: 844});
    await page.reload();
    await page.getByRole('heading', {name: 'Make the cut', exact: true}).waitFor();
    await page.getByText('Add completed MP4', {exact: true}).click();
    assert.equal(await clipSource.inputValue(), 'file');
    const openLibrary = async () => {
      await Promise.all([
        libraryResponse('all', {motion: 'clip', q: '', page: '1'}),
        clipSource.selectOption({label: 'Library clip'}),
      ]);
    };
    await openLibrary();
    const libraryClip = page.getByRole('combobox', {name: 'Library clip', exact: true});
    const librarySearch = page.getByRole('searchbox', {name: 'Search library clips', exact: true});
    const findClips = page.getByRole('button', {name: 'Search clips', exact: true});
    const attachTake = page.getByRole('button', {name: 'Link take to shot', exact: true});
    const previousClips = page.getByRole('button', {name: 'Previous clips', exact: true});
    const nextClips = page.getByRole('button', {name: 'Next clips', exact: true});
    await libraryClip.waitFor();
    assert.equal(await completedMP4.isVisible(), false);
    assert.equal(await page.getByLabel('Clip title (optional)', {exact: true}).isVisible(), false);
    assert.equal(await chosenTarget.textContent(), 'Choose a pinned shot');
    assert.equal(await takeTarget.locator('option').filter({hasText: 'Add as new shot'}).count(), 0);
    assert.equal(await takeTarget.locator('option').filter({hasText: 'Continuity'}).count(), 0);
    assert(await previousClips.isDisabled());
    await Promise.all([
      libraryResponse('all', {motion: 'clip', q: '', page: '2'}),
      nextClips.click(),
    ]);
    await page.getByText(/^Page 2 of \d+ · \d+ clips$/).waitFor();
    assert.equal(await previousClips.isEnabled(), true);
    assert.equal(await libraryClip.inputValue(), '');
    await Promise.all([
      libraryResponse('all', {motion: 'clip', q: '', page: '1'}),
      previousClips.click(),
    ]);
    await page.getByText(/^Page 1 of \d+ · \d+ clips$/).waitFor();

    const noMatch = 'missing-library-clip-fixture';
    await librarySearch.fill(noMatch);
    await Promise.all([
      libraryResponse('all', {motion: 'clip', q: noMatch, page: '1'}),
      findClips.click(),
    ]);
    await page.getByText('No matching library clips.', {exact: true}).waitFor();
    assert.equal(await libraryClip.isVisible(), false);
    assert.equal(await takeTarget.isVisible(), false);
    assert.equal(await attachTake.isVisible(), false);
    assert.equal(await nextClips.isVisible(), false);

    const catalogClips = (await api('/api/desk/state')).clips;
    await librarySearch.fill(soundShot.title);
    const [matchedClips] = await Promise.all([
      libraryResponse('all', {motion: 'clip', q: soundShot.title, page: '1'}),
      librarySearch.press('Enter'),
    ]);
    assert.deepEqual((await matchedClips.json()).shots.map(shot => shot.id), [soundShot.id]);
    await page.getByText('1 clip', {exact: true}).waitFor();
    await libraryClip.selectOption(soundShot.id);
    assert(await attachTake.isDisabled(), 'A Library clip requires an explicit pinned destination');
    await takeTarget.selectOption(plannedFrameId);
    const [attached] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === `${takeBoardPath}/attach-library-clip`),
      attachTake.click(),
    ]);
    const libraryTake = await attached.json();
    assert(attached.ok(), libraryTake.error);
    assert.deepEqual(attached.request().postDataJSON(), {
      shot_id: soundShot.id, frame_id: plannedFrameId, expected_revision: unlinkedTakeBoard.revision,
    });
    assert.equal(libraryTake.shot.id, soundShot.id);
    assert.equal(libraryTake.added, 0);
    assert.equal(libraryTake.linked, true);
    assert.deepEqual(libraryTake.board.frames, [
      {...unlinkedTakeBoard.frames[0], production_take: {shot_id: soundShot.id}}, ...unlinkedTakeBoard.frames.slice(1),
    ]);
    await page.getByText('Take linked to Planned courtyard shot.', {exact: true}).waitFor();
    await clipSource.and(page.locator('select:enabled')).waitFor();
    assert.equal(await libraryClip.inputValue(), '');
    assert.equal(await takeTarget.inputValue(), plannedFrameId);
    assert.equal(await page.getByRole('link', {name: 'Play linked take', exact: true}).getAttribute('href'), catalogClips[soundShot.id]);
    const productionTake = page.getByRole('link', {name: 'Play linked take', exact: true});
    await productionTake.click();
    await page.locator('.production-clip-return video').waitFor();
    assert.equal(await page.locator('.production-clip-return video').getAttribute('src'), catalogClips[soundShot.id]);
    await productionTake.click();
    await page.locator('.production-clip-return video').waitFor({state: 'detached'});
    assert.deepEqual((await api('/api/desk/state')).clips, catalogClips);
    assert.deepEqual((await api(takeBoardPath)).board, libraryTake.board);

    const staleSearch = url => url.pathname === '/api/shots' && url.searchParams.get('q') === noMatch;
    let releaseSearch;
    const holdSearch = new Promise(resolve => { releaseSearch = resolve; });
    await page.route(staleSearch, async route => {
      await holdSearch;
      await route.continue();
    });
    try {
      await librarySearch.fill(noMatch);
      const [pending] = await Promise.all([
        page.waitForRequest(request => staleSearch(new URL(request.url()))),
        findClips.click(),
      ]);
      await clipSource.selectOption('file');
      assert(await completedMP4.isVisible());
      assert.equal(await librarySearch.isVisible(), false);
      await openLibrary();
      await libraryClip.waitFor();
      const received = page.waitForResponse(response => response.request() === pending);
      releaseSearch();
      await (await received).finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert(await libraryClip.isVisible(), 'A late search must not replace the reopened picker');
      assert.equal(await librarySearch.inputValue(), '');
      assert.equal(await libraryClip.inputValue(), '');
    } finally {
      releaseSearch();
      await page.unroute(staleSearch);
    }
  } finally {
    await page.unroute(allLibraryClips);
    await page.setViewportSize({width: 1440, height: 1000});
  }
  check('Production searches and pages Library clips, links the original clip ID to one planned shot, and clears the selection across sources');

  const editableFrameId = 'same-reference';
  const revisedTitle = 'Revised alternate framing';
  const productionLibrary = page.getByRole('combobox', {name: 'Library clip', exact: true});
  const productionSearch = page.getByRole('searchbox', {name: 'Search library clips', exact: true});
  const linkLibraryTake = page.getByRole('button', {name: 'Link take to shot', exact: true});
  await productionSearch.fill(soundShot.title);
  await Promise.all([
    libraryResponse('all', {motion: 'clip', q: soundShot.title, page: '1'}),
    productionSearch.press('Enter'),
  ]);
  await page.getByText('1 clip', {exact: true}).waitFor();
  await productionLibrary.selectOption(soundShot.id);
  await takeTarget.selectOption(editableFrameId);

  const productionDrawer = page.locator('#right-panel');
  if (!(await productionDrawer.isVisible())) await page.locator('#open-board').click();
  await productionDrawer.locator(`.mini-frame[data-edit="${editableFrameId}"]`).click();
  const directionEditor = page.getByRole('dialog', {name: 'Shot direction', exact: true});
  await directionEditor.getByRole('textbox', {name: 'Title', exact: true}).fill(revisedTitle);
  const [editedShot] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === takeBoardPath &&
      response.request().method() === 'PUT'),
    directionEditor.getByRole('button', {name: 'Save changes', exact: true}).click(),
  ]);
  assert(editedShot.ok());
  const {board: revisedBoard} = await editedShot.json();
  await directionEditor.waitFor({state: 'hidden'});
  assert.equal(new URL(page.url()).hash, '#film');
  assert.equal(await chosenTarget.textContent(), `3. ${revisedTitle}`);
  assert.equal(await clipSource.inputValue(), 'library');
  assert.equal(await productionSearch.inputValue(), soundShot.title);
  assert.equal(await productionLibrary.inputValue(), soundShot.id);

  const [editedAttach] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === `${takeBoardPath}/attach-library-clip`),
    linkLibraryTake.click(),
  ]);
  const revisedTake = await editedAttach.json();
  assert(editedAttach.ok(), revisedTake.error);
  assert.deepEqual(editedAttach.request().postDataJSON(), {
    shot_id: soundShot.id, frame_id: editableFrameId, expected_revision: revisedBoard.revision,
  });
  await page.getByText(`Take linked to ${revisedTitle}.`, {exact: true}).waitFor();
  assert.deepEqual(revisedTake.board.frames.find(frame => frame.id === editableFrameId), {
    ...revisedBoard.frames.find(frame => frame.id === editableFrameId), production_take: {shot_id: soundShot.id},
  });

  await clipSource.and(page.locator('select:enabled')).waitFor();
  await productionLibrary.selectOption(soundShot.id);
  await productionDrawer.locator(`.mini-frame[data-edit="${editableFrameId}"]`).click();
  await directionEditor.getByRole('button', {name: 'Unpin', exact: true}).click();
  await directionEditor.waitFor({state: 'hidden'});
  assert.equal(new URL(page.url()).hash, '#film');
  assert.equal(await takeTarget.locator(`option[value="${editableFrameId}"]`).count(), 0);
  assert.equal(await takeTarget.inputValue(), '');
  assert.equal(await productionLibrary.inputValue(), soundShot.id);
  assert(await linkLibraryTake.isDisabled());
  check('Canvas drawer edits update the open Production destinations and preserve the chosen library clip and search');

  const pinLibraryClip = page.getByRole('button', {name: 'Pin clip to canvas', exact: true});
  const {board: beforeClipPin} = await api(takeBoardPath);
  const [pinnedLibraryClip] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === takeBoardPath &&
      response.request().method() === 'PUT'),
    pinLibraryClip.dragTo(productionDrawer.locator('.drawer-drop')),
  ]);
  assert(pinnedLibraryClip.ok());
  const {board: afterClipPin} = await pinnedLibraryClip.json();
  const clipPin = afterClipPin.frames.at(-1);
  assert.equal(clipPin.shot_id, soundShot.id);
  assert.deepEqual(afterClipPin.frames.slice(0, -1), beforeClipPin.frames);
  await productionDrawer.locator(`.mini-frame[data-edit="${clipPin.id}"]`).waitFor();
  assert.equal(new URL(page.url()).hash, '#film');
  assert.equal(await productionLibrary.inputValue(), soundShot.id);
  check('a selected Production library clip drags into Canvas as a separate pin');

  const pinSavePath = `**${takeBoardPath}`;
  let allowPinSave;
  const pinSaveGate = new Promise(resolve => {allowPinSave = resolve;});
  await page.route(pinSavePath, async route => {
    if (route.request().method() === 'PUT') await pinSaveGate;
    await route.continue();
  });
  const pinSaved = page.waitForResponse(response =>
    new URL(response.url()).pathname === takeBoardPath && response.request().method() === 'PUT');
  try {
    await Promise.all([
      page.waitForRequest(request => new URL(request.url()).pathname === takeBoardPath && request.method() === 'PUT'),
      pinLibraryClip.click(),
    ]);
    await productionLibrary.dispatchEvent('change');
    assert(await pinLibraryClip.isDisabled());
    assert.equal(await pinLibraryClip.getAttribute('draggable'), 'false');
    await pinLibraryClip.evaluate(button => button.click());
  } finally {
    allowPinSave();
  }
  const {board: savedOnce} = await (await pinSaved).json();
  await page.unroute(pinSavePath);
  assert.equal(savedOnce.frames.length, afterClipPin.frames.length + 1);
  assert.equal(savedOnce.frames.at(-1).shot_id, soundShot.id);
  await productionDrawer.locator(`.mini-frame[data-edit="${savedOnce.frames.at(-1).id}"]`).waitFor();
  await pinLibraryClip.and(page.locator('button:enabled')).waitFor();
  check('the Production pin action stays disabled and non-draggable through a delayed save and control refresh');

  const timedClip = path.join(fixture, '100-frame-source.mp4');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=24',
    '-frames:v', '100', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', timedClip]);
  await page.getByRole('link', {name: 'Canvas', exact: true}).click();
  const priorCanvasHeading = page.locator('#main').getByRole('heading', {name: takeBoard.title, exact: true});
  await priorCanvasHeading.waitFor();
  const projectsWereOpen = await projects.isVisible();
  if (projectsWereOpen) await projects.getByRole('button', {name: 'Close projects', exact: true}).click();
  await projects.waitFor({state: 'hidden'});
  const priorStage = await page.locator('#main .stage').elementHandle();

  const {token: importToken} = await (await page.request.get(origin + '/api/session')).json();
  const importedTimingProject = await page.request.post(origin + '/api/studio/import', {
    headers: {'X-Director-Token': importToken}, data: {board: {title: 'Exact take edit check'}},
  });
  assert(importedTimingProject.ok(), await importedTimingProject.text());
  const {board: timingBoard} = await importedTimingProject.json();
  const timingBoardPath = `/api/studio/boards/${timingBoard.id}`;
  const {board: measuredBoard} = await api(timingBoardPath + '/import-clip', {
    title: 'Measured 100-frame take', video_base64: fs.readFileSync(timedClip).toString('base64'),
  });
  const measuredPin = measuredBoard.frames[0];
  assert.equal(measuredPin.duration, 100 / 24);
  Object.assign(measuredPin, {x: -75.375, y: 50.625});
  measuredBoard.frames.push({id: 'one-second-pin', shot_id: soundShot.id, title: 'One-second take', duration: 1});
  const {board: beforeTimingEdit} = await api(timingBoardPath, {board: measuredBoard, expected_revision: measuredBoard.revision}, 'PUT');

  const timingProject = projects.getByRole('button', {name: timingBoard.title, exact: true});
  await projectsToggle.click();
  await timingProject.waitFor();
  assert(await priorStage.evaluate(element => element.isConnected), 'Opening Projects must keep the active canvas mounted');
  assert(await priorCanvasHeading.isVisible(), 'Opening Projects must keep the prior project active');
  await projects.locator(`[data-project="${takeBoard.id}"].chosen`).waitFor();
  await timingProject.click();
  await page.locator('#main').getByRole('heading', {name: timingBoard.title, exact: true}).waitFor();
  await page.locator(`#main .stage [data-frame="${measuredPin.id}"]`).getByText(`01 / ${measuredPin.title}`, {exact: true}).waitFor();
  check('opening Projects finds a project imported by another client and keeps the current canvas until selection');

  await page.getByRole('button', {name: 'Sequence', exact: true}).click();
  await page.locator(`#main .sequence [data-edit="${measuredPin.id}"]`).click();
  assert.equal(Number(await directionEditor.getByLabel('Duration (seconds)', {exact: true}).inputValue()), measuredPin.duration);
  assert.equal(Number(await directionEditor.getByLabel('Canvas X', {exact: true}).inputValue()), measuredPin.x);
  assert.equal(Number(await directionEditor.getByLabel('Canvas Y', {exact: true}).inputValue()), measuredPin.y);
  await directionEditor.getByText('Play pinned clip', {exact: true}).waitFor();
  const timingNote = 'Hold the exact imported take after the opening shot.';
  await directionEditor.getByRole('textbox', {name: 'Direction', exact: true}).fill(timingNote);
  await directionEditor.getByLabel('Sequence position', {exact: true}).fill('2');
  assert(await directionEditor.locator('form').evaluate(form => form.checkValidity()),
    'The Canvas editor must accept the saved measured duration and signed fractional coordinates');
  await directionEditor.getByRole('button', {name: 'Save changes', exact: true}).click();
  await directionEditor.waitFor({state: 'hidden'});
  const {board: afterTimingEdit} = await api(timingBoardPath);
  assert.deepEqual(afterTimingEdit.frames, [beforeTimingEdit.frames[1], {...measuredPin, notes: timingNote}]);

  await page.getByRole('button', {name: 'Produce film', exact: true}).click();
  await localRender.click();
  const timingManifestLink = page.getByRole('link', {name: 'Render manifest', exact: true});
  await timingManifestLink.waitFor({timeout: 60000});
  const timingManifest = await (await page.request.get(origin + await timingManifestLink.getAttribute('href'))).json();
  assert.equal(timingManifest.fps, 24);
  assert.equal(timingManifest.video_frames, 124);
  assert.equal(timingManifest.duration, 124 / 24);
  assert.deepEqual(timingManifest.board.frames, afterTimingEdit.frames);
  const timingDownloadLink = await page.getByRole('link', {name: 'Download MP4', exact: true}).getAttribute('href');
  const timingFilmBytes = await (await page.request.get(origin + timingDownloadLink)).body();
  assert.equal(createHash('sha256').update(timingFilmBytes).digest('hex'), timingManifest.sha256);
  const timingFilmFile = path.join(fixture, 'exact-take-film.mp4');
  fs.writeFileSync(timingFilmFile, timingFilmBytes);
  const frameChecks = execFileSync(renderer, ['-v', 'error', '-i', timingFilmFile, '-map', '0:v:0',
    '-f', 'framecrc', 'pipe:1'], {encoding: 'ascii'});
  assert.equal(frameChecks.split(/\r?\n/).filter(line => /^0,/.test(line)).length, 124);
  check('Canvas direction and sequence edits retain signed fractional placement and a measured 100-frame take in an exact 124-frame film');

  if (!(await productionDrawer.isVisible())) await page.locator('#open-board').click();
  const timingTile = productionDrawer.locator(`.mini-frame[data-edit="${measuredPin.id}"]`);
  await timingTile.click();
  const frameInput = directionEditor.getByLabel('Frames at 24 fps', {exact: true});
  const secondsInput = directionEditor.getByLabel('Duration (seconds)', {exact: true});
  const saveTiming = directionEditor.getByRole('button', {name: 'Save changes', exact: true});
  assert.equal(await frameInput.getAttribute('name'), 'frames');
  assert.equal(await frameInput.inputValue(), '100');
  const {board: beforeInvalidEdit} = await api(timingBoardPath);
  assert.deepEqual(beforeInvalidEdit.frames, afterTimingEdit.frames);
  await frameInput.fill('65.5');
  assert(await frameInput.evaluate(input => input.validity.stepMismatch), 'Fractional frame counts must be rejected');
  await saveTiming.click();
  assert(await directionEditor.isVisible());
  assert.deepEqual((await api(timingBoardPath)).board, beforeInvalidEdit);

  await frameInput.fill('1');
  assert.equal(Number(await secondsInput.inputValue()), 1 / 24);
  assert(await directionEditor.locator('form').evaluate(form => form.checkValidity()), 'One frame must be a valid shot duration');
  await saveTiming.click();
  await directionEditor.waitFor({state: 'hidden'});
  const {board: afterOneFrame} = await api(timingBoardPath);
  assert.equal(afterOneFrame.frames[1].duration, 1 / 24);

  await timingTile.click();
  await frameInput.fill('65');
  await saveTiming.click();
  await directionEditor.waitFor({state: 'hidden'});
  const {board: afterFrameCount} = await api(timingBoardPath);
  assert.deepEqual(afterFrameCount.frames, [afterTimingEdit.frames[0], {...afterTimingEdit.frames[1], duration: 65 / 24}]);
  await timingTile.getByText('02 / 2.708s', {exact: true}).waitFor();
  await productionDrawer.getByText('2 pinned / 3.708 s · 89 frames', {exact: true}).waitFor();

  await timingTile.click();
  assert.equal(await frameInput.inputValue(), '65');
  assert.equal(Number(await secondsInput.inputValue()), 65 / 24);
  const timedShotTitle = 'Measured take, trimmed to 65 frames';
  const timedShotNotes = 'Hold this cut while revising direction.';
  await directionEditor.getByLabel('Title', {exact: true}).fill(timedShotTitle);
  await directionEditor.getByRole('textbox', {name: 'Direction', exact: true}).fill(timedShotNotes);
  await saveTiming.click();
  await directionEditor.waitFor({state: 'hidden'});
  const {board: afterDirectionEdit} = await api(timingBoardPath);
  assert.deepEqual(afterDirectionEdit.frames, [afterFrameCount.frames[0], {
    ...afterFrameCount.frames[1], title: timedShotTitle, notes: timedShotNotes,
  }]);
  await timingTile.getByText('02 / 2.708s', {exact: true}).waitFor();
  check('shot direction accepts whole frames at 24 fps, shows precise timing and preserves the duration when saving other edits');

  if (!(await projects.isVisible())) await projectsToggle.click();
  await takeProject.click();
  await projects.locator(`[data-project="${takeBoard.id}"].chosen`).waitFor();
  if (!projectsWereOpen) await projects.getByRole('button', {name: 'Close projects', exact: true}).click();

  await page.goto(origin + '/#feeds');
  const pairHelp = inboxStatus.locator('details').filter({hasText: 'How to pair a still and clip'});
  await pairHelp.getByText('How to pair a still and clip', {exact: true}).click();
  await pairHelp.getByText('Film_AB12CD34.jpg', {exact: true}).waitFor();
  for (const width of [390, 1440]) {
    await page.setViewportSize({width, height: 844});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  const pairStem = path.join(inbox, 'Camera test_PAIR3456');
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=24:duration=1',
    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', pairStem + '.mp4']);
  execFileSync(renderer, ['-v', 'error', '-nostdin', '-ss', '0.5', '-i', pairStem + '.mp4',
    '-frames:v', '1', '-q:v', '2', pairStem + '.jpg']);
  const [pairResponse] = await Promise.all([
    page.waitForResponse(response => response.url() === processUrl),
    processInbox.press('Enter'),
  ]);
  assert(pairResponse.ok(), await pairResponse.text());
  const pairResult = await pairResponse.json();
  // The 15-second scheduler may pick up this pair before the manual request.
  if (pairResult.shotdeck_inbox?.processed_pairs) {
    await page.locator('#inbox-process-status').filter({hasText: 'Verified 1 motion pair.'}).waitFor();
  } else if (pairResult.status === 'already_running') {
    const pairDeadline = Date.now() + 20000;
    let saved = false;
    while (!saved && Date.now() < pairDeadline) {
      saved = (await api('/api/shots?collection=shotdeck&motion=matched')).shots.some(s => s.shotdeck_id === 'PAIR3456');
      if (!saved) await delay(250);
    }
    assert(saved, 'Scheduled inbox processing should commit the pair before reloading');
    await page.reload();
  }
  await page.getByRole('link', {name: 'View stills with matching clips'}).waitFor();
  await page.getByRole('link', {name: 'View stills with matching clips'}).click();
  const verifiedPair = (await api('/api/shots?collection=shotdeck&motion=matched')).shots.find(s => s.shotdeck_id === 'PAIR3456');
  assert(verifiedPair);
  await cardFor(verifiedPair).getByRole('button', {name: /^Inspect /}).click();
  await inspector.getByRole('button', {name: 'Show clip', exact: true}).click();
  const pairVideo = inspector.locator('.inspection-media video');
  await page.waitForFunction(() => document.querySelector('dialog video')?.videoWidth === 320);
  assert.equal(await pairVideo.evaluate(element => element.currentTime), 0);
  await inspector.getByRole('button', {name: 'Show still', exact: true}).click();
  await inspector.locator('.inspection-media img').waitFor();
  const findPairFrame = inspector.getByRole('button', {name: 'Find frame in clip', exact: true});
  const frameLookup = '**/api/desk/matched-frame';
  const missingFrame = 'No reliable matching frame was found in this clip.';
  await page.route(frameLookup, route => route.fulfill({status: 422, json: {error: missingFrame}}), {times: 1});
  await findPairFrame.click();
  await inspector.getByRole('status').filter({hasText: missingFrame}).waitFor();
  assert.equal(await pairVideo.count(), 0);
  const frameResult = inspector.getByRole('status').filter({hasText: 'Local frame 13 of 24 · starts at 0.500 s'});
  await findPairFrame.click();
  await frameResult.waitFor();
  assert(await pairVideo.evaluate(element => {
    return element?.paused && !element.seeking && element.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
      element.currentTime >= 0.5 && element.currentTime < 13 / 24;
  }));
  await findPairFrame.click();
  await frameResult.waitFor();
  await pairVideo.evaluate(element => { element.currentTime = 0.125; });
  await frameResult.waitFor({state: 'hidden'});

  let releaseFrameLookup, recordFrameLookup;
  const frameLookupHeld = new Promise(resolve => { releaseFrameLookup = resolve; });
  const frameLookupStarted = new Promise(resolve => { recordFrameLookup = resolve; });
  await page.route(frameLookup, async route => {
    recordFrameLookup();
    await frameLookupHeld;
    await route.fulfill({json: {frame_index: 12, seconds: 25 / 48, starts_at: 0.5, frame_count: 24}});
  }, {times: 1});
  await findPairFrame.click();
  await frameLookupStarted;
  const lateFrameResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/desk/matched-frame');
  try {
    await inspector.getByRole('button', {name: 'Show still', exact: true}).click();
  } finally {
    releaseFrameLookup();
  }
  await (await lateFrameResponse).finished();
  await inspector.locator('.inspection-media img').waitFor();
  assert.equal(await frameResult.count(), 0);
  assert.equal(await findPairFrame.isEnabled(), true);
  await page.locator('#close-dialog').click();
  check('a JPEG and MP4 pair previews normally, finds local frame 13 after a retry, and clears the result on scrub or return to still');

  await page.locator('#nav [href="#arrivals"]').click();
  await page.locator('.arrival-frame').first().waitFor();
  await page.locator('#arrivals-tab-unread').click();
  await page.locator('#arrivals-panel[aria-busy="false"] .arrival-read-toggle').first().waitFor();
  const beforeSingle = await api('/api/shotdeck/arrivals?limit=0');
  const singleJpeg = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 100;
    canvas.height = 56;
    canvas.getContext('2d').fillRect(4, 8, 60, 21);
    return canvas.toDataURL('image/jpeg').split(',')[1];
  }), 'base64');
  const singleFile = path.join(inbox, 'Arrival_TEST2026.jpg');
  fs.writeFileSync(singleFile + '.metadata.json', JSON.stringify({
    original_sha256: createHash('sha256').update(singleJpeg).digest('hex'),
    source_url: 'https://shotdeck.com/shots?shotId=TEST2026',
    shot_size: 'Close-up', title: 'Arrival during review',
  }));
  fs.writeFileSync(singleFile, singleJpeg);
  await api('/api/shotdeck/inbox/process', {});
  await page.clock.fastForward(31000);
  await page.locator('#arrivals-refresh').waitFor();
  await page.locator('#arrivals-mark-all').click();
  await page.locator('#nav [href="#arrivals"][aria-label="Arrivals, 1 unread"]').waitFor();
  assert.equal((await api('/api/shotdeck/arrivals?limit=0')).total, beforeSingle.total + 1);
  await page.locator('#arrivals-refresh').click();
  const singleCard = page.locator('.arrival-card').filter({hasText: 'Arrival during review'});
  await singleCard.getByText('Close-up', {exact:true}).waitFor();
  assert.equal(await page.locator('.arrival-card').count(), 1);
  const singleId = await singleCard.locator('.arrival-frame').getAttribute('data-shot-id');
  assert.deepEqual(await (await page.request.get(origin + '/media/' + singleId)).body(), singleJpeg);
  await singleCard.locator('.arrival-read-toggle').click();
  await page.locator('#nav [href="#arrivals"][aria-label="Arrivals"]').waitFor();
  await page.locator('#arrivals-tab-all').click();
  await singleCard.locator('.arrival-read-toggle').click();
  await page.locator('#nav [href="#arrivals"][aria-label="Arrivals, 1 unread"]').waitFor();
  await singleCard.locator('.arrival-frame').click();
  await page.locator('dialog[open] img.detail-image[src="/media/' + singleId + '"]').waitFor();
  await page.locator('#close-dialog').click();
  check('unread review preserves a concurrent verified JPEG import, read toggles and exact inspector media');

  await page.locator('.arrivals-links [href="#library?collection=shotdeck"]').click();
  await page.locator('#import-deck').click();
  await fileInput.setInputFiles([
    {name:'Arrival_TEST2026.jpg',mimeType:'image/jpeg',buffer:singleJpeg},
    {name:'other.zip',mimeType:'application/zip',buffer:fs.readFileSync(deck)},
  ]);
  const [jpegUpload] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/shotdeck/import-jpeg'),
    page.getByRole('button', {name:'Import 2 files', exact:true}).click(),
  ]);
  assert.equal(jpegUpload.status(),201);
  assert.deepEqual((await jpegUpload.json()).ids, [singleId]);
  await page.locator('#dialog').waitFor({state:'hidden'});
  assert.equal((await api('/api/shotdeck/arrivals?limit=0')).unread, 1);
  check('selecting original JPEGs alongside deck ZIPs preserves existing imports and read history');

  const timelineFilm = 'Shot time fixture';
  const timelineImages = await page.evaluate(() => Array.from({length: 25}, (_, index) => {
    const canvas = document.createElement('canvas');
    canvas.width = 94;
    canvas.height = 62;
    const drawing = canvas.getContext('2d');
    drawing.fillStyle = `rgb(${index * 9}, 42, 161)`;
    drawing.fillRect(0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg').split(',')[1];
  }));
  const timelineDeck = path.join(fixture, 'shot-time-fixture.zip');
  const timelineMetadata = Object.fromEntries(timelineImages.map((image, index) => {
    const digest = createHash('sha256').update(Buffer.from(image, 'base64')).digest('hex');
    const id = String(index).padStart(4, '0');
    const observation = [{source_timecode: '00:01:03'}, {source_timecode: '00:01:02:12', source_timecode_fps: 24}][index];
    return [digest, {film: timelineFilm, source_url: `https://shotdeck.com/shots?shotId=TIME${id}`, ...observation}];
  }));
  writeDeck(timelineDeck, timelineImages, 'Chronology frame');
  const watchedTimeline = path.join(inbox, path.basename(timelineDeck));
  fs.writeFileSync(watchedTimeline + '.metadata.json', JSON.stringify(timelineMetadata));
  fs.renameSync(timelineDeck, watchedTimeline);
  await api('/api/shotdeck/inbox/process', {});
  const timelineQuery = new URLSearchParams({collection: 'shotdeck', film: timelineFilm});
  const timelineDeadline = Date.now() + 20000;
  let timelineCount = 0;
  while (timelineCount < timelineImages.length && Date.now() < timelineDeadline) {
    timelineCount = (await api('/api/shots?' + timelineQuery)).total;
    if (timelineCount < timelineImages.length) await delay(250);
  }
  assert.equal(timelineCount, timelineImages.length);

  await page.goto(origin + '/#library?' + timelineQuery);
  const timelineSort = page.getByRole('combobox', {name: 'Sort shots', exact: true});
  const timingLabels = page.locator('.shot-card-timecode');
  await page.getByText('Page 1 of 2', {exact: true}).waitFor();
  assert.equal(await timingLabels.count(), 0);
  const sortedTimelineResponse = pageNumber => libraryResponse('shotdeck', {film: [timelineFilm], sort: 'shot_time', page: String(pageNumber)});
  await Promise.all([sortedTimelineResponse(1), timelineSort.selectOption({label: 'Shot time'})]);
  await timingLabels.first().waitFor();
  assert.deepEqual(await timingLabels.allTextContents(), ['Source timecode 00:01:02:12', 'Source timecode 00:01:03']);
  await Promise.all([sortedTimelineResponse(2), page.getByRole('button', {name: 'Next', exact: true}).click()]);
  await page.getByText('Page 2 of 2', {exact: true}).waitFor();
  assert.equal(await timingLabels.count(), 0);
  await Promise.all([sortedTimelineResponse(2), page.reload()]);
  await page.getByText('Page 2 of 2', {exact: true}).waitFor();
  assert.equal(await timelineSort.inputValue(), 'shot_time');
  await Promise.all([sortedTimelineResponse(1), page.getByRole('button', {name: 'Previous', exact: true}).click()]);
  await timingLabels.first().waitFor();
  assert.deepEqual(await timingLabels.allTextContents(), ['Source timecode 00:01:02:12', 'Source timecode 00:01:03']);
  check('a ShotDeck title sorts observed source timecodes before untimed stills, retains page and sort on reload, and only shows timecodes in Shot time');

  await page.goto(origin + '/#feeds');
  await filenameImports.waitFor();
  const originalFilenameJpeg = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 121;
    canvas.height = 64;
    const drawing = canvas.getContext('2d');
    drawing.fillStyle = '#3668a0';
    drawing.fillRect(12, 12, 97, 40);
    return canvas.toDataURL('image/jpeg').split(',')[1];
  }), 'base64');
  const originalFilenamePath = path.join(inbox, 'Filename fixture_FNAME001.jpg');
  fs.writeFileSync(originalFilenamePath, originalFilenameJpeg);
  const findFilenameImport = async () => (await api('/api/shots?collection=shotdeck&q=Filename+fixture')).shots
    .find(shot => shot.shotdeck_id === 'FNAME001');
  await api('/api/shotdeck/inbox/process', {});
  assert.equal(await findFilenameImport(), undefined);

  async function toggleFilenameImport() {
    await inboxStatus.locator('#inbox-filename-imports:enabled').waitFor();
    const [response] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === '/api/shotdeck/inbox/options'),
      filenameImports.press('Space'),
    ]);
    return response;
  }
  const initialOptions = (await api('/api/sources')).shotdeck_inbox;
  const enabledFilenameImport = await toggleFilenameImport();
  assert(enabledFilenameImport.ok(), await enabledFilenameImport.text());
  assert.deepEqual(enabledFilenameImport.request().postDataJSON(), {filename_imports: true, folder_token: initialOptions.folder_token});
  await inboxStatus.getByText('Filename import is on. Select Process inbox to start now.', {exact: true}).waitFor();
  assert.equal(await filenameImports.evaluate(checkbox => document.activeElement === checkbox), true);
  await page.reload();
  await filenameImports.waitFor();
  assert.equal(await filenameImports.isChecked(), true);
  fs.copyFileSync(toneClip, path.join(inbox, 'Pending still_WAIT0001.mp4'));
  await processInbox.press('Enter');
  const filenameDeadline = Date.now() + 20000;
  let filenameShot;
  while (!filenameShot && Date.now() < filenameDeadline) {
    filenameShot = await findFilenameImport();
    if (!filenameShot) await delay(250);
  }
  assert(filenameShot, 'Opting in should import an original JPEG already in the chosen folder');
  assert.deepEqual(await (await page.request.get(origin + '/media/' + filenameShot.id)).body(), originalFilenameJpeg);
  const waitingForStill = inboxStatus.getByText('1 clip is waiting for a matching still.', {exact: false});
  await processInbox.and(page.locator('button:enabled')).waitFor();
  if (!await waitingForStill.isVisible()) await processInbox.press('Enter');
  await waitingForStill.waitFor();
  const disabledFilenameImport = await toggleFilenameImport();
  assert(disabledFilenameImport.ok(), await disabledFilenameImport.text());
  await inboxStatus.getByText('Filename import is off.', {exact: true}).waitFor();
  const enabledAgain = await toggleFilenameImport();
  assert(enabledAgain.ok(), await enabledAgain.text());
  await inboxStatus.getByText('Filename import is on. Select Process inbox to start now.', {exact: true}).waitFor();
  check('Shot sources opts in an existing original JPEG, restores the setting after reload, and turns it back off by keyboard');

  const nextInbox = path.join(fixture, 'Another ShotDeck folder');
  fs.mkdirSync(nextInbox);
  const folderDeadline = Date.now() + 20000;
  for (;;) {
    try {
      execFileSync(python, ['desktop_launcher.py', '--set-shotdeck-inbox', nextInbox, '--data-dir', workspace], {cwd: root, stdio: 'pipe'});
      break;
    } catch (error) {
      if (Date.now() >= folderDeadline || !String(error.stderr).includes('refresh to finish')) throw error;
      await delay(250);
    }
  }
  const staleFilenameImport = await toggleFilenameImport();
  assert.equal(staleFilenameImport.status(), 400);
  await inboxStatus.getByText('Another ShotDeck folder', {exact: true}).waitFor();
  await inboxStatus.getByText('The inbox changed. Review the current folder and try again.', {exact: true}).waitFor();
  assert.equal(await filenameImports.isChecked(), false);
  assert.deepEqual(fs.readFileSync(originalFilenamePath), originalFilenameJpeg);
  check('changing the desktop inbox resets filename import, displays the current folder after a stale change, and preserves the original JPEG');

  const downloadFolder = path.join(fixture, 'Downloads & exports');
  fs.mkdirSync(downloadFolder);
  await inboxStatus.getByText('Import deck ZIPs from your downloads folder').waitFor();
  const configureDownloads = async (...args) => {
    const deadline = Date.now() + 20000;
    for (;;) {
      try {
        execFileSync(python, ['desktop_launcher.py', ...args, '--data-dir', workspace], {cwd: root, stdio: 'pipe'});
        return;
      } catch (error) {
        if (Date.now() >= deadline || !String(error.stderr).includes('refresh to finish')) throw error;
        await delay(250);
      }
    }
  };
  const draftFeed = page.locator('#add-feed input[name="name"]');
  await draftFeed.fill('Keep this unsaved source');
  await configureDownloads('--watch-shotdeck-zips', downloadFolder);
  await page.clock.fastForward(16000);
  const downloaded = inboxStatus.getByRole('group', {name: 'Downloaded deck ZIPs'});
  await downloaded.getByText('Downloads & exports', {exact: true}).waitFor();
  assert.equal(await draftFeed.inputValue(), 'Keep this unsaved source');
  assert(!(await downloaded.textContent()).includes(fixture));
  const zipName = '1234567~1700000000_abcdef12_Test_Deck.zip';
  fs.writeFileSync(path.join(downloadFolder, 'unrelated.zip'), 'leave this alone');
  execFileSync(python, ['-c', [
    'import base64, sys, zipfile',
    'with zipfile.ZipFile(sys.argv[1], "w") as deck:',
    '    deck.writestr("01 - Film.jpg",base64.b64decode(sys.stdin.read()))'
  ].join('\n'), path.join(downloadFolder, zipName)], {input: fixtureImages[0]});
  const beforeWatch = (await api('/api/shotdeck/status')).total;
  await api('/api/shotdeck/inbox/process', {});
  await page.clock.fastForward(16000);
  await downloaded.getByText(/1 ZIP processed/).waitFor();
  assert(!/awaiting retry/.test(await downloaded.innerText()));
  assert.equal((await api('/api/shotdeck/status')).total, beforeWatch);
  const namedDeck = 'City & Light — Dailies.zip';
  const namedFile = path.join(downloadFolder, namedDeck);
  fs.copyFileSync(path.join(downloadFolder, zipName), namedFile);
  await configureDownloads('--follow-shotdeck-zip', namedFile);
  await page.clock.fastForward(16000);
  const followed = downloaded.getByRole('list', {name: 'Followed ZIPs'});
  await followed.getByText(namedDeck, {exact: true}).waitFor();
  assert(!(await downloaded.textContent()).includes(fixture));
  assert(!(await downloaded.textContent()).includes('unrelated.zip'));
  fs.copyFileSync(namedFile, path.join(downloadFolder, 'City & Light — Dailies (1).zip'));
  await api('/api/shotdeck/inbox/process', {});
  await page.clock.fastForward(16000);
  await downloaded.getByText(/3 ZIPs processed/).waitFor();
  assert.equal((await api('/api/shotdeck/status')).total, beforeWatch);
  await configureDownloads('--forget-shotdeck-zip', namedDeck);
  await page.clock.fastForward(16000);
  await followed.waitFor({state: 'detached'});
  assert.equal(await draftFeed.inputValue(), 'Keep this unsaved source');
  assert(fs.existsSync(namedFile));
  check('a selected plain deck and its numbered copy refresh in place and stop following without affecting the source form');
  await configureDownloads('--stop-watching-shotdeck-zips');
  await page.clock.fastForward(16000);
  await inboxStatus.getByText('Import deck ZIPs from your downloads folder').waitFor();
  assert.equal(await draftFeed.inputValue(), 'Keep this unsaved source');
  assert.equal(await downloaded.count(), 0);
  assert(fs.existsSync(path.join(downloadFolder, zipName)));
  check('desktop ZIP watch coexists with the inbox, deduplicates downloads, and stops without moving files');

  await testClipContentSearch();
  await testTuesdayDropsTitles();
  await finish();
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
