import { $, $$, h, icon, guard } from "./ui.js";
import { useReplyInProduction } from "./production-reply.js";

const drafts = new Map();
const preferences = new Map();
const selectedSkills = new Map();
const renderSeq = new WeakMap();
const MAX_DRAFT_LENGTH = 10000;

function prepareSkillDraft(boardId, name, message) {
  const prior = drafts.get(boardId) || "";
  if (message && prior !== message && !prior.endsWith("\n\n" + message)) {
    const next = prior ? prior + "\n\n" + message : message;
    if (next.length > MAX_DRAFT_LENGTH) throw Error("Make some room in the AI chat draft before adding shot guidance.");
    drafts.set(boardId, next);
  }
  if (name !== undefined) selectedSkills.set(boardId, name);
}

// Keep unsent text in this tab only while visiting the local production editor.
export function carryChatDraft(boardId) {
  if (!boardId) return;
  const key = "director.studio.draft." + boardId;
  if (drafts.get(boardId)) {
    sessionStorage.setItem(key, JSON.stringify([drafts.get(boardId), selectedSkills.get(boardId)]));
  } else sessionStorage.removeItem(key);
}

export function resumeChatDraft(boardId) {
  if (!boardId) return;
  const key = "director.studio.draft." + boardId;
  const value = sessionStorage.getItem(key);
  if (!value) return;
  sessionStorage.removeItem(key);
  const [message, skill] = JSON.parse(value);
  if (!drafts.has(boardId) && typeof message === "string") prepareSkillDraft(boardId, skill, message);
}

function mountChat(el, ctx, mode) {
  const b = ctx.state.board,
    endpoint = "/api/chat/" + b.id,
    rev = (renderSeq.get(el) || 0) + 1;
  renderSeq.set(el, rev);
  const title = mode === "floating" ? "Ask Director" : "AI chat";
  el.innerHTML = `<header class="panel-head"><h2>${title}</h2><button class="icon-btn shut" aria-label="Close chat">${icon("close")}</button></header><p class="chat-project">${h(b.title)}</p><div class="chat-history" role="log" aria-live="polite"></div><form class="chat-compose"><label class="sr" for="draft-${mode}">Message</label><textarea id="draft-${mode}" name="message" rows="3" maxlength="${MAX_DRAFT_LENGTH}" placeholder="Ask about this sequence…">${h(drafts.get(b.id) || "")}</textarea><div class="row spread"><select name="host" aria-label="AI subscription host"><option value="codex">ChatGPT / Codex</option><option value="claude">Claude Code</option></select><button class="primary">Send</button></div><p class="hint">Send shares this conversation and canvas notes with your signed-in host.</p></form>`;
  const history = $(".chat-history", el),
    form = $("form", el);
  form.host.value = preferences.get(b.id) || "codex";
  form.host.onchange = () => {
    preferences.set(b.id, form.host.value);
    updateConsent();
  };
  form.message.oninput = () => drafts.set(b.id, form.message.value);
  form.message.ondragover = event => {
    if (event.dataTransfer.types.includes("application/x-director-pin")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  };
  form.message.ondrop = event => {
    const data = event.dataTransfer.getData("application/x-director-pin");
    if (!data) return;
    event.preventDefault();
    let ref;
    try { ref = JSON.parse(data); } catch { return; }
    const frame = b.frames.find(item => item.id === ref.frame);
    if (ref.board !== b.id || !frame) return;
    const draft = form.message.value;
    form.message.value = (draft + (draft ? "\n" : "") + frame.title).slice(0, form.message.maxLength);
    drafts.set(b.id, form.message.value);
    form.message.focus();
  };
  const skill = document.createElement("select");
  skill.setAttribute("aria-label", "Production skill");
  skill.name = "skill";
  skill.append(new Option("No production skill", ""));
  form.prepend(skill);
  const privateIds = new Set();
  const privateConsent = document.createElement("label");
  privateConsent.className = "hint";
  privateConsent.hidden = true;
  privateConsent.innerHTML = '<input type="checkbox"> Share this private skill’s instructions with the selected host';
  form.append(privateConsent);
  const consent = $("input", privateConsent);
  function updateConsent() {
    consent.checked = false;
    consent.required = privateIds.has(skill.value);
    privateConsent.hidden = !consent.required;
  }
  ctx
    .api("/api/chat-skills")
    .then((data) => {
      const bundled = document.createElement("optgroup");
      bundled.label = "Bundled skills";
      for (const name of data.skills) {
        bundled.append(
          new Option(name.replace(/^director-/, "").replaceAll("-", " "), name),
        );
      }
      skill.append(bundled);
      if (data.private_skills?.length) {
        const privateGroup = document.createElement("optgroup");
        privateGroup.label = "Private skills";
        for (const item of data.private_skills) {
          privateIds.add(item.id);
          privateGroup.append(new Option(item.title, item.id));
        }
        skill.append(privateGroup);
      }
      skill.value = selectedSkills.get(b.id) || "";
      updateConsent();
    })
    .catch(() => {
      skill.hidden = true;
    });
  skill.onchange = () => {
    selectedSkills.set(b.id, skill.value);
    updateConsent();
  };
  $(".shut", el).onclick = () => {
    if (mode === "floating") ctx.state.chatFloat = false;
    else ctx.state.left = "";
    ctx.sidebars();
  };
  const current = () =>
    renderSeq.get(el) === rev &&
    !el.hidden &&
    el.contains(history) &&
    ctx.state.board?.id === b.id;
  function paint(turns) {
    if (!current()) return;
    history.innerHTML = turns.length
      ? turns
          .map(
            (t, index) =>
              `<div class="chat-line"><strong>You</strong><p>${h(t.question)}</p></div><div class="chat-line reply"><strong>${t.host === "claude" ? "Claude" : "Codex"}</strong><p>${h(t.error || t.answer || "Working on your response…")}</p>${t.answer && !t.error ? `<button type="button" data-production-reply="${index}">Use in production</button>` : ""}</div>`,
          )
          .join("")
      : `<p class="chat-empty">Ask about blocking, continuity, or how to connect the shots on this canvas.</p>`;
    for (const button of $$("[data-production-reply]", history)) {
      button.onclick = guard(() => useReplyInProduction(ctx, b.id, turns[Number(button.dataset.productionReply)].answer));
    }
    history.scrollTop = history.scrollHeight;
    const pending = turns.some((t) => t.answer == null && t.error == null);
    $("button", form).disabled = pending;
    if (pending) setTimeout(refresh, 1200);
  }
  async function refresh() {
    if (!current()) return;
    try {
      paint((await ctx.api(endpoint)).turns);
    } catch (error) {
      if (current()) history.textContent = error.message;
    }
  }
  form.onsubmit = guard(async (e) => {
    e.preventDefault();
    const draft = form.message.value;
    const question = draft.trim();
    if (!question) return;
    if (selectedSkills.get(b.id) && !skill.value)
      throw Error("Wait for the selected skill to appear before sending.");
    const btn = $("button", form);
    btn.disabled = true;
    try {
      const r = await ctx.api(endpoint, {
        question,
        host: form.host.value,
        skill: skill.value,
        confirm: true,
        confirm_private_skill: consent.checked,
      });
      if (drafts.get(b.id) === draft) {
        drafts.delete(b.id);
        if (current()) form.message.value = "";
      }
      updateConsent();
      paint(r.turns);
    } catch (err) {
      btn.disabled = false;
      throw err;
    }
  });
  refresh();
}

export { mountChat, prepareSkillDraft };
