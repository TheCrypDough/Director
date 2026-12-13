import { $, $$, h, icon, modal, modalSignal } from "./ui.js";
import { droppedShotLinks, shotLinksFromText } from "./shot-link-input.js";

const endpoint = "/api/shotdeck/links";
const pageSize = 50;
const views = ["all", "ready", "waiting"];
const countFormat = new Intl.NumberFormat();
const labels = { ready: "Ready", waiting: "Waiting", ambiguous: "Needs review" };
const emptyMessage = {
  all: "Your saved links will appear here.",
  ready: "No saved links have a matching original still yet.",
  waiting: "No links are waiting for an original or review.",
};

function row(item, selected) {
  const { shot, status, shotdeck_id: id, source_url: source } = item;
  const title = shot?.subject_title || shot?.title || `Shot ${id}`;
  const still = [shot?.thumbnail_url, shot?.image_url].find(value => value?.startsWith("/media/"));
  const film = shot?.film && shot.film !== title ? shot.film : "";
  return `<li class="shot-links-row" data-saved-shot="${h(id)}" data-link-key="${h(source)}" data-state="${h(status)}">
    ${shot ? `<figure class="shot-links-reference">
      <div class="shot-links-still">
        ${still ? `<img src="${h(still)}" alt="" loading="lazy" decoding="async">` : ""}
        <span ${still ? "hidden" : ""}>Still unavailable</span>
      </div>
      <figcaption>${h(shot.shot_size || "Shot size unavailable")}</figcaption>
    </figure>` : ""}
    <div class="shot-links-caption">
      <p class="shot-links-badge" data-link-status>${h(labels[status])}</p>
      <h3 id="shot-link-title-${h(id)}">${h(title)}</h3>
      ${film ? `<p>${h(film)}${shot.year ? ` · ${h(shot.year)}` : ""}</p>` : ""}
      ${status === "waiting" ? "<p>Import the original JPEG or attach this link to a matching still from a deck ZIP.</p>" : ""}
      ${status === "ambiguous" ? "<p>Multiple active originals match this link. Review them in your library.</p>" : ""}
    </div>
    <div class="shot-links-actions" role="group" aria-labelledby="shot-link-title-${h(id)}">
      <a href="${h(source)}" target="_blank" rel="noreferrer" data-link-control="source">Open source</a>
      <button type="button" class="quiet" data-link-control="forget">Forget link</button>
      ${shot && status === "ready" ? `<div class="shot-links-pin-one">
        <label class="shot-links-select"><input type="checkbox" aria-label="Select ${h(title)}" data-link-control="select" ${selected ? "checked" : ""}></label>
        <button type="button" data-link-control="pin">Pin</button>
      </div>` : ""}
    </div>
  </li>`;
}

function setStatus(node, message = "", issue = false) {
  node.textContent = message;
  node.classList.toggle("is-error", issue);
}

function dropTextTypes(transfer) {
  return transfer && !transfer.types.includes("Files")
    && (transfer.types.includes("text/uri-list") || transfer.types.includes("text/plain"));
}

