// Director production panel. No provider credentials enter this module.
import { dragShot } from './canvas-dock.js';
import { takePlayer } from './take-player.js';
import { guidedHiggsfieldVideo } from './higgsfield-video-form.js';
import { useReplyInProduction } from './production-reply.js';
import { file64, guard, toast } from './ui.js';
import { EDIT_FPS, formatSeconds } from './shot-timing.js';

const node = (tag, text, cls) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
};
const button = (label, work, cls = '') => {
  const element = node('button', label, cls);
  element.type = 'button';
  element.addEventListener('click', work);
  return element;
};
const field = (label, input) => {
  const wrapper = node('label', undefined, 'production-field');
  wrapper.append(node('span', label), input);
  return wrapper;
};

function higgsfieldToolBody(result) {
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  if (object(result?.structuredContent)) return result.structuredContent;
  for (const item of Array.isArray(result?.content) ? result.content : []) {
    if (item?.type !== 'text') continue;
    try {
      const parsed = JSON.parse(item.text);
      if (object(parsed)) return parsed;
    } catch { /* Provider explanations can be plain text. */ }
  }
  return object(result) ? result : null;
}

function libraryClipPicker(api, pin, isActive, updateControls) {
  const element = node('div');
  const query = node('input');
  query.type = 'search';
  const choice = node('select');
  const choiceField = field('Library clip', choice);
  const pinClip = button('Pin clip to canvas', guard(async () => {
    if (!isActive() || !choice.value) return;
    await pin([choice.value]);
  }), 'quiet production-pin-clip');
  pinClip.title = 'Drag to Canvas or click to pin';
  const status = node('p', '', 'production-clip-feedback muted');
  status.setAttribute('role', 'status');
  const pagination = node('div');
  let request = 0;
  let page = 1;
  let pages = 0;

  const resetResults = () => {
    request += 1;
    choice.replaceChildren(new Option('Choose a clip', ''));
    choiceField.hidden = pagination.hidden = true;
    status.textContent = '';
    status.classList.remove('error');
  };
  const search = async (requestedPage = 1) => {
    if (!isActive()) return;
    resetResults();
    const current = request;
    const params = new URLSearchParams({
      collection: 'all', motion: 'clip', q: query.value.trim(), page: requestedPage, page_size: 20,
    });
    status.textContent = 'Searching library clips…';
    updateControls();
    try {
      const result = await api('/api/shots?' + params);
      if (request !== current || !isActive()) return;
      page = result.page;
      pages = result.pages;
      for (const shot of result.shots) {
        const title = shot.title || 'Untitled clip';
        choice.add(new Option(shot.film ? `${title} · ${shot.film}` : title, shot.id));
      }
      choiceField.hidden = result.shots.length === 0;
      pagination.hidden = pages < 2;
      const count = `${result.total.toLocaleString()} ${result.total === 1 ? 'clip' : 'clips'}`;
      status.textContent = choiceField.hidden ? 'No matching library clips.'
        : pages > 1 ? `Page ${page} of ${pages} · ${count}` : count;
    } catch {
      if (request !== current || !isActive()) return;
      status.textContent = 'Couldn’t load library clips. Try searching again.';
      status.classList.add('error');
    }
    updateControls();
  };

  const find = button('Search clips', () => search(), 'quiet');
  const previous = button('Previous clips', () => search(page - 1), 'quiet');
  const next = button('Next clips', () => search(page + 1), 'quiet');
  query.addEventListener('input', () => {
    resetResults();
    updateControls();
  });
  query.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    search();
  });
  choice.addEventListener('change', () => updateControls());
  pagination.append(previous, next);
  element.append(field('Search library clips', query), find, status, choiceField, pinClip, pagination);
  element.hidden = true;
  resetResults();
  return {
    element,
    search,
    get selectedId() { return choice.value; },
    get hasChoices() { return !choiceField.hidden; },
    clearSelection() { choice.value = ''; },
    reset() {
      query.value = '';
      resetResults();
    },
    setBusy(busy) {
      query.disabled = find.disabled = choice.disabled = busy;
      previous.disabled = busy || page <= 1;
      next.disabled = busy || page >= pages;
      pinClip.hidden = !choice.value;
      pinClip.disabled = busy;
      if (choice.value && !busy) dragShot(pinClip, choice.value);
      else pinClip.draggable = false;
    },
  };
}

const higgsfieldReconnectRequired = 'higgsfield_reconnect_required';
const higgsfieldConnectionChanged = 'higgsfield_connection_changed';

