import { $, $$, h, icon } from "./ui.js";
import { detail } from "./library.js";
import { dragShot } from "./canvas-dock.js";

const endpoint = "/api/shotdeck/arrivals";
const dateFormat = new Intl.DateTimeFormat(undefined, { month: "long", day: "numeric", year: "numeric" });
const numberFormat = new Intl.NumberFormat();

function cutDate(value) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "Date unavailable";
  return dateFormat.format(date);
}

function arrivalCard({ sequence, shot, read }) {
  const title = shot.subject_title || shot.title || "Untitled shot";
  const still = shot.thumbnail_url || shot.image_url;
  const film = shot.film && shot.film !== title ? shot.film : "";
  return `<li class="arrival-card" data-sequence="${h(sequence)}" data-read="${read}">
    <button type="button" class="arrival-frame" data-shot-id="${h(shot.id)}" aria-label="Inspect ${h(title)}">
      ${still ? `<img src="${h(still)}" alt="" loading="lazy" decoding="async" draggable="false">` : ""}
      <span class="arrival-no-still" ${still ? "hidden" : ""}>Still unavailable</span>
    </button>
    <div class="arrival-caption">
      <div class="arrival-description">
        <p class="arrival-shot-size">${h(shot.shot_size || "Shot size unavailable")}</p>
        <h3 id="arrival-shot-${h(sequence)}">${h(title)}</h3>
        ${film ? `<p class="arrival-film">${h(film)}${shot.year ? ` · ${h(shot.year)}` : ""}</p>` : ""}
      </div>
      <button type="button" class="arrival-read-toggle" aria-describedby="arrival-shot-${h(sequence)}">
        <span class="arrival-unread-icon" aria-hidden="true"></span>${icon("check")}
        <span class="arrival-read-label">${read ? "Mark unread" : "Mark as read"}</span>
      </button>
    </div>
  </li>`;
}

