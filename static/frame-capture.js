import {$, h, icon} from "./ui.js";
import {mountClipCuts} from "./clip-cuts.js";

export function frameTimeLabel(milliseconds) {
  const hours = Math.floor(milliseconds / 3600000);
  const minutes = String(Math.floor(milliseconds / 60000) % 60).padStart(2, "0");
  const seconds = String(Math.floor(milliseconds / 1000) % 60).padStart(2, "0");
  const fraction = String(milliseconds % 1000).padStart(3, "0");
  return `${hours ? `${hours}:` : ""}${minutes}:${seconds}.${fraction}`;
}

export function mountFrameCapture(shelf, {shot, video, ctx, shotTypes, signal, seekPausedFrame, openFrame, pinFrame}) {
  shelf.innerHTML = `<div class="frame-capture-trigger">
    <button type="button" data-frame-toggle aria-expanded="false" aria-controls="frame-capture-form">${icon("save")} Save a frame</button>
  </div>
  <form id="frame-capture-form" class="frame-capture-form" data-frame-form aria-labelledby="frame-capture-title" hidden>
    <header class="frame-capture-head">
      <h3 id="frame-capture-title">Save a frame</h3>
      <span class="frame-capture-timecode" data-frame-timecode aria-hidden="true">00:00.000</span>
    </header>
    <div class="frame-capture-position">
      <label class="frame-capture-scrub">Clip position
        <input type="range" data-frame-scrub min="0" max="0" step="1" value="0">
      </label>
      <label>Time (ms)<input name="time_ms" type="number" min="0" step="1" inputmode="numeric" required></label>
      <button type="button" data-frame-playhead>Use playhead</button>
    </div>
    <div data-frame-cuts hidden></div>
    <div class="frame-capture-fields form-grid">
      <label>Shot type<input name="shot_size" list="clip-frame-types" placeholder="Choose or enter a shot type" maxlength="300" required></label>
      <datalist id="clip-frame-types">${shotTypes.map(type => `<option value="${h(type)}"></option>`).join("")}</datalist>
      <label>Title <span class="muted">(optional)</span><input name="title" maxlength="300"></label>
    </div>
    <div class="frame-capture-actions">
      <button type="submit" class="primary" data-frame-submit>Save still</button>
      <p class="muted frame-capture-note">The full-resolution still stays in this workspace with its source and usage rights.</p>
    </div>
    <p class="frame-capture-status" role="status" aria-atomic="true" data-frame-status></p>
    <div class="row frame-capture-result" data-frame-result hidden>
      <button type="button" data-frame-open>Open saved shot</button>
      <button type="button" data-frame-pin>${icon("plus")} Pin saved shot to canvas</button>
      <button type="button" data-frame-recovery hidden>Open Archive &amp; Trash</button>
    </div>
  </form>`;
  const toggle = $("[data-frame-toggle]", shelf);
  const form = $("[data-frame-form]", shelf);
  const {time_ms: time, shot_size: shotType, title} = form.elements;
  const scrub = $("[data-frame-scrub]", form);
  const clock = $("[data-frame-timecode]", form);
  const playhead = $("[data-frame-playhead]", form);
  const submit = $("[data-frame-submit]", form);
  const status = $("[data-frame-status]", form);
  const result = $("[data-frame-result]", form);
  const open = $("[data-frame-open]", result);
  const pin = $("[data-frame-pin]", result);
  const recovery = $("[data-frame-recovery]", result);
  let mountedCuts = false;
  let request;
  let timer;
  let busy = false;
  let previewTime = null;
  let saved;
  const listeners = {signal};

  function lastMs() {
    return video.videoWidth && !video.error && Number.isFinite(video.duration) && video.duration > 0
      ? Math.ceil(video.duration * 1000) - 1 : null;
  }

  function report(message, error = false) {
    if (status.textContent !== message) status.textContent = message;
    status.classList.toggle("error", error);
  }

  function syncControls() {
    const end = lastMs();
    const inactive = saved?.lifecycle_state && saved.lifecycle_state !== "active";
    time.max = scrub.max = String(end ?? 0);
    time.disabled = scrub.disabled = playhead.disabled = busy || end === null;
    shotType.disabled = title.disabled = toggle.disabled = busy;
    submit.disabled = busy || previewTime === null || Boolean(saved);
    open.disabled = pin.disabled = recovery.disabled = busy;
    pin.hidden = Boolean(inactive);
    recovery.hidden = !inactive;
    result.hidden = !saved;
  }

  function cancelPreview() {
    clearTimeout(timer);
    request?.abort();
    request = undefined;
    previewTime = null;
  }

  function showTime(milliseconds) {
    time.value = scrub.value = String(milliseconds);
    clock.textContent = frameTimeLabel(milliseconds);
    scrub.setAttribute("aria-valuetext", clock.textContent);
  }

  function usePlayhead() {
    const end = lastMs();
    if (end === null) {
      syncControls();
      report(video.error || video.readyState >= HTMLMediaElement.HAVE_METADATA
        ? "The clip could not be previewed. Choose Make playable preview and try again."
        : "Loading clip timing…", Boolean(video.error));
      return;
    }
    selectTime(Math.min(end, Math.max(0, Math.floor(video.currentTime * 1000 + 0.000001))), 0);
  }

  function selectTime(milliseconds, delay = 70) {
    if (form.hidden || busy) return;
    const end = lastMs();
    const current = end !== null && Number.isInteger(milliseconds) && milliseconds >= 0 && milliseconds <= end;
    if (current && previewTime === milliseconds && video.paused && !video.seeking) return;
    cancelPreview();
    saved = undefined;
    syncControls();
    if (!current) {
      report(end === null ? "Load a playable clip preview to choose a frame."
        : `Enter a whole number from 0 to ${end} milliseconds.`, true);
      return;
    }
    const controller = new AbortController();
    request = controller;
    showTime(milliseconds);
    video.pause();
    report("Seeking to frame…");
    timer = setTimeout(async () => {
      const reached = await seekPausedFrame(video, milliseconds / 1000, controller.signal);
      if (controller.signal.aborted || signal.aborted || request !== controller) return;
      request = undefined;
      previewTime = reached ? milliseconds : null;
      syncControls();
      report(reached ? "" : "That frame could not be previewed. Try another position or make a playable preview.", !reached);
    }, delay);
  }

  toggle.addEventListener("click", () => {
    const expanded = form.hidden;
    form.hidden = !expanded;
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.innerHTML = expanded ? icon("close") : `${icon("save")} Save a frame`;
    if (expanded) toggle.setAttribute("aria-label", "Close frame picker");
    else toggle.removeAttribute("aria-label");
    if (!expanded) return cancelPreview();
    video.preload = "auto";
    video.pause();
    usePlayhead();
    if (!mountedCuts) {
      mountedCuts = true;
      mountClipCuts($("[data-frame-cuts]", form), ctx, shot.id, value => selectTime(value, 0), signal);
    }
  }, listeners);
  time.addEventListener("input", () => selectTime(time.valueAsNumber), listeners);
  scrub.addEventListener("input", () => selectTime(scrub.valueAsNumber), listeners);
  playhead.addEventListener("click", usePlayhead, listeners);
  shotType.addEventListener("input", () => shotType.setCustomValidity(""), listeners);

  function followPlayhead() {
    if (!form.hidden && !busy && !request && video.paused && !video.seeking) usePlayhead();
  }

  for (const event of ["loadedmetadata", "pause"]) video.addEventListener(event, followPlayhead, listeners);
  video.addEventListener("seeked", () => {
    if (request || busy || form.hidden || !video.paused || document.activeElement === time) return;
    if (previewTime !== null && Math.abs(video.currentTime - previewTime / 1000) >= 0.0005) cancelPreview();
    followPlayhead();
  }, listeners);
  video.addEventListener("play", () => {
    if (form.hidden) return;
    if (busy) return video.pause();
    cancelPreview();
    saved = undefined;
    syncControls();
    report("Pause the clip or use the playhead to choose a frame.");
  }, listeners);
  for (const event of ["emptied", "error"]) video.addEventListener(event, () => {
    cancelPreview();
    if (!form.hidden) usePlayhead();
  }, listeners);
  signal.addEventListener("abort", cancelPreview, {once: true});

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (previewTime === null || busy || saved || !video.paused || video.seeking) return;
    const framing = shotType.value.trim();
    if (!framing) {
      shotType.setCustomValidity("Choose or enter a shot type for this frame.");
      shotType.reportValidity();
      return;
    }
    const name = title.value.trim();
    const position = previewTime;
    const focusResult = document.activeElement === submit;
    busy = true;
    syncControls();
    report("Saving the full-resolution still…");
    try {
      const {shot: frame, created} = await ctx.api(`/api/shots/${encodeURIComponent(shot.id)}/frame`, {
        time_ms: position, shot_size: framing, ...(name ? {title: name} : {}),
      }, "POST", {signal});
      if (signal.aborted) return;
      saved = frame;
      const message = frame.lifecycle_state && frame.lifecycle_state !== "active"
        ? "This frame is in Archive & Trash"
        : created ? "Saved in All references" : "Already saved in All references";
      report(`${message} · ${frame.shot_size} · ${frame.title}`);
    } catch (error) {
      if (!signal.aborted) report(error.message || "The frame could not be saved. Try again.", true);
    } finally {
      if (!signal.aborted) {
        busy = false;
        syncControls();
        if (focusResult) (saved ? open : submit).focus();
      }
    }
  }, listeners);

  open.addEventListener("click", () => openFrame(saved), listeners);
  recovery.addEventListener("click", () => {
    ctx.state.shotRecoveryOrigin = location.hash;
    ctx.go("shot-archive");
  }, listeners);
  pin.addEventListener("click", async () => {
    if (busy || !saved) return;
    busy = true;
    syncControls();
    try {
      await pinFrame(saved);
    } catch (error) {
      if (!signal.aborted) report(error.message || "The saved shot could not be pinned. Try again.", true);
    } finally {
      if (!signal.aborted) {
        busy = false;
        syncControls();
        pin.focus();
      }
    }
  }, listeners);
  syncControls();
}