function recentHiggsfieldVideos(api, jobId, isActive, isSaving, onChoice) {
  const results = node('div', undefined, 'production-recent-videos');
  results.id = 'production-recent-videos';
  results.hidden = true;
  const status = node('p', '', 'production-clip-feedback muted');
  status.setAttribute('role', 'status');
  const list = node('ul', undefined, 'production-video-list');
  list.setAttribute('aria-label', 'Recent completed Higgsfield videos');
  const shown = new Set();
  const dates = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
  const seconds = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});
  let cursor = null;
  let version = 0;
  let loading = false;
  let chosenId = '';

  const close = () => {
    version += 1;
    cursor = null;
    loading = false;
    shown.clear();
    list.replaceChildren();
    results.hidden = true;
    browse.textContent = 'Browse recent completed videos';
    browse.setAttribute('aria-expanded', 'false');
  };

  const load = async () => {
    if (loading || !isActive() || isSaving()) return;
    const request = version;
    const isMore = cursor !== null;
    loading = true;
    status.classList.remove('error');
    status.textContent = isMore ? 'Loading more completed videos…' : 'Loading completed videos…';
    list.setAttribute('aria-busy', 'true');
    more.setAttribute('aria-disabled', 'true');
    try {
      const result = await api('/api/studio/higgsfield/recent-videos', isMore ? {cursor} : {});
      if (request !== version || !isActive()) return;
      const firstNew = list.children.length;
      for (const video of result.videos) {
        const id = video.job_id;
        if (shown.has(id)) continue;
        shown.add(id);
        const shortId = id.length > 20 ? `${id.slice(0, 12)}…${id.slice(-4)}` : id;
        const time = Date.parse(video.created_at);
        const metadata = [
          Number.isFinite(time) ? dates.format(time) : null,
          Number.isFinite(video.duration) ? `${seconds.format(video.duration)} s` : null,
          shortId,
        ].filter(Boolean).join(' · ');
        const choice = button(video.model || 'Video', () => {
          if (!isActive() || isSaving()) return;
          chosenId = jobId.value = id;
          close();
          onChoice();
          jobId.focus();
        }, 'production-video-choice');
        choice.disabled = isSaving();
        choice.append(node('small', metadata));
        const row = node('li');
        row.append(choice);
        list.append(row);
      }
      cursor = result.next_cursor ?? null;
      const focusWasOnMore = document.activeElement === more;
      status.textContent = shown.size ? '' : cursor === null
        ? 'No recent completed videos. Enter a job ID or choose Local MP4.'
        : 'No completed videos on this page.';
      more.textContent = 'Load more videos';
      more.hidden = cursor === null;
      if (focusWasOnMore) {
        (list.children[firstNew]?.firstElementChild || (!more.hidden ? more : browse)).focus();
      }
    } catch (error) {
      if (request !== version || !isActive() ||
          [higgsfieldReconnectRequired, higgsfieldConnectionChanged].includes(error.code)) return;
      status.classList.add('error');
      if (error.status === 409 && error.message.includes('history page expired')) {
        shown.clear();
        list.replaceChildren();
        status.textContent = 'This video list expired. Close it and browse again.';
        if (document.activeElement === more) browse.focus();
        more.hidden = true;
      } else {
        status.textContent = 'Couldn’t load completed videos. Try again or enter a job ID.';
        more.textContent = 'Try again';
        more.hidden = false;
      }
    } finally {
      if (request === version && isActive()) {
        loading = false;
        list.removeAttribute('aria-busy');
        more.removeAttribute('aria-disabled');
      }
    }
  };

  const more = button('Load more videos', load, 'quiet');
  const browse = button('Browse recent completed videos', () => {
    if (!results.hidden) return close();
    more.hidden = true;
    results.hidden = false;
    browse.textContent = 'Hide recent completed videos';
    browse.setAttribute('aria-expanded', 'true');
    load();
  }, 'quiet production-video-browse');
  browse.hidden = true;
  browse.setAttribute('aria-expanded', 'false');
  browse.setAttribute('aria-controls', results.id);
  results.append(status, list, more);
  return {
    browse,
    results,
    reset() {
      if (chosenId && jobId.value === chosenId) jobId.value = '';
      chosenId = '';
      close();
    },
    setDisabled(disabled) {
      browse.disabled = more.disabled = disabled;
      list.querySelectorAll('button').forEach(choice => { choice.disabled = disabled; });
    },
  };
}

