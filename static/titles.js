import { $, $$, h, modal, closeModal } from "./ui.js";

async function mountTitles(el, ctx, collection, noun, isCurrent) {
  const {titles} = await ctx.api("/api/titles?" + new URLSearchParams({collection}));
  if (!isCurrent()) return;
  el.innerHTML = `<header class="page-head"><h1>Titles</h1><span class="count" role="status"></span></header>
    <div class="row title-tools">
      <label>Find a title<input type="search" id="title-search" placeholder="Title, genre or filmmaker"></label>
      <label>Sort titles<select id="title-sort"><option value="recent">Recently added</option>
        <option value="alphabetical">A to Z</option><option value="year">Release year</option>
        <option value="shots">Most shots</option></select></label>
    </div><div class="title-grid"></div>`;
  const grid = $(".title-grid", el);
  const field = $("#title-search", el);
  const sort = $("#title-sort", el);
  const alpha = (a, b) => a.title.localeCompare(b.title, undefined, {sensitivity: "base"});

  function openShots(title) {
    ctx.state.filters = {film: title};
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
    $("[data-browse-title]", body).onclick = () => openShots(item.title);
  }
  function render() {
    const query = field.value.trim().toLocaleLowerCase();
    const visible = titles.filter(item => [item.title, item.year, ...item.directors, ...item.cinematographers, ...item.genres]
      .some(value => value.toLocaleLowerCase().includes(query)));
    if (sort.value === "alphabetical") visible.sort(alpha);
    if (sort.value === "year") visible.sort((a, b) => b.year.localeCompare(a.year, undefined, {numeric: true}) || alpha(a, b));
    if (sort.value === "shots") visible.sort((a, b) => b.count - a.count || alpha(a, b));
    $(".count", el).textContent = `${visible.length} ${noun}${visible.length === 1 ? "" : "s"}`;
    grid.innerHTML = visible.map((item, index) => `<article class="title-entry">
      <button class="film-tile" data-title-index="${index}"><img src="${h(item.cover)}" alt="" loading="lazy">
        <strong>${h(item.title)}</strong><span>${item.count} ${item.count === 1 ? "shot" : "shots"}</span>
      </button>
      ${item.year || item.directors.length || item.cinematographers.length || item.genres.length
        ? `<button type="button" class="bare title-detail" data-title-detail="${index}" aria-label="Details for ${h(item.title)}">Details</button>` : ""}
    </article>`).join("") || '<p class="muted">No matching titles.</p>';
    for (const button of $$("[data-title-index]", grid))
      button.onclick = () => openShots(visible[Number(button.dataset.titleIndex)].title);
    for (const button of $$("[data-title-detail]", grid))
      button.onclick = () => showDetails(visible[Number(button.dataset.titleDetail)]);
  }
  field.oninput = render;
  sort.onchange = render;
  render();
}

export { mountTitles };
