/* Private references: all imported content is rendered as text, never HTML. */
export async function mountKnowledge(container, api) {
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
    .knowledge-meta{font-size:12px;color:var(--muted);overflow-wrap:anywhere}.knowledge-tabs{display:flex;gap:8px}.knowledge-tabs [aria-pressed=true],.knowledge .knowledge-use{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
    .knowledge-error{color:var(--issue)}.knowledge-pagination{display:flex;align-items:center;gap:12px;margin:16px 0}.knowledge-empty{padding:32px;text-align:center;color:var(--muted)}
    .knowledge-outline{max-height:150px;overflow:auto;border-bottom:1px solid var(--edge);padding-bottom:12px;margin-top:14px}.knowledge-outline button{font-size:12px;padding:3px 6px;margin:2px;background:transparent;border-color:transparent;text-align:left}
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
  async function openDocument(id) {
    const request = ++detailGeneration;
    try {
      const doc = await api(`/api/knowledge/documents/${encodeURIComponent(id)}`);
      if (request !== detailGeneration || !container.isConnected) return;
      if (!doc) throw new Error('Reference not found.');
      selectedId = id;
      for (const card of list.children) card.setAttribute('aria-pressed', String(card.dataset.id === id));
      detail.replaceChildren(textElement('h2', doc.title));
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
      } else if (doc.type === 'text') {
        detail.append(textElement('p', 'Complete original text and an improved working companion. Historical model, pricing and token-effectiveness claims need verification before production.', 'knowledge-meta'));
        const content = textElement('pre', doc.text, 'knowledge-content');
        content.tabIndex = 0;
        content.setAttribute('aria-label', 'Complete reference text');
        if (doc.working_edition?.text) {
          const toggle = textElement('button', 'Read improved working companion');
          toggle.type = 'button';
          let working = false;
          toggle.onclick = () => {
            working = !working;
            content.textContent = working ? doc.working_edition.text : doc.text;
            toggle.textContent = working ? 'Read complete preserved original' : 'Read improved working companion';
            content.scrollTop = 0;
          };
          detail.append(toggle);
        }
        if (doc.headings?.length) {
          const outline = document.createElement('details');
          outline.className = 'knowledge-outline';
          outline.append(textElement('summary', `Document outline · ${doc.headings.length} sections`));
          const lines = doc.text.split('\n');
          for (const heading of doc.headings) {
            const button = textElement('button', heading.replaceAll('**', ''));
            button.type = 'button';
            button.onclick = () => {
              const index = lines.findIndex(line => line.includes(heading));
              content.scrollTop = Math.max(0, index) * parseFloat(getComputedStyle(content).lineHeight);
              content.focus({preventScroll: true});
            };
            outline.append(button);
          }
          detail.append(outline);
        }
        detail.append(content);
      } else {
        detail.append(textElement('p', 'This original is preserved for download. Inline display is available for text and raster image references.'));
      }
    } catch (error) { if (request === detailGeneration) showError(error); }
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
      const response = await api(mode === 'skills' ? '/api/knowledge/skills' : `/api/knowledge?${params}`);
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
          card.append(textElement('strong', skill.title), textElement('span', `${skillEdition(skill)} · ${skill.document_ids.length} local references`));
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
  for (const button of all('[data-mode]')) button.onclick = () => {
    mode = button.dataset.mode;
    page = 1;
    for (const tab of all('[data-mode]')) tab.setAttribute('aria-pressed', String(tab === button));
    collection.hidden = type.hidden = mode === 'skills';
    edition.hidden = mode !== 'skills';
    load();
  };
  await load();
  return () => { clearTimeout(timer); generation++; detailGeneration++; };
}