function completedClipForm({api, accountRequest, pin, state, refreshProductionClip}, isActive) {
  const maxSize = 32 * 1024 * 1024;
  const pinHint = 'Pin a shot to your storyboard before linking a library clip.';
  const source = node('select');
  source.add(new Option('Local MP4', 'file'));
  source.add(new Option('Library clip', 'library'));
  const sourceField = field('Clip source', source);
  const fromHiggsfield = () => source.value === 'higgsfield';
  const fromLibrary = () => source.value === 'library';
  const activeBoard = () => isActive() ? state.board : null;
  const isLibraryActive = () => isActive() && fromLibrary();
  let saving = false;
  let loadLibraryOnShow = false;
  const pinLibraryClip = async ids => {
    if (saving) return;
    saving = true;
    updateControls();
    try { await pin(ids); }
    finally {
      saving = false;
      if (isActive()) updateControls();
    }
  };
  const library = libraryClipPicker(api, pinLibraryClip, isLibraryActive, () => {
    if (!saving) report('');
    updateControls();
  });
  const file = node('input');
  file.type = 'file';
  file.accept = '.mp4,video/mp4';
  file.setAttribute('aria-describedby', 'production-clip-size');
  const fileSize = node('p', 'Up to 32 MiB', 'production-clip-size muted');
  fileSize.id = 'production-clip-size';
  const fileField = field('MP4 from your computer', file);

  const title = node('input');
  title.type = 'text';
  title.maxLength = 300;
  title.placeholder = 'Use the file name';
  const jobId = node('input');
  jobId.type = 'text';
  jobId.maxLength = 200;
  const jobField = field('Higgsfield job ID (optional)', jobId);
  const recentVideos = recentHiggsfieldVideos(accountRequest, jobId, () => isActive() && fromHiggsfield(),
    () => saving, () => {
      report('');
      updateControls();
    });
  const jobInputGroup = node('div', undefined, 'production-job-input');
  jobInputGroup.append(jobField, recentVideos.browse);
  const fields = node('div', undefined, 'production-clip-fields');
  fields.append(field('Clip title (optional)', title), jobInputGroup, recentVideos.results);

  const destination = node('select');
  const destinationField = field('Use clip for', destination);
  const preview = node('a', 'Play linked take');
  const playback = node('div');
  const take = takePlayer(preview, playback);
  const canLinkTake = frame => frame.type !== 'note' && frame.shot_id;
  const selected = (current = activeBoard()) => current?.frames.find(frame => frame.id === destination.value && canLinkTake(frame));
  const updateDestinations = () => {
    const keep = destination.value;
    destination.replaceChildren(new Option(fromLibrary() ? 'Choose a pinned shot' : 'Add as new shot', ''));
    activeBoard()?.frames.forEach((frame, index) => {
      if (!canLinkTake(frame)) return;
      const label = `${index + 1}. ${frame.title || 'Untitled shot'}`;
      destination.add(new Option(label + (frame.production_take ? ' · Take linked' : ''), frame.id));
    });
    if ([...destination.options].some(option => option.value === keep)) destination.value = keep;
  };

  const form = node('form');
  const add = node('button', 'Add clip to project', 'primary');
  add.type = 'submit';
  const clear = button('Clear file', () => {
    file.value = '';
    chosenFile();
    file.focus();
  }, 'quiet');
  const actions = node('div', undefined, 'production-clip-actions');
  const unlink = button('Unlink take', async () => {
    const current = activeBoard();
    const frame = selected(current);
    if (saving || !frame?.production_take) return;
    const updated = structuredClone(current);
    delete updated.frames.find(item => item.id === frame.id).production_take;
    saving = true;
    updateControls();
    try {
      const result = await api(`/api/studio/boards/${encodeURIComponent(current.id)}`, {
        board: updated, expected_revision: current.revision,
      }, 'PUT');
      report('Take unlinked. Its MP4 is still in All references.');
      await refreshProductionClip(result.board);
    } catch (error) {
      report(error.message, true);
    } finally {
      saving = false;
      if (isActive()) updateControls();
    }
  }, 'quiet');
  actions.append(add, clear, unlink, preview);
  const feedback = node('p', '', 'production-clip-feedback muted');
  feedback.setAttribute('role', 'status');
  const report = (text, error = false) => {
    feedback.textContent = text || (fromLibrary() && destination.length === 1 ? pinHint : '');
    feedback.classList.toggle('error', error);
  };
  const updateControls = () => {
    const frame = selected();
    const higgsfield = fromHiggsfield();
    const useLibrary = fromLibrary();
    source.disabled = title.disabled = jobId.disabled = destination.disabled = unlink.disabled = saving;
    recentVideos.setDisabled(saving);
    library.setBusy(saving);
    file.disabled = saving || higgsfield || useLibrary;
    clear.disabled = saving || !file.files.length;
    const ready = useLibrary ? isLibraryActive() && frame && library.selectedId
      : higgsfield ? jobId.value.trim() : file.files.length;
    destinationField.hidden = destination.length === 1 || (useLibrary && !library.hasChoices);
    add.hidden = useLibrary && destinationField.hidden;
    add.disabled = saving || !ready;
    add.textContent = higgsfield
      ? (saving ? 'Importing completed clip…' : frame ? 'Link completed Higgsfield take' : 'Import completed Higgsfield clip')
      : (saving ? 'Saving clip…' : useLibrary || frame ? 'Link take to shot' : 'Add clip to project');
    unlink.hidden = !frame?.production_take;
    const id = frame?.production_take?.shot_id;
    take.set(id, state.desk.clips[id]);
  };
  const updateBoard = () => {
    updateDestinations();
    library.element.hidden = !fromLibrary();
    if (!feedback.textContent || feedback.textContent === pinHint) report('');
    updateControls();
    if (!saving && !library.element.hidden && loadLibraryOnShow) {
      loadLibraryOnShow = false;
      library.search();
    }
  };
  const chosenFile = () => {
    const clip = file.files[0];
    report('');
    if (clip && (!/\.mp4$/i.test(clip.name) || !clip.size || clip.size > maxSize)) {
      const error = clip.size > maxSize
        ? 'This file exceeds 32 MiB. Choose a smaller MP4.'
        : 'Choose a non-empty MP4 file.';
      file.value = '';
      report(error, true);
    }
    fileSize.textContent = file.files.length
      ? `${Math.ceil(file.files[0].size / 1024).toLocaleString()} KiB selected · 32 MiB maximum`
      : 'Up to 32 MiB';
    updateControls();
  };
  file.addEventListener('change', chosenFile);
  source.addEventListener('change', () => {
    const higgsfield = fromHiggsfield();
    const useLibrary = fromLibrary();
    fileField.hidden = fileSize.hidden = clear.hidden = higgsfield || useLibrary;
    fields.hidden = useLibrary;
    title.placeholder = higgsfield ? 'Use the default clip title' : 'Use the file name';
    jobField.firstElementChild.textContent = higgsfield ? 'Higgsfield job ID' : 'Higgsfield job ID (optional)';
    jobId.required = higgsfield;
    recentVideos.browse.hidden = !higgsfield;
    recentVideos.reset();
    library.reset();
    loadLibraryOnShow = useLibrary;
    report('');
    updateBoard();
  });
  jobId.addEventListener('input', () => {
    if (fromHiggsfield()) updateControls();
  });
  destination.addEventListener('change', () => {
    report('');
    updateControls();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const higgsfield = fromHiggsfield();
    const useLibrary = fromLibrary();
    const clip = file.files[0];
    const current = activeBoard();
    const frame = selected(current);
    if (!current || add.disabled || (!frame && (useLibrary || destination.value))) return;
    saving = true;
    updateControls();
    report(higgsfield ? 'Retrieving the completed Higgsfield clip…'
      : frame ? 'Linking the take to your shot…' : 'Adding the clip to your project…');
    const path = `/api/studio/boards/${encodeURIComponent(current.id)}`;
    try {
      let result;
      if (useLibrary) {
        result = await api(`${path}/attach-library-clip`, {
          shot_id: library.selectedId, frame_id: frame.id, expected_revision: current.revision,
        });
        library.clearSelection();
      } else {
        const payload = {
          title: title.value.trim(),
          higgsfield_job_id: jobId.value.trim(),
          ...(frame && {frame_id: frame.id, expected_revision: current.revision}),
        };
        if (!higgsfield) {
          payload.video_base64 = await file64(clip);
          payload.title ||= clip.name.replace(/\.mp4$/i, '').slice(0, 300);
        }
        result = higgsfield
          ? await accountRequest(`${path}/import-higgsfield-clip`, payload, {localReceipt: true})
          : await api(`${path}/import-clip`, payload);
        const keep = destination.value;
        const keepHiggsfield = higgsfield && fromHiggsfield();
        form.reset();
        recentVideos.reset();
        if (keepHiggsfield) source.value = 'higgsfield';
        destination.value = keep;
        chosenFile();
      }
      const text = frame
        ? (result.linked ? `Take linked to ${frame.title || 'your shot'}.` : 'This take is already linked to your shot.')
        : (result.added ? `Clip added to ${result.board.title}.` : `This clip is already in ${result.board.title}.`);
      if (isActive()) report(text);
      else toast(text);
      await refreshProductionClip(result.board);
    } catch (error) {
      if ([higgsfieldReconnectRequired, higgsfieldConnectionChanged].includes(error.code)) return;
      const text = error.status || error.message === 'Couldn’t read file.'
        ? error.message
        : higgsfield ? 'Couldn’t confirm the clip was added. Try importing the same Higgsfield job again.'
          : useLibrary ? 'Couldn’t confirm the library clip was linked. Try linking it again.'
            : 'Couldn’t confirm the clip was added. Try adding the same MP4 again.';
      if (isActive()) report(text, true);
      else toast(text);
    } finally {
      saving = false;
      if (isActive()) updateControls();
    }
  });
  updateBoard();
  form.append(sourceField, fileField, fileSize, library.element, destinationField, fields, actions, playback, feedback);
  const details = node('details', undefined, 'production-clip-return');
  details.append(node('summary', 'Add completed MP4'), form);
  details.addEventListener('toggle', () => { if (!details.open) take.close(); });
  return {
    details,
    dispose: take.close,
    updateBoard,
    updateControls,
    setHiggsfieldImportEnabled(enabled) {
      const option = [...source.options].find(item => item.value === 'higgsfield');
      if (enabled && !option) source.add(new Option('Completed Higgsfield job', 'higgsfield'));
      if (!enabled && option) {
        const selectedHiggsfield = fromHiggsfield();
        option.remove();
        if (selectedHiggsfield) {
          source.value = 'file';
          source.dispatchEvent(new Event('change'));
        }
      }
    },
  };
}

