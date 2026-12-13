// Two independent Director servers and browser profiles. No dependency on an account or a network service.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');

const services = spawn(process.env.PYTHON || 'python', ['-B', '-c', [
  'from director.server import LocalServer',
  'from pathlib import Path',
  'from threading import Thread',
  'from tempfile import TemporaryDirectory',
  'with TemporaryDirectory() as tmp, LocalServer(0, Path(tmp)/"host", False) as a, LocalServer(0, Path(tmp)/"guest", False) as b:',
  ' for server in [a,b]:Thread(target=server.serve_forever,daemon=True).start()',
  ' print(a.origin,b.origin,flush=True)',
  ' try:input()',
  ' finally:a.shutdown();b.shutdown()',
].join('\n')], {stdio:['pipe','pipe','inherit']});
const done = once(services, 'exit');
const button = (p, name) => p.getByRole('button',{name,exact:true});
const click = (p,name) => button(p,name).click();
let browser;
(async () => {
  const ready = once(services.stdout,'data').then(([buf]) => buf.toString().trim().split(' '));
  const [a,b] = await Promise.race([ready, done.then(() => {throw Error('Workspace setup failed');})]);
  const errors = [];
  browser = await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXECUTABLE});
  async function open(origin,width) {
    const page = await browser.newPage({viewport:{width,height:920}});
    page.setDefaultTimeout(10000);
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const url = new URL(route.request().url());
      if (url.origin === origin) return route.continue();
      errors.push('Unexpected external request');
      return route.abort();
    });
    await page.goto(origin+'/#canvas');
    await button(page,'Live review').waitFor();
    return page;
  }
  const host=await open(a,1440), guest=await open(b,390);
  const before = await guest.evaluate(async()=> (await import('/ui.js')).api('/api/studio/boards'));
  const id = await host.evaluate(async()=>{
    const {api}=await import('/ui.js');
    const canvas=document.createElement('canvas');
    canvas.width=1200;canvas.height=600;
    const ctx=canvas.getContext('2d');
    const frames=[];
    for(const [title,license] of [['North pier','CC0'],['Lifeboat','Personal reference']]){
      ctx.fillStyle=frames.length?'#102021':'#a47350';
      ctx.fillRect(0,0,1200,600);
      const shot=await api('/api/shots',{title,film:'Test frames',shot_size:'Wide shot',attribution:'Studio fixture',license,image_base64:canvas.toDataURL('image/jpeg').split(',')[1]});
      frames.push({shot_id:shot.id,title,notes:'Private comment',prompt:'Private prompt'});
    }
    frames.splice(1,0,{type:'note',title:'Private card',notes:'Internal'});
    const {board}=await api('/api/studio/boards',{title:'Northbound',frames});
    localStorage.setItem('director.project',board.id);
    return board.id;
  });
  const readHost = () => host.evaluate(async id=>(await (await import('/ui.js')).api('/api/studio/boards/'+id)).board,id);
  const localShot = (await readHost()).frames[2].shot_id;
  const localBytes = await (await host.request.get(a+'/media/'+localShot)).body();
  const guestShot = await guest.evaluate(async image_base64=>(await import('/ui.js')).api('/api/shots',{
    image_base64, title:'My alternate caption', license:'Personal reference'
  }),localBytes.toString('base64'));
  assert.equal(guestShot.id,localShot);
  await host.reload();
  await host.getByRole('heading',{name:'Northbound',exact:true}).waitFor();
  const hostBox=host.locator('dialog[open]'), guestBox=guest.locator('dialog[open]');
  await host.locator('.stage-frame').first().click();
  const canvasFrames = hostBox.getByLabel('Frames at 24 fps');
  const canvasSeconds = hostBox.getByLabel('Duration (seconds)');
  await canvasFrames.fill('1441');
  assert(await canvasFrames.evaluate(el => el.validity.rangeOverflow));
  await canvasFrames.fill('1440');
  assert.equal(await canvasSeconds.inputValue(), '60');
  await canvasSeconds.fill('40');
  assert.equal(await canvasFrames.inputValue(), '960');
  await click(hostBox, 'Save changes');
  await hostBox.waitFor({state: 'hidden'});
  assert.equal((await readHost()).frames[0].duration, 40);
  async function pair() {
    await click(host,'Live review');
    await click(host,'Invite a collaborator');
    await host.locator('[data-images]').check();
    await host.locator('[data-match]').check();
    await click(host,'Create invitation');
    await host.locator('[data-code]').waitFor();
    await click(guest,'Live review');
    await click(guest,'Join a review');
    await guest.locator('[data-use-local]').check();
    await guest.locator('[data-offer]').fill(await host.locator('[data-code]').inputValue());
    await click(guest,'Create reply');
    await guest.locator('[data-code]').waitFor();
    await host.locator('[data-reply]').fill(await guest.locator('[data-code]').inputValue());
    await click(host,'Connect guest');
    await guestBox.getByText(/Viewer access/).waitFor();
  }
  try {
    await pair();
    await guest.waitForFunction(()=>document.querySelector('.live-deck__detail img')?.naturalWidth===800);
    await guest.waitForFunction(()=>document.querySelectorAll('[data-deck] img[src]').length===3);
    await host.waitForFunction(()=>document.querySelectorAll('[data-deck] img[src]').length===3);
    assert(!(await hostBox.textContent()).includes('My alternate caption'));
    assert(!/Private (comment|card|prompt)/.test(await guestBox.textContent()));
    assert.equal(await guestBox.evaluate(el=>el.scrollWidth-el.clientWidth),0);
    assert.equal(await button(guest,'Edit frame').count(),0);
    await host.locator('[data-controls] select').selectOption('editor');
    await click(guest,'Edit frame');
    await guestBox.getByLabel('Caption',{exact:true}).fill('Harbor at dawn');
    await guestBox.getByLabel('Duration in seconds').fill('4.25');
    const frameCount = guestBox.getByLabel('Frames at 24 fps');
    assert.equal(await frameCount.inputValue(), '102');
    await frameCount.fill('1');
    assert.equal(Number(await guestBox.getByLabel('Duration in seconds').inputValue()), 1 / 24);
    await frameCount.fill('65');
    assert.equal(Number(await guestBox.getByLabel('Duration in seconds').inputValue()), 65 / 24);
    await frameCount.fill('1441');
    assert(await frameCount.evaluate(el => el.validity.rangeOverflow));
    await frameCount.fill('1440');
    assert.equal(await guestBox.getByLabel('Duration in seconds').inputValue(), '60');
    await guestBox.getByLabel('Sequence position').fill('2');
    await click(guestBox,'Save changes');
    await guestBox.getByText('Changes saved.',{exact:true}).waitFor();
    const edited=await readHost();
    assert.deepEqual(edited.frames.map(f=>f.title),['Lifeboat','Private card','Harbor at dawn']);
    assert.equal(edited.frames[2].duration,60);
    assert(!Object.hasOwn(edited.frames[2], 'frames'));
    assert.equal(edited.frames[2].notes,'Private comment');
    await click(guest,'Edit frame');
    await guestBox.getByLabel('Caption',{exact:true}).fill('Guest draft');
    await click(host,'Edit frame');
    await hostBox.getByLabel('Caption',{exact:true}).fill('Pier at dawn');
    await click(hostBox,'Save changes');
    await guestBox.getByText(/deck changed while you were editing/i).waitFor();
    assert.equal(await guestBox.getByLabel('Caption',{exact:true}).inputValue(),'Guest draft');
    await host.locator('[data-controls] select').selectOption('viewer');
    await guestBox.getByText(/Viewer access/).waitFor();
    assert.equal(await button(guest,'Edit frame').count(),0);
    await click(host,'End review');
    await guestBox.getByText(/disconnected/i).waitFor();
    assert(!/Pier at dawn/.test(await guestBox.textContent()));
    await click(hostBox,'Done');
    await click(guestBox,'Done');
    assert((await readHost()).frames.some(f=>f.title==='Pier at dawn'));
    // Enforce roles on the host, independently of the guest's editor controls.
    await click(host,'Live review');
    await click(host,'Invite a collaborator');
    await click(host,'Create invitation');
    const reply = await guest.evaluate(async code=>{
      const {answerPeer} = await import('/live-peer.js');
      window.reviewPackets = [];
      window.reviewPeer = await answerPeer(code, {onMessage: message => window.reviewPackets.push(message)});
      return window.reviewPeer.code;
    }, await host.locator('[data-code]').inputValue());
    await host.locator('[data-reply]').fill(reply);
    await click(host,'Connect guest');
    await guest.waitForFunction(()=>window.reviewPackets.length);
    const view = await guest.evaluate(()=>window.reviewPackets[0]);
    assert.equal(view.role,'viewer');
    assert(!JSON.stringify(view).includes('Private'));
    assert(!view.board.frames.some(f=>f.image_id || f.notes || f.prompt || f.shot_id));
    const requestEdit = async (request,changes) => {
      await guest.evaluate(async ({request,changes})=>{
        const {board} = window.reviewPackets[0];
        await window.reviewPeer.send({type:'edit',request,edit:{frame_id:board.frames[0].id,revision:board.revision,changes}});
      },{request,changes});
      await guest.waitForFunction(key=>window.reviewPackets.some(m=>m.request===key),request);
      return guest.evaluate(key=>window.reviewPackets.find(m=>m.request===key).ok,request);
    };
    const saved = await readHost();
    assert.equal(await requestEdit('viewer',{title:'Unexpected edit'}),false);
    await host.locator('[data-controls] select').selectOption('editor');
    await guest.waitForFunction(()=>window.reviewPackets.some(m=>m.role==='editor'));
    assert.equal(await requestEdit('private',{notes:'Hidden notes must remain private'}),false);
    assert.deepEqual(await readHost(),saved);
    await host.evaluate(async board=>{
      const {api}=await import('/ui.js');
      await api('/api/studio/boards/'+board.id,{...board,title:'Changed outside review'},'PUT');
    },saved);
    await hostBox.getByText(/deck changed outside this review/i).waitFor();
    assert.equal((await readHost()).title,'Changed outside review');
    await click(hostBox,'Done');
    await host.getByRole('heading',{name:'Changed outside review',exact:true}).waitFor();
    const after = await guest.evaluate(async()=> (await import('/ui.js')).api('/api/studio/boards'));
    assert.deepEqual(after,before);
    assert.deepEqual(errors,[]);
    console.log('PASS live collaboration across two workspaces, viewer/editor, thumbnail, privacy, ordering, conflicts and revocation');
  } catch(error) {
    for(const p of [host,guest]) console.error(await p.locator('[data-live-status]').allTextContents());
    console.error(errors);
    throw error;
  }
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();
  if(services.exitCode===null)services.stdin.end('\n');
  await done;
});
