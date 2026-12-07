import assert from 'node:assert/strict';
import test from 'node:test';
import {promptOnlyVideoModel} from '../static/higgsfield-video-form.js';

const seedance = {
  id: 'seedance_2_5', name: 'Seedance 2.5', output_type: 'video',
  tags: ['text-to-video', 'image-to-video'], supports_unlim: true,
  aspect_ratios: ['auto', '21:9', '16:9', '4:3', '1:1', '3:4', '9:16'],
  parameters: [
    {
      name: 'mode', type: 'string', required: 'optional', default: 't2v',
      options: ['t2v', 'omni_reference', 'video_edit', 'video_extension'],
    },
    {name: 'duration', type: 'number', description: 'Whole number', required: 'optional', min: 4, max: 30, default: 5},
    {
      name: 'resolution', type: 'string', required: 'optional', default: '720p',
      options: ['480p', '720p', '1080p', '4k'],
    },
  ],
};
const magi = {
  id: 'magi_2', name: 'MAGI 2', output_type: 'video', tags: ['text-to-video'],
  aspect_ratios: ['21:9', '16:9', '9:16'],
  parameters: [
    {name: 'duration', type: 'number', required: 'optional', min: 4, max: 30},
    {name: 'resolution', type: 'string', required: 'optional', options: ['1080p']},
  ],
};

test('live parameter conventions expose model-specific fields without a prompt parameter row', () => {
  assert.deepEqual(promptOnlyVideoModel(seedance)?.settings, {
    duration: {min: 4, max: 30, step: 1, initial: 5},
    resolution: {values: ['480p', '720p', '1080p', '4k'], initial: '720p'},
    aspect_ratio: {values: seedance.aspect_ratios, initial: '16:9'},
  });
  assert.deepEqual(promptOnlyVideoModel(magi)?.settings, {
    duration: {min: 4, max: 30, step: 1, initial: 4},
    resolution: {values: ['1080p'], initial: '1080p'},
    aspect_ratio: {values: magi.aspect_ratios, initial: '16:9'},
  });
});

test('only explicitly prompt-capable models with satisfiable required parameters are eligible', () => {
  const using = (...parameters) => ({...magi, parameters});
  const unsupported = [
    {...magi, output_type: 'image'},
    {...magi, tags: ['motion-control']},
    {...magi, parameters: null},
    {...magi, medias: [{name: 'medias', required: 'required'}]},
    using({name: 'medias', type: 'array', required: 'required'}),
    using({name: 'start_image', type: 'string', required: true}),
    using({name: 'mode', type: 'string', default: 'video_edit', options: ['video_edit', 't2v']}),
    using({name: 'mode', type: 'string', default: 't2v', options: ['t2v'], required: 'required'}),
    using({name: 'duration', type: 'number', required: 'required', options: [0, 'unknown']}),
    using({name: 'resolution', type: 'string', required: 'required'}),
    using({name: 'prompt', type: 'object', required: 'required'}),
    using({name: 'prompt', type: 'string', min: 50, max: 10, required: 'required'}),
  ];
  for (const item of unsupported) assert.equal(promptOnlyVideoModel(item), null, JSON.stringify(item));
  assert.ok(promptOnlyVideoModel(using({name: 'medias', type: 'array', required: 'optional'})));
});

test('enum durations retain their numeric type and malformed optional metadata is ignored', () => {
  const item = {
    ...magi, aspect_ratios: {},
    parameters: [
      {name: 'prompt', type: 'string', min: 2, max: 500, required: true},
      {name: 'duration', type: 'number', options: [6, 10], default: 10, required: 'required'},
      {name: 'aspect_ratio', type: 'string', options: ['9:16']},
    ],
  };
  const model = promptOnlyVideoModel(item);
  assert.deepEqual(model?.settings, {
    duration: {values: [6, 10], initial: 10},
    resolution: null,
    aspect_ratio: {values: ['9:16'], initial: '9:16'},
  });
  assert.equal(model.promptMin, 2);
  assert.equal(model.promptMax, 500);
  assert.equal(promptOnlyVideoModel({...magi, aspect_ratios: {}, durations: {}})?.settings.aspect_ratio, null);
});
