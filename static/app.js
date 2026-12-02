import { $, $$, h, icon, api, toast, guard } from "./ui.js";
import { mountLibrary, mountSources, importShot, originalsCollection, libraryFilterParams, readLibraryFilters } from "./library.js";
import { mountCanvas, mountCanvasDrawer, newProject } from "./canvas.js";
import { mountChat } from "./chat.js";
import { installCanvasDock } from "./canvas-dock.js";
import { mountDiscover } from "./discover.js";
import { mountKnowledge } from "./knowledge.js";
import { mountProduction } from "./studio.js";

const pages = {
  library: "Shot library",
  discover: "Discover",
  favorites: "Favorites",
  titles: "Titles",
  canvas: "Canvas",
  film: "Production",
  book: "Field guide",
  feeds: "Shot sources",
};
let defaultLibraryCollection = "shotdeck";
const referenceCollections = new Set(["shotdeck", "all", originalsCollection]);
const state = {
  page: "library",
  board: null,
  boards: [],
  desk: null,
  libraryCollection: "shotdeck",
  filters: {},
  selected: new Set(),
  canvasOpen: false,
  left: "",
  chatFloat: false,
  version: 0,
};
const root = $("#main");
const ctx = {
  state,
  api,
  go,
  syncLibraryHistory,
  updateBoards,
  selectBoard,
  pin,
  openCanvas,
  sidebars,
  route,
  refreshDesk,
};
document.body.insertAdjacentHTML(
  "beforeend",
  `<aside id="left-panel" class="drawer left" hidden aria-label="Workspace panel"></aside><aside id="right-panel" class="drawer right" hidden aria-label="Canvas drawer"></aside><button id="float-chat" class="float-chat">${icon("film")} Ask Director</button><aside id="chat-float-panel" class="chat-float-panel" aria-label="Floating AI chat" hidden></aside>`,
);
const updateDock = installCanvasDock(ctx);
function pageHash(page) {
  const params = libraryFilterParams(["library", "favorites"].includes(page) ? state.filters : {});
  if (["library", "titles"].includes(page)) params.set("collection", state.libraryCollection);
  return `#${page}${params.size ? "?" + params : ""}`;
}
function go(page) {
  const hash = pageHash(page);
  if (location.hash === hash) return route();
  location.hash = hash;
}
function syncLibraryHistory() {
  const hash = pageHash(state.page);
  if (location.hash !== hash) history.pushState(null, "", hash);
}
async function refreshDesk() {
  state.desk = await api("/api/desk/state");
}
async function updateBoards() {
  const data = await api("/api/studio/boards");
  state.boards = data.boards;
  const saved = state.board?.id || localStorage.getItem("director.project");
  const choice =
    state.boards.find((x) => x.id === saved) ||
    state.boards.find((x) => x.id === data.active_board_id) ||
    state.boards[0];
  if (choice)
    state.board = (await api("/api/studio/boards/" + choice.id)).board;
  localStorage.setItem("director.project", state.board.id);
}
async function selectBoard(id) {
  state.board = (await api("/api/studio/boards/" + id)).board;
  localStorage.setItem("director.project", id);
  await sidebars();
  if (["film", "canvas"].includes(state.page)) await route();
}
async function pin(ids, position) {
  const boardId = state.board.id;
  const board = (await api("/api/studio/boards/" + boardId)).board;
  const shots = await Promise.all(
    ids.map((id) => api("/api/shots/" + encodeURIComponent(id))),
  );
  for (const [i, shot] of shots.entries()) {
    const n = board.frames.length;
    const type = shot.shot_size || "";
    const normalizedTitle = shot.title.toLowerCase();
    const framedTitle = type && normalizedTitle !== type.toLowerCase() && !normalizedTitle.startsWith(type.toLowerCase() + " · ")
      ? `${type} · ${shot.title}` : shot.title;
    board.frames.push({
      id: crypto.randomUUID(),
      type: "shot",
      shot_id: shot.id,
      image_url: shot.thumbnail_url,
      title: framedTitle,
      notes: "",
      prompt: "",
      duration: 3,
      x: position ? Math.round(position.x + i * 14) : 40 + (n % 4) * 350,
      y: position
        ? Math.round(position.y + i * 14)
        : 40 + Math.floor(n / 4) * 235,
      width: 300,
      height: 170,
    });
  }
  const result = await api("/api/studio/boards/" + board.id, board, "PUT");
  if (state.board.id === board.id) state.board = result.board;
  state.selected.clear();
  await sidebars();
  toast(
    `${shots.length === 1 ? "Shot" : shots.length + " shots"} pinned to ${board.title}`,
  );
}
function openCanvas() {
  state.canvasOpen = true;
  sidebars();
}
function nav() {
  $("#nav").innerHTML =
    `<div class="rail-top"><button data-left="projects" aria-expanded="${state.left === "projects"}">${icon("titles")}<span>Projects</span></button><button data-left="chat" aria-expanded="${state.left === "chat"}">${icon("chat")}<span>AI chat</span></button></div><div class="rail-pages">${Object.entries(
      pages,
    )
      .map(
        ([key, label]) =>
          `<a href="#${key}" ${state.page === key ? 'aria-current="page"' : ""}>${icon(key === "favorites" ? "star" : key)}<span>${h(label)}</span></a>`,
      )
      .join("")}</div>`;
  for (const anchor of $$(".rail-pages a", $("#nav"))) {
    anchor.onclick = event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
      event.preventDefault();
      go(anchor.hash.slice(1));
    };
  }
  $$("[data-left]").forEach(
    (b) =>
      (b.onclick = guard(async () => {
        state.left = state.left === b.dataset.left ? "" : b.dataset.left;
        if (state.left === "chat") state.chatFloat = false;
        await sidebars();
      })),
  );
}
async function sidebars() {
  nav();
  const left = $("#left-panel"),
    right = $("#right-panel"),
    floating = $("#chat-float-panel");
  left.hidden = !state.left;
  right.hidden = !state.canvasOpen;
  updateDock();
  floating.hidden = !state.chatFloat;
  document.body.classList.toggle("left-open", !left.hidden);
  document.body.classList.toggle("right-open", !right.hidden);
  if (state.left === "projects") {
    left.innerHTML = `<header class="panel-head"><h2>Projects</h2><button class="icon-btn shut" aria-label="Close projects">${icon("close")}</button></header><button id="new-project">${icon("plus")} New project</button><div class="project-list">${state.boards.map((b) => `<button data-project="${h(b.id)}" class="${b.id === state.board.id ? "chosen" : ""}">${icon("canvas")}${h(b.id === state.board.id ? state.board.title : b.title)}</button>`).join("")}</div>`;
    const list = $(".project-list", left);
    const projects = Array.from(list.children);
    const grouped = new Map();
    state.boards.forEach((board, index) => {
      const folder = String(board.folder || "");
      if (!grouped.has(folder)) grouped.set(folder, []);
      grouped.get(folder).push(projects[index]);
    });
    list.replaceChildren();
    for (const [name, items] of grouped) {
      if (!name) {
        list.append(...items);
        continue;
      }
      const folder = document.createElement("details");
      folder.open = true;
      const summary = document.createElement("summary");
      summary.textContent = name;
      folder.append(summary, ...items);
      list.append(folder);
    }
    $("#new-project").onclick = () => newProject(ctx);
    $$("[data-project]", left).forEach(
      (b) => (b.onclick = guard(() => selectBoard(b.dataset.project))),
    );
  }
  if (state.left === "chat") mountChat(left, ctx, "sidebar");
  if (state.left)
    $(".shut", left).onclick = () => {
      state.left = "";
      sidebars();
    };
  if (!right.hidden) mountCanvasDrawer(right, ctx);
  if (!floating.hidden) mountChat(floating, ctx, "floating");
  $("#float-chat").setAttribute("aria-expanded", String(state.chatFloat));
}
$("#float-chat").onclick = guard(async () => {
  state.chatFloat = !state.chatFloat;
  if (state.left === "chat") state.left = "";
  await sidebars();
});
let cleanupPage;
window.addEventListener("director:use-skill", (event) => {
  state.activeSkill = event.detail?.name;
  state.chatFloat = false;
  state.left = "chat";
  sidebars();
});
async function route() {
  if (cleanupPage) {
    cleanupPage();
    cleanupPage = null;
  }
  const revision = ++state.version;
  const [target, query] = location.hash.slice(1).split("?", 2);
  state.page = Object.hasOwn(pages, target) ? target : "library";
  const params = new URLSearchParams(query);
  if (["library", "favorites"].includes(state.page)) state.filters = readLibraryFilters(params);
  if (["library", "titles"].includes(state.page)) {
    const collection = params.get("collection");
    state.libraryCollection = referenceCollections.has(collection) ? collection : defaultLibraryCollection;
  }
  document.title = pages[state.page] + " — Director";
  nav();
  await sidebars();
  if (revision !== state.version) return;
  root.innerHTML = "";
  const mount = document.createElement("section");
  root.append(mount);
  try {
    if (["library", "titles", "favorites"].includes(state.page))
      await mountLibrary(mount, ctx);
    if (state.page === "discover") await mountDiscover(mount, ctx);
    if (state.page === "canvas") await mountCanvas(mount, ctx);
    if (state.page === "film")
      cleanupPage = mountProduction(mount, state.board, api);
    if (state.page === "book") await mountKnowledge(mount, api);
    if (state.page === "feeds") await mountSources(mount, ctx);
  } catch (error) {
    if (revision === state.version)
      mount.innerHTML = `<h1>${h(pages[state.page])}</h1><p role="alert">${h(error.message)}</p><button id="retry">Try again</button>`;
    if ($("#retry", mount)) $("#retry", mount).onclick = route;
  }
}
$("#import-button").onclick = () => importShot(ctx);
$(".skip").onclick = (event) => {
  event.preventDefault();
  root.focus();
};
window.addEventListener("hashchange", () => route());
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("#dialog").open) {
    state.chatFloat = false;
    state.left = "";
    state.canvasOpen = false;
    sidebars();
  }
});
async function boot() {
  try {
    const [, , originals] = await Promise.all([
      updateBoards(),
      refreshDesk(),
      api("/api/library-size?" + new URLSearchParams({collection: originalsCollection})),
    ]);
    defaultLibraryCollection = originals.count ? originalsCollection : "shotdeck";
    state.libraryCollection = defaultLibraryCollection;
    await route();
  } catch (error) {
    root.innerHTML = `<h1>Workspace unavailable</h1><p>${h(error.message)}</p><button id="reload">Reconnect</button>`;
    $("#reload").onclick = boot;
  }
}
boot();
