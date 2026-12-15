import { $, $$, h, icon, modal, modalSignal, closeModal, download } from "./ui.js";
import { EDIT_FPS, shotFrames, formatSeconds } from "./shot-timing.js";

const MAX_PLACEMENTS = 12;
const MAX_NOTE_BYTES = 16 * 1024;
const MAX_NOTE_TEXT = 1500;
const fieldLimits = { title: 80, picture: 380, sound: 240 };
const coachingQuestions = {
  editing: "Which frames around this placement should I compare, and what timing change could I audition?",
  sound: "What should I listen for at the entry and exit, and what sound timing could I audition?",
  photography: "Which lens or camera position would best support this direction? Give me two setups to compare and a framing check.",
  art: "What should carry the eye through this frame? Suggest one change to the setting or palette and explain how to test it.",
  continuity: "What screen direction, eyeline or physical action should I verify across this cut?",
  gameplay: "How should input, camera and sound move between gameplay and this shot? Give me a test for normal playback and one for skipping.",
};
const projectKinds = { film: "Standalone film", game: "Game cinematic" };

let lastDraft;
let lastHandoff;

function readSession(key) {
  try {
    return JSON.parse(sessionStorage.getItem(key));
  } catch {
    return null;
  }
}

function writeSession(key, value) {
  try {
    if (value == null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // The open workspace still keeps the draft if session storage is disabled.
  }
}

function timing(placements) {
  let end = 0;
  return placements.map((placement) => {
    const start = end;
    end += placement.frames;
    return { ...placement, start, end };
  });
}

function duration(count) {
  return `${count} ${count === 1 ? "frame" : "frames"} · ${formatSeconds(count / EDIT_FPS)} s`;
}

function shortId(value) {
  return value.length > 16 ? `${value.slice(0, 10)}…${value.slice(-4)}` : value;
}

function placementCard(frame, index, entry) {
  const localTitle = frame.title || "Untitled canvas shot";
  const id = `gb-placement-${index}`;
  return `<li class="gb-placement">
    <label class="gb-pick">
      <input type="checkbox" data-pick="${index}" aria-controls="${id}" ${entry.selected ? "checked" : ""}>
      ${frame.shot_id ? `<img src="/media/${encodeURIComponent(frame.shot_id)}" alt="" loading="lazy">` : `<span class="gb-thumbnail" aria-hidden="true">${icon("film")}</span>`}
      <span class="gb-pick-label"><strong>${index + 1}. ${h(localTitle)}</strong><small>${duration(shotFrames(frame.duration))}</small></span>
    </label>
    <div class="gb-cues" id="${id}" ${entry.selected ? "" : "hidden"}>
      <label>Exchange title<input data-cue="title" maxlength="${fieldLimits.title}" value="${h(entry.title)}" required></label>
      <label>Picture direction<textarea data-cue="picture" maxlength="${fieldLimits.picture}" rows="2" required>${h(entry.picture)}</textarea></label>
      ${frame.title ? '<button class="gb-copy-title" type="button" data-copy-title>Copy canvas title to picture</button>' : ""}
      <label><span>Sound or transition <small>optional</small></span><textarea data-cue="sound" maxlength="${fieldLimits.sound}" rows="2">${h(entry.sound)}</textarea></label>
    </div>
  </li>`;
}

function findNotePlacement(snapshot, note) {
  const { packet, sha256 } = snapshot;
  if (note.project !== packet.project || note.sequence !== packet.sequence || note.revision !== packet.revision || note.sha256 !== sha256) return null;
  let start = 0;
  for (const [index, placement] of packet.placements.entries()) {
    if (note.placement === placement.placement && note.shot === placement.shot && Number.isInteger(note.offset) && note.offset >= 0 && note.offset < placement.frames) {
      return { index, placement, frame: start + note.offset, localId: snapshot.frame_ids?.[index] };
    }
    start += placement.frames;
  }
  return null;
}

function draftPreview(proposal, frames) {
  const rows = timing(proposal.placements.map((entry) => ({ ...entry, frames: shotFrames(frames.get(entry.id).duration) })));
  const shortClip = rows.some(({ start, end }) => Math.round(end * 1000 / EDIT_FPS) - Math.round(start * 1000 / EDIT_FPS) < 100);
  return `<h3 tabindex="-1" data-preview-heading>Review your selection</h3>
    <p class="gb-meta">${proposal.format} · ${EDIT_FPS} fps · ${duration(rows.at(-1).end)}</p>
    <p>The packet contains the titles, cues and timing below, plus opaque identifiers.</p>
    ${shortClip ? '<p class="gb-callout">This plan can be exchanged. A placement shorter than 100 ms blocks a GameBrain rough cut.</p>' : ""}
    <ol class="gb-preview-list">${rows.map(({ start, end, title, picture, sound }, index) => `<li>
      <div class="gb-line"><strong>${index + 1}. ${h(title)}</strong><span class="gb-meta">${end - start === 1 ? `Frame ${start}` : `Frames ${start}–${end - 1}`}</span></div>
      ${picture ? `<p><b>Picture</b> ${h(picture)}</p>` : ""}
      ${sound ? `<p><b>Sound</b> ${h(sound)}</p>` : ""}
    </li>`).join("")}</ol>
    <div class="gb-actions"><button class="primary" type="button" data-freeze>Freeze private revision</button></div>`;
}

export function openGameBrain(ctx) {
  const { board } = ctx;
  const frames = (board?.frames ?? []).filter((frame) => frame.type !== "note");
  const frameMap = new Map(frames.map((frame) => [frame.id, frame]));
  const composeKey = `director:gamebrain-draft:${board?.id}`;
  const savedDraft = board && readSession(composeKey);
  const preceding = lastDraft?.boardId === board?.id ? lastDraft : savedDraft && {
    format: savedDraft.format, entries: new Map(savedDraft.entries),
  };
  const draft = {
    boardId: board?.id,
    format: preceding?.format ?? "16:9",
    entries: new Map(frames.map((frame, index) => [frame.id, preceding?.entries.get(frame.id) ?? {
      selected: false, title: `Shot ${index + 1}`, picture: "", sound: "",
    }])),
  };
  if (board) lastDraft = draft;
  const root = modal("GameBrain studio", `<div class="gb-workspace">
    <div class="gb-intro">
      <div><p class="gb-kicker">Private production handoff</p><p class="gb-board">${h(board?.title || "Director workspace")}</p></div>
      <div class="gb-studio"><button type="button" class="primary" data-open-studio>${icon("film")} Open GameBrain</button><p class="gb-meta" data-studio-status role="status">Checking Studio…</p></div>
    </div>
    ${board ? `<div class="gb-grid">
      <section class="gb-draft" aria-labelledby="gb-draft-heading">
        <h3 id="gb-draft-heading">Prepare a sequence</h3>
        ${frames.length ? `<p>Choose up to ${MAX_PLACEMENTS} placements in canvas order. Add the picture and sound cues you want to share.</p>
        <form data-draft>
          <div class="gb-toolbar"><label class="gb-format">Frame format <select name="format"><option value="16:9">16:9 · Landscape</option><option value="9:16">9:16 · Portrait</option></select></label><output class="gb-meta" data-selection role="status"></output></div>
          <ol class="gb-placements" aria-label="Canvas placements">${frames.map((frame, index) => placementCard(frame, index, draft.entries.get(frame.id))).join("")}</ol>
          <div class="gb-actions"><button type="submit" data-preview-button>Preview private sequence</button></div>
        </form><section class="gb-preview" data-preview aria-label="Sequence preview" hidden></section>` : '<p>Pin a shot to this canvas to prepare a sequence.</p>'}
        <p class="gb-message" data-draft-message role="status"></p>
      </section>
      <aside class="gb-history" aria-labelledby="gb-history-heading">
        <h3 id="gb-history-heading">Frozen revisions</h3>
        <p class="gb-meta" data-history-message role="status">Loading frozen revisions…</p>
        <button type="button" data-history-retry hidden>Reload revisions</button>
        <label class="gb-revision-select" data-revision-control hidden>Sequence revision<select data-revision></select></label>
        <div data-frozen></div>
        <section class="gb-return" aria-labelledby="gb-return-heading">
          <h3 id="gb-return-heading">Returned review</h3>
          <form data-note-form>
            <label for="gb-note-file">GameBrain review file</label>
            <input type="file" id="gb-note-file" accept=".json,application/json" required>
            <button type="submit">Import review note</button>
          </form>
          <p class="gb-message" data-note-message role="status"></p>
          <div data-notes></div>
        </section>
      </aside>
    </div>` : '<p class="gb-no-board">Open a canvas to send an approved sequence or review a returned note.</p>'}
  </div>`, true);
  const signal = modalSignal(root);
  const dialog = root.closest("dialog");
  dialog.classList.add("gamebrain-dialog");
  signal.addEventListener("abort", () => dialog.classList.remove("gamebrain-dialog"), { once: true });
  const api = (suffix, payload, method) => ctx.api(`/api/gamebrain/${encodeURIComponent(board.id)}/${suffix}`, payload, method);
  const query = (selector) => $(selector, root);
  const fromRoot = (selector) => $$(selector, root);
  const studio = query("[data-open-studio]");
  const studioStatus = query("[data-studio-status]");
  const rememberHandoff = (digest) => {
    if (board && digest) {
      lastHandoff = { boardId: board.id, digest };
      writeSession(`director:gamebrain:${board.id}`, digest);
    }
  };
  const openStudio = async (path, digest) => {
    rememberHandoff(digest);
    await ctx.openStudio(path);
  };
  const recordStatus = (element, message, issue = false) => {
    element.textContent = message;
    element.classList.toggle("gb-error", issue);
  };
  const fetchStudio = async () => {
    try {
      const result = await ctx.api("/api/gamebrain/status", undefined, "GET");
      if (signal.aborted) return;
      recordStatus(studioStatus, result.message || (result.available ? "Studio available." : "Studio will open separately."));
    } catch {
      recordStatus(studioStatus, "Studio status unavailable.");
    }
  };
  studio.onclick = async () => {
    studio.disabled = true;
    try {
      await openStudio(undefined, query("[data-revision]")?.value);
    } catch (error) {
      recordStatus(studioStatus, error.message || "Couldn’t open GameBrain.", true);
    } finally {
      studio.disabled = false;
    }
  };
  void fetchStudio();
  if (!board) return;

  const draftForm = query("[data-draft]");
  const draftMessage = query("[data-draft-message]");
  const preview = query("[data-preview]");
  const revision = query("[data-revision]");
  const historyMessage = query("[data-history-message]");
  const retry = query("[data-history-retry]");
  const frozen = query("[data-frozen]");
  const notes = query("[data-notes]");
  const noteMessage = query("[data-note-message]");
  let history = { snapshots: [], notes: [] };
  let historyRequest = 0;
  const liveByDigest = new Map();
  const pairingChoices = new Map();
  const reviewDrafts = new Map();
  const coachingDrafts = new Map();
  let reviewAnchor = ctx.anchor;

  function previousHandoff() {
    return readSession(`director:gamebrain:${board.id}`) || (lastHandoff?.boardId === board.id ? lastHandoff.digest : undefined);
  }

  function showLive(snapshot) {
    const live = $("[data-live]", frozen);
    if (!live) return;
    const { sha256 } = snapshot;
    const state = liveByDigest.get(sha256);
    const result = state?.result;
    const conflict = result?.status === "conflict";
    const imported = result?.status === "imported";
    const sendable = result?.status === "missing" || result?.status === "update";
    const needsDestination = result?.status === "missing" && !result.projectKind;
    const changes = result?.changes;
    const latest = result?.latestStoryboardPath && result.latestStoryboardPath !== result.storyboardPath;
    const previewReasons = result?.latestPreviewReasons ?? result?.previewReasons;
    const blocked = (result?.latestPreviewStatus ?? result?.previewStatus) === "blocked";
    const canPin = imported && blocked && !state.busy && !result.latestPlacements?.some(row => row.hasFootage);
    const renders = canPin ? result.matchingRenders?.filter(movie => /^[a-f0-9]{32}$/.test(movie.id)) || [] : [];
    const messages = {
      missing: "Ready to send to the private GameBrain workspace on this computer.",
      update: "This frozen revision can update the current storyboard.",
      conflict: "Director and GameBrain both changed this storyboard. Resolve the changes in GameBrain and check again.",
      imported: latest ? `Storyboard v${result.latestStoryboardVersion} · Original handoff v${result.storyboardVersion}` :
        `Sent to GameBrain · storyboard version ${result?.storyboardVersion ?? "saved"}.`,
    };
    live.innerHTML = `<h4>GameBrain storyboard</h4>
      <p class="gb-meta${state?.error || conflict ? " gb-error" : ""}" role="status">${h(state?.error || (state?.busy ? "Checking the local storyboard…" : messages[result?.status]) || "Check the local studio before sending this revision.")}</p>
      ${result?.reviewRecovery?.rejected ? '<p class="gb-error">Some saved notes could not be matched. They remain in GameBrain for review.</p>' : ""}
      ${result?.reviewRecovery?.more ? '<p class="gb-meta">More saved notes are available. Choose Check again to recover the next group.</p>' : ""}
      ${needsDestination ? `<label class="gb-pairing">Production destination<select data-project-kind ${state.busy ? "disabled" : ""}>${Object.entries(projectKinds).map(([kind, label]) => `<option value="${kind}">${label}</option>`).join("")}</select></label>` : projectKinds[result?.projectKind] ? `<p class="gb-meta">Production destination · ${projectKinds[result.projectKind]}</p>` : ""}
      ${conflict && result.conflicts?.length ? `<ul class="gb-live-list">${result.conflicts.map((item) => `<li>${h(typeof item === "string" ? item : item.reason || "Storyboard changes overlap.")}</li>`).join("")}</ul>` : ""}
      ${result?.status === "update" && (changes?.removed?.length || changes?.reordered) ? `<p class="gb-callout">${changes.removed?.length ? `${changes.removed.length} ${changes.removed.length === 1 ? "placement will be removed" : "placements will be removed"}. ` : ""}${changes.reordered ? "Placement order will change." : ""}</p>` : ""}
      ${imported && previewReasons?.length ? `<details class="gb-details"><summary>${blocked ? "What’s missing for the rough cut?" : "Rough cut readiness"}</summary><ul class="gb-live-list">${previewReasons.map((reason) => `<li>${h(reason)}</li>`).join("")}</ul></details>` : ""}
      ${imported && !blocked ? '<p class="gb-meta" data-ready>Footage matches this cut. Open the storyboard to create a rough cut.</p>' : ""}
      ${renders.length ? `<details class="gb-render">
        <summary>Review a matching Director render</summary>
        <form data-footage>
          <label>Finished film<select name="render">${renders.map(movie => `<option value="${movie.id}">${h(movie.width)} × ${h(movie.height)} · ${h(movie.frames)} frames · ${h(new Date(movie.created).toLocaleString())}</option>`).join("")}</select></label>
          <video controls playsinline preload="metadata" aria-label="Matching Director render"></video>
          <p class="gb-meta">This copies the entire MP4, including sound, to the private GameBrain project and pins one trim per placement. The original storyboard stays available.</p>
          <button type="submit">Copy film and pin footage</button>
          <p role="status" data-pin-status></p>
        </form></details>` : ""}
      <div class="gb-actions">
        ${sendable ? `<button type="button" class="primary" data-publish ${state.busy ? "disabled" : ""}>Send to GameBrain</button>` : ""}
        ${result?.storyboardPath ? `<button type="button" class="${imported ? "primary" : ""}" data-open-storyboard>Open ${imported ? "GameBrain storyboard" : "current storyboard"}</button>` : ""}
        ${imported && latest ? '<button type="button" data-open-frozen-storyboard>Open frozen storyboard</button>' : ""}
        ${imported && result.projectPath ? '<button type="button" data-production>Production canvas</button>' : ""}
        <button type="button" data-check ${state?.busy ? "disabled" : ""}>${result || state?.error ? "Check again" : "Check GameBrain"}</button>
      </div>
      ${imported && result.receipt ? '<details class="gb-live-review" data-live-review><summary>Write a review note</summary><div data-review-form></div></details>' : ""}`;
    $("[data-check]", live).onclick = () => checkLive(snapshot, true);
    const footage = $("[data-footage]", live);
    if (footage) {
      const pick = footage.elements.render;
      const player = $("video", footage);
      const details = footage.closest("details");
      pick.onchange = () => { player.src = "/exports/" + pick.value + ".mp4"; };
      details.ontoggle = () => {
        if (details.open && !player.hasAttribute("src")) pick.onchange();
        if (!details.open) player.pause();
      };
      footage.onsubmit = async event => {
        event.preventDefault();
        if (state.busy) return;
        state.busy = true;
        player.pause();
        const status = $("[data-pin-status]", footage);
        const controls = [pick, $("button", footage), $("[data-check]", live)];
        controls.forEach(control => { control.disabled = true; });
        recordStatus(status, "Verifying the film and its frame boundaries…");
        try {
          const pinned = await api("pin-render", { sha256, render: pick.value,
            expectedVersion: result.latestStoryboardVersion, confirmed: true });
          if (pinned.status !== "imported") throw Error("Check the storyboard before retrying.");
          liveByDigest.set(sha256, {result: pinned});
          if (!signal.aborted && revision.value === sha256) {
            showLive(snapshot);
            query("[data-open-storyboard]")?.focus();
          }
        } catch (error) {
          recordStatus(status, error.message || "Check the latest version before retrying.", true);
        } finally {
          state.busy = false;
          controls.forEach(control => { control.disabled = false; });
        }
      };
    }
    const kind = $("[data-project-kind]", live);
    if (kind) {
      kind.value = pairingChoices.get(sha256) ?? "film";
      kind.onchange = () => pairingChoices.set(sha256, kind.value);
    }
    const send = $("[data-publish]", live);
    if (send) send.onclick = () => checkLive(snapshot, true, result, kind?.value);
    const enterStudio = (path) => async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await openStudio(path, sha256);
      } catch (error) {
        recordStatus($("[role=status]", live), error.message || "Couldn’t open the storyboard.", true);
      } finally {
        button.disabled = false;
      }
    };
    const enter = $("[data-open-storyboard]", live);
    if (enter) enter.onclick = enterStudio(result.latestStoryboardPath || result.storyboardPath);
    const openFrozen = $("[data-open-frozen-storyboard]", live);
    if (openFrozen) openFrozen.onclick = enterStudio(result.storyboardPath);
    const production = $("[data-production]", live);
    if (production) production.onclick = enterStudio(result.projectPath);
    if (imported && result.receipt) mountReview(snapshot, live, result, enterStudio);
  }

  async function checkLive(snapshot, focus = false, sending, projectKind) {
    const { sha256 } = snapshot;
    const previous = liveByDigest.get(sha256);
    if (previous?.busy) return;
    liveByDigest.set(sha256, { result: previous?.result, busy: true });
    if (revision.value === sha256) showLive(snapshot);
    try {
      const payload = { sha256 };
      if (sending?.storyboardVersion) payload.expectedVersion = sending.storyboardVersion;
      if (projectKind) payload.projectKind = projectKind;
      const result = await api(sending ? "publish" : "check", payload);
      if (result.ok === false) throw Error(result.error);
      liveByDigest.set(sha256, { result });
      if (result.recovered && revision.value === sha256 && !signal.aborted) {
        await refreshHistory(sha256);
        ctx.toast(`Recovered ${result.recovered} saved review ${result.recovered === 1 ? "note" : "notes"}.`);
      }
      if (sending && result.status === "imported") rememberHandoff(sha256);
    } catch (error) {
      liveByDigest.set(sha256, { error: error.message || "Couldn’t reach the private GameBrain workspace." });
    }
    if (revision.value === sha256 && !signal.aborted) {
      showLive(snapshot);
      if (focus) (query(sending ? "[data-open-storyboard]" : "[data-publish]") || query("[data-check]"))?.focus();
    }
  }

  function mountReview(snapshot, live, result, enterStudio) {
    const { receipt } = result;
    const { packet, sha256 } = snapshot;
    const details = $("[data-live-review]", live);
    const wrap = $("[data-review-form]", details);
    const placements = timing(packet.placements);
    const storageKey = `director:gamebrain-review:${board.id}:${sha256}`;
    const draft = reviewDrafts.get(sha256) ?? readSession(storageKey) ?? { placement: placements[0].placement, offset: "0", text: "", open: false };
    const requestedPlacement = reviewAnchor?.sha256 === sha256 && placements.find((item) => item.placement === reviewAnchor.placement);
    if (requestedPlacement) {
      if (!draft.touched) Object.assign(draft, { placement: requestedPlacement.placement, offset: "0" });
      draft.open = true;
      reviewAnchor = null;
    }
    reviewDrafts.set(sha256, draft);
    details.open = draft.open;
    const preserveDraft = () => {
      const { busy, ...saved } = draft;
      writeSession(storageKey, draft.touched ? saved : null);
    };
    details.ontoggle = () => { draft.open = details.open; preserveDraft(); };
    wrap.innerHTML = `<form class="gb-review-form">
      <label>Frozen placement<select name="placement">${placements.map((item, index) => `<option value="${h(item.placement)}">${index + 1}. ${h(item.title)} · frame ${item.start}</option>`).join("")}</select></label>
      <label>Frame offset<input name="offset" type="number" step="1" min="0" required></label>
      <p class="gb-meta" data-review-frame></p>
      <button type="button" data-open-shot hidden>Open this shot in GameBrain</button>
      <label>Review note<textarea name="text" rows="3" maxlength="${MAX_NOTE_TEXT}" required></textarea></label>
      <button type="submit">Save and return note</button>
      <p class="gb-message" data-review-message role="status"></p>
    </form>`;
    const form = $("form", wrap);
    const { placement, offset, text } = form.elements;
    const noteStatus = $("[data-review-message]", form);
    const anchorStatus = $("[data-review-frame]", form);
    const anchor = () => placements.find((item) => item.placement === placement.value);
    function updateAnchor() {
      const item = anchor();
      const openShot = $("[data-open-shot]", form);
      const row = result.placements?.find(p => p.placement === item.placement && p.shot === item.shot);
      openShot.hidden = !row?.nativeShotId;
      openShot.onclick = row?.nativeShotId ? enterStudio(result.storyboardPath + "#shot-" + row.nativeShotId) : null;
      offset.max = item.frames - 1;
      anchorStatus.textContent = offset.validity.valid ? `Source frame ${item.start + offset.valueAsNumber} · ${shortId(packet.revision)}` : `Use an offset from 0 to ${item.frames - 1}.`;
    }
    placement.value = draft.placement;
    text.value = draft.text;
    offset.value = draft.offset;
    updateAnchor();
    const enableReview = (disabled) => {
      for (const control of form.elements) control.disabled = disabled;
    };
    enableReview(Boolean(draft.busy));
    if (requestedPlacement) offset.focus();
    form.oninput = (event) => {
      if (event.target === placement) offset.value = "0";
      Object.assign(draft, { placement: placement.value, offset: offset.value, text: text.value, touched: true });
      updateAnchor();
      preserveDraft();
    };
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (draft.busy) return;
      if (!text.value.trim()) {
        recordStatus(noteStatus, "Write a review note before returning it.", true);
        text.focus();
        return;
      }
      const item = anchor();
      const payload = { sha256, receipt, placement: item.placement, shot: item.shot, offset: offset.valueAsNumber, text: text.value };
      const submission = JSON.stringify(payload);
      if (draft.pending?.submission !== submission) {
        draft.pending = { submission, note: `nt_${crypto.randomUUID().replaceAll("-", "")}` };
      }
      draft.touched = true;
      preserveDraft();
      draft.busy = true;
      enableReview(true);
      recordStatus(noteStatus, "Saving this note on the frozen placement…");
      try {
        const result = await api("review", { ...payload, note: draft.pending.note });
        if (result.ok === false) throw Error(result.error);
        if (signal.aborted) return;
        draft.text = "";
        delete draft.pending;
        draft.touched = false;
        draft.busy = false;
        preserveDraft();
        await refreshHistory(revision.value);
        recordStatus(noteMessage, result.duplicate ? `Already received at source frame ${result.frame}.` : `Review saved at source frame ${result.frame}.`);
        if (revision.value === sha256) fromRoot("[data-returned-note]").find((element) => element.dataset.returnedNote === result.note.note)?.focus();
      } catch (error) {
        if (form.isConnected) {
          recordStatus(noteStatus, error.message || "Couldn’t save the review note.", true);
        } else if (revision.value === sha256 && !signal.aborted) {
          draft.busy = false;
          showLive(snapshot);
          recordStatus(query("[data-review-message]"), error.message || "Couldn’t save the review note.", true);
        }
      } finally {
        draft.busy = false;
        enableReview(false);
      }
    };
  }

  function mountCoaching(snapshot, rows) {
    const panel = $("[data-coach]", frozen);
    if (!panel) return;
    const digest = snapshot.sha256;
    const draft = coachingDrafts.get(digest) ?? {
      placement: rows[0].placement, discipline: "editing", questions: new Map(), open: false,
    };
    coachingDrafts.set(digest, draft);
    panel.open = draft.open;
    panel.ontoggle = () => { draft.open = panel.open; };
    panel.innerHTML = `<summary>Draft a coaching question</summary>
      <form class="gb-review-form">
        <p class="gb-meta">Ask for a proposed viewing or listening check grounded in the frozen text. Open a draft in Director’s AI chat and choose when to send it.</p>
        <div class="gb-coach-choices">
          <label>Specialist<select name="discipline"><option value="editing">Editing</option><option value="sound">Sound</option><option value="photography">Cinematography</option><option value="art">Art direction</option><option value="continuity">Continuity</option><option value="gameplay">Gameplay</option></select></label>
          <label>Frozen placement<select name="placement">${rows.map((row, index) => `<option value="${h(row.placement)}">${index + 1}. ${h(row.title)}</option>`).join("")}</select></label>
        </div>
        <div class="gb-coach-context" data-coach-context></div>
        <label>Question<textarea data-coach-question name="question" rows="3" maxlength="500" required></textarea></label>
        <button type="submit" data-coach-send>Open chat draft</button>
        <p class="gb-message" role="status"></p>
      </form>`;
    const form = $("form", panel);
    const { discipline, placement, question } = form.elements;
    discipline.value = draft.discipline;
    placement.value = draft.placement;
    const key = () => `${discipline.value}:${placement.value}`;

    function context() {
      const index = rows.findIndex((row) => row.placement === placement.value);
      const row = rows[index];
      const latest = history.notes.findLast((note) => findNotePlacement(snapshot, note)?.index === index);
      const frameRange = row.end - row.start === 1 ? `frame ${row.start}` : `frames ${row.start}–${row.end - 1}`;
      return { index, row, latest, frameRange };
    }

    function refresh() {
      const { row, latest, frameRange } = context();
      $("[data-coach-context]", panel).innerHTML = `<p class="gb-meta">${h(shortId(snapshot.packet.revision))} · Source ${h(frameRange)} · ${EDIT_FPS} fps</p>
        <p><b>Approved picture</b> ${h(row.picture)}</p>${row.sound ? `<p><b>Approved sound</b> ${h(row.sound)}</p>` : ""}
        ${latest ? `<p><b>Latest review note</b> ${h(latest.text)}</p>` : ""}`;
      question.value = draft.questions.get(key()) ?? coachingQuestions[discipline.value];
    }

    form.oninput = (event) => {
      if (event.target === question) draft.questions.set(key(), question.value);
      else {
        draft.placement = placement.value;
        draft.discipline = discipline.value;
        refresh();
      }
    };
    form.onsubmit = async (event) => {
      event.preventDefault();
      const requested = question.value.trim();
      if (!requested) {
        recordStatus($("[role=status]", panel), "Add a question for the specialist.", true);
        question.focus();
        return;
      }
      const { index, row, latest, frameRange } = context();
      const kind = discipline.options[discipline.selectedIndex].text;
      const handoff = [
        `${kind} specialist. Suggest a practical check I can try and one thing to compare. Ground the proposal in the frozen text. Describe any picture or sound observation as something for me to verify.`,
        `Frozen revision ${snapshot.packet.revision} · Placement ${index + 1}, ${row.title} · Source ${frameRange} at ${EDIT_FPS} fps (zero-based).`,
        `Approved picture direction\n${row.picture}`,
        row.sound && `Approved sound or transition\n${row.sound}`,
        latest && `Latest review note at source frame ${row.start + latest.offset}\n${latest.text}`,
        `My question\n${requested}`,
      ].filter(Boolean).join("\n\n");
      closeModal();
      try {
        await ctx.coach(handoff);
      } catch (error) {
        ctx.toast(error.message || "Couldn’t open the coaching draft.");
      }
    };
    refresh();
  }

  function showRevision() {
    const snapshot = history.snapshots.find((record) => record.sha256 === revision.value);
    if (!snapshot) {
      frozen.replaceChildren();
      notes.replaceChildren();
      return;
    }
    const { packet } = snapshot;
    const rows = timing(packet.placements);
    const count = rows.at(-1).end;
    const current = snapshot.board_revision === board.revision;
    frozen.innerHTML = `<div class="gb-frozen-meta">
      <strong>Canvas revision ${h(snapshot.board_revision)}</strong><span>${h(packet.format)} · ${packet.placements.length} ${packet.placements.length === 1 ? "placement" : "placements"} · ${duration(count)}</span>
      ${current ? "" : '<p>Frozen before the current canvas revision.</p>'}
    </div>
    <button type="button" data-download>${icon("save")} Download exact JSON</button>
    <details class="gb-details"><summary>Snapshot details</summary>
      <p>Revision <code>${h(packet.revision)}</code></p><p>Sequence <code>${h(packet.sequence)}</code></p><p>SHA-256 <code>${h(snapshot.sha256)}</code></p>
      <ol class="gb-preview-list">${rows.map(({ start, end, title, picture, sound }, index) => `<li>
        <div class="gb-line"><strong>${index + 1}. ${h(title)}</strong><span>${end - start === 1 ? `Frame ${start}` : `Frames ${start}–${end - 1}`}</span></div>
        <p><b>Picture</b> ${h(picture)}</p>${sound ? `<p><b>Sound</b> ${h(sound)}</p>` : ""}
      </li>`).join("")}</ol>
    </details>
    <section class="gb-live" data-live aria-label="GameBrain storyboard"></section>
    ${ctx.coach ? '<details class="gb-live gb-coach" data-coach></details>' : ""}`;
    $("[data-download]", frozen).onclick = () => download(`director-${packet.sequence}-${packet.revision}.json`, snapshot.content);
    showLive(snapshot);
    mountCoaching(snapshot, rows);
    if (!liveByDigest.has(snapshot.sha256)) void checkLive(snapshot);

    const anchored = history.notes.flatMap((note) => {
      const anchor = findNotePlacement(snapshot, note);
      return anchor ? [{ note, anchor }] : [];
    });
    if (!anchored.length) {
      notes.innerHTML = '<p class="gb-meta">No notes on this revision yet.</p>';
      return;
    }
    notes.innerHTML = `<ol class="gb-note-list">${anchored.map(({ note, anchor }, index) => `<li class="gb-note">
      <div><strong tabindex="-1" data-returned-note="${h(note.note)}">Placement ${anchor.index + 1} · ${h(anchor.placement.title)}</strong><p class="gb-meta">Source frame ${anchor.frame} · Offset +${note.offset} · ${h(shortId(packet.revision))}</p></div>
      <blockquote>${h(note.text)}</blockquote>
      <details class="gb-details"><summary>Review anchor</summary><p>Placement <code>${h(note.placement)}</code></p><p>Storyboard <code>${h(note.storyboard)}</code> · version <code>${h(note.version)}</code>${note.review ? ` · review <code>${h(note.review)}</code>` : ""}</p></details>
      ${frameMap.has(anchor.localId) ? `<button type="button" data-jump="${index}">${current ? "Open canvas placement" : "Open current placement"}</button>` : '<p class="gb-meta">This placement is absent from the current canvas.</p>'}
    </li>`).join("")}</ol>`;
    for (const button of fromRoot("[data-jump]")) {
      button.onclick = async () => {
        const { localId } = anchored[Number(button.dataset.jump)].anchor;
        closeModal();
        try {
          await ctx.focusFrame(localId);
        } catch (error) {
          ctx.toast(error.message || "Couldn’t open the placement.");
        }
      };
    }
  }

  function renderHistory(preferredDigest) {
    const previous = preferredDigest || revision.value;
    revision.innerHTML = [...history.snapshots].reverse().map(({ packet, sha256 }, index) =>
      `<option value="${h(sha256)}">Cut ${history.snapshots.length-index} · ${h(packet.placements[0].title)} · ${h(packet.format)}</option>`).join("");
    if (history.snapshots.some((snapshot) => snapshot.sha256 === previous)) revision.value = previous;
    query("[data-revision-control]").hidden = !history.snapshots.length;
    showRevision();
  }

  async function refreshHistory(preferredDigest) {
    const request = ++historyRequest;
    try {
      const result = await api("history", undefined, "GET");
      if (request !== historyRequest || signal.aborted) return;
      history = result;
      retry.hidden = true;
      recordStatus(historyMessage, history.snapshots.length ? "" : "Your frozen sequences will appear here.");
      renderHistory(preferredDigest);
    } catch (error) {
      if (request !== historyRequest || signal.aborted) return;
      recordStatus(historyMessage, error.message || "Couldn’t load frozen revisions.", true);
      retry.hidden = false;
    }
  }

  retry.onclick = () => refreshHistory();
  revision.onchange = showRevision;
  void refreshHistory(reviewAnchor?.sha256 || (ctx.resume ? previousHandoff() : undefined)).then(() => {
    if (ctx.resume && !ctx.anchor && revision.value && !signal.aborted) revision.focus();
  });

  query("[data-note-form]").onsubmit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const input = $("input", form);
    const submit = $("button", form);
    const [file] = input.files;
    if (!file?.size || file.size > MAX_NOTE_BYTES) {
      recordStatus(noteMessage, `Choose a review JSON file up to ${MAX_NOTE_BYTES / 1024} KB.`, true);
      return;
    }
    submit.disabled = true;
    input.disabled = true;
    recordStatus(noteMessage, "Checking the frozen anchor…");
    try {
      const receipt = await api("receive", file.slice(0, file.size, "application/json"));
      if (signal.aborted) return;
      const note = JSON.parse(await file.text());
      await refreshHistory(note.sha256);
      form.reset();
      recordStatus(noteMessage, receipt.duplicate ? `Already received at source frame ${receipt.frame}.` : `Review saved at source frame ${receipt.frame}.`);
    } catch (error) {
      recordStatus(noteMessage, error.message || "Couldn’t import the review note.", true);
    } finally {
      submit.disabled = false;
      input.disabled = false;
    }
  };
  if (!draftForm) return;

  const selects = fromRoot("[data-pick]");
  const previewButton = query("[data-preview-button]");
  const selection = query("[data-selection]");
  const updateSelection = () => {
    const count = selects.filter((control) => control.checked).length;
    for (const control of selects) control.disabled = !control.checked && count >= MAX_PLACEMENTS;
    selection.textContent = `${count} of ${MAX_PLACEMENTS} selected`;
    previewButton.disabled = count === 0;
  };
  const invalidate = () => {
    preview.replaceChildren();
    preview.hidden = true;
    recordStatus(draftMessage, "");
  };
  draftForm.elements.format.value = draft.format;
  draftForm.oninput = (event) => {
    const input = event.target;
    if (input.name === "format") draft.format = input.value;
    const pick = $("[data-pick]", input.closest(".gb-placement") ?? draftForm);
    if (input.hasAttribute("data-pick")) {
      const entry = draft.entries.get(frames[Number(input.dataset.pick)].id);
      entry.selected = input.checked;
      const cues = query(`#${input.getAttribute("aria-controls")}`);
      cues.hidden = !input.checked;
      for (const control of $$("[data-cue], [data-copy-title]", cues)) control.disabled = !input.checked;
      updateSelection();
    }
    if (input.hasAttribute("data-cue")) draft.entries.get(frames[Number(pick.dataset.pick)].id)[input.dataset.cue] = input.value;
    writeSession(composeKey, { format: draft.format, entries: [...draft.entries] });
    invalidate();
  };
  for (const pick of selects) {
    const cues = query(`#${pick.getAttribute("aria-controls")}`);
    for (const control of $$("[data-cue], [data-copy-title]", cues)) control.disabled = !pick.checked;
    const copy = $("[data-copy-title]", cues);
    if (copy) copy.onclick = () => {
      const title = frames[Number(pick.dataset.pick)].title;
      const picture = $("[data-cue=picture]", cues);
      if (title.length > fieldLimits.picture) {
        recordStatus(draftMessage, `This title is longer than the ${fieldLimits.picture}-character picture direction limit. Write a shorter direction.`, true);
      } else {
        picture.value = title;
        picture.dispatchEvent(new Event("input", { bubbles: true }));
      }
      picture.focus();
    };
  }
  updateSelection();

  draftForm.onsubmit = (event) => {
    event.preventDefault();
    const placements = frames.flatMap(({ id }) => {
      const { selected, title, picture, sound } = draft.entries.get(id);
      return selected ? [{ id, title: title.trim(), picture: picture.trim(), sound: sound.trim() }] : [];
    });
    if (!placements.length || placements.length > MAX_PLACEMENTS || placements.some(({ title, picture }) => !title || !picture)) {
      recordStatus(draftMessage, "Select between 1 and 12 placements and give each an exchange title and picture direction.", true);
      return;
    }
    const proposal = { revision: board.revision, format: draft.format, placements };
    preview.innerHTML = draftPreview(proposal, frameMap);
    preview.hidden = false;
    $("[data-preview-heading]", preview).focus();
    const freeze = $("[data-freeze]", preview);
    freeze.onclick = async () => {
      freeze.disabled = true;
      const controls = Array.from(draftForm.elements);
      const disabled = controls.map((control) => control.disabled);
      for (const control of controls) control.disabled = true;
      recordStatus(draftMessage, "Freezing this sequence…");
      try {
        const result = await api("freeze", proposal);
        writeSession(composeKey, null);
        if (signal.aborted) return;
        await refreshHistory(result.sha256);
        invalidate();
        recordStatus(draftMessage, `Saved private revision ${shortId(result.packet.revision)}.`);
      } catch (error) {
        recordStatus(draftMessage, error.message || "Couldn’t freeze the sequence.", true);
      } finally {
        for (const [index, control] of controls.entries()) control.disabled = disabled[index];
        freeze.disabled = false;
        if (preview.hidden && !signal.aborted) previewButton.focus();
      }
    };
  };
}
