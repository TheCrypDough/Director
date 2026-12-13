import {
  $,
  $$,
  h,
  icon,
  modal,
  modalSignal,
  guard,
  toast,
  closeModal,
  file64,
  formValues,
  slug,
} from "./ui.js";
import { offerShotLink } from "./attach-shot-link.js";
import { dragShot } from "./canvas-dock.js";
import {openVisualSearch} from "./visual-search.js";
import {mountShotPalette} from "./shot-palette.js";
import {openColorSearch} from "./color-search.js";
import {mountTitles} from "./titles.js";
import {bindShotOrganization, shotOrganization} from "./shot-lifecycle.js";
import {mountClipPreview} from "./clip-preview.js";
import {frameTimeLabel, mountFrameCapture} from "./frame-capture.js";
import {downloadPresentation} from "./presentation-export.js";
import {readCredits, writeCredits} from "./performer-credits.js";
import {mountShotGuide} from "./shot-guide.js";

const labels = {
  film: "Film",
  media_type: "Media type",
  year: "Year",
  time_period: "Time period",
  director: "Director",
  cinematographer: "Cinematographer",
  shot_size: "Shot type",
  shot_type: "Shot classification",
  people_count: "Number of people",
  composition: "Composition",
  lighting: "Lighting",
  lighting_type: "Lighting type",
  time_of_day: "Time of day",
  interior_exterior: "Interior / exterior",
  location: "Location",
  aspect_ratio: "Aspect ratio",
  genre: "Genre",
  camera_angle: "Camera angle",
  lens: "Lens",
  lens_size: "Lens size",
  film_format: "Film format",
  optical_format: "Optical format",
  camera: "Camera",
  movement: "Movement",
  source_name: "Source",
  tag: "Subject",
  color: "Color",
};
const shotTypes = [
  "Extreme wide shot", "Wide shot", "Full shot", "Medium wide shot",
  "Medium shot", "Medium close-up", "Close-up", "Extreme close-up", "Insert shot",
];
const mediaTypes = ["Movie", "TV", "Commercial", "Music video"];
const peopleCounts = ["0", "1", "2", "3", "4", "5", "6+"];
const captureFields = {
  people_count: "",
  lighting_type: "Practical, natural or mixed",
  lens_size: "Wide, medium or long",
  film_format: "35 mm, digital or IMAX",
  optical_format: "Spherical or anamorphic",
};
function captureField(key, value = "") {
  const control = key === "people_count"
    ? `<select name="people_count"><option value="">Unknown</option>${peopleCounts.map(count =>
        `<option value="${count}" ${count === String(value) ? "selected" : ""}>${count}</option>`).join("")}</select>`
    : `<input name="${key}" value="${h(value)}" maxlength="300" placeholder="${captureFields[key]}">`;
  return `<label>${labels[key]}${control}</label>`;
}
const shotDeckExportHelp = "https://help.shotdeck.com/decks/export-a-deck/";
const shotDeckNewReleases = "https://community.shotdeck.com/tuesday-drops/";
const originalsCollection = "director_originals";
const quickFilters = { film: "All films", media_type: "All media types", shot_size: "All shot types" };
const motionModes = { clip: "Local clips", matched: "Stills with matching clips" };
const shotLayouts = { contact: "Contact sheet", large: "Large frames", list: "List" };
const shotSorts = [
  ["relevance", "Relevance"],
  ["newest", "Recently added"],
  ["title", "Shot title"],
  ["film", "Film title"],
  ["year", "Release year"],
  ["shot_time", "Shot time"],
];
const facetValues = value => Array.isArray(value) ? value : value ? [value] : [];
// A preference write may finish after the user navigates to another gallery.
let pendingShotLayout = null;
let lastLayoutWrite = Promise.resolve();
function mediaTypeSelect(current = "") {
  return `<select name="media_type"><option value="">Unclassified</option>${mediaTypes.map(type =>
    `<option ${current === type ? "selected" : ""}>${h(type)}</option>`).join("")}</select>`;
}
function libraryFilterParams(filters) {
  const params = new URLSearchParams();
  for (const [field, value] of Object.entries(filters)) {
    for (const item of facetValues(value)) params.append(field, item);
  }
  return params;
}
function readLibraryFilters(params) {
  const filters = {};
  for (const [field, value] of params) {
    if (!value) continue;
    if (Object.hasOwn(labels, field)) {
      const chosen = filters[field] ??= [];
      if (!chosen.includes(value)) chosen.push(value);
    } else if (field === "q" || field === "sort" || (field === "motion" && Object.hasOwn(motionModes, value))) {
      filters[field] = value;
    }
  }
  if (filters.sort === "random") {
    const seed = params.get("seed");
    if (/^[0-9a-f]{16}$/.test(seed || "")) filters.seed = seed;
  }
  if (filters.sort === "random" || filters.sort === "shot_time") {
    const page = Number(params.get("page"));
    if (Number.isSafeInteger(page) && page > 1) filters.page = String(page);
  }
  return filters;
}
function shuffleSeed() {
  return Array.from(crypto.getRandomValues(new Uint8Array(8)), value =>
    value.toString(16).padStart(2, "0")
  ).join("");
}
function safeLink(s) {
  try {
    const u = new URL(s);
    return ["http:", "https:"].includes(u.protocol) ? u.href : "";
  } catch {
    return "";
  }
}
function collectionForShot(shot) {
  if (shot.provenance_kind === "director_original") return originalsCollection;
  if (shot.provenance_kind === "shotdeck_reference") return "shotdeck";
  return "all";
}
function hasClipMatch(shot) {
  return Number.isFinite(shot.match_seconds) && shot.match_seconds >= 0;
}
function card(shot, ctx, showTimecode) {
  const saved = ctx.state.desk.favorites.includes(shot.id),
    selected = ctx.state.selected.has(shot.id);
  const subject = shot.subject_title ?? shot.title;
  const showSource = shot.film && collectionForShot(shot) === originalsCollection;
  const classifications = shot.shot_type?.length ? `<p>${h(shot.shot_type.join(" · "))}</p>` : "";
  const timecode = showTimecode && shot.source_timecode
    ? `<p class="shot-card-timecode"><span class="sr">Source timecode </span>${h(shot.source_timecode)}</p>` : "";
  const matchTime = hasClipMatch(shot)
    ? `<p class="shot-card-timecode" data-clip-match-time>Best match · ${frameTimeLabel(Math.round(shot.match_seconds * 1000))}</p>` : "";
  return `<article class="shot-card${selected ? " selected" : ""}" data-shot="${h(shot.id)}">
    <div class="still"><button data-inspect aria-label="Inspect ${h(shot.title)}"><img src="${h(shot.thumbnail_url)}" alt="${h(shot.description || shot.title)}" loading="lazy"></button>
      <label class="select-shot"><input type="checkbox" aria-label="Select ${h(shot.title)}" ${selected ? "checked" : ""}></label>
      <button class="pin" data-pin title="Pin to canvas" aria-label="Pin ${h(shot.title)} to canvas">${icon("plus")}</button>
    </div>
    <div class="caption"><div>
      <button class="bare shot-type${shot.shot_size ? "" : " missing-type"}" data-edit-type>${h(shot.shot_size || "Set shot type")}</button>
      <div class="shot-description">${classifications}${subject ? `<button class="bare shot-title" data-inspect>${h(subject)}</button>` : ""}
        <p>${h(shot.film || shot.source_name)}${shot.year ? ` <span>(${h(shot.year)})</span>` : ""}${showSource ? ` · ${h(shot.source_name)}` : ""}</p>
        ${matchTime}${timecode}
      </div>
    </div><button class="icon-btn favorite ${saved ? "active" : ""}" aria-pressed="${saved}" data-fave aria-label="Favorite ${h(shot.title)}">${icon("star")}</button></div>
  </article>`;
}
function revealMissingStill(media, onMissing) {
  const image = $("img", media);
  if (!image) return;
  function missing() {
    if (!image.isConnected) return;
    image.hidden = true;
    $("[data-still-unavailable]", media).hidden = false;
    onMissing?.();
  }
  image.addEventListener("error", missing, {once: true});
  if (image.complete && !image.naturalWidth) missing();
}

function inspectionStill(shot, thumbnail = false) {
  const url = !thumbnail && shot.provenance_kind === "clip_frame" ? shot.image_url || shot.thumbnail_url : shot.thumbnail_url;
  return `${url ? `<img${thumbnail ? ' loading="lazy" draggable="false"' : ' class="detail-image"'}
    src="${h(url)}" alt="${thumbnail ? "" : h(shot.description || shot.title)}">` : ""}
    <span class="inspection-still-unavailable" data-still-unavailable ${url ? "hidden" : ""}>Still unavailable</span>`;
}

function relatedFacet(shot) {
  if (shot.composition) return ["composition", shot.composition];
  if (shot.shot_size) return ["shot_size", shot.shot_size];
  if (shot.tags?.length) return ["tag", shot.tags[0]];
  return null;
}

function mountInspectionReferences(el, shot, ctx, collection, inspect) {
  const choices = new Map();
  if (shot.film) choices.set("title", ["film", shot.film]);
  const related = relatedFacet(shot);
  if (related) choices.set("related", related);
  el.hidden = !choices.size;
  if (!choices.size) return;
  el.innerHTML = `<div class="row inspection-reference-controls">
    ${choices.has("title") ? '<button type="button" data-inspection-ref="title" aria-expanded="false" aria-controls="inspection-references">More from this title</button>' : ""}
    ${choices.has("related") ? '<button type="button" data-inspection-ref="related" aria-expanded="false" aria-controls="inspection-references">Find related shots</button>' : ""}
    <button type="button" data-inspection-return hidden>Back to inspected shot</button>
  </div><div id="inspection-references" hidden>
    <div class="row spread inspection-reference-summary">
      <p role="status" data-inspection-status></p>
      <button type="button" class="quiet" data-inspection-library>Browse in library</button>
    </div>
    <div class="inspection-thumbnails" data-inspection-results></div>
    <nav class="row inspection-reference-pages" aria-label="Browse inspector matches" hidden>
      <button type="button" data-inspection-page="-1">Previous results</button>
      <button type="button" data-inspection-page="1">Next results</button>
    </nav>
  </div>`;
  const panel = $("#inspection-references", el);
  const status = $("[data-inspection-status]", panel);
  const results = $("[data-inspection-results]", panel);
  const pages = $(".inspection-reference-pages", panel);
  const controls = $$("[data-inspection-ref]", el);
  const back = $("[data-inspection-return]", el);
  const dialog = el.closest("dialog");
  const pageSize = 12;
  let matchKind = null;
  let currentId = shot.id;
  let request = 0;
  let page = 1;
  let loading = false;

  function setCurrent(id) {
    currentId = id;
    back.hidden = id === shot.id;
    for (const button of $$("[data-inspection-match]", results)) {
      if (button.dataset.inspectionMatch === id) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    }
  }
  function show(match) {
    inspect(match);
    setCurrent(match.id);
  }
  function matchFilters() {
    const [field, value] = choices.get(matchKind);
    const filters = {[field]: value};
    const inspectedType = shot.media_type || "Unclassified";
    if (matchKind === "title") {
      if (shot.year) filters.year = shot.year;
      filters.media_type = inspectedType;
    } else if (["library", "favorites"].includes(ctx.state.page)) {
      const currentMedia = ctx.state.filters.media_type;
      if ([currentMedia].flat().includes(inspectedType)) filters.media_type = currentMedia;
    }
    return filters;
  }
  back.onclick = () => {
    show(shot);
    (controls.find(button => button.dataset.inspectionRef === matchKind) || controls[0]).focus();
  };
  $("[data-inspection-library]", panel).onclick = () => {
    ctx.state.libraryCollection = collection;
    ctx.state.filters = matchFilters();
    closeModal();
    ctx.go("library");
  };

  async function load(targetPage, focusResults = false) {
    const key = ++request;
    const originFocus = document.activeElement;
    const [field, value] = choices.get(matchKind);
    const scope = field === "film" ? value : `${labels[field]} · ${value}`;
    const query = libraryFilterParams({collection, ...matchFilters(), page: targetPage, page_size: pageSize});
    const isCurrent = () => key === request && panel.isConnected && dialog.open;
    loading = true;
    status.textContent = "Loading local shots…";
    results.replaceChildren();
    try {
      const {shots, pages: totalPages} = await ctx.api("/api/shots?" + query);
      if (!isCurrent()) return;
      if (!shots.length && targetPage > 1) {
        await load(Math.max(1, totalPages), focusResults);
        return;
      }
      page = targetPage;
      const matches = shots.filter(match => match.id !== shot.id);
      const count = matches.length;
      const summary = totalPages > 1
        ? `${count ? "" : "No other shots on this page · "}Page ${page} of ${totalPages}`
        : count ? `${count} local ${count === 1 ? "shot" : "shots"}` : "No other local shots";
      status.textContent = `${scope} · ${summary}`;
      results.innerHTML = matches.map(match => {
        const title = match.subject_title || match.title;
        return `<button type="button" data-inspection-match="${h(match.id)}" aria-label="Inspect ${h(title)}">
          <span class="inspection-thumbnail">${inspectionStill(match, true)}</span>
          <span class="inspection-thumbnail-title">${h(title)}</span>
        </button>`;
      }).join("");
      for (const [position, button] of $$("[data-inspection-match]", results).entries()) {
        const match = matches[position];
        revealMissingStill(button);
        dragShot(button, match.id);
        button.onclick = () => show(match);
      }
      setCurrent(currentId);
      pages.hidden = totalPages <= 1;
      $("[data-inspection-page='-1']", pages).disabled = page <= 1;
      $("[data-inspection-page='1']", pages).disabled = page >= totalPages;
    } catch {
      if (!isCurrent()) return;
      status.textContent = `${scope} · Couldn’t load local shots.`;
      results.innerHTML = '<button type="button">Try again</button>';
      $("button", results).onclick = () => load(targetPage, true);
      pages.hidden = true;
    } finally {
      if (isCurrent()) {
        loading = false;
        if (focusResults && [originFocus, document.body].includes(document.activeElement)) {
          ($("button", results) || controls.find(button => button.dataset.inspectionRef === matchKind))?.focus();
        }
      }
    }
  }
  for (const button of controls) {
    button.onclick = () => {
      matchKind = matchKind === button.dataset.inspectionRef ? null : button.dataset.inspectionRef;
      request++;
      for (const control of controls) control.setAttribute("aria-expanded", String(control.dataset.inspectionRef === matchKind));
      panel.hidden = !matchKind;
      pages.hidden = true;
      if (matchKind) load(1);
    };
  }
  for (const button of $$("[data-inspection-page]", pages)) {
    button.onclick = () => {
      if (!loading) load(page + Number(button.dataset.inspectionPage), true);
    };
  }
}

