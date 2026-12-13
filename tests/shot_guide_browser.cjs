/* Isolated server and real reference index. PLAYWRIGHT_MODULE and BROWSER_EXECUTABLE match browser_smoke.cjs. */
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {existsSync} = require('node:fs');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');

const root = path.resolve(__dirname, '..');
const server = spawn(process.env.PYTHON || 'python', ['-B', '-c', [
  'import base64, json, sys',
  'from director.server import LocalServer',
  'from pathlib import Path',
  'from tempfile import TemporaryDirectory',
  'from threading import Thread',
  'sys.path.insert(0, "tests")',
  'from media_fixtures import PATTERN_JPEG',
  'with TemporaryDirectory(prefix="director-shot-guide-") as fixture:',
  '    with LocalServer(0, str(Path(fixture) / "workspace"), False) as server:',
  '        new_board = server.studio.handle("GET", "/api/studio/boards")["boards"][0]',
  '        server.studio.handle("POST", "/api/studio/boards/" + new_board["id"] + "/lifecycle", {"status": "archived", "expected_revision": new_board["revision"]})',
  '        shot = server.catalog.import_shot({"title": "Lantern table", "film": "Night crossing", "shot_size": "Close-up", "lighting": "Practical lantern", "description": "Motivated lighting on a close-up. Match the reverse angle.", "image_base64": base64.b64encode(PATTERN_JPEG).decode()})',
  '        sources = Path(fixture) / "13_Cinematography_and_Production"',
  '        sources.mkdir()',
  '        reference = sources / "Lantern lighting notes.md"',
  '        hit = "[Lantern table](/media/" + shot["id"] + "). PRIVATE_EXCERPT Match the practical lantern across the reverse angle. A <script> tag is text."',
  '        text = chr(10).join(["# Motivated lighting for a lantern"] + ["Background context. " + "x" * 980] * 90 + [hit] + ["Remaining context."] * 90)',
  '        reference.write_text(text, encoding="utf-8")',
  '        assert server.knowledge.import_sources([sources])["ok"]',
  '        Thread(target=server.serve_forever, daemon=True).start()',
  '        print(json.dumps({"origin": server.origin, "shotId": shot["id"]}), flush=True)',
  '        try: input()',
  '        finally: server.shutdown()',
].join('\n')], {cwd: root, stdio: ['pipe', 'pipe', 'inherit']});
const exited = once(server, 'exit');
const output = createInterface({input: server.stdout});
const ready = once(output, 'line', {signal: AbortSignal.timeout(15000)});
const button = (scope, name) => scope.getByRole('button', {name, exact: true});

