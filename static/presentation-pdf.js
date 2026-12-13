import { EDIT_FPS, shotFrames } from "./shot-timing.js";

const width = 1920;
const height = 1080;
const margin = 76;
const right = width - margin;
const pageWidth = width / 2;
const pageHeight = height / 2;
const colors = {
  background: "#191a18",
  mat: "#121310",
  card: "#1e201b",
  rule: "#42443b",
  ink: "#f3f2e9",
  muted: "#b2b4a7",
  accent: "#e2fc79",
};
const serif = 'Instrument, Georgia, serif';
const sans = '"Segoe UI", system-ui, sans-serif';
const mono = 'ui-monospace, Consolas, monospace';
const rasterType = /^image\/(jpeg|png|webp)$/i;
const rasterData = /^data:image\/(jpeg|png|webp);base64,/i;
const regular = (size, family = sans) => `${size}px ${family}`;
const labelFont = `600 21px ${sans}`;
const asText = value => String(value ?? "");
const padded = value => String(value).padStart(2, "0");

function checkAborted(signal) {
  if (signal?.aborted) throw signal.reason ?? new DOMException("PDF export canceled.", "AbortError");
}

function abortable(promise, signal) {
  checkAborted(signal);
  if (!signal) return promise;
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason ?? new DOMException("PDF export canceled.", "AbortError"));
    function settle(callback, value) {
      signal.removeEventListener("abort", abort);
      callback(value);
    }
    signal.addEventListener("abort", abort, { once: true });
    promise.then(value => settle(resolve, value), error => settle(reject, error));
  });
}

function inline(value) {
  return asText(value).trim().replace(/\s+/g, " ");
}

function sequenceTime(seconds) {
  const ms = Math.round(seconds * 1000);
  const stamp = [Math.floor(ms / 3600000), Math.floor(ms / 60000) % 60, Math.floor(ms / 1000) % 60].map(padded).join(":");
  return ms % 1000 ? stamp + "." + String(ms % 1000).padStart(3, "0") : stamp;
}

function wrap(ctx, text, maxWidth, maxLines = Infinity) {
  const lines = [];
  for (const paragraph of text.replace(/\r\n?/g, "\n").split("\n")) {
    let line = "";
    for (const match of paragraph.matchAll(/\s+|\S+/gu)) {
      const token = match[0];
      if (ctx.measureText(line + token).width <= maxWidth) {
        line += token;
        continue;
      }
      if (line.trim()) {
        lines.push(line.trimEnd());
        if (lines.length === maxLines) return lines;
      }
      line = token.trimStart();
      if (ctx.measureText(line).width <= maxWidth) continue;
      // Long unbroken values, especially URLs, need a line-break opportunity.
      line = "";
      for (const char of token) {
        if (line && ctx.measureText(line + char).width > maxWidth) {
          lines.push(line);
          if (lines.length === maxLines) return lines;
          line = "";
        }
        line += char;
      }
    }
    lines.push(line.trimEnd());
    if (lines.length === maxLines) return lines;
  }
  return lines;
}

function ellipsis(ctx, text, maxWidth) {
  const chars = Array.from(text);
  while (chars.length && ctx.measureText(chars.join("") + "…").width > maxWidth) chars.pop();
  return chars.join("").trimEnd() + "…";
}

function caption(ctx, text, font, maxWidth, maxLines = 1) {
  ctx.font = font;
  const lines = wrap(ctx, text, maxWidth, maxLines + 1);
  const overflow = lines.length > maxLines;
  if (overflow) {
    lines.length = maxLines;
    lines[maxLines - 1] = ellipsis(ctx, lines[maxLines - 1], maxWidth);
  }
  return { lines, overflow };
}

function textRun(text, x, y, font, size, color = colors.ink, align = "left") {
  return { text, x, y, font, size, color, align };
}

function titleRuns(lines, x, y, size, lineHeight, family = serif, color = colors.ink) {
  return lines.map((line, index) => textRun(line, x, y + index * lineHeight, regular(size, family), size, color));
}

function label(text, x, y, align = "left", color = colors.muted) {
  return textRun(text, x, y, labelFont, 21, color, align);
}

function rule(ctx, x, y, length, vertical = false) {
  ctx.fillStyle = colors.rule;
  ctx.fillRect(x, y, vertical ? 1 : length, vertical ? length : 1);
}