function bindClipPinDrag(button, clipId) {
  button.title = "Drag to Canvas or click to pin";
  dragShot(button, clipId);
}

function atClipTime(video, seconds) {
  return Math.abs(video.currentTime - seconds) < 0.0005;
}

function seekPausedFrame(video, seconds, signal) {
  return new Promise(resolve => {
    const listeners = new AbortController();
    const options = {signal: listeners.signal};
    const timeout = setTimeout(() => finish(false), 8000);
    function finish(reached) {
      clearTimeout(timeout);
      listeners.abort();
      resolve(reached);
    }
    function verify() {
      const reached = video.paused && !video.seeking && atClipTime(video, seconds) &&
        video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA;
      if (reached) finish(true);
      return reached;
    }
    function seek() {
      video.pause();
      if (verify()) return;
      try {
        video.currentTime = seconds;
      } catch {
        finish(false);
      }
    }
    signal.addEventListener("abort", () => finish(false), options);
    video.addEventListener("error", () => finish(false), options);
    for (const event of ["seeked", "loadeddata", "canplay"]) video.addEventListener(event, verify, options);
    if (video.readyState >= HTMLMediaElement.HAVE_METADATA) seek();
    else video.addEventListener("loadedmetadata", seek, {...options, once: true});
  });
}

async function mountMatchedClips(shelf, shot, ctx, showStill, showClip, signal) {
  try {
    const {clips} = await ctx.api(`/api/desk/matched-clips?id=${encodeURIComponent(shot.id)}`);
    if (signal.aborted || !shelf.isConnected || !shelf.closest("dialog")?.open || !clips.length) return;
    for (const clip of clips) ctx.state.desk.clips[clip.id] = clip.url;
    const picker = clips.length > 1
      ? `<label>Choose a clip<select>${clips.map((clip, index) => `<option value="${index}">${h(clip.title)}</option>`).join("")}</select></label>`
      : "";
    const canFindFrame = !/\.png$/i.test(shot.original_filename || "");
    shelf.innerHTML = `<h4>Matching motion</h4>${picker}<div class="row">
      <button type="button" data-show-clip>Show clip</button>
      <button type="button" data-find-clip-frame${canFindFrame ? "" : " hidden"}>Find frame in clip</button>
      <button type="button" data-pin-clip>Pin clip to canvas</button>
      <button type="button" data-inspect-clip>Open clip details</button>
    </div><p role="status" data-clip-message hidden></p><div data-matched-preview hidden></div>`;
    shelf.hidden = false;
    const choose = $("select", shelf);
    const pin = $("[data-pin-clip]", shelf);
    const toggle = $("[data-show-clip]", shelf);
    const findFrame = $("[data-find-clip-frame]", shelf);
    const message = $("[data-clip-message]", shelf);
    const previewControls = $("[data-matched-preview]", shelf);
    const selected = () => clips[Number(choose?.value ?? 0)];
    const dialog = shelf.closest("dialog");
    let preview;
    let frameSearch;
    function report(text) {
      message.textContent = text;
      message.hidden = !text;
    }
    function clearFrameSearch() {
      frameSearch?.controller.abort();
      frameSearch = null;
      findFrame.disabled = false;
      report("");
    }
    signal.addEventListener("abort", clearFrameSearch, {once: true});
    function showOriginal() {
      clearFrameSearch();
      preview = null;
      toggle.textContent = "Show clip";
      previewControls.hidden = true;
      showStill();
    }
    function showSelected() {
      toggle.textContent = "Show still";
      previewControls.hidden = false;
      preview = showClip(selected(), previewControls, {
        onError: () => {
          if (frameSearch) {
            clearFrameSearch();
            report("This browser could not display the matching frame from the original clip.");
          }
        },
        onPreview: clearFrameSearch,
      });
      const {video} = preview;
      video.addEventListener("play", () => {
        if (video === preview?.video && frameSearch && !video.paused) clearFrameSearch();
      });
      video.addEventListener("seeking", () => {
        if (video === preview?.video && frameSearch && !atClipTime(video, frameSearch.seconds)) clearFrameSearch();
      });
      return video;
    }
    toggle.onclick = () => {
      if (preview) showOriginal();
      else {
        clearFrameSearch();
        showSelected();
      }
    };
    findFrame.onclick = async () => {
      clearFrameSearch();
      const controller = new AbortController();
      const search = {controller};
      frameSearch = search;
      const pair = {id: shot.id, clip_id: selected().id};
      const isCurrent = () => frameSearch === search && !signal.aborted && shelf.isConnected && dialog.open;
      findFrame.disabled = true;
      preview?.video.pause();
      report("Finding frame in clip…");
      try {
        const {frame_index, seconds, starts_at, frame_count} = await ctx.api("/api/desk/matched-frame", pair);
        if (!isCurrent()) return;
        search.seconds = seconds;
        const video = !preview || preview.controls.temporary ? showSelected() : preview.video;
        if (video.error || (video.readyState >= HTMLMediaElement.HAVE_METADATA && !video.videoWidth)) {
          clearFrameSearch();
          report("This browser could not display the matching frame from the original clip.");
          return;
        }
        report("Seeking to the matching frame…");
        const reached = await seekPausedFrame(video, seconds, controller.signal);
        if (!isCurrent()) return;
        if (!reached) {
          showOriginal();
          report("The clip did not reach the matching frame. Try Find frame in clip again.");
          return;
        }
        report(`Local frame ${frame_index + 1} of ${frame_count} · starts at ${starts_at.toFixed(3)} s`);
        findFrame.disabled = false;
      } catch (error) {
        if (!isCurrent()) return;
        clearFrameSearch();
        report(error.message || "Couldn’t find the matching frame in this clip.");
      }
    };
    bindClipPinDrag(pin, selected().id);
    if (choose) choose.onchange = () => {
      clearFrameSearch();
      bindClipPinDrag(pin, selected().id);
      if (preview) showSelected();
    };
    pin.onclick = guard(async () => {
      await ctx.pin([selected().id]);
      if (shelf.isConnected) closeModal();
      ctx.openCanvas();
    });
    $("[data-inspect-clip]", shelf).onclick = guard(async () => {
      const choice = selected();
      const clip = await ctx.api(`/api/shots/${encodeURIComponent(choice.id)}`);
      if (!signal.aborted && dialog.open && choice === selected()) detail(clip, ctx);
    });
  } catch (error) {
    if (signal.aborted || !shelf.isConnected) return;
    shelf.textContent = error.message;
    shelf.hidden = false;
  }
}

function renderShotDetail(shot, ctx, box, signal, onAttached) {
  const clip = shot.motion_clip_url || ctx.state.desk.clips[shot.id];
  const active = !shot.lifecycle_state || shot.lifecycle_state === "active";
  const canSaveFrame = active && /^\/clips\/[0-9a-f]{32}\.mp4$/.test(clip);
  const link = safeLink(shot.source_url);
  const original = collectionForShot(shot) === originalsCollection;
  const deckStill = shot.provenance_kind === "shotdeck_reference";
  const clipFrame = shot.provenance_kind === "clip_frame";
  const imageUrl = deckStill || clipFrame ? shot.image_url || shot.thumbnail_url : shot.thumbnail_url;
  const stillFilename = (deckStill && shot.original_filename) || slug(shot.title) + (clipFrame ? ".png" : "");
  const media = $(".inspection-media", box);
  const info = $(".detail-info", box);
  $(".matched-motion", box)?.remove();
  $(".frame-capture", box)?.remove();
  const sourceTimecode = shot.source_timecode ? `<div><dt>Source timecode</dt><dd data-source-timecode>${h(shot.source_timecode)}${shot.source_timecode_fps ? ` · ${h(shot.source_timecode_fps)} fps nominal` : ""}</dd></div>` : "";
  const framePosition = shot.source_clip_frame_ms ?? shot.source_clip_time_ms;
  const sourcePosition = clipFrame && Number.isFinite(framePosition)
    ? `<div><dt>Position in source clip</dt><dd>${frameTimeLabel(Math.round(framePosition))}</dd></div>` : "";
  const matchPosition = clip && hasClipMatch(shot)
    ? `<div><dt>Best clip match</dt><dd data-clip-match-position>${frameTimeLabel(Math.round(shot.match_seconds * 1000))}</dd></div>` : "";
  const sourceClip = clipFrame && shot.source_clip_id ? '<button type="button" data-frame-source>Open source clip</button>' : "";
  $("#dialog-title").textContent = shot.title;
  const {subjects, performers, collections} = readCredits(shot.tags);
  const appearances = performers.length ? `<div><dt>Performers</dt><dd class="chips" data-appearances>${performers
    .map(({name, tag}) => `<button type="button" data-tag="${h(tag)}">${h(name)}</button>`).join("")}</dd></div>` : "";
  const memberships = collections.length ? `<div><dt>Collections</dt><dd class="chips" data-memberships>${collections
    .map(({name, tag}) => `<button type="button" data-tag="${h(tag)}">${h(name)}</button>`).join("")}</dd></div>` : "";
  info.innerHTML = `<div class="row spread"><h3>${h(shot.film || (original ? shot.source_name : clipFrame ? "Local clip frame" : "Personal shot"))} ${h(shot.year || "")}</h3><button class="primary" data-add>${icon("plus")} Pin to canvas</button></div><p>${h(shot.description)}</p>${(original || clipFrame) && shot.metadata_origin ? `<p class="muted">${h(shot.metadata_origin)}</p>` : ""}<dl class="specs">${Object.entries(
      labels,
    )
      .filter(([k]) => k !== "film" && facetValues(shot[k]).length)
      .map(([k, n]) => `<div><dt>${h(n)}</dt><dd>${h(facetValues(shot[k]).join(" · "))}</dd></div>`)
      .join(
        "",
      )}${appearances}${memberships}${sourceTimecode}${sourcePosition}${matchPosition}</dl><div class="chips">${subjects.map((t) => `<button data-tag="${h(t)}">${h(t)}</button>`).join("")}</div><p class="credit">${h(shot.attribution)} ${h(shot.license)} ${link ? `<a href="${h(link)}" target="_blank" rel="noreferrer">Source</a>` : ""}</p>${imageUrl ? `<a data-download-still download="${h(stillFilename)}" href="${h(imageUrl)}">Download still</a>` : ""}
    ${sourceClip}
    ${clip ? `<div data-original-preview></div><a download="${h(slug(shot.title))}.mp4" href="${h(clip)}">Download original clip</a>
    <form id="trim"><h3>Export clip</h3><div class="form-grid"><label>Clip start (seconds)<input type="number" name="start" min="0" value="0" step=".1"></label><label>Duration (seconds)<input type="number" name="duration" min=".1" max="30" value="3" step=".1"></label><label>Format<select name="format"><option>mp4</option><option>gif</option></select></label></div><button>Trim & export</button><output></output></form>` : ""}`;
  let playback;
  function showStill() {
    playback?.dispose();
    playback = null;
    media.innerHTML = inspectionStill(shot);
    const still = $(".detail-image", media);
    if (!still) return;
    dragShot(still, shot.id);
    revealMissingStill(media, () => $("[data-download-still]", info).hidden = true);
  }
  function showClip({id, url}, controls, options) {
    playback?.dispose();
    media.innerHTML = '<video controls preload="metadata" playsinline></video>';
    const video = $("video", media);
    playback = mountClipPreview(controls, {id, video, signal, ...options});
    video.src = url;
    return {video, controls: playback};
  }
  if (clip) {
    const controls = $("[data-original-preview]", info);
    const {video} = showClip({id: shot.id, url: clip}, controls, {
      manual: true,
      onError: () => media.append(controls),
    });
    if (matchPosition) {
      video.addEventListener("loadedmetadata", () => {
        if (video.videoWidth && shot.match_seconds <= video.duration) {
          // Run again when the compatible preview replaces the original source.
          void seekPausedFrame(video, shot.match_seconds, signal);
        }
      }, {signal});
    }
    if (canSaveFrame) {
      const shelf = document.createElement("div");
      shelf.className = "frame-capture";
      media.after(shelf);
      mountFrameCapture(shelf, {
        shot, video, ctx, shotTypes, signal, seekPausedFrame,
        openFrame: frame => detail(frame, ctx),
        pinFrame: async frame => {
          await ctx.pin([frame.id]);
          if (!signal.aborted) {
            closeModal();
            ctx.openCanvas();
          }
        },
      });
    }
  } else showStill();
  const sourceButton = $("[data-frame-source]", info);
  if (sourceButton) sourceButton.onclick = guard(async () => {
    const source = await ctx.api(`/api/shots/${encodeURIComponent(shot.source_clip_id)}`);
    if (!signal.aborted) detail(source, ctx);
  });
  if (deckStill && shot.shotdeck_id) {
    const shelf = document.createElement("section");
    shelf.className = "matched-motion";
    shelf.hidden = true;
    media.after(shelf);
    mountMatchedClips(shelf, shot, ctx, showStill, showClip, signal);
  }
  if (active && !clip && deckStill && !shot.shotdeck_id && shot.original_sha256)
    offerShotLink(info, shot, ctx, signal, onAttached);
  mountShotPalette($(".specs", info), shot, ctx.api, color =>
    openColorSearch(ctx, (match, matches, position) => detail(match, ctx, matches, position), color,
      ["discover", "titles"].includes(ctx.state.page) ? ctx.state.libraryCollection : collectionForShot(shot)));
  const edit = document.createElement("button");
  edit.textContent = "Edit shot metadata";
  edit.onclick = () => editMetadata(shot, ctx);
  info.append(edit);
  const similar = document.createElement("button");
  similar.type = "button";
  similar.textContent = "Find visually similar stills";
  similar.onclick = () => openVisualSearch(
    ctx, ctx.state.page === "favorites" ? "all" : ctx.state.libraryCollection,
    (match, matches, position) => detail(match, ctx, matches, position), shot,
  );
  edit.after(similar);
  const guide = mountShotGuide(info, ctx, () => ({...shot, clip_url: clip}), signal);
  $(".credit", info).before(guide);
  const addElsewhere = document.createElement("button");
  addElsewhere.type = "button";
  addElsewhere.textContent = "Add to project…";
  addElsewhere.onclick = () => ctx.addToProject([shot.id]);
  similar.after(addElsewhere);
  if (active) {
    info.insertAdjacentHTML("beforeend", shotOrganization("Organize shot"));
    const organize = $(".shot-organization", info);
    const version = ctx.state.version;
    bindShotOrganization(organize, ctx.api, () => [shot.id], async () => {
      ctx.state.selected.delete(shot.id);
      if (!organize.isConnected || version !== ctx.state.version) return;
      closeModal();
      await ctx.route();
      $("#shot-archive-link")?.focus();
    });
  }
  const pin = $("[data-add]", box);
  if (clip) bindClipPinDrag(pin, shot.id);
  pin.onclick = guard(async () => {
    await ctx.pin([shot.id]);
    closeModal();
    ctx.openCanvas();
  });
  $$("[data-tag]", box).forEach(
    (b) =>
      (b.onclick = () => {
        if (ctx.state.page === "favorites") ctx.state.libraryCollection = collectionForShot(shot);
        ctx.state.filters = { tag: b.dataset.tag };
        closeModal();
        ctx.go("library");
      }),
  );
  const form = $("#trim", box);
  if (form)
    form.onsubmit = guard(async (e) => {
      e.preventDefault();
      const out = $("output", form);
      out.textContent = "Encoding…";
      try {
        const r = await ctx.api("/api/desk/trim", {
          ...formValues(form),
          id: shot.id,
        });
        out.innerHTML = `<a download href="${h(r.url)}">Download ${h(form.format.value.toUpperCase())}</a>`;
      } catch (err) {
        out.textContent = err.message;
      }
    });
}

