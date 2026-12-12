const $ = (sel, scope = document) => scope.querySelector(sel);
const $$ = (sel, scope = document) => Array.from(scope.querySelectorAll(sel));
const chars = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};
function h(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => chars[c]);
}
const paths = {
  discover:'<circle cx="12" cy="12" r="9"/><path d="m16 8-2.5 5.5L8 16l2.5-5.5z"/>',
  chat: '<path d="M3 4h18v13H9l-5 4v-4H3z"/><path d="M7 8h10M7 12h6"/>',
  library: '<path d="M3 5h18v14H3zM9 5v14M3 10h6"/>',
  arrivals: '<path d="M5 10a7 7 0 1 1 14 0c0 3.8.6 5.2 2 7H3c1.4-1.8 2-3.2 2-7ZM9.5 20a3 3 0 0 0 5 0"/>',
  canvas:
    '<rect x="3" y="3" width="11" height="8" rx="1"/><path d="M10 14v6h11V9h-4"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M7 4v16m10-16v16M3 9h4m10 0h4M3 15h4m10 0h4"/>',
  book: '<path d="M12 6c-3-2-6-3-10-2v14c4-1 7 0 10 2 3-2 6-3 10-2V4c-4-1-7 0-10 2zm0 0v14"/>',
  star: '<path d="m12 3 2.8 5.6 6.2.9-4.5 4.4 1.1 6.1L12 17l-5.6 3 1.1-6.1L3 9.5l6.2-.9z"/>',
  feeds:
    '<path d="M4 4a16 16 0 0 1 16 16M4 10a10 10 0 0 1 10 10"/><circle cx="5" cy="19" r="1"/>',
  filter:
    '<path d="M3 7h4m4 0h10M3 17h10m4 0h4"/><circle cx="9" cy="7" r="2"/><circle cx="15" cy="17" r="2"/>',
  search: '<circle cx="10" cy="10" r="6.5"/><path d="m15 15 5 5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
  grid: '<path d="M3 4h7v6H3zm11 0h7v6h-7zM3 14h7v6H3zm11 0h7v6h-7z"/>',
  shrink: '<path d="M8 3v5H3m13-5v5h5M8 21v-5H3m13 5v-5h5"/>',
  titles: '<path d="m2 7 10-4 10 4-10 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>',
  monitor:
    '<rect x="3" y="4" width="18" height="13" rx="1"/><path d="M8 21h8m-4-4v4"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  save: '<path d="M6 3h12v18l-6-4-6 4z"/>',
};
function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${paths[name] || ""}</svg>`;
}
let token = "";
async function api(path, payload, method, { signal, mp4 = false } = {}) {
  if (!token) {
    const session = await fetch("/api/session", { signal });
    if (!session.ok) throw Error("Workspace is unavailable.");
    token = (await session.json()).token;
  }
  const verb = method || (payload === undefined ? "GET" : "POST");
  const options = { method: verb, headers: { "X-Director-Token": token }, signal };
  if (verb !== "GET") {
    const binary = payload instanceof Blob;
    options.headers["Content-Type"] = binary ? payload.type : "application/json";
    options.body = binary ? payload : JSON.stringify(payload ?? {});
  }
  const response = await fetch(path, options);
  if (response.ok && mp4) {
    if (response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "video/mp4")
      throw Error("Director returned an invalid clip preview.");
    return response.blob();
  }
  const body = await (mp4 ? response.json().catch(() => ({})) : response.json());
  if (!response.ok)
    throw Object.assign(Error(body.error || `Request failed (${response.status})`), {
      status: response.status,
      code: body.code,
    });
  return body;
}
function clipPreview(id, signal) {
  return api("/api/desk/clip-preview", { id }, "POST", { signal, mp4: true });
}
let timer;
function toast(message) {
  const node = $("#notice");
  node.textContent = message;
  node.classList.add("visible");
  clearTimeout(timer);
  timer = setTimeout(() => node.classList.remove("visible"), 4500);
}
function guard(fn) {
  return async (e) => {
    try {
      await fn(e);
    } catch (err) {
      toast(err.message || "Couldn’t finish that action.");
    }
  };
}
const dialogLifetimes = new WeakMap();
function modalSignal(element) {
  return dialogLifetimes.get(element.closest("dialog")).signal;
}
function endDialog(dialog) {
  dialogLifetimes.get(dialog)?.abort();
  for (const media of $$("audio, video", dialog)) media.pause();
}
function closeModal() {
  const dlg = $("#dialog");
  endDialog(dlg);
  if (dlg.open) {
    dlg.close();
    window.dispatchEvent(new Event("director:dialog"));
  }
}
function modal(title, body, wide = false) {
  const dlg = $("#dialog");
  closeModal();
  dlg.className = wide ? "wide" : "";
  dlg.innerHTML = `<section><header class="dialog-head"><h2 id="dialog-title">${h(title)}</h2><button type="button" data-canvas-toggle aria-controls="right-panel" aria-expanded="false">Canvas</button><button type="button" class="icon-btn" aria-label="Close" id="close-dialog">${icon("close")}</button></header><div id="dialog-body">${body}</div></section>`;
  dlg.setAttribute("aria-labelledby", "dialog-title");
  dialogLifetimes.set(dlg, new AbortController());
  dlg.onclose = () => { if (!dlg.open) endDialog(dlg); };
  dlg.showModal();
  window.dispatchEvent(new Event("director:dialog"));
  $("#close-dialog").onclick = closeModal;
  return $("#dialog-body");
}
function file64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.split(",")[1]);
    r.onerror = () => reject(Error("Couldn’t read file."));
    r.readAsDataURL(file);
  });
}
function download(name, data, type = "application/json") {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
function formValues(form) {
  return Object.fromEntries(new FormData(form));
}
function slug(s) {
  return String(s || "director")
    .replace(/[\\/:*?"<>|]/g, "_")
    .slice(0, 100);
}

export {
  $,
  $$,
  h,
  icon,
  api,
  clipPreview,
  toast,
  guard,
  modal,
  modalSignal,
  closeModal,
  file64,
  download,
  formValues,
  slug,
};
