/* exported ZRAPaperPicker */
// Checkbox edits are a draft. Clear resets this chat immediately, even offline.
var ZRAPaperPicker = (() => {
  const t = (...args) => ZRAI18n.t(...args);
  const countLabel = (count) => t('已选 {0} 篇', count);
  const normalize = (value) => value.normalize('NFKC').toLowerCase();
  function availability(row) {
    if (row.localReason) return row.localReason;
    if (row.status === 'unavailable') return t('PDF 不可用');
    if (row.ocr_status === 'running') return t('OCR 处理中');
    if (row.ocr_status === 'queued' || row.status === 'awaiting_ocr')
      return t('等待 OCR');
    if (
      ['partial', 'failed'].includes(row.ocr_status) ||
      row.pending_pages?.length
    )
      return t('OCR 未完成');
    if (row.text_ready) return '';
    return row.status?.endsWith('failed') ? t('未获取正文') : t('正文待处理');
  }

  function papers(rows, saved) {
    // An explicit choice keeps the same attachment when the active tab changes.
    const grouped = new Map();
    for (const entry of rows) {
      const { row, record } = entry,
        key = row.library_id + ':' + record.item_key;
      const score = saved.has(row.source_id)
        ? 10
        : row.status === 'unavailable'
          ? 0
          : entry.current
            ? 5
            : entry.selectedPDF
              ? 4
              : row.text_ready
                ? 3
                : entry.open
                  ? 2
                  : 1;
      const old = grouped.get(key);
      const best = !old || score > old.score ? { ...entry, score } : old;
      best.open ||= entry.open || !!old?.open;
      best.current ||= entry.current || !!old?.current;
      best.selected ||= entry.selected || !!old?.selected;
      grouped.set(key, best);
    }
    const result = new Map();
    for (const {
      row,
      record,
      current,
      open,
      collectionIDs,
      inCollection,
      selected
    } of grouped.values()) {
      const title = record.title || row.title || row.attachment_key;
      const authors = (record.authors || []).filter(Boolean);
      const byline = [
        authors.slice(0, 2).join(', ') + (authors.length > 2 ? ' …' : ''),
        record.year
      ]
        .filter(Boolean)
        .join(' · ');
      result.set(row.source_id, {
        title,
        byline,
        libraryID: row.library_id,
        collectionIDs,
        current,
        open,
        inCollection,
        selected,
        blocked: row.status === 'unavailable',
        warning: availability(row),
        search: normalize(
          [
            title,
            ...authors,
            record.year,
            record.publicationTitle,
            record.DOI,
            ...(record.tags || [])
          ].join(' ')
        )
      });
    }
    for (const id of saved) {
      if (!result.has(id))
        result.set(id, {
          title: t('文献已移除或未同步'),
          search: '',
          blocked: true,
          warning: t('请取消勾选')
        });
    }
    return result;
  }

  // Local collection IDs are unique across libraries. Keep source IDs as the
  // sole selection key, including when a paper appears in several branches.
  function collectionRows(libraries, items, matches, expanded) {
    const folders = new Map(),
      roots = new Map();
    const folder = (id, name) => ({ id, name, children: [], papers: [] });
    for (const lib of libraries) {
      const root = folder(lib.id, lib.name);
      roots.set(lib.id, root);
      for (const c of lib.collections) folders.set(c.id, folder(c.id, c.name));
      for (const c of lib.collections)
        (folders.get(c.parentID) || root).children.push(folders.get(c.id));
    }
    for (const id of matches) {
      const paper = items.get(id);
      const root = roots.get(paper.libraryID);
      if (!root) continue; // A removed selection is still shown under Selected.
      const parents = paper.collectionIDs
        .map((key) => folders.get(key))
        .filter(Boolean);
      if (!parents.length) root.papers.push(id);
      for (const parent of parents) parent.papers.push(id);
    }
    const rows = [];
    function countBranch(node) {
      const ids = new Set(node.papers);
      for (const child of node.children)
        for (const id of countBranch(child)) ids.add(id);
      node.count = ids.size;
      return ids;
    }
    function append(node, level) {
      const open = expanded.has(node.id);
      rows.push({ folder: node, level, open });
      if (!open) return;
      for (const sub of node.children) append(sub, level + 1);
      for (const id of node.papers)
        rows.push({ id, parent: node.id, level: level + 1 });
      if (!node.papers.length && !node.children.length)
        rows.push({ note: t('此收藏夹暂无文献'), level: level + 1 });
    }
    for (const root of roots.values()) {
      if (root.papers.length) {
        const unfiled = folder('unfiled-' + root.id, t('未分类文献'));
        unfiled.papers = root.papers;
        root.children.push(unfiled);
      }
      if (!root.children.length) continue;
      if (libraries.length > 1) rows.push({ note: root.name, level: 0 });
      for (const sub of root.children) {
        countBranch(sub);
        append(sub, 0);
      }
    }
    return rows;
  }

  return class PaperPicker {
    constructor(view, parent, icon) {
      this.view = view;
      this.app = view.app;
      this.icon = (name) => icon(view.doc, name);
      const el = view.el;
      this.toggle = view.button(
        t('选择文献…'),
        () => (this.panel.hidden ? this.open() : this.close(true)),
        'zra-paper-toggle'
      );
      this.toggle.replaceChildren();
      this.toggle.setAttribute('aria-haspopup', 'dialog');
      this.toggle.setAttribute('aria-expanded', 'false');
      this.label = el('span');
      this.toggle.append(
        icon(view.doc, 'scope'),
        this.label,
        icon(view.doc, 'down')
      );
      parent.append(this.toggle);

      const panel = (this.panel = el('section', undefined, 'zra-paper-panel'));
      panel.hidden = true;
      panel.setAttribute('role', 'dialog');
      panel.setAttribute('aria-label', t('选择文献…'));
      view.composer.append(panel);
      const search = (this.search = el('input', undefined, 'zra-paper-search'));
      search.type = 'search';
      search.placeholder = t('搜索标题、作者或关键词');
      search.setAttribute('aria-label', search.placeholder);
      search.addEventListener('input', () => {
        if (search.value.trim() && !this.searching) {
          this.beforeSearch = this.tab;
          this.tab = 'all';
        }
        if (!search.value.trim() && this.searching)
          this.tab = this.beforeSearch;
        this.searching = !!search.value.trim();
        this.draw();
      });
      const tabs = el('div', undefined, 'zra-paper-tabs');
      this.tabs = new Map();
      for (const [key, caption] of [
        ['open', t('已打开')],
        ['inCollection', t('当前收藏')],
        ['all', t('全部文献')],
        ['picked', t('已选')]
      ]) {
        const tab = view.button(caption, () => {
          this.tab = key;
          this.draw();
        });
        this.tabs.set(key, tab);
        tabs.append(tab);
      }
      this.add = view.button(
        t('添加 Zotero 所选文献'),
        () => {
          for (const [id, paper] of this.items)
            if (paper.selected && !paper.blocked) this.draft.add(id);
          this.tab = 'picked';
          this.draw();
        },
        'zra-paper-add'
      );
      this.list = el('div', undefined, 'zra-paper-list');
      this.list.addEventListener('scroll', () => {
        if (
          this.list.scrollTop + this.list.clientHeight >=
          this.list.scrollHeight - 60
        )
          this.appendPage();
      });
      const footer = el('div', undefined, 'zra-paper-footer');
      this.total = el('span');
      this.total.setAttribute('aria-live', 'polite');
      this.clear = view.button(
        t('清空'),
        () => this.clearSelection(),
        'zra-paper-clear'
      );
      this.cancel = view.button(t('取消'), () => this.close(true));
      this.confirm = view.button(
        t('确定'),
        () => this.apply([...this.draft]),
        'zra-paper-confirm'
      );
      footer.append(this.total, this.clear, this.cancel, this.confirm);
      panel.append(search, tabs, this.add, this.list, footer);
    }

    contains(target) {
      return (
        this.panel.contains(target) ||
        this.toggle.contains(target) ||
        this.view.scope.wrap.contains(target)
      );
    }
    renderControl() {
      const count = this.app.pickedPapers?.length || 0;
      this.toggle.hidden = !count;
      this.view.scope.wrap.hidden = !!count;
      this.label.textContent = countLabel(count);
      this.toggle.setAttribute('aria-label', countLabel(count));
    }
    apply(ids) {
      if (!this.panel.hidden && this.cid !== this.app.conversation)
        return this.close();
      this.app.setPapers(ids);
      this.view.input.focus({ preventScroll: true });
    }
    clearSelection() {
      if (this.panel.hidden || this.cid !== this.app.conversation)
        return this.close();
      // Commit the reset even if the user dismisses the panel or is offline.
      // Leave the visible rows in place so a new choice needs no navigation.
      this.app.setPapers([], this);
      this.draft.clear();
      if (this.tab === 'picked') this.draw();
      else {
        for (const id of this.checks.keys()) this.syncChecks(id);
        this.update();
      }
      this.position();
      this.search.focus({ preventScroll: true });
    }
    position() {
      if (this.panel.hidden) return;
      const anchor = this.toggle.hidden ? this.view.scope.wrap : this.toggle;
      const top = anchor.getBoundingClientRect().top;
      this.panel.style.bottom =
        Math.round(
          this.view.composer.getBoundingClientRect().bottom - top + 4
        ) + 'px';
      this.panel.style.maxHeight =
        Math.max(
          150,
          Math.min(400, top - this.view.box.getBoundingClientRect().top - 10)
        ) + 'px';
    }
    close(focus = false) {
      if (this.panel.hidden) return;
      this.abort?.abort();
      this.view.win.clearTimeout(this.refreshTimer);
      this.panel.hidden = true;
      this.ready = false;
      this.toggle.setAttribute('aria-expanded', 'false');
      this.list.replaceChildren();
      this.items.clear();
      this.draft.clear();
      this.checks.clear();
      this.sources = null;
      this.rows = [];
      this.matches = [];
      if (focus)
        (this.toggle.hidden ? this.view.scope.select : this.toggle).focus({
          preventScroll: true
        });
    }
    async open() {
      this.close();
      this.view.closeModelMenu();
      this.view.closeHistory();
      this.view.closeIndex();
      this.abort = new this.view.win.AbortController();
      const { signal } = this.abort;
      this.cid = this.app.conversation;
      this.items = new Map();
      this.checks = new Map();
      this.sources = null;
      this.expanded = new Set();
      this.draft = new Set(this.app.pickedPapers);
      this.matches = [];
      this.searching = this.ready = false;
      this.search.value = '';
      this.tab = 'all';
      this.add.hidden = true;
      this.list.textContent = t('正在加载文献…');
      this.panel.hidden = false;
      this.toggle.setAttribute('aria-expanded', 'true');
      this.update();
      this.position();
      this.search.focus({ preventScroll: true });
      try {
        if (!this.cid) throw Error(t('请先连接本地运行组件。'));
        const sources = await this.app.paperCatalog(signal);
        if (signal.aborted || this.cid !== this.app.conversation) return;
        this.sources ??= sources;
        const rows = this.app.paperRows(this.sources);
        this.items = papers(rows, this.draft);
        const saved = this.draft.size > 0;
        // [] records an explicit clear. Do not silently re-check the reader.
        if (this.app.pickedPapers === null)
          for (const [id, paper] of this.items)
            if (paper.current && !paper.blocked) this.draft.add(id);
        const start = saved
          ? 'picked'
          : rows.some((r) => r.open)
            ? 'open'
            : rows.some((r) => r.inCollection)
              ? 'inCollection'
              : 'all';
        if (!this.searching) this.tab = start;
        else this.beforeSearch = start;
        this.ready = true;
        this.draw();
      } catch (e) {
        if (!signal.aborted) this.list.textContent = e.message;
      }
    }
    refresh(sources) {
      if (this.panel.hidden || this.cid !== this.app.conversation) return;
      if (sources) this.sources = sources;
      if (!this.ready) return;
      this.view.win.clearTimeout(this.refreshTimer);
      this.refreshTimer = this.view.win.setTimeout(() => {
        if (
          !this.ready ||
          this.panel.hidden ||
          this.cid !== this.app.conversation
        )
          return;
        this.items = papers(this.app.paperRows(this.sources), this.draft);
        this.draw(true);
      }, 80);
    }
    draw(keepPosition = false, reveal = 0) {
      if (!this.ready || this.panel.hidden) return;
      const terms = normalize(this.search.value.trim()).split(/\s+/);
      this.matches = [];
      for (const [id, paper] of this.items) {
        if (
          (this.tab === 'all' ||
            (this.tab === 'picked' ? this.draft.has(id) : paper[this.tab])) &&
          terms.every((term) => paper.search.includes(term))
        )
          this.matches.push(id);
      }
      const tree = this.tab === 'all' && !this.searching;
      // Keep rows in place when checking papers and expanding other folders.
      if (!tree)
        this.matches.sort(
          (a, b) => Number(this.draft.has(b)) - Number(this.draft.has(a))
        );
      this.rows = tree
        ? collectionRows(
            this.app.paperLibraries(),
            this.items,
            this.matches,
            this.expanded
          )
        : this.matches.map((id) => ({ id, level: 0 }));
      const scroll = keepPosition ? this.list.scrollTop : 0;
      const limit = keepPosition ? Math.max(40, this.offset, reveal) : 40;
      const focused =
        keepPosition && this.list.contains(this.view.doc.activeElement)
          ? this.view.doc.activeElement.dataset.key
          : null;
      this.list.replaceChildren();
      this.checks.clear();
      this.offset = 0;
      if (!this.rows.length)
        this.list.textContent = !this.items.size
          ? t('暂无已同步的 PDF，请检查文献处理设置。')
          : this.searching
            ? t('未找到匹配的文献')
            : t('此范围内暂无文献');
      this.appendPage(limit);
      this.list.scrollTop = scroll;
      if (focused) {
        const target = Array.from(
          this.list.querySelectorAll('[data-key]')
        ).find((node) => node.dataset.key === focused);
        target?.focus({ preventScroll: true });
      }
      this.update();
    }
    appendPage(size = 40) {
      if (!this.ready || this.panel.hidden) return;
      const end = Math.min(this.offset + size, this.rows.length);
      const el = this.view.el;
      for (; this.offset < end; this.offset++) {
        const { folder, open, note, id, level, parent } =
          this.rows[this.offset];
        const row = folder
          ? this.folderButton(folder, open)
          : note
            ? el('div', note, 'zra-paper-note')
            : this.paperRow(id, parent);
        row.style.marginInlineStart = Math.min(level, 5) * 14 + 'px';
        this.list.append(row);
      }
    }
    folderButton(folder, open) {
      const index = this.offset;
      const button = this.view.button(
        folder.name,
        () => {
          if (open) this.expanded.delete(folder.id);
          else this.expanded.add(folder.id);
          this.draw(true, index + 41);
        },
        'zra-paper-folder'
      );
      button.dataset.key = 'folder-' + folder.id;
      button.setAttribute('aria-expanded', String(open));
      button.replaceChildren(
        this.icon('down'),
        this.icon('scope'),
        this.view.el('span', folder.name)
      );
      button.append(this.view.el('small', String(folder.count)));
      return button;
    }
    syncChecks(id) {
      const checked = this.draft.has(id);
      for (const check of this.checks.get(id)) {
        check.checked = checked;
        check.disabled = this.items.get(id).blocked && !checked;
      }
    }
    paperRow(id, parent = '') {
      const el = this.view.el;
      const paper = this.items.get(id);
      const row = el('label', undefined, 'zra-paper-row');
      const check = el('input');
      check.type = 'checkbox';
      check.dataset.key = 'paper-' + parent + '-' + id;
      if (!this.checks.has(id)) this.checks.set(id, []);
      this.checks.get(id).push(check);
      check.checked = this.draft.has(id);
      check.disabled = paper.blocked && !check.checked;
      check.addEventListener('change', () => {
        if (check.checked) this.draft.add(id);
        else this.draft.delete(id);
        this.syncChecks(id);
        this.update();
      });
      const description = el('span');
      description.append(el('span', paper.title));
      const meta = el('small', paper.byline || '');
      if (paper.warning)
        meta.append(
          el(
            'span',
            (paper.byline ? ' · ' : '') + paper.warning,
            'zra-paper-warning'
          )
        );
      if (meta.textContent) description.append(meta);
      row.title = [paper.title, meta.textContent].filter(Boolean).join('\n');
      row.append(check, description);
      return row;
    }
    update() {
      for (const [key, button] of this.tabs) {
        button.disabled = !this.ready;
        button.setAttribute('aria-pressed', String(this.tab === key));
      }
      const n = this.draft.size;
      this.total.textContent = countLabel(n);
      this.clear.disabled = !n && !this.app.pickedPapers?.length;
      this.add.hidden =
        !this.ready ||
        this.searching ||
        !Array.from(this.items).some(
          ([id, p]) => p.selected && !p.blocked && !this.draft.has(id)
        );
      const reset = !n && this.app.pickedPapers?.length;
      this.confirm.disabled =
        !this.ready ||
        (!n && this.app.pickedPapers === null) ||
        [...this.draft].some((id) => this.items.get(id)?.blocked);
      this.confirm.textContent = reset ? t('回到当前文献') : t('确定');
      this.confirm.setAttribute('aria-label', this.confirm.textContent);
      this.confirm.title = this.confirm.textContent;
    }
  };
})();
