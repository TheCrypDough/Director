import { $, $$, h, modal, closeModal } from "./ui.js";
import { dragShot } from "./canvas-dock.js";
import { mountReleaseFrames } from "./release-frames.js";

const titleViews = new Map();
const textOrder = new Intl.Collator(undefined, {sensitivity: "base"});
const yearOrder = new Intl.Collator(undefined, {numeric: true});
const selectionLimit = 74;
const collectionPrefix = /^collection: /i;
const titleFacets = {
  media_type: {id: "media-type", label: "Media type", all: "media types"},
  year: {id: "year", label: "Release year", all: "years"},
  camera: {id: "camera", label: "Camera", all: "cameras"},
  lens: {id: "lens", label: "Lens", all: "lenses"},
  lens_size: {id: "lens-size", label: "Lens size", all: "lens sizes"},
  optical_format: {id: "optical-format", label: "Optical format", all: "optical formats"},
  film_format: {id: "film-format", label: "Film format", all: "film formats"},
  aspect_ratio: {id: "aspect-ratio", label: "Aspect ratio", all: "aspect ratios"},
  time_period: {id: "time-period", label: "Time period", all: "time periods"},
  tag: {id: "collections", label: "Collections", all: "collections"},
};
const technicalFacets = [
  "camera", "lens", "lens_size", "optical_format", "film_format", "aspect_ratio", "time_period", "tag",
];
const fold = value => value.toLocaleLowerCase();
const coverShotId = cover => /^\/media\/(shot-[0-9a-f]{20})$/.exec(cover)?.[1];

function dragTitleCover(image) {
  const shotId = coverShotId(image?.getAttribute("src"));
  if (shotId) dragShot(image, shotId);
}

function uniqueFacetValues(values) {
  const options = new Map();
  for (const value of values) {
    if (value && !options.has(fold(value))) options.set(fold(value), value);
  }
  return [...options.values()];
}

function facetOptions(values, label, order) {
  return `<option value="">All ${label}</option>${uniqueFacetValues(values).sort(order)
    .map(value => `<option value="${h(fold(value))}">${h(value)}</option>`).join("")}`;
}

function facetControl(key) {
  const {id, label, all} = titleFacets[key];
  return `<label>${label}<select id="title-${id}" disabled><option value="">All ${all}</option></select></label>`;
}

function coverCaption(size) {
  return size ? `<figcaption class="title-cover-size">${h(size)}</figcaption>` : "";
}

function withGenres(item) {
  // Imported shots may store several comma-separated genres in one catalog field.
  return {...item, genres: uniqueFacetValues(item.genres.flatMap(value => value.split(",").map(genre => genre.trim())))};
}

function releaseLabel(edition) {
  return `${edition.year || "Year unlisted"} (${edition.media_type})`;
}

function savedLinks(links) {
  return links.map(({label, url}) => {
    try {
      const address = new URL(url);
      if (address.protocol !== "https:" || address.username || address.password) return "";
      return `<li><a href="${h(address.href)}" target="_blank" rel="noopener noreferrer">${h(label)}</a><span>${h(address.hostname)}</span></li>`;
    } catch {
      return "";
    }
  }).join("");
}

