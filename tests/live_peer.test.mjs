/* Run with PLAYWRIGHT_MODULE=/absolute/path/to/playwright-core and
 * optionally BROWSER_EXECUTABLE=/path/to/chrome.
 */
import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import test from 'node:test';
import {answerPeer, offerPeer} from '../static/live-peer.js';

test('Rejects malformed clipboard codes and canceled starts before opening a peer', async () => {
  await assert.rejects(answerPeer('some text'), /valid Director offer code/);
  await assert.rejects(answerPeer(`director-live-v1.offer.${'A'.repeat(16 * 1024)}`), /valid Director offer code/);
  await assert.rejects(offerPeer({signal: AbortSignal.abort()}), /canceled/);
});

test('Two browser contexts exchange ordered messages over direct local WebRTC', {
  skip: !process.env.PLAYWRIGHT_MODULE,
  timeout: 30000,
}, async () => {
  const require = createRequire(import.meta.url);
  const {chromium} = require(process.env.PLAYWRIGHT_MODULE);
  const defaultChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
  const executablePath = process.env.BROWSER_EXECUTABLE || (existsSync(defaultChrome) ? defaultChrome : undefined);
  const browser = await chromium.launch({headless: true, executablePath});
  try {
    const script = readFileSync(new URL('../static/live-peer.js', import.meta.url), 'utf8');
    const [host, guest] = await Promise.all([browser.newPage(), browser.newPage()]);
    await Promise.all([host, guest].map(async page => {
      await page.route('http://127.0.0.1:3000/**', route => route.fulfill(
        route.request().url().endsWith('.js')
          ? {contentType: 'text/javascript', body: script}
          : {contentType: 'text/html', body: '<!doctype html><meta charset="utf-8">'}
      ));
      await page.goto('http://127.0.0.1:3000');
      await page.evaluate(async () => {
        const NativePeer = globalThis.RTCPeerConnection;
        globalThis.RTCPeerConnection = class extends NativePeer {
          constructor(config) {
            super(config);
            globalThis.testConnection = this;
            globalThis.testIceServers = config.iceServers;
          }
          createDataChannel(...args) {
            globalThis.testChannel = super.createDataChannel(...args);
            return globalThis.testChannel;
          }
        };
        globalThis.livePeer = await import('/live-peer.js');
        globalThis.abort = new AbortController();
        globalThis.openCount = 0;
        globalThis.received = [];
        globalThis.peerCloseReasons = [];
        globalThis.handlers = {
          onOpen: () => { globalThis.openCount++; },
          onMessage: message => globalThis.received.push(message),
          onClose: reason => globalThis.peerCloseReasons.push(reason),
          signal: globalThis.abort.signal,
        };
      });
    }));

    const offer = await host.evaluate(async () => {
      globalThis.peer = await globalThis.livePeer.offerPeer(globalThis.handlers);
      return globalThis.peer.code;
    });
    const prefix = 'director-live-v1.offer.';
    assert.ok(offer.startsWith(prefix));
    const originalSDP = Buffer.from(offer.slice(prefix.length), 'base64url').toString('ascii');
    const tamperedCodes = [
      originalSDP.replace(/^a=candidate:[^\r]+/m, 'a=candidate:1 1 udp 1 203.0.113.1 55000 typ host'),
      originalSDP + 'm=video 9 UDP/TLS/RTP/SAVPF 96\r\n',
      originalSDP.replace('typ host', 'typ srflx raddr 192.168.1.1 rport 12345'),
    ].map(sdp => `${prefix}${Buffer.from(sdp, 'ascii').toString('base64url')}`);
    for (const code of tamperedCodes) {
      await assert.rejects(guest.evaluate(code => globalThis.livePeer.answerPeer(code, globalThis.handlers), code),
        /invalid|route/);
    }
    assert.equal(await guest.evaluate(() => globalThis.testConnection === undefined), true);
    await assert.rejects(host.evaluate(offer => globalThis.peer.accept(offer), offer), /answer code/);

    const answer = await guest.evaluate(async offer => {
      globalThis.peer = await globalThis.livePeer.answerPeer(offer, globalThis.handlers);
      return globalThis.peer.code;
    }, offer);
    await host.evaluate(answer => globalThis.peer.accept(answer), answer);
    await Promise.all([host, guest].map(async page => {
      await page.waitForFunction(() => globalThis.openCount === 1, undefined, {timeout: 10000});
      assert.deepEqual(await page.evaluate(() => globalThis.testIceServers), []);
    }));
    await host.evaluate(async () => {
      const content = '🎬'.repeat(1024 * 1024);
      await assertRejected(globalThis.peer.send({content: content + 'x'.repeat(1024 * 1024)}));
      await Promise.all([
        globalThis.peer.send({sequence: 1, content}),
        globalThis.peer.send({sequence: 2, content: 'end'}),
      ]);

      async function assertRejected(promise) {
        try {
          await promise;
        } catch (error) {
          if (/5 MiB/.test(error.message)) return;
          throw error;
        }
        throw Error('Expected the oversized message to be rejected');
      }
    });
    await guest.waitForFunction(() => globalThis.received.length === 2, undefined, {timeout: 10000});
    assert.deepEqual(await guest.evaluate(() => globalThis.received.map(message => [message.sequence,
      new TextEncoder().encode(message.content).length, message.content.slice(-2)])),
    [[1, 4 * 1024 * 1024, '🎬'], [2, 3, 'nd']]);
    await guest.evaluate(() => globalThis.peer.send({reaction: 'approved'}));
    await host.waitForFunction(() => globalThis.received.length === 1, undefined, {timeout: 10000});
    assert.deepEqual(await host.evaluate(() => globalThis.received), [{reaction: 'approved'}]);

    await host.evaluate(() => globalThis.testChannel.send(new Uint8Array([1, 2, 3])));
    await guest.waitForFunction(() => globalThis.peerCloseReasons.length === 1, undefined, {timeout: 10000});
    assert.match(await guest.evaluate(() => globalThis.peerCloseReasons[0]), /invalid Director message/);
    await host.waitForFunction(() => globalThis.peerCloseReasons.length === 1, undefined, {timeout: 10000});
    await Promise.all([host, guest].map(page => page.evaluate(() => {
      globalThis.peer.close();
      globalThis.abort.abort();
      if (globalThis.peerCloseReasons.length !== 1) throw Error('Repeated close notification');
    })));
  } finally {
    await browser.close();
  }
});