export function openShotLinks(ctx, initialText = "") {
  const box = modal("ShotDeck links", `<div class="shot-links">
    <form class="shot-links-form" novalidate>
      <div class="shot-links-form-header">
        <label for="shot-links-input">Paste ShotDeck links</label>
        <a href="https://shotdeck.com/shots" target="_blank" rel="noreferrer">Open ShotDeck ${icon("arrow")}</a>
      </div>
      <div class="shot-links-drop">
        <textarea id="shot-links-input" rows="3" spellcheck="false" autocapitalize="off" autocomplete="off" aria-describedby="shot-links-hint shot-links-form-status"></textarea>
      </div>
      <div class="shot-links-form-footer">
        <p id="shot-links-hint">Use one link per line or drop links into the field.</p>
        <button class="primary" type="submit" data-save-links>Save links</button>
      </div>
      <p id="shot-links-form-status" class="shot-links-status" role="status" data-link-form-status></p>
    </form>
    <div class="shot-links-toolbar">
      <div class="shot-links-tabs" role="tablist" aria-label="Filter saved links">
        ${views.map(view => `<button type="button" role="tab" id="shot-links-tab-${view}" data-link-view="${view}" aria-controls="shot-links-panel" aria-describedby="shot-links-count-${view}" aria-selected="${view === "all"}" tabindex="${view === "all" ? 0 : -1}">${view === "all" ? "All" : labels[view]} <span id="shot-links-count-${view}" data-link-count="${view}" aria-hidden="true"></span></button>`).join("")}
      </div>
      <div class="shot-links-bulk">
        <p id="shot-links-project"></p>
        <button type="button" data-pin-links aria-describedby="shot-links-project">Pin selected</button>
      </div>
    </div>
    <p class="shot-links-status" role="status" data-link-action-status></p>
    <div id="shot-links-panel" role="tabpanel" aria-labelledby="shot-links-tab-all" tabindex="0">
      <p class="shot-links-status" role="status" data-link-list-status></p>
      <ul class="shot-links-list" role="list"></ul>
      <button type="button" data-link-retry hidden>Try again</button>
      <button type="button" data-link-more hidden>Load more</button>
    </div>
  </div>`, true);

  const signal = modalSignal(box);
  const form = $("form", box);
  const drop = $(".shot-links-drop", box);
  const input = $("#shot-links-input", form);
  const save = $("[data-save-links]", form);
  const formStatus = $("[data-link-form-status]", form);
  const actionStatus = $("[data-link-action-status]", box);
  const listStatus = $("[data-link-list-status]", box);
  const tabs = $$("[data-link-view]", box);
  const panel = $("#shot-links-panel", box);
  const list = $(".shot-links-list", panel);
  const more = $("[data-link-more]", panel);
  const retry = $("[data-link-retry]", panel);
  const project = $("#shot-links-project", box);
  const pinSelected = $("[data-pin-links]", box);
  const selected = new Map();
  let items = new Map();
  let counts;
  let view = "all";
  let next = null;
  let reading = false;
  let writing = false;
  let queuedRefresh = false;
  let loadVersion = 0;
  let retryOptions;

  function syncControls() {
    const busy = reading || writing;
    const board = ctx.state.board;
    const selection = selected.size ? `${countFormat.format(selected.size)} selected` : "";
    const destination = board ? `Pin to ${board.title || "current project"}` : "Create or restore a project to pin shots.";
    project.textContent = [selection, destination].filter(Boolean).join(" · ");
    save.setAttribute("aria-disabled", String(busy || !input.value.trim()));
    pinSelected.setAttribute("aria-disabled", String(busy || !board || !selected.size));
    for (const control of $$('[data-link-control="pin"]', list)) {
      control.setAttribute("aria-disabled", String(busy || !board));
      control.title = destination;
    }
    for (const control of $$('[data-link-control="forget"]', list)) control.setAttribute("aria-disabled", String(busy));
    for (const tab of tabs) tab.setAttribute("aria-disabled", String(writing));
    more.hidden = next === null || Boolean(retryOptions);
    more.setAttribute("aria-disabled", String(busy));
    retry.hidden = !retryOptions;
    retry.setAttribute("aria-disabled", String(busy));
    panel.setAttribute("aria-busy", String(reading));
  }

  function focusedRow() {
    const active = document.activeElement;
    const current = active.closest("[data-saved-shot]");
    if (list.contains(current)) return {
      key: current.dataset.linkKey,
      index: [...list.children].indexOf(current),
      control: active.dataset.linkControl,
    };
    return null;
  }

  function renderRows(focusIndex) {
    const focus = focusedRow();
    list.innerHTML = Array.from(items.values(), item => row(item, selected.has(item.source_url))).join("");
    for (const image of $$("img", list)) {
      const key = image.closest("[data-saved-shot]").dataset.linkKey;
      image.draggable = true;
      image.ondragstart = event => {
        if (reading || writing || !ctx.state.board) return event.preventDefault();
        event.dataTransfer.clearData();
        event.dataTransfer.setData(savedDrag, items.get(key).shot.id);
        event.dataTransfer.effectAllowed = "copy";
      };
      const showFallback = () => {
        image.onerror = null;
        image.hidden = true;
        image.nextElementSibling.hidden = false;
      };
      image.onerror = showFallback;
      if (image.complete && !image.naturalWidth) showFallback();
    }
    if (focusIndex !== undefined) {
      ($('[data-link-control="source"]', list.children[focusIndex] || list) || panel).focus();
    } else if (focus) {
      const matching = [...list.children].find(element => element.dataset.linkKey === focus.key);
      const neighbor = list.children[Math.min(focus.index, list.children.length - 1)];
      const replacement = matching || neighbor;
      const control = replacement && ($(`[data-link-control="${focus.control}"]`, replacement)
        || $("[data-link-control]", replacement));
      (control || $("[aria-selected=true]", box)).focus({ preventScroll: true });
    }
  }

  function setView(chosen) {
    view = chosen;
    for (const tab of tabs) {
      const active = tab.dataset.linkView === view;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      if (active) panel.setAttribute("aria-labelledby", tab.id);
    }
    next = null;
    selected.clear();
    items.clear();
    list.replaceChildren();
  }

  function refresh() {
    if (signal.aborted) return;
    if (reading || writing) queuedRefresh = true;
    else void load({ retain: true });
  }

  async function load({ append = false, retain = false, trigger } = {}) {
    const version = ++loadVersion;
    const previousLength = items.size;
    const requestedView = view;
    const incoming = append ? new Map(items) : new Map();
    let offset = append ? next : 0;
    let wanted = retain ? Math.max(previousLength, pageSize) : pageSize;
    let paging = append;
    let result;
    reading = true;
    queuedRefresh = false;
    retryOptions = null;
    setStatus(listStatus, append ? "Loading more links…" : (retain && items.size ? "" : "Loading saved links…"));
    syncControls();

    try {
      do {
        const params = new URLSearchParams({ offset, limit: pageSize, view: requestedView });
        result = await ctx.api(`${endpoint}?${params}`, undefined, "GET", { signal });
        if (signal.aborted || version !== loadVersion) return;
        if (paging && counts && ["total", "ready", "waiting", "ambiguous"].some(key => counts[key] !== result[key])) {
          // A change can move a saved link across the offset. Re-read from the first page.
          incoming.clear();
          offset = 0;
          wanted = previousLength + pageSize;
          paging = false;
          continue;
        }
        for (const item of result.items) incoming.set(item.source_url, item);
        offset = result.next;
      } while (offset !== null && !paging && incoming.size < wanted);

      items = incoming;
      counts = result;
      next = result.next;
      for (const [key, id] of selected) {
        const item = items.get(key);
        if (item?.status !== "ready" || item.shot?.id !== id) selected.delete(key);
      }
      for (const [label, count] of [["all", counts.total], ["ready", counts.ready], ["waiting", counts.waiting + counts.ambiguous]]) {
        $(`[data-link-count="${label}"]`, box).textContent = countFormat.format(count);
      }
      const moveFocus = trigger && [trigger, document.body].includes(document.activeElement);
      renderRows(moveFocus ? (append ? previousLength : 0) : undefined);
      setStatus(listStatus, items.size ? "" : emptyMessage[view]);
    } catch {
      if (signal.aborted || version !== loadVersion) return;
      retryOptions = { append, retain, trigger: retry };
      setStatus(listStatus, append ? "Couldn’t load more links." : "Couldn’t load saved links.", true);
    } finally {
      if (!signal.aborted && version === loadVersion) {
        reading = false;
        syncControls();
        if (queuedRefresh) refresh();
      }
    }
  }

  async function write(status, errorText, operation) {
    if (reading || writing || signal.aborted) return;
    writing = true;
    syncControls();
    let reload = false;
    try {
      reload = await operation();
    } catch (error) {
      if (!signal.aborted) setStatus(status, error?.status ? error.message : errorText, true);
    } finally {
      if (!signal.aborted) {
        writing = false;
        if (reload || queuedRefresh) refresh();
        else syncControls();
      }
    }
  }

  function pin(keys) {
    const board = ctx.state.board;
    if (!board) return;
    const ids = [...new Set(keys.map(key => items.get(key)?.shot?.id).filter(Boolean))];
    if (!ids.length) return;
    setStatus(actionStatus);
    void write(actionStatus, "Couldn’t pin these shots. Check the active project and try again.", async () => {
      await ctx.pin(ids, undefined, [board.id]);
      if (signal.aborted) return false;
      for (const key of keys) {
        selected.delete(key);
        const element = [...list.children].find(row => row.dataset.linkKey === key);
        if (element) $('[data-link-control="select"]', element).checked = false;
      }
      return false;
    });
  }

  // Only handle drags from this dialog. Reuse the same duplicate-safe operation
  // as the Pin button, including when the drawer starts closed.
  const savedDrag = "application/x-director-saved-shot";
  const dialog = box.closest("dialog");
  const target = event => event.dataTransfer.types.includes(savedDrag) &&
    event.target.closest("[data-canvas-toggle], #right-panel");
  dialog.addEventListener("dragover", event => {
    if (!target(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  }, { signal });
  dialog.addEventListener("drop", event => {
    if (!target(event)) return;
    event.preventDefault();
    event.stopPropagation();
    const id = event.dataTransfer.getData(savedDrag);
    const item = [...items.values()].find(row => row.status === "ready" && row.shot?.id === id);
    if (!item || reading || writing || !ctx.state.board) return;
    pin([item.source_url]);
    ctx.openCanvas();
  }, { signal, capture: true });

  input.value = initialText;
  input.oninput = () => {
    input.removeAttribute("aria-invalid");
    setStatus(formStatus);
    syncControls();
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (save.getAttribute("aria-disabled") === "true") return;
    let links;
    try {
      links = shotLinksFromText(input.value);
    } catch (error) {
      input.setAttribute("aria-invalid", "true");
      setStatus(formStatus, error.message, true);
      input.focus();
      return;
    }
    const submitted = input.value;
    setStatus(formStatus, "Saving links…");
    void write(formStatus, "Couldn’t save the links. Try again.", async () => {
      const { added } = await ctx.api(endpoint, { links }, "POST", { signal });
      if (signal.aborted) return false;
      if (input.value === submitted) input.value = "";
      if (added && view !== "all") setView("all");
      setStatus(formStatus, added ? `Saved ${added} ${added === 1 ? "link" : "links"}.` : "These links are already saved.");
      return true;
    });
  };

  drop.ondragover = event => {
    if (!dropTextTypes(event.dataTransfer)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    drop.classList.add("is-dragover");
  };
  drop.ondragleave = event => {
    if (!drop.contains(event.relatedTarget)) drop.classList.remove("is-dragover");
  };
  drop.ondrop = event => {
    drop.classList.remove("is-dragover");
    const transfer = event.dataTransfer;
    if (!dropTextTypes(transfer)) return;
    event.preventDefault();
    try {
      const links = droppedShotLinks(transfer);
      input.value = [input.value.trim(), ...links].filter(Boolean).join("\n");
      input.dispatchEvent(new Event("input"));
    } catch (error) {
      setStatus(formStatus, error.message, true);
    }
    input.focus();
  };

  for (const tab of tabs) {
    tab.onclick = () => {
      const chosen = tab.dataset.linkView;
      if (writing || chosen === view) return;
      setView(chosen);
      void load();
    };
    tab.onkeydown = event => {
      const index = tabs.indexOf(tab);
      const targets = { ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1 };
      if (writing || !Object.hasOwn(targets, event.key)) return;
      event.preventDefault();
      const destination = tabs[targets[event.key]];
      destination.focus();
      destination.click();
    };
  }

  more.onclick = () => {
    if (!reading && !writing && next !== null) void load({ append: true, trigger: more });
  };
  retry.onclick = () => {
    if (!reading && !writing && retryOptions) void load(retryOptions);
  };
  pinSelected.onclick = () => {
    if (pinSelected.getAttribute("aria-disabled") === "false") pin([...selected.keys()]);
  };
  list.onchange = event => {
    const checkbox = event.target.closest('[data-link-control="select"]');
    if (!checkbox) return;
    const key = checkbox.closest("[data-saved-shot]").dataset.linkKey;
    if (checkbox.checked) selected.set(key, items.get(key).shot.id);
    else selected.delete(key);
    syncControls();
  };
  list.onclick = event => {
    const button = event.target.closest("button[data-link-control]");
    if (!button || button.getAttribute("aria-disabled") === "true") return;
    const key = button.closest("[data-saved-shot]").dataset.linkKey;
    if (button.dataset.linkControl === "pin") {
      pin([key]);
    } else if (button.dataset.linkControl === "forget") {
      setStatus(actionStatus);
      void write(actionStatus, "Couldn’t forget this link. Try again.", async () => {
        await ctx.api(`${endpoint}/remove`, { links: [key] }, "POST", { signal });
        if (signal.aborted) return false;
        selected.delete(key);
        setStatus(actionStatus, "Link forgotten.");
        return true;
      });
    }
  };

  // Recheck local matches on arrival notifications and when returning from ShotDeck.
  window.addEventListener("director-arrivals", refresh, { signal });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); }, { signal });
  box.addEventListener("focusin", syncControls, { signal });
  if (initialText) input.focus();
  void load();
}
