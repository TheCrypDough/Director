import { download, modalSignal, slug } from "./ui.js";

async function loadStill(shot, signal) {
  const response = await fetch(`/media/${encodeURIComponent(shot.id)}`, { signal, redirect: "error" });
  const type = response.headers.get("Content-Type")?.split(";")[0];
  if (!response.ok || !["image/jpeg", "image/png", "image/webp"].includes(type))
    throw Error(`The local still for “${shot.title || shot.id}” is unavailable.`);
  return response.blob();
}

export async function downloadPresentation(status, load, { includeNotes = true, isCurrent = () => true } = {}) {
  const controller = new AbortController();
  const { signal } = controller;
  const dialog = status.closest("dialog");
  const lifetime = modalSignal(status);
  const cancel = () => controller.abort();
  if (lifetime.aborted || !dialog.open || !isCurrent()) return;
  lifetime.addEventListener("abort", cancel, { signal });
  dialog.addEventListener("cancel", cancel, { signal });
  window.addEventListener("hashchange", cancel, { signal });
  window.addEventListener("pagehide", cancel, { signal });

  const current = () => !signal.aborted && dialog.open && status.isConnected && isCurrent();
  status.textContent = "Preparing presentation PDF…";
  try {
    const { board, shots } = await load(signal);
    if (!current()) return;
    const { presentationPdf } = await import("./presentation-pdf.js");
    if (!current()) return;
    const pdf = await presentationPdf(board, shots, {
      includeNotes, signal, loadImage: loadStill,
      onProgress(done, total) {
        if (!current()) return cancel();
        status.textContent = `Preparing presentation PDF… ${done} of ${total} pages`;
      },
    });
    if (!current()) return;
    download(`${slug(board.title)}.pdf`, pdf, "application/pdf");
    status.textContent = "Presentation PDF downloaded.";
  } catch (error) {
    if (current()) status.textContent = error.message || "Could not prepare the presentation PDF.";
  } finally {
    if (!current() && !lifetime.aborted && dialog.open && status.isConnected)
      status.textContent = "Presentation export canceled.";
    cancel();
  }
}
