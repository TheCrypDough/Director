import {$, h, modal, modalSignal, closeModal} from "./ui.js";
import {dragShot} from "./canvas-dock.js";
import {mountColorPicker} from "./color-picker.js";

const scopeNames = {all: "All references", director_originals: "Director originals", shotdeck: "ShotDeck"};
const pageSize = 24;

export function openColorSearch(ctx, inspect, initialColor, scope = "all") {
  const {state} = ctx;
  const inLibrary = state.page === "library";
  const filters = inLibrary ? {...state.filters} : {};
  for (const key of ["sort", "seed", "page", "page_size", "collection"]) delete filters[key];
  const imageMode = inLibrary && state.librarySearchMode === "image";
  if (imageMode) delete filters.q;
  const filtered = Object.keys(filters).length > 0;
  const collection = inLibrary ? state.libraryCollection : scope;
  const box = modal("Find by color", `
    <form data-color-form>
      <div data-picker></div>
      <div class="color-actions">
        <button class="primary" data-color-submit>Find closest shots</button>
        <button type="button" data-color-stop hidden>Stop and show results</button>
        <label ${filtered ? "" : "hidden"}><input type="checkbox" data-color-filter checked> Keep library filters</label>
        <small>${h(scopeNames[collection] || scopeNames.all)}${imageMode && state.imageQuery?.trim() ? " · Image description excluded" : ""}</small>
      </div>
    </form>
    <div class="color-summary">
      <p data-color-status role="status">Compares colors sampled from each frame on this device.</p>
      <label hidden><input type="checkbox" data-close-colors> Close colors only</label>
    </div>
    <progress hidden aria-label="Shots checked" data-color-progress></progress>
    <div data-color-results></div>
    <button type="button" data-more-colors hidden>Show more shots</button>`, true);
  const lifetime = modalSignal(box);
  window.addEventListener("hashchange", closeModal, {once: true, signal: lifetime});
  const form = $("[data-color-form]", box);
  const status = $("[data-color-status]", box);
  const results = $("[data-color-results]", box);
  const more = $("[data-more-colors]", box);
  const submit = $("[data-color-submit]", box);
  const stop = $("[data-color-stop]", box);
  const keep = $("[data-color-filter]", box);
  const closeOnly = $("[data-close-colors]", box);
  const progress = $("[data-color-progress]", box);
  let color = initialColor || "#D58342";
  let revision = 0;
  let ranked = [], matches = [], displayed = 0, checked = 0, skipped = 0;
  let partial = false;
  let pending;
  function controls(busy) {
    stop.hidden = !busy;
    stop.disabled = false;
    submit.disabled = busy || !color;
    progress.hidden = !busy;
  }
  function reset() {
    revision++;
    controls(false);
    ranked = matches = [];
    closeOnly.parentElement.hidden = more.hidden = true;
    status.textContent = color ? "Ready to compare " + color + " with local frames." : "";
    results.replaceChildren();
  }
  function append() {
    const end = Math.min(matches.length, displayed + pageSize);
    while (displayed < end) {
      const index = displayed++;
      const shot = matches[index];
      const card = document.createElement("button");
      card.type = "button";
      card.dataset.colorMatch = shot.id;
      const title = shot.subject_title || shot.title || shot.film;
      const types = [...new Set([shot.shot_size, ...(shot.shot_type || [])].filter(Boolean))];
      card.innerHTML = `<img src="${h(shot.thumbnail_url)}" loading="lazy" draggable="false" alt="">
        <span class="color-caption"><strong>${h(title)}</strong><small>${h(types.join(" · ") || "Shot type unclassified")}</small></span>
        <span class="color-sample" title="Nearest sampled color"><i aria-hidden="true"></i><code>${h(shot.matched_color)}</code></span>`;
      $("i", card).style.backgroundColor = shot.matched_color;
      dragShot(card, shot.id);
      card.onclick = () => inspect(shot, matches, index);
      results.append(card);
    }
    more.hidden = displayed >= matches.length;
  }
  function render() {
    results.replaceChildren();
    displayed = 0;
    matches = closeOnly.checked ? ranked.filter(s => s.color_distance <= 10) : ranked;
    closeOnly.parentElement.hidden = !ranked.length;
    const message = matches.length
      ? `${matches.length} ${matches.length === 1 ? "shot" : "shots"} · Closest to ${color} first`
      : ranked.length ? "No close colors. Clear Close colors only to compare the nearest frames."
      : checked ? "No readable frames." : "No shots in this selection.";
    status.textContent = (partial ? "Partial results · " : "") + message + (skipped ? ` · ${skipped} unreadable` : "");
    append();
  }
  async function search() {
    if (!color || submit.disabled) return;
    reset();
    const run = revision;
    const selected = {...(filtered && keep.checked ? filters : {}), collection};
    const seen = new Map();
    let page = 1;
    partial = false;
    checked = skipped = 0;
    controls(true);
    progress.removeAttribute("value");
    status.textContent = "Sampling local frames…";
    try {
      while (run === revision && !lifetime.aborted) {
        // The local decoder finishes the current batch even if the user changes colors.
        // Wait for that batch before starting a new one and ignore its stale results.
        if (pending) await pending.catch(() => {});
        if (run !== revision || lifetime.aborted) return;
        pending = ctx.api("/api/color-search", {color, filters: selected, page}, "POST", {signal: lifetime});
        const batch = await pending;
        pending = null;
        if (run !== revision || lifetime.aborted) return;
        skipped += batch.skipped;
        for (const shot of batch.shots) seen.set(shot.id, shot);
        checked = seen.size + skipped;
        if (page >= batch.pages) { partial = false; break; }
        if (partial) break;
        progress.max = batch.total || 1;
        progress.value = checked;
        status.textContent = `Compared ${checked} of ${batch.total} shots with ${color}…`;
        page++;
      }
      if (run !== revision || lifetime.aborted) return;
      ranked = [...seen.values()].sort((a, b) => a.color_distance - b.color_distance);
      render();
    } catch (error) {
      if (run === revision && !lifetime.aborted) status.textContent = error.message || "Could not compare frames.";
    } finally {
      if (run === revision && !lifetime.aborted) controls(false);
    }
  }
  mountColorPicker($("[data-picker]", box), color, value => {
    if (color === value) return;
    color = value;
    reset();
  });
  keep.onchange = reset;
  closeOnly.onchange = render;
  more.onclick = () => {
    const first = displayed;
    append();
    results.children[first]?.focus({preventScroll: true});
  };
  form.onsubmit = event => { event.preventDefault(); search(); };
  stop.onclick = () => {
    partial = true;
    stop.disabled = true;
    status.textContent = "Finishing the current group of frames…";
  };
  if (initialColor) search();
}