function frameCredits(shot) {
  return [
    ["Source", shot.source_name],
    ["Attribution", shot.attribution],
    ["License", shot.license],
    ["Source URL", shot.source_url],
    ["License URL", shot.license_url],
    ["Director", shot.director],
    ["Cinematographer", shot.cinematographer],
  ].filter(([, text]) => inline(text));
}

function shotFraming(shot) {
  const classifications = Array.isArray(shot.shot_type) ? shot.shot_type : [shot.shot_type];
  const labels = new Map();
  for (const value of [shot.shot_size, ...classifications]) {
    const name = inline(value);
    const key = name.toLowerCase();
    if (name && !labels.has(key)) labels.set(key, name);
  }
  return [...labels.values()].join(" · ") || "Shot type unspecified";
}

function frameCaption(title, shotSize) {
  const prefix = inline(shotSize);
  if (!prefix || title.slice(0, prefix.length).toLowerCase() !== prefix.toLowerCase()) return title;
  const caption = title.slice(prefix.length).match(/^\s*[·—–]\s*(.+)$/u);
  return caption ? caption[1] : title;
}

function layoutFrames(ctx, board, lookup, includeNotes) {
  const frames = [];
  let running = 0;
  for (const [index, frame] of board.frames.entries()) {
    const note = frame.type === "note" || (!frame.shot_id && !frame.type);
    if (note && !includeNotes) continue;
    const shot = note ? null : lookup.get(frame.shot_id);
    const number = padded(index + 1);
    if (!note && !shot) throw new Error(`Frame ${number} is missing its catalog image.`);
    const title = inline(frame.title || shot?.title) || (note ? "Direction note" : "Untitled frame");
    const slideTitle = shot ? frameCaption(title, shot.shot_size) : title;
    const notes = includeNotes ? asText(frame.notes) : "";
    const details = shot ? frameCredits(shot) : [];
    const layout = { number, shot, title, details };
    if (note) {
      layout.titleLines = caption(ctx, title, regular(72, serif), 1520, 2);
      layout.noteLines = caption(ctx, notes, regular(34), 1520, 13);
      if (layout.noteLines.overflow) details.push(["Notes", notes]);
    } else {
      const framing = shotFraming(shot);
      const year = inline(shot.year);
      const film = [inline(shot.film), year].filter(Boolean).join(" · ");
      const timecode = inline(shot.source_timecode);
      const rate = inline(shot.source_timecode_fps);
      layout.framing = caption(ctx, framing, regular(57, serif), 1090, 2);
      layout.titleLines = caption(ctx, slideTitle, regular(30), 1090, 3 - layout.framing.lines.length);
      layout.film = caption(ctx, film || "Unspecified", regular(29), 590, 2);
      layout.source = [timecode, rate && timecode ? `${rate} fps` : ""].filter(Boolean).join(" · ");
      if (Number.isFinite(frame.duration) && frame.duration > 0) {
        layout.sequence = sequenceTime(running / EDIT_FPS);
        running += shotFrames(frame.duration);
      }
      layout.credit = caption(ctx, [inline(shot.attribution), inline(shot.license)].filter(Boolean).join("  ·  "), regular(19), 1335);
      if (layout.framing.overflow) details.push(["Shot type", framing]);
      if (layout.film.overflow) details.push(["Film / year", film]);
      if (notes.trim()) details.push(["Notes", notes]);
    }
    const appendixTitle = `Frame ${number}  /  ${title}`;
    if (caption(ctx, appendixTitle, regular(41, serif), right - margin).overflow &&
        (slideTitle !== title || layout.titleLines.overflow))
      details.unshift(["Frame title", title]);
    layout.appendixTitle = appendixTitle;
    frames.push(layout);
  }
  return frames;
}

