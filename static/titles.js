import { $, $$, h, modal, closeModal } from "./ui.js";

const titleViews = new Map();
const textOrder = new Intl.Collator(undefined, {sensitivity: "base"});
const yearOrder = new Intl.Collator(undefined, {numeric: true});
// The server accepts 80 query fields. Reserve slots for collection, pagination, search and sort.
const selectionLimit = 75;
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
  // Imported shots may store several comma-separated genres in one catalog field.
  const titles = rows.map(item => ({
    ...item,
    genres: uniqueFacetValues(item.genres.flatMap(value => value.split(",").map(genre => genre.trim()))),
  }));

  if (!titleViews.has(collection)) {
    titleViews.set(collection, {query: "", genre: "", year: "", sort: "recent", layout: "grid", selected: new Set()});
  }
  const view = titleViews.get(collection);
  const available = new Set(titles.map(item => item.title));
  for (const title of view.selected) {
    if (!available.has(title)) view.selected.delete(title);
  }
  const genres = titles.flatMap(item => item.genres);
  const years = titles.map(item => item.year).filter(Boolean);
  const alpha = (a, b) => textOrder.compare(a.title, b.title);

  el.classList.add("title-browser");
  el.innerHTML = `<header class="page-head"><h1>Titles</h1><span class="count" role="status"></span></header>
    <div class="row title-tools">
      <label class="title-search">Find a title<input type="search" id="title-search" placeholder="Title, genre or filmmaker"></label>
      <label ${genres.length ? "" : "hidden"}>Genre<select id="title-genre">${facetOptions(genres, "genres", textOrder.compare)}</select></label>
      <label ${years.length ? "" : "hidden"}>Release year<select id="title-year">${facetOptions(years, "years", (a, b) => yearOrder.compare(b, a))}</select></label>
      <label>Sort titles<select id="title-sort"><option value="recent">Recently added</option>
        <option value="alphabetical">A to Z</option><option value="year">Release year</option>
        <option value="shots">Most shots</option></select></label>
    </div>
    <div class="row title-results-tools">
      <div class="reference-scopes" role="group" aria-label="Title layout">
        <button type="button" data-title-layout="grid">Grid</button>
        <button type="button" data-title-layout="list">List</button>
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
  const genre = $("#title-genre", el);
  const year = $("#title-year", el);
  const sort = $("#title-sort", el);
  const count = $(".count", el);
  const layouts = $$("[data-title-layout]", el);
  const selectionStatus = $("[data-title-selected]", el);
  const browseSelected = $("[data-browse-selected]", el);
  const clearSelection = $("[data-clear-title-selection]", el);
  let atSelectionLimit = false;

  field.value = view.query;
  genre.value = view.genre;
  year.value = view.year;
  sort.value = view.sort;
  if (!genre.value) genre.selectedIndex = 0;
  if (!year.value) year.selectedIndex = 0;

  function openShots(films) {
    ctx.state.filters = {film: films};
    closeModal();
    ctx.go("library");
  }
  function showDetails(item) {
    const specs = [["Release year", item.year], ["Director", item.directors.join(", ")],
      ["Cinematographer", item.cinematographers.join(", ")], ["Genre", item.genres.join(", ")]];
    const body = modal(item.title, `<div class="stack">
      <img class="detail-image" src="${h(item.cover)}" alt="">
      <dl class="specs">${specs.filter(([, value]) => value)
        .map(([label, value]) => `<div><dt>${h(label)}</dt><dd>${h(value)}</dd></div>`).join("")}</dl>
      <button type="button" class="primary" data-browse-title>Browse ${item.count} ${item.count === 1 ? "shot" : "shots"}</button></div>`, true);
    $("[data-browse-title]", body).onclick = () => openShots([item.title]);
  }

  function renderSelection() {
    const selected = view.selected.size;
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
    const visible = titles.filter(item => {
      if (view.genre && !item.genres.some(value => fold(value) === view.genre)) return false;
      if (view.year && fold(item.year) !== view.year) return false;
      return !query || [item.title, item.year, ...item.directors, ...item.cinematographers, ...item.genres]
        .some(value => fold(value).includes(query));
    });
    if (view.sort === "alphabetical") visible.sort(alpha);
    if (view.sort === "year") visible.sort((a, b) => yearOrder.compare(b.year, a.year) || alpha(a, b));
    if (view.sort === "shots") visible.sort((a, b) => b.count - a.count || alpha(a, b));
    count.textContent = `${visible.length} ${noun}${visible.length === 1 ? "" : "s"}`;
    grid.innerHTML = visible.map((item, index) => `<article class="title-entry">
      <button type="button" class="film-tile" data-title-index="${index}"><img src="${h(item.cover)}" alt="" loading="lazy">
        <strong>${h(item.title)}</strong><span>${item.count} ${item.count === 1 ? "shot" : "shots"}</span>
      </button>
      <div class="row title-entry-actions">
        <label><input type="checkbox" data-title-select="${index}" aria-label="Select ${h(item.title)}" ${view.selected.has(item.title) ? "checked" : ""}>Select</label>
        ${item.year || item.directors.length || item.cinematographers.length || item.genres.length
          ? `<button type="button" class="bare title-detail" data-title-detail="${index}" aria-label="Details for ${h(item.title)}">Details</button>` : ""}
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
        if (checkbox.checked) view.selected.add(title);
        else view.selected.delete(title);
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
  browseSelected.onclick = () => openShots([...view.selected]);
  clearSelection.onclick = () => {
    view.selected.clear();
    for (const checkbox of $$("[data-title-select]", grid)) checkbox.checked = false;
    field.focus();
    renderSelection();
  };
  field.oninput = render;
  genre.onchange = render;
  year.onchange = render;
  sort.onchange = render;
  renderLayout();
  renderSelection();
  render();
}

export { mountTitles };