function detail(shot, ctx, sequence = [], index = -1) {
  const box = modal(
    shot.title,
    `<nav class="shot-inspection-nav" aria-label="Browse shots" hidden>
      <button type="button" data-step="-1">Previous shot</button>
      <span data-inspection-position></span>
      <button type="button" data-step="1">Next shot</button>
    </nav><div class="detail-view"><div class="inspection-media"></div>
      <section class="inspection-references" aria-label="Compare local shots"></section>
      <div class="detail-info"></div></div>`,
    true,
  );
  const dialog = box.closest("dialog");
  dialog.classList.add("shot-inspector");
  $("#dialog-title", dialog).setAttribute("aria-live", "polite");
  const browse = $(".shot-inspection-nav", box);
  const references = $(".inspection-references", box);
  const lifetime = modalSignal(box);
  let inspection;
  lifetime.addEventListener("abort", () => inspection?.abort(), {once: true});
  window.addEventListener("hashchange", closeModal, {signal: lifetime});
  window.addEventListener("pagehide", closeModal, {signal: lifetime, once: true});
  const inspect = match => {
    inspection?.abort();
    inspection = new AbortController();
    renderShotDetail(match, ctx, box, inspection.signal, inspect);
  };
  let position = index;
  function render(source) {
    inspect(source);
    const collection = ["library", "discover", "titles"].includes(ctx.state.page)
      ? ctx.state.libraryCollection : collectionForShot(source);
    // Replacing the shelf also invalidates any in-flight lookups for the previous shot.
    references.replaceChildren();
    mountInspectionReferences(references, source, ctx, collection, inspect);
    if (!browse.hidden) {
      $("[data-inspection-position]", browse).textContent = `${position + 1} of ${sequence.length}`;
      $("[data-step='-1']", browse).disabled = position === 0;
      $("[data-step='1']", browse).disabled = position + 1 === sequence.length;
    }
  }
  function step(offset) {
    if (!sequence[position + offset]) return;
    position += offset;
    render(sequence[position]);
    const button = $(`[data-step="${offset}"]:enabled`, browse) || $("[data-step]:enabled", browse);
    button?.focus();
  }
  browse.hidden = sequence.length < 2 || index < 0;
  for (const button of $$("[data-step]", browse)) button.onclick = () => step(Number(button.dataset.step));
  browse.onkeydown = event => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    step(event.key === "ArrowLeft" ? -1 : 1);
  };
  render(shot);
  return box;
}
function performerField(performers = []) {
  return `<label>Performers in this shot<textarea name="performers" rows="2" placeholder="One name per line">${h(performers.map(item => item.name).join("\n"))}</textarea></label>`;
}
function collectionField(collections = []) {
  return `<label>Collections<textarea name="collections" rows="2" placeholder="One collection per line">${h(collections.map(item => item.name).join("\n"))}</textarea></label>`;
}
function mountFramingSuggestions(form, shot, ctx, signal) {
  const suggest = $("[data-suggest-shot-type]", form);
  const status = $("[data-shot-type-status]", form);
  const options = $("[data-shot-type-suggestions]", form);
  const shotSize = form.elements.shot_size;
  const isOpen = () => !signal.aborted && form.closest("dialog")?.open;
  const syncSelection = () => {
    for (const option of options.children)
      option.setAttribute("aria-pressed", String(option.textContent === shotSize.value));
  };
  shotSize.addEventListener("input", syncSelection, {signal});
  suggest.onclick = async () => {
    if (!isOpen() || suggest.getAttribute("aria-disabled") === "true") return;
    suggest.setAttribute("aria-disabled", "true");
    options.hidden = true;
    options.replaceChildren();
    delete status.dataset.error;
    status.textContent = "Analyzing this still locally…";
    try {
      const {suggestions} = await ctx.api("/api/framing-suggestions", {id: shot.id}, "POST", {signal});
      if (!isOpen()) return;
      const choices = Array.isArray(suggestions)
        ? [...new Set(suggestions.filter(label => shotTypes.includes(label)))].slice(0, 3) : [];
      for (const label of choices) {
        const option = document.createElement("button");
        option.type = "button";
        option.textContent = label;
        option.onclick = () => {
          shotSize.value = label;
          syncSelection();
        };
        options.append(option);
      }
      syncSelection();
      options.hidden = !choices.length;
      status.textContent = choices.length
        ? "Choose a suggestion or enter your own shot type."
        : "No shot type suggestions. Enter a shot type manually.";
    } catch (error) {
      if (!isOpen()) return;
      status.dataset.error = "";
      status.textContent = error.status ? error.message : "Couldn’t get suggestions. Try again or enter a shot type.";
    } finally {
      if (isOpen()) suggest.removeAttribute("aria-disabled");
    }
  };
}

