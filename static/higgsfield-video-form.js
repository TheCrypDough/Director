const settingLabels = {
  duration: 'Duration (seconds)',
  resolution: 'Resolution',
  aspect_ratio: 'Aspect ratio',
};
const settingNames = Object.keys(settingLabels);
const textTypes = new Set(['string', 'text']);
const numberTypes = new Set(['integer', 'number']);
const isTextToVideo = tag => typeof tag === 'string' &&
  ['text-to-video', 't2v'].includes(tag.trim().toLowerCase().replaceAll('_', '-'));

function choices(values, fallback, valid) {
  const candidates = Array.isArray(values) && values.length ? values : fallback;
  return Array.isArray(candidates) ? [...new Set(candidates.filter(valid))] : [];
}

function choiceSetting(values, ...defaults) {
  if (!values.length) return null;
  return {values, initial: defaults.find(value => values.includes(value)) ?? values[0]};
}

function durationSetting(item, parameter) {
  const type = parameter?.type ?? 'integer';
  if (!numberTypes.has(type)) return null;
  const range = item.duration_range;
  const min = Math.max(0, ...[parameter?.min, range?.min, range?.[0]].filter(Number.isFinite));
  const max = Math.min(Infinity, ...[parameter?.max, range?.max, range?.[1]].filter(Number.isFinite));
  const whole = type === 'integer' || /\bwhole number\b/i.test(parameter?.description ?? '');
  const valid = value => Number.isFinite(value) && value > 0 && value >= min && value <= max &&
    (!whole || Number.isInteger(value));
  const values = choices(parameter?.options, item.durations, valid);
  if (parameter?.options?.length || (Array.isArray(item.durations) && item.durations.length)) {
    return choiceSetting(values, parameter?.default);
  }
  const integerRange = whole || (Number.isInteger(min) && Number.isInteger(max));
  const first = integerRange ? Math.ceil(min) : min;
  if (first > 0 && Number.isFinite(max) && first <= max) {
    const initial = valid(parameter?.default) && (!integerRange || Number.isInteger(parameter.default))
      ? parameter.default : first;
    return {min: first, max, step: integerRange ? 1 : 'any', initial};
  }
  return valid(parameter?.default) ? choiceSetting([parameter.default]) : null;
}

function textSetting(parameter, catalogValues, preferred) {
  if (parameter?.type && !textTypes.has(parameter.type) && parameter.type !== 'enum') return null;
  const valid = value => typeof value === 'string' && Boolean(value.trim());
  const advertised = parameter?.options?.length ? parameter.options : catalogValues;
  const values = choices(advertised, [parameter?.default], valid);
  return choiceSetting(values, preferred, parameter?.default);
}

// The provider also lists models that need media when asked for video models.
// Only a declared text-to-video model with a satisfiable schema can be quoted here.
export function promptOnlyVideoModel(item) {
  if (item?.output_type !== 'video' || typeof item.id !== 'string' || !item.id.trim() ||
      !Array.isArray(item.tags) || !item.tags.some(isTextToVideo) || !Array.isArray(item.parameters)) return null;
  if (Array.isArray(item.medias) && item.medias.some(media => [true, 'required'].includes(media?.required))) return null;
  const parameters = new Map();
  for (const parameter of item.parameters) {
    const requirement = parameter?.required;
    if (typeof parameter?.name !== 'string' || !parameter.name || parameters.has(parameter.name) ||
        ![true, false, 'required', 'optional', undefined].includes(requirement) ||
        (parameter.options != null && !Array.isArray(parameter.options))) return null;
    const required = requirement === true || requirement === 'required';
    if (required && parameter.name !== 'prompt' && !settingNames.includes(parameter.name)) return null;
    parameters.set(parameter.name, {...parameter, required});
  }
  const mode = parameters.get('mode');
  if (mode && (!isTextToVideo(mode.default) || (mode.options?.length && !mode.options.includes(mode.default)))) return null;
  const prompt = parameters.get('prompt');
  if (prompt && (!textTypes.has(prompt.type) || prompt.options?.length)) return null;
  const promptMin = Number.isInteger(prompt?.min) && prompt.min > 0 ? prompt.min : 1;
  const promptMax = Number.isInteger(prompt?.max) && prompt.max >= 0 ? prompt.max : Infinity;
  if (promptMin > promptMax) return null;

  const settings = {
    duration: durationSetting(item, parameters.get('duration')),
    resolution: textSetting(parameters.get('resolution')),
    aspect_ratio: textSetting(parameters.get('aspect_ratio'), item.aspect_ratios, '16:9'),
  };
  if (settingNames.some(name => parameters.get(name)?.required && !settings[name])) return null;
  return {id: item.id, label: typeof item.name === 'string' && item.name.trim() ? item.name : item.id,
    settings, promptMin, promptMax};
}

