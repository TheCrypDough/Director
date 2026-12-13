import { $, $$, closeModal, formValues, guard, h, icon, modal, toast } from "./ui.js";

const projectDrag = "application/x-director-project";
const projectViews = { active: "Active", archived: "Archive", trashed: "Trash" };
const renderedProjectSidebars = new WeakMap();

function projectTree(state) {
  const children = new Map();
  const projects = new Map();
  for (const item of state.folders) projects.set(item.id, { ...item, kind: "folder" });
  for (const item of state.boards) projects.set(item.id, { ...item, kind: "project" });
  for (const item of projects.values()) {
    const parent = projects.has(item.parent_id) ? item.parent_id : null;
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(item);
  }
  return { children, projects };
}

function projectLocations(state, exclude) {
  const { children } = projectTree(state);
  const locations = [];
  function visit(parent, path) {
    for (const item of children.get(parent) || []) {
      if (item.id === exclude || item.lifecycle) continue;
      const title = item.title || "Untitled film";
      locations.push({ id: item.id, kind: item.kind, title, path });
      visit(item.id, [...path, title]);
    }
  }
  visit(null, []);
  return locations;
}

function projectOptions(state, { selected = null, exclude = null } = {}) {
  return '<option value="">Top level</option>' + projectLocations(state, exclude).map(({ id, title, path }) =>
    `<option value="${h(id)}" ${id === selected ? "selected" : ""}>${h([...path, title].join(" › "))}</option>`
  ).join("");
}

async function refreshProjects(ctx) {
  const previous = ctx.state.board?.id;
  await ctx.updateBoards();
  if (previous !== ctx.state.board?.id && ["canvas", "film"].includes(ctx.state.page)) await ctx.route();
  else await ctx.sidebars();
}

async function changeProjectLifecycle(ctx, board, status) {
  await ctx.api(`/api/studio/boards/${board.id}/lifecycle`, { status, expected_revision: board.revision });
  await refreshProjects(ctx);
  if (status === "active" && !ctx.state.activeBoardIds.has(board.id)) {
    toast(`${board.title} restored inside its inactive parent project`);
  } else if (status === "active") toast(`${board.title} restored`);
  else toast(`${board.title} moved to ${projectViews[status]}`);
}

function folderSettings(ctx, folder = null) {
  const box = modal(folder ? "Folder settings" : "New folder", `<form class="stack">
    <label>Folder name<input name="title" required maxlength="200" value="${h(folder?.title)}"></label>
    <label><span id="project-location-label">Location</span><select name="parent_id" aria-labelledby="project-location-label">${projectOptions(ctx.state, { selected: folder?.parent_id, exclude: folder?.id })}</select></label>
    <div class="row spread"><button class="primary">${folder ? "Save folder" : "Create folder"}</button>${folder && ![...ctx.state.folders, ...ctx.state.boards].some(item => item.parent_id === folder.id) ? '<button type="button" class="quiet" data-remove>Remove empty folder</button>' : ""}</div>
  </form>`);
  const path = "/api/studio/folders" + (folder ? "/" + folder.id : "");
  $("form", box).onsubmit = guard(async event => {
    event.preventDefault();
    const data = formValues(event.currentTarget);
    data.parent_id ||= null;
    await ctx.api(path, data, folder ? "PUT" : "POST");
    await refreshProjects(ctx);
    closeModal();
  });
  const remove = $("[data-remove]", box);
  if (remove) remove.onclick = guard(async () => {
    await ctx.api(path, {}, "DELETE");
    await refreshProjects(ctx);
    closeModal();
    toast("Empty folder removed");
  });
}

function replaceProjectSidebar(el, markup, view) {
  const rendered = renderedProjectSidebars.get(el);
  if (rendered?.markup === markup && rendered.header === el.firstElementChild) return false;
  const focused = document.activeElement;
  const hadFocus = el.contains(focused);
  let focusSelector;
  if (hadFocus) {
    const key = ["data-project", "data-project-options", "data-restore-project", "data-project-view", "data-new-folder"]
      .find(attribute => focused.hasAttribute(attribute));
    if (key) focusSelector = `[${key}="${CSS.escape(focused.getAttribute(key))}"]`;
    else if (focused.id === "new-project") focusSelector = "#new-project";
    else if (focused.classList.contains("shut")) focusSelector = ".shut";
  }
  const scrollTop = el.scrollTop;
  el.innerHTML = markup;
  renderedProjectSidebars.set(el, { markup, header: el.firstElementChild });
  el.scrollTop = scrollTop;
  if (hadFocus) {
    const next = (focusSelector && $(focusSelector, el)) || $(`[data-project-view="${view}"]`, el);
    next?.focus({ preventScroll: true });
  }
  return true;
}

