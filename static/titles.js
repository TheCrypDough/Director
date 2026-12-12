import { $, $$, h, modal, closeModal } from "./ui.js";
import { dragShot } from "./canvas-dock.js";

const titleViews = new Map();
const textOrder = new Intl.Collator(undefined, {sensitivity: "base"});
const yearOrder = new Intl.Collator(undefined, {numeric: true});
// Reserve eight of 82 query fields for media type, collection, page, page size, search, motion, sort and seed.
const selectionLimit = 74;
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

function mountReleaseDetails(panel, api, scope, {preferred, cover, browse, isCurrent}) {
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
      ${alternateCover ? `<img class="title-release-cover" src="${h(edition.cover)}" alt="" draggable="false">` : ""}
      ${edition.synopsis ? `<section><h3>Synopsis</h3><p class="title-synopsis">${h(edition.synopsis)}</p></section>` : ""}
      ${links ? `<section><h3>Watch and source links</h3><ul class="title-links">${links}</ul></section>` : ""}
      <div class="row">
        ${editions.length > 1 && edition.year ? '<button type="button" data-browse-release>Browse this release</button>' : ""}
        <button type="button" data-edit-release>${edition.synopsis || links ? "Edit release details" : "Add synopsis or links"}</button>
      </div>`;
    dragTitleCover($(".title-release-cover", panel));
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
        editions[selected] = saved;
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
      const match = editions.findIndex(edition => (!preferred.year || fold(edition.year) === preferred.year)
        && (!preferred.mediaType || edition.media_type === preferred.mediaType));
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

  function openShots(films, edition) {
    ctx.state.libraryCollection = collection;
    ctx.state.filters = {film: films};
    const media = edition?.media_type || view.mediaType;
    if (media) ctx.state.filters.media_type = media;
    if (edition?.year) ctx.state.filters.year = edition.year;
    closeModal();
    ctx.go("library");
  }
  function showDetails(item) {
    const types = view.mediaType || Object.keys(item.by_media_type).sort(textOrder.compare).join(", ");
    const specs = [["Media type", types], ["Release year", item.year], ["Director", item.directors.join(", ")],
      ["Cinematographer", item.cinematographers.join(", ")], ["Genre", item.genres.join(", ")]];
    const body = modal(item.title, `<div class="stack">
      <div class="title-overview">
        <img class="detail-image" src="${h(item.cover)}" alt="" draggable="false">
        <div class="title-overview-info">
          <dl class="specs">${specs.filter(([, value]) => value)
            .map(([label, value]) => `<div><dt>${h(label)}</dt><dd>${h(value)}</dd></div>`).join("")}</dl>
          <button type="button" class="primary" data-browse-title>Browse ${item.count} ${item.count === 1 ? "shot" : "shots"}</button>
        </div>
      </div>
      <section class="title-release-details" aria-label="Release details"></section></div>`, true);
    dragTitleCover($(".detail-image", body));
    $("[data-browse-title]", body).onclick = () => openShots([item.title]);
    mountReleaseDetails($(".title-release-details", body), ctx.api, {collection, film: item.title}, {
      preferred: view, cover: item.cover, isCurrent, browse: edition => openShots([item.title], edition),
    });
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
      <button type="button" class="film-tile" data-title-index="${index}"><img src="${h(item.cover)}" alt="" loading="lazy" draggable="false">
        <strong>${h(item.title)}</strong><span>${item.count} ${item.count === 1 ? "shot" : "shots"}</span>
      </button>
      <div class="row title-entry-actions">
        <label><input type="checkbox" data-title-select="${index}" aria-label="Select ${h(item.title)}" ${selectedTitles.has(item.title) ? "checked" : ""}>Select</label>
        <button type="button" class="bare title-detail" data-title-detail="${index}" aria-label="Details for ${h(item.title)}">Details</button>
      </div>
    </article>`).join("") || `<p class="muted title-empty">${titles.length ? "No titles match your search and filters." : "No titles in this collection."}</p>`;
    for (const button of $$("[data-title-index]", grid)) {
      dragTitleCover($("img", button));
      button.onclick = () => openShots([visible[Number(button.dataset.titleIndex)].title]);
    }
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
