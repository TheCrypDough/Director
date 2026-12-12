import { $, $$, h, icon } from "./ui.js";
import { dragShot } from "./canvas-dock.js";
import { detail, originalsCollection } from "./library.js";

const studies = [
  {title: "Frames within frames", field: "composition", values: ["Frame within a frame", "Frame within frame", "Foreground frame"]},
  {title: "Working with practicals", field: "lighting", values: ["Practical light", "Hard practical", "Tungsten practical", "Warm practical, negative fill"]},
  {title: "Negative space", field: "composition", values: ["Negative space"]},
  {title: "The extreme wide", field: "shot_size", values: ["Extreme wide shot"]},
  {title: "Backlight", field: "lighting", values: ["Backlight", "Hard practical, backlight", "Golden-hour backlight"]},
  {title: "Over the shoulder", field: "composition", values: ["Over the shoulder"]},
];
const roles = {
  all: {label: "All people"},
  directors: {label: "Directors", credit: "Director"},
  cinematographers: {label: "Cinematographers", credit: "Cinematographer"},
  performers: {label: "Performers", credit: "Performer"},
};
const collectionLabels = {
  [originalsCollection]: "Director originals",
  shotdeck: "ShotDeck",
  all: "All references",
};
const countLabel = (count, noun) => `${count.toLocaleString()} ${noun}${count === 1 ? "" : "s"}`;
const searchable = name => name.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase();

function browse(ctx, filters) {
  ctx.state.filters = filters;
  ctx.state.librarySearchMode = "metadata";
  ctx.go("library");
}

function card({shot, name, metadata = [], kind, lead = false, index}) {
  const framing = shot.shot_size || "Framing unlisted";
  const value = kind === "shot" ? shot.id : name;
  return `<button class="discover-card discover-${kind}" type="button" data-discover-${kind}="${h(value)}"
      ${kind === "shot" || kind === "study" ? `data-study="${index}"` : ""}
      ${kind === "shot" ? `aria-label="${h(name)} ${h(framing)}"` : ""}>
    <span class="discover-frame"><img src="${h(lead ? shot.image_url || shot.thumbnail_url : shot.thumbnail_url || shot.image_url)}"
      alt="" ${lead ? 'fetchpriority="high"' : 'loading="lazy"'} decoding="async" draggable="false"></span>
    <span class="discover-caption">
      <strong class="discover-card-name">${h(name)}</strong>
      <span class="discover-framing">${h(framing)}</span>
      ${metadata.length ? `<span class="discover-card-meta">${metadata.map(value => `<span>${h(value)}</span>`).join("")}</span>` : ""}
    </span>
  </button>`;
}

function appendCards(grid, items, kind, action) {
  const first = grid.children.length;
  grid.insertAdjacentHTML("beforeend", items.map((item, index) => card({...item, kind, index: first + index})).join(""));
  items.forEach((item, index) => {
    const button = grid.children[first + index];
    dragShot(button, item.shot.id);
    button.onclick = () => action(item, first + index);
  });
  return grid.children[first];
}

function mountTitles(shelf, titles, ctx) {
  const featured = $("[data-title-feature]", shelf);
  const moreGrid = $("[data-title-more]", shelf);
  const more = $('[data-discover-more="titles"]', shelf);
  const status = $("[data-title-status]", shelf);
  const titlesToShow = titles.map(({film, year, media_type, count, shot, filters}, index) => ({
    name: film, metadata: [year || "Year unlisted", media_type, countLabel(count, "shot")].filter(Boolean),
    shot, filters, lead: index === 0,
  }));
  const open = item => browse(ctx, item.filters);
  let shown = Math.min(titles.length, 3);
  const initial = titlesToShow.slice(0, shown);
  if (initial.length) appendCards(featured, initial, "title", open);
  const update = () => {
    more.hidden = shown >= titles.length;
    status.textContent = titles.length
      ? shown < titles.length ? `Showing ${shown} of ${countLabel(titles.length, "title")}` : countLabel(titles.length, "title")
      : "No titles in this collection.";
  };
  more.onclick = () => {
    const next = titlesToShow.slice(shown, shown + 6);
    const first = appendCards(moreGrid, next, "title", open);
    shown += next.length;
    update();
    first?.focus();
  };
  update();
}