function editMetadata(shot, ctx, framingOnly = false) {
  const {subjects, performers, collections} = readCredits(shot.tags);
  const fields = framingOnly ? { title: "Shot title", film: "Film" } : {
    title: "Shot title",
    ...Object.fromEntries(
      Object.entries(labels).filter(
        ([k]) => !["tag", "color", "source_name", "shot_size"].includes(k),
      ),
    ),
    tags: "Subjects (comma-separated)",
    performers: "Performers in this shot",
    collections: "Collections",
    shot_type: "Shot classifications (comma-separated)",
    colors: "Colors (comma-separated)",
    ...(shot.provenance_kind === "personal_import" && !shot.private_shotdeck_reference ? {
      attribution: "Credit", license: "Usage license", license_url: "License URL",
      source_name: "Source name", source_url: "Source URL"
    } : {}),
  };
  if (collectionForShot(shot) === originalsCollection) fields.film = "Project";
  const preview = shot.image_url || shot.thumbnail_url;
  const clip = shot.motion_clip_url || ctx.state.desk.clips[shot.id];
  const canSuggest = preview && !clip && (!shot.lifecycle_state || shot.lifecycle_state === "active");
  const framing = `<label>Shot type<input name="shot_size" value="${h(shot.shot_size)}" list="shot-type-options"
    placeholder="Choose or enter a shot type" ${framingOnly ? "required" : ""}></label>`;
  const framingReview = canSuggest ? `<div class="shot-framing-review">
    <div class="shot-framing-preview"><img src="${h(preview)}" alt="${h(shot.description || shot.title)}">
      <span class="inspection-still-unavailable" data-still-unavailable hidden>Still unavailable</span></div>
    <div class="shot-framing-controls">${framing}
      <button type="button" data-suggest-shot-type>Suggest shot type</button>
      <p class="shot-framing-status" role="status" data-shot-type-status></p>
      <div class="shot-framing-options" role="group" aria-label="Suggested shot types" data-shot-type-suggestions hidden></div>
    </div>
  </div>` : framing;
  const sourceTimecodeFields = framingOnly ? "" : `
    <div class="form-grid">
      <label>Source timecode<input name="source_timecode" value="${h(shot.source_timecode)}" placeholder="00:01:04" pattern="[0-9]{2}:[0-5][0-9]:[0-5][0-9](:[0-9]{2})?" aria-describedby="source-timecode-format"></label>
      <label>Nominal frame rate (fps)<input name="source_timecode_fps" value="${h(shot.source_timecode_fps)}" inputmode="numeric" pattern="[0-9]{1,3}" aria-describedby="source-timecode-format"></label>
    </div>
    <p class="muted" id="source-timecode-format">Use HH:MM:SS for an observed source position. Include frames only for non-drop-frame HH:MM:SS:FF with a known nominal frame rate.</p>`;
  const box = modal(
    framingOnly ? "Set shot type" : "Edit shot metadata",
    `<form class="stack shot-metadata-form"><fieldset class="stack shot-metadata-fields">${framingReview}<div class="form-grid">${Object.entries(fields)
      .map(
        ([k, n]) => {
          if (k === "performers") return performerField(performers);
          if (k === "collections") return collectionField(collections);
          if (k === "time_period") return `<label>Time period<input name="time_period" value="${h(shot.time_period)}" placeholder="Story setting, e.g. 1940s" maxlength="300"></label>`;
          const value = k === "title" ? (shot.subject_title ?? shot.title) : k === "tags" ? subjects : shot[k];
          if (k === "media_type") return `<label>${h(n)}${mediaTypeSelect(value)}</label>`;
          if (Object.hasOwn(captureFields, k)) return captureField(k, value);
          return `<label>${h(n)}<input name="${h(k)}" value="${h(Array.isArray(value) ? value.join(", ") : value)}" ${k === "title" ? "required" : ""}></label>`;
        },
      )
      .join(
        "",
      )}</div><datalist id="shot-type-options">${shotTypes.map((type) => `<option value="${type}"></option>`).join("")}</datalist>${sourceTimecodeFields}${framingOnly ? "" : `<label>Description<textarea name="description">${h(shot.description)}</textarea></label>`}</fieldset>
      <p class="shot-metadata-save-status" role="status" data-shot-metadata-save-status></p>
      <button type="submit" class="primary">${framingOnly ? "Save shot type" : "Save metadata"}</button></form>`,
    Boolean(canSuggest),
  );
  const form = $("form", box);
  const dialog = box.closest("dialog");
  const signal = modalSignal(box);
  const isOpen = () => !signal.aborted && dialog.open;
  const heading = $("#dialog-title", dialog);
  dialog.classList.add("shot-metadata-editor");
  heading.tabIndex = -1;
  heading.focus({preventScroll: true});
  window.addEventListener("hashchange", closeModal, {signal});
  window.addEventListener("pagehide", closeModal, {signal, once: true});
  if (canSuggest) {
    revealMissingStill($(".shot-framing-preview", form));
    mountFramingSuggestions(form, shot, ctx, signal);
  }
  if (!framingOnly) {
    const timecode = form.elements.source_timecode;
    const rate = form.elements.source_timecode_fps;
    const syncFrameRate = () => {
      const hasFrames = /^[0-9]{2}:[0-9]{2}:[0-9]{2}:/.test(timecode.value);
      rate.disabled = !hasFrames;
      rate.required = hasFrames;
    };
    timecode.oninput = syncFrameRate;
    syncFrameRate();
  }
  const save = $("[type=submit]", form);
  const editable = $("fieldset", form);
  const saveStatus = $("[data-shot-metadata-save-status]", form);
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!isOpen() || save.getAttribute("aria-disabled") === "true") return;
    const values = formValues(e.target);
    if (!framingOnly) {
      values.tags = writeCredits(values.tags, values.performers, shot.tags, values.collections);
      delete values.collections;
      delete values.performers;
      for (const k of ["colors", "shot_type"])
        values[k] = values[k].split(",").map((x) => x.trim()).filter(Boolean);
    }
    const focused = form.contains(document.activeElement) ? document.activeElement : save;
    editable.disabled = true;
    save.setAttribute("aria-disabled", "true");
    save.focus({preventScroll: true});
    delete saveStatus.dataset.error;
    saveStatus.textContent = "Saving…";
    try {
      const edited = await ctx.api("/api/shots/" + encodeURIComponent(shot.id), values, "PUT");
      if (!isOpen()) return;
      await ctx.route();
      if (!isOpen()) return;
      if (framingOnly) {
        closeModal();
        const opener = $(`.shot-card[data-shot="${CSS.escape(shot.id)}"] [data-edit-type]`);
        (opener || $("#search"))?.focus({preventScroll: true});
      } else detail(edited, ctx);
      toast("Metadata saved");
    } catch (error) {
      if (!isOpen()) return;
      saveStatus.dataset.error = "";
      saveStatus.textContent = error.message || "Couldn’t save shot metadata. Try again.";
    } finally {
      if (isOpen()) {
        editable.disabled = false;
        save.removeAttribute("aria-disabled");
        if (document.activeElement === save) focused.focus({preventScroll: true});
      }
    }
  };
}
async function mountLibrary(el, ctx) {
  const { state, api } = ctx;
  const kind = state.page;
  const revision = state.version;
  const isCurrent = () => el.isConnected && state.version === revision;
  const isFav = kind === "favorites";
  const collection = () => isFav ? "all" : state.libraryCollection;
  const isShotDeck = () => collection() === "shotdeck";
  const isOriginals = () => collection() === originalsCollection;
  const imageMode = () => !isFav && state.librarySearchMode === "image";
  const clipMode = () => !isFav && state.librarySearchMode === "clip";
  const contentMode = () => imageMode() || clipMode();
  const contentQuery = () => (clipMode() ? state.clipQuery ?? "" : imageMode() ? state.imageQuery : "").trim();
  function referenceQuery(filters) {
    const params = libraryFilterParams(filters);
    params.delete("collection");
    if (collection() !== "all") params.set("collection", collection());
    return params;
  }
  let f = state.filters;
  const motionFilter = () => clipMode() ? "clip" : f.motion;
  if (kind === "titles") {
    return mountTitles(el, ctx, collection(), isOriginals() ? "project" : "title", isCurrent);
  }
  if (imageMode() && f.motion === "clip") state.librarySearchMode = "metadata";
  const allowsRandomSort = () => !isFav && !contentMode();
  const usesRandomSort = () => allowsRandomSort() && f.sort === "random";
  const keepsSortedPage = () => usesRandomSort() || (f.sort === "shot_time" && !contentQuery());
  function currentLayout() {
    const saved = pendingShotLayout ?? state.shotLayout;
    return Object.hasOwn(shotLayouts, saved) ? saved : "contact";
  }
  function showLayout() {
    const control = $("#shot-layout");
    if (!control) return;
    const layout = currentLayout();
    control.value = layout;
    $("#shot-results").dataset.layout = layout;
  }
  const canFullscreen = document.fullscreenEnabled && typeof document.documentElement.requestFullscreen === "function";
  el.innerHTML = `<header class="page-head"><div><h1>${isFav ? "Favorites" : "Shot library"}</h1>${isFav ? '<p class="subhead">References you’ve marked for another look.</p>' : ""}</div><button type="button" id="shot-archive-link">Archive &amp; Trash</button></header>
  ${isFav ? "" : `<div class="reference-toolbar">
    <div class="reference-scopes" role="group" aria-label="Reference collection"><button type="button" data-reference-scope="${originalsCollection}">Director originals</button><button type="button" data-reference-scope="shotdeck">ShotDeck</button><button type="button" data-reference-scope="all">All references</button></div>
    <div class="row" id="shotdeck-actions" ${isShotDeck() ? "" : "hidden"}>
      <a href="#feeds?view=drops">Browse announcements</a>
      <a href="${shotDeckNewReleases}" target="_blank" rel="noopener noreferrer">New on ShotDeck</a>
      <button type="button" data-open-shot-links>ShotDeck links</button>
      <button type="button" id="import-deck" hidden>${icon("plus")} Import from ShotDeck</button>
    </div>
  </div>`}
  <form class="searchbar" role="search">${icon("search")}<input id="search" type="search" autocomplete="off" aria-label="Search shots" placeholder="Search light, subject, composition, or film…" value="${h(f.q || "")}"><div class="search-actions">${isFav ? "" : `<select id="search-mode" aria-label="Search mode"><option value="metadata">Metadata</option><option value="image">Image content</option><option value="clip">Clip content</option></select><button type="button" id="visual-search">Find by image</button><button type="button" id="color-search" aria-label="Find by color">Color</button>`}<button type="button" id="filters" aria-expanded="false">${icon("filter")} Filters</button></div></form>
  ${isFav ? "" : `<div class="clip-search-hint row" data-clip-search-hint hidden><p class="muted" id="clip-search-hint"></p><button type="button" data-clip-all-references hidden>Search All references</button></div>
    <div class="image-search-status row" hidden><p class="muted" role="status"></p><button type="button" data-download-search hidden>Download search model</button><button type="button" data-clip-index-toggle hidden></button></div>`}
  <div class="quick-filters" hidden></div><div class="filter-drawer" hidden></div><div class="query-chips chips"></div><div id="library-body" aria-live="polite"></div>`;

  let knownSize = 0;
  let knownShotDeckRevision;
  let knownMotionRevision;
  let timer,
    indexTimer,
    arrivalsTimer,
    checkingArrivals = false,
    loading = false,
    request = 0,
    page = keepsSortedPage() ? Number(f.page || 1) : 1,
    facets = null,
    selection = false;
  const body = $("#library-body", el),
    filterBox = $(".filter-drawer", el),
    searchbar = $(".searchbar", el),
    quick = $(".quick-filters", el),
    shotDeckActions = $("#shotdeck-actions", el),
    importDeck = $("#import-deck", el);
  const searchInput = $("#search", el);
  const searchMode = $("#search-mode", el);
  const contentStatus = $(".image-search-status", el);
  const downloadModel = $("[data-download-search]", el);
  const clipHint = $("[data-clip-search-hint]", el);
  const clipAllReferences = $("[data-clip-all-references]", el);
  const clipIndexToggle = $("[data-clip-index-toggle]", el);
  let installing = false;
  const filterLabel = field => field === "motion" ? "Motion availability"
    : isOriginals() && field === "film" ? "Project" : labels[field];
  const filterValueLabel = (field, value) => field === "motion" && Object.hasOwn(motionModes, value)
    ? motionModes[value] : value;
  if (!isFav) $("#color-search", el).onclick = () => openColorSearch(
    ctx, (match, matches, position) => detail(match, ctx, matches, position),
  );
  if (!isFav) $("#visual-search", el).onclick = () => openVisualSearch(
    ctx, collection(), (match, matches, position) => detail(match, ctx, matches, position),
  );
  function syncSearchInput() {
    if (searchMode) searchMode.value = state.librarySearchMode;
    searchInput.value = contentMode() ? contentQuery() : f.q || "";
    if (contentMode()) searchInput.maxLength = 512;
    else searchInput.removeAttribute("maxlength");
    searchInput.placeholder = clipMode() ? "Describe what’s visible in a clip…"
      : imageMode() ? "Describe what’s visible in the shot…" : "Search light, subject, composition, or film…";
    if (clipMode()) searchInput.setAttribute("aria-describedby", "clip-search-hint");
    else searchInput.removeAttribute("aria-describedby");
    if (clipHint) {
      clipHint.hidden = !clipMode();
      clipAllReferences.hidden = collection() === "all";
      $("p", clipHint).textContent = isShotDeck()
        ? "ShotDeck contains stills. Clip content searches local clips in All references."
        : "Clip content searches visuals in local clips.";
    }
    if (contentStatus) contentStatus.hidden = true;
  }
  syncSearchInput();
  if (searchMode) searchMode.onchange = guard(async () => {
    clearTimeout(timer);
    timer = null;
    state.librarySearchMode = searchMode.value;
    state.clipIndexedOnly = false;
    if (imageMode() && f.motion === "clip") {
      delete f.motion;
      toast("Image content searches stills. Cleared the Local clips filter.");
    }
    selection = false;
    state.selected.clear();
    syncSearchInput();
    await applyFilters();
  });
  $("#shot-archive-link", el).onclick = () => {
    ctx.state.shotRecoveryOrigin = location.hash;
    ctx.go("shot-archive");
  };
  const facetRows = field => {
    const rows = facets[field === "tag" ? "tags" : field === "color" ? "colors" : field] || [];
    return field === "people_count" ? [...rows].sort((a, b) => peopleCounts.indexOf(a.value) - peopleCounts.indexOf(b.value)) : rows;
  };
  function facetOptions(field, placeholder, showCount = false) {
    const selected = facetValues(f[field]);
    const choice = selected.length === 1 ? selected[0] : `${selected.length} selected`;
    return `<option value="">${h(placeholder)}</option>${selected.length ? `<option selected disabled hidden>${h(choice)}</option>` : ""}${facetRows(field).map(({value, count}) =>
      `<option value="${h(value)}" ${selected.includes(value) ? "disabled" : ""}>${h(value)}${showCount ? ` (${count})` : ""}</option>`
    ).join("")}`;
  }
  function applyFilters() {
    page = 1;
    delete f.page;
    ctx.syncLibraryHistory();
    return load().finally(scheduleArrivals);
  }
  function rememberSortedPage(options) {
    if (!keepsSortedPage()) return;
    if (page > 1) f.page = String(page);
    else delete f.page;
    ctx.syncLibraryHistory(options);
  }
  function setFilter(key, value) {
    if (!value) delete f[key];
    else if (key === "motion") f.motion = value;
    else f[key] = [...new Set([...facetValues(f[key]), value])];
    return applyFilters();
  }
  function resetFilters({ keepImageQuery = false } = {}) {
    clearTimeout(timer);
    timer = null;
    const {sort, seed} = f;
    state.filters = f = {};
    if (!isFav && sort === "random") {
      f.sort = sort;
      if (seed) f.seed = seed;
    }
    if (imageMode() && !keepImageQuery) state.imageQuery = "";
    if (clipMode()) state.clipQuery = "";
    syncSearchInput();
    page = 1;
  }
  const scopes = $$("[data-reference-scope]", el);
  for (const button of scopes) {
    button.onclick = guard(async () => {
      if (state.libraryCollection === button.dataset.referenceScope) return;
      state.libraryCollection = button.dataset.referenceScope;
      state.selected.clear();
      selection = false;
      if (clipMode()) {
        clearTimeout(timer);
        timer = null;
        state.clipQuery = searchInput.value.trim();
        syncSearchInput();
      } else {
        const { motion } = f;
        resetFilters({ keepImageQuery: true });
        if (motion) f.motion = motion;
      }
      await applyFilters();
    });
  }
  if (clipAllReferences) clipAllReferences.onclick = () => {
    const all = $("[data-reference-scope='all']", el);
    all.focus();
    all.click();
  };
  if (importDeck) importDeck.onclick = () => importShotDeck(ctx);
  function narrowFilters(input) {
    const term = input.value.trim().toLocaleLowerCase();
    let visible = 0;
    for (const select of $$("[data-filter]", filterBox)) {
      const byName = filterLabel(select.dataset.filter).toLocaleLowerCase().includes(term);
      let byValue = false;
      for (const option of select.options) {
        if (!option.value) continue;
        option.hidden = !byName && !option.value.toLocaleLowerCase().includes(term);
        if (!option.hidden) byValue = true;
      }
      select.closest("label").hidden = !(byName || byValue);
      if (byName || byValue) visible++;
    }
    const output = $("[data-filter-status]", filterBox);
    output.textContent = visible ? (term ? `${visible} ${visible === 1 ? "filter" : "filters"}` : "") :
      term ? "No matches. Try a filter name or another value." : "Add details to a shot to filter by them.";
  }
  function filterControls() {
    const before = $("[data-filter-search]", filterBox);
    const query = before?.value || "";
    const restoreFocus = before && document.activeElement === before;
    const opts = Object.keys(labels).filter(field => !Object.hasOwn(quickFilters, field) && facetRows(field).length);
    filterBox.innerHTML = `<div class="filter-fields">${opts.map(field => `<label>${h(filterLabel(field))}<select data-filter="${field}">${facetOptions(field, "All", true)}</select></label>`).join("")}</div><div class="row">${contentMode() ? "" : "<button data-save>Save search</button>"}<button data-reset>Reset filters</button></div>${state.desk.searches.length ? `<h3>Saved searches</h3><div class="saved-list">${state.desk.searches.map((s, i) => `<span><button data-load="${i}">${h([...new URLSearchParams(s)].filter(([field]) => field !== "seed" && field !== "page").map(([field, value]) => filterValueLabel(field, value)).join(" / "))}</button><button data-forget="${i}" aria-label="Remove saved search">${icon("close")}</button></span>`).join("")}</div>` : ""}`;
    filterBox.insertAdjacentHTML("afterbegin", `<div class="filter-finder">
      <input type="search" data-filter-search aria-label="Find a filter" placeholder="Find a filter or value" maxlength="300" autocomplete="off">
      <span role="status" data-filter-status></span>
    </div>`);
    const finder = $("[data-filter-search]", filterBox);
    finder.value = query;
    finder.oninput = () => narrowFilters(finder);
    narrowFilters(finder);
    if (restoreFocus) finder.focus({preventScroll:true});
    $$("[data-filter]", filterBox).forEach(
      (s) =>
        (s.onchange = guard(() => setFilter(s.dataset.filter, s.value))),
    );
    $("[data-reset]", filterBox).onclick = guard(async () => {
      finder.value = "";
      resetFilters();
      await applyFilters();
    });
    const save = $("[data-save]", filterBox);
    if (save) save.onclick = guard(async () => {
      const query = libraryFilterParams(f);
      query.delete("page");
      await api("/api/desk/search", { query: query.toString(), saved: true });
      await ctx.refreshDesk();
      filterControls();
      toast("Search saved");
    });
    $$("[data-load]", filterBox).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          state.filters = f = readLibraryFilters(
            new URLSearchParams(state.desk.searches[+b.dataset.load]),
          );
          if (!isFav) state.librarySearchMode = "metadata";
          syncSearchInput();
          await applyFilters();
        })),
    );
    $$("[data-forget]", filterBox).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          await api("/api/desk/search", {
            query: state.desk.searches[+b.dataset.forget],
            saved: false,
          });
          await ctx.refreshDesk();
          filterControls();
        })),
    );
  }
  function canRefresh() {
    return isCurrent() && !loading && !timer && !selection && !document.hidden && !$("#dialog").open
      && !$$(".tile-video", body).some(video => !video.paused);
  }
  function showContentStatus(model, progress, error) {
    if (!contentStatus) return;
    const clip = clipMode();
    const download = contentMode() && model && ["missing", "error"].includes(model.model_state) && !installing;
    if (clip && progress?.state === "ready") state.clipIndexedOnly = false;
    const toggle = clip && ["indexing", "partial"].includes(progress?.state);
    const unit = clip ? "clip" : "still";
    let message = error?.message || "";
    if (installing) message = "Downloading and verifying the search model…";
    else if (!message && download && model.model_state === "missing") {
      message = `${clip ? "Clip content" : "Image content"} needs a one-time ${Math.ceil(model.model_bytes / 1_000_000)} MB model download. Searches stay on this device.`;
    } else if (!message && model?.model_state !== "ready") message = model?.message || "Checking the local search model…";
    else if (!message && progress?.state === "searching") {
      message = state.clipIndexedOnly ? "Searching indexed clips…" : "Searching clip content…";
    }
    else if (!message && progress?.state === "indexing") {
      message = `Indexing ${unit}s. ${progress.indexed + progress.skipped} of ${progress.eligible} checked.`;
    } else if (!message && progress?.state === "partial") {
      message = `Indexing paused. Searching ${progress.indexed} of ${progress.eligible} clips.`;
    } else if (!message && progress?.skipped) {
      message = `${progress.skipped} ${unit}${progress.skipped === 1 ? "" : "s"} could not be indexed.`;
    }
    contentStatus.hidden = !contentMode() || (!message && !download && !toggle);
    const status = $("p", contentStatus);
    if (status.textContent !== message) status.textContent = message;
    downloadModel.hidden = !download;
    downloadModel.disabled = installing;
    downloadModel.textContent = model?.model_state === "error" ? "Retry model download" : "Download search model";
    if (!toggle && document.activeElement === clipIndexToggle) searchInput.focus({preventScroll: true});
    clipIndexToggle.hidden = !toggle;
    clipIndexToggle.disabled = false;
    clipIndexToggle.textContent = state.clipIndexedOnly ? "Resume indexing" : "Stop and show indexed clips";
  }
  if (clipIndexToggle) clipIndexToggle.onclick = guard(async () => {
    state.clipIndexedOnly = !state.clipIndexedOnly;
    clipIndexToggle.disabled = true;
    await applyFilters();
    if (isCurrent() && document.activeElement === document.body) {
      (clipIndexToggle.hidden ? searchInput : clipIndexToggle).focus({preventScroll: true});
    }
  });
  if (downloadModel) downloadModel.onclick = guard(async () => {
    if (installing) return;
    installing = true;
    showContentStatus();
    try {
      await api("/api/semantic-model/install", { confirmed: true });
    } catch (error) {
      if (isCurrent() && contentMode()) {
        installing = false;
        showContentStatus({ model_state: "error" }, null, error);
      }
      return;
    } finally {
      installing = false;
    }
    if (isCurrent() && contentMode()) await load();
  });
  function scheduleIndexRefresh() {
    indexTimer = setTimeout(() => {
      if (!isCurrent() || !contentMode()) return;
      if (!canRefresh()) return scheduleIndexRefresh();
      load({ background: true }).catch(error => {
        if (isCurrent() && contentMode()) showContentStatus({ model_state: "ready" }, null, error);
      });
    }, 550);
  }
  async function load({ background = false } = {}) {
    if (!isCurrent()) return;
    const n = ++request;
    clearTimeout(indexTimer);
    loading = true;
    const visual = imageMode();
    const clip = clipMode();
    const content = visual || clip;
    const searchableContent = content && !(clip && isShotDeck());
    const random = usesRandomSort();
    const query = contentQuery();
    const params = { ...f, page: String(page), page_size: "24" };
    if (content) delete params.q;
    if (clip) params.motion = "clip";
    if (!random && params.sort === "random") {
      delete params.sort;
      delete params.seed;
    }
    if (isFav) params.ids = state.desk.favorites.join(",");
    let r, model, contentError;
    try {
      if (searchableContent) {
        try {
          model = await api("/api/semantic-model");
          if (query && model.model_state === "ready" && n === request && isCurrent()) {
            const contentParams = { ...params, q: query, collection: collection() };
            delete contentParams.sort;
            if (clip) {
              delete contentParams.motion;
              if (state.clipIndexedOnly) contentParams.indexed_only = true;
              if (!background) showContentStatus(model, {state: "searching"});
            }
            r = await api(clip ? "/api/clip-content-search" : "/api/semantic-search", contentParams);
          }
        } catch (error) {
          contentError = error;
        }
      }
      if (n !== request || !isCurrent()) return;
      r ??= await api("/api/shots?" + referenceQuery(params));
    } finally {
      if (n === request) loading = false;
    }
    if (n !== request || !isCurrent()) return;
    if (background && !canRefresh()) {
      if (searchableContent) scheduleIndexRefresh();
      return;
    }
    const pendingContent = query && searchableContent && !["ready", "partial"].includes(r.semantic?.state);
    if (!pendingContent && (motionFilter() || query || keepsSortedPage()) && page > Math.max(1, r.pages)) {
      page = Math.max(1, r.pages);
      rememberSortedPage({replace: true});
      return load({ background });
    }
    const scrollTop = background ? window.scrollY : 0;
    facets = r.facets;
    knownSize = r.library_total;
    knownShotDeckRevision = r.shotdeck_revision;
    knownMotionRevision = r.motion_revision;
    const needsDeck = !clip && isShotDeck() && !knownSize;
    const needsOriginals = !clip && isOriginals() && !knownSize;
    for (const button of scopes) {
      button.setAttribute("aria-pressed", String(state.libraryCollection === button.dataset.referenceScope));
    }
    searchbar.hidden = needsDeck || needsOriginals;
    quick.hidden = searchbar.hidden;
    if (searchbar.hidden && contentStatus) contentStatus.hidden = true;
    if (shotDeckActions) {
      shotDeckActions.hidden = !isShotDeck();
      importDeck.hidden = needsDeck;
    }
    if (needsDeck) {
      filterBox.hidden = true;
      $("#filters", el).setAttribute("aria-expanded", "false");
      $(".query-chips", el).replaceChildren();
      body.innerHTML = `<div class="empty shotdeck-empty"><h2>Import ShotDeck references</h2><p>Choose individual JPEGs or deck ZIPs exported from your ShotDeck account. A deck ZIP can contain JPEG and PNG stills.</p><div class="row"><button class="primary" data-choose-deck>${icon("plus")} Choose JPEGs or ZIPs</button><a href="${shotDeckExportHelp}" target="_blank" rel="noopener noreferrer">How to export a deck</a><a href="https://shotdeck.com/" target="_blank" rel="noopener noreferrer">Browse ShotDeck</a></div></div>`;
      $("[data-choose-deck]", body).onclick = () => importShotDeck(ctx);
      return;
    }
    if (needsOriginals) {
      filterBox.hidden = true;
      $("#filters", el).setAttribute("aria-expanded", "false");
      $(".query-chips", el).replaceChildren();
      body.innerHTML = `<div class="empty"><h2>No Director originals yet</h2><p>AI-generated frames created for Director appear here.</p></div>`;
      return;
    }
    const activeFacet = document.activeElement?.dataset;
    const facetsMarkup = Object.entries(quickFilters).map(([field, placeholder]) => {
      const projectFilter = isOriginals() && field === "film";
      return `<label>${h(filterLabel(field))}<select data-quick="${field}" ${facetRows(field).length ? "" : "disabled"}>${facetOptions(field, projectFilter ? "All projects" : placeholder)}</select></label>`;
    }).join("");
    quick.innerHTML = facetsMarkup + (clip ? "" : `<label>${filterLabel("motion")}<select data-quick="motion">
      <option value="">All shots</option>${Object.entries(motionModes).map(([value, label]) =>
        `<option value="${value}" ${f.motion === value ? "selected" : ""} ${visual && value === "clip" ? "disabled" : ""}>${label}</option>`).join("")}
    </select></label>`);
    for (const select of $$("[data-quick]", quick)) {
      select.onchange = guard(() => setFilter(select.dataset.quick, select.value));
    }
    if (!filterBox.hidden) filterControls();
    const activeField = activeFacet?.quick || activeFacet?.filter;
    if (activeField === "motion" || Object.hasOwn(labels, activeField)) {
      $(`[data-${activeFacet.quick ? "quick" : "filter"}="${activeField}"]`, el)?.focus({preventScroll: true});
    }
    const filterChips = Object.entries(f)
      .filter(([field]) => (!clip && field === "motion") || Object.hasOwn(labels, field))
      .flatMap(([field, values]) => facetValues(values).map(value =>
        `<button data-clear="${h(field)}" data-value="${h(value)}" aria-label="Remove ${h(filterLabel(field))} filter ${h(filterValueLabel(field, value))}">${h(filterLabel(field))} / ${h(filterValueLabel(field, value))} ${icon("close")}</button>`,
      ),
      )
      .join("");
    const exclusions = r.query_exclusions?.length
      ? `<span class="query-exclusion">Excluding ${h(r.query_exclusions.join(", "))}</span>`
      : "";
    $(".query-chips", el).innerHTML = filterChips + exclusions;
    $$("[data-clear]", el).forEach(
      (b) =>
        (b.onclick = guard(() => {
          const {clear: field, value} = b.dataset;
          const remaining = facetValues(f[field]).filter(selected => selected !== value);
          if (remaining.length) f[field] = remaining;
          else delete f[field];
          return applyFilters();
        })),
    );
    if (searchableContent) {
      showContentStatus(model, r.semantic, contentError);
      if (r.semantic?.state === "indexing" || model?.model_state === "installing" || contentError?.status === 409) {
        scheduleIndexRefresh();
      }
    }
    if (pendingContent) {
      body.replaceChildren();
      return;
    }
    const layout = currentLayout();
    const sorts = query ? [["relevance", clip ? "Clip match" : "Image match"]]
      : allowsRandomSort() ? [...shotSorts, ["random", "Random"]] : shotSorts;
    const sort = query ? "relevance"
      : (f.sort === "random" && !random ? "" : f.sort) || (params.q ? "relevance" : "newest");
    const emptyMessage = isFav
      ? "Star a shot in the library to keep it here."
      : isShotDeck() && f.motion === "clip"
        ? "Choose All references to find local clips across collections, or clear this filter to see ShotDeck stills."
        : "Try a broader search, clear a filter, or import a reference.";
    const resultType = clip ? "clip" : "shot";
    body.innerHTML = `<div class="results-bar shot-results-bar"><div class="result-name"><span>${r.total} ${resultType}${r.total === 1 ? "" : "s"}</span></div><div class="row">
      <select id="shot-layout" aria-label="Shot layout" aria-controls="shot-results">${Object.entries(shotLayouts).map(([value, label]) =>
        `<option value="${value}" ${value === layout ? "selected" : ""}>${label}</option>`).join("")}</select>
      <select id="sort" aria-label="Sort shots" ${query ? "disabled" : ""}>${sorts.map(([value, label]) =>
        `<option value="${value}" ${sort === value ? "selected" : ""}>${label}</option>`).join("")}</select>
      ${random ? `<button type="button" class="quiet" id="shuffle-again" ${r.total < 2 ? "disabled" : ""}>Shuffle again</button>` : ""}
      ${canFullscreen ? `<button type="button" class="quiet" id="shot-fullscreen" ${document.fullscreenElement ? "hidden" : ""}>Full screen</button>` : ""}
      <button class="quiet" id="multi">${selection ? "Done" : "Select"}</button>
    </div></div><div class="multi-actions row" ${selection ? "" : "hidden"}><button id="pin-many">Pin selected (${state.selected.size})</button><button id="add-many">Add selected to project…</button><button type="button" data-presentation-pdf ${state.selected.size ? "" : "disabled"}>Download presentation PDF</button>${shotOrganization(`Organize selected (${state.selected.size})`)}</div><div id="shot-results" class="shot-grid ${selection ? "selecting" : ""}" data-layout="${layout}">${r.shots.map((s) => card(s, ctx, sort === "shot_time")).join("")}</div>${!r.total ? `<div class="empty"><h2>${isFav ? "No matching favorites" : clip ? "No matching clips" : "No matching shots"}</h2>${clip && isShotDeck() ? "" : `<p>${emptyMessage}</p>`}</div>` : ""}${r.pages > 1 ? `<div class="pagination"><button data-page="-1" ${page === 1 ? "disabled" : ""}>Previous</button><span>Page ${page} of ${r.pages}</span><button data-page="1" ${page === r.pages ? "disabled" : ""}>Next</button></div>` : ""}`;
    $("#shot-layout", body).onchange = guard(async (event) => {
      const layout = event.target.value;
      pendingShotLayout = layout;
      showLayout();
      const write = lastLayoutWrite.then(async () => {
        const saved = await api("/api/desk/shot-layout", {layout});
        state.shotLayout = saved.shot_layout;
      });
      const settled = lastLayoutWrite = write.catch(() => {});
      try {
        await write;
      } finally {
        if (lastLayoutWrite === settled) {
          pendingShotLayout = null;
          showLayout();
        }
      }
    });
    if (canFullscreen) {
      $("#shot-fullscreen", body).onclick = async () => {
        try {
          await document.documentElement.requestFullscreen();
        } catch {
          toast("Full screen is unavailable in this window.");
        }
      };
    }
    $("#sort", body).onchange = guard(async (e) => {
      f.sort = e.target.value;
      if (usesRandomSort()) f.seed = shuffleSeed();
      else delete f.seed;
      await applyFilters();
      $("#sort", body)?.focus({preventScroll: true});
    });
    if (random) {
      $("#shuffle-again", body).onclick = guard(async () => {
        f.seed = shuffleSeed();
        await applyFilters();
        $("#shuffle-again", body)?.focus({preventScroll: true});
      });
    }
    $("#multi", body).onclick = guard(async () => {
      selection = !selection;
      if (!selection) state.selected.clear();
      await load();
    });
    async function finishSelection() {
      state.selected.clear();
      selection = false;
      await load();
      $("#multi", body)?.focus();
    }
    $("#pin-many", body).onclick = guard(async () => {
      if (!state.selected.size) return toast("Select a shot first");
      await ctx.pin([...state.selected]);
      ctx.openCanvas();
      await finishSelection();
    });
    $("#add-many", body).onclick = () => {
      if (!state.selected.size) return toast("Select a shot first");
      ctx.addToProject([...state.selected], finishSelection);
    };
    const presentation = $("[data-presentation-pdf]", body);
    presentation.onclick = async () => {
      if (presentation.disabled || !selection || !isCurrent()) return;
      const ids = [...state.selected];
      if (!ids.length) return;
      presentation.disabled = true;
      const box = modal("Download presentation PDF", `<div class="stack">
        <p>${ids.length} selected ${ids.length === 1 ? "shot" : "shots"} · One widescreen page per still</p>
        <output data-presentation-status></output>
        <div class="row"><button type="button" data-cancel-presentation>Cancel export</button></div>
      </div>`);
      const close = $("[data-cancel-presentation]", box);
      close.onclick = closeModal;
      try {
        await downloadPresentation($("[data-presentation-status]", box), async signal => {
          const byId = new Map();
          for (let start = 0; start < ids.length; start += 100) {
            const batch = ids.slice(start, start + 100);
            const query = new URLSearchParams({ ids: batch.join(","), page_size: batch.length });
            const { shots } = await api("/api/shots?" + query, undefined, undefined, { signal });
            for (const shot of shots) byId.set(shot.id, shot);
          }
          const missing = ids.filter(id => !byId.has(id)).length;
          if (missing) {
            throw Error(`${missing} selected ${missing === 1 ? "shot is" : "shots are"} unavailable. Refresh the library and select the available shots again.`);
          }
          const shots = ids.map(id => byId.get(id));
          const frames = shots.map(shot => ({ id: shot.id, shot_id: shot.id, title: shot.title }));
          return { board: { title: "Selected shots", frames }, shots };
        }, { isCurrent });
      } finally {
        close.textContent = "Close";
        presentation.disabled = !state.selected.size;
      }
    };
    bindShotOrganization($(".multi-actions .shot-organization", body), api, () => [...state.selected], async () => {
      if (!isCurrent()) return;
      if (page > 1) {
        page = 1;
        rememberSortedPage({replace: true});
      }
      await finishSelection();
    });
    $$("[data-page]", body).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          page += Number(b.dataset.page);
          rememberSortedPage();
          await load();
          el.scrollIntoView();
        })),
    );
    let latestTilePreview;
    $$(".shot-card", body).forEach((node, i) => {
      const shot = r.shots[i];
      dragShot(node, shot.id);
      const clip = shot.motion_clip_url || state.desk.clips[shot.id];
      if (clip) {
        const preview = document.createElement("button");
        preview.className = "clip-preview";
        preview.setAttribute("aria-label", "Preview clip");
        preview.innerHTML = `${icon("film")}<span>Preview clip</span>`;
        preview.onclick = () => {
          $(".tile-video", node)?.remove();
          const video = document.createElement("video");
          latestTilePreview = video;
          video.muted = true;
          video.controls = true;
          video.playsInline = true;
          video.className = "tile-video";
          function openClipRecovery() {
            if (!video.isConnected) return;
            video.remove();
            if (video === latestTilePreview && n === request && isCurrent() && !$("#dialog").open)
              detail(shot, ctx, r.shots, i);
          }
          video.onended = () => video.remove();
          video.onerror = openClipRecovery;
          video.onloadedmetadata = () => {
            if (!video.videoWidth) openClipRecovery();
            else if (hasClipMatch(shot) && shot.match_seconds <= video.duration) {
              video.currentTime = shot.match_seconds;
            }
          };
          $(".still", node).append(video);
          video.src = clip;
          video.play().catch(error => {
            if (error.name === "NotSupportedError") openClipRecovery();
          });
        };
        $(".still", node).append(preview);
      }
      $$("[data-inspect]", node).forEach(
        (b) => (b.onclick = guard(() => detail(shot, ctx, r.shots, i))),
      );
      $("[data-edit-type]", node).onclick = () => editMetadata(shot, ctx, true);
      $("[data-pin]", node).onclick = guard(async () => {
        await ctx.pin([shot.id]);
        ctx.openCanvas();
      });
      $("[data-fave]", node).onclick = guard(async () => {
        await api("/api/desk/favorite", {
          id: shot.id,
          saved: !state.desk.favorites.includes(shot.id),
        });
        await ctx.refreshDesk();
        await load();
      });
      $("input", node).onchange = (e) => {
        if (e.target.checked) state.selected.add(shot.id);
        else state.selected.delete(shot.id);
        node.classList.toggle("selected", e.target.checked);
        $("#pin-many", body).textContent =
          `Pin selected (${state.selected.size})`;
        presentation.disabled = !state.selected.size;
        $(".multi-actions .shot-organization summary", body).textContent = `Organize selected (${state.selected.size})`;
      };
    });
    if (background) window.scrollTo({ top: scrollTop, behavior: "instant" });
  }
  $("#filters", el).onclick = () => {
    filterBox.hidden = !filterBox.hidden;
    if (filterBox.hidden) filterBox.replaceChildren();
    $("#filters", el).setAttribute("aria-expanded", String(!filterBox.hidden));
    if (facets && !filterBox.hidden) filterControls();
  };
  const search = guard(async () => {
    clearTimeout(timer);
    timer = null;
    const val = searchInput.value.trim();
    if (clipMode()) state.clipQuery = val;
    else if (imageMode()) state.imageQuery = val;
    else if (val) f.q = val;
    else delete f.q;
    await applyFilters();
  });
  $(".searchbar", el).onsubmit = (e) => {
    e.preventDefault();
    search();
  };
  $("#search", el).oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(search, 180);
  };
  await load();
  scheduleArrivals();
  function scheduleArrivals() {
    clearTimeout(arrivalsTimer);
    if (isCurrent() && !checkingArrivals && !(clipMode() && state.clipIndexedOnly)) {
      arrivalsTimer = setTimeout(checkForArrivals, isShotDeck() || motionFilter() ? 5000 : 45000);
    }
  }
  async function checkForArrivals() {
    if (!canRefresh()) return scheduleArrivals();
    checkingArrivals = true;
    const version = request;
    try {
      const motion = motionFilter();
      const status = await api(isShotDeck() && !motion
        ? "/api/shotdeck/status"
        : "/api/library-size?" + referenceQuery({motion}));
      const count = status.total ?? status.count;
      const shotDeckRevision = status.revision ?? status.shotdeck_revision;
      const metadataChanged = shotDeckRevision !== undefined && shotDeckRevision !== knownShotDeckRevision;
      const motionChanged = status.motion_revision !== undefined && status.motion_revision !== knownMotionRevision;
      if (version === request && (count !== knownSize || metadataChanged || motionChanged) && canRefresh()) {
        if (metadataChanged || isShotDeck()) void ctx.refreshArrivalCount();
        if (!isShotDeck() && count !== knownSize) await ctx.refreshDesk();
        if (version !== request || !canRefresh()) return;
        await load({ background: true });
      }
    } catch {
      // Offline catch-up happens on the next poll or the next normal search.
    } finally {
      checkingArrivals = false;
      scheduleArrivals();
    }
  }
}
function importShotDeck(ctx) {
  const box = modal(
    "Import ShotDeck references",
    `<form class="stack">
      <label>ShotDeck JPEGs or deck ZIPs<input name="deck" type="file" accept=".jpg,.jpeg,image/jpeg,.zip,application/zip,application/x-zip-compressed" aria-describedby="shotdeck-import-formats" multiple required></label>
      <p class="muted" id="shotdeck-import-formats">Deck ZIPs can contain JPEG and PNG stills. Keep individual JPEG names like Film_AB12CD34.jpg so Director can link them to their shots and matching clips.</p>
      <label>Shot type for all frames<select name="framing"><option value="">Use each frame’s label</option>${shotTypes.map(type => `<option>${h(type)}</option>`).join("")}</select></label>
      <p class="muted">For automatic import, save exported deck ZIPs to your ShotDeck inbox. For a plain-named export like My Deck.zip, use this picker or the dedicated inbox. See Shot sources for setup.</p>
      <div class="row"><button type="submit" class="primary">Import deck</button><a href="${shotDeckExportHelp}" target="_blank" rel="noopener noreferrer">How to export a deck</a></div>
      <output role="status"></output>
      <ul class="stack" data-deck-errors hidden></ul>
      <button type="button" data-view-decks hidden>View ShotDeck library</button>
    </form>`,
  );
  const form = $("form", box);
  const {deck, framing} = form.elements;
  const out = $("output", form), button = $("button[type=submit]", form);
  const errors = $("[data-deck-errors]", form), view = $("[data-view-decks]", form);
  let pending = [], imported = 0, complete = 0;
  const isJpeg = file => /\.jpe?g$/i.test(file.name);
  const frameCount = count => `${count} ${count === 1 ? "frame" : "frames"}`;
  function openCollection() {
    ctx.state.libraryCollection = "shotdeck";
    ctx.state.filters = {};
    ctx.state.selected.clear();
    closeModal();
    ctx.go("library");
  }
  view.onclick = openCollection;
  deck.onchange = () => {
    pending = Array.from(deck.files);
    imported = complete = 0;
    out.textContent = "";
    errors.replaceChildren();
    errors.hidden = view.hidden = true;
    button.textContent = pending.some(isJpeg)
      ? (pending.length === 1 ? "Import JPEG" : `Import ${pending.length} files`)
      : (pending.length > 1 ? `Import ${pending.length} decks` : "Import deck");
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!pending.length || button.disabled) return;
    const endpoint = "/api/shotdeck/import" + (framing.value ? "?" + new URLSearchParams({shot_size: framing.value}) : "");
    const failed = [];
    button.disabled = deck.disabled = framing.disabled = true;
    errors.replaceChildren();
    errors.hidden = view.hidden = true;
    try {
      for (const [index, file] of pending.entries()) {
        out.textContent = `Importing file ${index + 1} of ${pending.length}…`;
        try {
          const result = isJpeg(file)
            ? await ctx.api("/api/shotdeck/import-jpeg?" + new URLSearchParams({ filename: file.name, shot_size: framing.value }),
                file.slice(0, file.size, "image/jpeg"))
            : await ctx.api(endpoint, file.slice(0, file.size, "application/zip"));
          imported += result.imported;
          complete += 1;
        } catch (error) {
          failed.push(file);
          const item = document.createElement("li");
          item.textContent = `${file.name} · ${error.message}`;
          errors.append(item);
        }
      }
      pending = failed;
      if (complete) void ctx.refreshArrivalCount();
      if (!box.isConnected || !box.closest("dialog").open) return;
      if (!failed.length) {
        openCollection();
        toast(imported ? `${frameCount(imported)} imported from ShotDeck` : "These frames are already in the library.");
        return;
      }
      errors.hidden = false;
      view.hidden = complete === 0;
      const kind = failed.some(isJpeg) ? "file" : "deck";
      out.textContent = `${frameCount(imported)} added. ${failed.length} ${kind}${failed.length === 1 ? " needs" : "s need"} attention.`;
      button.textContent = `Retry failed ${kind}${failed.length === 1 ? "" : "s"}`;
    } finally {
      button.disabled = deck.disabled = framing.disabled = false;
    }
  };
}
function importShot(ctx) {
  const box = modal(
    "Import a shot",
    `<form class="stack"><label>Reference image or clip<input name="file" type="file" accept="image/jpeg,image/png,image/webp,video/mp4" required></label><label>Shot title<input name="title" placeholder="Give the frame a name" required maxlength="180"></label><div class="form-grid"><label>Film or project<input name="film"></label><label>Media type${mediaTypeSelect()}</label></div><label>Credit<input name="attribution"></label><label>License or usage permission<input name="license" placeholder="Personal reference"></label><label>Source link<input name="source_url" type="url" placeholder="https://…"></label><label>Tags<input name="tags" placeholder="Night, close-up, street"></label><label>Notes<textarea name="description" rows="2"></textarea></label><p class="muted">Images up to 16 MiB. MP4 clips up to 32 MiB.</p><button class="primary">Import into library</button><output></output></form>`,
  );
  const form = $("form", box);
  form.elements.tags.closest("label").insertAdjacentHTML("afterend", performerField() + collectionField() +
    '<label>Time period<input name="time_period" placeholder="Story setting, e.g. 1940s" maxlength="300"></label>' +
    `<details class="capture-details"><summary>People, lighting and optics</summary><div class="form-grid">${Object.keys(captureFields).map(key => captureField(key)).join("")}</div></details>`);
  form.file.onchange = () => {
    if (!form.title.value && form.file.files[0])
      form.title.value = form.file.files[0].name.replace(/\.[^.]+$/, "");
  };
  form.onsubmit = guard(async (e) => {
    e.preventDefault();
    const file = form.file.files[0],
      clip = file.type === "video/mp4" || /\.mp4$/i.test(file.name);
    if (file.size > (clip ? 32 : 16) * 1024 * 1024)
      return toast("File is too large.");
    const button = $("button", form);
    button.disabled = true;
    try {
      const payload = formValues(form);
      delete payload.file;
      payload.tags = writeCredits(payload.tags, payload.performers, [], payload.collections);
      delete payload.collections;
      delete payload.performers;
      payload[clip ? "video_base64" : "image_base64"] = await file64(file);
      const imported = await ctx.api(clip ? "/api/desk/import-clip" : "/api/shots", payload);
      await ctx.refreshDesk();
      ctx.state.libraryCollection = collectionForShot(imported);
      ctx.state.filters = {};
      closeModal();
      toast("Shot imported");
      ctx.go("library");
    } catch (err) {
      $("output", form).textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });
}
const dropKinds = {
  movie: {label: "Film", path: "/shots"},
  tv: {label: "TV", path: "/shots"},
  commercial: {label: "Commercial", path: "/browse/stills"},
  music_video: {label: "Music video", path: "/browse/stills"},
};
const dropPageSize = 20;
const dropDateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeZone: "UTC"});
const dropDate = date => dropDateFormat.format(new Date(`${date}T00:00:00Z`));
const dropSearchText = value => value.toLocaleLowerCase().normalize("NFD").replace(/\p{M}+/gu, "");

