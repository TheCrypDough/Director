/* Re-collect the six publisher JPEGs and fresh REA image observations. */
const fs = require('node:fs/promises');
const path = require('node:path');
const net = require('node:net');
const {createRequire} = require('node:module');
const {createHash} = require('node:crypto');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');

const run = promisify(execFile);
const hash = value => createHash('sha256').update(value).digest('hex');
const publisher = 'https://tile.loc.gov';
const seedManifest = path.join(__dirname, '../docs/evidence/rea-film-images.json');

async function freePort() {
  const listener = net.createServer();
  await new Promise((resolve, reject) => listener.once('error', reject).listen(0, '127.0.0.1', resolve));
  const port = listener.address().port;
  await new Promise(resolve => listener.close(resolve));
  return port;
}

async function collect(context, endpoint, cli, out, row) {
  const page = await context.newPage();
  try {
    const response = await page.goto(row.origin, {waitUntil: 'load', timeout: 30000});
    if (!response?.ok() || !response.headers()['content-type']?.startsWith('image/jpeg')) {
      throw Error('The publisher did not return a JPEG for ' + row.film);
    }
    const bytes = await response.body();
    if (hash(bytes) !== row.sha256) throw Error('Publisher bytes have changed for ' + row.film);
    const cdp = await context.newCDPSession(page);
    const {targetInfo} = await cdp.send('Target.getTargetInfo');
    await cdp.detach();
    const evidenceFile = row.file.replace('.jpg', '-rea.json');
    const evidencePath = path.join(out, evidenceFile);
    await run(process.execPath, [cli, 'inspect-web-page', endpoint, targetInfo.targetId,
      '--allowed-origins', publisher, '--observation-ms', '100', '--detail', 'summary',
      '--evidence_output', evidencePath, '--json', '--no-retain'], {timeout: 60000, maxBuffer: 4194304});
    const bundle = JSON.parse(await fs.readFile(evidencePath, 'utf8'));
    const result = bundle.records[0].normalized_result;
    const isObserved = result.metadata.dom_urls.some(ref => ref.url === row.origin &&
      ref.destination_scope === 'approved' && ref.attribute === 'src' &&
      result.dom.nodes.some(node => node.index === ref.node_index && node.node_name === 'IMG'));
    if (!isObserved) throw Error('Missing image observation for ' + row.film);
    await fs.writeFile(path.join(out, row.file), bytes, {flag: 'wx'});
    return {...row, evidence_file: evidenceFile};
  } finally {
    await page.close();
  }
}

async function main() {
  const [reaDirectory, chromiumPath, destination] = process.argv.slice(2);
  if (!destination || process.argv.length !== 5) {
    throw Error('Usage: node scripts/observe_registry_stills.cjs <rea-agents package directory> <Chrome executable> <new output directory>');
  }
  const rea = path.resolve(reaDirectory);
  const {chromium} = createRequire(path.join(rea, 'package.json'))('playwright-core');
  const cli = path.join(rea, 'scripts', 'rea.mjs');
  const manifest = JSON.parse(await fs.readFile(seedManifest, 'utf8'));
  const urls = new Set(manifest.shots.map(row => row.origin));
  for (const row of manifest.shots) {
    const url = new URL(row.origin);
    if (url.origin !== publisher || url.username || url.password || url.search || url.hash ||
        !/^\/storage-services\/service\/mbrs\/ntscrm\/\d+\/\d+\.jpg$/.test(url.pathname) ||
        !/^[a-z-]+\.jpg$/.test(row.file)) throw Error('Invalid registry asset entry');
  }
  const out = path.resolve(destination);
  await fs.mkdir(out);
  const port = await freePort();
  const browser = await chromium.launch({headless: true, executablePath: path.resolve(chromiumPath),
    args: ['--remote-debugging-port=' + port]});
  try {
    const context = await browser.newContext({serviceWorkers: 'block'});
    await context.route('**/*', route => urls.has(route.request().url()) ? route.continue() : route.abort());
    const shots = [];
    for (const row of manifest.shots) {
      shots.push(await collect(context, 'http://127.0.0.1:' + port, cli, out, row));
    }
    await fs.writeFile(path.join(out, 'manifest.json'), JSON.stringify({format: 'rea', shots}, null, 2), {flag: 'wx'});
    console.log(shots.length + ' publisher images and REA observations saved to ' + out);
  } finally {
    await browser.close();
  }
}

main().catch(error => {console.error(error.stdout || error.message); process.exitCode = 1;});
