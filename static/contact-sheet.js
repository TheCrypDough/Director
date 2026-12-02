import { $, download, h, slug } from "./ui.js";

function renderContactSheet(board, shots, options, preview) {
  const { columns, orientation, includeNotes } = options;
  const lookup = new Map(shots.map(shot => [shot.id, shot]));
  const frames = board.frames.filter(frame => includeNotes || frame.shot_id);
  const cards = frames.map((frame, index) => {
    const shot = lookup.get(frame.shot_id);
    const image = shot ? `<img alt="" src="${h(shot.data_url)}">` : "";
    const notes = includeNotes && frame.notes ? `<p class="notes">${h(frame.notes)}</p>` : "";
    const film = shot?.film ? `${h(shot.film)} · ` : "";
    const credits = shot ? [shot.attribution, shot.license, shot.source_url, shot.license_url].filter(Boolean) : [];
    return `<article>${image}<h2>${index + 1}. ${h(frame.title)}</h2>${notes}
      ${shot ? `<p>${film}${h(frame.duration)} seconds</p>` : ""}
      ${credits.length ? `<small class="credits">${credits.map(h).join("<br>")}</small>` : ""}</article>`;
  }).join("");
  const boardNotes = includeNotes && board.notes ? `<p class="notes">${h(board.notes)}</p>` : "";
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>${h(board.title)}</title>
<style>
  @page { size: ${orientation}; margin: 12mm; }
  body { max-width: 70rem; margin: 2rem auto; padding: 0 1.5rem; font: 15px/1.4 system-ui; color: #181818; }
  header { margin-block-end: 1rem; }
  h1, h2, p, small { overflow-wrap: anywhere; }
  h1 { margin: 0 0 .4rem; font-size: 1.65em; }
  h2 { margin: .4rem 0 .2rem; font-size: 1.12em; }
  p { margin: .25rem 0; }
  main { display: grid; grid-template-columns: repeat(${columns}, minmax(0, 1fr)); gap: 1rem; }
  img { display: block; width: 100%; max-height: 65vh; object-fit: contain; object-position: left center; }
  article { break-inside: avoid; padding-bottom: .65rem; border-bottom: 1px solid #ccc; }
  .notes { white-space: pre-wrap; }
  .credits { display: block; margin-top: .3rem; }
  .print-tools { display: flex; gap: .8rem; align-items: center; margin-bottom: 1rem; }
  button { font: inherit; padding: .4em .7em; }
  @media screen and (max-width: 42rem) { main { grid-template-columns: 1fr; } }
  @media print {
    body { max-width: none; margin: 0; padding: 0; font-size: 10pt; }
    header { break-after: avoid; }
    img { max-height: ${orientation === "landscape" ? "100mm" : "145mm"}; }
    .print-tools { display: none; }
  }
</style></head><body>
${preview ? '<div class="print-tools"><button type="button" disabled>Print contact sheet</button><output>Loading images…</output></div>' : ""}
<header><h1>${h(board.title)}</h1>${boardNotes}</header>
<main>${cards || '<p>No frames to print.</p>'}</main></body></html>`;
}

export function mountContactSheet(group, board, loadPack) {
  group.innerHTML = `<legend>Contact sheet</legend><div class="stack">
    <div class="form-grid">
      <label>Columns<select name="columns"><option value="1">1</option><option value="2" selected>2</option><option value="3">3</option><option value="4">4</option></select></label>
      <label>Paper orientation<select name="orientation"><option value="portrait">Portrait</option><option value="landscape">Landscape</option></select></label>
    </div>
    <div class="row"><input type="checkbox" id="contact-sheet-notes" checked><label for="contact-sheet-notes">Include project and frame notes</label></div>
    <div class="row"><button type="button" data-save-sheet>Printable contact sheet (HTML / PDF)</button><button type="button" data-preview-sheet>Open print preview</button></div>
    <output></output>
  </div>`;
  const options = () => ({
    columns: $("[name=columns]", group).selectedIndex + 1,
    orientation: $("[name=orientation]", group).value === "landscape" ? "landscape" : "portrait",
    includeNotes: $("#contact-sheet-notes", group).checked,
  });
  const save = $("[data-save-sheet]", group);
  const openPreview = $("[data-preview-sheet]", group);
  const status = $("output", group);

  async function prepare(preview) {
    const selected = options();
    save.disabled = openPreview.disabled = true;
    status.textContent = "Preparing contact sheet…";
    try {
      const { shots } = await loadPack();
      const html = renderContactSheet(board, shots, selected, Boolean(preview));
      if (!preview) {
        download(slug(board.title) + ".html", html, "text/html");
        status.textContent = "Open the downloaded sheet and print to PDF.";
        return;
      }
      if (preview.closed) {
        status.textContent = "Print preview closed.";
        return;
      }
      const doc = preview.document;
      doc.open();
      doc.write(html);
      doc.close();
      const print = $(".print-tools button", doc);
      const printStatus = $(".print-tools output", doc);
      await Promise.allSettled(Array.from(doc.images, image => image.decode()));
      print.onclick = () => preview.print();
      print.disabled = false;
      printStatus.textContent = Array.from(doc.images).some(image => !image.naturalWidth)
        ? "Some images could not be displayed."
        : "Use your browser’s print dialog to choose a printer or save as PDF.";
      status.textContent = "Contact sheet opened in a new tab.";
    } catch (error) {
      if (preview && !preview.closed) preview.close();
      status.textContent = error.message || "Could not prepare the contact sheet.";
    } finally {
      save.disabled = openPreview.disabled = false;
    }
  }

  save.onclick = () => prepare();
  openPreview.onclick = () => {
    const preview = window.open("", "_blank");
    if (!preview) {
      status.textContent = "Your browser blocked the preview. Download the contact sheet to open and print it.";
      return;
    }
    preview.opener = null;
    preview.document.title = board.title;
    preview.document.body.textContent = "Preparing contact sheet…";
    return prepare(preview);
  };
}
