import {closeModal, guard, modal, modalSignal, toast} from './ui.js';
import {dragShot} from './canvas-dock.js';
import {mountClipPreview} from './clip-preview.js';

const TEXT_PAGE_SIZE = 80_000;
const DOCUMENT_LINKS = /(?<![!\\])\[([^\[\]\r\n]+)\]\((<[^<>\r\n]+>|[^()<>\r\n]+)\)/g;

function validatedMediaFragment(timing) {
  if (!timing) return '';
  const [start, end] = timing.slice(2).split(',').map(Number);
  if (!Number.isFinite(start) || (end !== undefined && (!Number.isFinite(end) || end <= start))) return '';
  return `#${timing}`;
}

export function textPageOffsets(text, markdown = false) {
  const offsets = [0];
  const links = markdown ? text.matchAll(DOCUMENT_LINKS) : null;
  let link;
  for (let start = 0; start < text.length;) {
    let end = Math.min(start + TEXT_PAGE_SIZE, text.length);
    if (end < text.length) {
      const newline = text.slice(start, end).lastIndexOf('\n');
      if (newline >= 0) {
        end = start + newline + 1;
      } else {
        const before = text.charCodeAt(end - 1);
        const after = text.charCodeAt(end);
        const splitsCharacter = before >= 0xd800 && before <= 0xdbff && after >= 0xdc00 && after <= 0xdfff;
        if (splitsCharacter || (before === 13 && after === 10)) end--;
        if (links) {
          link ??= links.next().value;
          while (link && link.index + link[0].length <= end) link = links.next().value;
          if (link && link.index > start && link.index < end && link[0].length <= TEXT_PAGE_SIZE) {
            end = link.index;
          }
        }
      }
    }
    offsets.push(end);
    start = end;
  }
  return offsets;
}

export function documentSections(text) {
  return Array.from(text.matchAll(/(?:^|\n)#{1,4}[ \t]+([^\r\n]*)/g), match => {
    const title = match[1].trimEnd();
    let end = title.length;
    while (title[end - 1] === '#') end--;
    return {title: title.slice(0, end).trimEnd(), offset: match.index + (match[0][0] === '\n' ? 1 : 0)};
  }).filter(section => section.title);
}

function sourceLine(text, number, firstLine = 1) {
  if (!Number.isSafeInteger(number) || number < firstLine) return null;
  let start = 0;
  for (let line = firstLine; line < number; line++) {
    const newline = text.indexOf('\n', start);
    if (newline < 0) return null;
    start = newline + 1;
  }
  const newline = text.indexOf('\n', start);
  return {number, start, end: newline < 0 ? text.length : newline};
}