function higgsfieldAccount(api, setConnected) {
  const element = node('div', undefined, 'production-account');
  const feedback = node('p', '', 'muted');
  feedback.setAttribute('role', 'status');
  const actions = node('div', undefined, 'production-account-actions');
  const next = node('a', 'Continue on Higgsfield');
  next.target = '_blank';
  next.rel = 'noopener noreferrer';
  next.hidden = true;
  const route = '/api/studio/higgsfield/oauth';
  const messages = {
    idle: 'Connect your account to discover models and import completed jobs here.',
    pending: 'Finish signing in on Higgsfield.',
    connected: 'Connected to Higgsfield.',
    failed: 'Sign-in did not complete. Try connecting again.',
    'configuration-error': 'The local Higgsfield connection needs to be configured.',
  };
  let revision = 0;
  let timer;
  let authorization = null;
  let busy = false;
  let disposed = false;
  let status = {configured: false};
  const update = (replacement, error = '') => {
    clearTimeout(timer);
    status = replacement;
    element.hidden = !status.configured;
    const connected = status.state === 'connected';
    const pending = status.state === 'pending';
    setConnected(status.configured && connected);
    if (!pending) authorization = null;
    if (authorization) next.href = authorization;
    else next.removeAttribute('href');
    next.hidden = !authorization;
    signIn.hidden = connected || (pending && Boolean(authorization)) || status.state === 'configuration-error';
    disconnect.hidden = !connected && !pending;
    disconnect.textContent = pending ? 'Cancel sign-in' : 'Disconnect Director';
    signIn.disabled = disconnect.disabled = busy;
    feedback.textContent = error || status.message || messages[status.state] || '';
    feedback.classList.toggle('error', Boolean(error) || ['failed', 'configuration-error'].includes(status.state));
    if (pending && !busy) timer = setTimeout(poll, 1200);
  };
  const poll = async () => {
    const current = revision;
    try {
      const result = await api(route + '/status');
      if (!disposed && current === revision) update(result.status);
    } catch {
      if (!disposed && current === revision) update(status, 'Couldn’t check the sign-in. Trying again…');
    }
  };
  const action = async (work, restoreFocus) => {
    if (busy || disposed) return;
    const current = ++revision;
    busy = true;
    update(status);
    try {
      const result = await work();
      if (disposed || current !== revision) return;
      if (result.authorization_url) {
        const url = new URL(result.authorization_url);
        if (url.origin !== 'https://higgsfield.ai' || url.pathname !== '/_clerk/oauth/authorize'
            || url.username || url.password) throw new Error('Director could not confirm the Higgsfield sign-in address.');
        authorization = url.href;
      }
      busy = false;
      update(result.status || result);
      if (restoreFocus) {
        const focusTarget = authorization ? next : signIn;
        if (!focusTarget.hidden) focusTarget.focus();
      }
    } catch (error) {
      if (!disposed && current === revision) {
        busy = false;
        update(status, error.message);
      }
    }
  };
  const signIn = button('Sign in to Higgsfield', () => action(() => api(route + '/start', {}), true), 'quiet');
  const disconnect = button('Disconnect Director', () => action(() => api(route + '/disconnect', {}), true), 'quiet');
  actions.append(signIn, next, disconnect);
  element.append(node('h4', 'Higgsfield account'), feedback, actions);
  element.hidden = true;
  return {
    element,
    update,
    async request(path, payload, {localReceipt = false} = {}) {
      const current = revision;
      const native = status.state === 'connected';
      const changed = () => native && (disposed || busy || current !== revision || status.state !== 'connected');
      const changedError = () => Object.assign(Error('The Higgsfield connection changed.'), {code: higgsfieldConnectionChanged});
      if (changed()) throw changedError();
      let result;
      try {
        result = await api(path, payload);
      } catch (error) {
        if (changed()) throw changedError();
        if (error.code === higgsfieldReconnectRequired && native) {
          revision += 1;
          update({configured: true, state: 'failed', message: error.message});
          signIn.focus();
        }
        throw error;
      }
      // Clip import returns the saved local board and needs to refresh it after a connection change.
      if (!localReceipt && changed()) throw changedError();
      return result;
    },
    dispose() { disposed = true; revision += 1; clearTimeout(timer); },
  };
}