function mountProjectSidebar(el, ctx, newProject) {
  const { children, projects } = projectTree(ctx.state);
  const view = ctx.state.projectView;
  function rows(parent) {
    return (children.get(parent) || []).map(item => {
      if (item.lifecycle) return "";
      const nested = rows(item.id);
      const active = item.id === ctx.state.board?.id;
      const title = h(item.title || "Untitled film");
      return `<li><div class="project-item" draggable="true" data-project-item="${h(item.id)}">
        ${item.kind === "folder" ? `<span class="project-folder-label">${icon("titles")}${title}</span>` : `<button type="button" data-project="${h(item.id)}" class="${active ? "chosen" : ""}" ${active ? 'aria-current="true"' : ""}>${icon("canvas")}${title}</button>`}
        <button type="button" class="icon-btn project-options" data-project-options="${h(item.id)}" aria-label="${item.kind === "folder" ? "Folder" : "Project"} settings for ${title}">⋯</button>
      </div>${nested ? `<ul class="project-children">${nested}</ul>` : ""}</li>`;
    }).join("");
  }
  function inactiveRows() {
    return ctx.state.boards.filter(board => board.lifecycle === view).map(board => {
      const location = [];
      let inactiveParent = false;
      for (let parent = projects.get(board.parent_id); parent; parent = projects.get(parent.parent_id)) {
        location.unshift(parent.title);
        inactiveParent ||= Boolean(parent.lifecycle);
      }
      return `<li class="project-item project-recovery-item"><div><strong>${h(board.title)}</strong>
        <small>${h(location.join(" › ") || "Top level")}</small>
        ${inactiveParent ? '<small>Its parent must be restored before this project can reopen.</small>' : ""}</div>
        <button type="button" data-restore-project="${h(board.id)}" aria-label="Restore ${h(board.title)}">Restore</button></li>`;
    }).join("");
  }
  const hasActive = ctx.state.activeBoardIds.size > 0;
  const projectRows = view === "active" ? rows(null) : inactiveRows();
  const markup = `<header class="panel-head"><h2>Projects</h2><button class="icon-btn shut" aria-label="Close projects">${icon("close")}</button></header>
    <div class="project-views" role="group" aria-label="Project views">${Object.entries(projectViews).map(([key, label]) =>
      `<button type="button" data-project-view="${key}" aria-pressed="${key === view}">${label}</button>`).join("")}</div>
    ${view === "active" ? `<div class="project-actions row"><button type="button" id="new-project">${icon("plus")} New project</button><button type="button" data-new-folder>New folder</button></div>
    <div class="project-tree">${!hasActive ? '<p class="muted">Create a project or restore one from Archive or Trash.</p>' : ""}
      ${projectRows ? `<div class="project-location-root" data-project-item="">Top level</div><ul class="project-list">${projectRows}</ul>` : ""}</div>` :
    `<div class="project-tree">${projectRows ? `<ul class="project-list">${projectRows}</ul>` :
      `<p class="muted">${view === "archived" ? "No archived projects." : "No projects in Trash."}</p>`}</div>`}`;
  if (!replaceProjectSidebar(el, markup, view)) return;
  for (const button of $$("[data-project-view]", el)) {
    button.onclick = () => {
      if (view === button.dataset.projectView) return;
      ctx.state.projectView = button.dataset.projectView;
      ctx.renderLeftSidebar();
    };
  }
  if (view !== "active") {
    for (const button of $$("[data-restore-project]", el)) {
      button.onclick = guard(async () => {
        button.disabled = true;
        try {
          const board = ctx.state.boards.find(item => item.id === button.dataset.restoreProject);
          if (board) await changeProjectLifecycle(ctx, board, "active");
          const focused = document.activeElement;
          if (ctx.state.projectView === view && (focused === document.body || el.contains(focused))) {
            $(`[data-project-view="${view}"]`, el)?.focus({ preventScroll: true });
          }
        } finally {
          button.disabled = false;
        }
      });
    }
    return;
  }
  $("#new-project", el).onclick = () => newProject(ctx);
  $("[data-new-folder]", el).onclick = () => folderSettings(ctx);
  for (const button of $$("[data-project]", el)) {
    button.onclick = guard(async () => {
      if (await ctx.selectBoard(button.dataset.project, { refreshMedia: true })) return;
      await refreshProjects(ctx);
      toast("Restore the project from Archive or Trash before opening it.");
    });
  }
  for (const button of $$("[data-project-options]", el)) {
    const item = projects.get(button.dataset.projectOptions);
    button.onclick = guard(async () => {
      if (item.kind === "folder") folderSettings(ctx, item);
      else {
        const { board } = await ctx.api("/api/studio/boards/" + item.id);
        newProject(ctx, true, board);
      }
    });
  }
  const tree = $(".project-tree", el);
  let draggedId;
  let highlight;
  function markTarget(target) {
    highlight?.classList.remove("project-drop-active");
    highlight = target;
    highlight?.classList.add("project-drop-active");
  }
  function dropTarget(node) {
    const target = node.closest("[data-project-item]");
    if (!target || !draggedId) return null;
    let id = target.dataset.projectItem;
    if ((id || null) === projects.get(draggedId)?.parent_id) return null;
    while (id) {
      if (id === draggedId) return null;
      id = projects.get(id)?.parent_id;
    }
    return target;
  }
  tree.ondragstart = event => {
    const id = event.target.closest("[data-project-item]")?.dataset.projectItem;
    if (!id) return;
    draggedId = id;
    event.dataTransfer.setData(projectDrag, id);
    event.dataTransfer.effectAllowed = "move";
  };
  tree.ondragend = () => { draggedId = null; markTarget(null); };
  tree.ondragleave = event => {
    if (!highlight?.contains(event.relatedTarget)) markTarget(null);
  };
  tree.ondragover = event => {
    const target = dropTarget(event.target);
    markTarget(target);
    if (!target) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  };
  tree.ondrop = guard(async event => {
    const target = dropTarget(event.target);
    markTarget(null);
    if (!target) return;
    const item = projects.get(event.dataTransfer.getData(projectDrag));
    if (!item || item.id !== draggedId) return;
    event.preventDefault();
    draggedId = null;
    const parent_id = target.dataset.projectItem || null;
    if (item.kind === "folder") {
      await ctx.api("/api/studio/folders/" + item.id, { parent_id }, "PUT");
    } else {
      const path = "/api/studio/boards/" + item.id;
      const { board } = await ctx.api(path);
      await ctx.api(path, { ...board, parent_id }, "PUT");
    }
    await refreshProjects(ctx);
    toast(`${item.title} moved`);
  });
}

