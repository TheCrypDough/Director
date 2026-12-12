import {$, h} from "./ui.js";

export function mountShotPalette(anchor, shot, api, search) {
  const panel = document.createElement("section");
  panel.className = "inspection-palette";
  panel.setAttribute("aria-label", "Still palette");
  panel.innerHTML = `${shot.colors?.length ? `<p class="muted">Catalog colors · ${h(shot.colors.join(" / "))}</p>` : ""}
    <div class="row inspection-palette-controls">
      ${shot.thumbnail_url ? '<button type="button" data-calculate-palette>Calculate still palette</button>' : ""}
      <p class="muted" role="status" data-palette-status>${shot.thumbnail_url ? "" : "A local still is unavailable for this shot."}</p>
    </div>
    <ul role="list" data-palette-swatches hidden></ul>`;
  anchor.before(panel);
  const calculate = $("[data-calculate-palette]", panel);
  if (!calculate) return;
  const status = $("[data-palette-status]", panel);
  const swatches = $("[data-palette-swatches]", panel);
  const visible = () => panel.isConnected && panel.closest("dialog")?.open;

  calculate.onclick = async () => {
    if (calculate.hasAttribute("aria-disabled")) return;
    calculate.setAttribute("aria-disabled", "true");
    swatches.hidden = true;
    status.textContent = "Calculating from the local still…";
    try {
      const {colors} = await api("/api/shot-palette", {shot_id: shot.id});
      if (!visible()) return;
      swatches.replaceChildren(...colors.map(color => {
        const item = document.createElement("li");
        const sample = document.createElement("span");
        sample.setAttribute("aria-hidden", "true");
        sample.style.backgroundColor = color;
        const code = document.createElement("code");
        code.textContent = color;
        const button = document.createElement("button");
        button.type = "button";
        button.setAttribute("aria-label", "Find shots by color " + color);
        button.onclick = () => search(color);
        button.append(sample, code);
        item.append(button);
        return item;
      }));
      swatches.hidden = !colors.length;
      status.textContent = colors.length ? "Select a color to find similar shots." : "This still has no visible colors.";
    } catch (error) {
      if (visible()) status.textContent = error.message || "Could not calculate a palette for this still.";
    } finally {
      calculate.removeAttribute("aria-disabled");
    }
  };
}