function mountReleaseDetails(panel, ctx, scope, {preferred, cover, browse, isCurrent}) {
  const {api} = ctx;
  let editions;
  let selected = 0;
  const active = () => isCurrent() && panel.isConnected && panel.closest("dialog")?.open;
  const detailsPath = "/api/title-details?" + new URLSearchParams(scope);

  function renderReadingState(focusEdit = false) {
    const edition = editions[selected];
    const links = savedLinks(edition.links);
    const alternateCover = edition.cover !== cover && coverShotId(edition.cover);
    panel.innerHTML = `${editions.length > 1 ? `<label class="title-release-choice">Release<select data-release-choice>
      ${editions.map((record, index) => `<option value="${index}"${index === selected ? " selected" : ""}>${h(releaseLabel(record))}</option>`).join("")}
      </select></label>` : ""}
      ${alternateCover ? `<figure class="title-cover"><img class="title-release-cover" src="${h(edition.cover)}" alt="" draggable="false">${coverCaption(edition.cover_size)}</figure>` : ""}
      ${edition.synopsis ? `<section><h3>Synopsis</h3><p class="title-synopsis">${h(edition.synopsis)}</p></section>` : ""}
      ${links ? `<section><h3>Watch and source links</h3><ul class="title-links">${links}</ul></section>` : ""}
      <div class="row">
        ${editions.length > 1 && edition.year ? '<button type="button" data-browse-release>Browse this release</button>' : ""}
        <button type="button" data-edit-release>${edition.synopsis || links ? "Edit release details" : "Add synopsis or links"}</button>
      </div>`;
    dragTitleCover($(".title-release-cover", panel));
    const frames = document.createElement("section");
    panel.append(frames);
    mountReleaseFrames(frames, ctx, {...scope, year: edition.year, media_type: edition.media_type});
    const choice = $("[data-release-choice]", panel);
    if (choice) choice.onchange = () => {
      selected = Number(choice.value);
      renderReadingState();
      $("[data-release-choice]", panel).focus();
    };
    const edit = $("[data-edit-release]", panel);
    edit.onclick = () => editRelease(edition);
    const browseRelease = $("[data-browse-release]", panel);
    if (browseRelease) browseRelease.onclick = () => browse(edition);
    if (focusEdit) edit.focus();
  }

  function editRelease(edition) {
    panel.innerHTML = `<form class="title-release-form" aria-label="Edit release for ${h(releaseLabel(edition))}">
      <h3>${h(releaseLabel(edition))}</h3>
      <label>Synopsis<textarea name="synopsis" rows="4" maxlength="2000"></textarea></label>
      <div class="title-link-editor" data-link-editor></div>
      <div><button type="button" data-add-release-link>Add link</button></div>
      <p class="title-release-status" role="status"></p>
      <section class="title-saved-version" data-saved-version hidden></section>
      <div class="row"><button class="primary" type="submit">Save changes</button><button type="button" data-compare-release hidden>Compare saved version</button><button type="button" data-cancel-release>Cancel</button></div>
      </form>`;
    const form = $("form", panel);
    const synopsis = form.elements.synopsis;
    const editor = $("[data-link-editor]", form);
    const add = $("[data-add-release-link]", form);
    const status = $("[role=status]", form);
    const save = $("[type=submit]", form);
    const compare = $("[data-compare-release]", form);
    const savedVersion = $("[data-saved-version]", form);
    let revision = edition.revision;
    synopsis.value = edition.synopsis;

    function addLink({label = "", url = ""} = {}, focus = false) {
      const row = document.createElement("div");
      row.className = "title-link-row";
      row.innerHTML = `<label>Link name<input name="link-label" maxlength="100" required></label>
        <label>HTTPS address<input type="url" name="link-url" maxlength="2048" required></label>
        <button type="button">Remove link</button>`;
      const labelField = $("[name=link-label]", row);
      labelField.value = label;
      $("[name=link-url]", row).value = url;
      $("button", row).onclick = () => {
        const following = row.nextElementSibling;
        row.remove();
        add.hidden = false;
        (following?.querySelector("input") || add).focus();
      };
      editor.append(row);
      add.hidden = editor.childElementCount >= 6;
      if (focus) labelField.focus();
    }

    for (const link of edition.links) addLink(link);
    add.onclick = () => addLink({}, true);
    $("[data-cancel-release]", form).onclick = () => renderReadingState(true);
    compare.onclick = async () => {
      compare.disabled = true;
      status.textContent = "Loading the saved version…";
      try {
        const {editions: latest} = await api(detailsPath);
        if (!active()) return;
        const current = latest.find(item => item.year === edition.year && item.media_type === edition.media_type);
        if (!current) throw Error("This release is no longer in this collection.");
        revision = current.revision;
        editions[selected] = current;
        const links = savedLinks(current.links);
        savedVersion.innerHTML = `<h3>Saved version</h3><p class="title-synopsis">${h(current.synopsis || "No synopsis saved.")}</p>
          ${links ? `<ul class="title-links">${links}</ul>` : ""}`;
        savedVersion.hidden = false;
        compare.hidden = true;
        save.disabled = false;
        save.textContent = "Replace saved details";
        status.textContent = "Your draft is still in the form.";
        save.focus();
      } catch (error) {
        if (!active()) return;
        status.textContent = error.message;
        compare.disabled = false;
        compare.focus();
      }
    };
    form.onsubmit = async event => {
      event.preventDefault();
      if (!active() || save.disabled) return;
      const fields = new FormData(form);
      const urls = fields.getAll("link-url");
      const links = fields.getAll("link-label").map((label, index) => ({label, url: urls[index]}));
      const controls = $$("input, textarea, button", form);
      for (const control of controls) control.disabled = true;
      status.textContent = "Saving…";
      try {
        const saved = await api("/api/title-details", {...scope, year: edition.year, media_type: edition.media_type,
          revision, synopsis: fields.get("synopsis"), links});
        if (!active()) return;
        editions[selected] = {...edition, synopsis: saved.synopsis, links: saved.links, revision: saved.revision};
        renderReadingState(true);
      } catch (error) {
        if (!active()) return;
        status.textContent = error.message;
        for (const control of controls) control.disabled = false;
        if (error.status === 409) {
          save.disabled = true;
          compare.hidden = false;
          savedVersion.hidden = true;
          compare.focus();
        } else {
          save.focus();
        }
      }
    };
    synopsis.focus();
  }

  async function load() {
    panel.innerHTML = `<p class="muted title-release-status" role="status">Loading release details…</p>`;
    try {
      const response = await api(detailsPath);
      if (!active()) return;
      editions = response.editions;
      if (!editions.length) {
        panel.replaceChildren();
        return;
      }
      const match = editions.findIndex(edition => (!preferred.year || fold(edition.year) === fold(preferred.year))
        && (!preferred.media_type || edition.media_type === preferred.media_type));
      selected = Math.max(0, match);
      renderReadingState();
    } catch (error) {
      if (!active()) return;
      panel.innerHTML = `<p class="title-release-status" role="status">${h(error.message)}</p><button type="button">Retry release details</button>`;
      $("button", panel).onclick = load;
    }
  }
  load();
}

