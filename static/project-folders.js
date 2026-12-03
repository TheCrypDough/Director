import { $, $$, closeModal, formValues, guard, h, icon, modal, toast } from "./ui.js";

const projectDrag = "application/x-director-project";
const projectViews = { active: "Active", archived: "Archive", trashed: "Trash" };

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

function projectOptions(state, { selected = null, exclude = null, destinations = false } = {}) {
  const { children } = projectTree(state);
  function options(parent, path) {
    return (children.get(parent) || []).map(item => {
      if (item.id === exclude || item.lifecycle) return "";
      const title = item.title || "Untitled film";
      const nextPath = [...path, title];
      const option = destinations && item.kind === "folder" ? "" :
        `<option value="${h(item.id)}" ${item.id === selected ? "selected" : ""}>${h(nextPath.join(" › "))}</option>`;
      return option + options(item.id, nextPath);
    }).join("");
  }
  return (destinations ? "" : '<option value="">Top level</option>') + options(null, []);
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
  el.innerHTML = `<header class="panel-head"><h2>Projects</h2><button class="icon-btn shut" aria-label="Close projects">${icon("close")}</button></header>
    <div class="project-views" role="group" aria-label="Project views">${Object.entries(projectViews).map(([key, label]) =>
      `<button type="button" data-project-view="${key}" aria-pressed="${key === view}">${label}</button>`).join("")}</div>
    ${view === "active" ? `<div class="project-actions row"><button type="button" id="new-project">${icon("plus")} New project</button><button type="button" data-new-folder>New folder</button></div>
    <div class="project-tree">${!hasActive ? '<p class="muted">Create a project or restore one from Archive or Trash.</p>' : ""}
      ${projectRows ? `<div class="project-location-root" data-project-item="">Top level</div><ul class="project-list">${projectRows}</ul>` : ""}</div>` :
    `<div class="project-tree">${projectRows ? `<ul class="project-list">${projectRows}</ul>` :
      `<p class="muted">${view === "archived" ? "No archived projects." : "No projects in Trash."}</p>`}</div>`}`;
  for (const button of $$("[data-project-view]", el)) {
    button.onclick = guard(async () => {
      if (view === button.dataset.projectView) return;
      ctx.state.projectView = button.dataset.projectView;
      await ctx.sidebars();
      $(`[data-project-view="${ctx.state.projectView}"]`, el)?.focus();
    });
  }
  if (view !== "active") {
    for (const button of $$("[data-restore-project]", el)) {
      button.onclick = guard(async () => {
        button.disabled = true;
        try {
          await changeProjectLifecycle(ctx, projects.get(button.dataset.restoreProject), "active");
          $(`[data-project-view="${view}"]`, el)?.focus();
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
      if (await ctx.selectBoard(button.dataset.project)) return;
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
  const box = modal("Add to project or deck", `<form class="stack">
    <label><span id="project-destination-label">Project or deck</span><select name="destination" aria-labelledby="project-destination-label">${projectOptions(ctx.state, { selected: active, destinations: true })}<option value="new">Create a new deck…</option></select></label>
    <div class="stack" data-new-deck hidden><label>Deck title<input name="title" maxlength="200"></label>
    <label><span id="project-location-label">Location</span><select name="parent_id" aria-labelledby="project-location-label">${projectOptions(ctx.state)}</select></label></div>
    <button type="submit" class="primary">${ids.length === 1 ? "Add shot" : `Add ${ids.length} shots`}</button>
  </form>`);
  const form = $("form", box);
  const fields = $("[data-new-deck]", form);
  function updateDestination(focus = false) {
    const creating = form.elements.destination.value === "new";
    fields.hidden = !creating;
    form.elements.title.required = creating;
    if (creating && focus) form.elements.title.focus();
  }
  form.elements.destination.onchange = () => updateDestination(true);
  updateDestination();
  form.onsubmit = guard(async event => {
    event.preventDefault();
    const data = formValues(form);
    const button = $("button[type=submit]", form);
    button.disabled = true;
    try {
      if (data.destination === "new") {
        const title = data.title.trim();
        if (!title) throw Error("Give the deck a title.");
        await ctx.createBoardWithShots({ title, parent_id: data.parent_id || null }, ids);
      } else {
        await ctx.pin(ids, undefined, data.destination);
      }
      closeModal();
      await onAdded?.();
    } finally {
      button.disabled = false;
    }
  });
}

export { addToProject, changeProjectLifecycle, mountProjectSidebar, projectOptions };
