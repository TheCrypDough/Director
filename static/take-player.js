import { mountClipPreview } from "./clip-preview.js";
import { modalSignal } from "./ui.js";

// Keep the original link for opening a new tab. Plain clicks play in place so
// an unsupported codec can be handled without losing the current edit.
export function takePlayer(link, slot) {
  let shotId, source, controller;
  function close() {
    controller?.abort();
    controller = null;
    slot.querySelector("video")?.pause();
    slot.replaceChildren();
    slot.hidden = true;
    link.setAttribute("aria-expanded", "false");
  }
  function set(id, url) {
    if (id === shotId && url === source) return;
    close();
    shotId = id;
    source = url;
    link.hidden = !source;
    if (source) link.href = source;
    else link.removeAttribute("href");
  }
  link.target = "_blank";
  link.rel = "noopener";
  link.hidden = slot.hidden = true;
  link.onclick = event => {
    if (!source || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button) return;
    event.preventDefault();
    if (controller) return close();
    controller = new AbortController();
    const {signal} = controller;
    const video = document.createElement("video");
    video.controls = video.playsInline = true;
    video.className = "production-video";
    video.setAttribute("aria-label", link.textContent);
    const controls = document.createElement("div");
    slot.replaceChildren(video, controls);
    slot.hidden = false;
    link.setAttribute("aria-expanded", "true");
    mountClipPreview(controls, {id: shotId, video, manual: true, signal});
    video.src = source;
    video.play().catch(() => {}); // Native controls remain available if autoplay is blocked.
    window.addEventListener("hashchange", close, {signal, once: true});
    window.addEventListener("pagehide", close, {signal, once: true});
    if (link.closest("dialog")) modalSignal(link).addEventListener("abort", close, {signal, once: true});
  };
  return {set, close};
}
