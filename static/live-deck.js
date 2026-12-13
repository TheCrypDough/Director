import { connectTiming, EDIT_FPS, MIN_SECONDS, MAX_SECONDS, MAX_EDIT_FRAMES, formatSeconds } from "./shot-timing.js";

const JPEG_DATA_URL = /^data:image\/jpeg;base64,\/9j\/[A-Za-z0-9+/]+={0,2}$/;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, className) {
  const node = element("button", className, label);
  node.type = "button";
  return node;
}

function caption(frame) {
  return frame.title || (frame.duration === null ? "Untitled note" : "Untitled shot");
}

function frameMetadata(frame) {
  return frame.duration === null ? "Note" : [frame.shot_size, `${formatSeconds(frame.duration)} s`].filter(Boolean).join(" · ");
}

export function mountLiveDeck(host, { onEdit }) {
  const deck = element("section", "live-deck");
  const heading = element("header", "live-deck__heading");
  const title = element("h2", "live-deck__title");
  const count = element("p", "live-deck__count");
  const status = element("p", "live-deck__status");
  status.setAttribute("role", "status");
  heading.append(title, count, status);

  const layout = element("div", "live-deck__layout");
  const sequence = element("nav", "live-deck__sequence");
  sequence.setAttribute("aria-label", "Frame sequence");
  const list = element("ol", "live-deck__list");
  list.setAttribute("role", "list");
  sequence.append(list);
  const detail = element("section", "live-deck__detail");
  detail.setAttribute("aria-label", "Selected frame");
  layout.append(sequence, detail);
  const empty = element("p", "live-deck__empty", "This deck has no shared frames yet.");
  deck.append(heading, layout, empty);
  host.replaceChildren(deck);

  const images = new Map();
  const sequenceButtons = new Map();
  let board;
  let role;
  let selected;
  let draft;
  let imageKeys = new Set();
  let acknowledgedRevision;
  deck.hidden = true;

  function showImage(image, dataUrl) {
    if (image.getAttribute("src") === dataUrl) return;
    image.hidden = true;
    image.previousElementSibling.hidden = false;
    image.src = dataUrl;
  }

  function reference(frame, compact) {
    const media = element("div", "live-deck__media");
    const placeholder = element("span", "live-deck__placeholder", compact ? "" : "Reference image unavailable");
    placeholder.setAttribute("aria-hidden", String(compact));
    media.append(placeholder);
    if (!frame.image_id) return media;

    const image = element("img");
    image.alt = compact ? "" : frame.film ? `Reference from ${frame.film}` : "Shot reference";
    image.decoding = "async";
    image.draggable = false;
    image.dataset.liveImage = frame.image_id;
    image.hidden = true;
    image.addEventListener("load", () => {
      placeholder.hidden = true;
      image.hidden = false;
    });
    image.addEventListener("error", () => {
      image.hidden = true;
      placeholder.hidden = false;
    });
    media.append(image);
    const cached = images.get(frame.image_id);
    if (cached) showImage(image, cached);
    return media;
  }

  function highlightSelection() {
    for (const [id, control] of sequenceButtons) {
      if (id === selected) control.setAttribute("aria-current", "step");
      else control.removeAttribute("aria-current");
    }
  }

  function renderSequence() {
    const focused = [...sequenceButtons.entries()].find(([, control]) => control === document.activeElement)?.[0];
    sequenceButtons.clear();
    const rows = board.frames.map((frame, index) => {
      const row = element("li");
      const control = button(undefined, "live-deck__frame");
      const position = element("span", "live-deck__position", String(index + 1).padStart(2, "0"));
      const copy = element("span", "live-deck__frame-copy");
      copy.append(element("strong", "live-deck__caption", caption(frame)), element("span", "live-deck__meta", frameMetadata(frame)));
      control.append(position, reference(frame, true), copy);
      sequenceButtons.set(frame.id, control);
      control.addEventListener("click", () => {
        if (frame.id === selected) return;
        if (draft?.saving || draft?.dirty) {
          status.textContent = draft.saving ? "Wait for the save to finish before switching frames." : "Save or discard your draft before switching frames.";
          return;
        }
        selected = frame.id;
        draft = undefined;
        status.textContent = "";
        highlightSelection();
        renderDetail();
      });
      row.append(control);
      return row;
    });
    list.replaceChildren(...rows);
    highlightSelection();
    if (focused !== undefined) sequenceButtons.get(focused)?.focus({ preventScroll: true });
  }

  function addCredits(target, frame) {
    const creditFields = [
      ["Film", frame.film],
      ["Attribution", frame.attribution],
      ["License", frame.license],
    ].filter(([, value]) => value);
    if (creditFields.length) {
      const credits = element("dl", "live-deck__credits");
      for (const [label, value] of creditFields) credits.append(element("dt", null, label), element("dd", null, value));
      target.append(credits);
    }
    if (frame.source_url || frame.license_url) {
      const source = element("details", "live-deck__sources");
      const urls = element("dl", "live-deck__credits");
      if (frame.source_url) urls.append(element("dt", null, "Source URL"), element("dd", null, frame.source_url));
      if (frame.license_url) urls.append(element("dt", null, "License URL"), element("dd", null, frame.license_url));
      source.append(element("summary", null, "Source and license URLs"), urls);
      target.append(source);
    }
  }

  function editor(frame, index) {
    const form = element("form", "live-deck__form");
    const local = { revision: board.revision, dirty: false, stale: false, saving: false };
    draft = local;

    const fields = new Map();
    function addField(parent, name, label, value, attributes = {}) {
      const wrapper = element("label", "live-deck__field", label);
      const control = element(name === "notes" ? "textarea" : "input");
      Object.assign(control, attributes);
      control.value = value;
      fields.set(name, { control, value: control.value });
      wrapper.append(control);
      parent.append(wrapper);
    }

    addField(form, "title", "Caption", frame.title ?? "", { maxLength: 300, required: true });
    if (Object.hasOwn(frame, "notes")) addField(form, "notes", "Notes", frame.notes ?? "", { maxLength: 8000, rows: 3 });

    const columns = element("div", "live-deck__fields");
    let frameInput;
    if (frame.duration !== null) {
      addField(columns, "duration", "Duration in seconds", frame.duration, { type: "number", min: String(MIN_SECONDS), max: String(MAX_SECONDS), step: "any", required: true });
      // The live session sends only duration in seconds, never a second timing field.
      const wrapper = element("label", "live-deck__field", `Frames at ${EDIT_FPS} fps`);
      frameInput = element("input");
      Object.assign(frameInput, { type: "number", min: "1", max: String(MAX_EDIT_FRAMES), step: "1", required: true });
      wrapper.append(frameInput);
      columns.append(wrapper);
      connectTiming(fields.get("duration").control, frameInput);
    }
    addField(columns, "position", "Sequence position", index + 1, { type: "number", min: "1", max: String(board.frames.length), step: "1", required: true });
    form.append(columns);

    const error = element("p", "live-deck__error");
    error.setAttribute("role", "alert");
    const actions = element("div", "live-deck__actions");
    const save = button("Save changes", "primary");
    save.type = "submit";
    const reload = button("Discard draft", "quiet");
    actions.append(save, reload);
    form.append(error, actions);

    function refreshControls() {
      save.disabled = !local.dirty || local.saving || local.stale;
      reload.disabled = local.saving;
      reload.textContent = local.stale ? "Discard draft and reload" : "Discard draft";
      save.textContent = local.saving ? "Saving changes…" : "Save changes";
      for (const { control } of fields.values()) control.readOnly = local.saving;
      if (frameInput) frameInput.readOnly = local.saving;
    }

    local.conflict = () => {
      if (local.stale) return;
      local.stale = true;
      error.textContent = "The deck changed while you were editing. Copy any text you want to keep, then reload the frame.";
      refreshControls();
    };

    reload.addEventListener("click", () => {
      draft = undefined;
      status.textContent = "";
      if (!board.frames.some(frame => frame.id === selected)) selected = board.frames[0]?.id;
      highlightSelection();
      render();
      (detail.querySelector(".live-deck__edit") || sequenceButtons.get(selected))?.focus();
    });

    form.addEventListener("input", () => {
      local.dirty = [...fields.values()].some(({ control, value }) => control.value !== value);
      if (!local.stale) error.textContent = "";
      status.textContent = "";
      refreshControls();
    });

    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (save.disabled) return;
      const changes = {};
      for (const [name, { control, value }] of fields) {
        if (control.value === value) continue;
        changes[name] = control.type === "number" ? Number(control.value) : control.value;
      }
      if (Object.hasOwn(changes, "title") && !changes.title.trim()) {
        error.textContent = "Enter a caption before saving.";
        fields.get("title").control.focus();
        return;
      }

      local.saving = true;
      error.textContent = "";
      refreshControls();
      try {
        await onEdit({ revision: local.revision, frame_id: frame.id, changes });
        if (draft !== local) return;
        draft = undefined;
        // Avoid a second edit on the old revision if the acknowledgement arrives first.
        acknowledgedRevision = board.revision === local.revision ? local.revision : undefined;
        status.textContent = "Changes saved.";
        render();
        (detail.querySelector(".live-deck__edit") || sequenceButtons.get(selected))?.focus();
      } catch (failure) {
        if (draft !== local) return;
        local.saving = false;
        if (board.revision !== local.revision || failure?.code === "conflict") local.conflict();
        else {
          error.textContent = failure instanceof Error && failure.message ? failure.message : "The changes could not be saved.";
          refreshControls();
        }
      }
    });

    refreshControls();
    detail.append(form);
    fields.get("title").control.focus();
  }

  function renderDetail() {
    detail.replaceChildren();
    const index = board.frames.findIndex(frame => frame.id === selected);
    if (index < 0) return;
    const frame = board.frames[index];
    const heading = element("div", "live-deck__frame-heading");
    const frameName = element("h3", null, caption(frame));
    heading.append(frameName, element("p", "live-deck__meta", frameMetadata(frame)));
    detail.append(heading);
    if (frame.duration !== null) detail.append(reference(frame, false));
    addCredits(detail, frame);

    const content = element("div", "live-deck__frame-content");
    if (frame.notes) content.append(element("p", "live-deck__notes", frame.notes));
    if (role === "editor" && acknowledgedRevision === undefined) {
      const edit = button("Edit frame", "live-deck__edit");
      content.append(edit);
      edit.addEventListener("click", () => {
        content.remove();
        status.textContent = "";
        editor(frame, index);
      });
    }
    if (content.childElementCount) detail.append(content);
  }

  function render() {
    deck.hidden = false;
    title.textContent = board.title || "Untitled deck";
    count.textContent = `${board.frames.length} ${board.frames.length === 1 ? "frame" : "frames"}`;
    layout.hidden = !board.frames.length && !draft;
    empty.hidden = !layout.hidden;
    if (!draft && !board.frames.some(frame => frame.id === selected)) selected = board.frames[0]?.id;
    renderSequence();
    if (!draft) renderDetail();
  }

  return {
    update(next, nextRole) {
      board = next;
      role = nextRole;
      imageKeys = new Set(board.frames.map(frame => frame.image_id).filter(Boolean));
      for (const key of images.keys()) {
        if (!imageKeys.has(key)) images.delete(key);
      }
      for (const image of detail.querySelectorAll("img[data-live-image]")) {
        if (imageKeys.has(image.dataset.liveImage)) continue;
        image.previousElementSibling.hidden = false;
        image.remove();
      }
      if (acknowledgedRevision !== board.revision) acknowledgedRevision = undefined;
      if (role !== "editor") draft = undefined;
      if (draft && !draft.saving && draft.revision !== board.revision) {
        if (draft.dirty) draft.conflict();
        else draft = undefined;
      }
      render();
    },
    image(key, dataUrl) {
      if (!imageKeys.has(key) || typeof dataUrl !== "string" || !JPEG_DATA_URL.test(dataUrl)) return;
      images.set(key, dataUrl);
      for (const image of deck.querySelectorAll("img[data-live-image]")) {
        if (image.dataset.liveImage === key) showImage(image, dataUrl);
      }
    },
    clear() {
      board = undefined;
      role = undefined;
      selected = undefined;
      draft = undefined;
      acknowledgedRevision = undefined;
      imageKeys.clear();
      images.clear();
      sequenceButtons.clear();
      list.replaceChildren();
      detail.replaceChildren();
      title.textContent = "";
      count.textContent = "";
      status.textContent = "";
      deck.hidden = true;
    },
  };
}
