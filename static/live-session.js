import { $, h, modal, modalSignal, closeModal } from "./ui.js";
import { offerPeer, answerPeer } from "./live-peer.js";
import { mountLiveDeck } from "./live-deck.js";

const roles = ["viewer", "editor"];
const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const wireLimit = 4 * 1024 * 1024;
const waitingLimit = 5 * 60 * 1000;

async function thumbnail(data) {
  if (!/^data:image\/(jpeg|webp|png);base64,/.test(data) && !/^\/media\/shot-[a-f0-9]{20}$/.test(data))
    throw Error("Invalid image.");
  const image = new Image();
  image.src = data;
  await image.decode();
  const scale = Math.min(1, 800 / image.naturalWidth, 500 / image.naturalHeight);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const ctx = canvas.getContext("2d", {alpha: false});
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
  const url = canvas.toDataURL("image/jpeg", 0.82);
  canvas.width = canvas.height = 0;
  if (url.length > 600000) throw Error("Preview too large.");
  return url;
}

// Never forward a workspace object, media path or API response to the channel.
function projectForGuest(board, ids) {
  const frames = board.frames.map(frame => {
    const { title, duration, shot_size, film, attribution, license, source_url, license_url } = frame;
    const copy = { id: ids.get(frame.id), title, duration, shot_size, film, attribution, license, source_url, license_url };
    if (typeof frame.notes === "string") copy.notes = frame.notes;
    if (frame.image_id) copy.image_id = copy.id;
    return copy;
  });
  const packet = { title: board.title, revision: board.revision, frames };
  if (new Blob([JSON.stringify(packet)]).size > wireLimit)
    throw Error("This deck is too large for live review. Try a shorter sequence or omit notes.");
  return packet;
}

function validateUpdate({ board, role }) {
  if (!roles.includes(role) || !object(board) || typeof board.title !== "string" ||
      !Number.isSafeInteger(board.revision) || !Array.isArray(board.frames) || board.frames.length > 200)
    return false;
  const ids = new Set();
  for (const frame of board.frames) {
    if (!object(frame) || typeof frame.id !== "string" || ids.has(frame.id) ||
        typeof frame.title !== "string" || (frame.image_id && frame.image_id !== frame.id) ||
        (frame.duration !== null && !Number.isFinite(frame.duration))) return false;
    ids.add(frame.id);
    for (const key of ["notes", "shot_size", "film", "attribution", "license", "source_url", "license_url"])
      if (frame[key] != null && typeof frame[key] !== "string") return false;
  }
  return true;
}

function codeField(title) {
  return `<label>${title}<textarea rows="2" readonly spellcheck="false" data-code></textarea></label>
    <div class="row"><button type="button" data-copy>Copy code</button><output data-copied></output></div>`;
}

function showCode(box, code) {
  const field = $("[data-code]", box);
  field.value = code;
  field.onclick = () => field.select();
  $("[data-copy]", box).onclick = async () => {
    const message = $("[data-copied]", box);
    try {
      await navigator.clipboard.writeText(code);
      message.textContent = "Copied.";
    } catch {
      field.focus();
      field.select();
      message.textContent = "Use your keyboard to copy the selected code.";
    }
  };
}