export function guidedHiggsfieldVideo({node, field, getFrames, onChange}) {
  const element = node('div', undefined, 'higgsfield-guided-video');
  const model = node('select');
  const modelField = field('Video model', model);
  const catalogStatus = node('p', '', 'muted');
  catalogStatus.setAttribute('role', 'status');
  catalogStatus.hidden = true;
  model.disabled = true;
  model.add(new Option('Load live video models', ''));

  const shot = node('select');
  const useSaved = node('button', 'Use saved motion prompt', 'quiet');
  useSaved.type = 'button';
  const shotStatus = node('p', '', 'muted');
  shotStatus.setAttribute('role', 'status');
  const prompt = node('textarea');
  prompt.rows = 4;
  prompt.required = true;
  const options = node('div', undefined, 'higgsfield-video-options');
  options.hidden = true;
  const promptStatus = node('p', '', 'muted');
  promptStatus.setAttribute('role', 'status');
  promptStatus.hidden = true;
  const optionsStatus = node('p', '', 'muted');
  optionsStatus.setAttribute('role', 'status');
  optionsStatus.hidden = true;

  let models = new Map();
  let frames = new Map();
  let controls = new Map();
  let lastArguments = 'null';
  const controlValue = control => control?.choices
    ? control.choices.get(control.input.value) : control?.input.valueAsNumber;
  const publish = () => {
    const selected = models.get(model.value);
    const text = prompt.value;
    const textLength = text.trim().length;
    let promptError = '';
    if (selected && textLength) {
      if (textLength < selected.promptMin) promptError = `Enter at least ${selected.promptMin} characters.`;
      if (text.length > selected.promptMax) promptError = `Enter at most ${selected.promptMax} characters.`;
    }
    promptStatus.textContent = promptError;
    promptStatus.hidden = !promptError;
    const duration = controls.get('duration')?.input;
    const durationError = duration?.type === 'number' && !duration.validity.valid;
    optionsStatus.textContent = durationError
      ? `Enter ${duration.step === '1' ? 'a whole number' : 'a value'} from ${duration.min} to ${duration.max} seconds.` : '';
    optionsStatus.hidden = !durationError;
    let args = null;
    if (selected && textLength && !promptError && [...controls.values()].every(control => control.input.validity.valid)) {
      const params = {model: selected.id, prompt: text};
      for (const [name, control] of controls) params[name] = controlValue(control);
      args = {params};
    }
    const serialized = JSON.stringify(args);
    if (serialized === lastArguments) return;
    lastArguments = serialized;
    onChange(args);
  };

  const renderOptions = (keepValues = false) => {
    const previous = controls;
    controls = new Map();
    options.replaceChildren();
    const selected = models.get(model.value);
    for (const name of settingNames) {
      const setting = selected?.settings[name];
      if (!setting) continue;
      const {values, initial} = setting;
      const oldValue = keepValues ? controlValue(previous.get(name)) : undefined;
      const input = node(values ? 'select' : 'input');
      const choiceValues = values && new Map(values.map(value => [String(value), value]));
      input.required = true;
      if (choiceValues) {
        for (const value of choiceValues.keys()) input.add(new Option(value, value));
        input.value = String(values.includes(oldValue) ? oldValue : initial);
      } else {
        input.type = 'number';
        input.min = setting.min;
        input.max = setting.max;
        input.step = setting.step;
        input.setAttribute('aria-description', `${setting.min}–${setting.max} seconds`);
        input.value = Number.isFinite(oldValue) ? oldValue : initial;
        if (!input.validity.valid) input.value = initial;
      }
      input.addEventListener(values ? 'change' : 'input', publish);
      controls.set(name, {input, choices: choiceValues});
      options.append(field(settingLabels[name], input));
    }
    options.hidden = !controls.size;
    publish();
  };

  const savedPrompt = () => {
    const value = frames.get(shot.value)?.prompt;
    return typeof value === 'string' && value.trim() ? value : '';
  };
  const updateShot = () => {
    useSaved.disabled = !savedPrompt();
    useSaved.hidden = !frames.size;
    shotStatus.textContent = shot.value && useSaved.disabled ? 'This shot has no saved motion prompt.' : '';
    shotStatus.hidden = !shotStatus.textContent;
  };
  const refreshFrames = () => {
    const keep = shot.value;
    frames = new Map();
    shot.replaceChildren(new Option('Choose a canvas shot', ''));
    for (const [index, frame] of (getFrames() ?? []).entries()) {
      if (frame.type === 'note' || !frame.id || !frame.shot_id) continue;
      frames.set(String(frame.id), frame);
      shot.add(new Option(`${index + 1}. ${frame.title || 'Untitled shot'}`, frame.id));
    }
    if (frames.has(keep)) shot.value = keep;
    shot.disabled = !frames.size;
    if (shot.disabled) shot.options[0].text = 'No canvas shots';
    updateShot();
  };

  model.addEventListener('change', () => renderOptions());
  shot.addEventListener('change', updateShot);
  useSaved.addEventListener('click', () => {
    const value = savedPrompt();
    if (!value) return;
    prompt.value = value;
    publish();
    prompt.focus();
  });
  prompt.addEventListener('input', publish);
  element.append(modelField, catalogStatus, field('Canvas shot (optional)', shot), useSaved, shotStatus,
    field('Video prompt', prompt), promptStatus, options, optionsStatus);
  refreshFrames();

  return {
    element,
    setCatalog(items, hasMore) {
      const keep = model.value;
      const previous = models.get(keep);
      models = new Map();
      for (const item of items) {
        const candidate = promptOnlyVideoModel(item);
        if (candidate) models.set(candidate.id, candidate);
      }
      model.replaceChildren(new Option(models.size ? 'Choose a model' : 'No compatible models', ''));
      for (const {id, label} of models.values()) model.add(new Option(label, id));
      const selected = models.get(keep);
      if (selected) model.value = keep;
      model.disabled = !models.size;
      catalogStatus.hidden = Boolean(models.size);
      catalogStatus.textContent = models.size ? '' : hasMore
        ? 'Load more models to look for one that can use a text prompt alone.'
        : 'This catalog did not return a compatible text-to-video model.';
      if (JSON.stringify(previous) !== JSON.stringify(selected)) renderOptions(Boolean(selected));
    },
    resetCatalog() {
      models.clear();
      model.replaceChildren(new Option('Load live video models', ''));
      model.disabled = true;
      catalogStatus.textContent = '';
      catalogStatus.hidden = true;
      renderOptions();
    },
    refreshFrames,
  };
}