function layoutAppendix(ctx, frames, boardNotes, boardTitle, titleOverflow) {
  const sections = [];
  if (titleOverflow || boardNotes.trim()) {
    const details = [];
    if (titleOverflow) details.push(["Project title", boardTitle]);
    if (boardNotes.trim()) details.push(["Notes", boardNotes]);
    sections.push({ title: "Project", details });
  }
  for (const frame of frames) {
    if (frame.details.length) {
      sections.push({ title: frame.appendixTitle, details: frame.details });
    }
  }
  const pages = [];
  let runs;
  let y;
  function newPage() {
    runs = [];
    pages.push(runs);
    y = 240;
  }
  function heading(title) {
    const { lines } = caption(ctx, title, regular(41, serif), right - margin);
    runs.push(...titleRuns(lines, margin, y, 41, 48, serif, colors.accent));
    y += 43;
  }
  for (const section of sections) {
    if (!runs || y > 888) newPage();
    heading(section.title);
    for (const [name, value] of section.details) {
      ctx.font = regular(27);
      const lines = wrap(ctx, asText(value), right - 360);
      for (const [index, line] of lines.entries()) {
        if (y > 984) {
          newPage();
          heading(section.title);
          runs.push(label(name, margin, y));
        } else if (index === 0) {
          runs.push(label(name, margin, y));
        }
        runs.push(textRun(line, 360, y, regular(27), 27));
        y += 35;
      }
      y += 9;
    }
    y += 27;
  }
  return pages;
}

function masthead(ctx, boardTitle, marker) {
  ctx.fillStyle = colors.background;
  ctx.fillRect(0, 0, width, height);
  rule(ctx, margin, 95, right - margin);
  return [
    textRun("Director", margin, 62, regular(46, serif), 46, colors.ink),
    textRun(boardTitle, 276, 61, regular(29), 29, colors.muted),
    label(marker, right, 60, "right", colors.accent),
  ];
}

function drawStill(ctx, image) {
  const top = 122;
  const areaWidth = right - margin;
  const areaHeight = 627;
  ctx.fillStyle = colors.mat;
  ctx.fillRect(margin, top, areaWidth, areaHeight);
  const scale = Math.min(areaWidth / image.naturalWidth, areaHeight / image.naturalHeight);
  const imageWidth = image.naturalWidth * scale;
  const imageHeight = image.naturalHeight * scale;
  ctx.drawImage(image, margin + (areaWidth - imageWidth) / 2, top + (areaHeight - imageHeight) / 2, imageWidth, imageHeight);
}

function shotSlide(ctx, frame, image, boardTitle, frameCount) {
  const runs = masthead(ctx, boardTitle, `FRAME ${frame.number} / ${frameCount}`);
  drawStill(ctx, image);
  rule(ctx, 1186, 777, 210, true);
  rule(ctx, margin, 1002, right - margin);
  runs.push(
    label("SHOT TYPE", margin, 797, "left", colors.accent),
    ...titleRuns(frame.framing.lines, margin, 858, 57, 57),
    ...titleRuns(frame.titleLines.lines, margin, 916 + (frame.framing.lines.length - 1) * 57, 30, 38, sans),
    label("FILM / YEAR", 1222, 797),
    ...titleRuns(frame.film.lines, 1222, 840, 29, 36, sans),
    label("SOURCE TIMECODE", 1222, 927),
    textRun(frame.source || "Unavailable", 1222, 968, regular(23, mono), 23),
  );
  if (frame.sequence) {
    runs.push(label("SEQUENCE START", 1575, 927), textRun(frame.sequence, 1575, 968, regular(23, mono), 23));
  }
  runs.push(...titleRuns(frame.credit.lines, margin, 1043, 19, 20, sans, colors.muted));
  if (frame.details.length) runs.push(label("DETAILS IN APPENDIX", right, 1043, "right"));
  return runs;
}

function noteSlide(ctx, frame, boardTitle, frameCount) {
  const runs = masthead(ctx, boardTitle, `FRAME ${frame.number} / ${frameCount}`);
  ctx.fillStyle = colors.card;
  ctx.fillRect(margin, 122, right - margin, 874);
  ctx.fillStyle = colors.accent;
  ctx.fillRect(145, 195, 48, 3);
  runs.push(
    label("DIRECTION NOTE", 145, 248, "left", colors.accent),
    ...titleRuns(frame.titleLines.lines, 145, 348, 72, 76),
    ...titleRuns(frame.noteLines.lines, 145, 460 + (frame.titleLines.lines.length - 1) * 76, 34, 35, sans),
  );
  if (frame.details.length) runs.push(label("CONTINUED IN APPENDIX", right, 1043, "right"));
  return runs;
}