export function liveSession(ctx, board) {
  const box = modal("Live review", `
    <div class="live-session stack">
      <div data-setup class="stack">
        <p>Work with one other person on your local network. Both of you need Director open. Exchange codes privately with someone you trust. Codes contain network connection details.</p>
        <div class="row"><button type="button" data-host ${board?.frames.length ? "" : "disabled"}>Invite a collaborator</button>
          <button type="button" data-join>Join a review</button></div>
        ${board?.frames.length ? "" : "<p>Pin a shot to host a review. You can join without a project.</p>"}
      </div>
      <output data-live-status aria-live="polite"></output>
      <div data-controls class="row" hidden></div>
      <div data-deck></div>
    </div>`, true);
  const root = $(".live-session", box);
  const setup = $("[data-setup]", root);
  const status = $("[data-live-status]", root);
  const controls = $("[data-controls]", root);
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const call = (name, body) => ctx.api("/api/live/" + name, body, "POST", { signal });
  const deck = mountLiveDeck($("[data-deck]", root), { onEdit });
  let hosting = false, connected = false, busy = false, role = "viewer";
  let channel, permission, current, pending, expiry, interval;
  const keys = new Map();
  const ids = new Map();
  const previews = new Map();
  let checking = false, hostReady = false, useLocal = false, receivedBoard = false;
  const localKeys = new Set();

  function finish(reason) {
    if (signal.aborted) return;
    clearTimeout(expiry);
    clearInterval(interval);
    lifetime.abort();
    channel?.close();
    pending?.reject(Error("The review ended."));
    pending = null;
    previews.clear();
    deck.clear();
    setup.replaceChildren();
    setup.hidden = true;
    controls.hidden = false;
    controls.innerHTML = '<button type="button" data-done>Done</button>';
    $("[data-done]", controls).onclick = closeModal;
    status.textContent = reason;
    if (hosting && ctx.state.page === "canvas" && ctx.state.board?.id === board.id) {
      // The review can end after another window edits or archives the project.
      // Refresh the canvas beneath the dialog without selecting a different tab.
      ctx.updateBoards().then(() => {
        if (ctx.state.page === "canvas") return ctx.route();
      }).catch(() => {
        if (status.isConnected) status.textContent += " Reload Director to see the latest project.";
      });
    }
  }
  modalSignal(root).addEventListener("abort", () => finish("Review closed."), { once: true });
  window.addEventListener("pagehide", () => finish("Review closed."), { signal });
  window.addEventListener("hashchange", () => finish("Review closed."), { signal });

  function fail() {
    finish("The review disconnected. Create a new invitation to reconnect.");
  }
  function bind(button, action) {
    button.onclick = async () => {
      button.disabled = true;
      status.textContent = "";
      try {
        await action();
      } catch (error) {
        if (!signal.aborted) {
          if (channel) finish(error.message);
          else status.textContent = error.message;
        }
      } finally {
        button.disabled = false;
      }
    };
  }
  function timeout() {
    expiry = setTimeout(() => finish("The invitation expired. Start a new review."), waitingLimit);
  }
  const handlers = { signal, onOpen, onMessage, onClose: fail };

  $("[data-join]", setup).onclick = () => {
    setup.innerHTML = `<label>Invitation code<textarea data-offer rows="3" spellcheck="false"></textarea></label>
      <label class="live-choice"><input type="checkbox" data-use-local>Show identical references from my own library</label>
      <p>Matching runs on this device. The host receives no match results or local images.</p>
      <div class="row"><button type="button" class="primary" data-answer>Create reply</button></div>`;
    bind($("[data-answer]", setup), async () => {
      const code = $("[data-offer]", setup).value.trim();
      useLocal = $("[data-use-local]", setup).checked;
      status.textContent = "Preparing your reply…";
      channel = await answerPeer(code, handlers);
      if (signal.aborted) return channel.close();
      timeout();
      setup.innerHTML = `<p>Send this reply to the host. Keep this window open while they connect.</p>${codeField("Reply code")}`;
      showCode(setup, channel.code);
      status.textContent = "Waiting for the host…";
    });
  };

  $("[data-host]", setup).onclick = () => {
    hosting = true;
    setup.innerHTML = `<p>Review <strong>${h(board.title)}</strong>. Share the project title, shot captions, sequence, timing and credits. Closing the review stops access. Saved edits will remain.</p>
      <label>Guest access<select data-role><option value="viewer">Viewer</option><option value="editor">Editor</option></select></label>
      <p>Editors can change captions, timing, order and any notes you include. Edits save to your project immediately.</p>
      <label class="live-choice"><input type="checkbox" data-notes>Include frame notes and text cards</label>
      <label class="live-choice"><input type="checkbox" data-images>Include eligible credited thumbnails</label>
      <label class="live-choice"><input type="checkbox" data-match>Let the guest match other frames against their library</label>
      <p>Matching sends a one-session fingerprint for each remaining image. Your guest can identify an exact copy they already have.</p>
      <p>Only include content you can share. ShotDeck images, original videos, chat and motion prompts stay local. Your guest can retain anything they see.</p>
      <div class="row"><button type="button" class="primary" data-prepare>Create invitation</button></div>`;
    bind($("[data-prepare]", setup), async () => {
      const roleChoice = $("[data-role]", setup).value;
      permission = {board_id: board.id, include_notes: $("[data-notes]", setup).checked, images: $("[data-images]", setup).checked};
      if ($("[data-match]", setup).checked) permission.match_salt = crypto.randomUUID().replaceAll("-", "");
      const frozen = setup.querySelectorAll("input,select");
      frozen.forEach(field => field.disabled = true);
      try {
        current = await call("board", permission);
        if (!current.frames.length) throw Error("Include text cards or pin a shot first.");
        if (current.revision !== board.revision) throw Error("The canvas has changed. Reload Director before sharing.");
        role = roleChoice;
        ids.clear();
        keys.clear();
        previews.clear();
        for (const frame of current.frames) {
          const id = crypto.randomUUID();
          keys.set(id, frame.id);
          ids.set(frame.id, id);
        }
        const preview = projectForGuest(current, ids);
        const pictures = current.frames.filter(frame => frame.image_id);
        for (const frame of pictures) {
          status.textContent = `Preparing preview ${previews.size + 1} of ${pictures.length}…`;
          const {data_url} = await call("image", {board_id: board.id, revision: current.revision, frame_id: frame.id});
          const image = await thumbnail(data_url);
          if (signal.aborted) return;
          previews.set(ids.get(frame.id), image);
        }
        status.textContent = "Preparing an invitation…";
        channel = await offerPeer(handlers);
        if (signal.aborted) return channel.close();
        timeout();
        setup.innerHTML = `<p><strong>${role === "editor" ? "Editor" : "Viewer"}</strong> · ${current.frames.length} cards · ${current.frames.filter(f => f.image_id).length} eligible thumbnails · ${permission.include_notes ? "Notes included" : "Notes hidden"}</p>
          <p>Send the invitation privately. Your guest opens Canvas, chooses Live review and then Join a review. Check the reply came from your guest before you connect.</p>
          ${codeField("Invitation code")}
          <label>Guest reply<textarea data-reply rows="2" spellcheck="false"></textarea></label>
          <div class="row"><button type="button" class="primary" data-connect>Connect guest</button></div>`;
        showCode(setup, channel.code);
        deck.update(preview, "viewer");
        for (const [id, image] of previews) deck.image(id, image);
        status.textContent = "Check the sequence below before connecting. Invitation expires in five minutes.";
        bind($("[data-connect]", setup), async () => {
          const answer = $("[data-reply]", setup).value.trim();
          if (!answer) {
            status.textContent = "Paste the guest reply first.";
            return;
          }
          if (!await unchanged()) return;
          status.textContent = "Connecting…";
          try {
            await channel.accept(answer);
            if (!connected) setup.innerHTML = "<p>Waiting for the direct connection…</p>";
          } catch (error) {
            if (!signal.aborted) status.textContent = error.message;
          }
        });
      } finally {
        frozen.forEach(field => field.disabled = false);
      }
    });
  };

  async function unchanged() {
    const latest = await call("board", permission);
    if (signal.aborted) return false;
    if (JSON.stringify(latest) !== JSON.stringify(current)) {
      finish("The project or its sharing permissions changed outside this review. Check the canvas before inviting again.");
      return false;
    }
    return true;
  }

  function publish() {
    const snapshot = projectForGuest(current, ids);
    // Only the host sees its pinned local images unconditionally. Never
    // serialize this copy or its local image map to the guest.
    const local = structuredClone(snapshot);
    for (const frame of local.frames) {
      if (frame.duration !== null) frame.image_id = frame.id;
    }
    deck.update(local, "editor");
    const message = {type: "board", board: snapshot, role};
    if (permission.match_salt) {
      message.salt = permission.match_salt;
      message.fingerprints = current.frames.map(frame => frame.image_id ? null : frame.match_key || null);
    }
    return channel.send(message);
  }

  async function showHostImages() {
    for (const frame of board.frames) {
      const id = ids.get(frame.id);
      if (!id || previews.has(id) || !frame.shot_id) continue;
      if (signal.aborted) return;
      try {
        const local = await thumbnail("/media/" + frame.shot_id);
        if (!signal.aborted) deck.image(id, local);
      } catch { /* Keep the caption available when the local source is missing. */ }
    }
  }

  function onOpen() {
    if (signal.aborted) return;
    connected = true;
    clearTimeout(expiry);
    setup.replaceChildren();
    setup.hidden = true;
    controls.hidden = false;
    controls.innerHTML = '<button data-end type="button">End review</button>';
    $("[data-end]", controls).onclick = () => finish("Review ended.");
    if (!hosting) {
      status.textContent = "Connected. Waiting for the sequence…";
      return;
    }
    status.textContent = "Connected. Changes save to your canvas. You see your own images, even when the guest has only captions.";
    const access = document.createElement("label");
    access.innerHTML = 'Guest access <select><option value="viewer">Viewer</option><option value="editor">Editor</option></select>';
    const select = $("select", access);
    select.disabled = true;
    select.value = role;
    select.onchange = () => {
      role = select.value;
      publish().catch(fail);
    };
    controls.prepend(access);
    startHost(select).catch(fail);
  }

  async function startHost(select) {
    if (!await unchanged()) return;
    await publish();
    if (signal.aborted) return;
    hostReady = true;
    void showHostImages();
    select.disabled = false;
    interval = setInterval(async () => {
      if (busy || checking) return;
      checking = true;
      const last = current;
      try {
        const latest = await call("board", permission);
        if (!busy && last === current && JSON.stringify(latest) !== JSON.stringify(current))
          finish("The deck changed outside this review. Check your canvas and start a new session.");
      } catch {
        finish("This deck is no longer available for review.");
      } finally {
        checking = false;
      }
    }, 4000);
    for (const [key, data] of previews) {
      if (signal.aborted) return;
      await channel.send({type: "image", key, data});
    }
  }

  async function onEdit(edit) {
    if (!connected || signal.aborted) throw Error("Connect before editing.");
    if (hosting) return save(edit);
    if (role !== "editor" || pending) throw Error("Editing is unavailable.");
    return new Promise((resolve, reject) => {
      const request = crypto.randomUUID();
      const timer = setTimeout(() => finish("No confirmation from the host. Check the saved sequence with them."), 20000);
      pending = { request, resolve: () => { clearTimeout(timer); resolve(); }, reject: e => { clearTimeout(timer); reject(e); } };
      channel.send({type: "edit", request, edit}).catch(fail);
    });
  }

  async function save(edit) {
    if (!hostReady || busy || !object(edit) || !keys.has(edit.frame_id) || edit.revision !== current.revision)
      throw Error("The sequence changed. Check the latest revision and try again.");
    busy = true;
    try {
      const { board: saved } = await call("edit", {
        board_id: board.id, revision: current.revision, include_notes: permission.include_notes,
        frame_id: keys.get(edit.frame_id), changes: edit.changes,
      });
      ctx.rememberBoard(saved);
      const next = await call("board", permission);
      if (signal.aborted) return;
      if (next.revision !== saved.revision || next.frames.length !== current.frames.length ||
          next.frames.some(f => !ids.has(f.id))) {
        finish("The deck changed in another window. Reopen the review.");
        return;
      }
      current = next;
      await publish();
      if (ctx.state.page === "canvas" && ctx.state.board?.id === board.id) await ctx.route();
      else await ctx.sidebars();
    } finally {
      busy = false;
    }
  }

  // Resolve the first snapshot once, on this guest's loopback service. This
  // function has no return channel to the host and never echoes local IDs.
  async function matchLocal(salt, wanted) {
    if (!wanted.length) return;
    try {
      const {matches} = await call("matches", {match_salt: salt, keys: [...new Set(wanted.map(x => x.key))]});
      for (const {id, key} of wanted) {
        if (signal.aborted) return;
        const localId = matches[key];
        if (!localId) continue;
        const data = await thumbnail("/media/" + localId);
        if (!signal.aborted) deck.image(id, data);
      }
    } catch {
      if (!signal.aborted) status.textContent = "Connected. Some local references could not be loaded.";
    }
  }

  async function receive(message) {
    if (!connected || signal.aborted || !object(message)) return;
    if (hosting) {
      if (message.type !== "edit" || typeof message.request !== "string" || message.request.length > 64) return;
      let ok = false;
      if (role === "editor") {
        try {
          await save(message.edit);
          ok = true;
        } catch { /* Return no owner API error details to a peer. */ }
      }
      if (!signal.aborted) await channel.send({type: "result", request: message.request, ok});
      return;
    }
    if (message.type === "board" && validateUpdate(message)) {
      role = message.role;
      status.textContent = role === "editor" ? "Editor access. Your changes save to the host’s canvas." : "Viewer access. The host controls editing.";
      const wanted = [];
      if (!receivedBoard && useLocal && typeof message.salt === "string" && /^[a-f0-9]{32}$/.test(message.salt)
          && Array.isArray(message.fingerprints) && message.fingerprints.length === message.board.frames.length) {
        message.board.frames.forEach((frame, i) => {
          const key = message.fingerprints[i];
          if (!frame.image_id && typeof key === "string" && /^[a-f0-9]{64}$/.test(key)) {
            wanted.push({id: frame.id, key});
            localKeys.add(frame.id);
          }
        });
      }
      receivedBoard = true;
      for (const frame of message.board.frames) if (localKeys.has(frame.id)) frame.image_id = frame.id;
      deck.update(message.board, role);
      void matchLocal(message.salt, wanted);
    } else if (message.type === "image" && typeof message.key === "string" &&
        !localKeys.has(message.key) && typeof message.data === "string" && message.data.length <= 600000 &&
        /^data:image\/jpeg;base64,[a-zA-Z0-9+/]+=*$/.test(message.data)) {
      deck.image(message.key, message.data);
    } else if (message.type === "result" && pending && message.request === pending.request) {
      const awaiting = pending;
      pending = null;
      if (message.ok === true) awaiting.resolve();
      else awaiting.reject(Error("The host could not save this edit. Check access and the latest revision."));
    }
  }

  function onMessage(message) {
    receive(message).catch(fail);
  }
}
