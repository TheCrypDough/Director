import { $ } from "./ui.js";
import { shotLinksFromText } from "./shot-link-input.js";

export function offerShotLink(info, shot, ctx, signal, onAttached) {
  const box = document.createElement("details");
  box.className = "attach-shot-link";
  box.innerHTML = `<summary>Attach ShotDeck link</summary>
    <form class="stack">
      <label>Shot address<input name="address" type="url" autocomplete="off" required
        placeholder="https://shotdeck.com/shots?shotId=..." maxlength="8192"></label>
      <div data-confirm-link hidden>
        <p><a target="_blank" rel="noopener noreferrer">Compare on ShotDeck</a></p>
        <label><input type="checkbox" name="confirm" required> I checked that both images show this exact frame.</label>
        <p class="muted">This source link is permanent. Your JPEG, notes and pins stay in place.</p>
        <button type="submit">Attach link</button>
      </div>
      <p role="status"></p>
    </form>`;
  $(".credit", info).after(box);
  const form = $("form", box);
  const review = $("[data-confirm-link]", box);
  const status = $("[role=status]", box);
  const address = form.elements.address;
  const check = form.elements.confirm;
  const anchor = $("a", box);
  function parse() {
    const links = shotLinksFromText(address.value);
    if (links.length !== 1) throw Error("Enter just one shot address.");
    return links[0];
  }
  address.oninput = () => {
    check.checked = false;
    review.hidden = true;
    status.textContent = "";
    if (!address.value.trim()) return;
    try {
      anchor.href = parse();
      anchor.textContent = "Compare shot " + new URL(anchor.href).searchParams.get("shotId") + " on ShotDeck";
      review.hidden = false;
    } catch (err) { status.textContent = err.message; }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (review.hidden || !check.checked || address.disabled) return;
    try {
      const url = parse();
      if (url !== anchor.href) return address.oninput();
      address.disabled = check.disabled = $("button", form).disabled = true;
      const saved = await ctx.api("/api/shotdeck/links/attach", {
        id: shot.id, original_sha256: shot.original_sha256, source_url: url, confirmed: true,
      });
      Object.assign(shot, saved);
      if (!signal.aborted) onAttached(shot);
    } catch (err) {
      status.textContent = err.message;
      address.disabled = check.disabled = $("button", form).disabled = false;
    }
  };
}
