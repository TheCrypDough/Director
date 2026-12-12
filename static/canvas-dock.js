import { $, $$, guard, toast } from "./ui.js";

import { openShotLinks } from "./shot-links.js";
import { droppedShotLinks } from "./shot-link-input.js";

export const shotDrag = "application/x-director-shot";
export const pinDrag = "application/x-director-pin";
export const transferPinDrag = "application/x-director-transfer-pin";

export function dragShot(node, shotId) {
  node.draggable = true;
  node.ondragstart = event => {
    event.dataTransfer.setData(shotDrag, shotId);
    event.dataTransfer.effectAllowed = "copy";
  };
}

export function dragPin(node, board, frame, transferOnly = false) {
  if (!frame.shot_id) return;
  node.draggable = true;
  node.ondragstart = event => {
    const transfer = event.dataTransfer;
    transfer.effectAllowed = "copyMove";
    transfer.setData(shotDrag, frame.shot_id);
    transfer.setData(pinDrag, JSON.stringify({ board: board.id, frame: frame.id }));
    if (transferOnly) transfer.setData(transferPinDrag, "1");
    document.body.classList.add("dragging-pin");
  };
}

export async function movePin(ctx, transfer, position) {
  const pin = JSON.parse(transfer.getData(pinDrag));
  if (pin.board !== ctx.state.board?.id) return;
  const { board } = await ctx.api("/api/studio/boards/" + encodeURIComponent(pin.board));
  const frame = board.frames.find(item => item.id === pin.frame);
  if (!frame || ctx.state.board?.id !== pin.board) return;
  if (position) Object.assign(frame, position);
  else board.frames = board.frames.filter(item => item.id !== pin.frame);
  const result = await ctx.api("/api/studio/boards/" + encodeURIComponent(board.id), board, "PUT");
  ctx.rememberBoard(result.board);
  if (ctx.state.board?.id !== board.id) return;
  if (ctx.state.page === "canvas") await ctx.route();
  else await ctx.sidebars();
  if (!position) toast("Shot unpinned. The original is still in the library.");
}

export function installCanvasDock(ctx) {
  const panel = $("#right-panel");
  const dialog = $("#dialog");
  const unpin = document.createElement("div");
  unpin.id = "unpin-drop";
  unpin.textContent = "Drop to unpin from this canvas";
  document.body.append(unpin);

  function update() {
    const host = dialog.open ? dialog : document.body;
    if (host !== panel.parentElement) host.append(panel, unpin);
    dialog.classList.toggle("with-canvas", dialog.open && ctx.state.canvasOpen);
    for (const toggle of $$("[data-canvas-toggle]")) {
      toggle.setAttribute("aria-expanded", String(ctx.state.canvasOpen));
    }
  }
  // External links are drafts. Never let a browser drag navigate away from Director
  // or silently replace an inspector, edit form or unsaved project.
  const acceptsLinks = event => {
    const types = event.dataTransfer.types;
    return event.target.closest("[data-canvas-toggle], #right-panel, .stage-view, [data-open-shot-links]") &&
      !types.includes(shotDrag) && !types.includes(pinDrag) && !types.includes("Files") &&
      (types.includes("text/uri-list") || types.includes("text/plain"));
  };
  document.addEventListener("dragover", event => {
    if (!acceptsLinks(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = dialog.open ? "none" : "copy";
  });
  document.addEventListener("drop", guard(async event => {
    if (!acceptsLinks(event)) return;
    event.preventDefault();
    if (dialog.open) return;
    openShotLinks(ctx, droppedShotLinks(event.dataTransfer).join("\n"));
  }));
  document.addEventListener("click", guard(async event => {
    if (event.target.closest("[data-open-shot-links]") && !dialog.open) openShotLinks(ctx);
  }));
  window.addEventListener("director:dialog", update);
  dialog.addEventListener("close", update);
  document.addEventListener("click", guard(async event => {
    if (!event.target.closest("[data-canvas-toggle]")) return;
    ctx.state.canvasOpen = !ctx.state.canvasOpen;
    await ctx.sidebars();
  }));
  document.addEventListener("dragover", event => {
    const transfer = event.dataTransfer;
    const toggle = event.target.closest("[data-canvas-toggle]");
    if (toggle && transfer.types.includes(shotDrag) && !transfer.types.includes(pinDrag)) {
      event.preventDefault();
      transfer.dropEffect = "copy";
    }
  });
  document.addEventListener("drop", guard(async event => {
    document.body.classList.remove("dragging-pin");
    if (!event.target.closest("[data-canvas-toggle]")) return;
    const transfer = event.dataTransfer;
    const shot = transfer.getData(shotDrag);
    if (!shot || transfer.types.includes(pinDrag)) return;
    event.preventDefault();
    await ctx.pin([shot]);
    ctx.openCanvas();
  }));
  document.addEventListener("dragend", () => document.body.classList.remove("dragging-pin"));
  unpin.ondragover = event => {
    if (!event.dataTransfer.types.includes(pinDrag)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  };
  unpin.ondrop = guard(async event => {
    if (!event.dataTransfer.types.includes(pinDrag)) return;
    event.preventDefault();
    await movePin(ctx, event.dataTransfer);
  });
  return update;
}
