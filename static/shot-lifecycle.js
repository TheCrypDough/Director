import {$, $$, h, guard, toast} from "./ui.js";

const states = {archived: "Archive", trashed: "Trash"};

function shotOrganization(label) {
  return `<details class="shot-organization">
    <summary>${h(label)}</summary>
    <div class="row"><button type="button" data-shot-move="archive">Archive</button>
    <button type="button" data-shot-move="trash">Move to Trash</button></div>
  </details>`;
}

function bindShotOrganization(organize, api, getIds, onMoved) {
  const buttons = $$("[data-shot-move]", organize);
  for (const button of buttons) button.onclick = guard(async () => {
    const ids = getIds();
    if (!ids.length) return toast("Select a shot first");
    if (ids.length > 100) return toast("Organize up to 100 selected shots at once");
    const action = button.dataset.shotMove;
    for (const control of buttons) control.disabled = true;
    try {
      await api("/api/shot-lifecycle", {action, ids});
      organize.open = false;
      const count = `${ids.length} ${ids.length === 1 ? "shot" : "shots"}`;
      toast(`${action === "archive" ? `Archived ${count}` : `Moved ${count} to Trash`}. Restore from Archive & Trash.`);
      await onMoved(ids);
    } finally {
      for (const control of buttons) control.disabled = false;
    }
  });
}

async function mountShotRecovery(el, ctx, inspect) {
  const revision = ctx.state.version;
  const view = ctx.state.shotRecovery ??= {state: "archived", page: 1};
  const origin = ctx.state.shotRecoveryOrigin;
  const favorites = origin?.split("?")[0] === "#favorites";
  let loadRevision = 0;
  const isCurrent = () => el.isConnected && ctx.state.version === revision;
  el.innerHTML = `<header class="page-head"><h1 tabindex="-1">Shot archive and trash</h1>
    <button type="button" data-recovery-library>${favorites ? "Back to Favorites" : "Back to shot library"}</button></header>
    <div class="row shot-recovery-tools"><div class="reference-scopes" role="group" aria-label="Shot status">
      ${Object.entries(states).map(([key, label]) => `<button type="button" data-recovery-state="${key}" aria-pressed="${view.state === key}">${label}</button>`).join("")}
    </div><p class="muted" role="status" data-recovery-status></p></div>
    <div data-recovery-results></div>`;
  const buttons = $$("[data-recovery-state]", el);
  const results = $("[data-recovery-results]", el);
  const status = $("[data-recovery-status]", el);
  const heading = $("h1", el);
  if (!$("#dialog").open) heading.focus();
  $("[data-recovery-library]", el).onclick = () => {
    if (origin) location.hash = origin;
    else ctx.go("library");
  };
  for (const button of buttons) button.onclick = () => {
    if (button.dataset.recoveryState === view.state) return;
    view.state = button.dataset.recoveryState;
    view.page = 1;
    for (const control of buttons) control.setAttribute("aria-pressed", String(control === button));
    load();
  };

  async function load(focus = "") {
    const ticket = ++loadRevision;
    const {state, page} = view;
    results.setAttribute("aria-busy", "true");
    results.replaceChildren();
    status.textContent = `Loading ${states[state].toLowerCase()}…`;
    try {
      const data = await ctx.api("/api/shot-lifecycle?" + new URLSearchParams({state, page}));
      if (!isCurrent() || ticket !== loadRevision) return;
      if (!data.shots.length && page > 1) {
        view.page = Math.max(data.pages, 1);
        return load(focus);
      }
      for (const button of buttons) {
        const key = button.dataset.recoveryState;
        button.textContent = `${states[key]} (${data.counts[key]})`;
      }
      status.textContent = `${data.total} ${state} ${data.total === 1 ? "shot" : "shots"} across all collections`;
      if (!data.shots.length) {
        results.innerHTML = `<div class="empty"><h2>${state === "archived" ? "No archived shots" : "No shots in Trash"}</h2>
          <p>Use Organize shot on a library reference to move it here.</p></div>`;
      } else {
        results.innerHTML = `<div class="shot-grid" data-layout="contact">${data.shots.map((shot, index) => `<article class="recovery-shot">
          <button type="button" class="film-tile" data-recovery-inspect="${index}" aria-label="Inspect ${h(shot.title)}">
            ${shot.thumbnail_url ? `<img src="${h(shot.thumbnail_url)}" alt="" loading="lazy">` : ""}
            ${shot.shot_size ? `<span class="recovery-framing">${h(shot.shot_size)}</span>` : ""}
            <strong>${h(shot.subject_title || shot.title)}</strong>
          </button><button type="button" class="quiet" data-recovery-restore="${index}" aria-label="Restore ${h(shot.title)}">Restore</button>
          </article>`).join("")}</div>
          ${data.pages > 1 ? `<div class="pagination"><button type="button" data-recovery-page="-1" ${page <= 1 ? "disabled" : ""}>Previous</button>
            <span>Page ${page} of ${data.pages}</span><button type="button" data-recovery-page="1" ${page >= data.pages ? "disabled" : ""}>Next</button></div>` : ""}`;
      }
      for (const button of $$("[data-recovery-inspect]", results)) button.onclick = () => inspect(data.shots[Number(button.dataset.recoveryInspect)], ctx);
      for (const button of $$("[data-recovery-restore]", results)) button.onclick = guard(async () => {
        const shot = data.shots[Number(button.dataset.recoveryRestore)];
        button.disabled = true;
        try {
          await ctx.api("/api/shot-lifecycle", {action: "restore", ids: [shot.id]});
          toast("Shot restored to the library");
          if (isCurrent()) await load(ticket === loadRevision ? "restore" : "");
        } finally {
          button.disabled = false;
        }
      });
      for (const button of $$("[data-recovery-page]", results)) button.onclick = () => {
        view.page += Number(button.dataset.recoveryPage);
        load("page");
      };
      if (focus === "restore") ($("[data-recovery-restore]", results) || buttons.find(button => button.dataset.recoveryState === state))?.focus();
      if (focus === "page") heading.focus();
    } catch (error) {
      if (!isCurrent() || ticket !== loadRevision) return;
      status.textContent = error.message;
      results.innerHTML = '<button type="button">Try again</button>';
      $("button", results).onclick = () => load("page");
    } finally {
      if (isCurrent() && ticket === loadRevision) results.setAttribute("aria-busy", "false");
    }
  }
  await load();
}

export {bindShotOrganization, mountShotRecovery, shotOrganization};
