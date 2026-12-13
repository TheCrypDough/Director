// These are frames in the local edit. Source timecodes use the source's own rate.
export const EDIT_FPS = 24;
export const MIN_SECONDS = 1 / EDIT_FPS;
export const MAX_SECONDS = 60;
export const MAX_EDIT_FRAMES = MAX_SECONDS * EDIT_FPS;

// Match the renderer's Python round(duration * fps), including ties to even.
export function shotFrames(seconds) {
  const exact = seconds * EDIT_FPS;
  const whole = Math.floor(exact);
  const rounded = exact - whole === 0.5 ? whole + (whole % 2) : Math.round(exact);
  return Math.max(1, rounded);
}

export function formatSeconds(seconds) {
  return String(Number(Number(seconds).toFixed(3)));
}

export function timelineSummary(entries) {
  const count = entries.reduce((sum, entry) =>
    entry.type === "note" ? sum : sum + shotFrames(entry.duration), 0);
  return `${formatSeconds(count / EDIT_FPS)} s · ${count} ${count === 1 ? "frame" : "frames"}`;
}

// Only the edited field drives the other. Opening a form, editing a caption or
// reading a rounded label must never quantize imported seconds.
export function connectTiming(seconds, frames) {
  function readSeconds() {
    frames.value = seconds.validity.valid ? String(shotFrames(seconds.valueAsNumber)) : "";
  }
  readSeconds();
  seconds.addEventListener("input", readSeconds);
  frames.addEventListener("input", () => {
    if (frames.validity.valid) seconds.value = String(frames.valueAsNumber / EDIT_FPS);
  });
}
