import { $, clipPreview } from "./ui.js";

function mountClipPreview(controls, { id, video, mediaFragment = "", manual = false, onError, onPreview, signal }) {
  controls.innerHTML = `<div class="row">
    <button type="button" data-make-clip-preview ${manual ? "" : "hidden"}>Make playable preview</button>
    <span class="muted" role="status" aria-atomic="true" data-preview-status></span>
  </div>`;
  const button = $("[data-make-clip-preview]", controls);
  const status = $("[data-preview-status]", controls);
  const lifetime = new AbortController();
  const listeners = { signal: lifetime.signal };
  let previewUrl = "";
  let loading = false;

  function dispose() {
    if (lifetime.signal.aborted) return;
    lifetime.abort();
    video.pause();
    if (previewUrl) {
      video.removeAttribute("src");
      video.load();
      URL.revokeObjectURL(previewUrl);
      previewUrl = "";
    }
  }
  signal?.addEventListener("abort", dispose, { ...listeners, once: true });
  if (signal?.aborted) dispose();

  function reportError() {
    if (previewUrl) {
      if (!loading) {
        status.textContent = "This browser could not play the temporary preview.";
        button.disabled = false;
      }
    } else {
      button.hidden = false;
      if (!loading) status.textContent =
        "This browser could not play the original clip. You can make a temporary preview on this device.";
      onError?.();
    }
  }
  video.addEventListener("error", reportError, listeners);
  video.addEventListener("loadedmetadata", () => {
    // Browsers may accept the audio stream while silently dropping video.
    if (!video.videoWidth) return reportError();
    if (previewUrl) status.textContent = "Temporary preview ready. Press Play to watch.";
  }, listeners);
  if (!lifetime.signal.aborted && video.error) reportError();

  button.addEventListener("click", async () => {
    loading = true;
    button.disabled = true;
    status.textContent = "Making a temporary preview on this device…";
    onPreview?.();
    try {
      const blob = await clipPreview(id, lifetime.signal);
      if (lifetime.signal.aborted) return;
      const previousUrl = previewUrl;
      previewUrl = URL.createObjectURL(blob);
      video.pause();
      // Keep the Field guide's excerpt on the player. Revoke only the bare blob URL.
      video.src = previewUrl + mediaFragment;
      if (previousUrl) URL.revokeObjectURL(previousUrl);
      status.textContent = "Loading temporary preview…";
    } catch (error) {
      if (!lifetime.signal.aborted) {
        status.textContent = error.message || "Couldn’t make a temporary preview.";
        button.disabled = false;
      }
    } finally {
      loading = false;
    }
  }, listeners);

  return { dispose, get temporary() { return loading || Boolean(previewUrl); } };
}

export { mountClipPreview };