function mountPeople(shelf, data, ctx) {
  const people = Object.entries(roles).filter(([key]) => key !== "all").flatMap(([key, role]) =>
    data[key].map(person => ({
      ...person, role: key, searchName: searchable(person.name),
      metadata: [role.credit, countLabel(person.titles, "title"), countLabel(person.count, "shot")],
    })));
  const nameOrder = new Intl.Collator(undefined, {sensitivity: "base"});
  people.sort((a, b) => b.count - a.count || nameOrder.compare(a.name, b.name));
  const search = $("#discover-people-search", shelf);
  const grid = $("[data-people-grid]", shelf);
  const more = $('[data-discover-more="people"]', shelf);
  const status = $("[data-people-status]", shelf);
  const emptyHelp = $("[data-people-help]", shelf);
  const roleButtons = $$("[data-discover-role]", shelf);
  let activeRole = "all";
  let matches = [];
  let shown = 0;

  function loadMore() {
    const next = matches.slice(shown, shown + 6);
    const first = appendCards(grid, next, "person", person => browse(ctx, person.filters));
    shown += next.length;
    more.hidden = shown >= matches.length;
    const hasQuery = Boolean(search.value.trim());
    emptyHelp.hidden = Boolean(matches.length) || hasQuery || !["all", "performers"].includes(activeRole);
    if (matches.length) {
      const credits = countLabel(matches.length, "credit");
      status.textContent = more.hidden ? credits : `Showing ${shown} of ${credits}`;
    } else if (hasQuery) {
      status.textContent = "No credits match this search.";
    } else {
      const who = activeRole === "all" ? "people" : roles[activeRole].label.toLocaleLowerCase();
      status.textContent = `No ${who} credited in this collection.`;
    }
    return first;
  }

  function render() {
    const q = searchable(search.value.trim());
    matches = people.filter(person => (activeRole === "all" || person.role === activeRole) && person.searchName.includes(q));
    shown = 0;
    grid.replaceChildren();
    loadMore();
  }

  search.addEventListener("input", render);
  more.onclick = () => loadMore()?.focus();
  for (const button of roleButtons) {
    button.onclick = () => {
      activeRole = button.dataset.discoverRole;
      for (const role of roleButtons) role.setAttribute("aria-pressed", role === button);
      render();
    };
  }
  $("[data-people-tools]", shelf).hidden = false;
  render();
}

async function loadSections(sections, getData, render, error) {
  const status = sections.map(section => $("[data-discover-loading]", section));
  async function load() {
    sections.forEach(section => section.setAttribute("aria-busy", "true"));
    status.forEach(node => {
      node.textContent = "Loading…";
      node.hidden = false;
    });
    try {
      const data = await getData();
      if (!sections.every(section => section.isConnected)) return;
      status.forEach(node => { node.hidden = true; });
      render(data);
    } catch {
      if (!sections.every(section => section.isConnected)) return;
      status.forEach(node => {
        node.innerHTML = `<span>${h(error)}</span> <button type="button">Try again</button>`;
        node.hidden = false;
        $("button", node).onclick = load;
      });
    } finally {
      sections.forEach(section => section.removeAttribute("aria-busy"));
    }
  }
  await load();
}

