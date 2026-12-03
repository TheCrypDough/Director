import { $, $$, h, modal, file64 } from "./ui.js";
import { dragShot } from "./canvas-dock.js";

const formats = new Set(["image/jpeg", "image/png", "image/webp"]);

function openVisualSearch(ctx, collection, inspect, selectedShot) {
  const upload = selectedShot ? "" : `<form class="stack visual-query">
    <label>Reference image<input type="file" name="reference" accept="image/jpeg,image/png,image/webp" required></label>
    <button class="primary">Find matches</button>
  </form>`;
  const box = modal(
    "Visual matches",
    `<p class="muted">${selectedShot ? h(selectedShot.title) + " · " : ""}Compares color and the arrangement of light and dark across the frame.</p>
     ${upload}<p role="status" data-visual-status></p><div class="study-grid" data-visual-results></div>`,
    true,
  );
  const status = $("[data-visual-status]", box);
  const results = $("[data-visual-results]", box);
  const form = $("form", box);

  async function search(reference) {
    results.replaceChildren();
    status.textContent = "Comparing stills locally…";
    try {
      const {shots, total, skipped} = await ctx.api("/api/visual-search", {...reference, collection, limit: 24});
      if (!box.isConnected || !box.closest("dialog")?.open) return;
      status.textContent = !shots.length
        ? "No matching images in this collection."
        : `${shots.length < total ? `Showing ${shots.length} of ${total} matches` : `${total} ${total === 1 ? "match" : "matches"}`}${skipped ? ` · ${skipped} unreadable images skipped` : ""}`;
      results.innerHTML = shots.map((shot, index) => `<button class="study-card" type="button" data-match="${index}">
        <img src="${h(shot.thumbnail_url)}" alt="" loading="lazy" draggable="false">
        <span><strong>${h(shot.subject_title ?? shot.title)}</strong>
        <small>${h(shot.shot_size || "Shot type unclassified")}</small></span>
      </button>`).join("");
      for (const button of $$("[data-match]", results)) {
        const index = Number(button.dataset.match);
        const shot = shots[index];
        dragShot(button, shot.id);
        button.onclick = () => inspect(shot, shots, index);
      }
    } catch (error) {
      status.textContent = error.message || "Could not compare these stills.";
    }
  }

  if (selectedShot) return search({shot_id: selectedShot.id});
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = $("button", form);
    if (submit.disabled) return;
    const file = form.elements.reference.files[0];
    if (!file || !formats.has(file.type) || file.size > 16 * 1024 * 1024) {
      status.textContent = "Choose a JPEG, PNG or WebP image up to 16 MiB.";
      return;
    }
    submit.disabled = true;
    try {
      await search({image_base64: await file64(file)});
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
}

export { openVisualSearch };