async function mountTitles(el, ctx, collection, noun, isCurrent) {
  if (!$("#title-browse-styles")) {
    const stylesheet = document.createElement("link");
    stylesheet.id = "title-browse-styles";
    stylesheet.rel = "stylesheet";
    stylesheet.href = new URL("./titles-browse.css", import.meta.url).href;
    document.head.append(stylesheet);
  }
  if (!titleViews.has(collection)) {
    titleViews.set(collection, {query: "", scope: {}, genre: "", sort: "recent", layout: "grid", selections: new Map()});
  }
  const view = titleViews.get(collection);
  const alpha = (a, b) => textOrder.compare(a.title, b.title);

  el.classList.add("title-browser");
  el.innerHTML = `<header class="page-head"><h1>Titles</h1><span class="count" role="status"></span></header>
    <div class="title-tools">
      <div class="row title-filter-row">
        <label class="title-search">Find a title<input type="search" id="title-search" placeholder="Title, genre or filmmaker"></label>
        ${facetControl("media_type")}
        <label>Genre<select id="title-genre" disabled><option value="">All genres</option></select></label>
        ${facetControl("year")}
        <label>Sort titles<select id="title-sort"><option value="recent">Recently added</option>
          <option value="alphabetical">A to Z</option><option value="year">Release year</option>
          <option value="shots">Most shots</option></select></label>
      </div>
      <div class="row title-filter-row">
        ${technicalFacets.map(facetControl).join("")}
        <button type="button" class="quiet" data-reset-title-filters disabled>Reset filters</button>
      </div>
    </div>
    <div class="row title-results-tools">
      <div class="reference-scopes" role="group" aria-label="Title layout">
        <button type="button" data-title-layout="grid">Grid</button>
        <button type="button" data-title-layout="list">List</button>
        <button type="button" data-title-layout="text">Text</button>
      </div>
      <div class="row title-selection">
        <span class="muted" data-title-selected role="status"></span>
        <button type="button" class="bare" data-clear-title-selection hidden>Clear selection</button>
        <button type="button" class="primary" data-browse-selected disabled>Browse selected</button>
      </div>
    </div>
    <div class="title-grid" id="title-results"></div>`;
  const grid = $(".title-grid", el);
  const field = $("#title-search", el);
  const facetControls = Object.fromEntries(Object.entries(titleFacets).map(([key, {id}]) => [key, $(`#title-${id}`, el)]));
  const genre = $("#title-genre", el);
  const sort = $("#title-sort", el);
  const count = $(".count", el);
  const resetFilters = $("[data-reset-title-filters]", el);
  const layouts = $$("[data-title-layout]", el);
  const selectionStatus = $("[data-title-selected]", el);
  const browseSelected = $("[data-browse-selected]", el);
  const clearSelection = $("[data-clear-title-selection]", el);
  let request = 0;
  let atSelectionLimit = false;
  let scopedTitles;
  let availableTitles = new Map();

  field.value = view.query;
  sort.value = view.sort;

  function selection() {
    const mediaType = view.scope.media_type || "";
    if (!view.selections.has(mediaType)) view.selections.set(mediaType, new Set());
    return view.selections.get(mediaType);
  }

  function selectedNames() {
    return [...selection()].filter(key => availableTitles.has(key)).map(key => availableTitles.get(key));
  }

  function populateFacets(facets) {
    for (const [key, control] of Object.entries(facetControls)) {
      const current = view.scope[key] || "";
      const values = (facets[key] || []).filter(value => key !== "tag" ||
        (collectionPrefix.test(value) && value.replace(collectionPrefix, "").trim()));
      if (current && !values.includes(current)) values.push(current);
      values.sort(key === "year" ? (a, b) => yearOrder.compare(b, a) : textOrder.compare);
      control.innerHTML = `<option value="">All ${titleFacets[key].all}</option>${values.map(value =>
        `<option value="${h(value)}">${h(key === "tag" ? value.replace(collectionPrefix, "") : value)}</option>`).join("")}`;
      control.value = current;
      control.disabled = !values.length;
    }

    const genres = scopedTitles.flatMap(item => item.genres);
    if (view.genre && !genres.some(value => fold(value) === view.genre)) {
      genres.push(genre.selectedOptions[0]?.value ? genre.selectedOptions[0].textContent : view.genre);
    }
    genre.innerHTML = facetOptions(genres, "genres", textOrder.compare);
    genre.value = view.genre;
    genre.disabled = !genres.length;
  }

  async function refreshScope() {
    const revision = ++request;
    scopedTitles = null;
    availableTitles = new Map();
    count.textContent = "Loading titles…";
    grid.setAttribute("aria-busy", "true");
    grid.replaceChildren();
    renderSelection();
    render();
    try {
      const {titles: rows, facets} = await ctx.api("/api/titles?" + new URLSearchParams({collection, facets: "1", ...view.scope}));
      if (revision !== request || !isCurrent()) return;
      scopedTitles = rows.map(withGenres);
      availableTitles = new Map(scopedTitles.map(item => [fold(item.title), item.title]));
      populateFacets(facets);
      renderSelection();
      render();
    } catch (error) {
      if (revision !== request || !isCurrent()) return;
      count.textContent = "Titles unavailable";
      grid.innerHTML = `<div class="title-empty"><p role="alert">${h(error.message)}</p><button type="button">Try again</button></div>`;
      $("button", grid).onclick = refreshScope;
    } finally {
      if (revision === request && isCurrent()) grid.removeAttribute("aria-busy");
    }
  }

  function openShots(films, edition) {
    ctx.state.libraryCollection = collection;
    ctx.state.filters = {film: films, ...view.scope};
    if (edition) {
      ctx.state.filters.media_type = edition.media_type;
      ctx.state.filters.year = edition.year;
    }
    closeModal();
    ctx.go("library");
  }
  function showDetails(item) {
    const types = view.scope.media_type || Object.keys(item.by_media_type).sort(textOrder.compare).join(", ");
    const specs = [["Media type", types], ["Release year", item.year], ["Director", item.directors.join(", ")],
      ["Cinematographer", item.cinematographers.join(", ")], ["Genre", item.genres.join(", ")]];
    const body = modal(item.title, `<div class="stack">
      <div class="title-overview">
        <figure class="title-cover"><img class="detail-image" src="${h(item.cover)}" alt="" draggable="false">${coverCaption(item.cover_size)}</figure>
        <div class="title-overview-info">
          <dl class="specs">${specs.filter(([, value]) => value)
            .map(([label, value]) => `<div><dt>${h(label)}</dt><dd>${h(value)}</dd></div>`).join("")}</dl>
          <button type="button" class="primary" data-browse-title>Browse ${item.count} ${item.count === 1 ? "shot" : "shots"}</button>
        </div>
      </div>
      <section class="title-release-details" aria-label="Release details"></section></div>`, true);
    dragTitleCover($(".detail-image", body));
    $("[data-browse-title]", body).onclick = () => openShots([item.title]);
    const technicalScope = Object.fromEntries(technicalFacets.filter(key => view.scope[key]).map(key => [key, view.scope[key]]));
    mountReleaseDetails($(".title-release-details", body), ctx, {collection, film: item.title, ...technicalScope}, {
      preferred: view.scope, cover: item.cover, isCurrent, browse: edition => openShots([item.title], edition),
    });
  }

  function renderSelection() {
    const stored = selection().size;
    const selected = selectedNames().length;
    const limitReached = stored >= selectionLimit;
    let status = selected ? `${selected} selected` : "";
    if (limitReached) status = selected === stored ? `${status}. Remove one to select another.`
      : `${selected} selected here. Clear selection to select more.`;
    selectionStatus.textContent = status;
    clearSelection.hidden = !stored;
    browseSelected.disabled = !selected;
    if (atSelectionLimit !== limitReached) {
      atSelectionLimit = limitReached;
      for (const checkbox of $$("[data-title-select]", grid)) checkbox.disabled = limitReached && !checkbox.checked;
    }
  }

  function renderLayout() {
    grid.dataset.titleView = view.layout;
    for (const button of layouts) button.setAttribute("aria-pressed", String(button.dataset.titleLayout === view.layout));
  }

  function render() {
    const hasFilters = view.query || view.genre || Object.keys(view.scope).length;
    resetFilters.disabled = !hasFilters;
    if (!scopedTitles) return;
    const query = fold(view.query.trim());
    const visible = scopedTitles.filter(item => {
      if (view.genre && !item.genres.some(value => fold(value) === view.genre)) return false;
      return !query || [item.title, item.year, ...item.directors, ...item.cinematographers, ...item.genres]
        .some(value => fold(value).includes(query));
    });
    if (view.sort === "alphabetical") visible.sort(alpha);
    if (view.sort === "year") visible.sort((a, b) => yearOrder.compare(b.year, a.year) || alpha(a, b));
    if (view.sort === "shots") visible.sort((a, b) => b.count - a.count || alpha(a, b));
    if (view.sort === "recent") visible.sort((a, b) => b.recent_order - a.recent_order);
    count.textContent = `${visible.length} ${noun}${visible.length === 1 ? "" : "s"}`;
    const selectedTitles = selection();
    grid.innerHTML = visible.map((item, index) => `<article class="title-entry">
      <button type="button" class="film-tile" data-title-index="${index}"${item.cover_size ? ` aria-describedby="title-cover-size-${index}"` : ""}>
        <span class="title-tile-cover"><img src="${h(item.cover)}" alt="" loading="lazy" draggable="false">${item.cover_size ?
          `<span class="title-cover-size" id="title-cover-size-${index}" aria-hidden="true">${h(item.cover_size)}</span>` : ""}</span>
        <strong>${h(item.title)}</strong><span class="title-shot-count">${item.count} ${item.count === 1 ? "shot" : "shots"}</span>
      </button>
      <div class="row title-entry-actions">
        <label><input type="checkbox" data-title-select="${index}" aria-label="Select ${h(item.title)}" ${selectedTitles.has(fold(item.title)) ? "checked" : ""}>Select</label>
        <button type="button" class="bare title-detail" data-title-detail="${index}" aria-label="Details for ${h(item.title)}">Details</button>
      </div>
    </article>`).join("") || `<p class="muted title-empty">${hasFilters ? "No titles match your search and filters." : "No titles in this collection."}</p>`;
    for (const button of $$("[data-title-index]", grid)) {
      dragTitleCover($("img", button));
      button.onclick = () => openShots([visible[Number(button.dataset.titleIndex)].title]);
    }
    for (const button of $$("[data-title-detail]", grid))
      button.onclick = () => showDetails(visible[Number(button.dataset.titleDetail)]);
    for (const checkbox of $$("[data-title-select]", grid)) {
      checkbox.disabled = atSelectionLimit && !checkbox.checked;
      checkbox.onchange = () => {
        const title = fold(visible[Number(checkbox.dataset.titleSelect)].title);
        if (checkbox.checked) selectedTitles.add(title);
        else selectedTitles.delete(title);
        renderSelection();
      };
    }
  }

  for (const button of layouts) {
    button.onclick = () => {
      view.layout = button.dataset.titleLayout;
      renderLayout();
    };
  }
  browseSelected.onclick = () => openShots(selectedNames());
  clearSelection.onclick = () => {
    selection().clear();
    for (const checkbox of $$("[data-title-select]", grid)) checkbox.checked = false;
    field.focus();
    renderSelection();
  };
  field.oninput = () => {
    view.query = field.value;
    render();
  };
  genre.onchange = () => {
    view.genre = genre.value;
    render();
  };
  sort.onchange = () => {
    view.sort = sort.value;
    render();
  };
  for (const [key, control] of Object.entries(facetControls)) {
    control.onchange = () => {
      if (control.value) view.scope[key] = control.value;
      else delete view.scope[key];
      refreshScope();
    };
  }
  resetFilters.onclick = () => {
    const scoped = Object.keys(view.scope).length;
    view.scope = {};
    view.query = field.value = "";
    view.genre = genre.value = "";
    for (const control of Object.values(facetControls)) control.value = "";
    field.focus();
    if (scoped) refreshScope();
    else render();
  };
  await refreshScope();
  if (isCurrent()) renderLayout();
}

export { mountTitles };