function announcedTitleUrl(item, kind) {
  if (!Object.hasOwn(dropKinds, kind) || !/^\d+$/.test(item.movie_id)) return "";
  try {
    const route = new URL(item.url);
    if (route.href !== item.url || route.origin !== "https://shotdeck.com" || route.username ||
        route.password || route.pathname !== dropKinds[kind].path) return "";
    if (route.pathname === "/shots") {
      if (route.href.includes("#") || !route.search.startsWith(`?${kind}=`) || route.search.includes("&")) return "";
      const titleKey = decodeURIComponent(route.search.slice(kind.length + 2));
      return titleKey === item.movie_id || titleKey.startsWith(`${item.movie_id}~`) ? route.href : "";
    }
    if (route.href.includes("?") || !route.hash.startsWith(`#/${kind}/`)) return "";
    const titleKey = decodeURIComponent(route.hash.slice(kind.length + 3));
    return titleKey.startsWith(`${item.movie_id}~`) ? route.href : "";
  } catch {
    return "";
  }
}

function announcedTitles(notices) {
  const titles = new Map();
  for (const notice of notices) {
    for (const item of notice.titles ?? []) {
      const kind = item.kind ?? "movie";
      const url = announcedTitleUrl(item, kind);
      if (!url || !item.title?.trim()) continue;
      const key = `${kind}:${item.movie_id}`;
      const previous = titles.get(key);
      if (previous) {
        previous.dates.add(notice.date);
        previous.preview ||= item.preview;
        if (!previous.year && item.year) {
          if (previous.local?.year && previous.local.year !== item.year) previous.local = undefined;
          Object.assign(previous, {title: item.title, year: item.year, url});
        }
        if ((!item.year || item.year === previous.year) &&
            (!previous.year || !item.local?.year || item.local.year === previous.year)) {
          previous.local ??= item.local;
        }
      } else {
        titles.set(key, {...item, kind, url, dates: new Set([notice.date])});
      }
    }
  }
  return [...titles.values()];
}

