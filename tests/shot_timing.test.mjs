import assert from 'node:assert/strict';
import test from 'node:test';
import { EDIT_FPS, MAX_SECONDS, MAX_EDIT_FRAMES, formatSeconds, shotFrames, timelineSummary } from '../static/shot-timing.js';

test('whole-frame edits round trip through saved seconds across the full range', () => {
  assert.equal(EDIT_FPS, 24);
  assert.equal(MAX_SECONDS, 60);
  assert.equal(MAX_EDIT_FRAMES, 1440);
  for (let count = 1; count <= MAX_EDIT_FRAMES; count++) {
    assert.equal(shotFrames(JSON.parse(JSON.stringify(count / 24))), count);
  }
  assert.equal(formatSeconds(65 / 24), '2.708');
  assert.equal(formatSeconds(3.625), '3.625');
  assert.equal(formatSeconds(1 / 24), '0.042');
  assert.equal(formatSeconds(2), '2');
});

test('the timeline rounds each shot to even on ties, skips notes and counts one-frame cuts', () => {
  const shot = duration => ({ duration, type: 'shot' });
  const note = { type: 'note', duration: 20 };
  assert.equal(shotFrames(4.5 / 24), 4);
  assert.equal(shotFrames(7.5 / 24), 8);
  assert.equal(timelineSummary([shot(4.5 / 24), note, shot(4.5 / 24)]), '0.333 s · 8 frames');
  assert.equal(timelineSummary([note]), '0 s · 0 frames');
  assert.equal(timelineSummary([shot(1 / 24)]), '0.042 s · 1 frame');
  assert.equal(timelineSummary([shot(30.5), shot(40)]), '70.5 s · 1692 frames');
  const edit = [18, 48, 87, 40, 42, 36, 41, 74, 37, 45, 36, 70, 29, 41, 53, 65];
  assert.equal(timelineSummary(edit.map(n => shot(n / 24))), '31.75 s · 762 frames');
});
