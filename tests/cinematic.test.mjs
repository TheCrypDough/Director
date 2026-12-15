import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { bindCinematic } from '../static/cinematic.js';

function harness(options = {}) {
  const event = 'game:lift-doors';
  const target = new EventTarget();
  const ownerDocument = { activeElement: undefined };
  const previous = { isConnected: true, focus: () => { ownerDocument.activeElement = previous; } };
  previous.focus();

  const video = Object.assign(new EventTarget(), {
    ownerDocument, localName: 'video', hidden: false, autoplay: true, loop: true, playing: false,
    currentTime: 4, error: null, playCount: 0, playback: () => Promise.resolve(),
    play() {
      this.playCount++;
      this.playing = true;
      return this.playback();
    },
    pause() { this.playing = false; },
  });
  const skip = Object.assign(new EventTarget(), {
    localName: 'button', hidden: false, disabled: true, textContent: '', type: 'submit',
    getAttribute: name => options.attributes?.[name] ?? null,
    focus() { ownerDocument.activeElement = this; },
  });
  const controls = [];
  const completions = [];
  const unbind = bindCinematic({ target, event, video, skip,
    onControl: enabled => controls.push(enabled), onFinish: (...result) => completions.push(result),
  });
  return { event, target, video, skip, ownerDocument, previous, controls, completions, unbind,
    trigger: () => target.dispatchEvent(new CustomEvent(event)),
    skipPlayback: () => skip.dispatchEvent(new Event('click')),
  };
}

test('a custom game event plays once, enables keyboard-accessible skip and returns control on completion', () => {
  const scene = harness();
  const { video, skip, ownerDocument, previous, controls, completions } = scene;
  assert.equal(video.autoplay, false);
  assert.equal(video.loop, false);
  assert.equal(video.hidden, true);
  assert.equal(skip.hidden, true);
  assert.equal(skip.type, 'button');
  assert.equal(skip.textContent, 'Skip cinematic');
  assert.equal(video.currentTime, 0);
  scene.target.dispatchEvent(new Event(scene.event));
  assert.equal(video.playCount, 0);

  scene.trigger();
  scene.trigger();
  assert.equal(video.playCount, 1);
  assert.equal(video.hidden, false);
  assert.equal(skip.hidden, false);
  assert.equal(skip.disabled, false);
  assert.equal(ownerDocument.activeElement, skip);
  assert.deepEqual(controls, [false]);

  video.currentTime = 8;
  video.dispatchEvent(new Event('ended'));
  scene.skipPlayback();
  assert.equal(video.currentTime, 0);
  assert.equal(video.playing, false);
  assert.equal(video.hidden, true);
  assert.equal(skip.hidden, true);
  assert.equal(ownerDocument.activeElement, previous);
  assert.deepEqual(controls, [false, true]);
  assert.deepEqual(completions, [['ended', undefined]]);
  scene.unbind();
});

test('skip exits playback, late play rejection cannot take control from a later run', async () => {
  const scene = harness({ attributes: { 'aria-label': 'Continue to the lobby' } });
  assert.equal(scene.skip.textContent, '');
  const abandoned = Promise.withResolvers();
  scene.video.playback = () => abandoned.promise;
  scene.trigger();
  scene.skipPlayback();
  assert.equal(scene.video.hidden, true);
  assert.equal(scene.video.playing, false);
  assert.equal(scene.ownerDocument.activeElement, scene.previous);
  assert.deepEqual(scene.completions, [['skip', undefined]]);

  scene.video.playback = () => Promise.resolve();
  scene.trigger();
  abandoned.reject(new Error('The old play request was interrupted.'));
  await setImmediate();
  assert.equal(scene.video.hidden, false);
  assert.equal(scene.video.playing, true);
  assert.deepEqual(scene.controls, [false, true, false]);
  scene.skipPlayback();
  assert.deepEqual(scene.completions, [['skip', undefined], ['skip', undefined]]);
  scene.unbind();
});

test('media errors and both forms of play rejection hide the cinematic and restore input', async () => {
  const scene = harness();
  const damaged = { code: 3, message: 'Decode error' };
  scene.trigger();
  scene.video.error = damaged;
  scene.video.dispatchEvent(new Event('error'));
  assert.deepEqual(scene.completions, [['error', damaged]]);

  const denied = new Error('Playback not permitted.');
  scene.video.playback = () => Promise.reject(denied);
  scene.trigger();
  await setImmediate();
  assert.deepEqual(scene.completions.at(-1), ['error', denied]);

  const unsupported = new Error('Media unavailable.');
  scene.video.playback = () => { throw unsupported; };
  scene.trigger();
  assert.deepEqual(scene.completions.at(-1), ['error', unsupported]);
  assert.equal(scene.video.hidden, true);
  assert.equal(scene.skip.hidden, true);
  assert.equal(scene.video.playing, false);
  assert.equal(scene.ownerDocument.activeElement, scene.previous);
  assert.deepEqual(scene.controls, [false, true, false, true, false, true]);
  scene.unbind();
});

test('unbind safely cancels active playback even if the video cannot seek', () => {
  const scene = harness();
  scene.trigger();
  Object.defineProperty(scene.video, 'currentTime', { set() { throw new Error('The media timeline is missing.'); } });
  scene.unbind();
  scene.unbind();
  scene.trigger();
  scene.skipPlayback();
  scene.video.dispatchEvent(new Event('ended'));
  scene.video.dispatchEvent(new Event('error'));
  assert.equal(scene.video.playCount, 1);
  assert.equal(scene.video.playing, false);
  assert.equal(scene.video.hidden, true);
  assert.equal(scene.skip.hidden, true);
  assert.equal(scene.ownerDocument.activeElement, scene.previous);
  assert.deepEqual(scene.controls, [false, true]);
  assert.deepEqual(scene.completions, [['unbind', undefined]]);
});