let browser;
(async () => {
  const [line] = await Promise.race([ready, exited.then(([code]) => {
    throw Error(`Director exited before the fixture was ready (${code}).`);
  })]);
  output.close();
  const {origin, shotId} = JSON.parse(line);
  const windowsChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  browser = await chromium.launch({headless: true, executablePath: process.env.BROWSER_EXECUTABLE ||
    (process.platform === 'win32' && existsSync(windowsChrome) ? windowsChrome : undefined)});
  const context = await browser.newContext({viewport: {width: 1400, height: 960}});
  const errors = [];
  const outbound = [];
  const messages = [];
  const documentRequests = [];
  const relevance = [];
  let failNextLookup = false;
  context.on('page', page => page.on('pageerror', error => errors.push(error.message)));
  await context.route('**/*', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) {
      outbound.push(url.origin);
      return route.abort();
    }
    if (url.pathname === '/api/knowledge/relevance') {
      relevance.push(request.postDataJSON());
      if (failNextLookup) {
        failNextLookup = false;
        return route.fulfill({status: 503, json: {error: 'Fixture interruption'}});
      }
    }
    if (url.pathname.startsWith('/api/knowledge/documents/')) documentRequests.push(url.search);
    if (url.pathname.startsWith('/api/chat/') && request.method() === 'POST') {
      const input = request.postDataJSON();
      messages.push(input);
      return route.fulfill({json: {turns: [{question: input.question, host: input.host, answer: 'Fixture reply'}]}});
    }
    return route.continue();
  });

  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const api = (endpoint, payload) => page.evaluate(async ({endpoint, payload}) => {
    const {api} = await import('/ui.js');
    return api(endpoint, payload);
  }, {endpoint, payload});
  const dialog = page.getByRole('dialog');
  const openShot = async () => {
    const item = page.locator(`[data-shot="${shotId}"] .still [data-inspect]`);
    try {
      await item.click();
    } catch (error) {
      throw Error(`${error.message}\n${await page.locator('body').innerText()}\n${errors.join('\n')}`);
    }
  };
  const guide = dialog.locator('.shot-guide');
  const guideToggle = guide.locator('summary');
  const source = guide.getByRole('link', {name: 'Motivated lighting for a lantern', exact: true}).first();
  const draft = page.locator('#left-panel [name=message]');
  const skills = page.locator('#left-panel [name=skill]');
  const privateDraft = guide.getByRole('button', {name: /Draft in AI chat using .+ \(private\)/}).first();
  const bundledDraft = guide.getByRole('button', {name: /Draft in AI chat using .+ \(bundled\)/}).first();

  await page.goto(origin + '/#library?collection=all');
  await openShot();
  assert.equal(relevance.length, 0, 'Opening a still makes no relevance request');
  await guideToggle.focus();
  failNextLookup = true;
  await guideToggle.press('Enter');
  await button(guide, 'Try again').click();
  await source.waitFor();
  assert.equal(relevance.length, 2);
  assert.equal(relevance.at(-1).shot.id, shotId);
  assert.match(await guide.innerText(), /PRIVATE_EXCERPT/);
  assert(await privateDraft.isDisabled(), 'No active project disables the private draft action');
  assert.equal(await guide.locator('script').count(), 0, 'Source excerpts are rendered as text');
  assert.equal(await source.getAttribute('target'), '_blank');
  const [reference] = await Promise.all([context.waitForEvent('page'), source.click()]);
  const marker = reference.locator('.knowledge-passage mark');
  await marker.waitFor();
  assert.equal(await marker.getAttribute('data-line'), '92');
  assert.match(await marker.textContent(), /PRIVATE_EXCERPT/);
  assert.equal(documentRequests.at(-1), '?line=92');
  assert(await dialog.isVisible(), 'Opening a source preserves the active inspector');
  await marker.getByRole('link', {name: 'Lantern table', exact: true}).click();
  const referenceInspector = reference.getByRole('dialog', {name: 'Lantern table'});
  await referenceInspector.waitFor();
  await button(referenceInspector, 'Close').click();
  await button(reference, 'Read full document').click();
  await reference.locator('mark[data-line="92"]').getByRole('link', {name: 'Lantern table', exact: true}).waitFor();
  assert.equal(await reference.getByLabel('Jump to document page').inputValue(), '2', 'Full original opens on the cited page');
  assert.equal(documentRequests.at(-1), '');
  await reference.close();
  await button(dialog, 'Close').click();

  const {board} = await api('/api/studio/boards', {title: 'Night crossing project'});
  await page.evaluate(id => localStorage.setItem('director.project', id), board.id);
  await page.reload();
  await button(page, 'AI chat').click();
  await draft.fill('My earlier draft.');
  await button(page.locator('#left-panel'), 'Close chat').click();
  await openShot();
  await guideToggle.click();
  await privateDraft.waitFor();
  if (process.env.DIRECTOR_GUIDE_OUTPUT) {
    await guide.evaluate(el => el.scrollIntoView({block: 'center'}));
    await page.screenshot({path: path.join(process.env.DIRECTOR_GUIDE_OUTPUT, 'shot-guide-desktop.png')});
  }
  await privateDraft.click();
  await draft.waitFor();
  assert.equal(await dialog.isVisible(), false);
  assert(await draft.evaluate(el => document.activeElement === el), 'Draft handoff focuses chat');
  assert.match(await draft.inputValue(), /^My earlier draft\.\n\nApply .+ to “[^”]*Lantern table”\./);
  assert.match(await draft.inputValue(), /Lighting — Practical lantern/);
  assert.doesNotMatch(await draft.inputValue(), /PRIVATE_EXCERPT|\/media\//);
  assert.equal(messages.length, 0, 'Preparing a draft makes no send request');
  const consent = page.getByRole('checkbox', {name: 'Share this private skill’s instructions with the selected host'});
  await consent.waitFor();
  assert(await consent.evaluate(el => el.required && !el.checked));
  const privateSkill = await skills.inputValue();
  const send = button(page.locator('#left-panel'), 'Send');
  await send.click();
  assert.equal(messages.length, 0, 'Send is blocked until private-skill consent is checked');
  await consent.check();
  await send.click();
  await page.getByText('Fixture reply', {exact: true}).waitFor();
  assert.equal(messages.length, 1);
  assert.equal(messages[0].skill, privateSkill);
  assert.equal(messages[0].confirm_private_skill, true);
  assert.doesNotMatch(JSON.stringify(messages[0]), /PRIVATE_EXCERPT/);

  await button(page.locator('#left-panel'), 'Close chat').click();
  await openShot();
  await button(dialog, 'Pin to canvas').click();
  await button(page.locator('#right-panel'), 'Open full canvas').click();
  await button(page.locator('#right-panel'), 'Close canvas').click();
  await page.locator('.stage-frame').click();
  const direction = dialog.getByLabel('Direction', {exact: true});
  const title = dialog.getByLabel('Title', {exact: true});
  await guideToggle.click();
  await bundledDraft.waitFor();
  await direction.fill('Unfinished note about the practical lantern.');
  await title.fill('Revised lantern table');
  await guideToggle.click();
  await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/knowledge/relevance'),
    guideToggle.click(),
  ]);
  assert.equal(relevance.at(-1).shot.title, 'Revised lantern table');
  await bundledDraft.waitFor();
  await title.fill('Final lantern table');
  await bundledDraft.click();
  assert(await dialog.isVisible(), 'Drafting leaves an edited frame form open');
  assert.equal(await direction.inputValue(), 'Unfinished note about the practical lantern.');
  assert.equal(relevance.at(-1).shot.notes, 'Unfinished note about the practical lantern.');
  await button(dialog, 'Save changes').click();
  await draft.waitFor();
  assert.match(await draft.inputValue(), /“Final lantern table”/);
  assert.doesNotMatch(await draft.inputValue(), /Unfinished note|PRIVATE_EXCERPT/);
  await page.waitForFunction(() => document.querySelector('#left-panel [name=skill]')?.value.startsWith('director-'));
  assert.equal(await consent.isVisible(), false);
  assert.equal(messages.length, 1);
  assert.equal((await api('/api/studio/boards/' + board.id)).board.frames[0].notes, 'Unfinished note about the practical lantern.');

  await button(page.locator('#left-panel'), 'Close chat').click();
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(origin + '/#library?collection=all');
  await openShot();
  await guideToggle.click();
  await source.waitFor();
  const columns = guide.locator('.shot-guide-columns');
  assert.equal(await columns.evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length), 1);
  assert(await guide.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
  if (process.env.DIRECTOR_GUIDE_OUTPUT) {
    await guide.locator('summary').evaluate(el => el.scrollIntoView({block: 'center'}));
    await page.screenshot({path: path.join(process.env.DIRECTOR_GUIDE_OUTPUT, 'shot-guide-mobile.png')});
  }
  assert.deepEqual(outbound, []);
  assert.deepEqual(errors, []);
  console.log('PASS shot guide lazy loading, matched line, draft consent, canvas editing, and mobile layout');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  server.stdin.end('\n');
  await exited;
});
