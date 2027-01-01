/* exported ZRAChatView */
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
/* The sidebar and expanded chrome window share this view. Keep the composer and
   message elements mounted while streaming; the adapter owns the research state. */
var ZRAChatView = (() => {
  const svgNS = 'http://www.w3.org/2000/svg';
  const paths = {
    shieldRead: 'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M8 12l3 3 5-6',
    shieldWrite:
      'M20 10V6l-8-4-9 4v5q0 7 8 10 M8 9h7 M8 13h4 M14 19l5-5 2 2-5 5-3 1z',
    shieldFull: 'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M12 7v6 M12 16v.2',
    down: 'm6 9 6 6 6-6',
    up: 'm6 14 6-6 6 6',
    plus: 'M12 5v14M5 12h14',
    expand: 'M14 4h6v6m0-6-7 7M10 20H4v-6m0 6 7-7',
    collapse: 'M20 4l-7 7m0-6v6h6M4 20l7-7m0 6v-6H5',
    settings:
      'M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z M9.5 3h5l.6 2.3 2 .9 2.1-.7 2 3.5-1.6 1.6.1 2.3 1.5 1.5-2 3.5-2.2-.6-2 .9-.6 2.2h-4.8L9 18.2l-2-.9-2.2.6-2-3.5 1.5-1.5.1-2.3-1.6-1.6 2-3.5 2.1.7 2-.9z',
    send: 'M12 19V5m-6 6 6-6 6 6',
    stop: 'M6 6h12v12H6z',
    branch:
      'M6 3v13 M6 16a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5 M18 3a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5 M18 8c0 6-12 3-12 8',
    copy: 'M9 8h10v13H9z M15 8V3H4v13h5',
    source:
      'M3 5.5c3-1.1 6-.6 9 1.4 3-2 6-2.5 9-1.4v13c-3-1.1-6-.6-9 1.4-3-2-6-2.5-9-1.4z M12 7v13',
    close: 'm6 6 12 12M18 6 6 18',
    quote: 'M5 8h5v6H6c0 2-1 3-2 4M14 8h5v6h-4c0 2-1 3-2 4',
    edit: 'm14 5 5 5M4 20l5-1L20 8l-5-5L4 14z',
    check: 'm5 12 4 4 10-10',
    scope: 'M3 6h7l2 2h9v11H3z',
    latest: 'M12 5v13m-5-5 5 5 5-5',
    globe:
      'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3c-5 5-5 13 0 18 M12 3c5 5 5 13 0 18',
    capture: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5 M8 8h8v8H8z'
  };
  const scopes = [
    ['all', zraT('全部文献'), zraT('全部已同步文献')],
    ['selected', zraT('当前文献'), zraT('当前 PDF／所选文献')],
    ['collection', zraT('当前收藏'), zraT('当前收藏（不含子收藏）')],
    ['collection-tree', zraT('收藏及子收藏'), zraT('当前收藏（含子收藏）')]
  ];
  function icon(doc, name) {
    const svg = doc.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('width', '18');
    svg.setAttribute('height', '18');
    const path = doc.createElementNS(svgNS, 'path');
    path.setAttribute('d', paths[name]);
    path.setAttribute('fill', name === 'stop' ? 'currentColor' : 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '1.65');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    svg.append(path);
    return svg;
  }
  function dateText(stamp) {
    if (!stamp) return '';
    const d = new Date(stamp);
    if (!Number.isFinite(d.getTime())) return '';
    return new Intl.DateTimeFormat(
      typeof ZRAI18n === 'undefined' ? 'zh-CN' : ZRAI18n.locale,
      {
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23'
      }
    ).format(d);
  }
  function eventsOf(detail) {
    try {
      const rows = JSON.parse(detail.diagnostics || '[]');
      return Array.isArray(rows) ? rows : [];
    } catch {
      return [];
    }
  }
  function coverage(body, detail) {
    if (!detail) return null;
    const events = eventsOf(detail);
    const discoveries = events.filter(
      (e) => e.phase === '检索' && e.action === '三路候选发现'
    );
    const ids = new Set(
      discoveries.flatMap((e) => e.details?.rerank_order || [])
    );
    const result = { notes: [], scope: detail.scope || {} };
    // Compare whole trailing DOM nodes against independently logged producer
    // events. Preserve unmatched prose, scholarly limitations, and citations.
    const tail = () => body.lastElementChild;
    const plain = (node) => node?.localName === 'p' && !node.childElementCount;
    const p = tail();
    const counts =
      plain(p) &&
      /^检索范围：本轮返回 (\d+) 篇候选，其中 (\d+) 篇尚无完成的核查记录。$/.exec(
        p.textContent.trim()
      );
    if (
      counts &&
      discoveries.length &&
      Number(counts[1]) === ids.size &&
      Number(counts[2]) <= ids.size
    ) {
      result.candidates = ids.size;
      result.remaining = Number(counts[2]);
      p.remove();
    }
    const audit = events.findLast(
      (e) => e.phase === '研究' && e.action === '答案覆盖待核查'
    );
    const n = audit?.details?.unaccounted_findings;
    if (
      Number.isInteger(n) &&
      plain(tail()) &&
      tail().textContent.trim() ===
        `本答复有 ${n} 条已保存发现未明确纳入，覆盖尚待核查。`
    ) {
      result.notes.push(tail().textContent.trim());
      tail().remove();
    }
    const list = tail(),
      heading = list?.previousElementSibling;
    const limitations = detail.appendedLimits;
    if (
      list?.localName === 'ul' &&
      plain(heading) &&
      heading.textContent.trim() === '本轮证据边界'
    ) {
      const items = Array.from(list.children);
      if (
        Array.isArray(limitations) &&
        items.length &&
        items.length === limitations.length &&
        items.every(
          (li, i) =>
            li.localName === 'li' &&
            !li.childElementCount &&
            li.textContent.trim() === limitations[i].trim()
        )
      ) {
        result.notes.unshift(...items.map((li) => li.textContent.trim()));
        list.remove();
        heading.remove();
      }
    }
    if (
      result.scope.text_pending > 0 ||
      result.scope.vector_pending > 0 ||
      result.scope.failed > 0
    )
      result.hint = result.notes.length
        ? zraT('部分文献尚未完成索引。') + ' ' + result.notes.join(' ')
        : zraT('部分文献尚未完成索引，本次结果可能不完整。');
    else if (result.remaining > 0)
      result.hint = zraT('部分候选文献尚未核查，本次结果可能不完整。');
    else if (result.notes.length) result.hint = result.notes.join(' ');
    return result;
  }
  class ChatView {
    constructor(app, win, root) {
      this.app = app;
      this.win = win;
      this.doc = win.document;
      this.root = root;
      root.setAttribute('lang', app.uiLocale?.() || 'zh-CN');
      this.items = new Map();
      this.details = new Map();
      this.follow = true;
      this.manualHeight = 0;
      this.groups = new Map();
      this.listeners = [];
      this.cid = undefined;
      this.el = (tag, text, cls) => app.el(this.doc, tag, text, cls);
      this.box = this.el('section', undefined, 'zra');
      if (Zotero.isMac) this.box.classList.add('zra-mac');
      this.box.lang = this.app.uiLocale?.() || 'zh-CN';
      this.box.setAttribute('aria-label', zraT('Agent for Research 聊天'));
      const link = this.el('link');
      link.rel = 'stylesheet';
      link.href = app.styleURI;
      root.classList.add('zra-mount');
      root.append(link, this.box);
      this.buildHeader();
      this.buildFeed();
      this.buildProgress();
      this.buildComposer();
      this.buildIndex();
      this.buildCitationPopover();
      this.listen(this.win, 'focus', () => {
        this.app.refreshBrowsers().catch(() => {});
      });
      this.listen(this.doc, 'selectionchange', () => this.selectionChanged());
      this.listen(
        this.doc,
        'pointerdown',
        (e) => {
          if (!this.paperPicker.contains(e.target)) this.paperPicker.close();
          if (
            !this.citationPopover.hidden &&
            !this.citationPopover.contains(e.target) &&
            !this.citationAnchor?.contains(e.target)
          )
            this.closeCitation();
          if (
            this.historyActions &&
            !this.historyActions.contains(e.target) &&
            !this.historyActionButton?.contains(e.target)
          )
            this.closeHistoryActions();
          if (!this.history.hidden && !this.header.contains(e.target))
            this.closeHistory();
          if (
            !this.indexPanel.hidden &&
            !this.indexPanel.contains(e.target) &&
            !this.indexButton.contains(e.target)
          )
            this.closeIndex();
          if (
            !this.modelMenu.hidden &&
            !this.modelMenu.contains(e.target) &&
            !this.model.wrap.contains(e.target)
          )
            this.closeModelMenu();
        },
        true
      );
      this.listen(this.doc, 'keydown', (e) => {
        if (e.key !== 'Escape') return;
        if (!this.paperPicker.panel.hidden) {
          this.paperPicker.close(true);
          return;
        }
        if (!this.citationPopover.hidden || this.citationTimer) {
          this.citationAnchor?.focus({ preventScroll: true });
          this.closeCitation();
          return;
        }
        if (this.shotDialog && !this.shotDialog.hidden) {
          this.closeShot();
          return;
        }
        if (this.historyActions) {
          this.closeHistoryActions(true);
          return;
        }
        if (!this.modelMenu.hidden) {
          this.closeModelMenu();
          this.modelButton.focus();
          return;
        }
        if (!this.history.hidden) {
          this.closeHistory();
          this.titleButton.focus();
        } else if (!this.indexPanel.hidden) {
          this.closeIndex();
          this.indexButton.focus();
        } else {
          this.quoteAction.hidden = true;
          this.hideMessagePreview();
        }
      });
      this.listen(win, 'resize', () => {
        this.closeCitation();
        this.paperPicker.position();
        this.resizeInput();
        this.placeQuote();
      });
      if (win.ResizeObserver) {
        this.sizeObserver = new win.ResizeObserver((entries) => {
          for (const entry of entries) {
            if (entry.target === this.box) {
              this.paperPicker.position();
              if (
                entry.contentRect.width > 0 &&
                this.viewWidth !== entry.contentRect.width
              ) {
                this.viewWidth = entry.contentRect.width;
                for (const group of this.groups.values())
                  if (group.parked) this.restoreGroup(group, true);
                for (const row of this.items.values())
                  if (row.parked) this.restoreBody(row, true);
              }
              this.inputLimit = Math.max(
                49,
                Math.min(184, entry.contentRect.height * 0.29)
              );
              this.inputArea.style.setProperty(
                '--zra-input-max',
                this.inputLimit + 'px'
              );
              this.resizeInput();
              this.placeQuote();
            } else {
              const handle = this.composer.firstElementChild;
              handle.setAttribute(
                'aria-valuenow',
                Math.round(entry.contentRect.height)
              );
              handle.setAttribute(
                'aria-valuemax',
                Math.round(this.inputLimit || 184)
              );
            }
          }
        });
        this.sizeObserver.observe(this.box);
        this.sizeObserver.observe(this.inputArea);
      }
      this.render();
    }
    listen(node, type, fn, options) {
      node.addEventListener(type, fn, options);
      this.listeners.push(() => node.removeEventListener(type, fn, options));
    }
    destroy() {
      this.disposeDsh?.();
      this.paperPicker.close();
      this.closeCitation();
      this.listeners.splice(0).forEach((remove) => remove());
      this.observer?.disconnect();
      this.bodyObserver?.disconnect();
      this.groupObserver?.disconnect();
      this.sizeObserver?.disconnect();
      this.dragEnd?.();
      if (this.frame) this.win.cancelAnimationFrame(this.frame);
      if (this.scrollFrame) this.win.cancelAnimationFrame(this.scrollFrame);
      if (this.coverageTimer) this.win.clearTimeout(this.coverageTimer);
      this.root.classList.remove('zra-mount');
      this.root.replaceChildren();
    }
    button(label, action, cls = '', symbol = '') {
      const b = this.app.button(this.doc, symbol ? '' : label, action);
      b.className = cls;
      b.setAttribute('aria-label', label);
      b.title = label;
      if (symbol) b.append(icon(this.doc, symbol));
      return b;
    }
    buildHeader() {
      this.header = this.el('header', undefined, 'zra-header');
      this.box.append(this.header);
      this.titleButton = this.button(
        zraT('切换历史会话'),
        () => (this.history.hidden ? this.openHistory() : this.closeHistory()),
        'zra-title'
      );
      this.titleText = this.el('span');
      this.titleButton.replaceChildren(this.titleText, icon(this.doc, 'down'));
      this.titleButton.setAttribute('aria-haspopup', 'dialog');
      this.titleButton.setAttribute('aria-expanded', 'false');
      const expanded = !this.app.attached.has(this.win);
      const brand = this.el('img', undefined, 'zra-brand');
      brand.src = rootURI + 'icons/agent-64.png';
      brand.alt = 'Agent for Research';
      brand.width = 28;
      brand.height = 28;
      this.header.append(
        brand,
        this.titleButton,
        this.button(
          zraT('新建聊天'),
          () => this.app.newConversation(),
          'zra-icon',
          'plus'
        ),
        this.button(
          expanded ? zraT('返回侧栏') : zraT('展开窗口'),
          () => this.app.expandFrom(this.win),
          'zra-icon',
          expanded ? 'collapse' : 'expand'
        ),
        this.button(
          zraT('设置'),
          () => this.app.openSettings(),
          'zra-icon',
          'settings'
        )
      );
      const font = this.el('label', undefined, 'zra-font');
      font.append(this.el('span', 'Aa'));
      font.title = zraT('聊天字号 / Font size');
      this.font = this.el('select');
      this.font.setAttribute('aria-label', zraT('聊天字号 / Font size'));
      for (const n of this.app.chatFontSizes) {
        const opt = this.el(
          'option',
          n + ' px' + (n === 17 ? zraT('（默认）') : '')
        );
        opt.value = String(n);
        this.font.append(opt);
      }
      this.font.onchange = () => this.app.setChatFont(Number(this.font.value));
      font.append(this.font);
      this.header.insertBefore(font, this.header.lastChild);
      this.applyAppearance();
      this.history = this.el('div', undefined, 'zra-history-pop');
      this.history.hidden = true;
      this.history.setAttribute('role', 'dialog');
      this.history.setAttribute('aria-label', zraT('历史会话'));
      this.header.append(this.history);
    }
    applyAppearance() {
      ZRASettingsUI.apply(this.app, this.box);
      this.applyFont(this.app.chatFontSize());
    }
    applyFont(size) {
      const family = this.box.style.getPropertyValue('--interface-font');
      this.font.value = String(size);
      if (this.fontSize === size && this.fontFamily === family) return;
      this.fontSize = size;
      this.fontFamily = family;
      for (const group of this.groups.values())
        if (group.parked) this.restoreGroup(group, true);
      for (const row of this.items.values())
        if (row.parked) this.restoreBody(row, true);
      this.box.style.setProperty('--zra-text-size', size + 'px');
      this.box.style.setProperty('--zra-editor-size', size - 1 + 'px');
      if (this.inputArea) {
        this.resizeInput();
        this.positionFeed();
      }
    }
    openHistory() {
      this.closeIndex();
      this.closeModelMenu();
      this.closeHistoryActions();
      this.history.hidden = false;
      this.titleButton.setAttribute('aria-expanded', 'true');
      this.history.replaceChildren();
      const entries = this.el('div', undefined, 'zra-history-list');
      for (const c of this.app.conversations) {
        const item = this.el('div', undefined, 'zra-history-row');
        item.dataset.conversationId = c.id;
        const title = ZRAI18n.conversationTitle(c.title);
        const row = this.button(
          title,
          async () => {
            this.closeHistory();
            await this.app.load(c.id);
          },
          'zra-history-entry'
        );
        row.replaceChildren(this.el('span', title, 'zra-history-title'));
        row.setAttribute(
          'aria-current',
          String(c.id === this.app.conversation)
        );
        if (c.id === this.app.conversation) row.append(icon(this.doc, 'check'));
        const more = this.button(
          zraT('会话选项 · ') + title,
          () => this.openHistoryActions(c, more),
          'zra-history-more'
        );
        more.textContent = '⋯';
        more.setAttribute('aria-haspopup', 'menu');
        more.setAttribute('aria-expanded', 'false');
        item.append(row, more);
        entries.append(item);
      }
      entries.addEventListener('scroll', () => this.closeHistoryActions());
      this.history.append(entries);
      if (this.app.attached.has(this.win))
        this.history.append(
          this.button(
            zraT('收起面板'),
            () => {
              this.closeHistory();
              this.app.hide(this.win);
            },
            'zra-history-action'
          )
        );
      (
        entries.querySelector('[aria-current="true"]') ||
        entries.querySelector('button')
      )?.focus();
    }
    openHistoryActions(conversation, button) {
      const same = this.historyActionButton === button;
      this.closeHistoryActions();
      if (same) return;
      const menu = this.el('div', undefined, 'zra-history-actions');
      menu.setAttribute('role', 'menu');
      menu.setAttribute('aria-label', zraT('会话选项'));
      for (const [name, action] of [
        [zraT('重命名'), () => this.rename(conversation)],
        [zraT('删除对话'), () => this.confirmDelete(conversation)]
      ]) {
        const item = this.button(name, action, 'zra-history-action');
        item.setAttribute('role', 'menuitem');
        menu.append(item);
      }
      this.historyActions = menu;
      this.historyActionButton = button;
      button.setAttribute('aria-expanded', 'true');
      this.history.append(menu);
      const b = button.getBoundingClientRect(),
        h = this.history.getBoundingClientRect();
      menu.style.top =
        Math.max(
          4,
          Math.min(b.bottom - h.top, h.height - menu.offsetHeight - 4)
        ) + 'px';
      menu.addEventListener('keydown', (e) => {
        if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
        e.preventDefault();
        const items = [...menu.children],
          i = items.indexOf(this.doc.activeElement);
        items[
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? items.length - 1
              : (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) %
                items.length
        ].focus();
      });
      menu.firstElementChild.focus();
    }
    closeHistoryActions(focus = false) {
      this.historyActions?.remove();
      this.historyActions = null;
      this.historyActionButton?.setAttribute('aria-expanded', 'false');
      if (focus) this.historyActionButton?.focus();
      this.historyActionButton = null;
    }
    rename(conversation) {
      this.closeHistoryActions();
      const cid = conversation.id;
      const form = this.el('form', undefined, 'zra-rename'),
        input = this.el('input');
      const initial = ZRAI18n.conversationTitle(conversation.title);
      input.value = initial;
      input.maxLength = 150;
      input.setAttribute('aria-label', zraT('会话新标题'));
      const save = this.el('button', zraT('保存'));
      save.type = 'submit';
      const cancel = this.button(zraT('取消'), () => this.openHistory()),
        issue = this.el('p', '', 'zra-menu-error');
      issue.setAttribute('role', 'alert');
      form.append(input, save, cancel);
      this.history.replaceChildren(form, issue);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const value = input.value.trim();
        if (!value) return;
        save.disabled = true;
        try {
          if (value !== initial) await this.app.renameConversation(cid, value);
          this.closeHistory();
          this.titleButton.focus();
        } catch (err) {
          save.disabled = false;
          issue.textContent = zraT(err.message || String(err));
        }
      });
      input.focus();
      input.select();
    }
    confirmDelete(conversation) {
      this.closeHistoryActions();
      const form = this.el('div', undefined, 'zra-delete-confirm'),
        question = this.el(
          'p',
          zraT('删除“{0}”？', ZRAI18n.conversationTitle(conversation.title))
        );
      const issue = this.el('p', '', 'zra-menu-error');
      issue.setAttribute('role', 'alert');
      const cancel = this.button(zraT('取消'), () => this.openHistory()),
        remove = this.button(
          zraT('删除对话'),
          async () => {
            remove.disabled = true;
            try {
              await this.app.deleteConversation(conversation.id);
              this.openHistory();
            } catch (err) {
              remove.disabled = false;
              issue.textContent = zraT(err.message || String(err));
            }
          },
          'zra-delete-button'
        );
      form.append(question, cancel, remove, issue);
      this.history.replaceChildren(form);
      cancel.focus();
    }
    closeHistory() {
      this.closeHistoryActions();
      this.history.hidden = true;
      this.titleButton.setAttribute('aria-expanded', 'false');
    }
    buildFeed() {
      this.stage = this.el('div', undefined, 'zra-stage');
      this.feed = this.el('main', undefined, 'zra-feed');
      this.feed.setAttribute('aria-label', zraT('对话消息'));
      this.feed.tabIndex = 0;
      this.flow = this.el('div', undefined, 'zra-flow');
      this.feed.append(this.flow);
      this.navigation = this.el('nav', undefined, 'zra-message-nav');
      this.navigation.setAttribute('aria-label', zraT('问题与回答定位'));
      this.navList = this.el('div', undefined, 'zra-nav-list');
      this.navigation.append(this.navList);
      this.navButtons = new Map();
      this.navPreview = this.el('div', undefined, 'zra-nav-preview');
      this.navPreview.hidden = true;
      this.navPreview.id =
        'zra-nav-preview-' + Math.random().toString(36).slice(2);
      this.navPreview.setAttribute('role', 'tooltip');
      this.navigation.addEventListener(
        'scroll',
        () => this.hideMessagePreview(),
        { passive: true }
      );
      this.navigation.addEventListener('keydown', (e) => {
        if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
        const buttons = [...this.navList.children],
          i = buttons.indexOf(this.doc.activeElement);
        if (i < 0) return;
        e.preventDefault();
        const next =
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? buttons.length - 1
              : Math.max(
                  0,
                  Math.min(
                    buttons.length - 1,
                    i + (e.key === 'ArrowDown' ? 1 : -1)
                  )
                );
        buttons[next].focus();
        buttons[next].scrollIntoView({ block: 'nearest' });
        this.showMessagePreview(buttons[next]);
      });
      this.latest = this.button(
        zraT('回到最新'),
        () => {
          this.follow = true;
          this.feed.scrollTop = this.feed.scrollHeight;
          this.latest.hidden = true;
        },
        'zra-latest',
        'latest'
      );
      this.latest.hidden = true;
      this.quoteAction = this.button(
        zraT('引用提问'),
        () => this.takeQuote(),
        'zra-selection-action',
        'quote'
      );
      this.quoteAction.append(this.el('span', zraT('引用提问')));
      this.quoteAction.hidden = true;
      this.quoteAction.addEventListener('mousedown', (e) => e.preventDefault());
      this.stage.append(
        this.navigation,
        this.feed,
        this.latest,
        this.quoteAction,
        this.navPreview
      );
      this.box.append(this.stage);
      this.feed.addEventListener(
        'scroll',
        () => {
          if (!this.citationPopover.hidden) this.onCitationScroll();
          if (this.scrollFrame) return;
          this.scrollFrame = this.win.requestAnimationFrame(() => {
            this.scrollFrame = 0;
            const height = this.feed.scrollHeight,
              visible = this.feed.clientHeight;
            this.follow =
              height - this.feed.scrollTop - visible < 28 &&
              !this.hasSelection();
            const hide = this.follow || height <= visible + 2;
            if (this.latest.hidden !== hide) this.latest.hidden = hide;
            if (!this.quoteAction.hidden) this.placeQuote();
            this.scheduleVisibleCoverage();
            this.updateNavigationActive();
          });
        },
        { passive: true }
      );
      this.feed.addEventListener(
        'wheel',
        (e) => {
          if (e.deltaY < 0) this.follow = false;
        },
        { passive: true }
      );
      if (this.win.IntersectionObserver)
        this.observer = new this.win.IntersectionObserver(
          (entries) => {
            for (const e of entries) {
              const row = this.items.get(e.target.dataset.messageId);
              if (row) {
                row.inFeed = e.isIntersecting;
                if (e.isIntersecting && row.needsCoverage)
                  this.queueCoverage(row);
                else this.coverageQueue?.delete(row);
              }
            }
          },
          { root: this.feed }
        );
      if (this.win.IntersectionObserver)
        this.bodyObserver = new this.win.IntersectionObserver(
          (entries) => {
            for (const e of entries) {
              const row = this.items.get(
                e.target.parentNode?.dataset.messageId
              );
              if (!row || row.body !== e.target) continue;
              if (e.isIntersecting) this.restoreBody(row);
              else if (
                e.boundingClientRect.height > 0 &&
                e.rootBounds?.height > 0 &&
                !this.hasSelection()
              )
                this.parkBody(row, e.boundingClientRect.height);
            }
          },
          { root: this.feed, rootMargin: '200px 0px' }
        );
      if (this.win.IntersectionObserver)
        this.groupObserver = new this.win.IntersectionObserver(
          (entries) => {
            for (const e of entries) {
              const group = this.groups.get(e.target);
              if (!group) continue;
              if (e.isIntersecting) this.restoreGroup(group);
              else if (
                e.boundingClientRect.height > 0 &&
                e.rootBounds?.height > 0 &&
                this.items.size >= 8 &&
                !this.hasSelection()
              )
                this.parkGroup(group, e.boundingClientRect.height);
            }
          },
          { root: this.feed, rootMargin: '250px 0px' }
        );
    }
    messagePreview(row) {
      const text = (row.message.text || '').replace(/\s+/g, ' ').trim();
      return {
        label: row.message.role === 'user' ? zraT('问题') : zraT('回答'),
        text:
          text ||
          (row.status === 'running' ? zraT('正在生成回答…') : zraT('暂无文字'))
      };
    }
    renderNavigation() {
      const ids = new Set();
      for (const message of this.app.messages) {
        if (!['user', 'assistant'].includes(message.role)) continue;
        const id = String(message.id),
          row = this.items.get(id);
        if (!row) continue;
        ids.add(id);
        let button = this.navButtons.get(id);
        if (!button) {
          button = this.button(
            zraT('定位消息'),
            () => this.jumpToMessage(id),
            'zra-nav-mark'
          );
          button.title = '';
          button.dataset.messageId = id;
          button.replaceChildren(this.el('span'));
          button.setAttribute('aria-describedby', this.navPreview.id);
          button.addEventListener('mouseenter', () =>
            this.showMessagePreview(button)
          );
          button.addEventListener('mouseleave', () => {
            if (this.doc.activeElement !== button) this.hideMessagePreview();
          });
          button.addEventListener('focus', () =>
            this.showMessagePreview(button)
          );
          button.addEventListener('blur', () => this.hideMessagePreview());
          this.navButtons.set(id, button);
          this.navList.append(button);
        }
        const preview = this.messagePreview(row);
        button.dataset.role = message.role;
        const label = preview.label + ' · ' + preview.text.slice(0, 100);
        if (button.getAttribute('aria-label') !== label)
          button.setAttribute('aria-label', label);
        if (this.previewMessage === id) this.showMessagePreview(button);
      }
      for (const [id, button] of this.navButtons)
        if (!ids.has(id)) {
          button.remove();
          this.navButtons.delete(id);
          if (this.previewMessage === id) this.hideMessagePreview();
        }
      this.navigation.hidden = !ids.size;
    }
    showMessagePreview(button) {
      const row = this.items.get(button.dataset.messageId);
      if (!row) return;
      const preview = this.messagePreview(row);
      this.previewMessage = String(row.message.id);
      this.navPreview.replaceChildren(
        this.el('strong', preview.label),
        this.el(
          'p',
          preview.text.slice(0, 520) + (preview.text.length > 520 ? '…' : '')
        )
      );
      this.navPreview.hidden = false;
      const stage = this.stage.getBoundingClientRect(),
        mark = button.getBoundingClientRect();
      this.navPreview.style.top =
        Math.max(
          6,
          Math.min(
            mark.top - stage.top - 12,
            stage.height - this.navPreview.offsetHeight - 6
          )
        ) + 'px';
    }
    hideMessagePreview() {
      if (this.navPreview) this.navPreview.hidden = true;
      this.previewMessage = null;
    }
    canOpenCodex(m) {
      return (
        m?.status === 'completed' &&
        m.client_run?.client === 'codex' &&
        /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(
          m.client_run.codex_thread || ''
        )
      );
    }
    jumpToMessage(id) {
      const row = this.items.get(String(id));
      if (!row) return;
      this.follow = false;
      this.hideMessagePreview();
      this.quoteAction.hidden = true;
      this.restoreGroup(row.group, true);
      this.restoreBody(row, true);
      row.article.tabIndex = -1;
      row.article.focus({ preventScroll: true });
      const align = () => {
        if (!row.article.isConnected) return;
        this.feed.scrollTop +=
          row.article.getBoundingClientRect().top -
          this.feed.getBoundingClientRect().top -
          12;
        this.latest.hidden = this.atBottom();
        this.updateNavigationActive(id);
      };
      align();
      this.win.requestAnimationFrame(align);
    }
    updateNavigationActive(preferred) {
      let active = preferred ? String(preferred) : null,
        best = Infinity;
      if (!active) {
        const feed = this.feed.getBoundingClientRect(),
          target = feed.top + 24;
        for (const group of this.groups.values()) {
          const rect = group.shell.getBoundingClientRect();
          if (group.parked || rect.bottom < feed.top || rect.top > feed.bottom)
            continue;
          for (const row of group.rows) {
            const box = row.article.getBoundingClientRect();
            if (box.bottom < feed.top || box.top > feed.bottom) continue;
            const distance =
              box.top <= target && box.bottom >= target
                ? 0
                : Math.abs(box.top - target);
            if (distance < best) {
              best = distance;
              active = String(row.message.id);
            }
          }
        }
      }
      if (this.activeNav === active) return;
      this.navButtons.get(this.activeNav)?.removeAttribute('aria-current');
      this.navButtons.get(active)?.setAttribute('aria-current', 'true');
      this.activeNav = active;
    }
    groupForItem() {
      let g = this.lastGroup;
      if (!g || g.rows.size >= 4) {
        const shell = this.el('div', undefined, 'zra-message-group');
        g = { shell, rows: new Set() };
        this.groups.set(shell, g);
        this.lastGroup = g;
        this.flow.append(shell);
        this.groupObserver?.observe(shell);
      } else this.restoreGroup(g, true);
      return g;
    }
    parkGroup(group, height) {
      if (
        group.parked ||
        group.shell.contains(this.doc.activeElement) ||
        [...group.rows].some((r) => r.open || r.status === 'running')
      )
        return;
      const frag = this.doc.createDocumentFragment(),
        open = this.button(
          zraT('阅读此处的历史消息'),
          () => {
            this.restoreGroup(group);
            const row = [...group.rows][0];
            if (row) {
              this.restoreBody(row);
              row.body.tabIndex = -1;
              row.body.focus({ preventScroll: true });
              row.body.scrollIntoView({ block: 'nearest' });
            }
          },
          'zra-resume-body'
        );
      group.shell.style.height = height + 'px';
      while (group.shell.firstChild) frag.append(group.shell.firstChild);
      group.parked = frag;
      group.shell.append(open);
    }
    restoreGroup(group, remeasure = false) {
      if (!group?.parked) return;
      const focused = group.shell.contains(this.doc.activeElement);
      group.shell.replaceChildren(group.parked);
      group.shell.style.removeProperty('height');
      group.parked = null;
      if (focused) {
        group.shell.tabIndex = -1;
        group.shell.focus({ preventScroll: true });
      }
      if (remeasure) {
        this.groupObserver.unobserve(group.shell);
        this.groupObserver.observe(group.shell);
      }
    }
    watchBody(row) {
      if (
        !this.bodyObserver ||
        row.message.role !== 'assistant' ||
        row.status === 'running' ||
        (row.text || '').length < 450
      )
        return;
      this.bodyObserver.unobserve(row.body);
      this.bodyObserver.observe(row.body);
    }
    parkBody(row, height) {
      if (
        row.parked ||
        row.open ||
        row.status === 'running' ||
        row.body.contains(this.doc.activeElement)
      )
        return;
      const fragment = this.doc.createDocumentFragment();
      const open = this.button(
        zraT('阅读此条助手回答'),
        () => {
          this.restoreBody(row);
          row.body.tabIndex = -1;
          row.body.focus({ preventScroll: true });
          row.body.scrollIntoView({ block: 'nearest' });
        },
        'zra-resume-body'
      );
      row.body.style.height = height + 'px';
      while (row.body.firstChild) fragment.append(row.body.firstChild);
      row.parked = fragment;
      row.body.append(open);
    }
    restoreBody(row, remeasure = false) {
      if (!row.parked) return;
      const focused = row.body.contains(this.doc.activeElement);
      row.body.replaceChildren(row.parked);
      row.body.style.removeProperty('height');
      row.parked = null;
      if (focused) {
        row.body.tabIndex = -1;
        row.body.focus({ preventScroll: true });
      }
      if (remeasure) this.watchBody(row);
    }
    atBottom() {
      return (
        this.feed.scrollHeight - this.feed.scrollTop - this.feed.clientHeight <
        28
      );
    }
    hasSelection() {
      const sel = this.win.getSelection();
      return !!(sel && !sel.isCollapsed && this.feed.contains(sel.anchorNode));
    }
    positionFeed() {
      if (this.frame) return;
      this.frame = this.win.requestAnimationFrame(() => {
        this.frame = 0;
        if (this.follow && !this.hasSelection())
          this.feed.scrollTop = this.feed.scrollHeight;
        this.latest.hidden = this.follow || this.atBottom();
        this.updateNavigationActive();
      });
    }
    selectionChanged() {
      if (this.app.attached.get(this.win)?.pane.hidden) return;
      if (this.hasSelection()) {
        // Keep native selection and copy continuous, including a drag across older messages.
        if (!this.hadChatSelection) {
          for (const group of this.groups.values()) this.restoreGroup(group);
          for (const row of this.items.values()) this.restoreBody(row);
        }
        this.hadChatSelection = true;
        this.follow = false;
        this.latest.hidden = this.atBottom();
        this.placeQuote();
        return;
      }
      if (!this.hadChatSelection && !this.deferred) return;
      if (this.hadChatSelection) {
        for (const group of this.groups.values())
          if (this.groupObserver) {
            this.groupObserver.unobserve(group.shell);
            this.groupObserver.observe(group.shell);
          }
        for (const row of this.items.values()) this.watchBody(row);
      }
      this.hadChatSelection = false;
      this.quoteAction.hidden = true;
      if (this.atBottom()) this.follow = true;
      if (this.deferred) {
        this.deferred = false;
        this.render();
      }
    }
    selection() {
      const sel = this.win.getSelection();
      if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
      const element =
        sel.anchorNode?.nodeType === 1
          ? sel.anchorNode
          : sel.anchorNode?.parentElement;
      const body = element?.closest('.zra-message .zra-body');
      if (!body || !this.feed.contains(body) || !body.contains(sel.focusNode))
        return null;
      const row = this.items.get(body.closest('article').dataset.messageId);
      if (!row || !['user', 'assistant'].includes(row.message.role))
        return null;
      const text = sel.toString().trim();
      if (!text) return null;
      return { sel, text, id: row.message.id, role: row.message.role };
    }
    placeQuote() {
      const pick = this.selection();
      if (!pick || pick.id == null) {
        this.quoteAction.hidden = true;
        return;
      }
      const rect = pick.sel.getRangeAt(0).getBoundingClientRect(),
        area = this.stage.getBoundingClientRect();
      if (rect.bottom < area.top || rect.top > area.bottom) {
        this.quoteAction.hidden = true;
        return;
      }
      this.quoteAction.hidden = false;
      const width = this.quoteAction.offsetWidth,
        height = this.quoteAction.offsetHeight;
      this.quoteAction.style.left =
        Math.max(6, Math.min(rect.left - area.left, area.width - width - 6)) +
        'px';
      let y = rect.top - area.top - height - 5;
      if (y < 4) y = rect.bottom - area.top + 4;
      this.quoteAction.style.top =
        Math.max(4, Math.min(y, area.height - height - 4)) + 'px';
    }
    takeQuote() {
      const pick = this.selection();
      if (!pick) return;
      this.app.quote = {
        source_type: pick.role,
        conversation_id: this.cid,
        source_message_id: pick.id,
        text: pick.text
      };
      pick.sel.removeAllRanges();
      this.app.render();
      this.input.focus();
    }
    buildVerification(footer) {
      const bar = this.el('section', undefined, 'zra-verify');
      this.verifyBar = bar;
      bar.hidden = true;
      bar.setAttribute('role', 'alert');
      const copy = this.el('div');
      this.verifyHint = this.el('span');
      copy.append(
        this.el('strong', zraT('浏览器需要您完成验证')),
        this.verifyHint
      );
      this.verifyButton = this.button(
        zraT('前往浏览器'),
        () => this.app.showVerification(this.verifyPrompt),
        'zra-verify-open'
      );
      bar.append(copy, this.verifyButton);
      footer.append(bar);
    }
    updateVerification() {
      if (!this.verifyBar) return;
      const prompt = this.app.browserPrompts?.get(this.app.active);
      this.verifyPrompt =
        prompt &&
        prompt.cid === this.app.conversation &&
        !this.app.stopRequests?.has(prompt.cid + '/' + prompt.tid)
          ? prompt
          : null;
      this.verifyBar.hidden = !this.verifyPrompt;
      if (!this.verifyPrompt) return;
      const hint = prompt.manual
        ? zraT('请切换到 {0} 的验证页，完成后会自动继续。', prompt.browser)
        : zraT('验证完成后，Agent 将自动继续检索。');
      if (this.verifyHint.textContent !== hint)
        this.verifyHint.textContent = hint;
      this.verifyButton.disabled = !!prompt.busy;
    }
    buildComposer() {
      const footer = this.el('footer', undefined, 'zra-compose');
      this.box.append(footer);
      this.buildVerification(footer);
      this.composer = this.el('div', undefined, 'zra-composer');
      footer.append(this.composer);
      this.clientRequest = this.el('section', undefined, 'zra-client-request');
      this.clientRequest.hidden = true;
      this.clientRequest.setAttribute('aria-label', zraT('客户端交互'));
      this.composer.append(this.clientRequest);
      const handle = this.el('div', undefined, 'zra-resize-input');
      handle.tabIndex = 0;
      handle.setAttribute('role', 'separator');
      handle.setAttribute('aria-label', zraT('调整输入区高度'));
      handle.setAttribute('aria-orientation', 'horizontal');
      handle.title = zraT('拖动调整输入区高度');
      this.composer.append(handle);
      this.quoteCard = this.el('div', undefined, 'zra-quote-card');
      this.quoteText = this.el('span');
      this.quoteCard.hidden = true;
      this.quoteCard.append(
        icon(this.doc, 'quote'),
        this.quoteText,
        this.button(
          zraT('移除引用'),
          () => {
            this.app.quote = null;
            this.app.render();
            this.input.focus();
          },
          'zra-icon',
          'close'
        )
      );
      this.shotPreview = this.el('img', undefined, 'zra-shot-thumb');
      this.shotPreview.alt = zraT('所选 PDF 区域');
      this.shotThumb = this.button(
        zraT('查看截图'),
        () => {
          const q = this.app.quote;
          if (!q?.shot) return;
          this.shotFull.src = q.image;
          this.shotDialog.hidden = false;
          this.shotClose.focus();
        },
        'zra-shot-thumb-btn'
      );
      this.shotThumb.replaceChildren(this.shotPreview);
      this.shotThumb.hidden = true;
      this.shotDialog = this.el('div', undefined, 'zra-shot-dialog');
      this.shotDialog.hidden = true;
      this.shotDialog.setAttribute('role', 'dialog');
      this.shotDialog.setAttribute('aria-label', zraT('所选 PDF 区域预览'));
      this.shotClose = this.button(
        zraT('关闭截图预览'),
        () => this.closeShot(),
        'zra-icon',
        'close'
      );
      this.shotFull = this.el('img');
      this.shotFull.alt = zraT('截图原图预览');
      this.shotDialog.append(this.shotClose, this.shotFull);
      this.stage.append(this.shotDialog);
      this.shotEdit = this.button(
        zraT('校对截图文字'),
        () => {
          this.shotEditor.hidden = !this.shotEditor.hidden;
          if (!this.shotEditor.hidden) this.shotEditor.focus();
        },
        'zra-shot-edit'
      );
      this.shotEdit.textContent = zraT('校对');
      this.shotEdit.hidden = true;
      this.shotEditor = this.el('textarea', undefined, 'zra-shot-editor');
      this.shotEditor.setAttribute('aria-label', zraT('校对截图文字'));
      this.shotEditor.placeholder = zraT('填写或校对截图中的文字');
      this.shotEditor.hidden = true;
      this.shotEditor.addEventListener('input', () => {
        const q = this.app.quote;
        if (!q?.shot) return;
        q.text = this.shotEditor.value;
        q.stage = q.text.trim() ? 'ready' : 'empty';
        for (const v of this.app.visibleViews()) v.renderComposer();
      });
      this.quoteCard.insertBefore(this.shotThumb, this.quoteText);
      this.quoteCard.insertBefore(this.shotEdit, this.quoteCard.lastChild);
      this.input = this.el('textarea');
      this.input.placeholder = zraT('输入问题…');
      this.input.rows = 2;
      this.input.setAttribute('aria-label', zraT('输入问题'));
      this.inputArea = this.el('div', undefined, 'zra-input-area');
      this.inputSizer = this.el('div', '\u200b', 'zra-input-sizer');
      this.inputSizer.setAttribute('aria-hidden', 'true');
      this.inputArea.append(this.inputSizer, this.input);
      this.skillChoices = this.el('div', undefined, 'zra-skill-choices');
      this.skillChoices.setAttribute('role', 'group');
      this.skillChoices.setAttribute('aria-label', zraT('本次提问使用的技能'));
      this.activeSkill = this.button(
        zraT('不使用自定义技能'),
        () => this.chooseSkill(null),
        'zra-active-skill'
      );
      this.activeSkill.hidden = this.skillChoices.hidden = true;
      this.composer.append(
        this.quoteCard,
        this.shotEditor,
        this.activeSkill,
        this.skillChoices,
        this.inputArea
      );
      this.recoverDraft = this.button(
        zraT('恢复未发送内容'),
        () => this.app.recoverDraft(),
        'zra-text-button'
      );
      this.recoverDraft.hidden = true;
      this.composer.append(this.recoverDraft);
      this.onlineSearch = this.button(
        zraT('联网检索'),
        () => this.app.toggleWebSearch(),
        'zra-icon zra-online-search',
        'globe'
      );
      this.onlineSearch.hidden = true;
      this.onlineSearch.addEventListener('mouseenter', async () => {
        await this.app.refreshBrowsers().catch(() => {});
        this.renderComposer();
      });
      const sendQuestion = async () => {
        if (this.app.dshSwitching) return;
        if (!this.skillChoices.hidden) {
          this.skillChoices.firstElementChild.focus();
          return;
        }
        await this.app.send(
          this.input.value,
          !this.onlineSearch.hidden &&
            this.app.onlineReady() &&
            this.app.webSearchEnabled()
        );
        this.renderComposer();
      };
      const tools = this.el('div', undefined, 'zra-tools');
      this.composer.append(tools);
      const researchTools = this.el('div', undefined, 'zra-research-tools');
      tools.append(researchTools);
      this.scope = this.scopePicker(researchTools);
      this.paperPicker = new ZRAPaperPicker(this, researchTools, icon);
      this.buildDeepSeekPermission(tools);
      this.buildModelMenu(tools);
      this.capture = this.button(
        zraT('截图提问：框选当前 PDF 区域'),
        () => this.app.capture(this.win),
        'zra-icon zra-capture',
        'capture'
      );
      researchTools.append(this.capture, this.onlineSearch);
      this.scope.select.onchange = () => {
        if (this.scope.select.value === 'pick') {
          this.renderScope();
          this.paperPicker.open();
          return;
        }
        this.app.setPref('scope', this.scope.select.value);
        this.app.setPapers(null);
      };
      this.send = this.button(
        zraT('发送问题'),
        () => {
          const submission = this.app.currentSubmission();
          return this.app.active ||
            (submission && submission.phase !== 'accepted')
            ? this.app.stopCurrent()
            : sendQuestion();
        },
        'zra-send',
        'send'
      );
      tools.append(this.send);
      this.input.addEventListener('input', () => {
        this.app.draft = this.input.value;
        this.resizeInput();
        this.renderSkills();
        for (const view of this.app.visibleViews())
          if (view !== this) view.syncDraft();
      });
      this.input.addEventListener('compositionstart', () => {
        this.composing = true;
      });
      this.input.addEventListener('compositionend', () => {
        this.composing = false;
        this.justComposed = true;
        this.win.setTimeout(() => {
          this.justComposed = false;
        }, 0);
      });
      this.input.addEventListener('keydown', (e) => {
        if (!this.skillChoices.hidden && !e.isComposing && !this.composing) {
          if (e.key === 'ArrowDown') {
            e.preventDefault();
            this.skillChoices.firstElementChild.focus();
            return;
          }
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            this.closeSkillChoices();
            return;
          }
        }
        if (
          e.key !== 'Enter' ||
          e.shiftKey ||
          e.isComposing ||
          this.composing ||
          this.justComposed ||
          e.keyCode === 229
        )
          return;
        e.preventDefault();
        if (!e.repeat && !this.app.active)
          sendQuestion().catch((err) => this.app.error(err));
      });
      const end = () => {
        this.win.removeEventListener('pointermove', move);
        this.win.removeEventListener('pointerup', end);
        this.win.removeEventListener('blur', end);
      };
      let startY = 0,
        startHeight = 0;
      const move = (e) => {
        e.preventDefault();
        this.manualHeight = this.clampInput(startHeight + startY - e.clientY);
        this.resizeInput();
      };
      handle.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        startY = e.clientY;
        startHeight = this.input.getBoundingClientRect().height;
        this.win.addEventListener('pointermove', move);
        this.win.addEventListener('pointerup', end);
        this.win.addEventListener('blur', end);
      });
      this.dragEnd = end;
      handle.addEventListener('keydown', (e) => {
        if (!['ArrowUp', 'ArrowDown', 'Home'].includes(e.key)) return;
        e.preventDefault();
        this.manualHeight =
          e.key === 'Home'
            ? 0
            : this.clampInput(
                this.input.offsetHeight + (e.key === 'ArrowUp' ? 16 : -16)
              );
        this.resizeInput();
      });
    }
    buildDeepSeekPermission(parent) {
      const wrap = this.el('div', undefined, 'zra-dsh-control');
      wrap.hidden = true;
      parent.append(wrap);
      const popup = this.el('div', undefined, 'zra-dsh-menu');
      popup.hidden = true;
      popup.setAttribute('role', 'menu');
      popup.setAttribute('aria-label', zraT('当前对话权限'));
      const toggle = this.button(
        zraT('当前对话权限'),
        async () => {
          if (!popup.hidden) {
            close();
            return;
          }
          this.closeModelMenu();
          this.closeHistory();
          this.closeIndex();
          await refresh(true);
          if (wrap.hidden || toggle.disabled || !state) return;
          popup.hidden = false;
          toggle.setAttribute('aria-expanded', 'true');
          (
            popup.querySelector('[aria-checked="true"]') ||
            popup.firstElementChild
          )?.focus();
        },
        'zra-dsh-toggle'
      );
      toggle.setAttribute('aria-haspopup', 'menu');
      toggle.setAttribute('aria-expanded', 'false');
      wrap.append(toggle, popup);
      const choices = [
        ['read-only', zraT('仅可查看'), 'shieldRead'],
        ['workspace-write', zraT('工作区内修改'), 'shieldWrite'],
        ['danger-full-access', zraT('完全权限'), 'shieldFull']
      ];
      let state = null,
        current = '',
        generation = 0,
        last = 0,
        updating = false,
        pending = null;
      const close = () => {
        popup.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
      };
      const redraw = () => {
        const found = choices.find(([id]) => id === state?.mode);
        const label =
          found?.[1] ||
          (state?.mode === 'auto'
            ? 'Auto review'
            : state
              ? zraT('自定义')
              : zraT('权限'));
        const title = zraT('当前对话权限') + ' · ' + label;
        toggle.replaceChildren(
          icon(this.doc, found?.[2] || 'shieldRead'),
          this.el('span', label),
          icon(this.doc, 'up')
        );
        toggle.title = title;
        toggle.setAttribute('aria-label', title);
        for (const b of popup.children)
          b.setAttribute(
            'aria-checked',
            String(b.dataset.preset === state?.mode)
          );
      };
      const call = async (change) => {
        const skill = this.app.selectedSkill;
        const data = skill
          ? { custom_skill: { name: skill.name, content: skill.content } }
          : {};
        if (change) data.change = change;
        return this.app.api(
          this.app.path(
            '/conversations/' +
              encodeURIComponent(this.app.conversation) +
              '/deepseek/permission'
          ),
          'POST',
          data
        );
      };
      const refresh = (force = false) => {
        if (
          wrap.hidden ||
          updating ||
          !current ||
          this.app.active ||
          this.app.submitting
        )
          return;
        if (pending) return pending;
        if (!force && Date.now() - last < 4000) return;
        last = Date.now();
        const id = generation;
        const work = call()
          .then((value) => {
            if (id !== generation || updating) return;
            if (value.revision !== state?.revision) {
              state = value;
              redraw();
            }
          })
          .catch((e) => {
            if (id !== generation) return;
            state = null;
            close();
            redraw();
            toggle.title = String(e.message || e);
            if (force) this.app.error(e);
          })
          .finally(() => {
            if (pending === work) pending = null;
          });
        pending = work;
        return work;
      };
      const select = async (mode) => {
        close();
        toggle.focus();
        if (!state || wrap.hidden || toggle.disabled || mode === state.mode)
          return;
        const full = mode === 'danger-full-access';
        if (
          full &&
          !this.app.confirmProcessing(
            zraT('确认启用完全权限？'),
            zraT(
              'DeepSeek 在当前对话中可以免确认执行命令、修改文件和联网。其他对话和新对话默认权限保持不变。'
            )
          )
        )
          return;
        const id = ++generation;
        updating = true;
        this.app.dshSwitching = true;
        toggle.disabled = true;
        this.app.render();
        try {
          const value = await call({
            mode,
            revision: state.revision,
            confirm_full_access: full
          });
          if (id === generation) {
            state = value;
            last = Date.now();
            redraw();
          }
        } catch (e) {
          if (id === generation) {
            last = 0;
            this.app.error(e);
          }
        } finally {
          updating = false;
          this.app.dshSwitching = false;
          this.app.render();
          for (const view of this.app.visibleViews()) view.refreshDsh?.(true);
        }
      };
      for (const [id, label, shield] of choices) {
        const item = this.button(label, () => select(id), 'zra-dsh-choice');
        item.setAttribute('role', 'menuitemradio');
        item.dataset.preset = id;
        item.replaceChildren(
          icon(this.doc, shield),
          this.el('span', label),
          icon(this.doc, 'check')
        );
        popup.append(item);
      }
      this.listen(
        this.doc,
        'pointerdown',
        (e) => {
          if (!wrap.contains(e.target)) close();
        },
        true
      );
      this.listen(wrap, 'keydown', (e) => {
        if (popup.hidden) return;
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          close();
          toggle.focus();
        }
        if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
          e.preventDefault();
          const all = [...popup.children],
            pos = all.indexOf(this.doc.activeElement);
          all[
            (pos + (e.key === 'ArrowUp' ? -1 : 1) + all.length) % all.length
          ].focus();
        }
      });
      this.listen(wrap, 'focusout', (e) => {
        if (e.relatedTarget && !wrap.contains(e.relatedTarget)) close();
      });
      this.refreshDsh = refresh;
      this.listen(this.win, 'focus', () => {
        if (!wrap.hidden) refresh();
      });
      this.renderDsh = () => {
        const cfg = this.app.settings?.external_clients?.clients?.deepseek;
        const visible = !!(
          this.app.conversation &&
          this.app.selectedModelChoice()?.backend === 'deepseek' &&
          cfg?.desktop_permission_revision
        );
        const key = visible
          ? JSON.stringify([
              this.app.conversation,
              this.app.selectedSkill || null,
              cfg.show_thread,
              cfg.permission_revision
            ])
          : '';
        if (current !== key) {
          generation++;
          pending = null;
          current = key;
          state = null;
          last = 0;
          close();
          redraw();
          if (this.dshTimer) this.win.clearInterval(this.dshTimer);
          this.dshTimer = null;
          if (visible)
            this.dshTimer = this.win.setInterval(() => {
              if (
                wrap.isConnected &&
                wrap.getClientRects().length &&
                !this.doc.hidden
              )
                refresh();
            }, 5000);
        }
        wrap.hidden = !visible;
        toggle.disabled = !!(
          this.app.dshSwitching ||
          this.app.active ||
          this.app.submitting
        );
        if (toggle.disabled) close();
        if (visible) refresh();
      };
      this.disposeDsh = () => {
        generation++;
        current = '';
        if (this.dshTimer) this.win.clearInterval(this.dshTimer);
      };
    }
    buildModelMenu(tools) {
      const wrap = this.el('div', undefined, 'zra-model-control'),
        text = this.el('span'),
        list = this.el('div', undefined, 'zra-model-list');
      this.model = { wrap, text, list, signature: '', buttons: new Map() };
      tools.append(wrap);
      const toggle = () => {
        if (!this.modelMenu.hidden) {
          this.closeModelMenu();
          return;
        }
        this.closeHistory();
        this.closeIndex();
        this.modelMenu.hidden = false;
        this.modelButton.setAttribute('aria-expanded', 'true');
        this.effortButton.setAttribute('aria-expanded', 'true');
        list.querySelector('[aria-checked="true"]')?.focus();
      };
      this.modelButton = this.button(
        zraT('选择聊天模型'),
        toggle,
        'zra-model-button'
      );
      this.modelChevron = icon(this.doc, 'down');
      this.modelButton.replaceChildren(text, this.modelChevron);
      this.effortButton = this.button(
        zraT('设置推理强度'),
        toggle,
        'zra-effort-button'
      );
      this.effortText = this.el('span');
      this.effortButton.replaceChildren(
        this.effortText,
        icon(this.doc, 'down')
      );
      wrap.append(this.modelButton, this.effortButton);
      this.modelMenu = this.el('div', undefined, 'zra-model-menu');
      this.modelMenu.hidden = true;
      this.modelMenu.id =
        'zra-model-menu-' + Math.random().toString(36).slice(2);
      this.modelMenu.setAttribute('role', 'dialog');
      this.modelMenu.setAttribute('aria-label', zraT('模型与推理强度'));
      for (const button of [this.modelButton, this.effortButton]) {
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-expanded', 'false');
        button.setAttribute('aria-controls', this.modelMenu.id);
      }
      const label = this.el('div', zraT('聊天模型'), 'zra-model-heading');
      list.setAttribute('role', 'radiogroup');
      list.setAttribute('aria-label', zraT('主模型'));
      list.addEventListener('keydown', (e) => {
        if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
        e.preventDefault();
        const buttons = [...list.children],
          i = buttons.indexOf(this.doc.activeElement);
        if (i < 0) return;
        buttons[
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? buttons.length - 1
              : (i + (e.key === 'ArrowDown' ? 1 : -1) + buttons.length) %
                buttons.length
        ].focus();
      });
      this.effortChoices = this.el('div', undefined, 'zra-effort-options');
      this.effortChoices.setAttribute('role', 'radiogroup');
      this.effortChoices.setAttribute('aria-label', zraT('推理强度'));
      this.effortBudget = this.el('div', undefined, 'zra-effort-budget');
      this.effortBudget.hidden = true;
      this.budgetInput = this.el('input');
      this.budgetInput.type = 'number';
      this.budgetInput.step = '1';
      this.budgetInput.setAttribute('aria-label', zraT('思考 Token 预算'));
      const apply = this.button(
        zraT('应用预算'),
        () => {
          this.app.setReasoning('budget:' + this.budgetInput.value);
        },
        'zra-budget-apply'
      );
      apply.textContent = zraT('应用');
      this.effortBudget.append(
        this.el('span', zraT('思考 Token')),
        this.budgetInput,
        apply
      );
      this.clientModel = this.el('select', undefined, 'zra-client-model');
      this.clientModel.setAttribute('aria-label', zraT('客户端模型'));
      this.clientModel.addEventListener('change', () =>
        this.app.setClientModel(this.clientModel.value)
      );
      this.modelMenu.append(
        label,
        list,
        this.clientModel,
        this.effortChoices,
        this.effortBudget
      );
      this.composer.append(this.modelMenu);
      this.effortChoices.addEventListener('keydown', (e) => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
        const buttons = [...this.effortChoices.children],
          i = buttons.indexOf(this.doc.activeElement);
        if (i < 0) return;
        e.preventDefault();
        const next =
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? buttons.length - 1
              : (i + (e.key === 'ArrowRight' ? 1 : -1) + buttons.length) %
                buttons.length;
        const value = buttons[next].dataset.effort;
        this.app.setReasoning(value);
        this.effortChoices.querySelector(`[data-effort="${value}"]`)?.focus();
      });
    }
    closeModelMenu() {
      if (!this.modelMenu) return;
      this.modelMenu.hidden = true;
      this.modelButton.setAttribute('aria-expanded', 'false');
      this.effortButton.setAttribute('aria-expanded', 'false');
    }
    renderModels() {
      const choices = this.app.chatModelChoices(),
        current = this.app.selectedModelChoice(),
        m = this.model;
      const signature = JSON.stringify(
        choices.map((c) => [c.id, this.app.chatModelTitle(c)])
      );
      if (m.signature !== signature) {
        m.list.replaceChildren();
        m.buttons.clear();
        m.signature = signature;
        for (const choice of choices) {
          // Use an in-document control with a stable choice ID. Selection no
          // longer depends on native-popup change events or a mutable DOM value.
          const button = this.button(
            this.app.chatModelTitle(choice),
            () => this.app.setChatModel(choice.id),
            'zra-model-option'
          );
          button.dataset.modelChoice = choice.id;
          button.setAttribute('role', 'radio');
          const info = this.el(
            'span',
            this.app.chatModelName(choice),
            'zra-model-info'
          );
          button.replaceChildren(info, icon(this.doc, 'check'));
          m.list.append(button);
          m.buttons.set(choice.id, button);
        }
      }
      for (const [id, button] of m.buttons) {
        const selected = id === current?.id;
        button.setAttribute('aria-checked', String(selected));
        button.tabIndex = selected ? 0 : -1;
      }
      const live =
        this.app.active &&
        this.app.messages?.find(
          (msg) => msg.task_id === this.app.active && msg.role === 'assistant'
        )?.client_run;
      this.activeClientRun =
        current?.backend && live?.client === current.backend ? live : null;
      m.text.textContent = this.activeClientRun?.model
        ? current.name + ' · ' + ZRAClientSettings.modelName(live.model)
        : this.app.chatModelName(current);
      m.wrap.title = this.app.chatModelTitle(current);
      this.clientModel.hidden =
        !current?.backend || !current.catalog?.models?.length;
      if (!this.clientModel.hidden) {
        const items = ZRAClientSettings.options(current.catalog, current.model);
        const key = JSON.stringify([items, current.model]);
        if (this.clientModelKey !== key) {
          this.clientModelKey = key;
          ZRAClientSettings.fill(this.clientModel, items, current.model);
        }
      }
    }
    renderReasoning() {
      const cap = this.app.reasoningCapability(),
        selected = this.app.selectedReasoning(),
        choice = this.app.selectedModelChoice(),
        name = this.app.reasoningName(
          this.activeClientRun?.effort ||
            (selected === 'default' && choice?.defaultEffort) ||
            selected
        );
      this.modelButton.title = this.app.chatModelTitle(
        this.app.selectedModelChoice()
      );
      this.effortButton.hidden = cap.mode === 'none';
      this.modelChevron.style.display = cap.mode === 'none' ? '' : 'none';
      this.effortText.textContent = name;
      this.effortButton.title = zraT('推理强度：') + name + zraT(' · 点击调整');
      this.effortButton.setAttribute('aria-label', zraT('推理强度：') + name);
      const signature = JSON.stringify([this.app.modelChoice, cap, selected]);
      if (signature === this.effortSignature) return;
      this.effortSignature = signature;
      this.effortChoices.replaceChildren();
      this.effortChoices.hidden = cap.mode === 'none';
      for (const value of cap.choices || ['default']) {
        const button = this.button(
          this.app.reasoningName(value),
          () => this.app.setReasoning(value),
          'zra-effort-option'
        );
        button.textContent = this.app.reasoningName(value);
        button.title =
          value === 'default'
            ? choice?.backend
              ? zraT('跟随客户端')
              : zraT('使用服务商默认设置')
            : value;
        button.dataset.effort = value;
        button.setAttribute('role', 'radio');
        button.setAttribute('aria-checked', String(selected === value));
        button.tabIndex = selected === value ? 0 : -1;
        this.effortChoices.append(button);
      }
      if (
        ![...this.effortChoices.children].some((b) => b.tabIndex === 0) &&
        this.effortChoices.firstChild
      )
        this.effortChoices.firstChild.tabIndex = 0;
      this.effortBudget.hidden = cap.mode !== 'budget';
      if (cap.mode === 'budget') {
        this.budgetInput.min = cap.budget_min;
        this.budgetInput.max = cap.budget_max;
        this.budgetInput.placeholder = cap.budget_min + '–' + cap.budget_max;
        this.budgetInput.value = selected.startsWith('budget:')
          ? selected.slice(7)
          : '';
      }
    }
    buildProgress() {
      // A temporary turn while the POST is in flight; never insert speculative
      // messages in app.messages. The same status node moves into the saved reply.
      this.pendingTurn = this.el('div', undefined, 'zra-pending-turn');
      this.pendingQuestion = this.el('article', undefined, 'zra-message user');
      this.pendingQuote = this.el(
        'blockquote',
        undefined,
        'zra-quoted-message'
      );
      this.pendingQuote.hidden = true;
      this.pendingText = this.el('div', undefined, 'zra-body plain');
      this.pendingQuestion.append(this.pendingQuote, this.pendingText);
      this.pendingTurn.append(this.pendingQuestion);
      this.progress = this.el('div', undefined, 'zra-progress');
      this.progress.hidden = true;
      this.progressToggle = this.button(
        zraT('查看本轮研究进展'),
        () => {
          this.progressList.hidden = !this.progressList.hidden;
          this.progressToggle.setAttribute(
            'aria-expanded',
            String(!this.progressList.hidden)
          );
          if (!this.progressList.hidden) this.fillProgress();
        },
        'zra-progress-toggle'
      );
      this.progressToggle.setAttribute('aria-expanded', 'false');
      this.progressLead = this.el('strong', zraT('研究进展'));
      this.progressLine = this.el('span');
      this.progressLine.setAttribute('role', 'status');
      this.progressLine.setAttribute('aria-live', 'polite');
      this.progressToggle.replaceChildren(
        this.el('i', undefined, 'zra-live-dot'),
        this.progressLead,
        this.progressLine,
        icon(this.doc, 'down')
      );
      this.progressList = this.el('ol', undefined, 'zra-progress-list');
      this.progressList.hidden = true;
      this.progress.append(this.progressToggle, this.progressList);
    }
    clampInput(n) {
      return Math.min(Math.max(49, n), this.inputLimit || 184);
    }
    resizeInput() {
      if (!this.inputSizer) return;
      // Let Gecko size the wrapper in its normal layout pass. Never collapse or
      // measure the focused textarea while the IME is editing its selection.
      if (this.sizedDraft !== this.input.value) {
        this.sizedDraft = this.input.value;
        this.inputSizer.textContent = this.sizedDraft + '\u200b';
      }
      const floor = this.clampInput(this.manualHeight);
      if (floor !== this.inputFloor) {
        this.inputFloor = floor;
        this.inputArea.style.setProperty('--zra-input-min', floor + 'px');
        this.composer.firstElementChild.setAttribute('aria-valuemin', '49');
      }
    }
    syncDraft() {
      if (this.input.value !== this.app.draft) {
        this.input.value = this.app.draft;
        this.resizeInput();
        this.renderSkills();
      }
      this.recoverDraft.hidden = !this.app.failedDrafts?.has(
        this.app.conversation
      );
    }
    scopePicker(parent) {
      const wrap = this.el('label', undefined, 'zra-picker zra-scope');
      const text = this.el('span');
      wrap.append(icon(this.doc, 'scope'), text, icon(this.doc, 'down'));
      const select = this.el('select');
      select.setAttribute('aria-label', zraT('研究范围'));
      wrap.append(select);
      parent.append(wrap);
      return { wrap, text, select, signature: '' };
    }
    setPicker(picker, options, value, short, full) {
      const signature = JSON.stringify(options);
      if (signature !== picker.signature) {
        picker.select.replaceChildren();
        for (const [key, label] of options) {
          const o = this.el('option', label);
          o.value = key;
          picker.select.append(o);
        }
        picker.signature = signature;
      }
      picker.select.value = value;
      picker.select.title = full;
      picker.wrap.title = full;
      picker.text.textContent = short;
    }
    closeShot(focus = true) {
      this.shotDialog.hidden = true;
      this.shotFull.removeAttribute('src');
      if (focus) this.shotThumb.focus();
    }
    closeSkillChoices() {
      if (!this.skillChoices.hidden && this.skillPrompt())
        this.app.draft = this.input.value.slice(0, -1);
      for (const view of this.app.views.values()) {
        view.syncDraft();
        view.renderSkills();
      }
      this.input.focus({ preventScroll: true });
    }
    chooseSkill(skill) {
      if (skill && !this.app.skills.enabledEntries.includes(skill)) return;
      this.app.selectedSkill = skill;
      this.closeSkillChoices();
    }
    skillPrompt() {
      return /(^|\n)[/／]$/u.test(this.input.value);
    }
    renderSkills() {
      const selected = this.app.selectedSkill,
        entries = this.app.skills?.enabledEntries || [];
      this.activeSkill.hidden = !selected;
      this.activeSkill.textContent = selected?.name || '';
      this.input.title = entries.length ? zraT('输入 / 选择自定义技能') : '';
      const choices = this.skillChoices;
      choices.hidden = !entries.length || !this.skillPrompt();
      if (choices.hidden) return;
      if (this.skillEntries === this.app.skills.entries) return;
      this.skillEntries = this.app.skills.entries;
      choices.replaceChildren();
      for (const entry of entries) {
        const button = this.button(entry.name, () => this.chooseSkill(entry));
        button.addEventListener('keydown', (e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            this.closeSkillChoices();
          } else if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
            e.preventDefault();
            const next =
              e.key === 'ArrowUp'
                ? button.previousElementSibling
                : button.nextElementSibling;
            (next || this.input).focus();
          }
        });
        choices.append(button);
      }
    }
    renderScope() {
      const mode = this.app.scopeChoice(),
        entry = scopes.find((s) => s[0] === mode) || scopes[0];
      this.setPicker(
        this.scope,
        [...scopes.map((s) => [s[0], s[2]]), ['pick', zraT('选择文献…')]],
        entry[0],
        entry[1],
        entry[2]
      );
      this.paperPicker.renderControl();
    }
    renderComposer() {
      this.syncDraft();
      const q = this.app.quote;
      this.quoteCard.hidden = !q;
      if (this.lastQuote !== q) {
        this.shotEditor.hidden = true;
        if (!this.shotDialog.hidden) this.closeShot(false);
        this.lastQuote = q;
      }
      const shot = !!q?.shot;
      this.shotThumb.hidden = this.shotEdit.hidden = !shot;
      if (shot) {
        if (this.shotPreview.getAttribute('src') !== q.image)
          this.shotPreview.src = q.image;
        this.shotEdit.disabled = q.stage === 'reading';
        const msg =
          q.stage === 'reading'
            ? zraT('正在本机识别文字…')
            : q.text.trim()
              ? q.text
              : q.issue || zraT('未识别到文字，可校对或重选');
        this.quoteText.textContent =
          zraT('截图 · PDF 第 ') + (q.page_index + 1) + zraT(' 页 · ') + msg;
        this.quoteText.title = zraT('发送校对后的文字和页码，不发送图片');
        if (this.shotEditor.value !== q.text) this.shotEditor.value = q.text;
      } else {
        this.shotPreview.removeAttribute('src');
        this.shotEditor.hidden = true;
        if (q) {
          this.quoteText.textContent = q.text;
          this.quoteText.title = q.text;
        }
      }
      this.renderScope();
      this.renderSkills();
      this.renderModels();
      this.renderReasoning();
      const active = !!this.app.active;
      const submission = this.app.currentSubmission(),
        preparing = !!submission && submission.phase !== 'accepted';
      const stopping =
        !!this.app.stopRequests?.has(
          this.app.conversation + '/' + this.app.active
        ) ||
        (preparing && submission.cancelled);
      const canStop = active || preparing;
      this.renderDsh?.();
      const clientMode = !!this.app.selectedModelChoice()?.backend;
      const globe = this.onlineSearch;
      globe.hidden = !this.app.settings || clientMode;
      globe.disabled =
        clientMode || active || !!this.app.submitting || !this.app.conversation;
      if (this.app.onlineReady()) {
        const enabled = this.app.webSearchEnabled();
        globe.setAttribute('aria-pressed', String(enabled));
        const onlyIndex = this.app.webReady?.() === false;
        globe.setAttribute(
          'aria-label',
          onlyIndex ? zraT('仅引文追踪') : zraT('联网检索')
        );
        globe.title = onlyIndex
          ? enabled
            ? zraT('仅引文追踪 · 已开启')
            : zraT('仅引文追踪 · 已关闭')
          : enabled
            ? zraT('联网检索 · 已开启')
            : zraT('联网检索 · 已关闭');
      } else {
        globe.removeAttribute('aria-pressed');
        globe.title = zraT('暂无可用渠道，点击打开联网检索设置');
        globe.setAttribute('aria-label', globe.title);
      }
      this.renderClientRequest();
      if (this.sending !== canStop) {
        this.sending = canStop;
        this.send.replaceChildren(icon(this.doc, canStop ? 'stop' : 'send'));
      }
      this.send.setAttribute(
        'aria-label',
        stopping
          ? zraT('正在停止')
          : active
            ? zraT('停止任务')
            : preparing
              ? zraT('取消提交')
              : zraT('发送问题')
      );
      this.send.title = stopping
        ? zraT('正在结束当前操作')
        : active
          ? zraT('停止当前任务')
          : preparing
            ? zraT('取消本次提交')
            : zraT('发送问题（Enter 发送，Shift+Enter 换行）');
      this.send.disabled =
        stopping ||
        (!canStop &&
          (!!this.app.dshSwitching ||
            !!this.app.submitting ||
            !this.app.base ||
            !this.app.selectedModelChoice() ||
            (shot && (q.stage === 'reading' || !q.text.trim()))));
      this.updateStatus();
    }
    fillProgress() {
      const lines = this.app.timelines.get(this.app.active) || [];
      this.progressList.replaceChildren(
        ...(lines.length ? lines : [this.progressLine.textContent]).map((t) =>
          this.el('li', zraT(t))
        )
      );
    }
    updateStatus() {
      this.updateVerification();
      if (!this.progress) return;
      const tid = this.app.active,
        submitting = this.app.submitting && this.app.submittingCid === this.cid;
      const submission = this.app.currentSubmission();
      const rawNotice =
        this.app.uiError ||
        this.app.runtimeNotice ||
        (submission?.cancelled && submission.phase === 'posting'
          ? zraT('已请求取消，正在等待提交结果以停止任务…')
          : tid
            ? this.app.progressNotice || zraT('正在连接任务进展…')
            : submitting
              ? submission?.phase === 'accepted'
                ? zraT('正在载入已提交的消息…')
                : zraT('正在准备问题与检索范围…')
              : '');
      const notice = zraT(rawNotice);
      let row = this.runningRow;
      if (
        !row ||
        row.status !== 'running' ||
        row.message.task_id !== tid ||
        this.items.get(String(row.message.id)) !== row
      )
        row = null;
      if (notice) {
        if (row) {
          if (this.progress.parentNode !== row.article)
            row.article.insertBefore(this.progress, row.body);
          if (this.pendingTurn.parentNode) this.pendingTurn.remove();
        } else {
          const saved =
            submission?.taskId &&
            this.app.messages.some(
              (m) => m.role === 'user' && m.task_id === submission.taskId
            );
          const question =
            submitting && !saved ? this.app.submittingText || '' : '';
          const quote = question ? this.app.submittingQuote?.text || '' : '';
          this.pendingQuote.hidden = !quote;
          if (this.pendingQuote.textContent !== quote)
            this.pendingQuote.textContent = quote;
          if (this.pendingText.textContent !== question)
            this.pendingText.textContent = question;
          this.pendingQuestion.hidden = !question;
          if (this.progress.parentNode !== this.pendingTurn)
            this.pendingTurn.append(this.progress);
          if (this.flow.lastElementChild !== this.pendingTurn)
            this.flow.append(this.pendingTurn);
        }
      } else {
        if (this.progress.parentNode) this.progress.remove();
        if (this.pendingTurn.parentNode) this.pendingTurn.remove();
      }
      if (this.empty) this.empty.hidden = !!notice;
      if (this.progressLine.textContent !== notice) {
        this.progressLine.textContent = notice;
        if (!this.progressList.hidden) this.fillProgress();
      }
      const lead = this.app.uiError ? zraT('提示') : zraT('研究进展');
      if (this.progressLead.textContent !== lead)
        this.progressLead.textContent = lead;
      if (this.progressTask !== this.app.active || !notice) {
        this.progressList.hidden = true;
        this.progressToggle.setAttribute('aria-expanded', 'false');
        this.progressTask = this.app.active;
      }
      if (this.progress.hidden !== !notice) this.progress.hidden = !notice;
      this.refreshIndex();
      this.renderContextUsage();
    }
    renderClientRequest() {
      if (!this.clientRequest) return;
      const cid = this.app.conversation;
      const tid = this.app.active;
      const request = this.app.clientRequests?.get(tid);
      this.clientRequest.hidden = !request;
      if (!request) {
        this.clientRequestId = null;
        this.clientRequest.replaceChildren();
        return;
      }
      const key = JSON.stringify([cid, tid, request.id]);
      if (this.clientRequestId !== key) {
        this.clientRequestId = key;
        const approval =
          (request.detail || request.action) && !request.questions?.length;
        const title =
          approval && request.title !== '客户端请求操作确认'
            ? zraT('请确认操作：{0}', zraT(request.title))
            : zraT(request.title);
        this.clientRequest.replaceChildren(
          this.el(
            'strong',
            (request.client ? request.client + ' · ' : '') + title
          )
        );
        if (request.action)
          this.clientRequest.append(
            this.el('p', request.action, 'zra-client-action')
          );
        if (request.scope_note)
          this.clientRequest.append(
            this.el('p', zraT(request.scope_note), 'zra-client-scope')
          );
        if (request.repeat === true)
          this.clientRequest.append(
            this.el(
              'p',
              zraT('客户端再次请求确认，无法沿用上次的决定。'),
              'zra-client-scope'
            )
          );
        if (request.detail) {
          const details = this.el('details');
          details.open = !approval;
          details.append(
            this.el(
              'summary',
              zraT(
                String(request.action || '').endsWith('…')
                  ? '查看完整操作内容'
                  : '查看操作内容'
              )
            ),
            this.el('pre', request.detail)
          );
          this.clientRequest.append(details);
        }
        const fields = [];
        for (const question of request.questions || []) {
          const group = this.el('fieldset');
          group.append(this.el('legend', question.question));
          if (question.description)
            group.append(this.el('p', question.description));
          const choices = [];
          for (const option of question.options || []) {
            const label = this.el(
              'label',
              undefined,
              'zra-client-answer-option'
            );
            const input = this.el('input');
            input.type = question.multiple ? 'checkbox' : 'radio';
            input.name = request.id + '-' + question.id;
            input.value = option.label;
            label.append(input, this.el('span', option.label));
            if (option.description)
              label.append(this.el('small', option.description));
            group.append(label);
            choices.push(input);
          }
          const input = this.el(
            question.type === 'json' ||
              ['object', 'array'].includes(question.type)
              ? 'textarea'
              : 'input'
          );
          if (input.localName === 'input')
            input.type = question.secret ? 'password' : 'text';
          input.autocomplete = 'off';
          input.setAttribute('aria-label', question.question);
          input.placeholder = zraT(
            choices.length ? '也可以输入自己的回答' : '输入回答'
          );
          input.dataset.questionId = question.id;
          if (!question.multiple) {
            input.addEventListener('input', () => {
              if (input.value)
                for (const choice of choices) choice.checked = false;
            });
            for (const choice of choices)
              choice.addEventListener('change', () => {
                if (choice.checked) input.value = '';
              });
          }
          group.append(input);
          fields.push([
            question.id,
            () =>
              [
                ...choices
                  .filter((choice) => choice.checked)
                  .map((choice) => choice.value),
                input.value.trim()
              ]
                .filter(Boolean)
                .join(' / ')
          ]);
          this.clientRequest.append(group);
        }
        const result = this.el('p', '', 'zra-client-answer-result');
        result.setAttribute('role', 'status');
        const actions = this.el('div', undefined, 'zra-client-actions');
        for (const option of request.options || []) {
          const label =
            zraT(option.label) + (option.target ? ' · ' + option.target : '');
          const button = this.button(label, async () => {
            result.textContent = '';
            try {
              await this.app.replyToClient(cid, tid, request.id, {
                option: option.id,
                answers: ['cancel', 'reject'].includes(option.id)
                  ? {}
                  : Object.fromEntries(
                      fields.map(([id, value]) => [id, value()])
                    )
              });
            } catch (error) {
              result.textContent = zraT(error.message);
            }
          });
          button.dataset.clientAnswer = option.id;
          actions.append(button);
        }
        if (request.repeat === true) {
          const stop = this.button(zraT('停止本轮'), async () => {
            if (!this.app.canReplyToClient(cid, tid, request.id)) return;
            result.textContent = '';
            try {
              await this.app.stopTask(cid, tid);
            } catch (error) {
              result.textContent = zraT(error.message);
            }
          });
          stop.dataset.action = 'stop-client-task';
          actions.append(stop);
        }
        this.clientRequest.append(actions, result);
      }
      const busy = !this.app.canReplyToClient(cid, tid, request.id);
      for (const control of this.clientRequest.querySelectorAll(
        'button,input,textarea'
      ))
        control.disabled = busy;
    }
    buildTokenUsage() {
      this.tokenWrap = this.el('div', undefined, 'zra-token-wrap');
      this.tokenMeter = this.el('span', undefined, 'zra-token-meter');
      this.tokenMeter.tabIndex = 0;
      this.tokenSummary = this.el('span');
      this.tokenMeter.append(this.tokenSummary);
      this.tokenTooltip = this.el('section', undefined, 'zra-token-tooltip');
      this.tokenTooltip.setAttribute('role', 'tooltip');
      this.tokenTooltip.id =
        'zra-tokens-' + Math.random().toString(36).slice(2);
      this.tokenMeter.setAttribute('aria-describedby', this.tokenTooltip.id);
      this.tokenWrap.append(this.tokenMeter, this.tokenTooltip);
      for (const type of ['mouseenter', 'focusin'])
        this.listen(
          this.tokenWrap,
          type,
          () => delete this.tokenWrap.dataset.dismissed
        );
      this.listen(this.tokenWrap, 'keydown', (event) => {
        if (event.key === 'Escape') this.tokenWrap.dataset.dismissed = 'true';
      });
    }
    renderTokenUsage() {
      if (!this.tokenMeter) return;
      const usage = this.app.tokenUsage?.get(this.app.conversation) || {};
      const valid = (n) =>
        typeof n === 'number' && Number.isFinite(n) && n >= 0;
      this.tokenWrap.hidden =
        !valid(usage.total_tokens) || usage.total_tokens <= 0;
      const compact = (n) =>
        !valid(n)
          ? 'Unknown'
          : new Intl.NumberFormat('en-US', {
              notation: 'compact',
              maximumFractionDigits: 1
            }).format(n) + ' tok';
      const exact = (n) =>
        valid(n) ? new Intl.NumberFormat('en-US').format(n) + ' tok' : null;
      const rate = valid(usage.cache_hit_rate)
        ? Math.round(usage.cache_hit_rate * 100) + '%'
        : null;
      this.tokenSummary.textContent =
        (usage.complete === false ? zraT('已记录') + ' ' : '') +
        compact(usage.total_tokens) +
        (rate === null ? '' : ' · ' + zraT('缓存命中') + ' ' + rate);
      this.tokenMeter.setAttribute(
        'aria-label',
        zraT('Token 用量') + ' ' + this.tokenSummary.textContent
      );
      const heading = this.el('div', undefined, 'zra-token-heading');
      heading.append(
        this.el('strong', zraT('Token 用量')),
        this.el('strong', exact(usage.total_tokens))
      );
      const values = this.el('dl');
      for (const [label, value] of [
        [zraT('缓存命中'), rate],
        [zraT('未缓存输入'), exact(usage.uncached_tokens)],
        [zraT('缓存读取'), exact(usage.cached_tokens)],
        [zraT('输出'), exact(usage.output_tokens)]
      ])
        if (value !== null)
          values.append(this.el('dt', label), this.el('dd', value));
      this.tokenTooltip.replaceChildren(
        heading,
        values,
        this.el('small', zraT('本聊天累计 · 以服务返回的用量为准'))
      );
      if (usage.complete === false)
        this.tokenTooltip.append(
          this.el(
            'p',
            zraT('部分调用未返回用量；当前显示已记录用量，实际总量可能更高。')
          )
        );
      if (usage.cache_complete === false && rate !== null)
        this.tokenTooltip.append(
          this.el('p', zraT('缓存命中率仅按已返回缓存明细的输入计算。'))
        );
    }
    renderContextUsage() {
      this.renderTokenUsage();
      if (!this.contextMeter) return;
      const { window, usage } = this.app.currentContextUsage();
      const fmt = (n) => {
        const unit = n >= 1e6 ? 1e6 : n >= 1e3 ? 1e3 : 1;
        return (
          Number((n / unit).toFixed(1)).toString() +
          (unit === 1e6 ? 'M' : unit === 1e3 ? 'k' : '')
        );
      };
      let summary = zraT('尚未计算'),
        tokens =
          window > 0
            ? zraT('窗口容量：{0} tokens', fmt(window))
            : zraT('尚未确认模型容量');
      this.contextMeter.dataset.state = 'unknown';
      this.contextWrap.hidden = true;
      this.contextRing.setAttribute('stroke-dasharray', '0 100');
      if (window > 0 && usage && Number.isFinite(usage.input_tokens)) {
        const used = usage.input_tokens + (usage.output_tokens || 0),
          ratio = Math.max(0, Math.min(100, (used / window) * 100));
        this.contextWrap.hidden = used <= 0;
        const percent = Math.round(ratio),
          remaining = 100 - percent;
        this.contextMeter.dataset.state = remaining < 20 ? 'low' : 'ready';
        this.contextRing.setAttribute(
          'stroke-dasharray',
          `${Number(ratio.toFixed(2))} 100`
        );
        summary =
          (usage.basis === 'estimate' ? '≈ ' : '') +
          zraT('{0}% 已使用（{1}% 剩余）', percent, remaining);
        tokens = zraT('{0} / {1} 个 token 已使用', fmt(used), fmt(window));
      }
      this.contextSummary.textContent = summary;
      this.contextTokens.textContent = tokens;
      this.contextMeter.setAttribute(
        'aria-label',
        zraT('上下文窗口：') + ' ' + summary + ' ' + tokens
      );
    }
    buildIndex() {
      this.indexStrip = this.el('div', undefined, 'zra-index-strip');
      this.indexButton = this.button(
        zraT('索引状态'),
        () => (this.indexPanel.hidden ? this.openIndex() : this.closeIndex()),
        'zra-index-button'
      );
      this.indexDot = this.el('span', undefined, 'zra-index-dot');
      this.indexLabel = this.el('span', zraT('索引状态'));
      this.indexButton.replaceChildren(
        this.indexDot,
        this.indexLabel,
        icon(this.doc, 'down')
      );
      this.indexButton.setAttribute('aria-expanded', 'false');
      this.indexButton.setAttribute('aria-haspopup', 'dialog');
      this.indexPanel = this.el('section', undefined, 'zra-index-pop');
      this.indexPanel.hidden = true;
      this.indexPanel.setAttribute('role', 'dialog');
      this.indexPanel.setAttribute('aria-label', zraT('索引详情'));
      this.contextWrap = this.el('div', undefined, 'zra-context-wrap');
      this.contextMeter = this.el('span', undefined, 'zra-context-meter');
      this.contextMeter.tabIndex = 0;
      this.contextTooltip = this.el('div', undefined, 'zra-context-tooltip');
      this.contextTooltip.setAttribute('role', 'tooltip');
      this.contextTooltip.id =
        'zra-context-tip-' + Math.random().toString(36).slice(2);
      this.contextMeter.setAttribute(
        'aria-describedby',
        this.contextTooltip.id
      );
      this.contextSummary = this.el('div');
      this.contextTokens = this.el('div');
      this.contextTooltip.append(
        this.el('div', zraT('上下文窗口：')),
        this.contextSummary,
        this.contextTokens
      );
      this.contextWrap.append(this.contextMeter, this.contextTooltip);
      for (const event of ['mouseenter', 'focusin'])
        this.listen(
          this.contextWrap,
          event,
          () => delete this.contextWrap.dataset.dismissed
        );
      this.listen(this.contextWrap, 'keydown', (e) => {
        if (e.key === 'Escape') this.contextWrap.dataset.dismissed = 'true';
      });
      const ns = 'http://www.w3.org/2000/svg',
        ring = this.doc.createElementNS(ns, 'svg');
      ring.setAttribute('viewBox', '0 0 20 20');
      ring.setAttribute('aria-hidden', 'true');
      for (const type of ['track', 'used']) {
        const circle = this.doc.createElementNS(ns, 'circle');
        circle.setAttribute('cx', '10');
        circle.setAttribute('cy', '10');
        circle.setAttribute('r', '7.5');
        circle.setAttribute('fill', 'none');
        circle.setAttribute('stroke', 'currentColor');
        circle.setAttribute('stroke-width', '3');
        circle.setAttribute('pathLength', '100');
        circle.setAttribute('transform', 'rotate(-90 10 10)');
        circle.setAttribute('class', 'zra-context-' + type);
        ring.append(circle);
        if (type === 'used') this.contextRing = circle;
      }
      this.contextMeter.append(ring);
      this.buildTokenUsage();
      const metrics = this.el('div', undefined, 'zra-chat-metrics');
      metrics.append(this.tokenWrap, this.contextWrap);
      this.indexStrip.append(this.indexButton, metrics, this.indexPanel);
      this.box.append(this.indexStrip);
      this.renderContextUsage();
    }
    indexInfo() {
      const rows = (this.app.sourceRows || []).filter((r) => r.active),
        q = this.app.queues || {};
      const failed = rows.filter(
        (r) =>
          r.status?.endsWith('failed') ||
          ['failed', 'partial'].includes(r.ocr_status) ||
          ['unavailable', 'waiting_config'].includes(r.status)
      );
      const failedIds = new Set(failed.map((r) => r.source_id));
      const pending = rows.filter(
        (r) =>
          (!r.text_ready || !r.lexical_ready || !r.vector_ready) &&
          !failedIds.has(r.source_id)
      );
      const working = rows.some(
        (r) =>
          ['indexing', 'lexing', 'vectorizing'].includes(r.status) ||
          r.ocr_status === 'running'
      );
      let label;
      if (!this.app.base) label = zraT('本地组件未连接');
      else if (!this.app.hasIndex) label = zraT('正在读取索引状态');
      else if (!rows.length) label = zraT('尚无已授权文献');
      else if (working) label = zraT('索引处理中');
      else if (!pending.length && !failed.length) label = zraT('索引就绪');
      else if (q.pdf_paused && q.vector_paused) label = zraT('索引已暂停');
      else if (pending.length) label = zraT('索引待处理');
      else label = zraT('索引需处理');
      return {
        rows,
        q,
        failed,
        pending,
        label:
          label + (failed.length ? ' · ' + failed.length + zraT(' 项异常') : '')
      };
    }
    refreshIndex() {
      if (!this.indexLabel) return;
      const info = this.indexInfo(),
        title = info.label + zraT('，查看详情');
      if (this.indexLabel.textContent !== info.label)
        this.indexLabel.textContent = info.label;
      this.indexDot.classList.toggle('issue', !!info.failed.length);
      if (this.indexButton.title !== title) {
        this.indexButton.title = title;
        this.indexButton.setAttribute('aria-label', title);
      }
    }
    closeIndex() {
      if (this.indexPanel) {
        this.indexPanel.hidden = true;
        this.indexButton.setAttribute('aria-expanded', 'false');
      }
    }
    async openIndex() {
      this.closeHistory();
      this.indexPanel.hidden = false;
      this.indexButton.setAttribute('aria-expanded', 'true');
      this.drawIndex();
      if (!this.app.base) return;
      try {
        const info = await this.app.indexDetails();
        if (this.indexPanel.hidden || !this.box.isConnected) return;
        this.app.adoptIndex(info);
        this.drawIndex(info);
      } catch (err) {
        this.app.error(err);
      }
    }
    indexRowStatus(r, q) {
      if (r.ocr_status === 'running') return zraT('正在补充 OCR 或表格');
      if (r.reason || r.ocr_reason) return zraT(r.reason || r.ocr_reason);
      if (r.status === 'indexing') return zraT('正在提取文字层');
      if (r.status === 'lexing') return zraT('正在建立关键词索引');
      if (r.status === 'vectorizing') return zraT('正在向量化');
      if (r.ocr_status === 'queued' || r.status === 'awaiting_ocr')
        return q.ocr_paused ? zraT('已暂停') : zraT('等待 OCR');
      return r.status;
    }
    drawIndex(info) {
      const { rows, q, failed } = this.indexInfo();
      const title = this.el('div', undefined, 'zra-pop-title');
      title.append(
        this.el('strong', zraT('索引状态')),
        this.button(
          zraT('关闭索引详情'),
          () => {
            this.closeIndex();
            this.indexButton.focus();
          },
          'zra-icon',
          'close'
        )
      );
      this.indexPanel.replaceChildren(title);
      if (!this.app.base) {
        this.indexPanel.append(
          this.button(
            zraT('打开设置'),
            () => this.app.openSettings(),
            'zra-text-action'
          )
        );
        return;
      }
      const counts = this.el('dl', undefined, 'zra-counts');
      for (const [name, n] of [
        [zraT('授权'), rows.length],
        [zraT('可读正文'), rows.filter((r) => r.text_ready).length],
        [zraT('关键词就绪'), rows.filter((r) => r.lexical_ready).length],
        [zraT('向量就绪'), rows.filter((r) => r.vector_ready).length]
      ]) {
        const pair = this.el('div');
        pair.append(this.el('dt', name), this.el('dd', String(n)));
        counts.append(pair);
      }
      this.indexPanel.append(
        counts,
        this.el(
          'p',
          zraT(
            '文字层读取{0} · 向量化{1} · OCR{2}',
            q.pdf_paused ? zraT('已暂停') : zraT('已开启'),
            q.vector_paused ? zraT('已暂停') : zraT('已开启'),
            q.ocr_paused !== false ? zraT('已暂停') : zraT('已开启')
          ),
          'zra-muted'
        )
      );
      if (q.ocr_reason)
        this.indexPanel.append(this.el('p', zraT(q.ocr_reason), 'zra-muted'));
      const progress = new Map(
        (info?.pages || []).map((p) => [p.source_id, p])
      );
      const running = rows.filter((r) => r.ocr_status === 'running');
      const waiting = rows.filter(
        (r) =>
          r.ocr_status === 'queued' ||
          (!r.ocr_status && r.status === 'awaiting_ocr')
      );
      const paused =
        !running.length && waiting.find((r) => r.ocr_completed > 0);
      if (waiting.length)
        this.indexPanel.append(
          this.el('p', zraT('等待 OCR') + ' · ' + waiting.length, 'zra-muted')
        );
      const visible = new Map(
        [
          ...running,
          ...(paused ? [paused] : []),
          ...rows.filter((r) =>
            ['indexing', 'lexing', 'vectorizing'].includes(r.status)
          ),
          ...failed
        ].map((r) => [r.source_id, r])
      );
      for (const r of visible.values()) {
        const row = this.el('div', undefined, 'zra-index-row'),
          p = progress.get(r.source_id);
        row.append(
          this.el('strong', r.title),
          this.el('span', this.indexRowStatus(r, q))
        );
        if (p?.ocr_candidates)
          row.append(
            this.el(
              'span',
              zraT('OCR {0}/{1} 页', p.ocr_completed, p.ocr_candidates)
            )
          );
        if (
          r.status.endsWith('failed') ||
          ['failed', 'partial'].includes(r.ocr_status) ||
          r.status === 'waiting_config'
        )
          row.append(
            this.button(
              zraT('重试'),
              async () => {
                await this.app.api(this.app.path('/sources/retry'), 'POST', {
                  source_id: r.source_id
                });
                await this.openIndex();
              },
              'zra-text-action'
            )
          );
        this.indexPanel.append(row);
      }
      this.indexPanel.append(
        this.button(
          zraT('处理设置'),
          () => this.app.openSettings(),
          'zra-text-action'
        )
      );
    }
    createItem(m) {
      const article = this.el('article', undefined, 'zra-message ' + m.role);
      article.dataset.messageId = String(m.id);
      const quoted = this.el('blockquote', undefined, 'zra-quoted-message');
      quoted.hidden = true;
      const body = this.el('div', undefined, 'zra-body'),
        hint = this.el('p', undefined, 'zra-coverage');
      hint.hidden = true;
      const meta = this.el('footer', undefined, 'zra-meta'),
        stamp = this.el('time');
      meta.append(stamp);
      const incomplete = this.el('p', undefined, 'zra-incomplete');
      incomplete.hidden = true;
      incomplete.setAttribute('role', 'status');
      const row = {
        article,
        quoted,
        body,
        hint,
        incomplete,
        stamp,
        meta,
        message: m
      };
      article.append(quoted, body, incomplete, hint, meta);

      const citation = (event) =>
        event.target.closest?.('[data-citation-number]');
      for (const type of ['pointerover', 'focusin'])
        body.addEventListener(type, (event) => {
          const link = citation(event);
          if (!link || link.contains(event.relatedTarget)) return;
          this.scheduleCitation(row, link);
        });
      for (const type of ['pointerout', 'focusout'])
        body.addEventListener(type, (event) => {
          const link = citation(event);
          if (link && !link.contains(event.relatedTarget))
            this.deferCloseCitation();
        });
      body.addEventListener('click', (event) => {
        const link = citation(event);
        if (!link) return;
        event.preventDefault();
        event.stopPropagation();
        void this.showCitation(row, link, true);
      });
      if (m.role === 'assistant') {
        row.clientRun = this.el('span', undefined, 'zra-client-run');
        row.clientRun.hidden = true;
        row.openCodex = this.button(
          zraT('在 Codex 中继续'),
          () => {
            const id = row.message?.client_run?.codex_thread;
            if (this.canOpenCodex(row.message))
              Zotero.launchURL('codex://threads/' + id);
          },
          'zra-codex-link'
        );
        row.openCodex.hidden = true;
        meta.append(row.clientRun, row.openCodex);
        let resetCopy;
        const copy = this.button(
          zraT('复制'),
          () => {
            this.app.copyText(row.message.text || '');
            copy.replaceChildren(icon(this.doc, 'check'));
            copy.classList.add('copied');
            if (resetCopy) this.win.clearTimeout(resetCopy);
            resetCopy = this.win.setTimeout(() => {
              copy.replaceChildren(icon(this.doc, 'copy'));
              copy.classList.remove('copied');
              resetCopy = null;
            }, 1200);
          },
          'zra-meta-action',
          'copy'
        );
        copy.removeAttribute('title');
        row.branch = this.button(
          zraT('分支到新聊天'),
          () => this.app.branchChat(row.message),
          'zra-meta-action zra-branch',
          'branch'
        );
        row.branch.removeAttribute('title');
        const placeTip = () => {
          const r = row.branch.getBoundingClientRect();
          const box = this.box.getBoundingClientRect();
          const space = this.app.uiLocale().startsWith('en') ? 174 : 122;
          row.branch.classList.toggle('beside', box.right - r.right >= space);
          const shift =
            Math.min(
              box.right - 86,
              Math.max(box.left + 86, r.left + r.width / 2)
            ) - r.left;
          row.branch.style.setProperty('--branch-center', shift + 'px');
          row.branch.classList.toggle(
            'below',
            r.top < this.header.getBoundingClientRect().bottom + 38
          );
        };
        row.branch.addEventListener('pointerenter', placeTip);
        row.branch.addEventListener('focus', placeTip);
        meta.append(copy, row.branch);
      }
      const group = this.groupForItem();
      row.group = group;
      group.rows.add(row);
      this.items.set(String(m.id), row);
      group.shell.append(article);
      this.observer?.observe(article);
      return row;
    }
    updateItem(row, m) {
      const ended = row.status === 'running' && m.status !== 'running';
      row.status = m.status;
      if (m.role === 'assistant' && m.status === 'running')
        this.runningRow = row;
      if (this.runningRow === row && ended) this.runningRow = null;
      const waiting =
        m.role === 'assistant' &&
        m.status === 'running' &&
        !(m.text || '').trim();
      if (row.meta.hidden !== waiting) row.meta.hidden = waiting;
      if (row.branch) {
        row.branch.hidden = m.status !== 'completed' || !m.text?.trim();
      }
      if (row.clientRun) {
        row.clientRun.hidden = !m.client_run;
        if (row.openCodex) row.openCodex.hidden = !this.canOpenCodex(m);
        row.clientRun.textContent = m.client_run
          ? this.app.clientRunLabel(m.client_run)
          : '';
      }
      if (ended) row.checkedCoverage = false;
      row.message = m;
      const detail = this.details.get(m.task_id);
      const incomplete =
        m.role === 'assistant' && m.status !== 'running'
          ? [m.incomplete_notice, m.client_run?.cleanup_warning]
              .filter(Boolean)
              .map((text) => zraT(text))
              .join(' ')
          : '';
      if (row.incomplete.textContent !== incomplete)
        row.incomplete.textContent = incomplete;
      row.incomplete.hidden = !incomplete;
      const retryable =
        m.role === 'assistant' &&
        m.status === 'failed' &&
        m.model_retry &&
        this.app.messages.at(-1)?.id === m.id;
      if (retryable && !row.retryModel) {
        row.retryModel = this.button(
          zraT('继续回答'),
          () => this.app.retryModel(row.message),
          'zra-retry-model'
        );
        row.article.insertBefore(row.retryModel, row.meta);
      }
      if (row.retryModel) {
        row.retryModel.hidden = !retryable;
        row.retryModel.disabled = !!(this.app.active || this.app.submitting);
      }
      const changed =
        row.html !== m.html ||
        row.text !== m.text ||
        row.coverageDetail !== detail;
      if (changed) {
        const sel = this.win.getSelection();
        if (
          sel &&
          !sel.isCollapsed &&
          sel.rangeCount &&
          sel.getRangeAt(0).intersectsNode(row.body)
        ) {
          this.deferred = true;
        } else {
          this.restoreGroup(row.group, true);
          this.restoreBody(row);
          const next = this.el('div');
          const errorText =
            m.role === 'assistant' && m.status === 'failed' && m.text
              ? zraT(m.text)
              : '';
          if (errorText && errorText !== m.text) next.textContent = errorText;
          else if (m.html) this.app.safeHTML(this.doc, next, m.html);
          else next.textContent = m.text || '';
          row.coverage = m.role === 'assistant' ? coverage(next, detail) : null;
          row.body.replaceChildren(...Array.from(next.childNodes));
          row.body.classList.toggle('plain', !m.html);
          row.html = m.html;
          row.text = m.text;
          row.coverageDetail = detail;
          this.watchBody(row);
          row.hint.textContent = row.coverage?.hint || '';
          row.hint.hidden = !row.hint.textContent;
        }
      }
      row.quoted.hidden = !m.quote?.text;
      if (m.quote?.text && row.quoted.textContent !== m.quote.text)
        row.quoted.textContent = m.quote.text;
      if (!('timestamp' in row) || row.timestamp !== m.timestamp) {
        const stamp = dateText(m.timestamp);
        row.stamp.textContent = stamp;
        row.stamp.hidden = !stamp;
        if (stamp) {
          row.stamp.dateTime = m.timestamp;
          row.stamp.title = m.timestamp;
        } else {
          row.stamp.removeAttribute('datetime');
          row.stamp.removeAttribute('title');
        }
        row.timestamp = m.timestamp;
      }
      this.maybeCoverage(row);
      if (ended && !changed) this.watchBody(row);
    }
    maybeCoverage(row) {
      const m = row.message;
      if (
        m.role !== 'assistant' ||
        m.status === 'running' ||
        !m.task_id ||
        this.details.has(m.task_id) ||
        row.checkedCoverage
      )
        return;
      if (
        !/(?:本轮证据边界|检索范围：本轮返回|条已保存发现未明确纳入)/.test(
          m.text || ''
        )
      )
        return;
      row.needsCoverage = true;
      if (!this.observer) this.loadCoverage(row.article);
      else if (row.inFeed) this.queueCoverage(row);
    }
    queueCoverage(row) {
      if (row.checkedCoverage) return;
      if (!this.coverageQueue) this.coverageQueue = new Set();
      this.coverageQueue.add(row);
      this.scheduleVisibleCoverage();
    }
    scheduleVisibleCoverage() {
      if (!this.coverageQueue?.size) return;
      if (this.coverageTimer) this.win.clearTimeout(this.coverageTimer);
      this.coverageTimer = this.win.setTimeout(() => {
        this.coverageTimer = 0;
        for (const row of this.coverageQueue) {
          if (row.inFeed && row.article.isConnected)
            this.loadCoverage(row.article);
        }
        this.coverageQueue.clear();
      }, 110);
    }
    loadCoverage(article) {
      const row = this.items.get(article.dataset.messageId);
      if (!row?.needsCoverage || row.checkedCoverage) return;
      row.checkedCoverage = true;
      const cid = this.cid;
      this.app
        .taskDetail(cid, row.message.task_id)
        .then((detail) => {
          if (this.cid !== cid || !this.box.isConnected) return;
          this.details.set(row.message.task_id, detail);
          this.updateItem(row, row.message);
          this.positionFeed();
        })
        .catch(() => {
          /* Keep the complete saved answer until provenance is available. */
        });
    }
    collapseControl(target, action) {
      const footer = this.el('div', undefined, 'zra-collapse-footer');
      footer.append(
        this.button(
          zraT('折叠内容'),
          () => {
            this.follow = false;
            this.hideMessagePreview();
            if (action) action();
            else target.open = false;
            const anchor =
              target.localName === 'details'
                ? target.querySelector('summary')
                : target;
            anchor?.focus({ preventScroll: true });
            anchor?.scrollIntoView({ block: 'nearest' });
            this.positionFeed();
          },
          'zra-collapse-end',
          'up'
        )
      );
      return footer;
    }
    buildCitationPopover() {
      this.citationPopover = this.el(
        'section',
        undefined,
        'zra-citation-popover'
      );
      this.citationPopover.hidden = true;
      this.citationPopover.setAttribute('role', 'dialog');
      this.citationPopover.setAttribute('aria-label', zraT('引用来源'));
      this.citationPopover.id =
        'zra-citation-' + Math.random().toString(36).slice(2);
      for (const type of ['pointerenter', 'focusin'])
        this.listen(this.citationPopover, type, () =>
          this.cancelCitationTimers()
        );
      for (const type of ['pointerleave', 'focusout'])
        this.listen(this.citationPopover, type, (event) => {
          if (!this.citationPopover.contains(event.relatedTarget))
            this.deferCloseCitation();
        });
      this.box.append(this.citationPopover);
    }
    cancelCitationTimers() {
      this.win.clearTimeout(this.citationTimer);
      this.win.clearTimeout(this.citationCloseTimer);
      this.citationTimer = this.citationCloseTimer = 0;
    }
    scheduleCitation(row, link) {
      this.cancelCitationTimers();
      if (this.citationAnchor === link && !this.citationPopover.hidden) return;
      this.citationTimer = this.win.setTimeout(() => {
        this.citationTimer = 0;
        if (
          link.isConnected &&
          (link.matches(':hover') || link.contains(this.doc.activeElement))
        )
          void this.showCitation(row, link);
      }, 140);
    }
    deferCloseCitation() {
      this.win.clearTimeout(this.citationTimer);
      if (this.citationPinned) return;
      this.win.clearTimeout(this.citationCloseTimer);
      this.citationCloseTimer = this.win.setTimeout(
        () => this.closeCitation(),
        240
      );
    }
    closeCitation() {
      this.cancelCitationTimers();
      this.citationSerial = (this.citationSerial || 0) + 1;
      this.citationAnchor?.setAttribute('aria-expanded', 'false');
      this.citationAnchor = null;
      this.citationPinned = false;
      if (this.citationPopover) {
        this.citationPopover.hidden = true;
        this.citationPopover.replaceChildren();
      }
    }
    onCitationScroll() {
      // A click can race a queued scroll from layout or focus changes.
      // Keep a pinned card anchored while its citation is still on screen.
      if (this.citationPinned && this.citationAnchor?.isConnected) {
        const link = this.citationAnchor.getBoundingClientRect();
        const feed = this.feed.getBoundingClientRect();
        if (link.bottom > feed.top && link.top < feed.bottom)
          return this.positionCitation();
      }
      this.closeCitation();
    }
    positionCitation() {
      if (!this.citationAnchor?.isConnected) return this.closeCitation();
      const box = this.box.getBoundingClientRect(),
        anchor = this.citationAnchor.getBoundingClientRect();
      const popup = this.citationPopover;
      popup.style.left =
        Math.max(
          8,
          Math.min(anchor.left - box.left, box.width - popup.offsetWidth - 8)
        ) + 'px';
      const below = anchor.bottom - box.top + 6;
      popup.style.top =
        Math.max(
          8,
          Math.min(
            below + popup.offsetHeight <= box.height - 8
              ? below
              : anchor.top - box.top - popup.offsetHeight - 6,
            box.height - popup.offsetHeight - 8
          )
        ) + 'px';
    }
    async showCitation(row, link, pinned = false) {
      this.closeCitation();
      this.citationAnchor = link;
      this.citationPinned = pinned;
      const serial = this.citationSerial,
        cid = this.cid,
        number = link.dataset.citationNumber;
      const chunk = link.dataset.citationChunk;
      link.removeAttribute('title');
      link.setAttribute('aria-haspopup', 'dialog');
      link.setAttribute('aria-expanded', 'true');
      link.setAttribute('aria-controls', this.citationPopover.id);
      const close = this.button(
        zraT('关闭'),
        () => {
          link.focus({ preventScroll: true });
          this.closeCitation();
        },
        'zra-citation-close',
        'close'
      );
      const content = this.el(
        'div',
        zraT('正在加载来源…'),
        'zra-citation-content'
      );
      content.setAttribute('aria-live', 'polite');
      this.citationPopover.replaceChildren(close, content);
      this.citationPopover.hidden = false;
      this.positionCitation();
      try {
        const detail = await this.app.taskDetail(
          cid,
          row.message.task_id,
          row.message.status === 'running'
        );
        if (
          this.citationSerial !== serial ||
          this.cid !== cid ||
          !link.isConnected
        )
          return;
        const numbered = (detail.references || []).map((ref, i) => ({
          ...ref,
          citation_number: ref.citation_number ?? i + 1
        }));
        const exact = chunk && numbered.find((ref) => ref.chunk_id === chunk);
        const references = exact
          ? [exact]
          : numbered.filter((ref) => String(ref.citation_number) === number);
        content.replaceChildren(
          ...this.detailPanel({ ...detail, references }, row.coverage, link)
            .childNodes
        );
        if (!references.length)
          content.append(this.el('p', zraT('未找到此引用的来源记录。')));
        this.positionCitation();
        if (pinned) close.focus({ preventScroll: true });
      } catch (error) {
        if (this.citationSerial !== serial || this.cid !== cid) return;
        content.replaceChildren(
          this.el('p', zraT('来源加载失败，请重试。')),
          this.button(
            zraT('重试'),
            () => void this.showCitation(row, link, pinned)
          )
        );
        this.positionCitation();
      }
    }
    citationPageLabel(link) {
      const range = link.ownerDocument?.createRange?.();
      if (!range || !link.parentElement) return null;
      const block = link.closest('p, li, td') || link.parentElement;
      const adjacent = Array.from(
        block.querySelectorAll?.('[data-citation-number]') || []
      );
      const at = adjacent.indexOf(link);
      const boundary = /[。；;!?！？\n]/;
      range.selectNodeContents(block);
      if (at > 0) range.setStartAfter(adjacent[at - 1]);
      range.setEndBefore(link);
      const before = range.toString().slice(-180).split(boundary).pop();
      range.selectNodeContents(block);
      if (at >= 0 && adjacent[at + 1]) range.setEndBefore(adjacent[at + 1]);
      range.setStartAfter(link);
      // A following page number belongs to this link only when directly
      // attached to it. Never borrow a later paper's label in the same sentence.
      const suffix = range.toString().slice(0, 90).split(boundary)[0];
      const after =
        suffix.match(
          /^[\s）)\]】]*(?:[（(【[]\s*)?(?:(?:原文|PDF|物理|文件)\s*)*(?:第\s*\d+\s*页|(?:页|page|p\.)\s*[:：]?\s*\d+\b)/i
        )?.[0] || '';
      const labels = new Set();
      for (const m of (before + ' ' + after).matchAll(
        /第\s*(\d+)\s*页|(?:物理页|原文页|PDF\s*页|(?:\bpage|\bp\.))\s*[:：]?\s*(\d+)\b/gi
      ))
        labels.add(m[1] || m[2]);
      return labels.size === 1 ? [...labels][0] : null;
    }
    citationEvidence(link) {
      const block = link.closest('p, li, td') || link.parentElement;
      const range = link.ownerDocument?.createRange?.();
      if (!block || !range) return [];
      range.selectNodeContents(block);
      range.setEndBefore(link);
      // Include the preceding claim when multiple references follow a comparison.
      const claim = range
        .toString()
        .slice(-480)
        .split(/[。！？\n]/)
        .slice(-2)
        .join(' ');
      const hints = new Set();
      for (const match of claim.matchAll(
        /[“「"]([^”」"\n]{8,160})[”」"]|(?<![\d.])\d+\.\d+(?!\d|\.\d)/gu
      )) {
        hints.add(match[1] || match[0]);
      }
      return [...hints].slice(-12);
    }
    citationSource(ref, link) {
      const source = ref.zotero;
      const pages = source?.pages;
      if (!link || !Array.isArray(pages) || pages.length < 2) return source;
      // A label can only prioritize a page already present in this source.
      // For repeated links, require agreement within this same answer and chunk.
      let label = this.citationPageLabel(link);
      if (!label) {
        const body = link.closest('.zra-body');
        const labels = new Set();
        const peers = [];
        for (const other of body?.querySelectorAll('[data-citation-number]') ||
          []) {
          if (
            other === link ||
            other.dataset.citationChunk !== link.dataset.citationChunk ||
            other.dataset.citationNumber !== link.dataset.citationNumber
          )
            continue;
          const otherLabel = this.citationPageLabel(other);
          if (otherLabel) labels.add(otherLabel);
          peers.push(other);
        }
        if (!labels.size && pages.length <= 6) {
          const evidence = this.citationEvidence(link);
          if (link.dataset.citationChunk)
            for (const other of peers.slice(0, 6))
              evidence.push(...this.citationEvidence(other));
          if (evidence.length)
            return {
              ...source,
              pageEvidence: [...new Set(evidence)].slice(0, 16)
            };
        }
        if (labels.size !== 1) return source;
        label = [...labels][0];
      }
      const printed = ref.printed_pages || [];
      const matches = pages.filter((page) => {
        const i = ref.pages?.indexOf(page) ?? -1;
        return String(printed[i] || page) === label;
      });
      if (matches.length !== 1 || matches[0] === pages[0]) return source;
      return {
        ...source,
        pages: [matches[0], ...pages.filter((p) => p !== matches[0])]
      };
    }
    detailPanel(d, info, anchor = null) {
      const panel = this.el('section', undefined, 'zra-detail');
      panel.setAttribute('aria-label', zraT('引用来源'));
      for (const note of info?.notes || [])
        panel.append(this.el('p', note, 'zra-detail-limit'));
      for (const [i, ref] of (d.references || []).entries()) {
        const source = this.el('div', undefined, 'zra-source'),
          pages = (ref.pages || []).join(
            this.app.uiLocale?.() === 'en-US' ? ', ' : '、'
          );
        source.dataset.citationNumber = String(ref.citation_number ?? i + 1);
        if (ref.chunk_id) source.dataset.chunkId = ref.chunk_id;
        const label = `〔${ref.citation_number ?? i + 1}〕${ref.name || ref.short}`;
        if (ref.zotero)
          source.append(
            this.button(
              label,
              () => this.app.openSource(this.citationSource(ref, anchor)),
              'zra-source-link'
            )
          );
        else if (ref.url && /^https?:\/\//i.test(ref.url))
          source.append(
            this.button(
              label,
              () => Zotero.launchURL(ref.url),
              'zra-source-link'
            )
          );
        else source.append(this.el('strong', label));
        if (pages) {
          const labels = ref.printed_pages || [];
          const pageLabel = labels
            .filter(Boolean)
            .join(this.app.uiLocale?.() === 'en-US' ? ', ' : '、');
          source.append(
            this.el(
              'div',
              zraT('PDF 文件第 {0} 页', pages) +
                ' · ' +
                (pageLabel
                  ? zraT('文本页码 {0}', pageLabel) +
                    (labels.length !== ref.pages.length ||
                    labels.some((p) => !p)
                      ? ' · ' + zraT('部分页面未识别到文本页码')
                      : '')
                  : zraT('未识别到文本页码')),
              'zra-source-pages'
            )
          );
        }
        if (ref.chunk_id)
          source.append(this.el('code', ref.chunk_id, 'zra-source-chunk'));
        const excerptLabel = {
          abstract: '摘要片段',
          body: '正文片段',
          snippet: '检索片段',
          unavailable: '未保存原文片段，可点击标题查看来源。'
        }[ref.excerpt_kind];
        if (excerptLabel)
          source.append(this.el('div', zraT(excerptLabel), 'zra-source-pages'));
        const hasGaps = ref.excerpt_parts?.some((part) => part.gap_before);
        if (hasGaps || ref.excerpt_status === 'unverified_encoding')
          source.append(
            this.el(
              'small',
              hasGaps
                ? zraT('[…] 标记未能识别的原文字符，可点击标题核对 PDF。')
                : zraT('文字提取含异常字符，请点击标题核对原 PDF。'),
              'zra-source-notice'
            )
          );
        if (ref.excerpt) {
          const excerpt = this.el('p', undefined, 'zra-source-excerpt');
          for (const part of ref.excerpt_parts || [{ text: ref.excerpt }]) {
            if (part.gap_before) {
              const gap = this.el('span', '[…]', 'zra-source-gap');
              gap.setAttribute('title', zraT('未能识别的原文字符'));
              gap.setAttribute('aria-label', zraT('未能识别的原文字符'));
              excerpt.append(gap);
            }
            const text = part.text
              .replace(/\r\n?/g, '\n')
              .trim()
              .replace(/([^\n])\n(?!\n)/g, '$1 ')
              .replace(
                /([\u3400-\u9fff，。；：、！？）”]) +(?=[\u3400-\u9fff，。；：、！？（“])/g,
                '$1'
              );
            excerpt.append(this.el('span', text));
          }
          source.append(excerpt);
        }
        panel.append(source);
      }
      return panel;
    }
    render() {
      if (this.app.attached.get(this.win)?.pane.hidden) return;
      if (this.cid !== this.app.conversation) {
        this.paperPicker.close();
        this.closeCitation();
        this.cid = this.app.conversation;
        this.follow = true;
        this.latest.hidden = true;
        this.quoteAction.hidden = true;
        this.closeHistory();
        this.closeModelMenu();
        this.closeIndex();
        this.observer?.disconnect();
        this.bodyObserver?.disconnect();
        this.groupObserver?.disconnect();
        this.groups.clear();
        this.lastGroup = null;
        this.coverageQueue?.clear();
        this.items.clear();
        this.details.clear();
        this.runningRow = null;
        this.flow.replaceChildren();
        this.empty = null;
        this.navButtons.clear();
        this.navList.replaceChildren();
        this.activeNav = null;
        this.hideMessagePreview();
      }
      const title = ZRAI18n.conversationTitle(
        this.app.conversations.find((c) => c.id === this.cid)?.title
      );
      this.titleText.textContent = title;
      this.titleButton.title = title;
      this.titleButton.setAttribute(
        'aria-label',
        zraT('切换历史会话 · ') + title
      );
      if (!this.app.messages.length) {
        if (!this.empty) {
          this.empty = this.el('p', zraT('暂无消息'), 'zra-empty');
          this.flow.append(this.empty);
        }
      } else if (this.empty) {
        this.empty.remove();
        this.empty = null;
      }
      const ids = new Set();
      for (const m of this.app.messages) {
        ids.add(String(m.id));
        this.updateItem(this.items.get(String(m.id)) || this.createItem(m), m);
      }
      for (const [key, row] of this.items)
        if (!ids.has(key)) {
          const g = row.group;
          this.restoreGroup(g, true);
          g.rows.delete(row);
          this.observer?.unobserve(row.article);
          this.bodyObserver?.unobserve(row.body);
          row.article.remove();
          this.items.delete(key);
          if (!g.rows.size) {
            this.groupObserver?.unobserve(g.shell);
            g.shell.remove();
            this.groups.delete(g.shell);
            if (this.lastGroup === g) this.lastGroup = null;
          }
        }
      this.renderNavigation();
      this.renderComposer();
      this.positionFeed();
    }
  }
  return ChatView;
})();