function dropTitleRow(item, selectedDate, showPreviews) {
  const {title, url, year, kind, dates, local, movie_id} = item;
  const date = selectedDate || dates.values().next().value;
  let localAction = '<span class="shotdeck-drops-no-match">No local match</span>';
  if (local) {
    const route = new URLSearchParams({collection: "shotdeck", film: local.film});
    if (local.year) route.set("year", local.year);
    const cover = /^shot-[0-9a-f]{20}$/.test(local.cover)
      ? `<img src="/media/${local.cover}" data-drop-cover="${local.cover}" alt="" loading="lazy" title="Drag to Canvas">` : "";
    localAction = `${cover}<a href="#library?${h(route)}" title="Browse ${h(local.film)} in Director">${h(local.count)} local ${local.count === 1 ? "shot" : "shots"}</a>`;
  }
  return `<li class="shotdeck-drops-title">
    <div class="shotdeck-drops-title-main">
      ${showPreviews && item.preview ? `<div class="shotdeck-drops-preview" data-drop-preview-kind="${kind}" data-drop-preview-id="${h(movie_id)}"></div>` : ""}
      <div class="shotdeck-drops-title-copy">
        <a href="${h(url)}" target="_blank" rel="noopener noreferrer" title="Open on ShotDeck"><span>${h(title)}</span>${icon("arrow")}</a>
        <span>${dropKinds[kind].label}</span>
      </div>
    </div>
    <span class="shotdeck-drops-release">${h(year || "Year unlisted")}</span>
    <time datetime="${h(date)}">${h(dropDate(date))}</time>
    <div class="shotdeck-drops-local">${localAction}</div>
  </li>`;
}

