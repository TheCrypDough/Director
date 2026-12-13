import { $, guard, h, icon } from "./ui.js";

const craftFields = [
  "shot_size", "shot_type", "composition", "camera_angle", "movement",
  "lens", "lens_size", "lighting", "lighting_type", "time_of_day", "location",
];
const draftLabels = {
  shot_size: "Shot size", composition: "Composition", camera_angle: "Angle",
  movement: "Movement", lens: "Lens", lighting: "Lighting",
};

function shotRequest(shot) {
  const fields = ["id", "title", "film", "description", "notes", "tags", "clip_url", ...craftFields];
  return Object.fromEntries(fields.filter(key => shot[key]).map(key => [key, shot[key]]));
}

function draftFor(shot, skill) {
  const craft = Object.entries(draftLabels).flatMap(([key, label]) => {
    const value = Array.isArray(shot[key]) ? shot[key].join(" / ") : shot[key];
    return value ? [`${label} — ${String(value).slice(0, 90)}`] : [];
  });
  return [
    `Apply ${skill.title} to “${String(shot.title || "this shot").slice(0, 200)}”.`,
    craft.length ? craft.join(" · ") + "." : "",
    "Propose a concrete next step for the active project and say what to verify on the canvas.",
  ].filter(Boolean).join("\n");
}

export function mountShotGuide(parent, ctx, resolveShot, signal, { keepEditor, readEdits } = {}) {
  const shelf = document.createElement("details");
  shelf.className = "shot-guide";
  shelf.innerHTML = `<summary>${icon("book")}<span>Field guide for this shot</span></summary>
    <div class="shot-guide-body">
      <p class="shot-guide-status muted" role="status"></p>
      <div data-guide-results></div>
    </div>`;
  parent.append(shelf);
  const status = $(".shot-guide-status", shelf);
  const results = $("[data-guide-results]", shelf);
  let loadedSignature = null;
  let pending = false;

  async function load() {
    if (!shelf.open || pending || signal.aborted) return;
    const edits = readEdits?.() || {};
    const signature = JSON.stringify(edits);
    if (signature === loadedSignature) return;
    pending = true;
    loadedSignature = null;
    status.textContent = "Finding relevant passages and skills…";
    results.replaceChildren();
    try {
      const shot = {...await resolveShot(), ...edits};
      if (signal.aborted) return;
      const { references, skills, notice } = await ctx.api("/api/knowledge/relevance", {shot: shotRequest(shot)}, "POST", {signal});
      if (signal.aborted || !shelf.isConnected) return;

      const sources = references.slice(0, 3);
      const suggestions = skills.slice(0, 3);
      const otherEdition = skills.find(skill => skill.scope !== suggestions[0]?.scope);
      if (otherEdition && !suggestions.includes(otherEdition)) suggestions[2] = otherEdition;
      results.innerHTML = `<div class="shot-guide-columns">
        <section class="shot-guide-sources"><h3>Relevant passages</h3>
          ${sources.length ? `<ul>${sources.map(source => {
            const query = new URLSearchParams({document: source.document_id, line: source.line});
            const relation = source.match_type === "linked_evidence" ? "Linked evidence" :
              source.match_type === "linked_reference" ? "Linked reference" : "";
            return `<li><a href="#book?${h(query)}" target="_blank" rel="noopener" aria-description="Opens the source passage in a new tab">${h(source.title || source.document_title)}</a>
              ${source.excerpt ? `<p>${h(source.excerpt)}</p>` : ""}
              <small>${h([
                relation,
                source.title !== source.document_title ? source.document_title : source.collection?.replaceAll("_", " "),
                source.line ? `line ${source.line}` : "",
              ].filter(Boolean).join(" · "))}</small></li>`;
          }).join("")}</ul>` : '<p class="muted">No matching passages in your imported references.</p>'}
          <a class="shot-guide-index" href="#book" target="_blank" rel="noopener">Browse full Field guide ${icon("arrow")}</a>
        </section>
        <section class="shot-guide-skills"><h3>Production skills</h3>
          ${suggestions.length ? `<ul>${suggestions.map((skill, index) => `<li>
            <div><strong>${h(skill.title)}</strong><small>${skill.scope === "private" ? "Private edition" : "Bundled skill"}</small></div>
            ${skill.deliverable ? `<p>${h(skill.deliverable)}</p>` : ""}
            <button type="button" data-guide-skill="${index}" aria-label="Draft in AI chat using ${h(skill.title)} (${skill.scope === "private" ? "private" : "bundled"})">${icon("chat")} Draft in AI chat</button></li>`).join("")}</ul>` : '<p class="muted">No suggested skill for this shot.</p>'}
        </section>
      </div>${notice ? `<p class="muted shot-guide-notice">${h(notice)}</p>` : ""}`;
      status.textContent = "";
      const project = ctx.state.board;
      if (!project && suggestions.length) {
        status.textContent = "Create or restore a project in Projects to draft with a skill.";
      }
      for (const button of results.querySelectorAll("[data-guide-skill]")) {
        button.disabled = !project;
        button.onclick = guard(async () => {
          if (signal.aborted) return;
          if (ctx.state.board?.id !== project.id) throw Error("The active project changed. Reopen the shot guide to draft in it.");
          const skill = suggestions[Number(button.dataset.guideSkill)];
          const retain = keepEditor?.() ?? false;
          await ctx.openSkillDraft(project.id, {
            name: skill.scope === "private" ? skill.id : skill.name,
            message: draftFor({...shot, ...readEdits?.()}, skill),
            keepEditor: retain,
          });
          if (retain && !signal.aborted) status.textContent = `Draft added to ${project.title}. It will be ready in AI chat when you close the editor.`;
        });
      }
      loadedSignature = signature;
    } catch {
      if (signal.aborted || !shelf.isConnected) return;
      status.textContent = "Couldn’t load shot guidance.";
      results.innerHTML = '<button type="button" data-guide-retry>Try again</button>';
      $("[data-guide-retry]", results).onclick = load;
    } finally {
      pending = false;
      if (readEdits && signature !== JSON.stringify(readEdits())) void load();
    }
  }
  shelf.addEventListener("toggle", load, {signal});
  return shelf;
}
