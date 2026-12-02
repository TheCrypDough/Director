import { $, h, icon, guard } from "./ui.js";

const drafts = new Map();
const preferences = new Map();
const renderSeq = new WeakMap();
function mountChat(el, ctx, mode) {
  const b = ctx.state.board,
    endpoint = "/api/chat/" + b.id,
    rev = (renderSeq.get(el) || 0) + 1;
  renderSeq.set(el, rev);
  const title = mode === "floating" ? "Ask Director" : "AI chat";
  el.innerHTML = `<header class="panel-head"><h2>${title}</h2><button class="icon-btn shut" aria-label="Close chat">${icon("close")}</button></header><p class="chat-project">${h(b.title)}</p><div class="chat-history" role="log" aria-live="polite"></div><form class="chat-compose"><label class="sr" for="draft-${mode}">Message</label><textarea id="draft-${mode}" name="message" rows="3" maxlength="10000" placeholder="Ask about this sequence…">${h(drafts.get(b.id) || "")}</textarea><div class="row spread"><select name="host" aria-label="AI subscription host"><option value="codex">ChatGPT / Codex</option><option value="claude">Claude Code</option></select><button class="primary">Send</button></div><p class="hint">Send shares this conversation and canvas notes with your signed-in host.</p></form>`;
  const history = $(".chat-history", el),
    form = $("form", el);
  form.host.value = preferences.get(b.id) || "codex";
  form.host.onchange = () => preferences.set(b.id, form.host.value);
  form.message.oninput = () => drafts.set(b.id, form.message.value);
  const skill = document.createElement("select");
  skill.setAttribute("aria-label", "Production skill");
  skill.name = "skill";
  skill.append(new Option("No production skill", ""));
  form.prepend(skill);
  ctx
    .api("/api/chat-skills")
    .then((data) => {
      for (const name of data.skills) {
        skill.append(
          new Option(name.replace(/^director-/, "").replaceAll("-", " "), name),
        );
      }
      skill.value = ctx.state.activeSkill || "";
    })
    .catch(() => {
      skill.hidden = true;
    });
  skill.onchange = () => {
    ctx.state.activeSkill = skill.value;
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
    ctx.state.board.id === b.id;
  function paint(turns) {
    if (!current()) return;
    history.innerHTML = turns.length
      ? turns
          .map(
            (t) =>
              `<div class="chat-line"><strong>You</strong><p>${h(t.question)}</p></div><div class="chat-line reply"><strong>${t.host === "claude" ? "Claude" : "Codex"}</strong><p>${h(t.error || t.answer || "Working on your response…")}</p></div>`,
          )
          .join("")
      : `<p class="chat-empty">Ask about blocking, continuity, or how to connect the shots on this canvas.</p>`;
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
    const question = form.message.value.trim();
    if (!question) return;
    const btn = $("button", form);
    btn.disabled = true;
    try {
      const r = await ctx.api(endpoint, {
        question,
        host: form.host.value,
        skill: skill.value,
        confirm: true,
      });
      drafts.delete(b.id);
      form.message.value = "";
      paint(r.turns);
    } catch (err) {
      btn.disabled = false;
      throw err;
    }
  });
  refresh();
}

export { mountChat };
