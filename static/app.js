import { $, $$, h, icon, api, toast, guard, closeModal } from "./ui.js";
import { mountLibrary, mountSources, importShot, originalsCollection, libraryFilterParams, readLibraryFilters, detail as inspectShot } from "./library.js";
import { mountCanvas, mountCanvasDrawer, newProject, frameEditor } from "./canvas.js";
import { openGameBrain } from "./gamebrain.js";
import { mountChat, prepareSkillDraft, carryChatDraft, resumeChatDraft } from "./chat.js";
import { addToProject, mountProjectSidebar } from "./project-folders.js";
import { installCanvasDock } from "./canvas-dock.js";
import { mountDiscover } from "./discover.js";
import { mountArrivals } from "./arrivals.js";
import { mountKnowledge } from "./knowledge.js";
import { mountProduction } from "./studio.js";
import { mountShotRecovery } from "./shot-lifecycle.js";

const pages = {
  library: "Shot library",
  discover: "Discover",
  arrivals: "Arrivals",
  favorites: "Favorites",
  titles: "Titles",
  canvas: "Canvas",
  film: "Production",
  book: "Field guide",
  feeds: "Shot sources",
  "shot-archive": "Shot archive and trash",
};
let defaultLibraryCollection = "shotdeck";
const referenceCollections = new Set(["shotdeck", "all", originalsCollection]);
const state = {
  page: "library",
  board: null,
  boards: [],
  activeBoardIds: new Set(),
  folders: [],
  projectView: "active",
  desk: null,
  shotLayout: null,
  libraryCollection: "shotdeck",
  filters: {},
  librarySearchMode: "metadata",
  imageQuery: "",
  selected: new Set(),
  canvasOpen: false,
  left: "",
  chatFloat: false,
  version: 0,
};
const root = $("#main");
let productionPage;
let sourcesPage;
let deskRequest = 0;
let deskApplied = 0;
let boardListRequest = 0;
let boardListApplied = 0;
let boardSelectionRequest = 0;
let projectDrawerRefresh;
let boardUpdate;
const ctx = {
  state,
  api,
  go,
  syncLibraryHistory,
  updateBoards,
  selectBoard,
  rememberBoard,
  pin,
  addToProject: (ids, onAdded) => addToProject(ctx, ids, onAdded),
  createBoardWithShots,
  openCanvas,
  openSkillDraft,
  renderLeftSidebar,
  sidebars,
  route,
  refreshDesk,
  refreshProductionClip,
  refreshArrivalCount,
};
document.body.insertAdjacentHTML(
  "beforeend",
  `<aside id="left-panel" class="drawer left" hidden aria-label="Workspace panel"></aside><aside id="right-panel" class="drawer right" hidden aria-label="Canvas drawer"></aside><button id="float-chat" class="float-chat">${icon("film")} Ask Director</button><aside id="chat-float-panel" class="chat-float-panel" aria-label="Floating AI chat" hidden></aside>`,
);
const updateDock = installCanvasDock(ctx);
function pageHash(page) {
  const params = libraryFilterParams(["library", "favorites"].includes(page) ? state.filters : {});
  if (["library", "titles", "discover"].includes(page)) params.set("collection", state.libraryCollection);
  return `#${page}${params.size ? "?" + params : ""}`;
}
function go(page) {
  const hash = pageHash(page);
  if (location.hash === hash) return route();
  location.hash = hash;
}
function syncLibraryHistory({replace = false} = {}) {
  const hash = pageHash(state.page);
  if (location.hash === hash) return;
  if (replace) history.replaceState(null, "", hash);
  else history.pushState(null, "", hash);
}
async function refreshDesk() {
  const request = ++deskRequest;
  const desk = await api("/api/desk/state");
  if (request < deskApplied) return;
  deskApplied = request;
  state.desk = desk;
  state.shotLayout ??= state.desk.shot_layout;
  productionPage?.refreshClips();
}
async function resolveGuideMedia(shots, clips) {
  const matches = await api("/api/desk/guide-media", { shots, clips });
  for (const [url, id] of Object.entries(matches.clips)) state.desk.clips[id] = url;
  return matches;
}
async function refreshProductionClip(board) {
  const previousRevision = state.board?.revision;
  if (state.activeBoardIds.has(board.id)) rememberBoard(board);
  const refreshCanvas = state.page === "canvas" && state.board?.id === board.id && state.board.revision !== previousRevision;
  const viewVersion = state.version;
  try {
    await refreshDesk();
    if (refreshCanvas && state.version === viewVersion) await route();
    else await sidebars();
  } catch {
    toast("Clip saved. Reload Director to refresh the workspace.");
  }
}
async function loadBoards({ directoryOnly = false, signal } = {}) {
  const request = ++boardListRequest;
  const knownIds = new Set(state.boards.map(board => board.id));
  const data = await api("/api/studio/boards", undefined, "GET", { signal });
  if (signal?.aborted || request < boardListApplied) return false;
  boardListApplied = request;

  const cached = new Map(state.boards.map(board => [board.id, board]));
  const previous = state.board;
  if (previous && !(cached.get(previous.id)?.revision > previous.revision)) cached.set(previous.id, previous);
  const activeIds = new Set(data.active_board_ids);
  const boards = data.boards.map(board => {
    const remembered = cached.get(board.id);
    cached.delete(board.id);
    if (!(remembered?.revision > board.revision)) return board;
    if (state.activeBoardIds.has(board.id)) activeIds.add(board.id);
    else activeIds.delete(board.id);
    return remembered;
  });
  // A save or selection can introduce a project while this list request is in flight.
  for (const [id, board] of cached) {
    if (knownIds.has(id)) continue;
    boards.push(board);
    if (state.activeBoardIds.has(id)) activeIds.add(id);
  }
  const boardIds = new Set(boards.map(board => board.id));
  state.boards = boards;
  state.folders = data.folders.filter(folder => !boardIds.has(folder.id));
  state.activeBoardIds = activeIds;

  if (directoryOnly) return true;
  const saved = previous?.id || localStorage.getItem("director.project");
  const fallback = activeIds.has(data.active_board_id) ? data.active_board_id : activeIds.values().next().value;
  const id = activeIds.has(saved) ? saved : fallback;
  state.board = boards.find(board => board.id === id) || null;
  if (state.board?.id === previous?.id && state.board?.revision !== previous?.revision) productionPage?.updateBoard();
  if (state.board) localStorage.setItem("director.project", state.board.id);
  else localStorage.removeItem("director.project");
  return true;
}
async function updateBoards() {
  projectDrawerRefresh?.abort();
  const update = loadBoards();
  boardUpdate = update;
  try {
    await update;
  } finally {
    if (boardUpdate === update) boardUpdate = null;
  }
}
async function refreshProjectDrawer() {
  if (state.left !== "projects") return;
  projectDrawerRefresh?.abort();
  const controller = new AbortController();
  const { signal } = controller;
  projectDrawerRefresh = controller;
  try {
    while (boardUpdate) {
      await boardUpdate.catch(() => {});
      if (signal.aborted) return;
    }
    if (await loadBoards({ directoryOnly: true, signal })) renderLeftSidebar();
  } catch (error) {
    if (!signal.aborted) throw error;
  } finally {
    if (projectDrawerRefresh === controller) projectDrawerRefresh = null;
  }
}
function refreshVisibleProjects() {
  if (document.hidden || (projectDrawerRefresh && !projectDrawerRefresh.signal.aborted)) return;
  refreshProjectDrawer().catch(() => {});
}
async function selectBoard(id, { refreshMedia = false } = {}) {
  const request = ++boardSelectionRequest;
  const { board, active } = await api("/api/studio/boards/" + id);
  if (request !== boardSelectionRequest) return true;
  if (!active) return false;
  let mediaError = false;
  if (refreshMedia) {
    try {
      await refreshDesk();
    } catch {
      mediaError = true;
    }
    if (request !== boardSelectionRequest) return true;
  }
  const cached = state.boards.find(item => item.id === id);
  if (cached?.revision > board.revision && !state.activeBoardIds.has(id)) return false;
  rememberBoard(board);
  const refreshed = state.boards.find(item => item.id === id) || board;
  if (state.board?.id !== id || state.board.revision < refreshed.revision) state.board = refreshed;
  localStorage.setItem("director.project", id);
  await sidebars();
  if (["film", "canvas"].includes(state.page)) await route();
  if (mediaError) toast("Project opened. Couldn’t refresh local media.");
  return true;
}
async function shotPins(ids, start = 0, position, requireActive = false) {
  const shots = await Promise.all(
    ids.map((id) => api("/api/shots/" + encodeURIComponent(id))),
  );
  return shots.map((shot, i) => {
    if (requireActive && shot.lifecycle_state && shot.lifecycle_state !== "active") {
      throw Error("Restore this reference from Archive & Trash before pinning it.");
    }
    const n = start + i;
    const type = shot.shot_size || "";
    const normalizedTitle = shot.title.toLowerCase();
    const framedTitle = type && normalizedTitle !== type.toLowerCase() && !normalizedTitle.startsWith(type.toLowerCase() + " · ")
      ? `${type} · ${shot.title}` : shot.title;
    return {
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
    };
  });
}
function rememberBoard(board) {
  const index = state.boards.findIndex(item => item.id === board.id);
  const current = state.board?.id === board.id ? state.board : null;
  if (state.boards[index]?.revision > board.revision || current?.revision > board.revision) return;
  if (index < 0) state.boards.push(board);
  else state.boards[index] = board;
  state.activeBoardIds.add(board.id);
  if (current) {
    state.board = board;
    if (current.revision !== board.revision) productionPage?.updateBoard();
  }
}
async function finishPin(board, count) {
  const activeRevision = state.board?.revision;
  rememberBoard(board);
  if (state.board?.revision !== activeRevision && state.page === "canvas") await route();
  else await sidebars();
  toast(`${count === 1 ? "Shot" : `${count} shots`} pinned to ${board.title}`);
}
async function pin(ids, position, destination = state.board?.id) {
  if (Array.isArray(destination)) {
    const { boards, added } = await api("/api/studio/boards/pin", { project_ids: destination, shot_ids: ids });
    const activeRevision = state.board?.revision;
    for (const board of boards) rememberBoard(board);
    if (state.board?.revision !== activeRevision && state.page === "canvas") await route();
    else await sidebars();
    const label = boards.length === 1 ? boards[0].title : `${boards.length} selected decks`;
    toast(added ? `Added ${added} ${added === 1 ? "pin" : "pins"} to ${label}` : `The selected shots are already in ${label}.`);
    return;
  }
  if (!destination) throw Error("Create or restore a project before pinning shots.");
  const path = "/api/studio/boards/" + destination;
  const requireActive = ["book", "arrivals"].includes(state.page);
  const { board } = await api(path);
  board.frames.push(...await shotPins(ids, board.frames.length, position, requireActive));
  const result = await api(path, board, "PUT");
  await finishPin(result.board, ids.length);
}
async function createBoardWithShots(data, ids) {
  const frames = await shotPins(ids);
  const { board } = await api("/api/studio/boards", { ...data, frames });
  if (!state.board) await selectBoard(board.id);
  await finishPin(board, ids.length);
}
function openCanvas() {
  state.canvasOpen = true;
  sidebars();
}
let arrivalSnapshot, arrivalRequest = 0;
function showArrivalCount() {
  const link = $('#nav [href="#arrivals"]');
  if (!link) return;
  const unread = arrivalSnapshot?.unread || 0;
  link.querySelector(".arrival-badge")?.remove();
  link.setAttribute("aria-label", unread ? `Arrivals, ${unread} unread` : "Arrivals");
  if (!unread) return;
  const badge = document.createElement("span");
  badge.className = "arrival-badge";
  badge.setAttribute("aria-hidden", "true");
  badge.textContent = unread > 99 ? "99+" : String(unread);
  link.append(badge);
}
async function refreshArrivalCount() {
  if (document.hidden) return;
  const request = ++arrivalRequest;
  try {
    const {unread, latest, total} = await api("/api/shotdeck/arrivals?limit=0");
    if (request !== arrivalRequest) return;
    const previous = arrivalSnapshot;
    arrivalSnapshot = {unread, latest, total};
    showArrivalCount();
    if (!previous || previous.unread !== unread || previous.latest !== latest || previous.total !== total) {
      window.dispatchEvent(new CustomEvent("director-arrivals", {detail: arrivalSnapshot}));
    }
  } catch {
    // A background failure shouldn't interrupt the current edit. The page offers retry.
  }
}
async function combinedStudio(resume = false, anchor = null) {
  await updateBoards();
  const board = state.board;
  await openGameBrain({
    board, api, toast, resume, anchor,
    coach: message => openSkillDraft(board?.id, { message }),
    async openStudio(path = "/studio") {
      if (!/^\/studio(?:\/projects\/[a-f0-9-]+\/(?:canvas|content\/storyboards\/[a-f0-9-]+\/\d+(?:#shot-[a-f0-9-]{36})?))?$/.test(path))
        throw Error("Choose a studio project from the saved cut.");
      const { url } = await api("/studio/gamebrain/launch", {});
      const target = new URL(url);
      if (!/^http:\/\/d-[a-f0-9]{32}\.localhost:\d+\/entry\/[a-f0-9]{64}$/.test(target.href))
        throw Error("The local studio address is unavailable.");
      carryChatDraft(board?.id);
      sessionStorage.setItem("director.studio.return", location.hash || "#library");
      location.assign(target.href + path);
    },
    async focusFrame(id) {
      if (!board || state.board?.id !== board.id || !state.board.frames.some(f => f.id === id)) {
        toast("The current cut has changed. Reopen its review.");
        return;
      }
      closeModal();
      frameEditor(ctx, id);
    },
  });
}
function nav() {
  $("#nav").innerHTML =
    `<div class="rail-top"><button data-left="projects" aria-expanded="${state.left === "projects"}">${icon("titles")}<span>Projects</span></button><button data-left="chat" aria-expanded="${state.left === "chat"}">${icon("chat")}<span>AI chat</span></button></div><div class="rail-pages">${Object.entries(
      pages,
    )
    .filter(([key]) => key !== "shot-archive")
    .map(
        ([key, label]) =>
          `<a href="#${key}" ${state.page === key ? 'aria-current="page"' : ""}>${icon(key === "favorites" ? "star" : key)}<span>${h(label)}</span></a>`,
      )
      .join("")}</div>`;
  $(".rail-top", $("#nav")).insertAdjacentHTML("beforeend",
    `<button id="gamebrain" type="button" aria-haspopup="dialog">${icon("grid")}<span>GameBrain</span></button>`);
  $("#gamebrain").onclick = guard(() => combinedStudio());
  showArrivalCount();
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
        if (b.dataset.left === "projects") {
          renderLeftSidebar();
          if (state.left === "projects") await refreshProjectDrawer();
          return;
        }
        if (state.left === "chat") state.chatFloat = false;
        await sidebars();
      })),
  );
}
function renderLeftSidebar() {
  const left = $("#left-panel");
  if (state.left !== "projects") projectDrawerRefresh?.abort();
  left.hidden = !state.left;
  document.body.classList.toggle("left-open", !left.hidden);
  for (const button of $$("[data-left]", $("#nav")))
    button.setAttribute("aria-expanded", String(state.left === button.dataset.left));
  if (state.left === "projects") {
    mountProjectSidebar(left, ctx, newProject);
    $(".shut", left).onclick = () => {
      state.left = "";
      renderLeftSidebar();
      $('[data-left="projects"]', $("#nav"))?.focus({ preventScroll: true });
    };
  }
  if (state.left === "chat") {
    mountWorkspaceChat(left, "sidebar");
    $(".shut", left).onclick = () => {
      state.left = "";
      sidebars();
    };
  }
}
async function sidebars() {
  nav();
  renderLeftSidebar();
  const right = $("#right-panel"),
    floating = $("#chat-float-panel");
  right.hidden = !state.canvasOpen;
  updateDock();
  floating.hidden = !state.chatFloat;
  document.body.classList.toggle("right-open", !right.hidden);
  if (!right.hidden) mountCanvasDrawer(right, ctx);
  if (!floating.hidden) mountWorkspaceChat(floating, "floating");
  $("#float-chat").setAttribute("aria-expanded", String(state.chatFloat));
}
function mountWorkspaceChat(el, mode) {
  if (state.board) return mountChat(el, ctx, mode);
  el.innerHTML = `<header class="panel-head"><h2>${mode === "floating" ? "Ask Director" : "AI chat"}</h2><button class="icon-btn shut" aria-label="Close chat">${icon("close")}</button></header><p>Create or restore a project to start a conversation.</p>`;
  if (mode === "floating") $(".shut", el).onclick = () => {
    state.chatFloat = false;
    sidebars();
  };
}
$("#float-chat").onclick = guard(async () => {
  state.chatFloat = !state.chatFloat;
  if (state.left === "chat") state.left = "";
  await sidebars();
});
async function openSkillDraft(boardId, {name, message, keepEditor = false}) {
  if (!boardId || state.board?.id !== boardId) throw Error("Open the active project before drafting in AI chat.");
  prepareSkillDraft(boardId, name, message);
  if (!keepEditor && $("#dialog")?.open) closeModal();
  state.chatFloat = false;
  state.left = "chat";
  await sidebars();
  if (!keepEditor) $("#left-panel [name=message]")?.focus();
}
window.addEventListener("director:use-skill", guard(async (event) => {
  if (!state.board) {
    state.chatFloat = false;
    state.left = "chat";
    await sidebars();
    return;
  }
  await openSkillDraft(state.board.id, event.detail);
}));
async function route() {
  const review = location.hash.match(/^#gamebrain\/([a-f0-9]{64})\/(plc_[a-f0-9]{32})$/);
  const destination = location.hash.match(/^#studio-(canvas|film)\/([a-f0-9]{64})$/);
  const returning = location.hash === "#gamebrain" || !!review || !!destination;
  let anchor = null;
  if (returning) {
    const previous = sessionStorage.getItem("director.studio.return");
    sessionStorage.removeItem("director.studio.return");
    history.replaceState(null, "", previous?.startsWith("#") && previous !== "#gamebrain" ? previous : "#library");
    if (review || destination) {
      try {
        const { id } = await api("/api/gamebrain/source/" + (review?.[1] || destination[2]));
        if (!state.activeBoardIds.has(id)) throw Error("Restore this project to review its cut.");
        state.board = state.boards.find(board => board.id === id);
        localStorage.setItem("director.project", id);
        if (review) anchor = { sha256: review[1], placement: review[2] };
        else if (destination[1] === "canvas") {
          history.replaceState(null, "", "#library?collection=all");
          state.canvasOpen = true;
        } else history.replaceState(null, "", "#film");
      } catch (error) { toast(error.message); }
    }
    resumeChatDraft(state.board?.id);
  }
  if ($("#dialog[open] .title-release-details")) closeModal();
  productionPage?.dispose();
  productionPage = null;
  sourcesPage?.abort();
  sourcesPage = null;
  const revision = ++state.version;
  const previousPage = state.page;
  state.selected.clear();
  const [target, query] = location.hash.slice(1).split("?", 2);
  state.page = Object.hasOwn(pages, target) ? target : "library";
  const params = new URLSearchParams(query);
  if (["library", "favorites"].includes(state.page)) state.filters = readLibraryFilters(params);
  if (["library", "titles", "discover"].includes(state.page)) {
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
    if (["library", "titles", "favorites"].includes(state.page)) {
      await mountLibrary(mount, ctx);
      if (revision === state.version && previousPage === "shot-archive") $("#shot-archive-link", mount)?.focus();
    }
    if (state.page === "discover") await mountDiscover(mount, ctx);
    if (state.page === "canvas") await mountCanvas(mount, ctx);
    if (state.page === "film") {
      if (state.board) productionPage = mountProduction(mount, state.board, ctx);
      else mount.innerHTML = '<header class="page-head"><h1>Production</h1></header><p>Create or restore a project from Projects to open production.</p>';
    }
    if (state.page === "book") {
      await mountKnowledge(mount, api, shot => inspectShot(shot, ctx), {pin, open: openCanvas, resolve: resolveGuideMedia}, {
        documentId: params.get("document"),
        line: Number(params.get("line")),
      });
    }
    if (state.page === "arrivals") {
      sourcesPage = new AbortController();
      await mountArrivals(mount, ctx, sourcesPage.signal);
    }
    if (state.page === "feeds") {
      sourcesPage = new AbortController();
      await mountSources(mount, ctx, sourcesPage.signal);
      if (revision === state.version && params.get("view") === "drops") {
        const heading = $("#shotdeck-notices", mount);
        if (heading) {
          heading.tabIndex = -1;
          heading.focus({preventScroll: true});
          heading.scrollIntoView({block: "start"});
        }
      }
    }
    if (state.page === "shot-archive") await mountShotRecovery(mount, ctx, inspectShot);
    if (returning && !destination && (!review || anchor) && revision === state.version) await combinedStudio(true, anchor);
  } catch (error) {
    if (revision === state.version)
      mount.innerHTML = `<h1>${h(pages[state.page])}</h1><p role="alert">${h(error.message)}</p><button id="retry">Try again</button>`;
    if ($("#retry", mount)) $("#retry", mount).onclick = route;
  }
}
$("#import-button").onclick = () => importShot(ctx);
const fullscreenExit = $("#exit-fullscreen");
fullscreenExit.innerHTML = icon("shrink");
fullscreenExit.onclick = guard(() => document.exitFullscreen());
document.addEventListener("fullscreenchange", () => {
  const active = document.fullscreenElement === document.documentElement;
  const restoreFocus = !active && document.activeElement === fullscreenExit;
  const enter = $("#shot-fullscreen");
  const focusExit = active && document.activeElement === enter;
  fullscreenExit.hidden = !active;
  if (enter) enter.hidden = Boolean(document.fullscreenElement);
  if (focusExit) fullscreenExit.focus();
  if (restoreFocus) (enter || root).focus({preventScroll: true});
});
$(".skip").onclick = (event) => {
  event.preventDefault();
  root.focus();
};
window.addEventListener("hashchange", () => route());
document.addEventListener("visibilitychange", () => {
  if (document.hidden) projectDrawerRefresh?.abort();
  else refreshVisibleProjects();
});
window.addEventListener("focus", refreshVisibleProjects);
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
    const [, , shotdeck, originals] = await Promise.all([
      updateBoards(),
      refreshDesk(),
      api("/api/library-size?collection=shotdeck"),
      api("/api/library-size?" + new URLSearchParams({collection: originalsCollection})),
    ]);
    defaultLibraryCollection = shotdeck.count || !originals.count ? "shotdeck" : originalsCollection;
    state.libraryCollection = defaultLibraryCollection;
    void refreshArrivalCount();
    window.setInterval(refreshArrivalCount, 30000);
    document.addEventListener("visibilitychange", refreshArrivalCount);
    await route();
  } catch (error) {
    root.innerHTML = `<h1>Workspace unavailable</h1><p>${h(error.message)}</p><button id="reload">Reconnect</button>`;
    $("#reload").onclick = boot;
  }
}
boot();