function appendixSlide(ctx, runs, boardTitle, index, count, heading) {
  const header = masthead(ctx, boardTitle, `APPENDIX ${padded(index + 1)} / ${padded(count)}`);
  rule(ctx, margin, 1008, right - margin);
  return [
    ...header,
    textRun(heading, margin, 176, regular(60, serif), 60),
    ...runs,
  ];
}

function utf16(text) {
  let hex = "FEFF";
  for (let i = 0; i < text.length; i++) hex += text.charCodeAt(i).toString(16).padStart(4, "0");
  return "<" + hex + ">";
}

function drawText(ctx, runs) {
  const selectable = [];
  for (const run of runs) {
    if (!run.text) continue;
    ctx.font = run.font;
    ctx.fillStyle = run.color;
    ctx.textAlign = run.align;
    ctx.fillText(run.text, run.x, run.y);
    const measured = ctx.measureText(run.text).width;
    const left = run.align === "right" ? run.x - measured : run.x;
    // The image carries the visible type. ActualText attaches the original
    // Unicode to an invisible run at the matching position on the PDF page.
    const placeholder = "m".repeat(Array.from(run.text).length);
    const scale = 100 * measured / (placeholder.length * run.size * 0.833);
    selectable.push(
      `/Span << /ActualText ${utf16(run.text)} >> BDC\nBT /F1 ${run.size / 2} Tf 3 Tr ${scale.toFixed(3)} Tz ${(left / 2).toFixed(2)} ${((height - run.y) / 2).toFixed(2)} Td (${placeholder}) Tj ET\nEMC\n`,
    );
  }
  return selectable.join("");
}

