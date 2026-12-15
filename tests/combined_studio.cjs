// Isolated full-stack exchange. Needs DIRECTOR_GAMEBRAIN_ROOT and Playwright.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {once} = require('node:events');
const {createHash} = require('node:crypto');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const root = path.resolve(__dirname, '..');
const py = String.raw`
import base64, tempfile, threading, sys, time, zipfile, io
from pathlib import Path
from urllib.request import urlopen
sys.path.insert(0, 'tests')
from media_fixtures import JPEG,PATTERN_JPEG
from director.server import LocalServer
with tempfile.TemporaryDirectory() as folder, LocalServer(0,folder,False) as server:
    ids = [server.catalog.import_shot(dict(title='Private local',film='Secret project',
          image_base64=base64.b64encode(image).decode()))['id'] for image in [JPEG,PATTERN_JPEG]]
    board=server.studio.handle('POST','/api/studio/boards',{'title':'Private storyboard','frames':[
        dict(shot_id=ids[i%2],duration=duration,title='Private '+str(i),notes='Private note',prompt='Private prompt')
        for i,duration in enumerate([2,3,1.5])]})['board']
    t=threading.Thread(target=server.serve_forever)
    t.start()
    try:
        if 'game' in sys.argv:
            job=server.studio.handle('POST','/api/studio/boards/'+board["id"]+'/render',
                                     dict(width=160,height=90,fps=24))["job"]
            for _ in range(800):
                job=server.studio.handle("GET","/api/studio/jobs/"+job['id'])["job"]
                if job['status'] not in ('running','queued'): break
                time.sleep(.05)
            assert job['status']=='completed',job.get('error')
            movie = job['result']['url']
            with urlopen(server.origin+movie[:-4]+".cinematic.zip",timeout=10) as response:
                kit_file = Path(folder) / 'private.zip'
                kit_file.write_bytes(response.read())
                with zipfile.ZipFile(kit_file) as kit:
                    assert set(kit.namelist())=={'README.txt','index.html','cinematic.js','movie.mp4'}
                    assert kit.read('movie.mp4')==server.studio.file(movie).read_bytes()
                    kit.extractall(Path(folder)/'player')
        print(server.origin,board["id"],(Path(folder)/'player'/'index.html').as_uri(),flush=True)
        sys.stdin.readline()
    finally:
        server.shutdown()
        t.join()
`;

