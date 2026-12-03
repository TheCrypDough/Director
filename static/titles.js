import { $, $$, h, modal, closeModal } from "./ui.js";

const titleViews = new Map();
const textOrder = new Intl.Collator(undefined, {sensitivity: "base"});
const yearOrder = new Intl.Collator(undefined, {numeric: true});
// The server accepts 80 query fields. Reserve slots for media type, collection, pagination, search and sort.
const selectionLimit = 74;
const fold = value => value.toLocaleLowerCase();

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

function withGenres(item) {
  // Imported shots may store several comma-separated genres in one catalog field.
  return {...item, genres: uniqueFacetValues(item.genres.flatMap(value => value.split(",").map(genre => genre.trim())))};
}

async function mountTitles(el, ctx, collection, noun, isCurrent) {
  if (!$("#title-browse-styles")) {
    const stylesheet = document.createElement("link");
    stylesheet.id = "title-browse-styles";
    stylesheet.rel = "stylesheet";
    stylesheet.href = new URL("./titles-browse.css", import.meta.url).href;
    document.head.append(stylesheet);
  }
  const {titles: rows} = await ctx.api("/api/titles?" + new URLSearchParams({collection}));
  if (!isCurrent()) return;
  const titles = rows.map(withGenres);
  const mediaTypes = uniqueFacetValues(titles.flatMap(item => Object.keys(item.by_media_type))).sort(textOrder.compare);

  if (!titleViews.has(collection)) {
    titleViews.set(collection, {query: "", mediaType: "", genre: "", year: "", sort: "recent", layout: "grid", selections: new Map()});
  }
  const view = titleViews.get(collection);
  const alpha = (a, b) => textOrder.compare(a.title, b.title);

  el.classList.add("title-browser");
  el.innerHTML = `<header class="page-head"><h1>Titles</h1><span class="count" role="status"></span></header>
    <div class="row title-tools">
      <label class="title-search">Find a title<input type="search" id="title-search" placeholder="Title, genre or filmmaker"></label>
      <label ${mediaTypes.length ? "" : "hidden"}>Media type<select id="title-media-type"><option value="">All media types</option>${mediaTypes.map(type =>
        `<option>${h(type)}</option>`).join("")}</select></label>
      <label>Genre<select id="title-genre"></select></label>
      <label>Release year<select id="title-year"></select></label>
      <label>Sort titles<select id="title-sort"><option value="recent">Recently added</option>
        <option value="alphabetical">A to Z</option><option value="year">Release year</option>
        <option value="shots">Most shots</option></select></label>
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
  const mediaType = $("#title-media-type", el);
  const genre = $("#title-genre", el);
  const year = $("#title-year", el);
  const sort = $("#title-sort", el);
  const count = $(".count", el);
  const layouts = $$("[data-title-layout]", el);
  const selectionStatus = $("[data-title-selected]", el);
  const browseSelected = $("[data-browse-selected]", el);
  const clearSelection = $("[data-clear-title-selection]", el);
  let atSelectionLimit = false;
  let scopedTitles;
  let selectedTitles;

  field.value = view.query;
  mediaType.value = mediaTypes.includes(view.mediaType) ? view.mediaType : "";
  sort.value = view.sort;

  function applyMediaScope() {
    view.mediaType = mediaType.value;
    scopedTitles = view.mediaType
      ? titles.filter(item => Object.hasOwn(item.by_media_type, view.mediaType))
        .map(item => withGenres({...item, ...item.by_media_type[view.mediaType]}))
      : titles;
    if (!view.selections.has(view.mediaType)) view.selections.set(view.mediaType, new Set());
    selectedTitles = view.selections.get(view.mediaType);
    const available = new Set(scopedTitles.map(item => item.title));
    for (const title of selectedTitles) {
      if (!available.has(title)) selectedTitles.delete(title);
    }

    const genres = scopedTitles.flatMap(item => item.genres);
    const years = scopedTitles.map(item => item.year).filter(Boolean);
    genre.innerHTML = facetOptions(genres, "genres", textOrder.compare);
    year.innerHTML = facetOptions(years, "years", (a, b) => yearOrder.compare(b, a));
    genre.closest("label").hidden = !genres.length;
    year.closest("label").hidden = !years.length;
    genre.value = view.genre;
    year.value = view.year;
    if (!genre.value) genre.selectedIndex = 0;
    if (!year.value) year.selectedIndex = 0;
    renderSelection();
    render();
  }

  function openShots(films) {
    ctx.state.libraryCollection = collection;
    ctx.state.filters = view.mediaType ? {film: films, media_type: view.mediaType} : {film: films};
    closeModal();
    ctx.go("library");
  }
  function showDetails(item) {
    const types = view.mediaType || Object.keys(item.by_media_type).sort(textOrder.compare).join(", ");
    const specs = [["Media type", types], ["Release year", item.year], ["Director", item.directors.join(", ")],
      ["Cinematographer", item.cinematographers.join(", ")], ["Genre", item.genres.join(", ")]];
    const body = modal(item.title, `<div class="stack">
      <img class="detail-image" src="${h(item.cover)}" alt="">
      <dl class="specs">${specs.filter(([, value]) => value)
        .map(([label, value]) => `<div><dt>${h(label)}</dt><dd>${h(value)}</dd></div>`).join("")}</dl>
      <button type="button" class="primary" data-browse-title>Browse ${item.count} ${item.count === 1 ? "shot" : "shots"}</button></div>`, true);
    $("[data-browse-title]", body).onclick = () => openShots([item.title]);
  }

  function renderSelection() {
    const selected = selectedTitles.size;
    const limitReached = selected >= selectionLimit;
    selectionStatus.textContent = limitReached ? `${selected} selected. Remove one to select another.`
      : selected ? `${selected} selected` : "";
    clearSelection.hidden = !selected;
    browseSelected.disabled = !selected;
    if (atSelectionLimit !== limitReached) {
      atSelectionLimit = limitReached;
      for (const checkbox of $$("[data-title-select]", grid)) checkbox.disabled = atSelectionLimit && !checkbox.checked;
    }
  }

  function renderLayout() {
    grid.dataset.titleView = view.layout;
    for (const button of layouts) button.setAttribute("aria-pressed", String(button.dataset.titleLayout === view.layout));
  }

  function render() {
    view.query = field.value;
    view.genre = genre.value;
    view.year = year.value;
    view.sort = sort.value;
    const query = fold(view.query.trim());
    const visible = scopedTitles.filter(item => {
      if (view.genre && !item.genres.some(value => fold(value) === view.genre)) return false;
      if (view.year && fold(item.year) !== view.year) return false;
      return !query || [item.title, item.year, ...item.directors, ...item.cinematographers, ...item.genres]
        .some(value => fold(value).includes(query));
    });
    if (view.sort === "alphabetical") visible.sort(alpha);
    if (view.sort === "year") visible.sort((a, b) => yearOrder.compare(b.year, a.year) || alpha(a, b));
    if (view.sort === "shots") visible.sort((a, b) => b.count - a.count || alpha(a, b));
    if (view.sort === "recent") visible.sort((a, b) => b.recent_order - a.recent_order);
    count.textContent = `${visible.length} ${noun}${visible.length === 1 ? "" : "s"}`;
    grid.innerHTML = visible.map((item, index) => `<article class="title-entry">
      <button type="button" class="film-tile" data-title-index="${index}"><img src="${h(item.cover)}" alt="" loading="lazy">
        <strong>${h(item.title)}</strong><span>${item.count} ${item.count === 1 ? "shot" : "shots"}</span>
      </button>
      <div class="row title-entry-actions">
        <label><input type="checkbox" data-title-select="${index}" aria-label="Select ${h(item.title)}" ${selectedTitles.has(item.title) ? "checked" : ""}>Select</label>
        <button type="button" class="bare title-detail" data-title-detail="${index}" aria-label="Details for ${h(item.title)}">Details</button>
      </div>
    </article>`).join("") || `<p class="muted title-empty">${titles.length ? "No titles match your search and filters." : "No titles in this collection."}</p>`;
    for (const button of $$("[data-title-index]", grid))
      button.onclick = () => openShots([visible[Number(button.dataset.titleIndex)].title]);
    for (const button of $$("[data-title-detail]", grid))
      button.onclick = () => showDetails(visible[Number(button.dataset.titleDetail)]);
    for (const checkbox of $$("[data-title-select]", grid)) {
      checkbox.disabled = atSelectionLimit && !checkbox.checked;
      checkbox.onchange = () => {
        const title = visible[Number(checkbox.dataset.titleSelect)].title;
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
  browseSelected.onclick = () => openShots([...selectedTitles]);
  clearSelection.onclick = () => {
    selectedTitles.clear();
    for (const checkbox of $$("[data-title-select]", grid)) checkbox.checked = false;
    field.focus();
    renderSelection();
  };
  field.oninput = render;
  mediaType.onchange = applyMediaScope;
  genre.onchange = render;
  year.onchange = render;
  sort.onchange = render;
  renderLayout();
  applyMediaScope();
}

export { mountTitles };