function addToProject(ctx, ids, onAdded) {
  const active = ctx.state.board?.id;
  const destinations = projectLocations(ctx.state).filter(item => item.kind === "project" && ctx.state.activeBoardIds.has(item.id));
  const box = modal("Add to project or deck", `<form class="stack project-picker">
    <fieldset class="project-picker-existing" aria-label="Existing projects and decks" aria-describedby="project-picker-error" data-existing>
      <label>Find a project or deck<input type="search" name="query" autocomplete="off" ${destinations.length ? "autofocus" : ""}></label>
      <ul class="project-picker-list">${destinations.map(({ id, title, path }) => `<li>
        <label class="project-picker-choice">
          <input type="checkbox" name="project_ids" value="${h(id)}" aria-label="${h([...path, title].join(" › "))}" ${id === active ? 'aria-describedby="project-picker-active"' : ""}>
          <span><strong>${h(title)}</strong>${path.length ? `<small>${h(path.join(" › "))}</small>` : ""}
            ${id === active ? '<small id="project-picker-active">Current canvas</small>' : ""}
          </span>
        </label>
      </li>`).join("")}</ul>
      <p class="project-picker-status" role="status"></p>
    </fieldset>
    <button type="button" class="quiet project-picker-toggle" aria-expanded="false" aria-controls="project-picker-new" data-picker-toggle ${destinations.length ? "" : "hidden"}>Create a new deck…</button>
    <fieldset class="stack" id="project-picker-new" aria-label="New deck" hidden>
      <label>Deck title<input name="title" maxlength="200" aria-describedby="project-picker-error" ${destinations.length ? "" : "autofocus"}></label>
      <label><span id="project-picker-location">Location</span><select name="parent_id" aria-labelledby="project-picker-location">${projectOptions(ctx.state)}</select></label>
    </fieldset>
    <p class="project-picker-error" id="project-picker-error" role="alert"></p>
    <button type="submit" class="primary">${ids.length === 1 ? "Add shot" : `Add ${ids.length} shots`}</button>
  </form>`);
  const form = $("form", box);
  const existing = $("[data-existing]", form);
  const newDeck = $("#project-picker-new", form);
  const toggle = $("[data-picker-toggle]", form);
  const list = $(".project-picker-list", form);
  const status = $("[role=status]", form);
  const error = $("#project-picker-error", form);
  const submit = $("button[type=submit]", form);
  const { query, title, parent_id: location } = form.elements;
  const dialog = form.closest("dialog");
  const close = $("#close-dialog", dialog);
  const searchText = value => value.normalize("NFD").replace(/\p{Mark}/gu, "").toLowerCase();
  const choices = $$("li", list).map(row => {
    const input = $("input", row);
    return { row, input, text: searchText(input.getAttribute("aria-label")) };
  });
  const selected = () => choices.filter(({ input }) => input.checked).map(({ input }) => input.value);
  let creating = false;
  let saving = false;
  function updateStatus() {
    const terms = searchText(query.value).trim().split(/\s+/).filter(Boolean);
    let visible = 0;
    for (const { row, text } of choices) {
      row.hidden = !terms.every(term => text.includes(term));
      if (!row.hidden) visible++;
    }
    list.hidden = !visible;
    const count = selected().length;
    const matchStatus = terms.length ? ` · ${visible ? `${visible} ${visible === 1 ? "match" : "matches"}` : "No matches"}` : "";
    status.textContent = `${count} ${count === 1 ? "destination" : "destinations"} selected${matchStatus}`;
  }
  function setMode(newMode) {
    creating = newMode;
    existing.hidden = creating;
    newDeck.hidden = !creating;
    title.required = creating;
    title.removeAttribute("aria-invalid");
    toggle.setAttribute("aria-expanded", String(creating));
    toggle.textContent = creating ? "Back to existing projects" : "Create a new deck…";
    error.textContent = "";
    (creating ? title : query).focus();
  }
  function preventCancel(event) {
    event.preventDefault();
  }
  toggle.onclick = () => setMode(!creating);
  query.oninput = () => {
    error.textContent = "";
    updateStatus();
  };
  query.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing) event.preventDefault();
  };
  list.onchange = () => {
    error.textContent = "";
    updateStatus();
  };
  title.oninput = () => {
    title.removeAttribute("aria-invalid");
    error.textContent = "";
  };
  setMode(!destinations.length);
  updateStatus();
  form.onsubmit = guard(async event => {
    event.preventDefault();
    if (saving) return;
    const projectIds = selected();
    const deckTitle = title.value.trim();
    error.textContent = "";
    if (creating && !deckTitle) {
      error.textContent = "Give the deck a title.";
      title.setAttribute("aria-invalid", "true");
      title.focus();
      return;
    }
    if (!creating && !projectIds.length) {
      error.textContent = "Choose at least one project or deck.";
      (choices.find(({ row }) => !row.hidden)?.input || query).focus();
      return;
    }
    saving = submit.disabled = toggle.disabled = existing.disabled = newDeck.disabled = close.disabled = true;
    dialog.addEventListener("cancel", preventCancel);
    try {
      if (creating) await ctx.createBoardWithShots({ title: deckTitle, parent_id: location.value || null }, ids);
      else await ctx.pin(ids, undefined, projectIds);
    } catch (err) {
      error.textContent = err.message || "Couldn’t add those shots.";
      return;
    } finally {
      saving = submit.disabled = toggle.disabled = existing.disabled = newDeck.disabled = close.disabled = false;
      dialog.removeEventListener("cancel", preventCancel);
      if (error.textContent) submit.focus();
    }
    if (form.isConnected && dialog.open) closeModal();
    await onAdded?.();
  });
}

export { addToProject, changeProjectLifecycle, mountProjectSidebar, projectOptions };