function openDropPreview(trigger, dataUrl) {
  const row = trigger.closest(".shotdeck-drops-title");
  const link = $(".shotdeck-drops-title-copy a", row);
  const title = link.textContent.trim();
  const source = location.href;
  trigger.focus({preventScroll: true});
  const body = modal("Article preview", `<figure class="shotdeck-drops-enlarged">
    <img src="${h(dataUrl)}" alt="Article preview" draggable="false">
    <figcaption><a href="${h(link.href)}" target="_blank" rel="noopener noreferrer">${h(title)}</a></figcaption>
  </figure>`, true);
  const dialog = body.closest("dialog");
  const lifetime = modalSignal(body);
  lifetime.addEventListener("abort", () => body.replaceChildren(), {once: true});
  const close = $("#close-dialog", dialog);
  $("[data-canvas-toggle]", dialog)?.remove();
  close.focus();
  history.pushState({...history.state, directorArticlePreview: true}, "");
  let closing = false;

  function finish() {
    closeModal();
    if (location.href === source) {
      const returnFocus = trigger.isConnected ? trigger : $("#shotdeck-drops-summary");
      returnFocus?.focus({preventScroll: true});
    }
  }
  function dismiss() {
    if (closing) return;
    closing = true;
    if (history.state?.directorArticlePreview && location.href === source) history.back();
    else finish();
  }

  close.onclick = dismiss;
  dialog.addEventListener("cancel", event => { event.preventDefault(); dismiss(); }, {signal: lifetime});
  window.addEventListener("popstate", finish, {once: true, signal: lifetime});
  window.addEventListener("hashchange", finish, {once: true, signal: lifetime});
}

function watchDropPreviews(results, ctx) {
  const controller = new AbortController();
  const {signal} = controller;
  const visible = new Set();
  let running = 0;

  async function load(slot) {
    const {dropPreviewKind: kind, dropPreviewId: movie_id} = slot.dataset;
    slot.textContent = "Loading image…";
    try {
      const {data_url} = await ctx.api("/api/shotdeck/tuesday-drops/preview", {kind, movie_id}, "POST", {signal});
      if (signal.aborted || !slot.isConnected) return;
      if (!/^data:image\/(?:jpeg|png);base64,[A-Za-z0-9+/]+={0,2}$/.test(data_url)) {
        slot.textContent = "Image unavailable";
        return;
      }
      const image = new Image();
      image.alt = "Article preview";
      image.draggable = false;
      image.onerror = () => { slot.textContent = "Image unavailable"; };
      image.src = data_url;
      const title = $(".shotdeck-drops-title-copy a", slot.closest(".shotdeck-drops-title")).textContent.trim();
      const trigger = document.createElement("button");
      trigger.type = "button";
      trigger.setAttribute("aria-label", `Enlarge article preview for ${title}`);
      trigger.title = "Enlarge article preview";
      trigger.innerHTML = icon("search");
      trigger.prepend(image);
      trigger.addEventListener("click", () => openDropPreview(trigger, data_url));
      slot.replaceChildren(trigger);
    } catch {
      if (!signal.aborted) slot.textContent = "Image unavailable";
    } finally {
      running--;
      pump();
    }
  }

  function pump() {
    while (!signal.aborted && !document.hidden && running < 3 && visible.size) {
      const slot = visible.values().next().value;
      visible.delete(slot);
      observer.unobserve(slot);
      if (!slot.isConnected) continue;
      running++;
      void load(slot);
    }
  }

  const observer = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      if (isIntersecting) visible.add(target);
      else visible.delete(target);
    }
    pump();
  });
  $$("[data-drop-preview-id]", results).forEach(slot => observer.observe(slot));
  document.addEventListener("visibilitychange", pump, {signal});
  return () => {
    controller.abort();
    observer.disconnect();
    visible.clear();
  };
}

function mountDropTitleIndex(section, state, ctx) {
  const index = $(".shotdeck-drops-index", section);
  const search = $("#shotdeck-drops-search", index);
  const year = $("#shotdeck-drops-year", index);
  const notice = $("#shotdeck-drops-notice", index);
  const kind = $("#shotdeck-drops-kind", index);
  const availability = $("#shotdeck-drops-availability", index);
  const summary = $("#shotdeck-drops-summary", index);
  const previewToggle = $("#shotdeck-drops-previews", index);
  const previewOptions = $(".shotdeck-drops-preview-options", index);
  const previewEmpty = $(".shotdeck-drops-preview-empty", index);
  const results = $("#shotdeck-drops-results", index);
  const headings = $(".shotdeck-drops-columns", index);
  const pagination = $(".shotdeck-drops-pagination", index);
  const previous = $("#shotdeck-drops-previous", pagination);
  const next = $("#shotdeck-drops-next", pagination);
  search.value = state.query;
  kind.value = state.kind;
  availability.value = state.availability;
  previewToggle.checked = state.previews;
  let titles = [];
  let lastData = "";
  let stopPreviews = () => {};

  function render() {
    stopPreviews();
    const query = dropSearchText(search.value.trim()).split(/\s+/).filter(Boolean);
    const matches = titles.filter(item =>
      (year.value === "all" || (item.year || "unknown") === year.value) &&
      (notice.value === "all" || item.dates.has(notice.value)) &&
      (kind.value === "all" || item.kind === kind.value) &&
      (availability.value === "all" || Boolean(item.local) === (availability.value === "local")) &&
      query.every(word => item.searchText.includes(word)));
    const pages = Math.max(1, Math.ceil(matches.length / dropPageSize));
    state.page = Math.min(state.page, pages - 1);
    const offset = state.page * dropPageSize;
    const end = Math.min(offset + dropPageSize, matches.length);
    const pageTitles = matches.slice(offset, end);
    const showPreviews = state.previews && pageTitles.some(item => item.preview);
    const total = `${titles.length.toLocaleString()} announced ${titles.length === 1 ? "title" : "titles"}`;
    const filteredCount = matches.length !== titles.length
      ? `${matches.length.toLocaleString()} ${matches.length === 1 ? "match" : "matches"} · ` : "";
    summary.textContent = !titles.length ? "No individual title links in the available notices."
      : matches.length === 0 ? `No titles match these filters · ${total}`
      : `${matches.length > dropPageSize ? `${(offset + 1).toLocaleString()}–${end.toLocaleString()} of ` : ""}${filteredCount}${total}`;
    headings.hidden = matches.length === 0;
    previewEmpty.hidden = !state.previews || showPreviews || matches.length === 0;
    results.classList.toggle("show-article-images", showPreviews);
    results.innerHTML = pageTitles.map(item => dropTitleRow(item, notice.value === "all" ? "" : notice.value, showPreviews)).join("");
    for (const image of $$("[data-drop-cover]", results)) {
      dragShot(image, image.dataset.dropCover);
      image.addEventListener("error", () => { image.hidden = true; }, {once: true});
    }
    if (showPreviews) stopPreviews = watchDropPreviews(results, ctx);
    pagination.hidden = pages === 1;
    previous.disabled = state.page === 0;
    next.disabled = state.page === pages - 1;
    $(".shotdeck-drops-page", pagination).textContent = `Page ${state.page + 1} of ${pages}`;
  }

  function updateFilters() {
    Object.assign(state, {query: search.value, year: year.value, notice: notice.value,
      kind: kind.value, availability: availability.value, page: 0});
    render();
  }
  function turnPage(increment) {
    state.page += increment;
    render();
    summary.focus({preventScroll: true});
    summary.scrollIntoView({block: "start"});
  }
  previewToggle.addEventListener("change", () => {
    state.previews = previewToggle.checked;
    render();
  });
  search.addEventListener("input", updateFilters);
  [year, notice, kind, availability].forEach(control => control.addEventListener("change", updateFilters));
  previous.addEventListener("click", () => turnPage(-1));
  next.addEventListener("click", () => turnPage(1));

  function update(notices) {
    const data = JSON.stringify(notices);
    if (data === lastData) return;
    lastData = data;
    titles = announcedTitles(notices).map(item => ({...item,
      searchText: dropSearchText(`${item.title} ${item.year ?? ""}`),
    }));
    const years = [...new Set(titles.map(item => item.year).filter(Boolean))].sort((a, b) => Number(b) - Number(a));
    const dates = [...new Set(titles.flatMap(item => [...item.dates]))].sort().reverse();
    year.innerHTML = `<option value="all">All years</option>${years.map(value => `<option value="${h(value)}">${h(value)}</option>`).join("")}${titles.some(item => !item.year) ? '<option value="unknown">Year unlisted</option>' : ""}`;
    notice.innerHTML = `<option value="all">All drops</option>${dates.map(date => `<option value="${h(date)}">${h(dropDate(date))}</option>`).join("")}`;
    year.value = [...year.options].some(option => option.value === state.year) ? state.year : "all";
    notice.value = [...notice.options].some(option => option.value === state.notice) ? state.notice : "all";
    index.hidden = false;
    $(".shotdeck-drops-filters", index).hidden = titles.length === 0;
    previewOptions.hidden = !titles.some(item => item.preview);
    render();
  }

  return {update, stop: () => stopPreviews()};
}

function watchTuesdayDrops(section, ctx, signal, backgroundRefresh, indexState) {
  const status = $("#shotdeck-notices-status", section);
  const list = $("#shotdeck-notices-list", section);
  const titleIndex = mountDropTitleIndex(section, indexState, ctx);
  let timer, nextCheck = 0, checking = false, stopped = false;
  let articleMarkup = "";

  function schedule() {
    clearTimeout(timer);
    if (!section.isConnected) return stop();
    if (stopped || checking || document.hidden || !Number.isFinite(nextCheck)) return;
    const wait = nextCheck - Date.now();
    if (wait > 0) timer = setTimeout(schedule, wait);
    else void update();
  }

  async function update() {
    checking = true;
    let retry = backgroundRefresh ? 300 : null;
    try {
      const {status: state, notices, refresh_after} = await ctx.api("/api/shotdeck/tuesday-drops", {});
      if (stopped || !section.isConnected) return;
      const datedNotices = notices.filter(({date}) => /^\d{4}-\d{2}-\d{2}$/.test(date) &&
        Number.isFinite(Date.parse(`${date}T00:00:00Z`))).sort((a, b) => b.date.localeCompare(a.date));
      const articles = datedNotices.map(({date, title, url}) =>
        `<li><time datetime="${h(date)}">${h(dropDate(date))}</time>
          <a href="${h(url)}" target="_blank" rel="noopener noreferrer">${h(title)}</a></li>`
      ).join("");
      if (articles !== articleMarkup) list.innerHTML = articleMarkup = articles;
      titleIndex.update(datedNotices);
      status.textContent = state === "stale" ? "Showing the last saved notices."
        : state === "unavailable" ? "Recent notices are unavailable." : "";
      retry = refresh_after;
    } catch {
      if (!stopped) status.textContent = list.childElementCount
        ? "Showing the last saved notices." : "Recent notices are unavailable.";
    } finally {
      checking = false;
      nextCheck = retry === null ? Infinity : Date.now() + retry * 1000;
      schedule();
    }
  }

  function stop() {
    stopped = true;
    titleIndex.stop();
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", schedule);
    signal.removeEventListener("abort", stop);
  }

  document.addEventListener("visibilitychange", schedule);
  signal.addEventListener("abort", stop, {once: true});
  schedule();
  return stop;
}

function deckWatchDetails(watch) {
  if (!watch?.enabled) {
    return `<details><summary>Import deck ZIPs from your downloads folder</summary>
      <p>In the Director desktop window, choose <strong>Watch ZIP folder…</strong> and select the folder where your browser saves exports.</p>
      <p>Director recognizes ShotDeck ZIPs with a numeric prefix. If the ZIP starts with a deck title, choose <strong>Manage followed ZIPs…</strong> in the desktop window and select that file.</p>
    </details>`;
  }
  const followed = watch.followed || [];
  const checked = watch.last_checked
    ? "Last checked " + new Date(watch.last_checked * 1000).toLocaleString()
    : "Ready for the first check";
  const totals = [`${watch.processed} ${watch.processed === 1 ? "ZIP" : "ZIPs"} processed`];
  if (watch.queued) totals.push(`${watch.queued} queued`);
  if (watch.failed) totals.push(`${watch.failed} awaiting retry`);
  return `<div class="deck-watch" role="group" aria-label="Downloaded deck ZIPs">
    <strong>Downloaded deck ZIPs</strong>
    <p>Watching <code>${h(watch.folder_name)}</code> for ShotDeck ZIPs with a numeric prefix.</p>
    <p>${h(totals.join(" · "))} · ${h(checked)}</p>
    ${followed.length ? `<strong>Also following</strong>
      <ul aria-label="Followed ZIPs">${followed.map(name => `<li>${h(name)}</li>`).join("")}</ul>
      <p>New exports with these names or browser numbers like <code>(1)</code> are checked for new shots.</p>` : ""}
    <p>Use <strong>Manage followed ZIPs…</strong> in the desktop window to follow a ZIP by name or remove it. <strong>Stop watching</strong> turns off this folder and clears the list.</p>
    ${watch.last_error ? `<p class="error">${h(watch.last_error)}</p>` : ""}
  </div>`;
}

function followDeckWatch(container, initial, ctx, signal) {
  let markup = deckWatchDetails(initial);
  let timer, checking = false;
  async function refresh() {
    if (signal.aborted || checking || document.hidden || !container.isConnected) return;
    clearTimeout(timer);
    checking = true;
    try {
      const status = await ctx.api("/api/shotdeck/downloads");
      if (signal.aborted || !container.isConnected) return;
      const next = deckWatchDetails(status);
      if (markup !== next) {
        container.innerHTML = markup = next;
        void ctx.refreshArrivalCount();
      }
    } catch {
      // Keep the most recent successful status and retry on the next tick.
    } finally {
      checking = false;
      if (!signal.aborted && container.isConnected) timer = setTimeout(refresh, 15000);
    }
  }
  function stop() {
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", refresh);
    signal.removeEventListener("abort", stop);
  }
  timer = setTimeout(refresh, 15000);
  document.addEventListener("visibilitychange", refresh);
  signal.addEventListener("abort", stop, {once: true});
  return stop;
}