// Rebase the workspace's supported routes without visiting an imported host or port.
export function referenceTarget(target, fromPath) {
  const local = target.replace(/^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d{1,5})?(?=\/)/, '');
  const shot = local.match(/^\/media\/([a-zA-Z0-9_-]{1,100})$/);
  if (shot) return {kind: 'shot', href: local, id: shot[1]};
  const clip = local.match(/^\/clips\/[0-9a-f]{32}\.(mp4|gif)(?:#t=\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)?)?$/);
  if (clip) return {kind: 'clip', href: local, video: clip[1] === 'mp4'};
  if (/^\/?#library(?:\?[^#\s]*)?$/.test(local)) {
    return {kind: 'library', href: local.replace(/^\//, '')};
  }

  let relative;
  try { relative = decodeURIComponent(local); }
  catch { return null; }
  if (!fromPath || relative.startsWith('/') || /[\\:?#\x00-\x1f\x7f]/.test(relative)) return null;
  if (!/\.[a-z0-9]+$/i.test(relative)) return null;
  const parts = fromPath.split('/').slice(0, -1);
  for (const part of relative.split('/')) {
    if (part === '..') {
      if (!parts.length) return null;
      parts.pop();
    } else if (part !== '.' && part) {
      parts.push(part);
    }
  }
  const path = parts.join('/');
  return path === fromPath ? null : {kind: 'document', path};
}

export async function mountKnowledge(container, api, inspectShot, canvas, {documentId, line} = {}) {
  container.innerHTML = `<style>
    .knowledge{color:var(--ink);max-width:1440px;margin:auto;font:14px/1.55 var(--body)}
    .knowledge h1{font:normal 3.65rem/.98 var(--serif);letter-spacing:-.025em;margin:0 0 5px}.knowledge h2{font-size:20px;margin:0 0 12px}
    .knowledge p{margin:6px 0 16px}.knowledge-muted{color:var(--muted)}.knowledge-toolbar{display:flex;gap:10px;flex-wrap:wrap;margin:24px 0 18px}
    .knowledge input,.knowledge select,.knowledge button{font:inherit;border:1px solid var(--edge);background:var(--pane);color:var(--ink);border-radius:5px;padding:10px 12px}
    .knowledge button,.knowledge a{cursor:pointer}.knowledge button:hover{border-color:var(--muted)}.knowledge input{flex:1;min-width:220px}
    .knowledge-main{display:grid;grid-template-columns:minmax(280px,380px) minmax(0,1fr);gap:24px;align-items:start}
    .knowledge-list{display:grid;gap:9px;max-height:72vh;overflow:auto;padding:2px}.knowledge-card{text-align:left;display:block;width:100%}
    .knowledge-card strong{display:block;font-size:14px}.knowledge-card span{display:block;font-size:11px;color:var(--muted);overflow-wrap:anywhere;margin-top:5px}
    .knowledge-card[aria-pressed=true]{border-color:var(--accent);background:var(--raised)}.knowledge-detail{min-width:0;background:var(--pane);border:1px solid var(--edge);border-radius:5px;padding:22px}
    .knowledge-content{white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;font:14px/1.7 ui-monospace,monospace;max-height:65vh;overflow:auto;padding:18px;background:var(--shade);border-radius:5px;margin-top:18px}
    .knowledge-detail img{display:block;width:100%;height:auto;margin-top:20px;max-height:80vh;object-fit:contain}.knowledge-detail a{color:var(--accent)}
    .knowledge-content button.knowledge-reference-link{display:inline;border:0;padding:0;background:transparent;color:var(--accent);text-decoration:underline;overflow-wrap:anywhere}
    .knowledge-content a[draggable=true]{cursor:grab}.knowledge-content a[draggable=true]:active{cursor:grabbing}
    .knowledge-back{display:block;margin-bottom:12px}
    .knowledge-meta{font-size:12px;color:var(--muted);overflow-wrap:anywhere}.knowledge-tabs{display:flex;gap:8px}.knowledge-tabs [aria-pressed=true],.knowledge .knowledge-use{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
    .knowledge-error{color:var(--issue)}.knowledge-pagination{display:flex;align-items:center;gap:12px;margin:16px 0}.knowledge-empty{padding:32px;text-align:center;color:var(--muted)}
    .knowledge-document-pages{flex-wrap:wrap}.knowledge-document-pages input{flex:none;min-width:0;width:5.5rem}.knowledge-content-paged{white-space:pre;overflow-wrap:normal;word-break:normal}
    .knowledge-outline{max-height:150px;overflow:auto;border-bottom:1px solid var(--edge);padding-bottom:12px;margin-top:14px}.knowledge-outline button{font-size:12px;padding:3px 6px;margin:2px;background:transparent;border-color:transparent;text-align:left}
    .knowledge-passage-nav{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin-top:14px}
    .knowledge-content mark{color:var(--accent-ink);background:var(--accent)}
    .knowledge-content mark :is(a,button.knowledge-reference-link){color:inherit}
    @media(max-width:800px){.knowledge-main{grid-template-columns:1fr}.knowledge-list{max-height:35vh}.knowledge-toolbar>*{width:100%}.knowledge h1{font-size:3rem}}
  </style><section class="knowledge" aria-label="Production field guide">
    <h1>Field guide</h1>
    <p class="knowledge-muted">Practical production skills, original notes and visual maps. Local references retain their sources and file hashes.</p>
    <div class="knowledge-tabs"><button type="button" data-mode="skills" aria-pressed="true">Production skills</button><button type="button" data-mode="documents" aria-pressed="false">Documents & maps</button></div>
    <div class="knowledge-toolbar"><input type="search" aria-label="Search skills and reference content" placeholder="Search skills and reference content…"><select aria-label="Topic"><option value="">All topics</option></select><select aria-label="Skill edition"><option value="">All skill editions</option><option value="public">Bundled</option><option value="private">Private</option></select><select aria-label="Collection" hidden><option value="">All collections</option></select><select aria-label="File type" hidden><option value="">All file types</option></select></div>
    <p class="knowledge-meta" role="status" data-status>Loading local references…</p>
    <div class="knowledge-main"><div><div class="knowledge-list" aria-label="Reference results"></div><div class="knowledge-pagination"><button type="button" data-prev>Previous</button><span data-page></span><button type="button" data-next>Next</button></div></div><article class="knowledge-detail"><h2>Select a reference</h2><p class="knowledge-muted">Read the complete original, inspect a visual map, or use a topic skill to turn references into a concrete production decision.</p></article></div>
  </section>`;
  const find = s => container.querySelector(s);
  const all = s => [...container.querySelectorAll(s)];
  const search = find('input');
  const [topic, edition, collection, type] = all('select');
  const list = find('.knowledge-list');
  const detail = find('.knowledge-detail');
  const status = find('[data-status]');
  const previous = find('[data-prev]'), next = find('[data-next]');
  let page = 1, mode = 'skills', timer, generation = 0, detailGeneration = 0;
  let selectedId = null;
  const skillEdition = skill => skill.scope === 'public' ? 'Bundled skill' : skill.kind === 'task-skill' ? 'Private task edition' : 'Private topic guide';
  const textElement = (tag, text, className) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const fill = (select, values) => {
    for (const item of values) {
      const option = document.createElement('option');
      option.value = typeof item === 'string' ? item : item.id;
      option.textContent = typeof item === 'string' ? item.replaceAll('_', ' ') : item.title;
      select.append(option);
    }
  };
  function showError(error) {
    status.textContent = `Unable to load references: ${error.message || error}`;
    status.classList.add('knowledge-error');
  }
  function paginateText(content, text, markdown, render) {
    const offsets = textPageOffsets(text, markdown);
    const total = offsets.length - 1;
    const navigation = textElement('nav', '', 'knowledge-pagination knowledge-document-pages');
    navigation.setAttribute('aria-label', 'Document preview pages');
    const previous = textElement('button', 'Previous page');
    const next = textElement('button', 'Next page');
    previous.type = next.type = 'button';
    const field = document.createElement('input');
    field.type = 'number';
    field.min = '1';
    field.max = String(total);
    field.setAttribute('aria-label', 'Jump to document page');
    const status = textElement('span', '');
    status.setAttribute('role', 'status');
    navigation.append(previous, field, status, next);
    let page = 0;
    function renderPage(index = page) {
      page = Math.min(total - 1, Math.max(0, index));
      field.value = String(page + 1);
      status.textContent = `Page ${page + 1} of ${total}`;
      previous.disabled = page === 0;
      next.disabled = page === total - 1;
      render(offsets[page], offsets[page + 1], page);
      content.setAttribute('aria-label', `Reference text, page ${page + 1} of ${total}`);
      content.scrollTop = 0;
      content.scrollLeft = 0;
    }
    function jumpToPage() {
      const requested = field.valueAsNumber;
      const index = Math.min(total, Math.max(1, requested)) - 1;
      if (Number.isInteger(requested) && index !== page) renderPage(index);
      else field.value = String(page + 1);
    }
    field.onchange = jumpToPage;
    field.onkeydown = event => { if (event.key === 'Enter') jumpToPage(); };
    previous.onclick = () => renderPage(page - 1);
    next.onclick = () => renderPage(page + 1);
    function jumpToOffset(offset) {
      const index = offsets.findIndex(end => end > offset) - 1;
      renderPage(index < 0 ? total - 1 : index);
    }
    return {navigation, renderPage, jumpToOffset, currentPage: () => page};
  }
  function openClip(reference, title, shotId) {
    const body = modal(title, '<div class="detail-view stack"></div>', true);
    const signal = modalSignal(body);
    const view = body.firstElementChild;
    const [source, timing] = reference.href.split('#');
    window.addEventListener('hashchange', closeModal, {signal});
    window.addEventListener('pagehide', closeModal, {signal, once: true});
    const media = document.createElement(reference.video ? 'video' : 'img');
    media.draggable = false;
    if (reference.video) {
      media.controls = true;
      media.preload = 'metadata';
      media.playsInline = true;
    } else {
      media.className = 'detail-image';
      media.alt = title;
    }
    view.append(media);
    const actions = textElement('div', '', 'row');
    const download = textElement('a', 'Download clip');
    download.href = source;
    download.download = '';
    actions.append(download);
    view.append(actions);
    if (shotId) {
      const pin = textElement('button', 'Pin to canvas', 'primary');
      pin.type = 'button';
      pin.setAttribute('aria-label', 'Pin to canvas');
      pin.title = 'Drag to Canvas or click to pin';
      dragShot(pin, shotId);
      pin.onclick = guard(async () => {
        pin.disabled = true;
        try {
          await canvas.pin([shotId]);
          if (!signal.aborted) closeModal();
          canvas.open();
        } finally {
          pin.disabled = false;
        }
      });
      actions.prepend(pin);
      if (timing) {
        view.append(textElement('p', 'Pinning adds the full original clip to the canvas.', 'muted'));
      }
      const preview = textElement('div', '');
      view.append(preview);
      mountClipPreview(preview, {
        id: shotId, video: media, manual: true, signal, mediaFragment: validatedMediaFragment(timing),
      });
    } else {
      media.onerror = () => toast('This clip could not be opened in the current workspace.');
    }
    media.src = reference.href;
  }
  async function findLinkedDocument(doc, path, isCurrent) {
    const params = new URLSearchParams({q: path, collection: doc.collection, page_size: 100});
    for (let page = 1; isCurrent(); page++) {
      params.set('page', page);
      const result = await api(`/api/knowledge?${params}`);
      const match = result.documents.find(item => item.source_root === doc.source_root && item.relative_path === path);
      if (match) return match;
      if (page * result.page_size >= result.total) break;
    }
    if (isCurrent()) throw Error('Import the linked document into this workspace to open it.');
  }
  function renderDocumentText(content, doc, trail, start = 0, end = doc.text.length, page = 0) {
    // Keep imported markup as text. Construct controls only for recognized local references.
    const fragment = document.createDocumentFragment();
    const request = detailGeneration;
    const stillLinks = [];
    const clipLinks = [];
    let mediaLookup;
    const markers = doc.sections.filter(section => section.offset >= start && section.offset < end);
    if (doc.citation && doc.citation.start <= end && doc.citation.end >= start) {
      markers.push({offset: Math.max(start, doc.citation.start), highlight: true},
        {offset: Math.min(end, doc.citation.end), highlight: false});
      markers.sort((a, b) => a.offset - b.offset);
    }
    let markerIndex = 0;
    let target = fragment;
    function appendText(from, to) {
      while (markers[markerIndex]?.offset <= to) {
        const boundary = markers[markerIndex++];
        target.append(doc.text.slice(from, boundary.offset));
        if (boundary.highlight === true) {
          const mark = document.createElement('mark');
          mark.dataset.line = doc.citation.number;
          fragment.append(mark);
          target = mark;
        } else if (boundary.highlight === false) {
          target = fragment;
        } else {
          const marker = document.createElement('span');
          marker.dataset.sectionOffset = String(boundary.offset);
          target.append(marker);
        }
        from = boundary.offset;
      }
      target.append(doc.text.slice(from, to));
    }
    let offset = start;
    for (const match of doc.markdown ? doc.text.matchAll(DOCUMENT_LINKS) : []) {
      if (match.index >= end) break;
      const matchEnd = match.index + match[0].length;
      if (match.index < start || matchEnd > end) continue;
      const [, label, destination] = match;
      const address = destination.trim().replace(/^<(.+)>$/, '$1');
      const reference = referenceTarget(address, doc.relative_path);
      if (!reference) continue;
      appendText(offset, match.index);
      const control = textElement(reference.kind === 'document' ? 'button' : 'a', label);
      if (reference.kind === 'document') {
        control.type = 'button';
        control.className = 'knowledge-reference-link';
      } else {
        control.href = reference.href;
      }
      const clipPath = reference.kind === 'clip' ? reference.href.split('#', 1)[0] : '';
      if (reference.kind === 'shot' || reference.kind === 'clip') {
        control.draggable = false;
        if (reference.kind === 'shot') stillLinks.push({control, id: reference.id});
        else if (reference.video) clipLinks.push({control, path: clipPath});
      }
      if (reference.kind !== 'library') {
        control.onclick = guard(async event => {
          if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
          event.preventDefault();
          const isCurrent = () => request === detailGeneration && control.isConnected;
          if (reference.kind === 'shot') {
            const shot = await api(`/api/shots/${encodeURIComponent(reference.id)}`);
            if (isCurrent()) inspectShot(shot);
          } else if (reference.kind === 'clip') {
            const matches = await mediaLookup;
            if (isCurrent()) openClip(reference, label, matches?.clips[clipPath]);
          } else {
            const linked = await findLinkedDocument(doc, reference.path, isCurrent);
            if (linked && isCurrent()) {
              const previous = {id: doc.id, title: doc.title, position: {...doc.position, page, scrollTop: content.scrollTop}};
              await openDocument(linked.id, [...trail, previous], {}, true);
            }
          }
        });
      }
      target.append(control);
      offset = matchEnd;
    }
    appendText(offset, end);
    content.replaceChildren(fragment);
    if (!canvas || (!stillLinks.length && !clipLinks.length)) return;
    const shots = [...new Set(stillLinks.map(({id}) => id))];
    const clips = [...new Set(clipLinks.map(({path}) => path))];
    mediaLookup = canvas.resolve(shots, clips).then(matches => {
      if (request !== detailGeneration) return null;
      const activeShots = new Set(matches.shots);
      for (const {control, id} of stillLinks) {
        if (!control.isConnected || !activeShots.has(id)) continue;
        control.title = 'Drag to Canvas';
        dragShot(control, id);
      }
      for (const {control, path} of clipLinks) {
        const id = matches.clips[path];
        if (!control.isConnected || !id) continue;
        control.title = 'Drag the full clip to Canvas';
        dragShot(control, id);
      }
      return matches;
    }).catch(() => null);
  }
  function scrollToSourceLine(content) {
    const mark = content.querySelector('mark[data-line]');
    if (mark) content.scrollTop = Math.max(0, mark.getBoundingClientRect().top -
      content.getBoundingClientRect().top - content.clientHeight / 3);
  }
  async function openDocument(id, trail = [], position = {}, moveFocus = false) {
    const request = ++detailGeneration;
    const hasLine = Number.isSafeInteger(position.line) && position.line > 0;
    const query = hasLine ? "?" + new URLSearchParams({line: position.line}) : "";
    try {
      const doc = await api(`/api/knowledge/documents/${encodeURIComponent(id)}${query}`);
      if (request !== detailGeneration || !container.isConnected) return;
      if (!doc) throw new Error('Reference not found.');
      selectedId = id;
      for (const card of list.children) card.setAttribute('aria-pressed', String(card.dataset.id === id));
      const heading = textElement('h2', doc.title);
      detail.replaceChildren(heading);
      if (trail.length) {
        const previous = trail.at(-1);
        const back = textElement('button', `Back to ${previous.title}`, 'knowledge-back');
        back.type = 'button';
        back.onclick = () => openDocument(previous.id, trail.slice(0, -1), previous.position, true);
        heading.before(back);
      }
      detail.append(textElement('p', `${doc.collection.replaceAll('_', ' ')} / ${doc.category.replaceAll('_', ' ')}`, 'knowledge-meta'));
      const original = document.createElement('a');
      original.href = `/knowledge-files/${encodeURIComponent(doc.id)}`;
      original.download = doc.filename;
      original.textContent = 'Download original file';
      detail.append(original);
      const provenance = document.createElement('details');
      provenance.append(textElement('summary', 'Source & integrity'));
      provenance.append(textElement('p', `Original: ${doc.original_path}\nSHA-256: ${doc.sha256}\nSize: ${doc.bytes.toLocaleString()} bytes\nSource modification: ${doc.modified_at}`, 'knowledge-meta'));
      detail.append(provenance);
      const markdown = /\.(?:md|markdown)$/i.test(doc.filename);
      if (doc.type === 'image') {
        const image = document.createElement('img');
        image.src = `/knowledge-files/${encodeURIComponent(doc.id)}`;
        image.alt = doc.title;
        image.loading = 'lazy';
        detail.append(image);
        if (doc.visual_notes?.summary) {
          detail.append(textElement('p', doc.visual_notes.summary, 'knowledge-meta'));
          detail.append(textElement('p', doc.visual_notes.correction || '', 'knowledge-meta'));
        }
        if (doc.working_edition?.text) {
          const companion = document.createElement('details');
          companion.append(textElement('summary', 'Improved working companion'));
          companion.append(textElement('pre', doc.working_edition.text, 'knowledge-content'));
          detail.append(companion);
        }
      } else if (doc.type === 'text' && hasLine && Number.isSafeInteger(doc.text_start_line)) {
        const nav = textElement('div', '', 'knowledge-passage-nav');
        const range = doc.text_start_line === doc.text_end_line ? `Line ${doc.text_start_line}` :
          `Lines ${doc.text_start_line}–${doc.text_end_line}`;
        const full = textElement('button', 'Read full document');
        full.type = 'button';
        full.onclick = () => openDocument(id, trail, {highlightLine: doc.text_line}, true);
        const summary = 'Matched passage · ' + range + (doc.text_truncated ? ' · Preview shortened' : '');
        nav.append(textElement('span', summary, 'knowledge-meta'), full);
        const content = textElement('pre', '', 'knowledge-content knowledge-passage');
        const citation = sourceLine(doc.text, doc.text_line, doc.text_start_line);
        renderDocumentText(content, {...doc, markdown, sections: [], citation, position: {line: doc.text_line}}, trail);
        content.tabIndex = 0;
        content.setAttribute('aria-label', `Source text, with line ${doc.text_line} highlighted`);
        detail.append(nav, content);
        if (position.scrollTop != null) content.scrollTop = position.scrollTop;
        else scrollToSourceLine(content);
      } else if (doc.type === 'text') {
        detail.append(textElement('p', 'Complete original text and an improved working companion. Historical model, pricing and token-effectiveness claims need verification before production.', 'knowledge-meta'));
        const content = textElement('pre', '', 'knowledge-content');
        const sections = markdown ? documentSections(doc.text) : [];
        const citation = sourceLine(doc.text, position.highlightLine);
        const preview = {...doc, markdown, sections, citation, position: {highlightLine: position.highlightLine}};
        const paged = doc.text.length > TEXT_PAGE_SIZE ? paginateText(content, doc.text, markdown, (start, end, page) => {
          if (markdown || citation) renderDocumentText(content, preview, trail, start, end, page);
          else content.textContent = doc.text.slice(start, end);
        }) : null;
        const renderOriginal = (page) => {
          content.setAttribute('aria-label', 'Complete reference text');
          if (paged) {
            paged.navigation.hidden = false;
            if (!markdown) content.classList.add('knowledge-content-paged');
            if (page == null && citation) paged.jumpToOffset(citation.start);
            else paged.renderPage(page);
          } else if (markdown || citation) {
            renderDocumentText(content, preview, trail);
          } else {
            content.textContent = doc.text;
          }
        };
        renderOriginal(position.page);
        content.tabIndex = 0;
        let outline;
        if (doc.working_edition?.text) {
          const toggle = textElement('button', 'Read improved working companion');
          toggle.type = 'button';
          let working = false;
          toggle.onclick = () => {
            working = !working;
            if (outline) outline.hidden = working;
            if (working) {
              if (paged) {
                paged.navigation.hidden = true;
                content.classList.remove('knowledge-content-paged');
              }
              content.setAttribute('aria-label', 'Improved working companion');
              content.textContent = doc.working_edition.text;
            } else {
              renderOriginal(paged?.currentPage());
            }
            toggle.textContent = working ? 'Read complete preserved original' : 'Read improved working companion';
            content.scrollTop = 0;
          };
          detail.append(toggle);
        }
        const outlineItems = markdown ? sections : paged ? [] : (doc.headings || []).map(title => ({title}));
        if (outlineItems.length) {
          outline = document.createElement('details');
          outline.className = 'knowledge-outline';
          outline.append(textElement('summary', `Document outline · ${outlineItems.length} sections`));
          const lines = markdown ? [] : doc.text.split('\n');
          for (const heading of outlineItems) {
            const button = textElement('button', heading.title.replaceAll('**', ''));
            button.type = 'button';
            button.onclick = () => {
              if (markdown) {
                paged?.jumpToOffset(heading.offset);
                const marker = content.querySelector(`[data-section-offset="${heading.offset}"]`);
                if (marker) content.scrollTop += marker.getBoundingClientRect().top - content.getBoundingClientRect().top -
                  parseFloat(getComputedStyle(content).paddingTop);
              } else {
                const line = Math.max(0, lines.findIndex(text => text.includes(heading.title)));
                content.scrollTop = line * parseFloat(getComputedStyle(content).lineHeight);
              }
              content.focus({preventScroll: true});
            };
            outline.append(button);
          }
          detail.append(outline);
        }
        if (paged) detail.append(paged.navigation);
        detail.append(content);
        if (position.scrollTop != null) content.scrollTop = position.scrollTop;
        else if (citation) scrollToSourceLine(content);
      } else {
        detail.append(textElement('p', 'This original is preserved for download. Inline display is available for text and raster image references.'));
      }
      if (moveFocus) {
        heading.tabIndex = -1;
        heading.focus();
      }
    } catch (error) {
      if (request === detailGeneration && container.isConnected) {
        const retry = textElement('button', 'Try again');
        retry.type = 'button';
        retry.onclick = () => openDocument(id, trail, position, moveFocus);
        detail.replaceChildren(textElement('h2', 'Unable to open reference'),
          textElement('p', error.message || 'The reference is unavailable.', 'knowledge-error'), retry);
      }
    }
  }
  async function openSkill(id) {
    const request = ++detailGeneration;
    try {
      const skill = await api(`/api/knowledge/skills/${encodeURIComponent(id)}`);
      if (request !== detailGeneration || !container.isConnected) return;
      if (!skill) throw new Error('Skill not found.');
      detail.replaceChildren(textElement('h2', skill.title));
      detail.append(textElement('p', skill.description));
      detail.append(textElement('p', `${skillEdition(skill)} · ${skill.path}`, 'knowledge-meta'));
      const use = textElement('button', 'Use in AI chat', 'knowledge-use');
      use.type = 'button';
      use.onclick = () => window.dispatchEvent(new CustomEvent('director:use-skill', {
        detail: {name: skill.scope === 'private' ? skill.id : skill.canonical_name || skill.name},
      }));
      detail.append(use);
      const copy = textElement('button', 'Copy skill instructions');
      copy.type = 'button';
      copy.onclick = async () => {
        try { await navigator.clipboard.writeText(skill.text); copy.textContent = 'Copied'; }
        catch { copy.textContent = 'Select and copy the text below'; }
      };
      detail.append(copy, textElement('pre', skill.text, 'knowledge-content'));
      const refs = textElement('div', skill.document_ids.length ? 'Local source references' : 'This bundled skill is ready to use. Import local references to add source context.');
      for (const id of skill.document_ids) {
        const reference = skill.references?.find(item => item.id === id);
        const button = textElement('button', reference?.filename || `Open reference ${skill.document_ids.indexOf(id) + 1}`);
        button.type = 'button';
        button.style.margin = '4px';
        button.onclick = () => openDocument(id);
        refs.append(button);
      }
      detail.append(refs);
    } catch (error) { if (request === detailGeneration) showError(error); }
  }
  async function load() {
    const request = ++generation;
    try {
      status.classList.remove('knowledge-error');
      const params = new URLSearchParams({q: search.value, topic: topic.value, collection: collection.value, type: type.value, page, page_size: 30});
      const response = await api(mode === 'skills' ? '/api/knowledge/skills?compact=1' : `/api/knowledge?${params}`);
      if (request !== generation || !container.isConnected) return;
      list.replaceChildren();
      if (mode === 'skills') {
        if (topic.options.length === 1) fill(topic, response.topics || []);
        const items = response.skills.filter(skill => (!edition.value || skill.scope === edition.value)
          && (!topic.value || skill.topic === topic.value || skill.id === topic.value)
          && (!search.value || (skill.title + ' ' + skill.description).toLowerCase().includes(search.value.toLowerCase())));
        status.textContent = `${items.length} production skills and guides`;
        for (const skill of items) {
          const card = textElement('button', '', 'knowledge-card');
          card.type = 'button';
          const references = skill.reference_count ?? skill.document_ids?.length ?? 0;
          card.append(textElement('strong', skill.title), textElement('span', `${skillEdition(skill)} · ${references} local references`));
          card.onclick = () => openSkill(skill.id);
          list.append(card);
        }
        previous.disabled = next.disabled = true;
        find('[data-page]').textContent = '';
      } else {
        if (collection.options.length === 1) fill(collection, response.facets.collection);
        if (type.options.length === 1) fill(type, response.facets.type);
        if (topic.options.length === 1) fill(topic, response.topics);
        status.textContent = `${response.total} references · Full-content search · Private on this computer`;
        for (const doc of response.documents) {
          const card = textElement('button', '', 'knowledge-card');
          card.type = 'button'; card.dataset.id = doc.id;
          card.setAttribute('aria-pressed', String(selectedId === doc.id));
          card.append(textElement('strong', doc.title), textElement('span', `${doc.type === 'image' ? 'VISUAL MAP' : doc.type.toUpperCase()} · ${doc.category.replaceAll('_', ' ')} · ${Math.ceil(doc.bytes / 1024)} KB`));
          card.onclick = () => openDocument(doc.id);
          list.append(card);
        }
        previous.disabled = page <= 1;
        next.disabled = page * response.page_size >= response.total;
        find('[data-page]').textContent = `${page} / ${Math.max(1, Math.ceil(response.total / response.page_size))}`;
      }
      if (!list.children.length) list.append(textElement('p', 'No matching references. Try another topic or search term.', 'knowledge-empty'));
    } catch (error) { if (request === generation) showError(error); }
  }
  search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => {page = 1; load();}, 180); };
  for (const select of [topic, edition, collection, type]) select.onchange = () => {page = 1; load();};
  previous.onclick = () => {page--; load();};
  next.onclick = () => {page++; load();};
  function setMode(value) {
    mode = value;
    page = 1;
    for (const tab of all('[data-mode]')) tab.setAttribute('aria-pressed', String(tab.dataset.mode === mode));
    collection.hidden = type.hidden = mode === 'skills';
    edition.hidden = mode !== 'skills';
  }
  for (const button of all('[data-mode]')) button.onclick = () => { setMode(button.dataset.mode); load(); };
  if (documentId) {
    setMode('documents');
    await Promise.all([load(), openDocument(documentId, [], {line}, true)]);
  } else {
    await load();
  }
  return () => { clearTimeout(timer); generation++; detailGeneration++; };
}
