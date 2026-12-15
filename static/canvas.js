import { connectTiming, EDIT_FPS, MIN_SECONDS, MAX_SECONDS, MAX_EDIT_FRAMES, formatSeconds, timelineSummary } from "./shot-timing.js";
import { liveSession } from "./live-session.js";
import {mountSharing} from "./sharing.js";
import { takePlayer } from "./take-player.js";
import { dragPin, movePin, pinDrag, shotDrag, transferPinDrag } from "./canvas-dock.js";
import { changeProjectLifecycle, projectOptions } from "./project-folders.js";
import { mountContactSheet } from "./contact-sheet.js";
import { downloadPresentation } from "./presentation-export.js";
import { mountShotGuide } from "./shot-guide.js";
import {
  $,
  $$,
  h,
  icon,
  modal,
  modalSignal,
  closeModal,
  guard,
  toast,
  formValues,
  file64,
  slug,
  download,
} from "./ui.js";

const source = (f) =>
  f.shot_id ? "/media/" + encodeURIComponent(f.shot_id) : "";
async function save(ctx, board, redraw = true) {
  const { board: updated } = await ctx.api(
    "/api/studio/boards/" + board.id,
    board,
    "PUT",
  );
  ctx.rememberBoard(updated);
  if (redraw) {
    await ctx.sidebars();
    if (ctx.state.page === "canvas") await ctx.route();
  }
  return updated;
}
function newProject(ctx, edit = false, board = ctx.state.board) {
  const hasChildren = edit && [...ctx.state.folders, ...ctx.state.boards].some(item => item.parent_id === board.id);
  const b = modal(
    edit ? "Project settings" : "New project",
    `<form class="stack"><label>Project title<input name="title" maxlength="200" required value="${edit ? h(board.title) : ""}" placeholder="Untitled film"></label><label><span id="project-location-label">Location</span><select name="parent_id" aria-labelledby="project-location-label">${projectOptions(ctx.state, { selected: edit ? board.parent_id : null, exclude: edit ? board.id : null })}</select></label><label>Director’s brief<textarea name="notes" rows="3">${edit ? h(board.notes || "") : ""}</textarea></label><button class="primary">${edit ? "Save project" : "Create project"}</button></form>
    ${edit ? `<div class="project-lifecycle-actions stack">${hasChildren ? '<p class="muted">Nested projects and folders follow this project.</p>' : ""}<div class="row"><button type="button" data-project-lifecycle="archived">Archive project</button><button type="button" data-project-lifecycle="trashed">Move to Trash</button></div></div>` : ""}`,
  );
  $("form", b).onsubmit = guard(async (e) => {
    e.preventDefault();
    const data = formValues(e.target);
    data.title = data.title.trim();
    data.parent_id ||= null;
    if (!data.title) throw Error("Give the project a title.");
    if (edit) {
      await save(ctx, { ...board, ...data });
    } else {
      const r = await ctx.api("/api/studio/boards", data);
      await ctx.updateBoards();
      await ctx.selectBoard(r.board.id);
    }
    closeModal();
    toast(edit ? "Project updated" : "Project created");
  });
  const lifecycleButtons = $$('button[data-project-lifecycle]', b);
  for (const button of lifecycleButtons) {
    button.onclick = guard(async () => {
      for (const control of lifecycleButtons) control.disabled = true;
      try {
        await changeProjectLifecycle(ctx, board, button.dataset.projectLifecycle);
        if (b.isConnected) closeModal();
      } finally {
        for (const control of lifecycleButtons) control.disabled = false;
      }
    });
  }
}
export function frameEditor(ctx, id) {
  const board = structuredClone(ctx.state.board);
  const index = board.frames.findIndex((f) => f.id === id);
  if (index < 0) return;
  const f = board.frames[index];
  const takeId = f.production_take?.shot_id || f.shot_id;
  const linkedClip = ctx.state.desk.clips[takeId];
  const box = modal(
    f.type === "note" ? "Canvas note" : "Shot direction",
    `<form class="stack">${source(f) ? `<img class="edit-still" src="${h(source(f))}" alt="">` : ""}<label>Title<input name="title" required value="${h(f.title)}"></label><label>Direction<textarea name="notes" rows="3">${h(f.notes)}</textarea></label>${f.type !== "note" ? `<label>Motion prompt<textarea name="prompt" rows="2">${h(f.prompt)}</textarea></label><div class="form-grid shot-timing"><label>Duration (seconds)<input type="number" name="duration" value="${h(f.duration)}" min="${MIN_SECONDS}" max="${MAX_SECONDS}" step="any" required></label><label>Frames at ${EDIT_FPS} fps<input type="number" name="frames" min="1" max="${MAX_EDIT_FRAMES}" step="1" required></label><label>Sequence position<input type="number" min="1" max="${board.frames.length}" name="position" value="${index + 1}"></label></div>` : ""}<div class="form-grid"><label>Canvas X<input type="number" name="x" value="${h(f.x)}" step="any"></label><label>Canvas Y<input type="number" name="y" value="${h(f.y)}" step="any"></label></div><div class="row spread"><button type="button" class="quiet" data-remove>Unpin</button><button class="primary">Save changes</button></div></form>`,
  );
  if (f.type !== "note") connectTiming($("[name=duration]", box), $("[name=frames]", box));
  if (linkedClip) {
    const link = document.createElement("a");
    link.textContent = f.production_take ? "Play linked take" : "Play pinned clip";
    const slot = document.createElement("div");
    $(".edit-still", box)?.after(link, slot);
    takePlayer(link, slot).set(takeId, linkedClip);
  } else if (f.production_take) {
    $(".edit-still", box)?.after("Linked take unavailable. Open Production to unlink it.");
  }
  const form = $("form", box);
  if (f.type !== "note" && f.shot_id) {
    const signal = modalSignal(box);
    const initial = JSON.stringify(formValues(form));
    const readEdits = () => ({title: form.elements.title.value.trim() || f.title, notes: form.elements.notes.value});
    const guide = mountShotGuide(form, ctx, async () => {
      const shot = await ctx.api(`/api/shots/${encodeURIComponent(f.shot_id)}`, undefined, "GET", {signal})
        .catch(error => { if (error.status !== 404) throw error; return {}; });
      return {...shot, id: f.shot_id, clip_url: linkedClip || shot.motion_clip_url};
    }, signal, {keepEditor: () => JSON.stringify(formValues(form)) !== initial, readEdits});
    $(".shot-timing", form).before(guide);
  }
  form.onsubmit = guard(async (e) => {
    e.preventDefault();
    const v = formValues(e.target);
    f.title = v.title;
    f.notes = v.notes;
    f.x = +v.x;
    f.y = +v.y;
    if (f.type !== "note") {
      f.duration = +v.duration;
      f.prompt = v.prompt;
      board.frames.splice(index, 1);
      board.frames.splice(Math.max(0, +v.position - 1), 0, f);
    }
    await save(ctx, board);
    closeModal();
  });
  $("[data-remove]", box).onclick = guard(async () => {
    board.frames.splice(index, 1);
    await save(ctx, board);
    closeModal();
    toast("Reference unpinned");
  });
}
function droppable(node, ctx, coordinates) {
  node.ondragover = (e) => {
    if (e.dataTransfer.types.includes(shotDrag) && !e.dataTransfer.types.includes(transferPinDrag)) {
      e.preventDefault();
      e.dataTransfer.dropEffect = e.dataTransfer.types.includes(pinDrag) ? "move" : "copy";
      node.classList.add("drop-active");
    }
  };
  node.ondragleave = (e) => {
    if (!node.contains(e.relatedTarget)) node.classList.remove("drop-active");
  };
  node.ondrop = guard(async (e) => {
    e.preventDefault();
    node.classList.remove("drop-active");
    if (e.dataTransfer.types.includes(transferPinDrag)) return;
    if (e.dataTransfer.types.includes(pinDrag)) {
      e.stopPropagation();
      document.body.classList.remove("dragging-pin");
      if (coordinates) await movePin(ctx, e.dataTransfer, coordinates(e));
      return;
    }
    const id = e.dataTransfer.getData(shotDrag);
    if (id) await ctx.pin([id], coordinates?.(e));
  });
}
function miniFrames(frames) {
  return frames
    .map(
      (f, i) =>
        `<button class="mini-frame" data-edit="${h(f.id)}">${source(f) ? `<img draggable="false" src="${h(source(f))}" alt="">` : icon("book")}<span><small>${f.type === "note" ? "Note" : String(i + 1).padStart(2, "0") + " / " + formatSeconds(f.duration) + "s"}</small><strong>${h(f.title)}</strong></span></button>`,
    )
    .join("");
}
function mountCanvasDrawer(el, ctx) {
  el.classList.remove("drop-active");
  const b = ctx.state.board;
  if (!b) {
    el.innerHTML = `<header class="panel-head"><h2>Canvas</h2><button type="button" data-open-shot-links>ShotDeck links</button><button class="icon-btn" data-close aria-label="Close canvas">${icon("close")}</button></header><p>Create a project or restore one from Archive or Trash.</p><button type="button" class="primary" data-new-project>New project</button>`;
    $("[data-close]", el).onclick = () => {
      ctx.state.canvasOpen = false;
      ctx.sidebars();
    };
    $("[data-new-project]", el).onclick = () => newProject(ctx);
    return;
  }
  el.innerHTML = `<header class="panel-head"><h2>Canvas</h2><button type="button" data-open-shot-links>ShotDeck links</button><button class="icon-btn" data-close aria-label="Close canvas">${icon("close")}</button></header><h3 class="drawer-title">${h(b.title)}</h3><p class="muted">${b.frames.length} pinned / ${timelineSummary(b.frames)}</p><div class="drawer-drop" data-drop><div class="mini-list">${miniFrames(b.frames)}</div><p class="drop-hint">Drop shots here</p></div><button class="wide-button" data-expand>Open full canvas ${icon("arrow")}</button><button class="wide-button" data-produce>${icon("film")} Production</button>`;
  $("[data-close]", el).onclick = () => {
    ctx.state.canvasOpen = false;
    ctx.sidebars();
  };
  $("[data-expand]", el).onclick = () => { closeModal(); ctx.go("canvas"); };
  $("[data-produce]", el).onclick = () => { closeModal(); ctx.go("film"); };
  $$("[data-edit]", el).forEach((button, index) => {
    button.onclick = () => frameEditor(ctx, button.dataset.edit);
    dragPin(button, b, b.frames[index]);
  });
  droppable(el, ctx);
  if (b.frames.length) {
    const map = document.createElement("div");
    map.className = "drawer-map";
    map.setAttribute("aria-label", "Spatial canvas preview");
    $(".mini-list", el).before(map);
    const w = Math.max(700, ...b.frames.map((f) => +f.x + +f.width + 25)),
      ht = Math.max(420, ...b.frames.map((f) => +f.y + +f.height + 25));
    b.frames.forEach((f) => {
      const item = document.createElement("button");
      item.type = "button";
      item.title = f.title;
      item.setAttribute("aria-label", "Edit " + f.title);
      item.style.left = Math.max(0, (100 * f.x) / w) + "%";
      item.style.top = Math.max(0, (100 * f.y) / ht) + "%";
      item.style.width = (100 * f.width) / w + "%";
      item.style.height = (100 * f.height) / ht + "%";
      if (source(f)) {
        const img = document.createElement("img");
        img.src = source(f);
        img.draggable = false;
        img.alt = "";
        item.append(img);
      }
      item.onclick = () => frameEditor(ctx, f.id);
      dragPin(item, b, f);
      map.append(item);
    });
    droppable(map, ctx, (e) => {
      e.stopPropagation();
      const rect = map.getBoundingClientRect();
      return {
        x: Math.max(0, ((e.clientX - rect.left) * w) / rect.width),
        y: Math.max(0, ((e.clientY - rect.top) * ht) / rect.height),
      };
    });
  }
}
async function portable(ctx, b, includeClips) {
  const shots = [];
  let mediaBytes = 0;
  function countMedia(blob) {
    mediaBytes += blob.size;
    if (mediaBytes > 210 * 1024 * 1024) throw Error("This project is too large for a portable file. Back up the workspace or export a smaller sequence.");
  }
  const linkedIds = new Set(includeClips
    ? b.frames.map(frame => frame.production_take?.shot_id).filter(Boolean)
    : []);
  const ids = new Set([...b.frames.map(frame => frame.shot_id).filter(Boolean), ...linkedIds]);
  for (const id of ids) {
    const shot = await ctx.api("/api/shots/" + encodeURIComponent(id));
    const response = await fetch("/media/" + encodeURIComponent(id));
    if (!response.ok) throw Error("An image is missing.");
    const blob = await response.blob();
    countMedia(blob);
    const reference = {
      ...shot,
      data_url: `data:${blob.type};base64,${await file64(blob)}`,
    };
    const clipUrl = ctx.state.desk.clips[id];
    if (linkedIds.has(id) && !clipUrl) throw Error("A linked production take is missing. Restore it or unlink it before exporting the project.");
    if (includeClips && clipUrl) {
      const video = await fetch(clipUrl);
      if (!video.ok) throw Error("An original clip is missing.");
      const clip = await video.blob();
      countMedia(clip);
      reference.video_base64 = await file64(clip);
    }
    shots.push(reference);
  }
  return { format: "director-portable-canvas", version: 1, board: b, shots };
}
async function share(ctx, b) {
  const version = ctx.state.version;
  const box = modal(
    "Export canvas",
    `<div class="stack"><p>The editable project includes original stills, clips, notes and source credits.</p><button data-json>Editable Director project</button><button data-zip>Still deck (ZIP)</button><output data-export-status></output>
    <div class="row"><input type="checkbox" id="contact-sheet-notes" checked><label for="contact-sheet-notes">Include project and frame notes</label></div>
    <fieldset><legend>Presentation</legend><div class="stack"><p>One widescreen page per frame. Clips use still images.</p><button type="button" data-presentation-pdf>Download presentation PDF</button><output data-presentation-status></output></div></fieldset>
    <fieldset data-contact-sheet></fieldset></div>`,
  );
  const includeNotes = () => $("#contact-sheet-notes", box).checked;
  mountContactSheet($("[data-contact-sheet]", box), b, () => portable(ctx, b, false), includeNotes);
  const presentation = $("[data-presentation-pdf]", box);
  presentation.onclick = async () => {
    if (presentation.disabled) return;
    presentation.disabled = true;
    try {
      await downloadPresentation($("[data-presentation-status]", box), async signal => {
        const { board, active } = await ctx.api(`/api/studio/boards/${encodeURIComponent(b.id)}`, undefined, undefined, { signal });
        if (active === false || board.revision !== b.revision)
          throw Error("This project changed. Reload Director and try again.");
        const shots = [];
        const framesByShot = new Map();
        for (const frame of board.frames) {
          if (frame.type !== "note" && frame.shot_id) framesByShot.set(frame.shot_id, frame);
        }
        for (const [id, frame] of framesByShot) {
          try {
            const shot = await ctx.api(`/api/shots/${encodeURIComponent(id)}`, undefined, undefined, { signal });
            if (shot.id !== id) throw Error("The catalog returned a different shot.");
            shots.push(shot);
          } catch (error) {
            if (error.status !== 404) throw error;
            throw Error(`The local reference for “${frame.title || id}” is unavailable.`);
          }
        }
        return { board, shots };
      }, { includeNotes: includeNotes(), isCurrent: () => ctx.state.version === version && ctx.state.board?.id === b.id });
    } finally {
      presentation.disabled = false;
    }
  };
  const exportStatus = $("[data-export-status]", box);
  async function exportProject(button) {
    button.disabled = true;
    try {
      const pack = await portable(ctx, b, true);
      const { board, parent_path, ancestry, project_id } = await ctx.api(`/api/studio/boards/${b.id}/export`);
      if (board.revision !== b.revision) throw Error("This board changed. Reopen the export dialog and try again.");
      Object.assign(pack, { parent_path, ancestry, project_id });
      download(slug(b.title) + ".director.json", JSON.stringify(pack));
      exportStatus.textContent = "Project downloaded.";
    } finally {
      button.disabled = false;
    }
  }
  $("[data-json]", box).onclick = guard((e) => exportProject(e.currentTarget));
  $("[data-zip]", box).onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    exportStatus.textContent = "Preparing still deck…";
    try {
      const query = new URLSearchParams({revision: b.revision});
      const url = "/api/studio/boards/" + encodeURIComponent(b.id) + "/deck.zip?" + query;
      const response = await fetch(url);
      if (!response.ok) throw Error((await response.json()).error || "Could not export the still deck.");
      download(slug(b.title) + ".zip", await response.blob(), "application/zip");
      exportStatus.textContent = "Still deck downloaded.";
    } catch (error) {
      exportStatus.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  const publication = document.createElement("div");
  box.append(publication);
  try {
    await mountSharing(publication,ctx,b);
  } catch (error) {
    publication.textContent = "Public sharing is unavailable. " + error.message;
  }
}
function importProject(ctx) {
  const box = modal(
    "Open Director project",
    `<form class="stack"><label>Project file<input type="file" name="file" accept=".json" required></label><button class="primary">Import as new project</button></form>`,
  );
  $("form", box).onsubmit = guard(async (e) => {
    e.preventDefault();
    const file = e.target.file.files[0];
    if (file.size > 300 * 1024 * 1024)
      throw Error("Project file exceeds 300 MiB.");
    const pack = JSON.parse(await file.text());
    if (
      !pack.board ||
      !Array.isArray(pack.board.frames) ||
      pack.board.frames.length > 200
    )
      throw Error("Choose a Director project file.");
    const ids = new Map();
    if (pack.shots && (!Array.isArray(pack.shots) || pack.shots.length > 400))
      throw Error("Invalid project images.");
    if (pack.format === "director-portable-canvas") {
      const embedded = new Set((pack.shots || []).filter(shot => shot && typeof shot.video_base64 === "string" && shot.video_base64).map(shot => shot.id));
      if (pack.board.frames.some(frame => frame?.production_take && !embedded.has(frame.production_take.shot_id)))
        throw Error("The project file is missing an embedded production take.");
    }
    for (const s of pack.shots || []) {
      const { id, image_url, thumbnail_url, origin, data_url, video_base64, ...meta } = s;
      if (meta.provenance_kind === "shotdeck_reference" && video_base64) {
        throw Error("This project contains a ShotDeck still marked as a video. In the ShotDeck library, import the original JPEG or deck ZIP.");
      }
      const saved = video_base64
        ? await ctx.api("/api/desk/import-clip", {...meta, video_base64})
        : await ctx.api("/api/shots", {...meta, data_url});
      ids.set(id, saved.id);
    }
    for (const f of pack.board.frames) {
      if (ids.has(f.shot_id)) f.shot_id = ids.get(f.shot_id);
      if (ids.has(f.production_take?.shot_id)) f.production_take.shot_id = ids.get(f.production_take.shot_id);
      if (f.shot_id) f.image_url = source(f);
    }
    const { board, parent_path, ancestry, project_id } = pack;
    const r = await ctx.api("/api/studio/import", { board, parent_path, ancestry, project_id });
    await ctx.refreshDesk();
    await ctx.updateBoards();
    const opened = await ctx.selectBoard(r.board.id);
    closeModal();
    if (opened) ctx.go("canvas");
    else toast("Project imported inside its inactive parent project.");
  });
}
async function mountCanvas(el, ctx) {
  const b = ctx.state.board;
  if (!b) {
    el.innerHTML = '<header class="page-head"><h1>Canvas</h1></header><div class="stack canvas-empty"><p>Create a project or restore one from Archive or Trash.</p><div class="row"><button type="button" class="primary" data-new-project>New project</button><button type="button" data-import>Import project</button><button type="button" data-live>Live review</button></div></div>';
    $("[data-new-project]", el).onclick = () => newProject(ctx);
    $("[data-import]", el).onclick = () => importProject(ctx);
    $("[data-live]", el).onclick = () => liveSession(ctx, b);
    return;
  }
  el.innerHTML = `<header class="page-head"><div><h1>${h(b.title)}</h1><p class="subhead"><span>${b.frames.length} items on canvas</span> · ${timelineSummary(b.frames)}</p></div><button data-settings>Project settings</button></header><div class="canvas-tools row"><button data-note>${icon("plus")} Note</button><button data-share>Export</button><button data-import>Import project</button><button data-live>Live review</button><button data-sheet>Sequence</button><label>Zoom <select data-zoom><option value=".5">50%</option><option value=".75" selected>75%</option><option value="1">100%</option></select></label><button class="primary" data-film>${icon("film")} Produce film</button></div><div class="stage-view"><div class="stage-inner"><div class="stage"></div></div></div><div class="sequence" hidden><h2>Sequence</h2><div class="mini-list">${miniFrames(b.frames)}</div></div>`;
  const viewport = $(".stage-view", el),
    inner = $(".stage-inner", el),
    stage = $(".stage", el);
  const width = Math.max(
    1500,
    ...b.frames.map((f) => Number(f.x) + Number(f.width) + 100),
  );
  const height = Math.max(
    800,
    ...b.frames.map((f) => Number(f.y) + Number(f.height) + 160),
  );
  let zoom = 0.75;
  function scale() {
    zoom = +$("[data-zoom]", el).value;
    stage.style.width = width + "px";
    stage.style.height = height + "px";
    stage.style.transform = `scale(${zoom})`;
    inner.style.width = width * zoom + "px";
    inner.style.height = height * zoom + "px";
  }
  scale();
  $("[data-zoom]", el).onchange = scale;
  stage.innerHTML = b.frames.length
    ? b.frames
        .map(
          (f, i) =>
            `<button class="stage-frame ${f.type === "note" ? "paper-note" : ""}" style="left:${Number(f.x)}px;top:${Number(f.y)}px;width:${Number(f.width)}px" data-frame="${h(f.id)}">
              ${source(f) ? `<img draggable="false" src="${h(source(f))}" alt=""><span class="stage-transfer" data-stage-transfer title="Drag shot to chat or unpin" aria-hidden="true">${icon("arrow")}</span>` : ""}
              <span>${String(i + 1).padStart(2, "0")} / ${h(f.title)}</span>${f.type === "note" ? `<p>${h(f.notes)}</p>` : ""}
            </button>`,
        )
        .join("")
    : `<div class="stage-intro"><h2>Start with a frame.</h2><p>Pin references from the shot library to build this canvas.</p><button data-library>Browse shots</button></div>`;
  if ($("[data-library]", el))
    $("[data-library]", el).onclick = () => {
      ctx.openCanvas();
      ctx.go("library");
    };
  droppable(viewport, ctx, (e) => {
    const rect = stage.getBoundingClientRect();
    return {
      x: Math.max(0, (e.clientX - rect.left) / zoom),
      y: Math.max(0, (e.clientY - rect.top) / zoom),
    };
  });
  $$("[data-frame]", stage).forEach((node) => {
    const f = b.frames.find((x) => x.id === node.dataset.frame);
    const transfer = $("[data-stage-transfer]", node);
    if (transfer) dragPin(transfer, b, f, true);
    let start = null,
      moved = false;
    node.onpointerdown = (e) => {
      if (e.button !== 0 || e.target.closest("[data-stage-transfer]")) return;
      start = { cx: e.clientX, cy: e.clientY };
      moved = false;
      node.setPointerCapture(e.pointerId);
    };
    node.onpointermove = (e) => {
      if (!start) return;
      const dx = (e.clientX - start.cx) / zoom,
        dy = (e.clientY - start.cy) / zoom;
      if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      if (moved) {
        node.style.left = Math.max(0, Math.round(f.x + dx)) + "px";
        node.style.top = Math.max(0, Math.round(f.y + dy)) + "px";
      }
    };
    node.onpointerup = guard(async () => {
      if (!start) return;
      start = null;
      if (!moved) return;
      const next = structuredClone(b);
      const ref = next.frames.find((x) => x.id === f.id);
      ref.x = parseInt(node.style.left);
      ref.y = parseInt(node.style.top);
      await save(ctx, next);
    });
    node.onpointercancel = () => {
      start = null;
      node.style.left = f.x + "px";
      node.style.top = f.y + "px";
    };
    node.onclick = (e) => {
      if (!moved || e.detail === 0) frameEditor(ctx, f.id);
    };
  });
  $$("[data-edit]", el).forEach(
    (btn) => (btn.onclick = () => frameEditor(ctx, btn.dataset.edit)),
  );
  $("[data-sheet]", el).onclick = () => {
    $(".sequence", el).hidden = !$(".sequence", el).hidden;
    if (!$(".sequence", el).hidden)
      $(".sequence", el).scrollIntoView({ block: "nearest" });
  };
  $("[data-settings]", el).onclick = () => newProject(ctx, true);
  $("[data-film]", el).onclick = () => ctx.go("film");
  $("[data-share]", el).onclick = () => share(ctx, b);
  $("[data-import]", el).onclick = () => importProject(ctx);
  $("[data-live]", el).onclick = () => liveSession(ctx, b);
  $("[data-note]", el).onclick = guard(async () => {
    const next = structuredClone(b),
      id = crypto.randomUUID();
    next.frames.push({
      id,
      type: "note",
      title: "Direction note",
      notes: "",
      x: 50,
      y: 50,
      width: 260,
      height: 130,
      duration: 1,
    });
    await save(ctx, next);
    frameEditor(ctx, id);
  });
}

export { mountCanvas, mountCanvasDrawer, newProject };