export async function mountArrivals(el, ctx, signal) {
  el.innerHTML = `<section class="arrivals" aria-labelledby="arrivals-title">
    <header class="arrivals-header">
      <div>
        <h1 id="arrivals-title">ShotDeck arrivals</h1>
        <p class="subhead">New ShotDeck stills added to your library.</p>
      </div>
      <nav class="arrivals-links" aria-label="ShotDeck navigation">
        <a href="#feeds">Shot sources</a>
        <a href="#library?collection=shotdeck">Shot library ${icon("arrow")}</a>
      </nav>
    </header>
    <div class="arrivals-toolbar">
      <div class="arrivals-tabs" role="tablist" aria-label="Filter arrivals">
        <button type="button" role="tab" id="arrivals-tab-all" data-view="all" aria-selected="true" aria-controls="arrivals-panel">All <span data-count="all" hidden></span></button>
        <button type="button" role="tab" id="arrivals-tab-unread" data-view="unread" aria-selected="false" aria-controls="arrivals-panel" tabindex="-1">Unread <span data-count="unread" hidden></span></button>
      </div>
      <button type="button" id="arrivals-mark-all" class="quiet" disabled>${icon("check")} Mark all as read</button>
    </div>
    <div class="arrivals-update" hidden>
      <p role="status">Arrivals have changed.</p>
      <button type="button" id="arrivals-refresh">Refresh arrivals</button>
    </div>
    <div id="arrivals-panel" role="tabpanel" aria-labelledby="arrivals-tab-all" tabindex="0">
      <p class="arrivals-status" role="status"></p>
      <button type="button" id="arrivals-retry" hidden>Try again</button>
      <div class="arrivals-reels"></div>
      <button type="button" id="arrivals-load-more" hidden>Load more</button>
    </div>
  </section>`;

  const tabs = $$("[data-view]", el);
  const panel = $("#arrivals-panel", el);
  const reels = $(".arrivals-reels", el);
  const status = $(".arrivals-status", el);
  const changed = $(".arrivals-update", el);
  const refresh = $("#arrivals-refresh", el);
  const retry = $("#arrivals-retry", el);
  const markAll = $("#arrivals-mark-all", el);
  const more = $("#arrivals-load-more", el);
  const arrivals = new Map();
  let view = "all";
  let latest = 0;
  let unread = null;
  let all = null;
  let snapshotUnread = 0;
  let next = null;
  let dateGroup;
  let loading = false;
  let loadVersion = 0;
  let writing = false;
  let retryLoad;
  let lastCountEvent;

  function syncControls() {
    for (const [name, count] of [["all", all], ["unread", unread]]) {
      const label = $(`[data-count="${name}"]`, el);
      label.hidden = count === null;
      label.textContent = count === null ? "" : numberFormat.format(count);
    }
    const busy = loading || writing;
    refresh.disabled = busy;
    retry.disabled = busy;
    markAll.disabled = busy || !snapshotUnread;
    more.hidden = next === null;
    more.disabled = busy;
    panel.setAttribute("aria-busy", String(loading));
    for (const tab of tabs) tab.setAttribute("aria-disabled", String(writing));
    for (const toggle of $$(".arrival-read-toggle", reels)) toggle.setAttribute("aria-disabled", String(busy));
  }

  function showEmpty() {
    status.classList.remove("is-error");
    status.classList.toggle("is-empty", !arrivals.size);
    if (arrivals.size) status.textContent = "";
    else if (view === "all") status.textContent = "No ShotDeck arrivals yet.";
    else if (next !== null) status.textContent = "More unread arrivals are available.";
    else if (unread) status.textContent = "Refresh to see unread arrivals.";
    else status.textContent = "You’re all caught up.";
  }

  function removeArrival(sequence) {
    const card = $(`[data-sequence="${sequence}"]`, reels);
    if (!card) return;
    const shelf = card.closest(".arrivals-reel");
    card.remove();
    arrivals.delete(sequence);
    if ($(".arrival-card", shelf)) return;
    if (shelf === dateGroup) dateGroup = shelf.previousElementSibling;
    shelf.remove();
  }

  function appendArrival(item) {
    if (arrivals.has(item.sequence)) return null;
    arrivals.set(item.sequence, item);
    const date = cutDate(item.added_at);
    if (dateGroup?.dataset.date !== date) {
      dateGroup = document.createElement("section");
      dateGroup.className = "arrivals-reel";
      dateGroup.dataset.date = date;
      dateGroup.innerHTML = `<h2>${h(date)}</h2><ul class="arrivals-grid" role="list"></ul>`;
      reels.append(dateGroup);
    }
    const grid = $(".arrivals-grid", dateGroup);
    grid.insertAdjacentHTML("beforeend", arrivalCard(item));
    const card = grid.lastElementChild;
    const frame = $(".arrival-frame", card);
    const image = $("img", frame);
    if (image) {
      const missing = () => {
        image.hidden = true;
        $(".arrival-no-still", frame).hidden = false;
      };
      image.addEventListener("error", missing, { once: true });
      if (image.complete && !image.naturalWidth) missing();
    }
    dragShot(frame, item.shot.id);
    frame.onclick = () => {
      const shots = Array.from(arrivals.values(), arrival => arrival.shot);
      detail(item.shot, ctx, shots, shots.indexOf(item.shot));
    };
    $(".arrival-read-toggle", card).onclick = event => {
      const toggle = event.currentTarget;
      changeRead({ sequence: item.sequence, read: !item.read }, toggle);
    };
    return frame;
  }

  async function load({ append = false, switching = false, focusFrom } = {}) {
    if ((loading && !switching) || writing || signal.aborted) return;
    const version = ++loadVersion;
    const previousCountEvent = lastCountEvent;
    const params = new URLSearchParams({ view, limit: "24" });
    if (append && next !== null) params.set("before", next);
    loading = true;
    retry.hidden = true;
    status.classList.remove("is-empty", "is-error");
    status.textContent = append ? "Loading older arrivals…" : "Loading arrivals…";
    syncControls();
    try {
      const result = await ctx.api(`${endpoint}?${params}`, undefined, "GET", { signal });
      if (signal.aborted || version !== loadVersion) return;
      unread = result.unread;
      next = result.next;
      if (view === "all") all = result.total;
      if (append) {
        if (latest !== result.latest || snapshotUnread !== result.unread) changed.hidden = false;
      } else {
        arrivals.clear();
        reels.replaceChildren();
        dateGroup = null;
        latest = result.latest;
        snapshotUnread = result.unread;
        changed.hidden = true;
      }
      if (lastCountEvent && lastCountEvent !== previousCountEvent && (lastCountEvent.latest !== result.latest
           || lastCountEvent.unread !== result.unread || (view === "all" && lastCountEvent.total !== undefined
             && lastCountEvent.total !== result.total))) {
        // A count-only request can finish before an earlier page request. Keep the refresh option in view.
        changed.hidden = false;
        if (lastCountEvent.latest > result.latest) {
          unread = lastCountEvent.unread;
          if (Number.isInteger(lastCountEvent.total)) all = lastCountEvent.total;
        }
      }
      let first;
      for (const item of result.items) {
        const frame = appendArrival(item);
        first ??= frame;
      }
      if (append) {
        const visibleUnread = [...arrivals.values()].filter(item => !item.read).length;
        snapshotUnread = Math.max(snapshotUnread, visibleUnread);
      }
      showEmpty();
      if (focusFrom && [focusFrom, document.body].includes(document.activeElement)) (first || panel).focus();
    } catch {
      if (signal.aborted || version !== loadVersion) return;
      status.classList.add("is-error");
      status.textContent = append ? "Couldn’t load older arrivals." : "Couldn’t load ShotDeck arrivals.";
      retryLoad = () => load({ append, focusFrom: retry });
      retry.hidden = false;
    } finally {
      if (version === loadVersion) {
        loading = false;
        if (!signal.aborted) syncControls();
      }
    }
  }

  async function changeRead(payload, trigger) {
    if (loading || writing || signal.aborted) return;
    const toggles = $$(".arrival-read-toggle", reels);
    const index = toggles.indexOf(trigger);
    const nextFocus = toggles[index + 1] || toggles[index - 1] || panel;
    writing = true;
    syncControls();
    try {
      const result = await ctx.api(endpoint, payload, "POST", { signal });
      if (signal.aborted) return;
      const markedAll = Object.hasOwn(payload, "through");
      unread = result.unread;
      if (Number.isInteger(result.total)) all = result.total;
      snapshotUnread = markedAll ? 0 : Math.max(0, snapshotUnread + (payload.read ? -1 : 1));
      if ((result.latest ?? latest) !== latest || result.unread !== snapshotUnread) changed.hidden = false;
      const affected = markedAll ? Array.from(arrivals.values()) : [arrivals.get(payload.sequence)];
      for (const item of affected) {
        const read = markedAll || payload.read;
        if (item.read === read) continue;
        item.read = read;
        if (read && view === "unread") {
          removeArrival(item.sequence);
          continue;
        }
        const card = $(`[data-sequence="${item.sequence}"]`, reels);
        card.dataset.read = String(read);
        $(".arrival-read-label", card).textContent = read ? "Mark unread" : "Mark as read";
      }
      if (markedAll && view === "unread") next = null;
      showEmpty();
      if (!trigger.isConnected && document.activeElement === document.body) nextFocus.focus();
      if (markedAll && document.activeElement === document.body) $("[aria-selected='true']", el).focus();
      void ctx.refreshArrivalCount();
    } catch {
      if (signal.aborted) return;
      status.classList.remove("is-empty");
      status.classList.add("is-error");
      status.textContent = "Couldn’t update read status. Try the action again.";
    } finally {
      writing = false;
      if (!signal.aborted) syncControls();
    }
  }

  function select(tab) {
    if (tab.dataset.view === view || writing) return;
    view = tab.dataset.view;
    for (const other of tabs) {
      other.setAttribute("aria-selected", String(other === tab));
      other.tabIndex = other === tab ? 0 : -1;
    }
    panel.setAttribute("aria-labelledby", tab.id);
    snapshotUnread = 0;
    next = null;
    arrivals.clear();
    reels.replaceChildren();
    dateGroup = null;
    void load({ switching: true });
  }

  for (const tab of tabs) {
    tab.onclick = () => select(tab);
    tab.onkeydown = event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      if (writing) return;
      const target = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1) : tabs.find(other => other !== tab);
      target.focus();
      select(target);
    };
  }
  retry.onclick = () => retryLoad?.();
  more.onclick = () => load({ append: true, focusFrom: more });
  refresh.onclick = () => load({ focusFrom: refresh });
  markAll.onclick = () => changeRead({ through: latest }, markAll);
  window.addEventListener("director-arrivals", event => {
    const counts = lastCountEvent = event.detail;
    if (unread === null) return;
    const total = Number.isInteger(counts.total) ? counts.total : all;
    if (counts.latest === latest && counts.unread === unread && total === all) return;
    unread = counts.unread;
    all = total;
    changed.hidden = false;
    if (!loading && !writing && !status.classList.contains("is-error")) showEmpty();
    syncControls();
  }, { signal });
  await load();
}
