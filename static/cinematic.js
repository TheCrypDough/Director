/**
 * Bind a game's CustomEvent to its dedicated video and native Skip button.
 * onControl(false) suspends game input. onControl(true) restores it.
 * onFinish(reason, error) runs once per playback with ended, skip, error or
 * unbind. The returned function detaches and restores game input if needed.
 */
export function bindCinematic({ target, event, video, skip, onControl = () => {}, onFinish = () => {} }) {
  if (typeof event !== 'string' || !event.trim() || typeof target?.addEventListener !== 'function' ||
      video?.localName !== 'video' || skip?.localName !== 'button' ||
      typeof onControl !== 'function' || typeof onFinish !== 'function') {
    throw new TypeError('Bind a named game event, a video and a native Skip button.');
  }

  const GameEvent = video.ownerDocument?.defaultView?.CustomEvent ?? globalThis.CustomEvent;
  let active;
  let unbound = false;

  function reset() {
    video.pause();
    try {
      video.currentTime = 0;
    } catch {
      // Seeking is unavailable for some failed or uninitialized media sources.
    }
    video.hidden = true;
    skip.hidden = true;
  }

  function finish(reason, run = active, error) {
    if (!run || run !== active) return;
    active = undefined;
    reset();
    try {
      onControl(true);
    } finally {
      if (!active && run.focus?.isConnected !== false) run.focus?.focus?.({ preventScroll: true });
      onFinish(reason, error);
    }
  }

  function start(trigger) {
    if (active || unbound || !(trigger instanceof GameEvent)) return;
    const run = { focus: video.ownerDocument?.activeElement };
    active = run;
    video.hidden = false;
    skip.hidden = false;
    skip.disabled = false;

    try {
      onControl(false);
      if (active !== run) return;
      skip.focus({ preventScroll: true });
      if (active !== run) return;
      // Call play synchronously so a game action can supply browser activation.
      // A rejected promise from an earlier playback cannot stop a newer one.
      Promise.resolve(video.play()).catch(error => finish('error', run, error));
    } catch (error) {
      finish('error', run, error);
    }
  }

  const ended = () => finish('ended');
  const skipped = () => finish('skip');
  const failed = () => finish('error', active, video.error);

  skip.type = 'button';
  if (!skip.textContent.trim() && !skip.getAttribute('aria-label')?.trim() && !skip.getAttribute('aria-labelledby')?.trim()) {
    skip.textContent = 'Skip cinematic';
  }
  video.autoplay = false;
  video.loop = false;
  reset();
  target.addEventListener(event, start);
  video.addEventListener('ended', ended);
  video.addEventListener('error', failed);
  skip.addEventListener('click', skipped);

  return function unbind() {
    if (unbound) return;
    unbound = true;
    target.removeEventListener(event, start);
    video.removeEventListener('ended', ended);
    video.removeEventListener('error', failed);
    skip.removeEventListener('click', skipped);
    finish('unbind');
  };
}