async function mountDiscover(el, ctx) {
  const collection = ctx.state.libraryCollection;
  el.classList.add("discover-page");
  el.innerHTML = `<header class="page-head discover-head">
      <h1>Discover</h1>
      <div class="discover-head-tools"><span>${h(collectionLabels[collection])}</span>
        <button type="button" data-jump-people aria-controls="discover-people">Find people ${icon("search")}</button>
      </div>
    </header>
    <section class="discover-shelf" data-discover-titles aria-labelledby="discover-titles">
      <h2 id="discover-titles">Titles</h2>
      <div class="discover-status" data-discover-loading role="status"></div>
      <div class="discover-plates" data-title-feature></div>
      <div class="discover-grid" data-title-more></div>
      <div class="discover-shelf-foot"><p data-title-status role="status"></p>
        <button type="button" data-discover-more="titles" hidden>Show more titles</button></div>
    </section>
    <section class="discover-shelf" data-discover-people aria-labelledby="discover-people">
      <h2 id="discover-people" tabindex="-1">People</h2>
      <div class="discover-status" data-discover-loading role="status"></div>
      <div class="discover-people-tools" data-people-tools hidden>
        <div class="discover-roles" role="group" aria-label="Credit role">
          ${Object.entries(roles).map(([key, role]) => `<button type="button" data-discover-role="${key}" aria-pressed="${key === "all"}">${role.label}</button>`).join("")}
        </div>
        <label class="discover-search" for="discover-people-search">
          ${icon("search")}<input id="discover-people-search" aria-label="Search people" placeholder="Search people" type="search">
        </label>
      </div>
      <div class="discover-grid" data-people-grid></div>
      <div class="discover-shelf-foot"><p data-people-status role="status"></p>
        <button type="button" data-discover-more="people" hidden>Show more people</button></div>
      <p class="discover-status" data-people-help hidden>To add performer credits, inspect a shot and enter names under <strong>Performers</strong> in <strong>Edit shot metadata</strong>.</p>
    </section>
    <section class="discover-shelf" aria-labelledby="discover-recent">
      <h2 id="discover-recent">Recently added</h2>
      <div class="discover-status" data-discover-loading role="status"></div>
      <div class="discover-grid" data-recent></div>
    </section>
    <section class="discover-shelf" aria-labelledby="discover-studies">
      <h2 id="discover-studies">Cinematography studies</h2>
      <div class="discover-status" data-discover-loading role="status"></div>
      <div class="discover-grid" data-studies></div>
    </section>`;
  const titles = $("[data-discover-titles]", el);
  const people = $("[data-discover-people]", el);
  const recent = $("[data-recent]", el);
  const studyGrid = $("[data-studies]", el);
  const shotPath = params => "/api/shots?" + new URLSearchParams({collection, ...params});
  $("[data-jump-people]", el).onclick = () => {
    const target = $("[data-people-tools]", people).hidden ? $("#discover-people", people) : $("#discover-people-search", people);
    target.focus();
  };

  await Promise.all([
    loadSections([titles, people], () => ctx.api("/api/discover?" + new URLSearchParams({collection})), data => {
      mountTitles(titles, data.titles, ctx);
      mountPeople(people, data, ctx);
    }, "Couldn’t load discoveries from this collection."),
    loadSections([recent.closest("section")], () => ctx.api(shotPath({sort: "newest", page_size: 6})), ({shots}) => {
      if (!shots.length) {
        recent.innerHTML = '<p class="discover-status">This collection has no recently added references.</p>';
        return;
      }
      const cards = shots.map(shot => ({shot, name: shot.subject_title ?? shot.title, metadata: shot.film ? [shot.film] : []}));
      appendCards(recent, cards, "shot", ({shot}, index) => detail(shot, ctx, shots, index));
    }, "Couldn’t load recently added shots."),
    loadSections([studyGrid.closest("section")], () => Promise.all(studies.map(({field, values}) => {
      const params = new URLSearchParams({collection, page_size: 1});
      for (const value of values) params.append(field, value);
      return ctx.api("/api/shots?" + params);
    })), matches => {
      const starters = studies.flatMap(({title, field, values}, index) => {
        const {shots, total} = matches[index];
        return shots.length ? [{shot: shots[0], name: title, filters: {[field]: values}, metadata: [countLabel(total, "reference")]}] : [];
      });
      studyGrid.closest("section").hidden = !starters.length;
      appendCards(studyGrid, starters, "study", item => browse(ctx, item.filters));
    }, "Couldn’t load cinematography studies."),
  ]);
}

export { mountDiscover };
