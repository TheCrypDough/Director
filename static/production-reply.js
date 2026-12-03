import { $, closeModal, modal } from "./ui.js";

export async function useReplyInProduction(ctx, boardId, reply) {
  const path = "/api/studio/boards/" + encodeURIComponent(boardId);
  const { board } = await ctx.api(path);
  if (ctx.state.board?.id !== boardId) return;

  const panel = modal("Use in production", `
    <form class="stack">
      <p>Edit the text that will be saved to this project.</p>
      <label>Save to<select name="destination"></select></label>
      <label>Reviewed text<textarea name="reviewed" rows="10" required></textarea></label>
      <p role="alert" hidden></p>
      <button class="primary">Save and open Production</button>
    </form>
  `);
  const form = $("form", panel);
  const destination = form.elements.destination;
  const reviewed = form.elements.reviewed;
  const submit = $("button", form);
  const error = $("[role='alert']", form);

  const targets = [{ label: "Director’s brief", text: board.notes }];
  for (const [index, frame] of board.frames.entries()) {
    if (frame.type === "note") continue;
    targets.push({ index, label: `Shot ${index + 1} · ${frame.title || "Untitled shot"} · Motion prompt`, text: frame.prompt });
  }
  const previews = targets.map(({ text }) => [text, reply].filter(Boolean).join("\n\n"));
  targets.forEach(({ label }, index) => destination.add(new Option(label, String(index))));
  const showPreview = () => { reviewed.value = previews[Number(destination.value)]; };
  reviewed.oninput = () => { previews[Number(destination.value)] = reviewed.value; };
  destination.onchange = showPreview;
  showPreview();

  form.onsubmit = async (event) => {
    event.preventDefault();
    error.hidden = true;
    if (ctx.state.board?.id !== boardId) {
      error.textContent = "Return to this project to save the reviewed text.";
      error.hidden = false;
      return;
    }
    const target = Number(destination.value);
    const text = previews[target];
    if (!text.trim()) {
      error.textContent = "Enter the text to use in production.";
      error.hidden = false;
      reviewed.focus();
      return;
    }
    const { index } = targets[target];
    const proposed = { ...board };
    if (index === undefined) proposed.notes = text;
    else proposed.frames = board.frames.map((frame, position) => position === index ? { ...frame, prompt: text } : frame);

    submit.disabled = destination.disabled = reviewed.readOnly = true;
    try {
      const { board: saved } = await ctx.api(path, { board: proposed, expected_revision: board.revision }, "PUT");
      if (ctx.state.board?.id !== boardId) return;
      if (ctx.state.board.revision <= saved.revision) ctx.state.board = saved;
      if (form.isConnected && form.closest("dialog").open) {
        closeModal();
        ctx.go("film");
      }
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      submit.disabled = destination.disabled = reviewed.readOnly = false;
    }
  };
}
