import {
  $,
  $$,
  h,
  icon,
  modal,
  guard,
  toast,
  closeModal,
  file64,
  formValues,
  slug,
} from "./ui.js";

const labels = {
  film: "Title",
  year: "Year",
  director: "Director",
  cinematographer: "Cinematographer",
  shot_size: "Shot size",
  composition: "Composition",
  lighting: "Lighting",
  time_of_day: "Time of day",
  interior_exterior: "Interior / exterior",
  location: "Location",
  aspect_ratio: "Aspect ratio",
  genre: "Genre",
  camera_angle: "Camera angle",
  lens: "Lens",
  camera: "Camera",
  movement: "Movement",
  source_name: "Source",
  tag: "Subject",
  color: "Color",
};
const colorNames = {
  teal: "#447978",
  black: "#242626",
  gray: "#858784",
  grey: "#858784",
  blue: "#597898",
  green: "#708653",
  gold: "#c9a25e",
  amber: "#bc854b",
  red: "#a55246",
  white: "#d9d8d0",
  brown: "#825d4d",
  orange: "#d38651",
  purple: "#8f7195",
};
function swatches(shot) {
  return (shot.colors || [])
    .slice(0, 6)
    .map(
      (c) =>
        `<i title="${h(c)}" style="background:${colorNames[c.toLowerCase()] || "#858784"}"></i>`,
    )
    .join("");
}
function safeLink(s) {
  try {
    const u = new URL(s);
    return ["http:", "https:"].includes(u.protocol) ? u.href : "";
  } catch {
    return "";
  }
}
function card(shot, ctx) {
  const saved = ctx.state.desk.favorites.includes(shot.id),
    selected = ctx.state.selected.has(shot.id);
  return `<article class="shot-card${selected ? " selected" : ""}" draggable="true" data-shot="${h(shot.id)}"><div class="still"><button data-inspect aria-label="Inspect ${h(shot.title)}"><img src="${h(shot.thumbnail_url)}" alt="${h(shot.description || shot.title)}" loading="lazy"></button><label class="select-shot"><input type="checkbox" aria-label="Select ${h(shot.title)}" ${selected ? "checked" : ""}></label><button class="pin" data-pin title="Pin to canvas" aria-label="Pin ${h(shot.title)} to canvas">${icon("plus")}</button></div><div class="caption"><div><button class="bare shot-title" data-inspect>${h(shot.title)}</button><p>${h(shot.film || shot.source_name)}${shot.year ? ` <span>(${h(shot.year)})</span>` : ""}</p></div><button class="icon-btn favorite ${saved ? "active" : ""}" aria-pressed="${saved}" data-fave aria-label="Favorite ${h(shot.title)}">${icon("star")}</button></div></article>`;
}
async function detail(shot, ctx) {
  const clip = ctx.state.desk.clips[shot.id];
  const link = safeLink(shot.source_url);
  const box = modal(
    shot.title,
    `<div class="detail-view">${clip ? `<video controls preload="metadata" src="${h(clip)}"></video>` : `<img class="detail-image" src="${h(shot.thumbnail_url)}" alt="${h(shot.description || shot.title)}">`}<div class="detail-info"><div class="row spread"><h3>${h(shot.film || "Personal shot")} ${h(shot.year || "")}</h3><button class="primary" data-add>${icon("plus")} Pin to canvas</button></div><p>${h(shot.description)}</p><dl class="specs">${Object.entries(
      labels,
    )
      .filter(([k]) => shot[k] && k !== "film")
      .map(([k, n]) => `<div><dt>${h(n)}</dt><dd>${h(shot[k])}</dd></div>`)
      .join(
        "",
      )}</dl><div class="chips">${(shot.tags || []).map((t) => `<button data-tag="${h(t)}">${h(t)}</button>`).join("")}</div><p class="credit">${h(shot.attribution)} ${h(shot.license)} ${link ? `<a href="${h(link)}" target="_blank" rel="noreferrer">Source</a>` : ""}</p><a download="${h(slug(shot.title))}" href="${h(shot.thumbnail_url)}">Download still</a>${clip ? `<form id="trim"><h3>Export clip</h3><div class="form-grid"><label>Start (seconds)<input type="number" name="start" min="0" value="0" step=".1"></label><label>Duration (seconds)<input type="number" name="duration" min=".1" max="30" value="3" step=".1"></label><label>Format<select name="format"><option>mp4</option><option>gif</option></select></label></div><button>Trim & export</button><output></output></form>` : ""}</div></div>`,
    true,
  );
  const frameSource = safeLink(shot.frame_source);
  if (frameSource && frameSource !== link) {
    const original = document.createElement("a");
    original.href = frameSource;
    original.target = "_blank";
    original.rel = "noreferrer";
    original.textContent = "Original film or frame";
    $(".credit", box).append(" · ", original);
  }
  if (shot.colors?.length) {
    const palette = document.createElement("p");
    palette.className = "palette";
    palette.innerHTML = swatches(shot) + " " + h(shot.colors.join(" / "));
    $(".specs", box).before(palette);
  }
  const edit = document.createElement("button");
  edit.textContent = "Edit shot metadata";
  edit.onclick = () => editMetadata(shot, ctx);
  $(".detail-info", box).append(edit);
  const related = document.createElement("button");
  related.textContent = "Find related shots";
  related.onclick = () => {
    ctx.state.filters = shot.shot_size
      ? { shot_size: shot.shot_size }
      : shot.tags?.length
        ? { tag: shot.tags[0] }
        : { film: shot.film };
    closeModal();
    ctx.go("library");
  };
  edit.after(related);
  $("[data-add]", box).onclick = guard(async () => {
    await ctx.pin([shot.id]);
    closeModal();
    ctx.openCanvas();
  });
  $$("[data-tag]", box).forEach(
    (b) =>
      (b.onclick = () => {
        ctx.state.filters = { tag: b.dataset.tag };
        closeModal();
        ctx.go("library");
      }),
  );
  const form = $("#trim", box);
  if (form)
    form.onsubmit = guard(async (e) => {
      e.preventDefault();
      const out = $("output", form);
      out.textContent = "Encoding…";
      try {
        const r = await ctx.api("/api/desk/trim", {
          ...formValues(form),
          id: shot.id,
        });
        out.innerHTML = `<a download href="${h(r.url)}">Download ${h(form.format.value.toUpperCase())}</a>`;
      } catch (err) {
        out.textContent = err.message;
      }
    });
}
function editMetadata(shot, ctx) {
  const fields = {
    title: "Shot title",
    ...Object.fromEntries(
      Object.entries(labels).filter(
        ([k]) => !["tag", "color", "source_name"].includes(k),
      ),
    ),
    tags: "Subjects (comma-separated)",
    colors: "Colors (comma-separated)",
    ...(shot.provenance_kind === "personal_import" ? {
      attribution: "Credit", license: "Usage license", license_url: "License URL",
      source_name: "Source name", source_url: "Source URL"
    } : {}),
  };
  const box = modal(
    "Edit shot metadata",
    `<form class="stack"><div class="form-grid">${Object.entries(fields)
      .map(
        ([k, n]) =>
          `<label>${h(n)}<input name="${h(k)}" value="${h(k === "title" ? (shot.subject_title || shot.title) : Array.isArray(shot[k]) ? shot[k].join(", ") : shot[k] || "")}" ${k === "title" ? "required" : ""}></label>`,
      )
      .join(
        "",
      )}</div><label>Description<textarea name="description">${h(shot.description)}</textarea></label><button class="primary">Save metadata</button></form>`,
  );
  $("form", box).onsubmit = guard(async (e) => {
    e.preventDefault();
    const values = formValues(e.target);
    for (const k of ["tags", "colors"])
      values[k] = values[k]
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
    const edited = await ctx.api(
      "/api/shots/" + encodeURIComponent(shot.id),
      values,
      "PUT",
    );
    await ctx.route();
    await detail(edited, ctx);
    toast("Metadata saved");
  });
}
async function mountLibrary(el, ctx) {
  const { state, api } = ctx;
  const kind = state.page;
  let f = state.filters;
  if (kind === "titles") {
    const result = await api("/api/shots?page_size=1");
    const films = result.facets.film || [];
    el.innerHTML = `<header class="page-head"><h1>Titles</h1><span class="count">${films.length} films</span></header><div class="title-grid"></div>`;
    for (const item of films) {
      const r = await api(
        "/api/shots?" + new URLSearchParams({ film: item.value, page_size: 1 }),
      );
      const s = r.shots[0];
      if (!s) continue;
      const b = document.createElement("button");
      b.className = "film-tile";
      b.innerHTML = `<img src="${h(s.thumbnail_url)}" alt=""><strong>${h(item.value)}</strong><span>${item.count} shots</span>`;
      b.onclick = () => {
        state.filters = { film: item.value };
        ctx.go("library");
      };
      $(".title-grid", el).append(b);
    }
    return;
  }
  const isFav = kind === "favorites";
  el.innerHTML = `<header class="page-head"><div><h1>${isFav ? "Favorites" : "Shot library"}</h1><p class="subhead">${isFav ? "References you’ve marked for another look." : "Find the frame for your next scene."}</p></div><button id="open-board">${icon("canvas")} Canvas</button></header>
  <form class="searchbar" role="search">${icon("search")}<input id="search" type="search" autocomplete="off" aria-label="Search shots" placeholder="Search light, subject, composition, or film…" value="${h(f.q || "")}"><button type="button" id="filters" aria-expanded="false">${icon("filter")} Filters</button></form>
  <div class="quick-filters"></div><div class="filter-drawer" hidden></div><div class="query-chips chips"></div><div id="library-body" aria-live="polite"></div>`;
  $("#open-board", el).onclick = () => {
    state.canvasOpen = !state.canvasOpen;
    ctx.sidebars();
  };
  let knownSize = 0;
  let timer,
    request = 0,
    page = 1,
    facets = null,
    selection = false;
  const body = $("#library-body", el),
    filterBox = $(".filter-drawer", el);
  function filterControls() {
    const opts = Object.entries(labels).filter(
      ([k]) =>
        (facets[k === "tag" ? "tags" : k === "color" ? "colors" : k] || [])
          .length,
    );
    filterBox.innerHTML = `<div class="filter-fields">${opts.map(([k, n]) => `<label>${h(n)}<select data-filter="${k}"><option value="">All</option>${(facets[k === "tag" ? "tags" : k === "color" ? "colors" : k] || []).map((v) => `<option ${f[k] === v.value ? "selected" : ""} value="${h(v.value)}">${h(v.value)} (${v.count})</option>`).join("")}</select></label>`).join("")}</div><div class="row"><button data-save>Save search</button><button data-reset>Reset filters</button></div>${state.desk.searches.length ? `<h3>Saved searches</h3><div class="saved-list">${state.desk.searches.map((s, i) => `<span><button data-load="${i}">${h([...new URLSearchParams(s).values()].join(" / "))}</button><button data-forget="${i}" aria-label="Remove saved search">${icon("close")}</button></span>`).join("")}</div>` : ""}`;
    $$("[data-filter]", filterBox).forEach(
      (s) =>
        (s.onchange = guard(async () => {
          if (s.value) f[s.dataset.filter] = s.value;
          else delete f[s.dataset.filter];
          page = 1;
          await load();
        })),
    );
    $("[data-reset]", filterBox).onclick = guard(async () => {
      state.filters = f = {};
      $("#search", el).value = "";
      page = 1;
      await load();
    });
    $("[data-save]", filterBox).onclick = guard(async () => {
      const query = new URLSearchParams(f).toString();
      await api("/api/desk/search", { query, saved: true });
      await ctx.refreshDesk();
      filterControls();
      toast("Search saved");
    });
    $$("[data-load]", filterBox).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          state.filters = f = Object.fromEntries(
            new URLSearchParams(state.desk.searches[+b.dataset.load]),
          );
          $("#search", el).value = f.q || "";
          page = 1;
          await load();
        })),
    );
    $$("[data-forget]", filterBox).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          await api("/api/desk/search", {
            query: state.desk.searches[+b.dataset.forget],
            saved: false,
          });
          await ctx.refreshDesk();
          filterControls();
        })),
    );
  }
  async function load() {
    const n = ++request;
    const params = { ...f, page: String(page), page_size: "24" };
    if (isFav) params.ids = state.desk.favorites.join(",");
    const r = await api("/api/shots?" + new URLSearchParams(params));
    if (n !== request || !el.isConnected) return;
    facets = r.facets;
    const quick = $(".quick-filters", el);
    quick.innerHTML = [["film", "Film", "All films"], ["shot_size", "Shot type", "All shot types"]]
      .map(([field, label, placeholder]) => `<label>${label}<select data-quick="${field}"><option value="">${placeholder}</option>${(facets[field] || []).map(({value}) => `<option value="${h(value)}" ${f[field] === value ? "selected" : ""}>${h(value)}</option>`).join("")}</select></label>`).join("");
    $$("[data-quick]", quick).forEach(select => {
      select.onchange = guard(async () => {
        if (select.value) f[select.dataset.quick] = select.value;
        else delete f[select.dataset.quick];
        page = 1;
        await load();
      });
    });
    knownSize = r.library_total;
    if (!filterBox.hidden) filterControls();
    $(".query-chips", el).innerHTML = Object.entries(f)
      .filter(([k]) => k !== "sort" && k !== "q")
      .map(
        ([k, v]) =>
          `<button data-clear="${h(k)}">${h(labels[k] || k)} / ${h(v)} ${icon("close")}</button>`,
      )
      .join("");
    $$("[data-clear]", el).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          delete f[b.dataset.clear];
          page = 1;
          await load();
        })),
    );
    body.innerHTML = `<div class="results-bar"><div class="result-name">${icon("grid")}<strong>Contact sheet</strong><span>${r.total} ${r.total === 1 ? "shot" : "shots"}</span></div><div class="row"><button class="quiet" id="multi">${selection ? "Done" : "Select"}</button><select id="sort" aria-label="Sort shots">${[
      ["featured", "Featured frames"],
      ["relevance", "Relevance"],
      ["newest", "Recently added"],
      ["title", "Shot title"],
      ["film", "Film title"],
      ["year", "Release year"],
    ]
      .map(
        ([v, k]) =>
          `<option value="${v}" ${(f.sort || (!f.q ? "featured" : "relevance")) === v ? "selected" : ""}>${k}</option>`,
      )
      .join(
        "",
      )}</select></div></div><div class="multi-actions" ${selection ? "" : "hidden"}><button id="pin-many">Pin selected (${state.selected.size})</button></div><div class="shot-grid ${selection ? "selecting" : ""}">${r.shots.map((s) => card(s, ctx)).join("")}</div>${!r.total ? `<div class="empty"><h2>${isFav ? "No matching favorites" : "No matching shots"}</h2><p>${isFav ? "Star a shot in the library to keep it here." : "Try a broader search, clear a filter, or import a reference."}</p></div>` : ""}${r.pages > 1 ? `<div class="pagination"><button data-page="-1" ${page === 1 ? "disabled" : ""}>Previous</button><span>Page ${page} of ${r.pages}</span><button data-page="1" ${page === r.pages ? "disabled" : ""}>Next</button></div>` : ""}`;
    $("#sort", body).onchange = guard(async (e) => {
      f.sort = e.target.value;
      page = 1;
      await load();
    });
    $("#multi", body).onclick = guard(async () => {
      selection = !selection;
      if (!selection) state.selected.clear();
      await load();
    });
    $("#pin-many", body).onclick = guard(async () => {
      if (!state.selected.size) return toast("Select a shot first");
      await ctx.pin([...state.selected]);
      ctx.openCanvas();
      selection = false;
      await load();
    });
    $$("[data-page]", body).forEach(
      (b) =>
        (b.onclick = guard(async () => {
          page += Number(b.dataset.page);
          await load();
          el.scrollIntoView();
        })),
    );
    $$(".shot-card", body).forEach((node, i) => {
      const shot = r.shots[i];
      node.ondragstart = (e) => {
        e.dataTransfer.setData("application/x-director-shot", shot.id);
        e.dataTransfer.effectAllowed = "copy";
      };
      const clip = state.desk.clips[shot.id];
      if (clip) {
        const preview = document.createElement("button");
        preview.className = "clip-preview";
        preview.textContent = "Preview clip";
        preview.onclick = () => {
          const image = $("img", node);
          const video = document.createElement("video");
          video.src = clip;
          video.muted = true;
          video.controls = true;
          video.playsInline = true;
          video.className = "tile-video";
          image.closest(".still").append(video);
          video.play().catch(() => {});
          video.onended = () => video.remove();
        };
        $(".still", node).append(preview);
      }
      $$("[data-inspect]", node).forEach(
        (b) => (b.onclick = guard(() => detail(shot, ctx))),
      );
      $("[data-pin]", node).onclick = guard(async () => {
        await ctx.pin([shot.id]);
        ctx.openCanvas();
      });
      $("[data-fave]", node).onclick = guard(async () => {
        await api("/api/desk/favorite", {
          id: shot.id,
          saved: !state.desk.favorites.includes(shot.id),
        });
        await ctx.refreshDesk();
        await load();
      });
      $("input", node).onchange = (e) => {
        if (e.target.checked) state.selected.add(shot.id);
        else state.selected.delete(shot.id);
        node.classList.toggle("selected", e.target.checked);
        $("#pin-many", body).textContent =
          `Pin selected (${state.selected.size})`;
      };
    });
  }
  $("#filters", el).onclick = () => {
    filterBox.hidden = !filterBox.hidden;
    $("#filters", el).setAttribute("aria-expanded", String(!filterBox.hidden));
    if (facets) filterControls();
  };
  const search = guard(async () => {
    clearTimeout(timer);
    const val = $("#search", el).value.trim();
    if (val) f.q = val;
    else delete f.q;
    page = 1;
    await load();
  });
  $(".searchbar", el).onsubmit = (e) => {
    e.preventDefault();
    search();
  };
  $("#search", el).oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(search, 180);
  };
  await load();
  async function checkForArrivals() {
    if (!el.isConnected) return;
    try {
      if (!document.hidden && !document.querySelector("dialog[open]") && !selection) {
        const {count} = await api("/api/library-size");
        if (count !== knownSize && el.isConnected) await load();
      }
    } catch {
      // Offline catch-up happens on the next poll or the next normal search.
    }
    if (el.isConnected) setTimeout(checkForArrivals, 45000);
  }
  setTimeout(checkForArrivals, 45000);
}
function importShot(ctx) {
  const box = modal(
    "Import a shot",
    `<form class="stack"><label>Reference image or clip<input name="file" type="file" accept="image/jpeg,image/png,image/webp,video/mp4" required></label><label>Shot title<input name="title" placeholder="Describe the subject or action" required maxlength="180"></label><div class="form-grid"><label>Shot type<input name="shot_size" list="shot-type-options" placeholder="Select or enter a shot type"><datalist id="shot-type-options">${["Extreme wide shot", "Wide shot", "Full shot", "Medium wide shot", "Medium shot", "Medium close-up", "Close-up", "Extreme close-up", "Insert shot", "Two shot", "Over-the-shoulder shot"].map(type => `<option value="${type}"></option>`).join("")}</datalist></label><label>Film or project<input name="film"></label><label>Credit<input name="attribution"></label></div><label>License or usage permission<input name="license" placeholder="Personal reference"></label><label>Tags<input name="tags" placeholder="Night, close-up, street"></label><label>Notes<textarea name="description" rows="2"></textarea></label><p class="muted">Images up to 16 MiB. MP4 clips up to 32 MiB.</p><button class="primary">Import into library</button><output></output></form>`,
  );
  const form = $("form", box);
  form.file.onchange = () => {
    if (!form.title.value && form.file.files[0])
      form.title.value = form.file.files[0].name.replace(/\.[^.]+$/, "");
  };
  form.onsubmit = guard(async (e) => {
    e.preventDefault();
    const file = form.file.files[0],
      clip = file.type === "video/mp4" || /\.mp4$/i.test(file.name);
    if (file.size > (clip ? 32 : 16) * 1024 * 1024)
      return toast("File is too large.");
    const button = $("button", form);
    button.disabled = true;
    try {
      const payload = formValues(form);
      delete payload.file;
      payload.tags = payload.tags
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
      payload[clip ? "video_base64" : "image_base64"] = await file64(file);
      await ctx.api(clip ? "/api/desk/import-clip" : "/api/shots", payload);
      await ctx.refreshDesk();
      ctx.state.filters = {};
      closeModal();
      toast("Shot imported");
      ctx.go("library");
    } catch (err) {
      $("output", form).textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });
}
async function mountSources(el, ctx) {
  const status = await ctx.api("/api/sources");
  el.innerHTML = `<header class="page-head"><div><h1>Shot sources</h1><p class="subhead">New references arrive while Director is running.</p></div><button class="primary" id="sync">Refresh now</button></header><p role="status" id="sync-status">${status.scheduler_running ? "Automatic refresh is on." : "Background refresh is off for this session."}</p>${(status.collection_errors || []).map(message => `<p role="alert">Film collection: ${h(message)}</p>`).join("")}<div class="sources">${status.sources.map((s) => `<section class="source-row"><div><h2>${h(s.name)}</h2><p>${h(s.status)}${s.last_success ? " / " + h(new Date(s.last_success).toLocaleString()) : ""}</p>${s.last_error ? `<p>${h(s.last_error)}</p>` : ""}</div><label>Every <input type="number" min="1" max="720" aria-label="Refresh interval in hours" value="${h(s.interval_hours)}" data-interval="${h(s.id)}"> hours</label><label><input type="checkbox" data-feed="${h(s.id)}" ${s.enabled ? "checked" : ""}> Enabled</label></section>`).join("")}</div><form id="add-feed" class="stack"><h2>Add a shot feed</h2><label>Name<input name="name" required></label><label>Public HTTPS JSON feed<input name="url" type="url" required placeholder="https://…"></label><button>Add feed</button></form>`;
  $("#sync", el).onclick = guard(async (e) => {
    e.currentTarget.disabled = true;
    $("#sync-status", el).textContent = "Checking sources…";
    await ctx.api("/api/sync", {});
    await mountSources(el, ctx);
  });
  $$("[data-feed],[data-interval]", el).forEach(
    (b) =>
      (b.onchange = guard(async () => {
        const src = status.sources.find(
          (s) => s.id === (b.dataset.feed || b.dataset.interval),
        );
        await ctx.api("/api/sources", {
          sources: [
            {
              ...src,
              enabled: b.dataset.feed ? b.checked : src.enabled,
              interval_hours: b.dataset.interval
                ? Number(b.value)
                : src.interval_hours,
            },
          ],
        });
        await mountSources(el, ctx);
      })),
  );
  $("#add-feed", el).onsubmit = guard(async (e) => {
    e.preventDefault();
    await ctx.api("/api/sources", {
      sources: [{ ...formValues(e.target), kind: "json", enabled: true }],
    });
    await mountSources(el, ctx);
  });
}

export { mountLibrary, importShot, mountSources };
