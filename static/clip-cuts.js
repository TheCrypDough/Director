// Decode the tiny full-range YUV420 previews locally. Saving uses the source MP4.
function previewCanvas(encoded, width, height, aspect) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  canvas.style.aspectRatio = String(aspect);
  canvas.setAttribute("aria-hidden", "true");
  const context = canvas.getContext("2d");
  const image = context.createImageData(width, height);
  const pixels = atob(encoded);
  const length = width * height;
  for (let i = 0; i < length; i++) {
    const y = pixels.charCodeAt(i);
    const offset = length + Math.floor(i / (2 * width)) * width / 2 + Math.floor(i % width / 2);
    const u = pixels.charCodeAt(offset) - 128;
    const v = pixels.charCodeAt(offset + length / 4) - 128;
    image.data[i * 4] = y + 1.402 * v;
    image.data[i * 4 + 1] = y - 0.344136 * u - 0.714136 * v;
    image.data[i * 4 + 2] = y + 1.772 * u;
    image.data[i * 4 + 3] = 255;
  }
  context.putImageData(image, 0, 0);
  return canvas;
}

export async function mountClipCuts(container, ctx, shotId, onSelect, signal) {
  container.hidden = false;
  container.textContent = "Looking for cuts in this clip…";
  try {
    const result = await ctx.api("/api/shots/" + encodeURIComponent(shotId) + "/cuts", {}, "POST", {signal});
    if (signal?.aborted || !container.isConnected) return;
    const strip = document.createElement("div");
    strip.className = "clip-filmstrip";
    const name = result.mode === "cuts" ? "Suggested shots" : "Across the clip";
    strip.setAttribute("role", "group");
    strip.setAttribute("aria-label", name);
    for (const frame of result.previews) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.frameSeek = frame.time_ms;
      const label = (frame.time_ms / 1000).toFixed(3) + "s";
      button.setAttribute("aria-label", "Preview at " + label);
      button.append(previewCanvas(frame.yuv420, result.width, result.height, result.aspect), label);
      button.onclick = () => onSelect(frame.time_ms);
      strip.append(button);
    }
    container.replaceChildren(name, strip);
  } catch {
    if (!signal?.aborted) container.textContent = "Filmstrip unavailable. Choose a moment in the player.";
  }
}