async function mountSources(el, ctx, signal, lastAction, view = {generation: 0}) {
  const generation = ++view.generation;
  const status = await ctx.api("/api/sources");
  if (signal.aborted || generation !== view.generation || !el.isConnected) return;
  const inbox = status.shotdeck_inbox;
  const folder = `<code>${h(inbox.folder)}</code>`;
  const inboxLocation = inbox.custom_folder
    ? `Watching ${folder} for ShotDeck exports.`
    : `Watching ${folder} in your Director data folder for ShotDeck exports.`;
  const clipCount = inbox.imported_clips ?? 0;
  const inboxRow = `<section class="source-row" aria-labelledby="inbox-source">
    <div>
      <h2 id="inbox-source">ShotDeck inbox</h2>
      <p>${inboxLocation} Use the Director desktop window to choose another folder.</p>
      <p>Save ShotDeck exports here. <a href="#arrivals">Review arrivals</a></p>
      <div class="inbox-filename-option">
        <label><input id="inbox-filename-imports" type="checkbox" aria-describedby="inbox-filename-help inbox-filename-scope" ${inbox.filename_imports === true ? "checked" : ""}> Import by filename</label>
        <p id="inbox-filename-help">Director reads the shot ID from original filenames like <code>Film_AB12CD34.jpg</code> and checks files already in this folder. An MP4 waits for its matching still. Director checks that the still appears in the clip before linking them.</p>
        <p id="inbox-filename-scope">When present during import, metadata files take priority. Originals stay in place. Choosing another folder turns this off.</p>
        <p id="inbox-filename-status" role="status"></p>
      </div>
      <details><summary>How to import an individual JPEG</summary>
        <p>For <code>scene.jpg</code>, save <code>scene.jpg.metadata.json</code> beside it. Include the file’s SHA-256 checksum as <code>original_sha256</code> and its ShotDeck link as <code>source_url</code>. Add <code>shot_size</code> for the caption.</p>
        <p>For automatic video pairing, keep both original filenames and omit the metadata file.</p>
      </details>
      <details><summary>How to pair a still and clip</summary>
        <p>Keep both original filenames, such as <code>Film_AB12CD34.jpg</code> and <code>Film_AB12CD34.mp4</code>. The title and eight-character ID must match. With Import by filename off, a still without metadata also waits for its clip.</p>
        <p>Pairing requires FFmpeg. For an MP4 without a matching JPEG filename, supply a <code>.mp4.metadata.json</code> file with its checksum and shot link. Deck ZIPs accept optional metadata.</p>
      </details>
      <p>${inbox.imported_decks} ${inbox.imported_decks === 1 ? "deck" : "decks"} processed${inbox.retrying ? ` · ${inbox.retrying} awaiting retry` : ""}</p>
      ${clipCount ? `<p>${clipCount} ${clipCount === 1 ? "clip" : "clips"} processed</p>` : ""}
      ${inbox.imported_jpegs ? `<p>${inbox.imported_jpegs} individual ${inbox.imported_jpegs === 1 ? "JPEG" : "JPEGs"} processed</p>` : ""}
      ${inbox.imported_pairs || clipCount ? '<p><a href="#library?collection=shotdeck&amp;motion=matched">View stills with matching clips</a></p>' : ""}
      ${inbox.last_error ? `<p>${h(inbox.last_error)}</p>` : ""}
      <p><a href="/api/shotdeck/feed" target="_blank" rel="noopener noreferrer">Open private ShotDeck feed</a></p>
      <div id="download-watch">${deckWatchDetails(status.deck_watch)}</div>
      <button id="process-inbox" type="button" aria-describedby="inbox-process-status">Process inbox</button>
      <p id="inbox-process-status" role="status"></p>
    </div>
  </section>`;
  const noticesRow = `<section class="source-row shotdeck-drops" aria-labelledby="shotdeck-notices">
    <div>
      <h2 id="shotdeck-notices">ShotDeck Tuesday Drops</h2>
      <p class="shotdeck-drops-intro">Title links open ShotDeck. Local shot links open frames in your Director library, matched by title and release year when available.</p>
      <p id="shotdeck-notices-status" role="status">Checking for recent notices…</p>
      <div class="shotdeck-drops-index" hidden>
        <div class="shotdeck-drops-filters" role="group" aria-label="Filter announced titles">
          <label>Search titles<span class="shotdeck-drops-search">${icon("search")}<input type="search" id="shotdeck-drops-search" placeholder="Title or release year"></span></label>
          <label>Release year<select id="shotdeck-drops-year"><option value="all">All years</option></select></label>
          <label>Drop date<select id="shotdeck-drops-notice"><option value="all">All drops</option></select></label>
          <label>Media type<select id="shotdeck-drops-kind"><option value="all">All media</option>${Object.entries(dropKinds).map(([value, {label}]) => `<option value="${value}">${label}</option>`).join("")}</select></label>
          <label>Director library<select id="shotdeck-drops-availability"><option value="all">All titles</option><option value="local">With local shots</option><option value="new">No local match</option></select></label>
        </div>
        <div class="shotdeck-drops-tools">
          <p id="shotdeck-drops-summary" role="status" tabindex="-1"></p>
          <div class="shotdeck-drops-preview-options" hidden>
            <label><input type="checkbox" id="shotdeck-drops-previews" aria-describedby="shotdeck-drops-preview-help"> Show article images</label>
            <p id="shotdeck-drops-preview-help">Loads public previews from ShotDeck. These stay separate from imported stills.</p>
            <p class="shotdeck-drops-preview-empty" hidden>This page has no article images.</p>
          </div>
        </div>
        <div class="shotdeck-drops-columns" aria-hidden="true"><span>Title</span><span>Release</span><span>Drop date</span><span>Director library</span></div>
        <ul id="shotdeck-drops-results" role="list" aria-label="Announced titles"></ul>
        <nav class="shotdeck-drops-pagination" aria-label="Tuesday Drops pages" hidden>
          <button id="shotdeck-drops-previous" type="button">Previous</button><span class="shotdeck-drops-page"></span><button id="shotdeck-drops-next" type="button">Next</button>
        </nav>
      </div>
      <details class="shotdeck-drops-articles"${view.dropArticlesOpen ? " open" : ""}><summary>Drop articles</summary>
        <ul id="shotdeck-notices-list" class="tuesday-drop-list" role="list"></ul>
      </details>
      <p><a href="${shotDeckNewReleases}" target="_blank" rel="noopener noreferrer">Browse the Tuesday Drops archive</a></p>
    </div>
  </section>`;
  const html = `<header class="page-head"><div><h1>Shot sources</h1><p class="subhead">New references arrive while Director is running.</p></div><button class="primary" id="sync">Refresh now</button></header><p role="status" id="sync-status">${status.scheduler_running ? "Automatic refresh is on." : "Background refresh is off for this session."}</p><div class="sources">${inboxRow}${noticesRow}${status.sources.map((s) => `<section class="source-row"><div><h2>${h(s.name)}</h2><p>${h(s.status)}${s.last_success ? " / " + h(new Date(s.last_success).toLocaleString()) : ""}</p>${s.last_error ? `<p>${h(s.last_error)}</p>` : ""}</div><label>Every <input type="number" min="1" max="720" aria-label="Refresh interval in hours" value="${h(s.interval_hours)}" data-interval="${h(s.id)}"> hours</label><label><input type="checkbox" data-feed="${h(s.id)}" ${s.enabled ? "checked" : ""}> Enabled</label></section>`).join("")}</div><form id="add-feed" class="stack"><h2>Add a shot feed</h2><label>Name<input name="name" required></label><label>Public HTTPS JSON feed<input name="url" type="url" required placeholder="https://…"></label><button>Add feed</button></form>`;
  view.stopNotices?.();
  view.stopWatch?.();
  el.innerHTML = html;
  view.stopWatch = followDeckWatch($("#download-watch", el), status.deck_watch, ctx, signal);
  view.dropIndex ??= {query: "", year: "all", notice: "all", kind: "all", availability: "all", page: 0, previews: false};
  view.stopNotices = watchTuesdayDrops($("#shotdeck-notices", el).closest("section"), ctx, signal, status.scheduler_running, view.dropIndex);
  $(".shotdeck-drops-articles", el).ontoggle = event => { view.dropArticlesOpen = event.currentTarget.open; };
  const remount = (refresh) => mountSources(el, ctx, signal, refresh, view);
  const sync = $("#sync", el);
  const processInbox = $("#process-inbox", el);
  const filenameImports = $("#inbox-filename-imports", el);
  const sourceControls = $$("#sync, #process-inbox, #inbox-filename-imports, [data-feed], [data-interval], #add-feed input, #add-feed button", el);
  const setControlsBusy = (busy) => sourceControls.forEach(control => {
    control.disabled = busy;
  });
  let filenameSettings = inbox;
  filenameImports.onchange = async () => {
    const feedback = $("#inbox-filename-status", el);
    const requested = filenameImports.checked;
    setControlsBusy(true);
    feedback.textContent = "Saving…";
    try {
      const { shotdeck_inbox } = await ctx.api("/api/shotdeck/inbox/options", {
        filename_imports: requested,
        folder_token: filenameSettings.folder_token,
      });
      if (signal.aborted || !filenameImports.isConnected) return;
      filenameSettings = shotdeck_inbox;
      filenameImports.checked = filenameSettings.filename_imports === true;
      feedback.textContent = filenameImports.checked
        ? "Filename import is on. Select Process inbox to start now."
        : "Filename import is off.";
    } catch (error) {
      if (signal.aborted || !filenameImports.isConnected) return;
      filenameImports.checked = filenameSettings.filename_imports === true;
      const message = error.status ? error.message : "Couldn’t save filename import. Try again.";
      feedback.textContent = message;
      await remount({ controlId: filenameImports.id, statusId: "#inbox-filename-status", message }).catch(() => {});
    } finally {
      setControlsBusy(false);
      if (filenameImports.isConnected && document.activeElement === document.body) filenameImports.focus();
    }
  };
  function refreshAction(button, endpoint, statusId, pending) {
    button.onclick = guard(async () => {
      const feedback = $(statusId, el);
      const previous = feedback.textContent;
      setControlsBusy(true);
      feedback.textContent = pending;
      try {
        const result = await ctx.api(endpoint, {});
        void ctx.refreshArrivalCount();
        if (button.isConnected) await remount({ controlId: button.id, statusId, result });
      } catch (error) {
        feedback.textContent = previous;
        throw error;
      } finally {
        setControlsBusy(false);
      }
    });
  }
  refreshAction(sync, "/api/sync", "#sync-status", "Checking sources…");
  refreshAction(processInbox, "/api/shotdeck/inbox/process", "#inbox-process-status", "Processing local exports…");
  if (lastAction?.message) {
    $(lastAction.statusId, el).textContent = lastAction.message;
  } else if (lastAction) {
    const { statusId, result } = lastAction;
    const { processed, imported, enriched, processed_clips: clips, processed_pairs: pairs, queued, retrying, waiting_for_still: waiting } = result.shotdeck_inbox ?? {};
    const updates = [];
    const singles = result.shotdeck_inbox?.processed_jpegs;
    if (singles) updates.push(`Processed ${singles} individual ${singles === 1 ? "JPEG" : "JPEGs"}.`);
    if (result.status === "already_running") updates.push("A source refresh is already running. Try again when it finishes.");
    if (processed) updates.push(`Processed ${processed} ${processed === 1 ? "deck" : "decks"}.`);
    if (imported) updates.push(`Added ${imported} ${imported === 1 ? "still" : "stills"}.`);
    if (enriched) updates.push(`Applied ${enriched} metadata ${enriched === 1 ? "update" : "updates"}.`);
    if (clips) updates.push(`Processed ${clips} ${clips === 1 ? "clip" : "clips"}.`);
    if (pairs) updates.push(`Verified ${pairs} ${pairs === 1 ? "motion pair" : "motion pairs"}.`);
    if (waiting) updates.push(`${waiting} ${waiting === 1 ? "clip is waiting for a matching still" : "clips are waiting for matching stills"}.`);
    if (queued) updates.push(`${queued} ${queued === 1 ? "export is" : "exports are"} ready. Select Process inbox to continue.`);
    if (retrying) updates.push(`${retrying} ${retrying === 1 ? "export is" : "exports are"} awaiting retry.`);
    const watched = result.deck_watch;
    if (watched?.enabled) {
      if (watched.imported) updates.push(`Added ${watched.imported} ${watched.imported === 1 ? "still" : "stills"} from downloaded ZIPs.`);
      else if (watched.attempted && !watched.failed) updates.push("Checked downloaded ZIPs. No new stills.");
      if (watched.failed || watched.last_error) updates.push("Check the downloaded deck ZIPs above.");
      if (watched.queued) updates.push("More downloaded ZIPs are ready. Select Process inbox to continue.");
    }
    if (statusId === "#inbox-process-status" && !updates.length)
      updates.push(inbox.last_error ? "Check the inbox error above." : "No new inbox exports.");
    if (updates.length) $(statusId, el).textContent = updates.join(" ");
  }
  if (lastAction) $("#" + lastAction.controlId, el).focus();
  $$("[data-feed],[data-interval]", el).forEach(
    (b) =>
      (b.onchange = guard(async () => {
        const src = status.sources.find(
          (s) => s.id === (b.dataset.feed || b.dataset.interval),
        );
        await ctx.api("/api/sources", {
          sources: [
            {
              ...src,
              enabled: b.dataset.feed ? b.checked : src.enabled,
              interval_hours: b.dataset.interval
                ? Number(b.value)
                : src.interval_hours,
            },
          ],
        });
        await remount();
      })),
  );
  $("#add-feed", el).onsubmit = guard(async (e) => {
    e.preventDefault();
    await ctx.api("/api/sources", {
      sources: [{ ...formValues(e.target), kind: "json", enabled: true }],
    });
    await remount();
  });
}

export { mountLibrary, importShot, mountSources, collectionForShot, originalsCollection, libraryFilterParams, readLibraryFilters, detail };