async function run() {
  const kind=process.argv.includes('--game')?'game':'film';
  if (!process.env.DIRECTOR_GAMEBRAIN_ROOT) throw Error('Set DIRECTOR_GAMEBRAIN_ROOT to an installed GameBrain checkout.');
  const child=spawn(process.env.PYTHON || 'python',['-B','-c',py,kind],{cwd:root,stdio:['pipe','pipe','inherit']});
  const stopped=once(child,'exit');
  const errors=[];
  let browser, page;
  try {
    const [origin,boardId,player]=(await Promise.race([once(child.stdout,'data').then(([b])=>b.toString().trim()),
      stopped.then(()=>{throw Error('Director stopped during startup')})])).split(' ');
    const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe';
    browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXECUTABLE||(fs.existsSync(chrome)?chrome:undefined)});
    page=await browser.newPage({viewport:{width:1280,height:850}});
    page.setDefaultTimeout(10000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{if (r.status()>=400 && r.url().includes('gamebrain')) void r.text().then(m=>errors.push(m));});
    const el=q=>page.locator(q);
    await page.addInitScript(({origin,id})=>{
      if (window === window.top && location.origin === origin) localStorage.setItem('director.project',id);
    },{origin,id:boardId});
    await page.goto(origin);
    await el('[data-left="chat"]').click();
    await el('#left-panel [name=message]').fill('Keep this private draft');
    await el('#gamebrain').click();
    for(let i=0;i<3;i++){
      const card=el('.gb-placement').nth(i);
      await card.locator('[data-pick]').check();
      await card.locator('[data-cue="title"]').fill(i===1?'Bell':'Lift');
      await card.locator('[data-cue="picture"]').fill(['Wide view','Hand by the bell','Doors open'][i]);
    }
    await el('[data-preview-button]').click();
    await el('[data-freeze]').click();
    await el('[data-publish]').waitFor();
    assert.equal(await el('[data-project-kind]').inputValue(),'film');
    await el('[data-project-kind]').selectOption(kind);
    const dl=page.waitForEvent('download');
    await el('[data-download]').click();
    const raw=fs.readFileSync(await (await dl).path(),'utf8');
    const packet=JSON.parse(raw);
    assert(!raw.includes('Private'));
    assert.deepEqual(packet.placements.map(p=>p.frames),[48,72,36]);
    assert.equal(packet.placements[0].shot,packet.placements[2].shot);
    assert.notEqual(packet.placements[0].placement,packet.placements[2].placement);
    assert.equal(createHash('sha256').update(raw).digest('hex'),await el('[data-revision]').inputValue());
    await el('[data-publish]').click();
    await el('[data-open-storyboard]').waitFor();
    assert((await el('[data-live]').innerText()).includes(kind==='game'?'Game cinematic':'Standalone film'));
    await el('[data-live-review] summary').click();
    await el('[data-review-form] select').selectOption({index:2});
    await el('[data-open-shot]').click();
    await page.waitForURL(/\/studio\/projects\/.+\/storyboards\/.+\/1#shot-[a-f0-9-]{36}$/);
    assert((await page.locator('li:target').innerText()).includes('Doors open'));
    const sessionCookies = await page.context().cookies();
    assert(sessionCookies.some(c=>c.name==='gb_studio' && c.domain===new URL(page.url()).hostname && c.httpOnly));
    assert(!(await page.context().cookies(origin+'/studio')).some(c=>c.name==='gb_studio'));
    assert.match(await el('body').innerText(),/Doors open/);
    assert(!(await el('body').innerText()).includes('Secret project'));
    assert.equal(await el('[data-director-review]').count(),3);
    await page.getByText('Review frames 120–155 in Director').click();
    await el('[data-review-form] input[name=offset]').waitFor();
    const form=el('[data-review-form]');
    assert.equal(await form.locator('select').inputValue(),packet.placements[2].placement);
    await form.locator('[name=offset]').fill('7');
    await form.locator('[name=text]').fill('Ring on the return.');
    await form.locator('button[type=submit]').click();
    await el('[data-jump]').waitFor();
    assert.match(await el('[data-notes]').innerText(),/127/);
    for(const width of [375,320]){
      await page.setViewportSize({width,height:812});
      assert(await el('#dialog').evaluate(d=>d.scrollWidth<=d.clientWidth+1));
    }
    await page.setViewportSize({width:1280,height:850});
    if (kind==='game') {
      await el('.gb-render summary').click();
      await page.waitForFunction(()=>document.querySelector('[data-footage] video')?.duration===6.5);
      await el('[data-footage] button').click();
      await el('[data-ready]').waitFor();
      await el('[data-open-storyboard]').click();
      await page.waitForURL(/\/storyboards\/.+\/2$/);
      assert.equal(await el('[data-director-review]').count(),3);
      await page.getByRole('button',{name:'Create rough cut'}).click();
      await page.waitForURL(/\/content\/cuts\/[a-f0-9-]+$/);
      await page.getByText('Return to Director',{exact:false}).first().click();
      await el('[data-ready]').waitFor();
      assert.match(await el('[data-notes]').innerText(),/127/);
      console.log('PASS verified private film → 3 pinned trims → native rough cut, original frame review retained');
    }
    await el('[data-coach] summary').click();
    await el('[data-coach] [name=placement]').selectOption({index:2});
    await el('[data-coach-send]').click();
    await el('#left-panel [name=message]').waitFor();
    const draft=await el('#left-panel [name=message]').inputValue();
    assert(draft.includes('Keep this private draft') && draft.includes('Ring on the return.'));
    await el('#gamebrain').click();
    await el('[data-jump]').click();
    await page.waitForFunction(()=>!document.querySelector('.gamebrain-dialog[open]'));
    await page.keyboard.press('Escape');
    await el('#gamebrain').click();
    await el('[data-production]').click();
    await page.waitForURL(/\/studio\/projects\/.+\/canvas$/);
    if(kind==='game'){
      const project=page.url().replace(/\/canvas$/,'');
      await page.goto(project);
      await page.getByText('Upload a browser build',{exact:true}).click();
      const upload=el('form[action$="/web-import"]');
      await upload.locator('[name=label]').fill('Private scene');
      await upload.locator('[name=notes]').fill('Test playback and game control.');
      const zip=require('node:url').fileURLToPath(new URL('../private.zip',player));
      await upload.locator('[name=build]').setInputFiles(zip);
      await upload.getByRole('button',{name:'Upload to review queue'}).click();
      await page.waitForURL(url=>url.hash.startsWith('#revision-'));
      const revision=new URL(page.url()).hash.slice('#revision-'.length);
      await page.goto(project+'/revisions/'+revision+'/play');
      const embedded=page.frameLocator('iframe');
      await embedded.locator('#play').click();
      await embedded.locator('#skip').click();
      await embedded.getByText('Scene skipped. Game controls restored.').waitFor();
      await embedded.locator('#play').click();
      await embedded.getByText('Scene finished. Game controls restored.').waitFor({timeout:15000});
      console.log('PASS native private GameBrain player loads the Director kit, skips and completes');
      await page.goto(project+'/canvas');
      await el('[data-director-canvas]').click();
      await el('#right-panel').waitFor();
      assert.equal(await el('#open-board').getAttribute('aria-expanded'),'true');
    }else{
      await page.getByText('Finish in Director',{exact:true}).click();
      await page.waitForURL(origin+'/#film');
    }
    assert.equal(await page.evaluate(()=>localStorage.getItem('director.project')),boardId);
    if(kind==='game'){
      await page.goto(player);
      await el('#play').click();
      await page.waitForFunction(()=>document.querySelector('video').currentTime>0);
      assert(await el('#play').isDisabled());
      await el('#skip').click();
      assert.match(await el('[role=status]').innerText(),/Scene skipped. Game controls restored/);
      assert(await el('#play').isEnabled());
      await el('#play').click();
      await page.getByText('Scene finished. Game controls restored.').waitFor({timeout:15000});
      assert(await el('#play').isEnabled());
      assert(await el('video').isHidden());
      console.log('PASS extracted Director render, skip, replay, natural finish and control return');
    }
    assert.deepEqual(errors,[]);
    console.log(kind, 'PASS Director → native GameBrain → Director, private A/B/A, exact bytes, frame 127, 375 and 320 px');
  } catch(e) {
    console.error(errors);
    if (page) console.error(page.url(),(await page.locator('body').innerText()).slice(-1100));
    throw e;
  } finally {
    await browser?.close();
    child.stdin.end('\n');
    const [exit]=await stopped;
    assert.equal(exit,0);
  }
}
run().catch(e=>{console.error(e);process.exitCode=1});
