const filmGels = [
  ["Full CTO", "#EFA959"],
  ["Straw", "#E7CF72"],
  ["Flame amber", "#E87736"],
  ["Deep red", "#A72F44"],
  ["Plus green", "#8CAE72"],
  ["Steel blue", "#6193B6"],
  ["Full CTB", "#93BAE8"],
  ["Lavender", "#AF8BC6"],
];

let pickerId = 0;

function normalizeHex(value) {
  const match = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  return match ? `#${match[1].toUpperCase()}` : null;
}

export function mountColorPicker(anchor, initialColor, onChange) {
  const id = ++pickerId;
  const errorId = `color-picker-error-${id}`;
  const gelDescriptionId = `color-picker-gel-description-${id}`;
  anchor.classList.add("color-picker");
  anchor.innerHTML = `
    <div class="color-picker-controls">
      <label class="color-picker-field">
        <span>Color picker</span>
        <input class="color-picker-native" type="color">
      </label>
      <label class="color-picker-field">
        <span>Hex value</span>
        <input class="color-picker-hex" type="text" placeholder="#RRGGBB"
          autocomplete="off" spellcheck="false" required aria-describedby="${errorId}">
      </label>
      <div class="color-picker-current">
        <span>Selected color</span>
        <strong class="color-picker-selection" role="status"></strong>
      </div>
    </div>
    <p class="color-picker-error" id="${errorId}" hidden>
      Enter a six-digit hex color, such as #EFA959.
    </p>
    <fieldset class="color-picker-gels" aria-describedby="${gelDescriptionId}">
      <legend>Film lighting gels</legend>
      <div class="color-picker-strip">
        ${filmGels.map(([name, hex]) => `
          <button class="color-picker-gel" type="button" data-color="${hex}" aria-pressed="false">
            <span class="color-picker-gel-sample" aria-hidden="true"></span>
            <span class="color-picker-gel-label">${name}</span>
          </button>`).join("")}
      </div>
      <p class="color-picker-caption" id="${gelDescriptionId}">Gel colors are approximate screen previews.</p>
    </fieldset>`;

  const nativeInput = anchor.querySelector(".color-picker-native");
  const hexInput = anchor.querySelector(".color-picker-hex");
  const error = anchor.querySelector(".color-picker-error");
  const selection = anchor.querySelector(".color-picker-selection");
  const buttons = anchor.querySelectorAll(".color-picker-gel");
  let currentColor;

  function selectColor(hex, updateHexInput = true) {
    if (hex) {
      nativeInput.value = hex.toLowerCase();
      if (updateHexInput) hexInput.value = hex;
    }
    hexInput.setCustomValidity(hex ? "" : error.textContent.trim());
    hexInput.setAttribute("aria-invalid", String(!hex));
    error.hidden = Boolean(hex);

    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.color === hex));
    }
    const gel = filmGels.find(([, value]) => value === hex);
    const label = gel?.[0] ?? (hex ? "Custom color" : "No valid color");
    if (selection.textContent !== label) selection.textContent = label;
    currentColor = hex;
  }

  for (const button of buttons) {
    button.style.setProperty("--gel-sample", button.dataset.color);
    button.addEventListener("click", () => {
      const hex = button.dataset.color;
      selectColor(hex);
      onChange(hex);
    });
  }

  function chooseNativeColor() {
    const hex = normalizeHex(nativeInput.value);
    if (hex === currentColor) return;
    selectColor(hex);
    onChange(hex);
  }

  nativeInput.addEventListener("input", chooseNativeColor);
  nativeInput.addEventListener("change", chooseNativeColor);
  hexInput.addEventListener("input", () => {
    const hex = normalizeHex(hexInput.value);
    selectColor(hex, false);
    onChange(hex);
  });
  hexInput.addEventListener("blur", () => {
    if (currentColor) hexInput.value = currentColor;
  });
  hexInput.addEventListener("keydown", event => {
    if (event.key === "Enter" && !currentColor) event.preventDefault();
  });

  selectColor(normalizeHex(initialColor));
  return { hexInput };
}
