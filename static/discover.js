import { $, $$, h } from "./ui.js";
import { detail, originalsCollection } from "./library.js";

const studies = [
  {title: "Frames within frames", field: "composition", values: ["Frame within a frame", "Frame within frame", "Foreground frame"]},
  {title: "Working with practicals", field: "lighting", values: ["Practical light", "Hard practical", "Tungsten practical", "Warm practical, negative fill"]},
  {title: "Negative space", field: "composition", values: ["Negative space"]},
  {title: "The extreme wide", field: "shot_size", values: ["Extreme wide shot"]},
  {title: "Backlight", field: "lighting", values: ["Backlight", "Hard practical, backlight", "Golden-hour backlight"]},
  {title: "Over the shoulder", field: "composition", values: ["Over the shoulder"]},
];

function thumbnail(shot, title, subtitle, index) {
  return `<button type="button" class="study-card" data-study="${index}" draggable="true">
    <img src="${h(shot.image_url)}" alt="" loading="lazy">
    <span><strong>${h(title)}</strong><small>${h(subtitle)}</small></span></button>`;
}

async function mountDiscover(el, ctx) {
  const collection = ctx.state.libraryCollection;
  const originals = collection === originalsCollection;
  el.innerHTML = `<header class="page-head"><h1>Discover</h1></header>
    <section class="discovery-shelf" aria-labelledby="discover-recent">
      <h2 id="discover-recent">Recently added</h2><div class="study-grid" data-recent></div>
    </section>
    <section class="discovery-shelf" aria-labelledby="discover-studies" hidden>
      <h2 id="discover-studies">Cinematography studies</h2><div class="study-grid" data-studies></div>
    </section>`;
  const [latest, ...matches] = await Promise.all([
    ctx.api("/api/shots?" + new URLSearchParams({collection, sort: "newest", page_size: 6})),
    ...studies.map(({field, values}) => {
      const p = new URLSearchParams({collection, page_size: 1});
      for (const value of values) p.append(field, value);
      return ctx.api("/api/shots?" + p);
    }),
  ]);
  if (!el.isConnected) return;
  const recent = $("[data-recent]", el);
  const shelf = $("[data-studies]", el);
  const starters = studies.map((study, index) => ({study, match: matches[index]})).filter(({match}) => match.total);
  recent.innerHTML = latest.shots.map((shot, index) => thumbnail(shot, shot.subject_title ?? shot.title,
    shot.shot_size || (originals ? "Director originals" : shot.film || "Reference"), index)).join("")
    || '<p class="muted">This collection has no recently added references.</p>';
  shelf.innerHTML = starters.map(({study, match}, index) => thumbnail(match.shots[0], study.title,
    `${match.total} ${match.total === 1 ? "reference" : "references"}`, index)).join("");
  shelf.closest("section").hidden = !starters.length;
  function connect(parent, action) {
    for (const button of $$("[data-study]", parent)) {
      const index = Number(button.dataset.study);
      const shot = parent === recent ? latest.shots[index] : starters[index].match.shots[0];
      button.ondragstart = event => {
        event.dataTransfer.setData("application/x-director-shot", shot.id);
        event.dataTransfer.effectAllowed = "copy";
      };
      button.onclick = () => action(shot, index);
    }
  }
  connect(recent, (shot, index) => detail(shot, ctx, latest.shots, index));
  connect(shelf, (_shot, index) => {
    const {field, values} = starters[index].study;
    ctx.state.filters = {[field]: values};
    ctx.go("library");
  });
}

export { mountDiscover };