class PdfWriter {
  constructor() {
    this.parts = [];
    this.offsets = [0];
    this.encoder = new TextEncoder();
    this.pageIds = [];
    this.offset = 0;
    this.append("%PDF-1.7\n");
    this.append(new Uint8Array([0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a]));
    this.offsets.length = 5;
    this.object(3, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
  }

  append(value) {
    const part = typeof value === "string" ? this.encoder.encode(value) : value;
    this.offset += part.size ?? part.byteLength;
    this.parts.push(part);
  }

  object(id, body, stream) {
    this.offsets[id] = this.offset;
    this.append(`${id} 0 obj\n${body}\n`);
    if (stream) {
      this.append("stream\n");
      this.append(stream);
      this.append("\nendstream\n");
    }
    this.append("endobj\n");
  }

  page(jpeg, selectable) {
    const imageId = this.offsets.length;
    const contentId = imageId + 1;
    const pageId = imageId + 2;
    const commands = this.encoder.encode(`q\n${pageWidth} 0 0 ${pageHeight} 0 0 cm\n/Slide Do\nQ\n${selectable}`);
    this.object(imageId, `<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.size} >>`, jpeg);
    this.object(contentId, `<< /Length ${commands.length} >>`, commands);
    this.object(pageId, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] /Resources << /XObject << /Slide ${imageId} 0 R >> /Font << /F1 3 0 R >> >> /Contents ${contentId} 0 R >>`);
    this.pageIds.push(pageId);
  }

  // Group adjacent frames only. A cut back to an earlier film gets its own
  // destination, so the outline always follows the order of the sequence.
  outline(frames, appendixTitle) {
    const entries = [];
    let previousFilm = "";
    frames.forEach((frame, page) => {
      const film = inline(frame.shot?.film);
      const release = film && [film, inline(frame.shot.year)].filter(Boolean).join(" · ");
      if (!release || release !== previousFilm)
        entries.push({ title: `${frame.number}   ${release || frame.title}`, page });
      previousFilm = release;
    });
    if (this.pageIds.length > frames.length)
      entries.push({ title: appendixTitle, page: frames.length });
    const root = this.offsets.length;
    this.object(root, `<< /Type /Outlines /Count ${entries.length} /First ${root + 1} 0 R /Last ${root + entries.length} 0 R >>`);
    entries.forEach(({ title, page }, index) => {
      const id = root + 1 + index;
      const prev = index ? ` /Prev ${id - 1} 0 R` : "";
      const next = index + 1 < entries.length ? ` /Next ${id + 1} 0 R` : "";
      this.object(id, `<< /Title ${utf16(title)} /Parent ${root} 0 R${prev}${next} /Dest [${this.pageIds[page]} 0 R /Fit] >>`);
    });
    return root;
  }

  finish(title, frames, appendixTitle) {
    const outline = this.outline(frames, appendixTitle);
    this.object(1, `<< /Type /Catalog /Pages 2 0 R /Outlines ${outline} 0 R >>`);
    this.object(2, `<< /Type /Pages /Count ${this.pageIds.length} /Kids [${this.pageIds.map(id => `${id} 0 R`).join(" ")}] >>`);
    this.object(4, `<< /Title ${utf16(title)} /Creator (Director) >>`);
    const xrefStart = this.offset;
    this.append(`xref\n0 ${this.offsets.length}\n0000000000 65535 f \n`);
    this.append(this.offsets.slice(1).map(offset => `${String(offset).padStart(10, "0")} 00000 n \n`).join(""));
    this.append(`trailer\n<< /Size ${this.offsets.length} /Root 1 0 R /Info 4 0 R >>\nstartxref\n${xrefStart}\n%%EOF\n`);
    return new Blob(this.parts, { type: "application/pdf" });
  }
}

function encodeSlide(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => {
      if (!blob || blob.type !== "image/jpeg") reject(new Error("Could not encode the presentation slide."));
      else resolve(blob);
    }, "image/jpeg", 0.96);
  });
}

async function renderReference(shot, signal, loadImage, render) {
  const source = loadImage ? await loadImage(shot, signal) : shot.data_url;
  checkAborted(signal);
  const blob = source instanceof Blob && rasterType.test(source.type);
  if (!blob && (typeof source !== "string" || !rasterData.test(source))) {
    throw new Error("The catalog image is missing or has an unsupported image format.");
  }
  const url = blob ? URL.createObjectURL(source) : source;
  const image = new Image();
  try {
    image.src = url;
    await abortable(image.decode(), signal);
    if (!image.naturalWidth || !image.naturalHeight) throw new Error("The catalog image could not be decoded.");
    return render(image);
  } finally {
    image.removeAttribute("src");
    if (blob) URL.revokeObjectURL(url);
  }
}

export async function presentationPdf(board, shots, { includeNotes = true, signal, onProgress, loadImage } = {}) {
  checkAborted(signal);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  try {
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw new Error("This browser could not prepare the presentation canvas.");
    ctx.imageSmoothingQuality = "high";
    if (document.fonts) {
      await abortable(document.fonts.load('46px Instrument').catch(() => []), signal);
    }
    const title = inline(board.title) || "Untitled project";
    const name = caption(ctx, title, regular(29), 1150);
    const frames = layoutFrames(ctx, board, new Map(shots.map(shot => [shot.id, shot])), includeNotes);
    if (!frames.length) throw new Error("Add a frame to export a presentation PDF.");
    const appendixTitle = includeNotes ? "Credits & notes" : "Source credits";
    const appendix = layoutAppendix(ctx, frames, includeNotes ? asText(board.notes) : "", title, name.overflow);
    const frameCount = padded(board.frames.length);
    const total = frames.length + appendix.length;
    const writer = new PdfWriter();
    let completed = 0;
    onProgress?.(completed, total);
    async function writeSlide(runs) {
      checkAborted(signal);
      const selectable = drawText(ctx, runs);
      const jpeg = await encodeSlide(canvas);
      checkAborted(signal);
      writer.page(jpeg, selectable);
      onProgress?.(++completed, total);
    }
    for (const frame of frames) {
      checkAborted(signal);
      let runs;
      if (frame.shot) {
        try {
          runs = await renderReference(frame.shot, signal, loadImage, image => shotSlide(ctx, frame, image, name.lines[0], frameCount));
        } catch (error) {
          checkAborted(signal);
          throw new Error(`Could not load the image for frame ${frame.number} (${frame.title}). ${error.message || ""}`.trim(), { cause: error });
        }
      } else {
        runs = noteSlide(ctx, frame, name.lines[0], frameCount);
      }
      await writeSlide(runs);
    }
    for (const [index, runs] of appendix.entries()) {
      await writeSlide(appendixSlide(ctx, runs, name.lines[0], index, appendix.length, appendixTitle));
    }
    checkAborted(signal);
    return writer.finish(title, frames, appendixTitle);
  } finally {
    canvas.width = canvas.height = 0;
  }
}