export function mountProduction(container, board, ctx) {
  const {api, pin, state, rememberBoard, refreshProductionClip} = ctx;
  container.replaceChildren();
  container.classList.add('production-panel');
  let alive = true;
  const isActive = () => alive && state.board?.id === board.id;
  let timer;
  let planTimer;
  let quote = null;
  const output = node('div', undefined, 'production-output');
  output.setAttribute('aria-live', 'polite');
  const message = (text, error = false) => {
    output.replaceChildren(node('p', text, error ? 'error' : 'muted'));
  };
  const run = async (control, work, enabled = () => true) => {
    control.disabled = true;
    try { await work(); }
    catch (error) {
      if (![higgsfieldReconnectRequired, higgsfieldConnectionChanged].includes(error.code)) message(error.message, true);
    }
    finally { if (alive) control.disabled = !enabled(); }
  };
  const save = async () => {
    const current = state.board?.id === board.id ? state.board : board;
    const response = await api(`/api/studio/boards/${board.id}`, {board: current, expected_revision: current.revision}, 'PUT');
    if (state.activeBoardIds.has(board.id)) rememberBoard(response.board);
  };
  const showJob = async (id) => {
    if (!alive || !container.isConnected) return;
    const {job} = await api(`/api/studio/jobs/${id}?board_id=${encodeURIComponent(board.id)}`);
    if (!alive) return;
    if (job.board_id && job.board_id !== board.id) throw new Error('This production belongs to another project.');
    if (['queued', 'running'].includes(job.status)) {
      message('Rendering your film locally…');
      timer = setTimeout(() => showJob(id).catch(error => message(error.message, true)), 1500);
    } else if (job.status === 'completed') {
      output.replaceChildren();
      if (job.result.url?.endsWith('.mp4')) {
        const video = node('video');
        video.controls = true;
        video.src = job.result.url;
        video.className = 'production-video';
        const audio = {
          'source-clips': 'Clip audio included',
          'silence-track': 'No source audio available',
          soundtrack: 'Soundtrack included',
          mixed: 'Soundtrack and clip audio included',
        }[job.result.audio] ?? 'Silent export';
        const timing = job.result.video_frames ? ` · ${job.result.video_frames} frames at ${job.result.fps} fps` : '';
        output.append(video, node('p', `${formatSeconds(job.result.duration)} seconds${timing} · ${job.result.width} × ${job.result.height} · ${audio}`, 'muted'));
      }
      if (job.result.url) {
        const link = node('a', 'Download MP4', 'production-download');
        link.href = job.result.url;
        link.download = '';
        output.append(link);
        if (/^\/exports\/[a-f0-9]{32}\.mp4$/.test(job.result.url)) {
          const kit = node('a', 'Download game cinematic', 'production-download');
          kit.href = job.result.url.replace(/\.mp4$/, '.cinematic.zip');
          kit.download = 'Director cinematic.zip';
          output.append(kit, node('p', 'Includes the finished film and a browser player. Extract the ZIP and open index.html to test the trigger, skip and return to play.', 'muted'));
        }
      }
      if (job.result.manifest_url) {
        const manifest = node('a', 'Render manifest');
        manifest.href = job.result.manifest_url;
        manifest.download = '';
        output.append(manifest);
      }
    } else message(job.error || `Local render ${job.status}.`, true);
  };

  container.append(node('h2', 'Make the cut'), node('p', 'Turn your ordered frames into a moving storyboard, or take the brief into your connected AI studio.', 'muted'));
  const local = node('section', undefined, 'production-section');
  local.append(node('h3', 'Local motion picture'), node('p', 'Edit imported motion clips and stills into an MP4 using your shot order and timings.', 'muted'));
  const resolution = node('select');
  for (const [value, label] of [['1280x720', 'Landscape · 1280 × 720'], ['720x1280', 'Portrait · 720 × 1280'], ['1920x1080', 'Landscape · 1920 × 1080'], ['1080x1920', 'Portrait · 1080 × 1920'], ['1080x1080', 'Square · 1080 × 1080']]) {
    const option = node('option', label); option.value = value; resolution.append(option);
  }
  const framing = node('select');
  for (const [value, label] of [['fill', 'Fill frame'], ['fit', 'Fit entire shot']]) {
    const option = node('option', label); option.value = value; framing.append(option);
  }
  const framingHint = node('p', '', 'muted');
  const explainFraming = () => {
    framingHint.textContent = framing.value === 'fit'
      ? 'Keep the full image. Stills hold steady and black bars fill unused space.'
      : 'Crop to the output shape. Stills get a slow camera push.';
  };
  framing.addEventListener('change', explainFraming);
  explainFraming();
  const clipAudio = node('input');
  clipAudio.type = 'checkbox';
  const audioLabel = node('label', undefined, 'production-field production-check');
  audioLabel.append(clipAudio, node('span', 'Include audio from clips'));
  const soundtrack = node('details', undefined, 'production-soundtrack');
  const soundtrackFile = node('input');
  soundtrackFile.type = 'file';
  soundtrackFile.accept = '.wav,.mp3,.m4a,.aac,.flac,.ogg,.opus';
  const soundtrackGain = node('input');
  soundtrackGain.type = 'range';
  soundtrackGain.min = '0';
  soundtrackGain.max = '100';
  soundtrackGain.value = '60';
  const gainField = field('Soundtrack level', soundtrackGain);
  gainField.classList.add('production-soundtrack-level');
  const gainValue = node('output');
  gainValue.setAttribute('aria-hidden', 'true');
  gainField.append(gainValue);
  const soundtrackControls = node('div');
  const updateGain = () => {
    gainValue.value = `${soundtrackGain.value}%`;
    soundtrackGain.setAttribute('aria-valuetext', `${soundtrackGain.value} percent`);
  };
  soundtrackGain.addEventListener('input', updateGain);
  soundtrackFile.addEventListener('change', () => {
    soundtrackControls.hidden = !soundtrackFile.files.length;
  });
  soundtrackControls.append(gainField, button('Remove soundtrack', () => {
    soundtrackFile.value = '';
    soundtrackGain.value = '60';
    updateGain();
    soundtrackControls.hidden = true;
    soundtrackFile.focus();
  }, 'quiet'));
  soundtrackControls.hidden = true;
  updateGain();
  soundtrack.append(node('summary', 'Add a soundtrack'), field('Soundtrack file', soundtrackFile),
    node('p', 'Audio up to 24 MiB. Starts at the first frame.', 'muted'), soundtrackControls);
  const render = button('Render local MP4', () => run(render, async () => {
    const [width, height] = resolution.value.split('x').map(Number);
    const settings = {width, height, fps: EDIT_FPS, framing: framing.value, include_clip_audio: clipAudio.checked};
    const track = soundtrackFile.files[0];
    if (track) {
      if (!track.size || track.size > 24 * 1024 * 1024) throw new Error('Choose a soundtrack file up to 24 MiB.');
      settings.soundtrack_name = track.name;
      settings.soundtrack_volume = Number(soundtrackGain.value) / 100;
      settings.soundtrack_base64 = await file64(track);
    }
    await save();
    const {job} = await api(`/api/studio/boards/${board.id}/render`, settings);
    await showJob(job.id);
  }), 'primary');
  local.append(field('Format', resolution), field('Framing', framing), framingHint, audioLabel, soundtrack, render);

  const subscription = node('section', undefined, 'production-section');
  subscription.append(node('h3', 'Bring your subscription'), node('p', 'Use your own signed-in Codex or Claude. The local planner sends this board to your selected host and returns a text plan; your account’s usage terms apply.', 'muted'));
  const host = node('select');
  for (const name of ['codex', 'claude']) { const option = node('option', name === 'codex' ? 'Codex · ChatGPT account' : 'Claude Code · Claude account'); option.value = name; host.append(option); }
  const instruction = node('textarea');
  instruction.rows = 3;
  instruction.value = 'Improve continuity and write a concise shot-by-shot directing plan.';
  const consent = node('input'); consent.type = 'checkbox';
  const planStatus = node('p', '', 'muted');
  planStatus.setAttribute('role', 'status');
  const planFailure = node('p', '', 'error');
  planFailure.setAttribute('aria-live', 'polite');
  planFailure.hidden = true;
  const savedPlan = node('div');
  const boardQuery = `board_id=${encodeURIComponent(board.id)}`;
  const planStatusPath = `/api/studio/production/status?${boardQuery}&job_kind=subscription-host`;
  const ownsPlan = job => job?.kind === 'subscription-host' && job.board_id === board.id;
  const pendingPlan = job => job?.status === 'queued' || job?.status === 'running';
  const planError = job => job.error || 'The subscription host did not return a plan.';
  let planHostAvailable = false;
  let currentPlanId;
  let displayedPlanId;
  let planRequest = 0;
  const currentRequest = request => isActive() && request === planRequest;
  const checkPlan = async () => {
    if (!isActive() || !currentPlanId) return;
    const request = ++planRequest;
    retryPlan.disabled = true;
    try {
      const {plan_status: status} = await api(`/api/studio/jobs/${encodeURIComponent(currentPlanId)}?${boardQuery}&include_plan_status=1`);
      if (!currentRequest(request)) return;
      const updated = status ?? await api(planStatusPath);
      if (currentRequest(request)) applyPlanStatus(updated);
    } catch {
      if (!currentRequest(request)) return;
      planStatus.textContent = 'Could not check this plan. Check its status again before starting another.';
      retryPlan.hidden = false;
    } finally {
      if (currentRequest(request)) retryPlan.disabled = false;
    }
  };
  const retryPlan = button('Check plan status again', checkPlan);
  retryPlan.hidden = true;
  const followPlan = job => {
    clearTimeout(planTimer);
    currentPlanId = job?.id;
    retryPlan.hidden = true;
    plan.disabled = Boolean(job) || !planHostAvailable;
    if (job) {
      planStatus.textContent = 'Your subscription host is preparing a text plan…';
      planTimer = setTimeout(checkPlan, 1500);
    }
  };
  const applyPlanStatus = status => {
    const plans = (status.jobs ?? []).filter(ownsPlan);
    const completed = status.latest_completed_plan === undefined
      ? plans.findLast(job => job.status === 'completed') : status.latest_completed_plan;
    const active = status.active_plan === undefined ? plans.findLast(pendingPlan) : status.active_plan;
    const attempt = status.latest_plan_attempt === undefined ? plans.at(-1) : status.latest_plan_attempt;
    const hasPlan = ownsPlan(completed) && completed.status === 'completed' &&
      typeof completed.result?.text === 'string' && completed.result.text.trim();
    const failure = ownsPlan(attempt) && !pendingPlan(attempt) && attempt.status !== 'completed' ? planError(attempt) : '';
    if (hasPlan && completed.id !== displayedPlanId) {
      displayedPlanId = completed.id;
      const job = completed;
      const text = job.result.text;
      const apply = button('Use plan in production', guard(() => {
        if (isActive()) return useReplyInProduction(ctx, board.id, text);
      }));
      savedPlan.replaceChildren(node('pre', text, 'production-plan'), apply);
      if (job.result.url) {
        const download = node('a', 'Download plan', 'production-download');
        download.href = job.result.url;
        download.download = '';
        savedPlan.append(download);
      }
    }
    const next = ownsPlan(active) && pendingPlan(active) ? active : null;
    followPlan(next);
    planFailure.textContent = next ? failure : '';
    planFailure.hidden = !planFailure.textContent;
    if (!next) planStatus.textContent = failure || (hasPlan ? 'Subscription plan ready.' : '');
  };
  const plan = button('Plan with my subscription', async () => {
    if (!isActive()) return;
    if (!consent.checked) {
      planStatus.textContent = 'Confirm sending this board to your subscription host first.';
      return;
    }
    const options = {host: host.value, instruction: instruction.value, confirm: true};
    const request = ++planRequest;
    plan.disabled = true;
    try {
      const {job} = await api(`/api/studio/boards/${board.id}/host-run`, options);
      if (!currentRequest(request)) return;
      planFailure.hidden = true;
      if (ownsPlan(job) && pendingPlan(job)) followPlan(job);
      else {
        const status = await api(planStatusPath);
        if (currentRequest(request)) applyPlanStatus(status);
      }
    } catch (error) {
      if (!currentRequest(request)) return;
      planStatus.textContent = error.message;
      plan.disabled = !planHostAvailable;
    }
  });
  plan.disabled = true;
  subscription.append(field('Signed-in host', host), field('Direction', instruction), field('Send this board and notes to my selected host', consent), plan, planStatus, planFailure, retryPlan, savedPlan);

  const remote = node('section', undefined, 'production-section');
  remote.append(node('h3', 'Higgsfield film production'), node('p', 'Connect the official Higgsfield MCP in your AI host. Sign in there with OAuth, discover live video models, approve the exact credit cost, then generate and track real jobs.', 'muted'));
  const copy = button('Copy film brief for my AI host', () => run(copy, async () => {
    await save();
    const result = await api(`/api/studio/boards/${board.id}/handoff`, {host: host.value});
    try { await navigator.clipboard.writeText(result.prompt); message('Film brief copied. Paste it into your connected AI host to review the quote.'); }
    catch { output.replaceChildren(node('pre', result.prompt, 'production-plan')); }
  }));
  const setup = node('details', undefined, 'production-setup');
  setup.append(node('summary', 'Connect your existing MCP host'));
  setup.append(node('pre', 'Codex:\ncodex mcp add higgsfield --url https://mcp.higgsfield.ai/mcp\ncodex mcp login higgsfield\n\nClaude Code:\nclaude mcp add --transport http higgsfield https://mcp.higgsfield.ai/mcp\nThen open Claude Code and use /mcp to sign in.', 'production-plan'));
  const docs = node('a', 'Official Higgsfield connection guide');
  docs.href = 'https://higgsfield.ai/enterprise-help-center/platform/integrations'; docs.target = '_blank'; docs.rel = 'noreferrer'; setup.append(docs);
  const accountRequest = (...args) => account.request(...args);
  const clipForm = completedClipForm({api, accountRequest, pin, state, refreshProductionClip}, isActive);

  const advanced = node('details', undefined, 'production-setup');
  advanced.hidden = true;
  advanced.append(node('summary', 'Generate video in Higgsfield'));
  const directInstructions = node('p', 'Review the exact credit cost before you submit a job.', 'muted');
  advanced.append(directInstructions);
  const args = node('textarea'); args.rows = 8; args.spellcheck = false;
  args.value = JSON.stringify({params: {model: '', prompt: '', duration: 5, aspect_ratio: '16:9'}}, null, 2);
  const raw = node('pre', '', 'production-plan');
  const responseDetails = node('details', undefined, 'production-setup');
  responseDetails.hidden = true;
  responseDetails.append(node('summary', 'Provider response'), raw);
  const showRaw = (result, open = false) => {
    raw.textContent = JSON.stringify(result, null, 2);
    responseDetails.hidden = false;
    responseDetails.open = open;
  };
  const catalogStatus = node('p', '', 'muted');
  catalogStatus.setAttribute('role', 'status');
  let catalogTool;
  let catalogAfter;
  let loadingModels = false;
  let catalogRevision = 0;
  const catalog = new Map();
  const canLoadModels = () => connectedForVideo && !loadingModels;
  const refreshCatalogActions = () => {
    discover.disabled = !canLoadModels();
    moreModels.hidden = !catalogAfter;
    moreModels.disabled = !catalogAfter || !canLoadModels();
  };
  const loadModels = async (after) => {
    if (!canLoadModels()) return;
    const revision = ++catalogRevision;
    loadingModels = true;
    refreshCatalogActions();
    catalogStatus.textContent = 'Loading video models…';
    try {
      if (!after) {
        const discovery = await accountRequest('/api/studio/higgsfield/discover', {});
        if (!isActive() || revision !== catalogRevision) return;
        catalogTool = discovery.tools.find(tool => tool.name === 'models_explore')
          ?? discovery.tools.find(tool => tool.name === 'models_list');
        if (!catalogTool) throw new Error('Higgsfield’s video model catalog is unavailable through this connection.');
      }
      const arguments_ = {type: 'video', limit: 20};
      if (catalogTool.name === 'models_explore') arguments_.action = 'list';
      if (after) arguments_.after = after;
      const response = await accountRequest('/api/studio/higgsfield/call', {name: catalogTool.name, arguments: arguments_});
      if (!isActive() || revision !== catalogRevision) return;
      showRaw(response);
      const body = higgsfieldToolBody(response.result);
      if (!Array.isArray(body?.items)) throw new Error('Higgsfield did not return a recognizable video model catalog.');
      if (!after) catalog.clear();
      for (const item of body.items) {
        if (typeof item?.id === 'string') catalog.set(item.id, item);
      }
      const supportsAfter = catalogTool.name === 'models_list' || Boolean(catalogTool.inputSchema?.properties?.after);
      catalogAfter = supportsAfter && body.has_more === true && typeof body.next_page_token === 'string' && body.next_page_token !== after
        ? body.next_page_token : null;
      guided.setCatalog([...catalog.values()], Boolean(catalogAfter));
      catalogStatus.textContent = '';
    } catch (error) {
      if (isActive() && revision === catalogRevision) catalogStatus.textContent = '';
      throw error;
    } finally {
      if (isActive() && revision === catalogRevision) {
        loadingModels = false;
        refreshCatalogActions();
      }
    }
  };
  const discover = button('Discover live video models', () => run(discover, () => loadModels(), canLoadModels));
  const moreModels = button('Load more video models', () => run(moreModels, () => loadModels(catalogAfter),
    () => Boolean(catalogAfter) && canLoadModels()));
  moreModels.hidden = true;
  const approval = node('input'); approval.type = 'checkbox';
  const importConsent = node('input'); importConsent.type = 'checkbox';
  const manual = node('input'); manual.type = 'checkbox';
  const manualLabel = field('Use advanced video parameters', manual);
  manualLabel.classList.add('production-check');
  const technical = node('div');
  technical.hidden = true;
  technical.append(field('Video parameters · use the live schema and model IDs', args),
    field('I authorize Higgsfield to import any HTTPS media references when quoting', importConsent));
  const quoteCost = node('p', '', 'muted');
  quoteCost.setAttribute('role', 'status');
  const quoteReview = node('pre', '', 'production-plan');
  quoteReview.hidden = true;
  const approveLabel = field('I approve the exact quoted parameters and credit cost', approval);
  let argumentsRevision = 0;
  let guidedArguments = null;
  let connectedForVideo = false;
  let quoting = false;
  const quoteReady = () => connectedForVideo && !quoting && (manual.checked || Boolean(guidedArguments));
  const canSubmit = () => Boolean(quote && approval.checked);
  const submit = button('Submit approved video job', () => run(submit, async () => {
    if (!quote || !approval.checked) throw new Error('Obtain a quote and explicitly approve its displayed credit cost.');
    const accepted = quote; quote = null; submit.disabled = true; approval.checked = false;
    approveLabel.hidden = submit.hidden = true;
    try {
      const result = await accountRequest('/api/studio/higgsfield/call', {name: 'generate_video', arguments: accepted.generation_arguments, quote_id: accepted.quote_id, confirm_spend: true});
      showRaw(result, true);
      message('Provider response received. A job is submitted only if the response contains a real job ID. For an unknown outcome, check status before any retry.');
    } catch (error) {
      if (![higgsfieldReconnectRequired, higgsfieldConnectionChanged].includes(error.code)) throw error;
      const text = 'Director could not confirm this submission. Check the submitting account’s Higgsfield job history before submitting again.';
      if (isActive()) message(text, true);
      else toast(text);
    }
  }, canSubmit));
  submit.disabled = true;
  approval.addEventListener('change', () => { submit.disabled = !canSubmit(); });
  const quoteButton = button('Quote these video parameters', () => run(quoteButton, async () => {
    invalidateQuote(false);
    quoting = true;
    quoteButton.disabled = true;
    const revision = argumentsRevision;
    try {
      const arguments_ = manual.checked ? JSON.parse(args.value) : guidedArguments;
      if (!arguments_) return;
      const result = await accountRequest('/api/studio/higgsfield/call', {name: 'estimate_video_cost',
        arguments: arguments_, confirm_reference_upload: manual.checked && importConsent.checked});
      if (!isActive() || revision !== argumentsRevision) return;
      showRaw(result);
      if (!result.quote_id) {
        quoteCost.textContent = 'Higgsfield returned no usable quote. Check the provider response.';
        responseDetails.open = true;
        return;
      }
      const body = higgsfieldToolBody(result.result);
      const review = {request: arguments_};
      if (body?.adjustments) review.provider_adjustments = body.adjustments;
      quoteReview.textContent = JSON.stringify(review, null, 2);
      quoteReview.hidden = false;
      quoteCost.textContent = `${result.credits} credits · Review the request and any provider adjustments. The quote expires in ten minutes.`;
      quote = result;
      approveLabel.hidden = submit.hidden = false;
    } finally {
      quoting = false;
    }
  }, quoteReady));
  const invalidateQuote = (clearImportConsent = true) => {
    argumentsRevision += 1;
    quote = null; submit.disabled = true; approval.checked = false;
    if (clearImportConsent) importConsent.checked = false;
    approveLabel.hidden = submit.hidden = true;
    quoteReview.hidden = true;
    quoteCost.textContent = '';
    quoteReview.textContent = '';
    quoteButton.disabled = !quoteReady();
  };
  const guided = guidedHiggsfieldVideo({
    node, field, getFrames: () => state.board?.id === board.id ? state.board.frames : board.frames,
    onChange: value => {
      guidedArguments = value;
      if (!manual.checked) invalidateQuote();
    },
  });
  invalidateQuote();
  manual.addEventListener('change', () => {
    guided.element.hidden = manual.checked;
    technical.hidden = !manual.checked;
    invalidateQuote();
  });
  args.addEventListener('input', invalidateQuote);
  importConsent.addEventListener('change', () => invalidateQuote(false));
  const jobId = node('input'); jobId.type = 'text'; jobId.placeholder = 'Returned Higgsfield job ID';
  const status = button('Check job status', () => run(status, async () => {
    if (!jobId.value.trim()) throw new Error('Enter a real job ID returned by Higgsfield.');
    showRaw(await accountRequest('/api/studio/higgsfield/call', {name: 'jobs_wait', arguments: {jobs: [{index: 0, job_id: jobId.value.trim()}], timeout_seconds: 0}}), true);
  }));
  const modelActions = node('div', undefined, 'row');
  modelActions.append(discover, moreModels);
  advanced.append(modelActions, catalogStatus, guided.element, manualLabel, technical, quoteButton,
    quoteCost, quoteReview, approveLabel, submit, field('Existing video job', jobId), status, responseDetails);
  const setVideoConnection = connected => {
    clipForm.setHiggsfieldImportEnabled(connected);
    connectedForVideo = connected;
    advanced.hidden = !connected;
    if (!connected) {
      catalogRevision += 1;
      catalogAfter = null;
      loadingModels = false;
      catalog.clear();
      raw.textContent = catalogStatus.textContent = '';
      responseDetails.hidden = true;
      guided.resetCatalog();
      invalidateQuote();
    } else {
      quoteButton.disabled = !quoteReady();
    }
    refreshCatalogActions();
  };
  const account = higgsfieldAccount(api, setVideoConnection);
  remote.append(copy, account.element, clipForm.details, setup, advanced);
  container.append(local, subscription, remote, output);
  api(planStatusPath).then(result => {
    if (!isActive()) return;
    if (result.higgsfield?.oauth?.configured) {
      account.update(result.higgsfield.oauth);
    } else {
      setVideoConnection(result.higgsfield?.remote_token_configured === true);
    }
    if (!result.ffmpeg_available) { render.disabled = true; local.append(node('p', 'Install FFmpeg on PATH to enable local MP4 export.', 'muted')); }
    for (const option of host.options) option.disabled = !result.hosts[option.value];
    const installed = [...host.options].find(option => !option.disabled);
    planHostAvailable = Boolean(installed);
    plan.disabled = !planHostAvailable;
    if (installed) host.value = installed.value;
    else subscription.append(node('p', 'Install an official Codex or Claude Code CLI and sign in using its native login. You can still copy a film brief for your chat app.', 'muted'));
    applyPlanStatus(result);
  }).catch(error => { if (isActive()) message(error.message, true); });
  return {
    updateBoard() {
      if (!isActive()) return;
      clipForm.updateBoard();
      guided.refreshFrames();
    },
    refreshClips() { if (isActive()) clipForm.updateControls(); },
    dispose() { alive = false; clearTimeout(timer); clearTimeout(planTimer); account.dispose(); clipForm.dispose(); },
  };
}
