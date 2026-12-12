import { $, h, modalSignal } from "./ui.js";
import { dragShot } from "./canvas-dock.js";
import { detail } from "./library.js";

const filterFields = [
  "collection", "film", "year", "media_type", "camera", "lens", "lens_size", "optical_format", "film_format",
  "aspect_ratio", "tag", "time_period",
];
const frameLimit = 6;
const releaseLookups = new WeakMap();
const shotId = /^shot-[0-9a-f]{20}$/;

async function findFrames(api, query, signal) {
  const unlistedYear = !query.has("year");
  const frames = new Map();
  let page = 1;
  let pages;
  // The blank year facet is omitted by catalog search. Check a bounded sample of
  // the title's results and keep only shots whose year is also unlisted.
  const maxPages = unlistedYear ? 4 : 1;
  query.set("page_size", unlistedYear ? "48" : "24");
  do {
    signal.throwIfAborted();
    query.set("page", String(page));
    const result = await api(`/api/shots?${query}`, undefined, undefined, {signal});
    pages = result.pages;
    for (const shot of result.shots) {
      if (unlistedYear && String(shot.year ?? "").trim()) continue;
      if (!shotId.test(shot.id) || frames.has(shot.id)) continue;
      const localUrl = `/media/${shot.id}`;
      const thumbnail = [shot.thumbnail_url, shot.image_url].find(url => url === localUrl) || "";
      if (thumbnail) frames.set(shot.id, {...shot, thumbnail_url: thumbnail, image_url: localUrl});
    }
    page += 1;
  } while (frames.size < frameLimit && page <= Math.min(maxPages, pages));

  const framing = new Map();
  for (const shot of frames.values()) {
    const size = shot.shot_size?.trim().toLocaleLowerCase();
    if (size && !framing.has(size)) framing.set(size, shot);
  }
  const shots = [...new Set([...framing.values(), ...frames.values()])].slice(0, frameLimit);
  return {shots, sampled: page <= pages};
}

function lookupFrames(api, query, signal) {
  if (!releaseLookups.has(signal)) releaseLookups.set(signal, new Map());
  const lookups = releaseLookups.get(signal);
  const key = query.toString();
  let request = lookups.get(key);
  if (!request) {
    if (lookups.size >= 12) lookups.delete(lookups.keys().next().value);
    request = findFrames(api, query, signal).catch(error => {
      if (lookups.get(key) === request) lookups.delete(key);
      throw error;
    });
    lookups.set(key, request);
  }
  return request;
}

export function mountReleaseFrames(el, ctx, filters) {
  const dialog = el.closest("dialog");
  const signal = modalSignal(el);
  el.classList.add("release-frames");
  el.innerHTML = `<div class="release-frames-head">
    <h3>Local frames</h3><span class="release-frames-hint" hidden>Drag to Canvas</span>
  </div>
  <p class="release-frames-status" role="status" data-release-frames-status></p>
  <div class="release-frames-grid" data-release-frames-grid></div>
  <button type="button" data-release-frames-retry hidden>Retry frames</button>`;
  const heading = $("h3", el);
  const hint = $(".release-frames-hint", el);
  const status = $("[data-release-frames-status]", el);
  const grid = $("[data-release-frames-grid]", el);
  const retry = $("[data-release-frames-retry]", el);
  const active = () => !signal.aborted && dialog.open && status.isConnected;

  async function load(focus = false) {
    const query = new URLSearchParams();
    for (const key of filterFields) {
      if (filters[key]?.trim()) query.set(key, filters[key].trim());
    }
    retry.hidden = true;
    status.textContent = "Loading local frames…";
    grid.setAttribute("aria-busy", "true");
    try {
      const {shots, sampled} = await lookupFrames(ctx.api, query, signal);
      if (!active()) return;
      hint.hidden = !shots.length;
      status.classList.toggle("release-frames-announcement", Boolean(shots.length));
      status.textContent = shots.length ? `${shots.length} local ${shots.length === 1 ? "frame" : "frames"} shown.`
        : sampled ? "No matching frames in this preview." : "No local frames match this release and its filters.";
      grid.innerHTML = shots.map(shot => {
        const framing = shot.shot_size?.trim() || "Framing unlisted";
        const subject = shot.subject_title || shot.title;
        return `<button type="button" class="release-frame" data-release-frame="${h(shot.id)}"
          aria-label="${h(subject ? `Inspect ${subject}. ${framing}` : `Inspect frame. ${framing}`)}">
          <span class="release-frame-image"><img src="${h(shot.thumbnail_url)}" alt="" loading="lazy" decoding="async" draggable="false"></span>
          <span class="release-frame-caption">${h(framing)}</span>
        </button>`;
      }).join("");
      shots.forEach((shot, index) => {
        const button = grid.children[index];
        const image = $("img", button);
        const showMissing = () => image.replaceWith("Still unavailable");
        image.addEventListener("error", showMissing, {once: true});
        if (image.complete && !image.naturalWidth) showMissing();
        dragShot(button, shot.id);
        button.onclick = () => {
          if (active()) detail(shot, ctx, shots, index);
        };
      });
      if (focus) {
        heading.tabIndex = -1;
        (grid.firstElementChild || heading).focus();
      }
    } catch {
      if (!active()) return;
      status.textContent = "Couldn’t load local frames.";
      retry.hidden = false;
      if (focus) retry.focus();
    } finally {
      grid.removeAttribute("aria-busy");
    }
  }

  retry.onclick = () => load(true);
  load();
}
