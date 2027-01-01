/* exported ZRA */
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
/* Privileged Zotero adapter. No model text is interpreted as code or a path. */
var ZRA = {
  views: new Map(),
  attached: new Map(),
  messages: [],
  conversations: [],
  conversation: null,
  pickedPapers: null,
  selectedSkill: null,
  quote: null,
  draft: '',
  active: null,
  streams: new Map(),
  browserPrompts: new Map(),
  clientRequests: new Map(),
  clientReplies: new Set(),
  // The most recently answered request ID, or null once a stop was accepted.
  // Never retain answers or grant a subsequent request on the user's behalf.
  settledClientRequests: new Map(),
  sourceRows: [],
  settings: null,
  destroyed: false,
  drafts: new Map(),
  detailReads: new Map(),
  loadSeq: 0,
  hasIndex: false,
  queues: null,
  uiError: '',
  progressNotice: '',
  syncIDs: new Set(),
  fullSyncPending: true,
  syncRows: null,
  streamUpdates: new Map(),
  timelines: new Map(),
  browserSessions: [],
  browserEnabled: null,
  browserSettingsViews: new Map(),
  browserStateRevision: 0,
  contextUsage: new Map(),
  tokenUsage: new Map(),
  adoptTokenUsage(cid, value) {
    if (!cid || !Array.isArray(value?.revision)) return;
    const old = this.tokenUsage.get(cid)?.revision;
    if (
      old &&
      (old[0] > value.revision[0] ||
        (old[0] === value.revision[0] && old[1] > value.revision[1]))
    )
      return;
    if (this.tokenUsage.size >= 64 && !this.tokenUsage.has(cid))
      this.tokenUsage.delete(this.tokenUsage.keys().next().value);
    this.tokenUsage.set(cid, value);
    if (cid === this.conversation)
      for (const view of this.visibleViews()) view.renderTokenUsage();
  },
  adoptContextUsage(cid, value) {
    if (!cid || !value || !Number.isSafeInteger(value.event_id)) return;
    const previous = this.contextUsage.get(cid);
    if (previous && previous.event_id >= value.event_id) return;
    if (this.contextUsage.size >= 64 && !this.contextUsage.has(cid))
      this.contextUsage.delete(this.contextUsage.keys().next().value);
    this.contextUsage.set(cid, value);
    if (cid === this.conversation)
      for (const view of this.visibleViews()) view.renderContextUsage();
  },
  currentContextUsage() {
    const choice = this.selectedModelChoice(),
      connection = this.settings?.connections.find(
        (c) => c.id === choice?.connection
      );
    const saved = this.contextUsage.get(this.conversation),
      model = saved?.model;
    const clean = (url) => String(url || '').replace(/\/+$/, '');
    const protocol = choice?.api_protocol || connection?.api_protocol || 'auto';
    // Settings IDs identify local records, not model/tokenizer identity. Imports
    // and restored chats can legitimately refer to different IDs for the same
    // endpoint. Require the actual request identity before reusing its usage.
    const matches = !!(
      choice &&
      connection &&
      model &&
      model.model === choice.model &&
      model.provider &&
      clean(model.base_url) &&
      model.provider === connection?.provider &&
      clean(model.base_url) === clean(connection?.base_url) &&
      (protocol === 'auto' || protocol === model.api_protocol) &&
      (choice.tokenizer_encoding || '') === (model.tokenizer_encoding || '')
    );
    const window =
      Number(
        choice?.context_window ||
          choice?.capacity_defaults?.values?.context_window
      ) || (matches ? saved.window_tokens : 0);
    return { window, usage: matches ? saved : null };
  },
  onlineReady() {
    return this.settings?.openalex?.enabled === true || this.webReady();
  },
  webReady() {
    return !!(
      this.browserSessions.length > 0 ||
      (this.settings?.tinyfish?.has_key &&
        this.settings.tinyfish.enabled !== false)
    );
  },
  webSearchPref(cid = this.conversation) {
    return 'webSearch.' + this.namespace + '.' + cid;
  },
  papersPref(cid = this.conversation) {
    return 'papers.' + this.namespace + '.' + cid;
  },
  restorePapers(cid) {
    const saved = this.getPref(this.papersPref(cid));
    if (saved == null) return null;
    try {
      const ids = JSON.parse(saved);
      if (Array.isArray(ids) && ids.every((id) => typeof id === 'string' && id))
        return [...new Set(ids)];
    } catch {
      // Never widen a damaged selection to the whole library.
    }
    return [];
  },
  setPapers(ids, keepOpen = null) {
    if (!this.conversation) return;
    // null follows the usual scope preference. Clearing an explicit list
    // returns just this chat to the current PDF, leaving new chats alone.
    if (ids === null) Zotero.Prefs.clear(this.pref + this.papersPref(), true);
    else this.setPref(this.papersPref(), JSON.stringify(ids));
    this.pickedPapers = ids;
    for (const view of this.views.values()) {
      if (view.paperPicker !== keepOpen) view.paperPicker.close();
      view.renderComposer();
    }
  },
  scopeChoice() {
    if (this.pickedPapers !== null)
      return this.pickedPapers.length ? this.pickedPapers : 'selected';
    return this.getPref('scope', 'all');
  },
  webSearchEnabled() {
    return (
      !!this.conversation && this.getPref(this.webSearchPref(), false) === true
    );
  },
  toggleWebSearch() {
    if (!this.onlineReady()) return this.openSettings('online');
    if (
      !this.conversation ||
      this.selectedModelChoice()?.backend ||
      this.active ||
      this.submitting
    )
      return;
    if (this.webSearchEnabled())
      Zotero.Prefs.clear(this.pref + this.webSearchPref(), true);
    else this.setPref(this.webSearchPref(), true);
    for (const view of this.views.values()) view.renderComposer();
  },
  adoptBrowsers(data) {
    if (this.destroyed) return;
    const wasReady = this.webReady();
    this.browserSessions = Array.isArray(data.sessions) ? data.sessions : [];
    this.browserEnabled =
      typeof data.enabled?.Chrome === 'boolean' &&
      typeof data.enabled?.Edge === 'boolean'
        ? data.enabled
        : null;
    if (wasReady !== this.webReady())
      for (const view of this.visibleViews()) view.renderComposer();
    this.updateBrowserSettings();
  },
  updateBrowserSettings() {
    for (const [panel, paint] of this.browserSettingsViews) {
      if (!panel.isConnected || panel.ownerDocument.defaultView?.closed)
        this.browserSettingsViews.delete(panel);
      else paint();
    }
  },
  refreshBrowsers() {
    if (this.destroyed || !this.base)
      return Promise.resolve({ sessions: this.browserSessions });
    if (this.browserRefresh) return this.browserRefresh;
    const win = Zotero.getMainWindow(),
      controller = new win.AbortController(),
      timer = win.setTimeout(() => controller.abort(), 5000);
    this.browserAbort = controller;
    const revision = this.browserStateRevision;
    this.browserRefresh = (async () => {
      try {
        const data = await this.api(
          '/v1/browser',
          'GET',
          undefined,
          controller.signal
        );
        if (revision === this.browserStateRevision) this.adoptBrowsers(data);
        return data;
      } catch (e) {
        if (revision === this.browserStateRevision)
          this.adoptBrowsers({ sessions: [] });
        throw e;
      } finally {
        win.clearTimeout(timer);
        this.browserRefresh = null;
        this.browserAbort = null;
      }
    })();
    return this.browserRefresh;
  },
  addProgress(tid, text) {
    if (!text || !tid) return;
    let lines = this.timelines.get(tid);
    if (!lines) {
      if (this.timelines.size >= 24)
        this.timelines.delete(this.timelines.keys().next().value);
      this.timelines.set(tid, (lines = []));
    }
    if (lines.at(-1) !== text) {
      lines.push(text);
      if (lines.length > 12) lines.shift();
    }
    if (this.active === tid) {
      this.progressNotice = text;
      this.refreshStatus();
    }
  },
  capture(win) {
    return ZRAShots.start(this, win);
  },
  chatFontSizes: [12, 13, 14, 15, 16, 17, 18, 19, 20, 22, 24, 25, 28, 32],
  chatFontSize() {
    const size = Number(this.getPref('chatFontSize', 17));
    return this.chatFontSizes.includes(size) ? size : 17;
  },
  setChatFont(size) {
    if (!this.chatFontSizes.includes(size)) return;
    this.setPref('chatFontSize', size);
    for (const v of this.views.values()) v.applyFont(size);
  },
  pref: 'extensions.zra.',
  protocol: 1,
  homeFile(name) {
    return this.home + (Zotero.isWin ? '\\' : '/') + name;
  },
  el(doc, tag, text, cls) {
    const n = doc.createElementNS('http://www.w3.org/1999/xhtml', tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  },
  button(doc, label, fn) {
    const n = this.el(doc, 'button', label);
    n.type = 'button';
    n.addEventListener('click', () =>
      Promise.resolve()
        .then(fn)
        .catch((e) => this.error(e))
    );
    return n;
  },
  brandButton(doc, action) {
    const button = this.button(doc, 'Agent for Research', action),
      image = this.el(doc, 'img');
    image.src = rootURI + 'icons/agent-64.png';
    image.alt = '';
    image.setAttribute('aria-hidden', 'true');
    image.width = 20;
    image.height = 20;
    image.style.cssText = 'display:block;flex:none;border-radius:4px;';
    button.prepend(image);
    button.style.cssText = 'display:inline-flex;align-items:center;gap:6px;';
    return button;
  },
  repairReaderEntries() {
    // The main-window toolbar already opens the agent. Remove only our legacy
    // duplicate PDF-toolbar entries, including readers kept open across upgrades.
    for (const reader of Zotero.Reader._readers || []) {
      const doc = reader._iframeWindow?.document;
      if (!doc) continue;
      const entries = [...doc.querySelectorAll('button')].filter(
        (node) =>
          node.hasAttribute('data-zra-reader-entry') ||
          (node.textContent.trim() === 'Agent for Research' &&
            node.querySelector('img')?.getAttribute('src') ===
              rootURI + 'icons/agent-64.png')
      );
      entries.forEach((node) => node.remove());
    }
  },
  getPref(k, fallback = null) {
    return Zotero.Prefs.get(this.pref + k, true) ?? fallback;
  },
  setPref(k, v) {
    Zotero.Prefs.set(this.pref + k, v, true);
  },
  uiLocale() {
    return typeof ZRAI18n === 'undefined' ? 'zh-CN' : ZRAI18n.locale;
  },
  async publishUILanguage() {
    if (!this.home) return;
    const choice = this.getPref('uiLanguage', 'auto');
    const locale =
      typeof ZRAI18n === 'undefined'
        ? 'zh-CN'
        : ZRAI18n.resolve(choice, Zotero.locale);
    await IOUtils.makeDirectory(this.home, { ignoreExisting: true });
    const file = this.homeFile('ui-language.json');
    await IOUtils.writeUTF8(file, JSON.stringify({ locale }), {
      tmpPath: file + '.tmp'
    });
  },
  error(e) {
    this.uiError = this.notice =
      typeof e === 'string' ? e : e?.message || zraT('操作失败');
    this.refreshStatus();
    Zotero.debug('ZRA: ' + this.notice);
  },
  async init() {
    this.clientID = Services.uuid.generateUUID().toString().slice(1, -1);
    // Gecko caches chrome stylesheets by URI across live add-on upgrades.
    this.styleURI =
      rootURI + 'chat.css?instance=' + encodeURIComponent(this.clientID);
    this.namespace = this.getPref('namespace');
    if (!this.namespace) {
      this.namespace = Services.uuid.generateUUID().toString().slice(1, -1);
      this.setPref('namespace', this.namespace);
    }
    const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment);
    this.home =
      env.get('ZRA_HOME') ||
      (Zotero.isMac
        ? Services.dirsvc.get('Home', Components.interfaces.nsIFile).path +
          '/Library/Application Support/ZoteroResearchAgent'
        : Services.appinfo?.OS === 'Linux'
          ? PathUtils.join(
              env.get('XDG_DATA_HOME').startsWith('/')
                ? env.get('XDG_DATA_HOME')
                : PathUtils.join(
                    Services.dirsvc.get('Home', Components.interfaces.nsIFile)
                      .path,
                    '.local',
                    'share'
                  ),
              'ZoteroResearchAgent'
            )
          : env.get('LOCALAPPDATA') + '\\ZoteroResearchAgent');
    await this.publishUILanguage().catch((e) => Zotero.logError(e));
    this.skills = new ZRACustomSkills(
      this,
      Services.dirsvc.get('ProfD', Components.interfaces.nsIFile).path
    );
    await this.skills.load().catch(() => {
      this.skills.unreadable = true;
    });
    if (this.destroyed) return;
    // The previous build can finish registering after Zotero has already
    // unloaded it during an early live update. Retire only our own stale pane.
    const panes = Zotero.PreferencePanes;
    const paneID = 'zra-preferences';
    if (
      panes.pluginPanes?.some((p) => p.id === paneID && p.pluginID === pluginID)
    )
      panes.unregister(paneID);
    this.pane = await panes.register({
      pluginID,
      src: rootURI + 'preferences.xhtml',
      label: 'Agent for Research',
      id: paneID,
      stylesheets: [this.styleURI]
    });
    if (this.destroyed) return;
    this.observer = Zotero.Notifier.registerObserver(
      { notify: (event, type, ids) => this.libraryChanged(event, type, ids) },
      ['item', 'file', 'collection', 'collection-item', 'item-tag', 'group'],
      'zra'
    );
    this.readerHandler = ({ reader, doc, params, append }) => {
      const annotation = params.annotation;
      if (!annotation?.text) return;
      append(
        this.button(doc, zraT('就此提问'), async () => {
          const item = Zotero.Items.get(reader.itemID),
            position = annotation.position;
          if (!Number.isInteger(position?.pageIndex))
            throw new Error(zraT('阅读器没有提供可靠物理页位置。'));
          this.quote = {
            source_type: 'pdf',
            text: annotation.text,
            library_id: item.libraryID,
            attachment_key: item.key,
            page_index: position.pageIndex,
            position
          };
          this.show(Zotero.getMainWindow());
          this.render();
        })
      );
    };
    Zotero.Reader.registerEventListener(
      'renderTextSelectionPopup',
      this.readerHandler,
      pluginID
    );
    this.repairReaderEntries();
    this.autoConnect();
  },
  attach(win) {
    if (this.destroyed) return;
    // During OS login the first main window may appear after plugin init.
    if (!this.base && !this.reconnectTimer) this.autoConnect();
    const mounted = this.attached.get(win);
    if (mounted?.pane.isConnected && mounted.button.isConnected) {
      this.clearStaleMounts(win, mounted);
      return;
    }
    if (mounted) this.detach(win);
    const doc = win.document,
      browser = doc.getElementById('browser');
    if (!browser) return;
    this.clearStaleMounts(win);
    win.__zraController = this;
    const splitter = this.el(doc, 'div');
    splitter.id = 'zra-splitter';
    splitter.setAttribute('role', 'separator');
    splitter.setAttribute('aria-label', zraT('调整 Agent for Research 宽度'));
    splitter.setAttribute('aria-orientation', 'vertical');
    splitter.tabIndex = 0;
    splitter.hidden = true;
    const pane = doc.createXULElement('vbox');
    pane.id = 'zra-sidebar';
    pane.hidden = true;
    const root = this.el(doc, 'div', undefined, 'zra-mount');
    pane.append(root);
    browser.append(splitter, pane);
    const button = this.brandButton(doc, () =>
      pane.hidden ? this.show(win) : this.hide(win)
    );
    button.id = 'zra-entry';
    (
      doc.getElementById('zotero-tabs-toolbar') ||
      doc.getElementById('zotero-toolbar-item-tree')
    ).append(button);
    let drag = null;
    const move = (e) => {
      if (drag) {
        e.preventDefault();
        this.resizePanel(win, drag.width + drag.x - e.clientX);
      }
    };
    const end = () => {
      if (drag) {
        drag = null;
        this.setPref('width', Math.round(pane.getBoundingClientRect().width));
      }
      win.removeEventListener('mousemove', move);
      win.removeEventListener('mouseup', end);
      win.removeEventListener('blur', end);
    };
    splitter.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      drag = { x: e.clientX, width: pane.getBoundingClientRect().width };
      win.addEventListener('mousemove', move);
      win.addEventListener('mouseup', end);
      win.addEventListener('blur', end);
    });
    splitter.addEventListener('keydown', (e) => {
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault();
        this.resizePanel(
          win,
          pane.getBoundingClientRect().width +
            (e.key === 'ArrowLeft' ? 20 : -20),
          true
        );
      }
    });
    const resize = () => this.resizePanel(win, parseFloat(pane.style.width));
    win.addEventListener('resize', resize);
    this.attached.set(win, {
      pane,
      splitter,
      button,
      cleanup: () => {
        end();
        win.removeEventListener('resize', resize);
      }
    });
    this.resizePanel(win, Number(this.getPref('width', 420)) || 420);
    this.mount(win, root);
  },
  clearStaleMounts(win, keep) {
    const nodes = new Set(keep ? [keep.pane, keep.splitter, keep.button] : []);
    for (const node of win.document.querySelectorAll(
      '#zra-sidebar,#zra-splitter,#zra-entry'
    ))
      if (!nodes.has(node)) node.remove();
    if (!keep)
      win.document
        .getElementById('browser')
        ?.classList.remove('zra-panel-open');
  },
  cleanupStep(fn) {
    try {
      fn();
    } catch (e) {
      Zotero.logError(e);
    }
  },
  resizePanel(win, requested, persist = false) {
    const a = this.attached.get(win);
    if (!a) return;
    const max = Math.max(320, Math.min(win.innerWidth * 0.52, 640)),
      width = Math.max(320, Math.min(Number(requested) || 420, max));
    a.pane.style.width = width + 'px';
    a.splitter.setAttribute('aria-valuenow', Math.round(width));
    a.splitter.setAttribute('aria-valuemin', '320');
    a.splitter.setAttribute('aria-valuemax', Math.round(max));
    if (persist) this.setPref('width', Math.round(width));
  },
  detach(win) {
    const a = this.attached.get(win);
    if (a) {
      this.cleanupStep(a.cleanup);
      for (const node of [a.pane, a.splitter, a.button])
        this.cleanupStep(() => node.remove());
      this.attached.delete(win);
    }
    if (win.__zraController === this) {
      delete win.__zraController;
      win.document
        .getElementById('browser')
        ?.classList.remove('zra-panel-open');
    }
    this.unmount(win);
  },
  show(win) {
    if (this.destroyed) return;
    this.attach(win);
    const a = this.attached.get(win);
    if (a) {
      a.pane.parentNode.classList.add('zra-panel-open');
      a.pane.hidden = false;
      a.splitter.hidden = false;
      const view = this.views.get(win);
      view?.render();
      view?.resizeInput();
      view?.positionFeed();
      if (!this.base || !this.settings || this.lifecycleLost) {
        this.autoConnect();
        return;
      }
      this.refreshBrowsers().catch(() => {});
      this.updateIndexStatus().catch((e) => this.error(e));
    }
  },
  hide(win) {
    const a = this.attached.get(win);
    if (a) {
      this.views.get(win)?.paperPicker.close();
      a.pane.hidden = true;
      a.splitter.hidden = true;
      a.pane.parentNode.classList.remove('zra-panel-open');
    } else win.close();
  },
  async openSettings(tab) {
    // A new preferences window renders its tabs after openPreferences returns.
    this.requestedSettingsTab = tab;
    const win = Zotero.Utilities.Internal.openPreferences(this.pane);
    const button = tab && win?.document?.getElementById('zra-tab-' + tab);
    if (button) {
      this.requestedSettingsTab = null;
      button.click();
    }
  },
  runtimeStatus(message) {
    if (this.destroyed || this.runtimeNotice === message) return;
    this.notice = this.runtimeNotice = message;
    if (this.runtimeFeedback?.isConnected) {
      this.runtimeFeedback.textContent = message;
      this.runtimeFeedback.parentElement.dataset.connected = String(
        message === zraT('本地组件已连接')
      );
    }
    this.refreshStatus();
  },
  async readBackend() {
    const endpoint = await IOUtils.readJSON(this.homeFile('endpoint.json'));
    const pairing = await IOUtils.readJSON(this.homeFile('pairing.json'));
    if (
      endpoint.service !== 'zotero-research-agent' ||
      endpoint.protocol !== 1 ||
      pairing.protocol !== 1 ||
      typeof pairing.token !== 'string' ||
      !Number.isInteger(endpoint.port) ||
      endpoint.port < 1 ||
      endpoint.port > 65535
    )
      throw Error(zraT('本地组件发现记录无效。'));
    const base = 'http://127.0.0.1:' + endpoint.port;
    const win = Zotero.getMainWindow(),
      controller = new win.AbortController();
    const timer = win.setTimeout(() => controller.abort(), 3500);
    try {
      const response = await win.fetch(base + '/v1/health', {
        headers: { Authorization: 'Bearer ' + pairing.token },
        signal: controller.signal
      });
      if (!response.ok) throw Error(zraT('本地组件连接失败。'));
      const health = await response.json();
      if (
        health.service !== 'zotero-research-agent' ||
        health.protocol !== 1 ||
        !health.capabilities?.includes('model_discovery_v1')
      ) {
        const mismatch = Error(
          zraT('本地运行组件不兼容，请结束当前任务并更新运行组件。')
        );
        mismatch.code = 'unsupported_backend';
        throw mismatch;
      }
      return { base, token: pairing.token, health, endpoint };
    } finally {
      win.clearTimeout(timer);
    }
  },
  async probeBackend() {
    const connection = await this.readBackend();
    const actual = connection.health.version;
    if (actual !== ZRARuntime.version) {
      this.base = null;
      this.token = null;
      const comparison = ZRARuntime.compareVersions(actual, ZRARuntime.version);
      const mismatch = Error(
        comparison < 0
          ? zraT('正在准备更新本地运行组件…')
          : zraT('本地组件版本较新，请先更新 Zotero 插件。')
      );
      mismatch.code =
        comparison < 0 ? 'backend_upgrade' : 'unsupported_backend';
      throw mismatch;
    }
    this.base = connection.base;
    this.supportsSkills =
      connection.health.capabilities.includes('custom_skill_v1');
    this.token = connection.token;
  },
  autoConnect() {
    if (
      this.destroyed ||
      this.connectionTask ||
      !Zotero.getMainWindow() ||
      !this.getPref('launchConsent', true) ||
      this.reconnectBlocked
    )
      return;
    this.connect(true, this.reconnectAttempts > 0).catch((e) => {
      if (!this.destroyed && !this.reconnectTimer) this.error(e);
    });
  },
  cancelReconnect() {
    if (this.reconnectTimer) {
      this.reconnectWindow?.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
      this.reconnectWindow = null;
    }
  },
  scheduleReconnect(error) {
    if (this.destroyed || !this.getPref('launchConsent', true)) return;
    this.lifecycleLost = true;
    if (
      error.code === 'unsupported_backend' ||
      error.code === 'backend_upgrade'
    ) {
      this.cancelReconnect();
      this.reconnectBlocked = true;
      this.runtimeStatus(zraT(error.message));
      return;
    }
    if (this.reconnectTimer || this.reconnectBlocked) return;
    const win = Zotero.getMainWindow();
    if (!win) return;
    const delay = Math.min(
      30000,
      2000 * 2 ** Math.min(this.reconnectAttempts || 0, 4)
    );
    this.reconnectAttempts = (this.reconnectAttempts || 0) + 1;
    this.runtimeStatus(zraT('本地组件暂时未连接，正在自动重试…'));
    this.reconnectWindow = win;
    this.reconnectTimer = win.setTimeout(() => {
      this.reconnectTimer = null;
      this.reconnectWindow = null;
      this.autoConnect();
    }, delay);
  },
  connect(launch = false, recovery = false) {
    if (this.connectionTask) return this.connectionTask;
    this.cancelReconnect();
    this.connectionTask = this.connectBackend(launch, recovery)
      .then((connected) => {
        if (connected && !this.destroyed) {
          if (this.lifecycleLost) {
            if (launch) this.scheduleReconnect(new Error('lifecycle'));
            return connected;
          }
          this.reconnectAttempts = 0;
          this.reconnectBlocked = false;
          this.runtimeStatus(zraT('本地组件已连接'));
          this.runtimeNotice = '';
          const pending = this.pendingSettings;
          this.pendingSettings = null;
          if (
            pending?.root.isConnected &&
            pending.root.contains(pending.status)
          )
            this.renderSettings(pending.win, pending.root).catch((e) =>
              this.error(e)
            );
        }
        return connected;
      })
      .catch((error) => {
        if (launch) this.scheduleReconnect(error);
        throw error;
      })
      .finally(() => {
        this.connectionTask = null;
      });
    return this.connectionTask;
  },
  async connectBackend(launch, recovery = false) {
    if (this.destroyed) return false;
    try {
      try {
        await this.probeBackend();
      } catch (first) {
        if (this.destroyed) return false;
        if (first.code === 'unsupported_backend' || !launch) throw first;
        this.uiError = '';
        if (recovery) {
          // Retries can start the installed, verified launcher only. Never loop
          // through an installer, an upgrade, or a user's model/chat request.
          if (first.code === 'backend_upgrade') throw first;
          const path = await ZRARuntime.recordedLauncher(
            this.home,
            ZRARuntime.packageForHost()
          );
          if (!path || this.destroyed || !this.getPref('launchConsent', true))
            throw first;
          await ZRARuntime.start(this, path);
        } else if (first.code === 'backend_upgrade')
          await ZRARuntime.upgrade(this);
        else await ZRARuntime.start(this);
        const deadline = Date.now() + 60000;
        for (;;) {
          if (this.destroyed) return false;
          try {
            await this.probeBackend();
            break;
          } catch (e) {
            if (e.code === 'unsupported_backend') throw e;
            if (Date.now() >= deadline)
              throw Error(
                zraT(
                  '运行组件已安装，等待后台连接超时。请在设置中点击“重试连接”。'
                ),
                { cause: e }
              );
            await Zotero.Promise.delay(500);
          }
        }
      }
      this.uiError = '';
    } catch (e) {
      this.runtimeNotice = '';
      if (this.runtimeFeedback?.isConnected) {
        this.runtimeFeedback.textContent = zraT(e.message);
        this.runtimeFeedback.parentElement.dataset.connected = 'false';
      }
      throw e;
    }
    if (this.destroyed) return false;
    // The first profile request can initialize the database and index services.
    // Do not put this cold start under the short recurring-heartbeat deadline:
    // timing it out used to leave saved models and all history unloaded.
    this.settings = await this.api(this.path('/settings'));
    if (this.destroyed) return false;
    // Saved models and history can still be read if only the lease timed out.
    // The heartbeat records the failure for the reconnect scheduler.
    await this.heartbeat().catch(() => {});
    if (this.destroyed) return false;
    if (!this.heartbeatTimer)
      this.heartbeatTimer = Zotero.getMainWindow().setInterval(() => {
        if (
          !this.connectionTask &&
          !this.reconnectTimer &&
          !this.reconnectBlocked
        )
          this.heartbeat().catch((e) => this.scheduleReconnect(e));
      }, 10000);
    await this.refreshBrowsers().catch(() => {});
    if (this.destroyed) return false;
    const history = await this.api(this.path('/conversations'));
    if (this.destroyed) return false;
    this.conversations = history.conversations;
    if (!this.conversation) {
      const saved = this.getPref('conversation');
      if (saved && this.conversations.some((c) => c.id === saved))
        await this.load(saved);
      else if (this.conversations.length)
        await this.load(this.conversations[0].id);
      else await this.newConversation();
    } else if (!this.submitting) await this.load(this.conversation);
    if (this.destroyed) return false;
    this.fullSyncPending = true;
    this.scheduleSync();
    if (!this.statusTimer)
      this.statusTimer = Zotero.getMainWindow().setInterval(() => {
        this.refreshBrowsers().catch(() => {});
        this.updateIndexStatus().catch(() => {});
      }, 5000);
    await this.updateIndexStatus();
    this.render();
    return true;
  },
  async heartbeat() {
    if (this.destroyed || this.heartbeatBusy) return;
    this.heartbeatBusy = true;
    const win = Zotero.getMainWindow();
    if (!win) {
      this.heartbeatBusy = false;
      return;
    }
    const controller = new win.AbortController();
    const timer = win.setTimeout(() => controller.abort(), 5000);
    try {
      // Rediscover after a backend restart; a stale port must not stop recovery.
      await this.probeBackend();
      await this.api(
        this.path('/lifecycle'),
        'POST',
        { client_id: this.clientID, state: 'active' },
        controller.signal
      );
      if (this.lifecycleLost) {
        this.fullSyncPending = true;
        this.scheduleSync();
        if (this.runtimeFeedback?.isConnected) {
          this.runtimeFeedback.textContent = zraT('本地组件已连接');
          this.runtimeFeedback.parentElement.dataset.connected = 'true';
        }
      }
      this.lifecycleLost = false;
    } catch (e) {
      this.lifecycleLost = true;
      if (this.runtimeFeedback?.isConnected) {
        this.runtimeFeedback.textContent = zraT('本地组件连接失败。');
        this.runtimeFeedback.parentElement.dataset.connected = 'false';
      }
      throw e;
    } finally {
      win.clearTimeout(timer);
      this.heartbeatBusy = false;
    }
  },
  async ensureLibrarySync(explicit = false) {
    const rules = Zotero.Libraries.getAll()
      .filter((l) => ['user', 'group'].includes(l.libraryType))
      .map((l) => ({
        library_id: l.libraryID,
        collection_key: null,
        include_children: false
      }))
      .sort((a, b) => a.library_id - b.library_id);
    const auth = await this.api(this.path('/authorization'));
    if (!explicit && !auth) return null;
    const same =
      auth?.rules?.length === rules.length &&
      rules.every((r) =>
        auth.rules.some(
          (a) => a.library_id === r.library_id && !a.collection_key
        )
      );
    if (
      !same &&
      !explicit &&
      !this.getPref('libraryProcessingAuthorized', false)
    )
      return auth;
    if (explicit) this.setPref('libraryProcessingAuthorized', true);
    return same
      ? auth
      : await this.api(this.path('/authorization'), 'PUT', {
          rules,
          cloud_consent: true
        });
  },
  path(p) {
    return '/v1/' + this.namespace + p;
  },
  async api(path, method = 'GET', body, signal) {
    if (!this.base || !this.token)
      throw new Error(zraT('请先连接本地运行组件。'));
    const response = await Zotero.getMainWindow().fetch(this.base + path, {
      method,
      headers: {
        Authorization: 'Bearer ' + this.token,
        'Content-Type': 'application/json'
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal
    });
    const value = await response.json();
    if (!response.ok) {
      const error = new Error(
        typeof value.detail === 'string'
          ? value.detail
          : zraT('请求失败（') + response.status + '）'
      );
      error.status = response.status;
      throw error;
    }
    return value;
  },
  async newConversation() {
    const v = await this.api(this.path('/conversations'), 'POST');
    await this.load(v.id);
  },
  async branchChat(message) {
    const parent = this.conversation;
    if (
      !parent ||
      this.branching ||
      message.role !== 'assistant' ||
      message.status !== 'completed' ||
      !this.messages.some(
        (m) => m.id === message.id && m.task_id === message.task_id
      )
    )
      return;
    const sequence = this.loadSeq;
    const choice = this.selectedModelChoice();
    const effort = choice && this.selectedReasoning(choice);
    const papers = this.pickedPapers;
    const web = this.webSearchEnabled();
    this.branching = true;
    try {
      const { id } = await this.api(
        this.path('/conversations/' + parent + '/fork'),
        'POST',
        {
          message_id: message.id,
          request_id: Services.uuid.generateUUID().toString(),
          english: this.uiLocale().startsWith('en')
        }
      );
      if (this.destroyed) return;
      if (choice) {
        this.rememberChatModel(choice, id);
        const saved = this.savedReasoning();
        saved[this.reasoningKey(choice, id)] = effort;
        this.setPref('conversationReasoning', JSON.stringify(saved));
      }
      if (papers != null)
        this.setPref(this.papersPref(id), JSON.stringify(papers));
      if (web) this.setPref(this.webSearchPref(id), true);
      if (parent === this.conversation && sequence === this.loadSeq) {
        await this.load(id);
      } else {
        const list = await this.api(this.path('/conversations'));
        if (!this.destroyed) this.conversations = list.conversations;
      }
    } finally {
      this.branching = false;
    }
  },
  async load(cid) {
    const sequence = ++this.loadSeq;
    const [v, h] = await Promise.all([
      this.api(this.path('/conversations/' + cid)),
      this.api(this.path('/conversations'))
    ]);
    if (sequence !== this.loadSeq || this.destroyed) return;
    if (cid !== this.conversation) {
      ZRAShots.cancel?.();
      this.pickedPapers = this.restorePapers(cid);
      if (this.conversation)
        this.drafts.set(this.conversation, {
          text: this.draft,
          quote: this.quote,
          skill: this.selectedSkill
        });
      const saved = this.drafts.get(cid);
      this.draft = saved?.text || '';
      this.quote = saved?.quote || null;
      this.selectedSkill = saved?.skill || null;
      this.progressNotice = '';
      this.uiError = '';
    }
    // A slow history response may have been assembled before a stop/completion
    // event arrived. Do not turn that finished task back into a running one.
    const messages = v.messages.map((m) => {
      const end = this.terminalMessages?.get(m.task_id);
      return m.role === 'assistant' &&
        m.status === 'running' &&
        end?.cid === cid
        ? end.message
        : m;
    });
    this.conversation = cid;
    this.messages = messages;
    this.setPref('conversation', cid);
    this.conversations = h.conversations;
    this.restoreChatModel(cid, v.messages);
    this.adoptContextUsage(cid, v.context_usage);
    this.adoptTokenUsage(cid, v.token_usage);
    this.active =
      messages.findLast((m) => m.role === 'assistant' && m.status === 'running')
        ?.task_id || null;
    this.progressNotice = this.timelines.get(this.active)?.at(-1) || '';
    this.render();
    if (this.active) this.stream(cid, this.active);
  },
  mount(win, root) {
    if (!this.destroyed && !this.views.has(win))
      this.views.set(win, new ZRAChatView(this, win, root));
  },
  unmount(win) {
    this.cleanupStep(() => this.views.get(win)?.destroy());
    this.views.delete(win);
    if (this.expanded === win) this.expanded = null;
  },
  expandFrom(win) {
    if (!this.attached.has(win)) {
      this.show(Zotero.getMainWindow());
      win.close();
      return;
    }
    if (this.expanded && !this.expanded.closed) {
      this.expanded.focus();
      return;
    }
    this.expanded = win.openDialog(
      'chrome://zra/content/chat-window.xhtml',
      'zra-expanded',
      'chrome,dialog=no,resizable',
      this
    );
  },
  async renameConversation(cid, title) {
    await this.api(this.path('/conversations/' + cid), 'PATCH', { title });
    this.conversations = (
      await this.api(this.path('/conversations'))
    ).conversations;
    this.render();
  },
  async deleteConversation(cid) {
    if (this.submitting && this.submittingCid === cid)
      throw new Error(zraT('问题正在提交，请稍后再删除。'));
    await this.api(this.path('/conversations/' + cid), 'DELETE');
    this.conversations = this.conversations.filter((c) => c.id !== cid);
    this.drafts.delete(cid);
    Zotero.Prefs.clear(this.pref + this.webSearchPref(cid), true);
    Zotero.Prefs.clear(this.pref + this.papersPref(cid), true);
    this.failedDrafts?.delete(cid);
    if (this.conversation === cid) {
      // Do not save the removed conversation's draft into the next chat.
      this.conversation = null;
      this.pickedPapers = null;
      this.selectedSkill = null;
      this.messages = [];
      this.active = null;
      this.draft = '';
      this.quote = null;
      this.progressNotice = '';
      this.uiError = '';
      this.setPref('conversation', '');
      this.render();
      if (this.conversations.length) await this.load(this.conversations[0].id);
      else await this.newConversation();
    } else this.render();
  },
  taskDetail(cid, tid, fresh = false) {
    const key = cid + '/' + tid;
    if (fresh) this.detailReads.delete(key);
    if (!this.detailReads.has(key)) {
      if (this.detailReads.size >= 32)
        this.detailReads.delete(this.detailReads.keys().next().value);
      const request = this.api(
        this.path('/conversations/' + cid + '/tasks/' + tid)
      ).then(async (detail) => {
        const message =
          this.conversation === cid &&
          this.messages.find(
            (m) => m.task_id === tid && m.role === 'assistant'
          );
        if (
          message &&
          message.status !== 'running' &&
          message.text?.includes('本轮证据边界')
        )
          detail.appendedLimits = await ZRAChatPresentation.appendedLimits(
            this,
            tid
          );
        return detail;
      });
      this.detailReads.set(key, request);
      request.catch(() => {
        if (this.detailReads.get(key) === request) this.detailReads.delete(key);
      });
    }
    return this.detailReads.get(key);
  },
  async pendingPapers(cid, tid) {
    if (
      cid !== this.conversation ||
      !this.messages.some((m) => m.role === 'assistant' && m.task_id === tid)
    )
      return null;
    await this.taskDetail(cid, tid);
    if (cid !== this.conversation) return null;
    return ZRAChatPresentation.pendingPapers(this, tid);
  },
  async stopCurrent() {
    const submission = this.currentSubmission();
    if (submission && submission.phase !== 'accepted') {
      submission.cancelled = true;
      if (submission.phase === 'preparing') {
        submission.controller.abort();
        this.restoreSubmission(submission);
        this.clearSubmission(submission);
      } else this.render(); // Keep the task POST alive so its returned ID can be stopped.
      return;
    }
    if (this.active) await this.stopTask(this.conversation, this.active);
  },
  currentSubmission() {
    return this.submission?.cid === this.conversation ? this.submission : null;
  },
  checkSubmission(submission) {
    if (submission.cancelled || this.destroyed) {
      const error = new Error(zraT('已取消提交'));
      error.name = 'AbortError';
      throw error;
    }
  },
  async prepareSubmission(submission, work) {
    this.checkSubmission(submission);
    const signal = submission.controller.signal;
    let abort;
    try {
      return await Promise.race([
        work(),
        new Promise((_, reject) => {
          abort = () => {
            const e = new Error(zraT('已取消提交'));
            e.name = 'AbortError';
            reject(e);
          };
          signal.addEventListener('abort', abort, { once: true });
          if (signal.aborted) abort();
        })
      ]);
    } finally {
      if (abort) signal.removeEventListener('abort', abort);
    }
  },
  restoreSubmission(submission) {
    if (submission.restored || submission.phase === 'accepted') return;
    submission.restored = true;
    const { cid, text, quote } = submission,
      skill = this.skills?.entries.includes(submission.skill)
        ? submission.skill
        : null,
      current = cid === this.conversation;
    const saved = current
      ? { text: this.draft, quote: this.quote, skill: this.selectedSkill }
      : this.drafts.get(cid);
    if (!saved?.text && !saved?.quote && !saved?.skill) {
      if (current) {
        this.draft = text;
        this.quote = quote;
        this.selectedSkill = skill;
      } else this.drafts.set(cid, { text, quote, skill });
    } else (this.failedDrafts ??= new Map()).set(cid, { text, quote, skill });
  },
  clearSubmission(submission) {
    if (this.submission !== submission) return;
    this.submission = null;
    this.submitting = false;
    this.submittingCid = null;
    this.submittingText = '';
    this.submittingQuote = null;
    this.render();
  },
  async stopTask(cid, tid) {
    const key = cid + '/' + tid,
      requests = (this.stopRequests ??= new Map());
    if (requests.has(key)) return requests.get(key);
    const pending = this.api(
      this.path('/conversations/' + cid + '/tasks/' + tid + '/stop'),
      'POST'
    );
    requests.set(key, pending);
    this.render();
    try {
      const result = await pending;
      this.setBrowserPrompt(cid, tid, null);
      if (this.clientRequests.delete(tid) || this.streams.has(tid))
        this.settledClientRequests.set(tid, null);
      if (cid === this.conversation && this.active === tid)
        this.addProgress(tid, zraT('已请求停止，正在结束当前操作…'));
      return result;
    } finally {
      requests.delete(key);
      this.render();
    }
  },
  chatModelChoices() {
    const models = this.settings?.chat_models || [];
    return this.settings?.external_clients
      ? [...models, ...ZRAClientSettings.choices(this.settings, this)]
      : models;
  },
  chatModels() {
    return [...new Set(this.chatModelChoices().map((choice) => choice.model))];
  },
  defaultModelChoice() {
    const choices = this.chatModelChoices(),
      main = this.settings?.roles.main;
    return (
      choices.find(
        (c) => c.backend === this.settings?.external_clients?.default
      ) ||
      choices.find((c) => c.id === this.settings?.default_model_choice) ||
      choices.find(
        (c) => c.connection === main?.connection && c.model === main?.model
      ) ||
      choices[0] ||
      null
    );
  },
  selectedModelChoice() {
    return (
      this.chatModelChoices().find((c) => c.id === this.modelChoice) ||
      this.defaultModelChoice()
    );
  },
  selectedModel() {
    return this.selectedModelChoice()?.model || '';
  },
  modelName(id) {
    return (
      {
        'deepseek-flash': 'DeepSeek Flash',
        'deepseek-v4-pro': 'DeepSeek V4 Pro'
      }[id] ||
      (id || '').split('/').pop() ||
      zraT('未配置')
    );
  },
  chatModelName(choice) {
    if (choice?.backend && choice.displayModel)
      return choice.name + ' · ' + choice.displayModel;
    return choice?.name || this.modelName(choice?.model);
  },
  clientRunLabel(run) {
    if (!run) return '';
    return [
      run.name,
      ZRAClientSettings.modelName(run.model) || zraT('模型未报告'),
      run.effort ? this.reasoningName(run.effort) : zraT('强度未报告')
    ].join(' · ');
  },
  loadClientModels(choice) {
    const kind = choice?.backend;
    const cfg = this.settings?.external_clients?.clients[kind];
    if (cfg?.installed && cfg.model_options_supported)
      ZRAClientSettings.discover(this, kind).catch(() => {});
  },
  setClientModel(value) {
    const choice = this.selectedModelChoice();
    if (!choice?.backend || !this.conversation) return;
    const cfg = this.settings.external_clients.clients[choice.backend];
    this.rememberChatModel({
      ...choice,
      model: value,
      client_model: value === cfg.model ? undefined : value
    });
    this.model = value;
    this.render();
  },
  chatConnectionName(id) {
    const connection = this.settings?.connections?.find((c) => c.id === id);
    return (connection && this.modelProviders.providerLabel(connection)) || id;
  },
  chatModelTitle(choice) {
    if (!choice) return zraT('未配置聊天模型');
    if (choice.backend) {
      const level = this.selectedReasoning(choice);
      const effort = level === 'default' ? choice.defaultEffort : level;
      return [
        choice.name,
        choice.displayModel || choice.model || zraT('客户端默认模型'),
        effort ? this.reasoningName(effort) : ''
      ]
        .filter(Boolean)
        .join(' · ');
    }
    return (
      this.chatModelName(choice) +
      ' · ' +
      this.chatConnectionName(choice.connection) +
      ' · ' +
      choice.model
    );
  },
  savedChatModels() {
    try {
      const saved = JSON.parse(this.getPref('conversationModels', '{}'));
      return saved && typeof saved === 'object' && !Array.isArray(saved)
        ? saved
        : {};
    } catch {
      return {};
    }
  },
  rememberChatModel(choice, cid = this.conversation) {
    if (!cid || !choice) return;
    const saved = this.savedChatModels(),
      key = this.namespace + ':' + cid;
    const value = {
      choice_id: choice.id,
      model: choice.model,
      client_model: choice.client_model,
      connection: choice.connection
    };
    if (
      saved[key]?.choice_id === value.choice_id &&
      saved[key]?.client_model === value.client_model &&
      saved[key]?.model === value.model &&
      saved[key]?.connection === value.connection
    )
      return;
    saved[key] = value;
    this.setPref('conversationModels', JSON.stringify(saved));
  },
  restoreChatModel(cid, messages = []) {
    const choices = this.chatModelChoices(),
      saved = this.savedChatModels()[this.namespace + ':' + cid];
    let choice,
      notice = '';
    if (saved) {
      // Old preferences contain just the connection/model tuple. Never migrate
      // solely by model name: two connections can expose the same model ID.
      const matches = choices.filter(
        (c) =>
          c.connection === saved.connection &&
          (c.backend || c.model === saved.model)
      );
      choice =
        matches.find((c) => c.id === saved.choice_id) ||
        (matches.length === 1 ? matches[0] : null);
      if (!choice) notice = zraT('原选模型或连接已变更');
    } else {
      const previous = messages.findLast(
        (m) => m.role === 'assistant' && m.model
      );
      const matches = choices.filter(
        (c) =>
          (previous?.client_run
            ? c.backend === previous.client_run.client
            : c.model === previous?.model) &&
          (!previous?.model_connection ||
            c.connection === previous.model_connection)
      );
      choice =
        matches.find((c) => c.id === previous?.model_choice) ||
        (matches.length === 1 ? matches[0] : null);
      if (previous && !choice)
        notice =
          matches.length > 1
            ? zraT('历史模型对应多个连接，尚未确定本聊天的连接')
            : zraT('历史模型已不在可选列表');
    }
    choice = choice || this.defaultModelChoice();
    this.modelChoice = choice?.id || '';
    this.model = choice?.model || '';
    if (notice)
      this.uiError =
        notice +
        zraT('，已改用默认模型 ') +
        this.chatModelTitle(choice) +
        zraT('。请在发送前确认聊天栏模型。');
    this.rememberChatModel(choice, cid);
    this.loadClientModels(choice);
  },
  setChatModel(id) {
    const choice = this.chatModelChoices().find((c) => c.id === id);
    if (!choice) return;
    this.modelChoice = choice.id;
    this.model = choice.model;
    this.rememberChatModel(choice);
    this.loadClientModels(choice);
    this.render();
  },
  reasoningCapability(choice = this.selectedModelChoice()) {
    return (
      choice?.reasoning_capabilities || {
        mode: 'unknown',
        choices: ['default'],
        source: 'unknown'
      }
    );
  },
  reasoningKey(choice = this.selectedModelChoice(), cid = this.conversation) {
    const conn = this.settings?.connections?.find(
      (c) => c.id === choice?.connection
    );
    return JSON.stringify([
      this.namespace,
      cid,
      choice?.connection,
      conn?.provider,
      conn?.base_url,
      choice?.model,
      this.reasoningCapability(choice).identity?.api_protocol ||
        choice?.api_protocol ||
        conn?.api_protocol ||
        'auto'
    ]);
  },
  savedReasoning() {
    try {
      const v = JSON.parse(this.getPref('conversationReasoning', '{}'));
      return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
    } catch {
      return {};
    }
  },
  validReasoning(value, cap) {
    if (cap.choices?.includes(value)) return true;
    const match = typeof value === 'string' && /^budget:(\d+)$/.exec(value);
    return !!(
      match &&
      cap.mode === 'budget' &&
      Number(match[1]) >= cap.budget_min &&
      Number(match[1]) <= cap.budget_max
    );
  },
  selectedReasoning(choice = this.selectedModelChoice()) {
    const cap = this.reasoningCapability(choice),
      saved = this.savedReasoning()[this.reasoningKey(choice)];
    const value =
      saved ??
      choice?.reasoning_choice ??
      choice?.reasoning_effort ??
      'default';
    return this.validReasoning(value, cap) ? value : 'default';
  },
  reasoningName(value) {
    return (
      {
        default: 'Default',
        none: 'None',
        minimal: 'Minimal',
        low: 'Low',
        medium: 'Medium',
        high: 'High',
        xhigh: 'XHigh',
        ultra: 'Ultra',
        max: 'Max',
        enabled: 'On'
      }[value] ||
      (value?.startsWith('budget:')
        ? Number(value.slice(7)).toLocaleString() + ' Tokens'
        : value)
    );
  },
  setReasoning(value) {
    if (!this.validReasoning(value, this.reasoningCapability()))
      throw new Error(zraT('请选择此模型支持的推理强度'));
    const saved = this.savedReasoning();
    saved[this.reasoningKey()] = value;
    this.setPref('conversationReasoning', JSON.stringify(saved));
    this.render();
  },
  // Only expose a choice when the service actually offers a retention period.
  // The backend preserves saved capability overrides for the same endpoint.
  cacheEditor(doc, parent, source, getIdentity) {
    const label = this.el(doc, 'label', zraT('缓存保留时间'), 'zra-cache-edit');
    const retention = this.el(doc, 'select');
    retention.dataset.field = 'cache_retention';
    label.append(retention);
    let identity;
    const paint = () => {
      if (
        retention.options.length > 1 &&
        identity === JSON.stringify(getIdentity())
      ) {
        if (!label.parentNode) parent.append(label);
      } else label.remove();
    };
    const update = (next) => {
      identity = JSON.stringify(getIdentity());
      const names = {
        '30m': zraT('30 分钟'),
        '12h': zraT('12 小时'),
        '24h': zraT('最长 24 小时'),
        in_memory: zraT('内存缓存（服务商管理）')
      };
      const options = new Set([
        'default',
        ...(next.cache_capabilities?.values || [])
      ]);
      retention.replaceChildren(
        ...[...options].map((value) =>
          Object.assign(
            this.el(
              doc,
              'option',
              value === 'default' ? zraT('服务商默认') : names[value] || value
            ),
            { value }
          )
        )
      );
      retention.value = next.cache_retention || 'default';
      retention.title = zraT(next.cache_capabilities?.note || '');
      paint();
    };
    update(source);
    return {
      paint,
      update,
      get: () =>
        label.parentNode
          ? {
              cache_retention: retention.value || 'default',
              cache_for: getIdentity()
            }
          : {}
    };
  },
  copyText(text) {
    Components.classes['@mozilla.org/widget/clipboardhelper;1']
      .getService(Components.interfaces.nsIClipboardHelper)
      .copyString(text);
  },
  safeHTML(doc, container, html) {
    const parsed = new doc.defaultView.DOMParser().parseFromString(
      html,
      'text/html'
    );
    const allowed = new Set(
      'p br strong em b i del ul ol li blockquote pre code h1 h2 h3 h4 hr table thead tbody tr th td span sub sup a'.split(
        ' '
      )
    );
    const copy = (n, parent) => {
      if (n.nodeType === 3) {
        parent.append(doc.createTextNode(n.textContent));
        return;
      }
      if (n.nodeType !== 1) return;
      if (!allowed.has(n.localName)) {
        for (const c of n.childNodes) copy(c, parent);
        return;
      }
      const e = this.el(doc, n.localName);
      if (n.localName === 'a') {
        const href = n.getAttribute('href') || '';
        if (/^https?:\/\//i.test(href))
          e.addEventListener('click', () => Zotero.launchURL(href));
        else if (/^#zra-cite-\d+$/.test(href)) {
          e.href = href;
          e.dataset.citationNumber = href.slice(10);
          const chunk = n.getAttribute('data-citation-chunk') || '';
          if (/^doc_[0-9a-f]{16}_chunk_\d{4,}$/.test(chunk))
            e.dataset.citationChunk = chunk;
        }
      }
      for (const c of n.childNodes) copy(c, e);
      parent.append(e);
    };
    for (const n of parsed.body.childNodes) copy(n, container);
  },
  visibleViews() {
    return [...this.views.values()].filter(
      (view) => !this.attached.get(view.win)?.pane.hidden
    );
  },
  render() {
    for (const view of this.visibleViews()) view.render();
  },
  refreshStatus() {
    for (const view of this.visibleViews()) view.updateStatus();
  },
  queueStreamUpdate(cid, message) {
    if (!this.visibleViews().length) return;
    this.streamUpdates.set(message.id, { cid, message });
    if (this.streamPaint) return;
    this.streamPaint = Zotero.getMainWindow().setTimeout(() => {
      this.streamPaint = null;
      const updates = [...this.streamUpdates.values()];
      this.streamUpdates.clear();
      for (const view of this.visibleViews()) {
        for (const entry of updates) {
          if (entry.cid !== this.conversation || view.cid !== entry.cid)
            continue;
          const row = view.items.get(String(entry.message.id));
          // A terminal event or a history reload may already have replaced this object.
          if (row?.message === entry.message && row.status === 'running')
            view.updateItem(row, entry.message);
        }
        view.positionFeed();
      }
    }, 80);
  },
  async evidencePage(reader, pages, hints) {
    await reader._initPromise;
    const view = reader._internalReader?._primaryView;
    if (!view) return null;
    await view.initializedPromise;
    const pdf = view._iframeWindow?.PDFViewerApplication?.pdfDocument;
    if (
      !pdf ||
      pages.some((n) => !Number.isInteger(n) || n < 1 || n > pdf.numPages)
    )
      return null;
    const normalize = (s) =>
      s.normalize('NFKC').replace(/\s+/gu, ' ').trim().toLowerCase();
    const texts = await Promise.all(
      pages.map(async (n) => {
        // Zotero's PDF reader exposes the same characters used by its Find tool.
        const args = Components.utils.cloneInto(
          { pageIndex: n - 1 },
          view._iframeWindow
        );
        const { chars } = await pdf.getPageData(args);
        const text = [];
        for (const c of chars) {
          text.push(c.u);
          if (c.spaceAfter || c.lineBreakAfter || c.paragraphBreakAfter)
            text.push(' ');
        }
        return normalize(text.join(''));
      })
    );
    // Unreadable pages, ties and conflicting evidence must keep the original order.
    if (texts.some((s) => !s)) return null;
    const values = texts.map(
      (s) => new Set(s.match(/(?<![\d.])\d+\.\d+(?!\d|\.\d)/gu) || [])
    );
    const hits = new Set();
    for (const hint of hints) {
      const needle = normalize(hint);
      const numeric = /^\d+\.\d+$/.test(needle);
      if (!numeric && needle.length < 8) continue;
      const match = pages.filter((_, i) =>
        numeric ? values[i].has(needle) : texts[i].includes(needle)
      );
      if (match.length === 1) hits.add(match[0]);
    }
    return hits.size === 1 ? [...hits][0] : null;
  },
  async openSource(source) {
    const origin = source.origins.find((o) => o.available) || source.origins[0];
    if (!origin?.available)
      throw new Error(zraT('原附件已不在授权范围或不可访问；历史摘录仍保留。'));
    if (
      origin.version_changed &&
      !Services.prompt.confirm(
        null,
        zraT('附件已更新'),
        zraT(
          '当前 PDF 与此回答引用的版本不同。页码可能变化，仍打开当前附件吗？'
        )
      )
    )
      return;
    const item = Zotero.Items.getByLibraryAndKey(
      origin.library_id,
      origin.attachment_key
    );
    if (!item) throw new Error(zraT('Zotero 中找不到原附件。'));
    const request = (this.sourceRequest = {});
    const reader = await Zotero.Reader.open(item.id, {
      pageIndex: Math.max(0, (source.pages[0] || 1) - 1)
    });
    if (
      !reader ||
      origin.version_changed ||
      !source.pageEvidence?.length ||
      source.pages.length < 2 ||
      source.pages.length > 6 ||
      typeof reader.navigate !== 'function'
    )
      return;
    const win = Zotero.getMainWindow();
    let timer;
    try {
      const page = await Promise.race([
        this.evidencePage(reader, source.pages, source.pageEvidence),
        new Promise((resolve) => {
          timer = win.setTimeout(() => resolve(null), 2300);
        })
      ]);
      if (
        !page ||
        page === source.pages[0] ||
        this.sourceRequest !== request ||
        this.destroyed
      )
        return;
      if (reader.tabID && win.Zotero_Tabs?.selectedID !== reader.tabID) return;
      await reader.navigate({ pageIndex: page - 1 });
    } catch {
      // Optional text lookup failed. The cited attachment is already open.
    } finally {
      if (timer) win.clearTimeout(timer);
    }
  },
  async paperCatalog(signal) {
    const win = Zotero.getMainWindow();
    if (!this.base) throw Error(zraT('请先连接本地运行组件。'));
    // Only the first catalog needs to wait for indexing. Later opens read
    // the live folder tree while any pending PDF reconciliation runs.
    while (!this.syncRows && this.syncing && !signal.aborted && !this.destroyed)
      await new Promise((resolve) => win.setTimeout(resolve, 50));
    if (signal.aborted || this.destroyed) return;
    if (!this.syncRows) await this.sync(false);
    else if (!this.syncing && (this.fullSyncPending || this.syncIDs.size))
      this.scheduleSync();
    if (signal.aborted || this.destroyed) return;
    const { sources } = await this.api(
      this.path('/sources'),
      'GET',
      undefined,
      signal
    );
    return sources;
  },
  paperLibraries() {
    // Even a newly created, empty collection has a place in the picker.
    return Zotero.Libraries.getAll()
      .filter((lib) => ['user', 'group'].includes(lib.libraryType))
      .map((lib) => ({
        id: lib.libraryID,
        name: lib.name,
        collections: Zotero.Collections.getByLibrary(lib.libraryID, true).map(
          ({ id, name, parentID }) => ({ id, name, parentID })
        )
      }));
  },
  selectedCollections(pane, tabs) {
    if (!pane) return [];
    // Zotero 11 can restore the reader before creating any library view.
    // Its pane getters dereference the absent tree. Use the saved collection
    // rows without activating a tab or changing the user's selection.
    if ('collectionsView' in pane && !pane.collectionsView) {
      const rows = tabs?.getUnloadedLibraryTabData?.()?.state?.collections;
      if (!Array.isArray(rows) || !rows.length) return [];
      const loaded = new Map(
        Zotero.Collections.getLoaded()
          .filter((c) => !c.deleted)
          .map((c) => ['C' + c.id, c])
      );
      return rows.map((row) => loaded.get(row)).filter(Boolean);
    }
    if (typeof pane.getSelectedCollections === 'function')
      return pane.getSelectedCollections() || [];
    // Zotero 8/9 expose a single collection, or false for a library root.
    const collection = pane.getSelectedCollection?.();
    return collection ? [collection] : [];
  },
  paperRows(sources) {
    const win = Zotero.getMainWindow(),
      pane = win.ZoteroPane;
    const reader = Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID);
    const opened = new Set(
      [
        ...win.Zotero_Tabs.getState().map((tab) => tab.data?.itemID),
        ...(Zotero.Reader._readers || []).map((r) => r.itemID)
      ].filter(Boolean)
    );
    const selected = new Set(pane.getSelectedItems().map((item) => item.id));
    const collections = new Set(
      this.selectedCollections(pane, win.Zotero_Tabs).map((c) => c.id)
    );
    const meta = new Map();
    for (const [id, record] of this.syncRows || [])
      meta.set(record.library_id + ':' + record.attachment_key, { id, record });
    const rows = [],
      represented = new Set();
    for (const row of sources) {
      if (!row.active) continue;
      const details = meta.get(row.library_id + ':' + row.attachment_key);
      if (!details) continue;
      const { id, record } = details;
      const attachment = Zotero.Items.get(id);
      if (!attachment || attachment.deleted || attachment.parentItem?.deleted)
        continue;
      // Use live Zotero membership, including moves during the sync delay.
      const item = attachment.parentItem || attachment;
      represented.add(item.id);
      const collectionIDs = item.getCollections(true);
      rows.push({
        row,
        record,
        collectionIDs,
        current: id === reader?.itemID,
        open: opened.has(id),
        inCollection: collectionIDs.some((key) => collections.has(key)),
        selected: selected.has(id) || selected.has(attachment.parentID),
        selectedPDF: selected.has(id)
      });
    }
    // Complete the local view of fully authorized libraries. A citation
    // without a synced PDF is visible, but cannot be submitted as a source.
    if (this.fullPaperLibraries?.size) {
      for (const item of Zotero.Items.getLoaded()) {
        if (
          !this.fullPaperLibraries.has(item.libraryID) ||
          represented.has(item.id) ||
          item.deleted
        )
          continue;
        try {
          if (
            item.isRegularItem() ||
            (item.isAttachment() && !item.parentID && item.isPDFAttachment())
          )
            rows.push(this.unsyncedPaper(item, collections));
        } catch {
          Zotero.debug('ZRA: skipped incomplete local item ' + item.id);
        }
      }
    }
    return rows;
  },
  unsyncedPaper(item, collections) {
    const collectionIDs = item.getCollections(true);
    const hasPDF =
      item.isAttachment() ||
      item
        .getAttachments()
        .some((id) => Zotero.Items.get(id)?.isPDFAttachment());
    return {
      row: {
        source_id: 'local-' + item.id,
        library_id: item.libraryID,
        status: 'unavailable',
        localReason: hasPDF ? zraT('PDF 尚未同步') : zraT('无 PDF 附件')
      },
      record: {
        item_key: item.key,
        title: item.getField('title') || item.getDisplayTitle() || item.key,
        authors: item
          .getCreators()
          .map((c) => [c.firstName, c.lastName].filter(Boolean).join(' ')),
        year: (item.getField('date') || '').match(/\d{4}/)?.[0] || '',
        tags: item.getTags().map((tag) => tag.tag),
        publicationTitle: item.getField('publicationTitle'),
        DOI: item.getField('DOI')
      },
      collectionIDs,
      inCollection: collectionIDs.some((key) => collections.has(key))
    };
  },
  async selection(override, signal, cleared = this.pickedPapers?.length === 0) {
    const mode = override || this.scopeChoice();
    if (Array.isArray(mode)) {
      const { sources } = await this.api(
        this.path('/sources'),
        'GET',
        undefined,
        signal
      );
      const available = new Map(
        sources.filter((r) => r.active).map((r) => [r.source_id, r])
      );
      if (
        !mode.length ||
        mode.some((id) => {
          const row = available.get(id);
          if (!row) return true;
          const attachment = Zotero.Items.getByLibraryAndKey(
            Number(row.library_id),
            row.attachment_key
          );
          return (
            !attachment || attachment.deleted || attachment.parentItem?.deleted
          );
        })
      )
        throw Error(zraT('部分勾选的文献已移除或不在同步范围内，请重新选择。'));
      if (mode.some((id) => available.get(id).status === 'unavailable'))
        throw Error(zraT('部分勾选的 PDF 不可用，请先下载或取消勾选。'));
      return { mode: 'attachments', source_ids: [...mode], require_all: true };
    }
    if (mode === 'all') return { mode: 'all' };
    const win = Zotero.getMainWindow(),
      pane = win.ZoteroPane;
    if (mode.startsWith('collection')) {
      const collections = this.selectedCollections(pane, win.Zotero_Tabs).map(
        (c) => ({
          library_id: c.libraryID,
          collection_key: c.key,
          include_children: mode === 'collection-tree'
        })
      );
      return { mode: 'collections', collections };
    }
    const reader = Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID);
    const selected = reader
      ? [Zotero.Items.get(reader.itemID)]
      : pane.getSelectedItems();
    if (cleared && !reader && selected.length !== 1)
      throw Error(
        zraT('已清除勾选，请打开一篇 PDF 或在 Zotero 中单选一篇文献。')
      );
    const keys = new Set();
    for (const item of selected) {
      if (item.isAttachment()) keys.add(item.libraryID + ':' + item.key);
      else
        for (const id of item.getAttachments()) {
          const a = Zotero.Items.get(id);
          keys.add(a.libraryID + ':' + a.key);
        }
    }
    let rows = (await this.api(this.path('/sources'), 'GET', undefined, signal))
      .sources;
    if (
      [...keys].some(
        (key) =>
          !rows.some(
            (r) => r.active && key === r.library_id + ':' + r.attachment_key
          )
      )
    ) {
      while (this.syncing && !this.destroyed) {
        if (signal?.aborted) throw new Error(zraT('操作已取消'));
        await new Promise((r) => win.setTimeout(r, 50));
      }
      if (this.destroyed) throw new Error(zraT('插件已关闭'));
      await this.sync(true);
      rows = (await this.api(this.path('/sources'), 'GET', undefined, signal))
        .sources;
    }
    return {
      mode: 'attachments',
      source_ids: rows
        .filter(
          (r) => r.active && keys.has(r.library_id + ':' + r.attachment_key)
        )
        .map((r) => r.source_id)
    };
  },
  nativeTerms(text) {
    // Keep a topical phrase before broad two-character discovery terms. No LLM call.
    const phrase = text
      .trim()
      .replace(/^[“"《]|[”"》？?。！!]+$/g, '')
      .replace(
        /^(?:请问|请解释|解释一下|什么是|什么叫|如何理解|what\s+is\s+|define\s+)/i,
        ''
      )
      .replace(
        /(?:是什么[呢啊呀]?|是什么意思[呢啊呀]?|指什么|怎么定义|如何定义|怎么理解|的定义|的含义)[？?。！!]*$/,
        ''
      )
      .trim();
    const terms = new Map();
    if (phrase && phrase.length <= 80) terms.set(phrase, true);
    for (const word of text.match(/[\u3400-\u9fff]+|[A-Za-z0-9]{3,}/g) || []) {
      if (word.length <= 20 && !terms.has(word)) terms.set(word, false);
      if (/[\u3400-\u9fff]/.test(word))
        for (let i = 0; i + 1 < word.length; i++) {
          const part = word.slice(i, i + 2);
          if (!terms.has(part)) terms.set(part, false);
        }
    }
    return [...terms].slice(0, 16);
  },
  async nativeDiscovery(text, scope, signal) {
    const check = () => {
      if (signal?.aborted) {
        const e = new Error(zraT('已取消提交'));
        e.name = 'AbortError';
        throw e;
      }
    };
    check();
    const eligible = await this.api(
      this.path('/index/native-scope'),
      'POST',
      scope,
      signal
    );
    check();
    const libs = new Map();
    for (const r of eligible) {
      const a = Zotero.Items.getByLibraryAndKey(r.library_id, r.attachment_key);
      if (!a) continue;
      if (!libs.has(r.library_id)) libs.set(r.library_id, new Map());
      libs.get(r.library_id).set(a.id, r.source_id);
    }
    const terms = this.nativeTerms(text),
      hits = new Map();
    let excerpts = 0;
    for (const [id, items] of libs) {
      for (const [term, phrase] of terms) {
        check();
        let ids = await Zotero.FullText.findItemsWithContent(term, id, [
          ...items.keys()
        ]);
        check();
        let cached = null;
        if (ids === null) {
          // Zotero uses null for a query unsupported by its index, not for no match.
          cached = await Zotero.FullText.findTextInItems(
            [...items.keys()],
            term
          );
          check();
          ids = cached.map((row) => row.id);
        }
        for (const key of ids || [])
          if (items.has(key)) {
            const source_id = items.get(key);
            if (!hits.has(source_id))
              hits.set(source_id, {
                source_id,
                terms: [],
                excerpt: '',
                phrase_hit: false
              });
            const row = hits.get(source_id);
            if (!row.terms.includes(term)) row.terms.push(term);
            if (phrase && !row.excerpt && excerpts < 20) {
              const found = (
                cached || (await Zotero.FullText.findTextInItems([key], term))
              ).find((r) => r.id === key);
              check();
              if (typeof found?.match === 'string' && found.match) {
                row.excerpt = found.match.slice(0, 350);
                row.phrase_hit = true;
                excerpts++;
              }
            }
          }
      }
    }
    const matches = [...hits.values()]
      .sort((a, b) => a.source_id.localeCompare(b.source_id))
      .slice(0, 150);
    return { source_ids: matches.map((r) => r.source_id), matches };
  },
  async nativeHits(text, scope) {
    return (await this.nativeDiscovery(text, scope)).source_ids;
  },
  async retryModel(message) {
    const last = this.messages.at(-1);
    if (
      this.active ||
      this.submitting ||
      !message?.model_retry ||
      last?.id !== message.id ||
      last.task_id !== message.task_id ||
      last.role !== 'assistant' ||
      last.status !== 'failed'
    )
      return;
    const question = this.messages.find(
      (m) => m.role === 'user' && m.task_id === last.task_id
    );
    if (!question?.text || !last.model_retry) return;
    if (this.draft || this.quote || this.selectedSkill)
      throw Error(zraT('请先保留或清空输入框中的内容，再继续上次回答。'));
    const retry = last.model_retry;
    if (this.selectedModelChoice()?.backend)
      throw Error(zraT('请先选择 API 模型，再继续上次回答。'));
    if (retry.online && (!this.onlineReady() || !this.webSearchEnabled()))
      throw Error(zraT('上次问题使用了联网检索，请先开启联网。'));
    const skill = retry.skill
      ? this.skills?.entries.find(
          (s) => s.name === retry.skill && s.enabled !== false
        )
      : null;
    if (retry.skill && !skill)
      throw Error(zraT('上次使用的技能当前不可用，请先启用它。'));
    const note = zraT('请继续核对上次回答的引用并补全回答。原问题如下。');
    const text =
      retry.citation_pending &&
      !question.text.startsWith(note) &&
      question.text.length + note.length < 30000
        ? note + '\n' + question.text
        : question.text;
    return this.send(text, retry.online, {
      ...retry,
      quote: question.quote,
      skill
    });
  },
  async send(text, online_search = false, retry = null) {
    if (this.submitting) return;
    if (this.active)
      throw new Error(zraT('当前会话有任务运行，可停止后再提问。'));
    if (!text.trim()) return;
    const quote = retry ? retry.quote : this.quote,
      wireQuote = ZRAShots.wire(quote),
      choice = this.selectedModelChoice();
    if (!choice) throw new Error(zraT('请先在设置中添加聊天模型。'));
    const model = choice.model,
      model_choice = choice.backend ? null : choice.id,
      model_connection = choice.backend ? null : choice.connection,
      reasoning_choice = this.selectedReasoning(choice);
    if (choice.backend) online_search = false;
    const scopeChoice = this.scopeChoice();
    const cleared = this.pickedPapers?.length === 0;
    const skill = retry ? retry.skill : this.selectedSkill;
    if (
      skill &&
      (skill.enabled === false || !this.skills?.entries.includes(skill))
    )
      throw Error(zraT('技能列表已变化，请重新打开设置。'));
    if (skill && !this.supportsSkills)
      throw Error(zraT('请更新本地运行组件后再使用自定义技能。'));
    let cid = this.conversation;
    const submission = {
      cid,
      text,
      quote,
      skill,
      phase: 'preparing',
      cancelled: false,
      controller: new (Zotero.getMainWindow().AbortController)()
    };
    this.submission = submission;
    this.draft = '';
    this.quote = null;
    this.selectedSkill = null;
    this.submitting = true;
    this.submittingCid = cid;
    this.submittingText = text;
    this.submittingQuote = quote;
    this.uiError = '';
    this.render();
    try {
      const authorized =
        online_search ||
        (await this.prepareSubmission(submission, () =>
          this.api(
            this.path('/authorization'),
            'GET',
            undefined,
            submission.controller.signal
          )
        ));
      this.checkSubmission(submission);
      if (!authorized && !choice.backend) {
        if (
          !Services.prompt.confirm(
            null,
            zraT('授权正文读取'),
            zraT(
              '允许读取全部收藏夹中的 PDF 文字层，用于文献问答？OCR 保持关闭；相关文本仅在提问时发给所选模型。'
            )
          )
        ) {
          submission.cancelled = true;
          throw new Error(zraT('操作已取消'));
        }
        await this.prepareSubmission(submission, () =>
          this.ensureLibrarySync(true)
        );
        this.checkSubmission(submission);
        await this.prepareSubmission(submission, () => this.sync(true));
      }
      const scope = await this.prepareSubmission(submission, () =>
        !authorized && choice.backend
          ? { mode: 'attachments', source_ids: [] }
          : this.selection(scopeChoice, submission.controller.signal, cleared)
      );
      this.checkSubmission(submission);
      if (retry) {
        const normalize = (s) =>
          JSON.stringify([
            s?.mode,
            [...(s?.source_ids || [])].sort(),
            (s?.collections || [])
              .map((c) =>
                JSON.stringify([
                  c.library_id,
                  c.collection_key,
                  !!c.include_children
                ])
              )
              .sort()
          ]);
        if (normalize(retry.selection) !== normalize(scope))
          throw Error(zraT('文献范围已变化，请切回原来的文献再继续。'));
      }
      if (!cid) {
        const created = await this.api(this.path('/conversations'), 'POST');
        this.checkSubmission(submission);
        cid = created.id;
        submission.cid = cid;
        this.submittingCid = cid;
        if (!this.conversation) {
          this.drafts.set(cid, {
            text: this.draft,
            quote: this.quote,
            skill: this.selectedSkill
          });
          await this.load(cid);
          this.refreshStatus();
        }
      }
      this.checkSubmission(submission);
      let native_source_ids = [],
        native_matches = [],
        native_status = 'ok';
      try {
        if (!choice.backend) {
          const found = await this.prepareSubmission(submission, () =>
            this.nativeDiscovery(text, scope, submission.controller.signal)
          );
          native_source_ids = found.source_ids;
          native_matches = found.matches;
        }
      } catch (e) {
        this.checkSubmission(submission);
        native_status = 'unavailable';
      }
      this.checkSubmission(submission);
      submission.phase = 'posting';
      this.render();
      const result = await this.api(
        this.path('/conversations/' + cid + '/tasks'),
        'POST',
        {
          question: text,
          ...(skill
            ? { custom_skill: { name: skill.name, content: skill.content } }
            : {}),
          agent_backend: choice.backend || 'api',
          request_id: Services.uuid.generateUUID().toString(),
          model,
          model_choice,
          model_connection,
          reasoning_choice,
          quote: wireQuote,
          scope,
          native_source_ids,
          native_matches,
          native_status,
          online_search
        }
      );
      submission.phase = 'accepted';
      submission.taskId = result.task_id;
      if (cid === this.conversation) {
        this.active = result.task_id;
        this.addProgress(result.task_id, zraT('已提交，等待研究进展'));
        this.render();
      }
      this.stream(cid, result.task_id);
      if (submission.cancelled) await this.stopTask(cid, result.task_id);
      if (cid === this.conversation) await this.load(cid);
    } catch (e) {
      if (!retry) this.restoreSubmission(submission);
      if (submission.cancelled && e.name === 'AbortError') return;
      throw e;
    } finally {
      this.clearSubmission(submission);
    }
  },
  recoverDraft() {
    const saved = this.failedDrafts?.get(this.conversation);
    if (!saved) return;
    this.failedDrafts.delete(this.conversation);
    // Swap, so the current draft remains recoverable too.
    if (this.draft || this.quote || this.selectedSkill)
      this.failedDrafts.set(this.conversation, {
        text: this.draft,
        quote: this.quote,
        skill: this.selectedSkill
      });
    this.draft = saved.text;
    this.quote = saved.quote;
    this.selectedSkill = saved.skill || null;
    this.render();
  },
  setBrowserPrompt(cid, tid, request) {
    const old = this.browserPrompts.get(tid);
    if (old?.id === request?.id) return;
    if (old?.timer != null) old.win.clearTimeout(old.timer);
    this.browserPrompts.delete(tid);
    if (request?.id && !this.destroyed) {
      const win = Zotero.getMainWindow();
      const prompt = {
        id: request.id,
        browser: request.browser,
        cid,
        tid,
        win
      };
      this.browserPrompts.set(tid, prompt);
      if (Zotero.isWin && cid === this.conversation && tid === this.active) {
        prompt.timer = win.setTimeout(() => {
          prompt.timer = null;
          if (this.visibleViews().some((v) => v.doc.hasFocus()))
            void this.showVerification(prompt, true);
        }, 2100);
      }
    }
    if (cid === this.conversation && !this.destroyed) this.refreshStatus();
  },
  async showVerification(prompt, automatic = false) {
    if (
      !prompt ||
      this.destroyed ||
      prompt.busy ||
      this.browserPrompts.get(prompt.tid) !== prompt ||
      this.active !== prompt.tid ||
      this.conversation !== prompt.cid ||
      this.stopRequests?.has(prompt.cid + '/' + prompt.tid)
    )
      return;
    prompt.busy = true;
    this.refreshStatus();
    try {
      const reply = await this.api(
        this.path(
          '/conversations/' +
            prompt.cid +
            '/tasks/' +
            prompt.tid +
            '/show-verification'
        ),
        'POST',
        { id: prompt.id, automatic }
      );
      if (this.browserPrompts.get(prompt.tid) !== prompt) return;
      if (reply.status === 'expired')
        this.setBrowserPrompt(prompt.cid, prompt.tid, null);
      else if (reply.status !== 'skipped')
        prompt.manual = reply.status !== 'shown';
    } catch {
      prompt.manual = true;
    } finally {
      prompt.busy = false;
      if (!this.destroyed && this.browserPrompts.get(prompt.tid) === prompt)
        this.refreshStatus();
    }
  },
  async stream(cid, tid) {
    if (this.streams.has(tid) || this.destroyed) return;
    const controller = new (Zotero.getMainWindow().AbortController)();
    this.streams.set(tid, controller);
    try {
      const response = await Zotero.getMainWindow().fetch(
        this.base +
          this.path('/conversations/' + cid + '/tasks/' + tid + '/events'),
        {
          headers: { Authorization: 'Bearer ' + this.token },
          signal: controller.signal
        }
      );
      if (!response.ok) throw new Error(zraT('事件连接失败'));
      const reader = response.body.getReader(),
        decoder = new (Zotero.getMainWindow().TextDecoder)();
      let buffer = '';
      while (!this.destroyed) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let end;
        while ((end = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, end);
          buffer = buffer.slice(end + 2);
          if (!block.startsWith('data: ')) continue;
          const e = JSON.parse(block.slice(6));
          if (e.task_id !== tid || e.conversation_id !== cid) continue;
          if (e.type === 'browser_verification') {
            if (!e.request && this.browserPrompts.has(tid))
              this.addProgress(tid, zraT('正在检查网页状态…'));
            this.setBrowserPrompt(cid, tid, e.request);
            continue;
          }
          if (e.type === 'progress') {
            this.addProgress(tid, e.text);
            continue;
          }
          if (e.type === 'context_usage') {
            this.adoptContextUsage(cid, e.context_usage);
            continue;
          }
          if (e.type === 'token_usage') {
            this.adoptTokenUsage(cid, e.token_usage);
            continue;
          }
          if (e.type === 'client_request') {
            const settled = this.settledClientRequests.get(tid);
            if (settled === null || (e.request && settled === e.request.id))
              continue;
            if (e.request) this.clientRequests.set(tid, e.request);
            else this.clientRequests.delete(tid);
            if (cid === this.conversation) this.render();
            continue;
          }
          const finished = ['completed', 'stopped', 'error'].includes(e.type);
          if (finished) {
            this.setBrowserPrompt(cid, tid, null);
            this.clientRequests.delete(tid);
            this.settledClientRequests.delete(tid);
          }
          if (cid !== this.conversation) continue;
          if (e.type === 'client_run') {
            const m = this.messages.find((m) => m.id === e.message_id);
            if (m) {
              m.client_run = e.client_run;
              this.render();
            }
            continue;
          }
          if (e.type === 'answer_delta') {
            const m = this.messages.find((m) => m.id === e.message_id);
            if (m) {
              if (!m.text && e.text)
                this.addProgress(tid, zraT('正在输出回答…'));
              m.text = e.text;
              m.html = e.html;
              m.state_text = zraT('正在回答');
              this.queueStreamUpdate(cid, m);
            }
          }
          if (finished) {
            if (e.browser_returned && this.active === tid)
              this.returnFromBrowser();
            const terminal = (this.terminalMessages ??= new Map());
            if (terminal.size >= 24)
              terminal.delete(terminal.keys().next().value);
            terminal.set(tid, { cid, message: e.message });
            const i = this.messages.findIndex((m) => m.id === e.message_id);
            if (i >= 0) this.messages[i] = e.message;
            this.detailReads.delete(cid + '/' + tid);
            for (const v of this.views.values()) v.details.delete(tid);
            if (this.active === tid) this.active = null;
            this.progressNotice = '';
            this.render();
            this.conversations = (
              await this.api(this.path('/conversations'))
            ).conversations;
            this.render();
          }
        }
      }
    } catch (e) {
      if (
        !this.destroyed &&
        e.name !== 'AbortError' &&
        cid === this.conversation
      )
        this.error(
          zraT('事件流已断开；点击设置里的重连即可恢复，不会重复执行任务。')
        );
    } finally {
      this.setBrowserPrompt(cid, tid, null);
      this.streams.delete(tid);
    }
  },
  canReplyToClient(cid, tid, rid) {
    return (
      !this.destroyed &&
      this.conversation === cid &&
      this.active === tid &&
      !!rid &&
      this.clientRequests.get(tid)?.id === rid &&
      !this.clientReplies.has(rid) &&
      !this.stopRequests?.has(cid + '/' + tid)
    );
  },
  async replyToClient(cid, tid, rid, payload) {
    if (!this.canReplyToClient(cid, tid, rid)) return;
    this.clientReplies.add(rid);
    let settled = false;
    try {
      this.render();
      await this.api(
        this.path(
          '/conversations/' + cid + '/tasks/' + tid + '/client-requests/' + rid
        ),
        'POST',
        payload
      );
      settled = true;
    } catch (error) {
      // A different window or the client may already have ended this prompt.
      // Preserve the form on transport and validation errors so it can be retried.
      if (![404, 409, 410].includes(error.status)) throw error;
      settled = true;
      if (this.clientRequests.get(tid)?.id === rid)
        this.addProgress(tid, zraT('客户端问题已结束。'));
    } finally {
      this.clientReplies.delete(rid);
      if (settled && this.clientRequests.get(tid)?.id === rid) {
        this.settledClientRequests.set(tid, rid);
        this.clientRequests.delete(tid);
      }
      this.render();
    }
  },
  returnFromBrowser() {
    const target =
      this.expanded && !this.expanded.closed
        ? this.expanded
        : Zotero.getMainWindow();
    target?.restore?.();
    target?.focus();
  },
  scheduleSync() {
    if (this.syncTimer) Zotero.getMainWindow().clearTimeout(this.syncTimer);
    if (this.base && !this.destroyed)
      this.syncTimer = Zotero.getMainWindow().setTimeout(
        () => this.sync(false).catch((e) => this.error(e)),
        1500
      );
  },
  libraryChanged(event, type, ids) {
    if (
      !this.base ||
      this.destroyed ||
      ['refresh', 'redraw', 'open', 'select'].includes(event)
    )
      return;
    if (type === 'file' && event !== 'download') return;
    if (['collection', 'collection-item', 'group', 'item'].includes(type))
      for (const view of this.views.values()) view.paperPicker.refresh();
    if (
      ['collection', 'group'].includes(type) ||
      ['delete', 'trash'].includes(event) ||
      !ids?.length
    ) {
      this.fullSyncPending = true;
    } else {
      for (const raw of ids) {
        const pair = String(raw).split('-');
        const id = Number(type === 'collection-item' ? pair[1] : pair[0]);
        if (!Number.isSafeInteger(id) || id <= 0) {
          this.fullSyncPending = true;
          break;
        }
        this.syncIDs.add(id);
      }
    }
    this.scheduleSync();
  },
  async sourceRecord(attachment, rules) {
    if (
      !attachment.isAttachment() ||
      !attachment.isPDFAttachment() ||
      attachment.deleted
    )
      return null;
    const item = attachment.parentID
      ? Zotero.Items.get(attachment.parentID)
      : attachment;
    if (item.deleted) return null;
    const collections = item
        .getCollections()
        .map((id) => Zotero.Collections.get(id))
        .filter(Boolean),
      ancestors = new Set();
    for (const c of collections) {
      for (let p = c.parentID; p;) {
        const parent = Zotero.Collections.get(p);
        if (!parent) break;
        ancestors.add(parent.key);
        p = parent.parentID;
      }
    }
    const keys = collections.map((c) => c.key);
    if (
      !rules.some(
        (r) =>
          r.library_id === item.libraryID &&
          (!r.collection_key ||
            keys.includes(r.collection_key) ||
            (r.include_children && ancestors.has(r.collection_key)))
      )
    )
      return null;
    let path = '';
    try {
      path = (await attachment.getFilePathAsync()) || '';
    } catch (e) {
      Zotero.debug(
        'ZRA: attachment path unavailable; skipped ' + attachment.key
      );
    }
    return {
      library_id: item.libraryID,
      item_key: item.key,
      attachment_key: attachment.key,
      path,
      title: item.getField('title') || attachment.getField('title'),
      authors: item
        .getCreators()
        .map((c) => [c.firstName, c.lastName].filter(Boolean).join(' ')),
      year: (item.getField('date') || '').match(/\d{4}/)?.[0] || '',
      abstract: item.getField('abstractNote') || '',
      tags: item.getTags().map((t) => t.tag),
      publicationTitle: item.getField('publicationTitle') || '',
      volume: item.getField('volume') || '',
      issue: item.getField('issue') || '',
      pages: item.getField('pages') || '',
      publisher: item.getField('publisher') || '',
      place: item.getField('place') || '',
      DOI: item.getField('DOI') || '',
      url: item.getField('url') || '',
      itemType: Zotero.ItemTypes.getName(item.itemTypeID) || '',
      collections: keys,
      collection_ancestors: [...ancestors]
    };
  },
  async sync(full = true) {
    if (full) this.fullSyncPending = true;
    if (this.syncing) {
      this.scheduleSync();
      return false;
    }
    this.syncing = true;
    const ids = this.syncIDs;
    this.syncIDs = new Set();
    const requestedFull = this.fullSyncPending;
    this.fullSyncPending = false;
    try {
      const auth = await this.ensureLibrarySync();
      if (!auth) {
        this.fullPaperLibraries = null;
        this.syncRows = null;
        for (const view of this.views.values()) view.paperPicker.refresh([]);
        return true;
      }
      const rulesKey = JSON.stringify(auth.rules);
      let rebuild =
        requestedFull || !this.syncRows || this.syncRules !== rulesKey;
      const attachments = new Set();
      const win = Zotero.getMainWindow();
      let slice = win.performance.now();
      const yieldIfBusy = async () => {
        if (this.destroyed) throw new Error(zraT('同步已结束'));
        if (win.performance.now() - slice >= 8) {
          await new Promise((resolve) => win.setTimeout(resolve, 0));
          slice = win.performance.now();
        }
      };
      if (!rebuild) {
        for (const id of ids) {
          await yieldIfBusy();
          const item = await Zotero.Items.getAsync(id);
          if (!item || item.deleted) {
            rebuild = true;
            break;
          }
          if (item.isAttachment()) attachments.add(item.id);
          else if (item.isRegularItem())
            for (const child of item.getAttachments()) attachments.add(child);
        }
      }
      if (rebuild) {
        attachments.clear();
        for (const libraryID of new Set(auth.rules.map((r) => r.library_id))) {
          const library = Zotero.Libraries.get(libraryID);
          if (!library) continue;
          await library.waitForDataLoad('item');
          for (const item of await Zotero.Items.getAll(
            libraryID,
            false,
            false
          )) {
            await yieldIfBusy();
            if (item.isAttachment() && item.isPDFAttachment())
              attachments.add(item.id);
          }
        }
      }
      const rows = rebuild ? new Map() : new Map(this.syncRows);
      let changed = rebuild;
      for (const id of attachments) {
        await yieldIfBusy();
        let row;
        try {
          const attachment = await Zotero.Items.getAsync(id);
          row = attachment && (await this.sourceRecord(attachment, auth.rules));
        } catch (e) {
          // A broken item cannot abort a complete snapshot or starve healthy PDFs.
          const previous = this.syncRows?.get(id);
          row = previous ? { ...previous, path: '' } : null;
          Zotero.debug('ZRA: skipped malformed attachment ' + id);
        }
        if (!row) {
          if (rows.delete(id)) changed = true;
          continue;
        }
        if (!changed && JSON.stringify(row) !== JSON.stringify(rows.get(id)))
          changed = true;
        rows.set(id, row);
      }
      if (changed && !this.destroyed) {
        // Reconcile requires a complete snapshot, including unaffected attachments.
        const result = await this.api(this.path('/sources/reconcile'), 'POST', {
          complete_snapshot: true,
          records: [...rows.values()]
        });
        this.sourceRows = result.sources;
        this.syncRows = rows;
        this.syncRules = rulesKey;
        this.fullPaperLibraries = new Set(
          auth.rules
            .filter((rule) => !rule.collection_key)
            .map((rule) => rule.library_id)
        );
        for (const view of this.views.values())
          view.paperPicker.refresh(result.sources);
        await this.updateIndexStatus();
      }
      return true;
    } catch (error) {
      this.fullSyncPending = true;
      throw error;
    } finally {
      this.syncing = false;
    }
  },
  indexDetails() {
    return this.api(this.path('/index?include_size=false'));
  },
  async updateIndexStatus() {
    if (
      this.destroyed ||
      !this.base ||
      this.indexPolling ||
      !this.visibleViews().length
    )
      return;
    this.indexPolling = true;
    try {
      const visible = this.visibleViews().filter((v) => !v.indexPanel.hidden);
      const result = await (visible.length
        ? this.indexDetails()
        : this.api(this.path('/sources')));
      this.adoptIndex(result);
      for (const view of visible)
        if (!view.indexPanel.hidden) view.drawIndex(result);
    } finally {
      this.indexPolling = false;
    }
  },
  adoptIndex(result) {
    this.sourceRows = result.sources || [];
    this.queues = result.queues || {};
    this.hasIndex = true;
    this.refreshStatus();
  },
  modelProviders: (() => {
    const compatible = (name, base_url, api_protocol = 'chat_completions') => ({
      name,
      base_url,
      api_protocol,
      provider: 'openai_compatible'
    });
    const presets = {
      openai: compatible('OpenAI', 'https://api.openai.com/v1', 'responses'),
      deepseek: {
        name: 'DeepSeek',
        provider: 'deepseek',
        base_url: 'https://api.deepseek.com'
      },
      siliconflow: {
        name: 'SiliconFlow',
        provider: 'siliconflow',
        base_url: 'https://api.siliconflow.cn/v1'
      },
      anthropic: compatible(
        'Anthropic (Claude)',
        'https://api.anthropic.com/v1'
      ),
      gemini: compatible(
        'Google Gemini',
        'https://generativelanguage.googleapis.com/v1beta/openai'
      ),
      xai: compatible('xAI (Grok)', 'https://api.x.ai/v1'),
      qwen: compatible(
        '阿里云百炼（通义）',
        'https://dashscope.aliyuncs.com/compatible-mode/v1'
      ),
      moonshot: compatible('Moonshot (Kimi)', 'https://api.moonshot.cn/v1'),
      zhipu: compatible('智谱（GLM）', 'https://open.bigmodel.cn/api/paas/v4'),
      volcengine: compatible(
        '火山方舟（豆包）',
        'https://ark.cn-beijing.volces.com/api/v3'
      ),
      minimax: compatible('MiniMax', 'https://api.minimax.io/v1'),
      openrouter: compatible('OpenRouter', 'https://openrouter.ai/api/v1'),
      mistral: compatible('Mistral AI', 'https://api.mistral.ai/v1'),
      groq: compatible('Groq', 'https://api.groq.com/openai/v1'),
      together: compatible('Together AI', 'https://api.together.xyz/v1'),
      fireworks: compatible(
        'Fireworks AI',
        'https://api.fireworks.ai/inference/v1'
      ),
      nvidia: compatible('NVIDIA NIM', 'https://integrate.api.nvidia.com/v1'),
      deepinfra: compatible('DeepInfra', 'https://api.deepinfra.com/v1/openai'),
      custom: {
        name: '自定义服务',
        provider: 'openai_compatible',
        base_url: ''
      }
    };
    const normalizeURL = (url) => (url || '').replace(/\/+$/, '');
    const presetFor = (c) => {
      if (!c.provider) return '';
      if (c.provider === 'siliconflow' || c.provider === 'deepseek')
        return c.provider;
      return (
        Object.keys(presets).find(
          (id) => presets[id].base_url === normalizeURL(c.base_url)
        ) || 'custom'
      );
    };
    const providerLabel = (connection, id = presetFor(connection)) => {
      const alias = connection.name?.trim();
      const preset = presets[id];
      if (!preset) return alias;
      // Older versions saved the localized preset name in the alias field.
      // Match only this endpoint's exact defaults, never arbitrary user text.
      const matches = (key) =>
        globalThis.ZRAI18n?.isLabel?.(key, alias) ?? alias === key;
      if (
        !alias ||
        matches(presets.custom.name) ||
        matches(preset.name) ||
        (id === 'zhipu' && (matches('智谱') || alias === 'Zhipu (GLM)'))
      )
        return zraT(preset.name);
      return alias;
    };
    return { presets, normalizeURL, presetFor, providerLabel };
  })(),
  async renderModelSettings(win, root, feedback, action) {
    const doc = win.document;
    let data = await this.api(this.path('/settings')),
      busy = false;
    const { normalizeURL, presetFor, providerLabel } = this.modelProviders;
    const presets = Object.fromEntries(
      Object.entries(this.modelProviders.presets).map(([id, p]) => [
        id,
        { ...p, name: zraT(p.name) }
      ])
    );
    const optionSelect = (key, values, value) => {
      const input = this.el(doc, 'select');
      input.dataset.field = key;
      for (const [id, label] of values)
        input.append(
          Object.assign(this.el(doc, 'option', label), { value: id })
        );
      input.value = value || '';
      return input;
    };
    const protocolOptions = [
      ['', zraT('按平台默认')],
      ['chat_completions', 'Chat Completions'],
      ['responses', 'Responses']
    ];
    const outputOptions = [
      ['', zraT('按平台默认')],
      ['max_tokens', 'max_tokens'],
      ['max_completion_tokens', 'max_completion_tokens']
    ];
    const connections = new Map(),
      connectionSelects = new Set(),
      pickers = new Set(),
      models = new Map();
    const connectionName = (id) => {
      const entry = connections.get(id);
      return entry ? providerLabel(entry.get()) || zraT('未命名服务') : id;
    };
    const roleValues = Object.fromEntries(
      Object.entries(data.roles).map(([k, v]) => [k, { ...v }])
    );
    let defaultId =
      data.default_model_choice ||
      data.chat_models.find(
        (c) =>
          c.connection === data.roles.main.connection &&
          c.model === data.roles.main.model
      )?.id;
    const modelServices = this.el(
      doc,
      'section',
      undefined,
      'zra-model-services'
    );
    root.append(modelServices);
    const services = this.el(
      doc,
      'section',
      undefined,
      'zra-settings-section zra-service-settings'
    );
    const serviceHeader = this.el(doc, 'div', undefined, 'zra-section-header');
    const serviceTitle = this.el(doc, 'h2', zraT('API 服务商'));
    serviceHeader.append(
      serviceTitle,
      ZRASettingsUI.help(
        this,
        doc,
        zraT('API 服务商'),
        zraT(
          '填写 API Key 后点击“模型获取”，再点击模型右侧的“添加”。测试通过后自动保存。'
        ),
        zraT(
          '展开服务商可更换密钥或设置接口地址。向量化和精排模型在“文献处理”中选择。'
        )
      )
    );
    modelServices.append(services);
    let attachPicker;
    const serviceList = this.el(doc, 'div', undefined, 'zra-card-list');
    services.append(serviceHeader, serviceList);
    const refreshConnections = () => {
      for (const select of connectionSelects) {
        const selected = select.value;
        select.replaceChildren(
          ...[...connections.keys()].map((id) =>
            Object.assign(this.el(doc, 'option', connectionName(id)), {
              value: id
            })
          )
        );
        select.value = connections.has(selected)
          ? selected
          : connections.has(roleValues.main.connection)
            ? roleValues.main.connection
            : [...connections.keys()][0] || '';
      }
      for (const editor of models.values()) editor.paint();
      for (const view of roleViews.values()) view.paint();
      for (const connection of connections.values()) connection.paint();
    };
    const invalidateConnections = (id) => {
      for (const picker of pickers)
        if (picker.connection.value === id)
          picker.invalidate(zraT('服务配置已改变，请重新获取模型列表。'));
    };
    const roleViews = new Map();
    const renderConnection = (c) => {
      let dirty = false,
        saved = { ...c },
        provider = c.provider,
        revision = 0;
      const card = this.el(doc, 'details', undefined, 'zra-service-card');
      card.dataset.connectionId = c.id;
      card.open = !c.provider;
      const header = this.el(doc, 'summary', undefined, 'zra-card-summary');
      const brand = this.el(doc, 'img', undefined, 'zra-card-icon');
      brand.alt = '';
      const heading = this.el(doc, 'span', undefined, 'zra-card-heading');
      const title = this.el(doc, 'strong');
      const count = this.el(doc, 'span', undefined, 'zra-card-caption');
      const labels = this.el(doc, 'span', undefined, 'zra-card-labels');
      heading.append(title);
      labels.append(heading, count);
      header.append(brand, labels);
      const body = this.el(doc, 'div', undefined, 'zra-card-body');
      card.append(header, body);
      const row = this.el(doc, 'div', undefined, 'zra-service-row'),
        preset = this.el(doc, 'select');
      preset.dataset.field = 'preset';
      preset.append(
        Object.assign(this.el(doc, 'option', zraT('选择模型服务商')), {
          value: ''
        })
      );
      for (const [id, p] of Object.entries(presets))
        preset.append(
          Object.assign(this.el(doc, 'option', p.name), { value: id })
        );
      preset.value = presetFor(c);
      const caption = zraT('模型服务商');
      const platform = this.el(doc, 'div', undefined, 'zra-provider-field');
      const menu = ZRASettingsUI.providerMenu(
        this,
        doc,
        preset,
        presets,
        caption,
        rootURI
      );
      platform.append(this.el(doc, 'span', caption), menu.wrapper);
      if (!provider) row.append(platform);
      const keyLabel = this.el(doc, 'label'),
        keyCaption = this.el(doc, 'span'),
        secret = ZRASettingsUI.secretField(this, doc, '', zraT, data),
        key = secret.input;
      const { session } = secret;
      secret.saved(c);
      key.dataset.field = 'api_key';
      key.setAttribute('aria-label', 'API Key');
      keyLabel.append(keyCaption, key);
      row.append(keyLabel);
      body.append(row);
      const chips = this.el(doc, 'div', undefined, 'zra-model-chips');
      const editors = this.el(doc, 'div', undefined, 'zra-model-editors');
      body.append(chips, editors);
      const detail = this.el(doc, 'details', undefined, 'zra-service-extra');
      detail.append(this.el(doc, 'summary', zraT('服务商设置')));
      const footer = this.el(doc, 'div', undefined, 'zra-service-footer');
      const remove = action(zraT('删除服务商'), async () => {
        if (
          [...models.values()].some((m) => m.get().connection === c.id) ||
          ['rerank', 'embedding'].some(
            (role) =>
              roleValues[role]?.connection === c.id && roleValues[role].model
          )
        ) {
          state.textContent = zraT(
            '请先移除此服务商下的聊天模型，或为文献处理选择其他服务商。'
          );
          return;
        }
        if (data.connections.some((connection) => connection.id === c.id)) {
          if (
            !this.confirmProcessing(
              zraT('删除服务商'),
              zraT('删除服务商“{0}”的连接配置？', title.textContent)
            )
          )
            return;
          await locked(async () => {
            await persist(state, undefined, c.id);
            removeConnection();
          }, state);
        } else removeConnection();
      });
      remove.classList.add('zra-text-action');
      remove.dataset.action = 'remove-connection';
      const removeConnection = () => {
        for (const picker of pickers) {
          if (!picker.fixed || picker.connection.value !== c.id) continue;
          picker.invalidate('');
          pickers.delete(picker);
        }
        connections.delete(c.id);
        card.remove();
        refreshConnections();
      };
      const saveConnection = action(zraT('保存'), () =>
        locked(async () => {
          const model = data.chat_models.find((m) => m.connection === c.id);
          const request =
            secret.clearing() || !model ? undefined : { id: model.id };
          await persist(state, undefined, undefined, request, c.id);
        }, state)
      );
      saveConnection.dataset.action = 'save-connection';
      saveConnection.classList.add('zra-primary');
      saveConnection.hidden = true;
      footer.append(detail, saveConnection);
      body.append(footer);
      const name = this.el(doc, 'input'),
        base = this.el(doc, 'input');
      name.value = providerLabel(c) || '';
      base.value = c.base_url;
      name.dataset.field = 'name';
      base.dataset.field = 'base_url';
      base.placeholder = zraT('https://服务地址/v1');
      for (const [caption, input] of [
        [zraT('连接别名（可选）'), name],
        ['API Base URL', base]
      ]) {
        const label = this.el(doc, 'label', caption);
        label.append(input);
        detail.append(label);
      }
      const protocol = optionSelect(
          'api_protocol',
          protocolOptions,
          c.api_protocol
        ),
        outputParameter = optionSelect(
          'output_token_parameter',
          outputOptions,
          c.output_token_parameter
        );
      for (const [caption, input] of [
        [zraT('聊天接口协议'), protocol],
        [zraT('Chat Completions 输出上限参数'), outputParameter]
      ]) {
        const label = this.el(doc, 'label', caption);
        label.append(input);
        detail.append(label);
      }
      detail.append(session.label, remove);
      const paintProtocol = () => {
        const responses =
          protocol.value === 'responses' ||
          (!protocol.value &&
            normalizeURL(base.value.trim()) === 'https://api.openai.com/v1');
        outputParameter.parentNode.hidden = responses;
      };
      const note = ZRASettingsUI.help(
        this,
        doc,
        zraT('服务商设置'),
        zraT(
          '支持 Chat Completions 和 Responses 兼容接口。聊天模型需支持工具调用和流式输出；Responses 自动使用 max_output_tokens。'
        )
      );
      note.hidden = preset.value !== 'custom';
      detail.firstElementChild.append(note);
      const state = this.el(doc, 'p', '', 'zra-key-state');
      state.setAttribute('role', 'status');
      row.after(state);
      serviceList.append(card);
      const sameEndpoint = () =>
        provider === saved.provider &&
        normalizeURL(base.value.trim()) === normalizeURL(saved.base_url);
      const paintKey = () => {
        key.disabled = busy || !preset.value;
        secret.setUsable(sameEndpoint());
        keyCaption.textContent = 'API Key';
        saveConnection.hidden =
          !dirty ||
          !provider ||
          !data.connections.some((row) => row.id === c.id);
        paintProtocol();
        state.textContent =
          saved.has_key &&
          !sameEndpoint() &&
          !secret.read() &&
          !secret.clearing()
            ? zraT('服务地址已变更，请填写对应的新 Key。')
            : '';
      };
      const toggleEditor = (id) => {
        const current = models.get(id)?.field;
        if (!current) return;
        const show = current.hidden;
        for (const field of editors.children)
          field.hidden = field !== current || !show;
        for (const button of chips.querySelectorAll(
          '[data-action="edit-chat-model"]'
        ))
          button.setAttribute(
            'aria-expanded',
            String(show && button.dataset.modelId === id)
          );
      };
      const paint = () => {
        const id = preset.value;
        const branded = !!id && id !== 'custom';
        brand.src =
          rootURI +
          (branded ? 'icons/providers/' + id + '.png' : 'icons/agent-64.png');
        title.textContent =
          providerLabel({ name: name.value }, id) || zraT('添加服务商');
        const chat = data.chat_models
          .filter((model) => model.connection === c.id)
          .map((model) => ({ name: model.name || model.model, id: model.id }));
        const assigned = ['rerank', 'embedding']
          .map((role) => data.roles[role])
          .filter((role) => role?.connection === c.id && role.model)
          .map((role) => ({ name: this.modelName(role.model) }));
        const installed = [...chat, ...assigned];
        const names = installed.map((model) => model.name).join(', ');
        count.textContent =
          installed.length === 1
            ? names
            : installed.length
              ? zraT('已配置 {0} 个模型', installed.length)
              : '';
        count.title = names;
        chips.replaceChildren(
          ...installed.map((model) => {
            const chip = this.el(doc, 'span', undefined, 'zra-model-chip');
            if (!model.id) chip.textContent = model.name;
            else {
              const edit = action(model.name, () => toggleEditor(model.id));
              edit.dataset.action = 'edit-chat-model';
              edit.dataset.modelId = model.id;
              edit.title = zraT('编辑模型') + ' · ' + model.name;
              edit.setAttribute(
                'aria-expanded',
                String(models.get(model.id)?.field.hidden === false)
              );
              edit.setAttribute('aria-controls', 'zra-edit-' + model.id);
              chip.append(edit);
              const close = action('×', () => removeChatModel(model.id, state));
              close.dataset.action = 'remove-chat-model';
              close.title = zraT('移除此聊天模型') + ' · ' + model.name;
              close.setAttribute('aria-label', close.title);
              chip.append(close);
            }
            return chip;
          })
        );
      };
      const changed = () => {
        dirty = true;
        revision++;
        paintKey();
        invalidateConnections(c.id);
      };
      const entry = {
        body,
        chips,
        editors,
        secret,
        paint,
        get: () => ({
          id: c.id,
          name:
            saved.name &&
            preset.value === presetFor(saved) &&
            name.value === providerLabel(saved)
              ? saved.name
              : name.value.trim() || presets[preset.value]?.name || '',
          provider,
          base_url: base.value.trim(),
          api_protocol: protocol.value || null,
          output_token_parameter: outputParameter.value || null,
          api_key: secret.read(),
          session_only: session.input.checked,
          clear_key: secret.clearing()
        }),
        revision: () => revision,
        dirty: () => dirty,
        update: (next) => {
          dirty = false;
          saved = { ...next };
          provider = next.provider;
          name.value = providerLabel(next) || '';
          base.value = next.base_url;
          protocol.value = next.api_protocol || '';
          outputParameter.value = next.output_token_parameter || '';
          preset.value = presetFor(next);
          menu.paint();
          secret.saved(next);
          note.hidden = preset.value !== 'custom';
          revision++;
          paintKey();
        }
      };
      connections.set(c.id, entry);
      preset.addEventListener('change', () => {
        const chosen = presets[preset.value] || {
          provider: '',
          name: '',
          base_url: ''
        };
        provider = chosen.provider;
        name.value = chosen.name;
        base.value = chosen.base_url;
        protocol.value = chosen.api_protocol || '';
        outputParameter.value = '';
        secret.saved(null);
        note.hidden = preset.value !== 'custom';
        if (preset.value === 'custom') detail.open = true;
        changed();
        refreshConnections();
        if (provider) {
          platform.remove();
          key.focus();
        }
      });
      for (const input of [
        name,
        base,
        key,
        session.input,
        protocol,
        outputParameter
      ])
        input.addEventListener('input', () => {
          changed();
          if (input === name) refreshConnections();
          if (input === base || input === protocol)
            for (const editor of models.values())
              if (editor.connection === c.id) editor.paint();
        });
      paintKey();
      paint();
    };
    const blankConnection = () => ({
      id: 'connection-' + Services.uuid.generateUUID().toString().slice(1, -1),
      name: '',
      provider: '',
      base_url: ''
    });
    data.connections.forEach(renderConnection);
    if (!data.connections.length) renderConnection(blankConnection());
    const addConnection = action(zraT('添加服务商'), async () => {
      renderConnection(blankConnection());
      refreshConnections();
      attachPicker?.([...connections.keys()].at(-1));
      serviceList.lastElementChild
        .querySelector('.zra-provider-trigger')
        .focus();
    });
    addConnection.dataset.action = 'add-connection';
    addConnection.prepend(this.el(doc, 'span', '+'));
    addConnection.firstChild.setAttribute('aria-hidden', 'true');
    addConnection.classList.add('zra-text-action');
    serviceHeader.append(addConnection);
    const modelSection = this.el(doc, 'div', undefined, 'zra-model-catalog');
    services.append(modelSection);
    const removeDraft = (id) => {
      const entry = models.get(id);
      if (!entry) return;
      models.delete(id);
      entry.field.remove();
    };
    const removeChatModel = (id, target) =>
      locked(async () => {
        if (models.size === 1)
          throw Error(zraT('至少保留一个聊天模型，请先添加其他模型。'));
        await persist(target, id);
        removeDraft(id);
      }, target);
    const renderChatModel = (source) => {
      const c = { ...source },
        field = this.el(doc, 'article', undefined, 'zra-selected-model');
      field.dataset.chatModelId = c.id;
      field.hidden = true;
      field.id = 'zra-edit-' + c.id;
      field.setAttribute('aria-label', zraT('编辑模型') + ' · ' + c.name);
      field.dataset.modelId = c.model;
      const modelFeedback = this.el(doc, 'p', '', 'zra-settings-result');
      modelFeedback.dataset.status = 'chat-model';
      modelFeedback.setAttribute('role', 'status');
      const detail = this.el(doc, 'div', undefined, 'zra-model-edit');
      const grid = this.el(doc, 'div', undefined, 'zra-chat-model-grid');
      const name = this.el(doc, 'input');
      name.value = c.name || c.model;
      name.dataset.field = 'name';
      const nameLabel = this.el(doc, 'label', zraT('显示名称'));
      nameLabel.className = 'zra-model-alias';
      nameLabel.append(name);
      grid.append(nameLabel);
      const contextWindow = this.el(doc, 'input'),
        maxOutput = this.el(doc, 'input');
      for (const [key, input, value, caption] of [
        ['context_window', contextWindow, c.context_window, zraT('上下文窗口')],
        ['max_output_tokens', maxOutput, c.max_output_tokens, zraT('最大输出')]
      ]) {
        input.type = 'number';
        input.min = '1';
        input.max = '100000000';
        input.step = '1';
        input.value = value || '';
        input.dataset.field = key;
        const label = this.el(doc, 'label', caption);
        label.append(input);
        grid.append(label);
      }
      let capacityDefaults = c.capacity_defaults || {};
      let capacitySource = c.capabilities_source || 'manual',
        tokenizerEncoding = c.tokenizer_encoding || '',
        capacityExplanation = c.capabilities_note || '';
      const endpointIdentity = () => {
        const conn = connections.get(c.connection)?.get() || {};
        return JSON.stringify([
          c.connection,
          c.model,
          conn.provider,
          conn.base_url
        ]);
      };
      let capacityIdentity = endpointIdentity();
      const capacityNote = this.el(doc, 'p', '', 'zra-note');
      capacityNote.dataset.capacityNote = '';
      const capacitySources = this.el(doc, 'p', '', 'zra-note');
      capacitySources.dataset.capacitySources = '';
      const restoreCapacity = action(zraT('恢复自动'), async () => {
        const defaults = capacityDefaults.values || {};
        if (!defaults.context_window || !defaults.max_output_tokens) return;
        contextWindow.value = '';
        maxOutput.value = '';
        capacitySource = 'verified_documentation';
        capacityExplanation = '';
        paint();
        feedback.textContent = zraT('已恢复官网自动容量，保存设置后生效。');
      });
      restoreCapacity.dataset.action = 'restore-auto-capacity';
      const missingCapacity = () => {
        const d = capacityDefaults.values || {};
        return [
          [contextWindow, d.context_window, zraT('上下文窗口')],
          [maxOutput, d.max_output_tokens, zraT('最大输出')]
        ]
          .filter(([input, value]) => !Number(input.value) && !value)
          .map(([, , name]) => name);
      };
      contextWindow.parentNode.insertBefore(
        ZRASettingsUI.help(
          this,
          doc,
          zraT('模型容量'),
          capacityNote,
          capacitySources
        ),
        contextWindow
      );
      detail.append(grid);
      field.append(detail, modelFeedback);
      connections.get(c.connection).editors.append(field);
      const reasoningIdentity = () => {
        const conn = connections.get(c.connection)?.get() || {},
          base = (conn.base_url || '').replace(/\/+$/, '');
        let chosen = c.api_protocol || conn.api_protocol;
        if (!chosen || chosen === 'auto')
          chosen =
            conn.provider === 'openai_compatible' &&
            base === 'https://api.openai.com/v1'
              ? 'responses'
              : 'chat_completions';
        return {
          provider: conn.provider,
          base_url: base,
          model: c.model,
          api_protocol: chosen
        };
      };
      const cache = this.cacheEditor(doc, grid, c, reasoningIdentity);
      const paint = () => {
        const nextIdentity = endpointIdentity();
        if (nextIdentity !== capacityIdentity) {
          contextWindow.value = '';
          maxOutput.value = '';
          tokenizerEncoding = '';
          capacityExplanation = '';
          capacitySource = 'manual';
          capacityDefaults = {};
          capacityIdentity = nextIdentity;
        }
        const defaults = capacityDefaults.values || {},
          effectiveContext =
            Number(contextWindow.value) || defaults.context_window,
          effectiveOutput =
            Number(maxOutput.value) || defaults.max_output_tokens;
        for (const [input, key] of [
          [contextWindow, 'context_window'],
          [maxOutput, 'max_output_tokens']
        ])
          input.placeholder = defaults[key]
            ? Number(defaults[key]).toLocaleString()
            : '';
        const overridden = !!(contextWindow.value || maxOutput.value);
        restoreCapacity.hidden =
          !overridden ||
          !defaults.context_window ||
          !defaults.max_output_tokens;
        restoreCapacity.disabled =
          busy ||
          !defaults.context_window ||
          !defaults.max_output_tokens ||
          !overridden;
        restoreCapacity.title =
          !defaults.context_window || !defaults.max_output_tokens
            ? zraT('暂无完整官方容量，保留现有数值')
            : overridden
              ? zraT('清除这两项覆盖值，保存后采用官网容量')
              : zraT('当前已使用官网自动容量');
        capacitySources.replaceChildren();
        if (capacityDefaults.verified_on)
          capacitySources.append(
            this.el(
              doc,
              'span',
              zraT('官网资料核对：') + capacityDefaults.verified_on + ' '
            )
          );
        for (const [index, url] of (
          capacityDefaults.source_urls || []
        ).entries())
          if (/^https:\/\//.test(url)) {
            const link = this.el(doc, 'a', zraT('官方来源') + (index + 1));
            link.href = url;
            link.addEventListener('click', (event) => {
              event.preventDefault();
              Zotero.launchURL(url);
            });
            capacitySources.append(link, this.el(doc, 'span', ' '));
          }
        capacitySources.hidden = !capacitySources.childNodes.length;
        if (contextWindow.value && maxOutput.value)
          capacityNote.textContent =
            capacityExplanation ||
            zraT('沿用已配置容量；每次请求预留 20,000 Token 输出。');
        else if (effectiveContext && effectiveOutput)
          capacityNote.textContent =
            zraT('自动匹配：上下文 ') +
            Number(effectiveContext).toLocaleString() +
            zraT(' Token；最大输出 ') +
            Number(effectiveOutput).toLocaleString() +
            zraT(' Token。手动填写可覆盖；资料核对 ') +
            (capacityDefaults.verified_on || '') +
            '。' +
            (capacityDefaults.note || '');
        else
          capacityNote.textContent =
            zraT('待补充：') +
            missingCapacity().join('、') +
            zraT('。使用此模型前请补齐未收录的容量。') +
            (capacityDefaults.note || '');
      };
      const entry = {
        field,
        connection: c.connection,
        missingCapacity,
        paintCapacity: paint,
        paint: () => {
          paint();
          cache.paint();
        },
        get: () => ({
          id: c.id,
          name: name.value.trim() || c.model,
          connection: c.connection,
          model: c.model,
          ...cache.get(),
          context_window: contextWindow.value
            ? Number(contextWindow.value)
            : null,
          max_output_tokens: maxOutput.value ? Number(maxOutput.value) : null,
          capabilities_for: {
            connection: c.connection,
            model: c.model,
            provider: connections.get(c.connection)?.get().provider,
            base_url: connections.get(c.connection)?.get().base_url
          },
          capabilities_source: capacitySource,
          capabilities_note: capacityExplanation || null,
          tokenizer_encoding: tokenizerEncoding || null
        }),
        update: (next) => {
          name.value = next.name;
          Object.assign(c, next);
          cache.update(next);
          capacityIdentity = endpointIdentity();
          capacityDefaults = next.capacity_defaults || {};
          contextWindow.value = next.context_window || '';
          maxOutput.value = next.max_output_tokens || '';
          capacitySource = next.capabilities_source || 'manual';
          capacityExplanation = next.capabilities_note || '';
          tokenizerEncoding = next.tokenizer_encoding || '';
          paint();
        }
      };
      models.set(c.id, entry);
      for (const input of [contextWindow, maxOutput])
        input.addEventListener('input', () => {
          capacitySource = 'manual';
          capacityExplanation = '';
          paint();
        });
      paint();
      const saveModel = action(zraT('保存'), () =>
        locked(
          () =>
            persist(
              modelFeedback,
              undefined,
              undefined,
              undefined,
              c.connection
            ),
          modelFeedback
        )
      );
      saveModel.dataset.action = 'save-chat-model';
      saveModel.classList.add('zra-primary');
      const modelActions = this.el(doc, 'div', undefined, 'zra-model-actions');
      modelActions.append(restoreCapacity, saveModel);
      detail.append(modelActions);
    };
    data.chat_models.forEach(renderChatModel);
    const addChatModel = (connection, [choice], target, picker) =>
      locked(
        async () => {
          const existing = [...models.values()].find((row) => {
            const current = row.get();
            return (
              current.connection === connection && current.model === choice.id
            );
          });
          const id =
            existing?.get().id ||
            'model-' + Services.uuid.generateUUID().toString().slice(1, -1);
          const name = existing?.get().name || choice.name || choice.id;
          if (!existing)
            renderChatModel({
              id,
              name,
              connection,
              model: choice.id,
              context_window: choice.context_window,
              max_output_tokens: choice.max_output_tokens,
              capabilities_source: choice.capabilities_source,
              capacity_defaults: choice.capacity_defaults
            });
          report(zraT('正在测试') + ' ' + name + '…', 'pending', target);
          try {
            await persist(target, undefined, undefined, { id, picker });
          } catch (e) {
            if (!existing && !data.chat_models.some((m) => m.id === id))
              removeDraft(id);
            throw e;
          }
          if (target.dataset.kind !== 'warning')
            report(zraT('已测试并保存：{0}', name), 'success', target);
          return true;
        },
        target,
        picker
      );
    const makePicker = (
      parent,
      role,
      kind,
      onChoose,
      selected,
      fixedConnection
    ) => {
      const box = this.el(doc, 'section', undefined, 'zra-model-browser');
      box.dataset.pickerFor = role;
      parent.append(box);
      const connection = this.el(doc, 'select');
      connection.dataset.field = 'connection';
      connection.setAttribute('aria-label', zraT('选择模型服务'));
      for (const id of connections.keys())
        connection.append(
          Object.assign(this.el(doc, 'option', connectionName(id)), {
            value: id
          })
        );
      connection.value =
        fixedConnection || selected()?.connection || roleValues.main.connection;
      if (!fixedConnection) connectionSelects.add(connection);
      const fetchLabel = zraT('模型获取');
      const status = this.el(doc, 'p', '', 'zra-model-browser-status');
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const search = this.el(doc, 'input');
      search.type = 'search';
      search.placeholder = '';
      search.dataset.field = 'model-search';
      search.setAttribute('aria-label', zraT('搜索服务商模型'));
      const list = this.el(doc, 'div', undefined, 'zra-discovered-models');
      list.setAttribute('aria-label', zraT('服务商模型列表'));
      let sequence = 0,
        available = [],
        discoveryNotice = '',
        loaded = false,
        loading = false,
        timer = null,
        composing = false;
      const clearSearchTimer = () => {
        if (timer !== null) {
          win.clearTimeout(timer);
          timer = null;
        }
      };
      const invalidate = (message) => {
        clearSearchTimer();
        sequence++;
        available = [];
        loaded = false;
        loading = false;
        discoveryNotice = '';
        list.replaceChildren();
        status.textContent = message || '';
        fetch.disabled = busy;
        fetch.textContent = fetchLabel;
      };
      const normalize = (value) =>
        value.toLocaleLowerCase().replace(/[\s_./:-]+/g, '');
      const paintList = () => {
        const query = search.value.trim(),
          terms = query
            .toLocaleLowerCase()
            .split(/[\s/_:-]+/)
            .map(normalize)
            .filter(Boolean);
        let visible = 0;
        for (const label of list.children) {
          label.hidden = !terms.every((term) =>
            label.dataset.search.includes(term)
          );
          if (!label.hidden) visible++;
        }
        if (loaded)
          status.textContent =
            (available.length
              ? query
                ? zraT('匹配 ') +
                  visible +
                  ' / ' +
                  available.length +
                  zraT(' 个模型')
                : zraT('共 ') + available.length + zraT(' 个模型')
              : zraT('没有取得此用途的模型')) +
            (query && !visible ? zraT('；没有匹配项。') : '') +
            (discoveryNotice ? ' · ' + discoveryNotice : '');
      };
      const loadModels = async () => {
        clearSearchTimer();
        if (loading || busy || box.hidden || !box.isConnected) return;
        const entry = connections.get(connection.value);
        if (!entry || !entry.get().provider) {
          status.textContent = zraT('请先在模型服务中选择平台并填写 Key。');
          return;
        }
        const serial = ++sequence,
          cid = connection.value,
          revision = entry.revision();
        loading = true;
        loaded = false;
        fetch.disabled = true;
        fetch.textContent = zraT('获取中…');
        status.textContent = zraT('正在检索当前平台的模型…');
        available = [];
        discoveryNotice = '';
        list.replaceChildren();
        try {
          const result = await this.api(this.path('/settings/models'), 'POST', {
            connection: entry.get(),
            kind
          });
          if (
            serial !== sequence ||
            !box.isConnected ||
            box.hidden ||
            connection.value !== cid ||
            entry.revision() !== revision
          )
            return;
          available = result.models || [];
          loaded = true;
          discoveryNotice = [
            zraT(result.notice),
            result.truncated ? zraT('列表已截断') : ''
          ]
            .filter(Boolean)
            .join(' · ');
          for (const model of available) {
            const row = this.el(doc, 'div', undefined, 'zra-discovered-model');
            const text = this.el(doc, 'span');
            text.append(this.el(doc, 'strong', model.name || model.id));
            if (model.name && model.name !== model.id)
              text.append(this.el(doc, 'small', model.id));
            row.dataset.search = normalize((model.name || '') + ' ' + model.id);
            row.title = model.id;
            const add = action(zraT('添加'), async () => {
              if (
                busy ||
                serial !== sequence ||
                connection.value !== cid ||
                !row.isConnected ||
                add.disabled
              )
                return;
              await onChoose(cid, [model], status, picker);
            });
            add.dataset.action = 'add-discovered-model';
            add.dataset.modelId = model.id;
            row.append(text, add);
            list.append(row);
          }
          paintList();
          paintAdded();
        } catch (e) {
          if (serial === sequence)
            status.textContent = zraT('获取失败：') + zraT(e.message);
        } finally {
          if (serial === sequence) {
            loading = false;
            fetch.disabled = busy;
            fetch.textContent = fetchLabel;
          }
        }
      };
      const paintAdded = () => {
        const cid = connection.value;
        const installed = new Set(
          (fixedConnection ? data.chat_models : [selected()])
            .filter((m) => m?.connection === cid)
            .map((m) => m.model)
        );
        const dirty = connections.get(cid)?.dirty();
        for (const button of list.querySelectorAll(
          '[data-action="add-discovered-model"]'
        )) {
          const added = installed.has(button.dataset.modelId);
          button.disabled = busy || (added && !dirty);
          button.textContent =
            !added || (!fixedConnection && dirty)
              ? zraT('添加')
              : dirty
                ? zraT('保存')
                : zraT('已添加');
          button.setAttribute(
            'aria-label',
            button.textContent + ' ' + button.dataset.modelId
          );
          button.classList.toggle('zra-primary', !button.disabled);
        }
      };
      const fetch = action(fetchLabel, loadModels);
      fetch.dataset.action = 'fetch-models';
      const query = this.el(doc, 'div', undefined, 'zra-model-query');
      if (!fixedConnection) query.append(connection);
      query.append(fetch, search);
      box.append(query, list, status);
      const searchChanged = () => {
        clearSearchTimer();
        paintList();
        if (
          composing ||
          loaded ||
          loading ||
          busy ||
          box.hidden ||
          !box.isConnected
        )
          return;
        if (!search.value.trim()) {
          status.textContent = '';
          return;
        }
        status.textContent = zraT('准备检索当前平台的模型…');
        timer = win.setTimeout(() => {
          timer = null;
          void loadModels();
        }, 450);
      };
      connection.addEventListener('change', () => {
        invalidate('');
        searchChanged();
      });
      search.addEventListener('input', (event) => {
        if (event.isComposing) return;
        searchChanged();
      });
      search.addEventListener('compositionstart', () => {
        composing = true;
        clearSearchTimer();
      });
      search.addEventListener('compositionend', () => {
        composing = false;
        searchChanged();
      });
      search.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !composing && !event.isComposing) {
          event.preventDefault();
          clearSearchTimer();
          if (!loaded) void loadModels();
          else paintList();
        }
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          invalidate('');
        }
      });
      const picker = {
        connection,
        fixed: !!fixedConnection,
        paintAdded,
        invalidate,
        box
      };
      pickers.add(picker);
      return picker;
    };
    attachPicker = (id) => {
      const entry = connections.get(id);
      const picker = makePicker(
        entry.body,
        'chat',
        'chat',
        addChatModel,
        () => models.get(defaultId)?.get(),
        id
      );
      entry.chips.before(picker.box);
    };
    for (const id of connections.keys()) attachPicker(id);
    const advanced = this.el(
      doc,
      'section',
      undefined,
      'zra-processing-settings'
    );
    const vectorHeader = {};
    const processingList = this.el(
      doc,
      'div',
      undefined,
      'zra-processing-list'
    );
    advanced.append(processingList);
    for (const [role, label, kind] of [
      ['embedding', zraT('文献向量化'), 'embedding'],
      ['rerank', zraT('文献召回精排'), 'rerank']
    ]) {
      const field = this.el(doc, 'fieldset');
      field.dataset.role = role;
      field.setAttribute('aria-label', label);
      const hints =
        role === 'rerank'
          ? [
              zraT(
                '按问题与候选段落的相关性重新排序，让更相关的原文排在前面。'
              ),
              zraT('未配置时使用基础排序；选择的服务需提供精排接口。'),
              zraT(
                '选好服务商，点击“模型获取”，再点模型旁的“添加”。测试通过后自动保存。'
              )
            ]
          : [
              zraT('将文献段落转换为向量，便于检索用词不同但含义相近的内容。'),
              zraT(
                '未配置时使用关键词检索和正文阅读；已有向量索引时需保持模型一致。'
              ),
              zraT(
                '选好服务商，点击“模型获取”，再点模型旁的“添加”。测试通过后自动保存。'
              )
            ];
      const header = ZRASettingsUI.processingHeader(
        this,
        doc,
        label,
        ...hints,
        zraT('用右侧开关控制启停。')
      );
      field.append(header);
      const summary = this.el(
        doc,
        'span',
        undefined,
        'zra-model-chip zra-role-model'
      );
      const chips = this.el(doc, 'div', undefined, 'zra-model-chips');
      const modelLabel = this.el(doc, 'span');
      const remove = action('×', () =>
        locked(
          async () => {
            const current = roleValues[role];
            if (!current.model) return;
            // Do not send the rest of the form, including pending key edits.
            const cleared = await this.api(
              this.path('/settings/roles/' + role + '/remove'),
              'POST',
              { connection: current.connection, model: current.model }
            );
            roleValues[role] = { ...cleared };
            data.roles[role] = cleared;
            this.settings.roles[role] = cleared;
            if (role === 'embedding') vectorHeader.removed();
            else {
              data.rerank_enabled = false;
              this.settings.rerank_enabled = false;
            }
            result.textContent = '';
            refreshConnections();
          },
          result,
          picker
        )
      );
      remove.dataset.action = 'remove-role-model';
      summary.append(modelLabel, remove);
      const result = this.el(doc, 'p', '', 'zra-settings-result');
      result.dataset.status = role;
      result.setAttribute('role', 'status');
      const rerankSwitch =
        role === 'rerank'
          ? ZRASettingsUI.switchButton(this, doc, action, label, () =>
              locked(async () => {
                const next = await this.api(
                  this.path('/settings/rerank'),
                  'PUT',
                  {
                    enabled:
                      rerankSwitch.getAttribute('aria-checked') !== 'true'
                  }
                );
                this.settings.rerank_enabled = next.enabled;
                result.textContent = '';
                paint();
              }, result)
            )
          : null;
      if (rerankSwitch) {
        rerankSwitch.dataset.action = 'toggle-rerank';
        header.append(rerankSwitch);
      } else vectorHeader.head = header;
      const paint = () => {
        const r = roleValues[role];
        modelLabel.textContent = r.model
          ? this.modelName(r.model) + ' · ' + connectionName(r.connection)
          : '';
        summary.title = r.model || '';
        remove.title = zraT('移除此模型') + ' · ' + label + ' · ' + r.model;
        remove.setAttribute('aria-label', remove.title);
        if (r.model) chips.append(summary);
        else summary.remove();
        if (rerankSwitch)
          rerankSwitch.setAttribute(
            'aria-checked',
            String(!!r.model && this.settings.rerank_enabled !== false)
          );
      };
      const onChoose = (connection, [choice], _status, picker) =>
        locked(
          async () => {
            const name = choice.name || choice.id;
            report(zraT('正在测试') + ' ' + name + '…', 'pending', result);
            // Use the candidate only for this request. On failure the prior
            // role and its switch remain intact, and the list stays open.
            await persist(
              result,
              undefined,
              undefined,
              {
                role,
                candidate: { connection, model: choice.id }
              },
              connection
            );
            report(zraT('已测试并保存：{0}', name), 'success', result);
          },
          result,
          picker
        );
      const picker = makePicker(
        field,
        role,
        kind,
        onChoose,
        () => roleValues[role]
      );
      picker.box.id = 'zra-picker-' + role;
      field.append(chips, result);
      processingList.append(field);
      roleViews.set(role, { paint });
      paint();
    }
    const saveRow = this.el(doc, 'div', undefined, 'zra-actions'),
      saveFeedback = this.el(doc, 'span', '', 'zra-settings-result');
    saveFeedback.dataset.status = 'save';
    saveFeedback.setAttribute('role', 'status');
    modelSection.append(feedback, saveRow);
    const report = (text, kind, target = saveFeedback) => {
      target.textContent = zraT(text);
      target.dataset.kind = kind;
    };
    const persist = async (
      target = saveFeedback,
      excludedId,
      excludedConnection,
      addition,
      saveConnectionId
    ) => {
      // Edits to a different provider (especially an erased key) stay local
      // until the user presses Save on that provider.
      const selectedConnection =
        saveConnectionId || models.get(addition?.id)?.connection;
      const pending = new Set(
        [...connections]
          .filter(
            ([id, entry]) =>
              entry.dirty() &&
              id !== selectedConnection &&
              id !== excludedConnection
          )
          .map(([id]) => id)
      );
      const persisted = new Map(data.connections.map((c) => [c.id, c]));
      const selectedModels = [...models.entries()]
        .filter(([id]) => id !== excludedId)
        .map(([id, entry]) =>
          pending.has(entry.connection)
            ? data.chat_models.find((m) => m.id === id) || entry.get()
            : entry.get()
        );
      // The backend still needs a fallback for new chats and older callers.
      const main =
        selectedModels.find((m) => m.id === defaultId) || selectedModels[0];
      if (!main) throw Error(zraT('请先添加一个聊天模型。'));
      if (
        selectedModels.some(
          (m) => !connections.get(m.connection)?.get().provider
        )
      )
        throw Error(zraT('请先为聊天模型对应的服务选择平台。'));
      const payload = {
        connections: [...connections]
          .map(([id, e]) => (pending.has(id) ? persisted.get(id) : e.get()))
          .filter((c) => c?.provider && c.id !== excludedConnection),
        chat_models: selectedModels,
        ...(addition?.id && { test_chat_model: addition.id }),
        ...(addition?.role && { test_role: addition.role }),
        roles: {
          ...roleValues,
          ...(addition?.role && { [addition.role]: addition.candidate }),
          main: { connection: main.connection, model: main.model }
        }
      };
      let saved;
      try {
        saved = await this.api(this.path('/settings'), 'PUT', payload);
      } catch (error) {
        connections.get(selectedConnection)?.secret.onError(error);
        throw error;
      }
      data = saved;
      this.settings = saved;
      for (const c of saved.connections) {
        if (!pending.has(c.id)) connections.get(c.id)?.update(c);
      }
      for (const c of saved.chat_models) {
        if (pending.has(c.connection)) continue;
        if (models.has(c.id)) models.get(c.id).update(c);
        else renderChatModel(c);
      }
      defaultId =
        saved.default_model_choice ||
        saved.chat_models.find(
          (c) =>
            c.connection === saved.roles.main.connection &&
            c.model === saved.roles.main.model
        )?.id;
      Object.assign(
        roleValues,
        Object.fromEntries(
          Object.entries(saved.roles).map(([k, v]) => [k, { ...v }])
        )
      );
      refreshConnections();
      if (this.conversation)
        this.restoreChatModel(this.conversation, this.messages);
      const incomplete = selectedModels
        .map((m) => models.get(m.id))
        .filter((e) => e.missingCapacity().length)
        .map(
          (e) => e.get().name + '（' + e.missingCapacity().join('、') + '）'
        );
      this.render();
      if (incomplete.length)
        report(
          zraT('使用前请补充：') + incomplete.join('；'),
          'warning',
          target
        );
      else {
        target.textContent = '';
        delete target.dataset.kind;
      }
    };
    const locked = async (fn, target = saveFeedback, retainedPicker) => {
      if (busy) return;
      // A pending discovery must not repaint or enable new controls while a
      // settings save is committing a different connection configuration.
      for (const picker of pickers) {
        // Keep the fetched results and search position during a row add.
        if (picker === retainedPicker) continue;
        picker.invalidate('');
      }
      busy = true;
      const controls = [services, advanced]
        .flatMap((p) => [...p.querySelectorAll('input,select,button')])
        .map((c) => [c, c.disabled]);
      controls.forEach(([c]) => {
        c.disabled = true;
      });
      try {
        return await fn();
      } catch (e) {
        report(e.message, 'error', target);
      } finally {
        busy = false;
        controls.forEach(([c, disabled]) => {
          c.disabled = disabled;
        });
        for (const entry of models.values()) entry.paintCapacity();
        retainedPicker?.paintAdded();
      }
    };
    saveRow.append(saveFeedback);
    this.settings ??= data;
    // All credential fields in this preferences window use the same fresh snapshot.
    for (const key of [
      'mineru',
      'openalex',
      'tinyfish',
      'credential_store_available',
      'credential_store_error'
    ]) {
      if (Object.hasOwn(data, key)) this.settings[key] = data[key];
    }
    if (data.external_clients) {
      this.settings.external_clients = data.external_clients;
      ZRAClientSettings.render(this, win, modelServices, rootURI);
    }
    return { processing: advanced, processingList, vectorHeader };
  },
  selectScopeCheck(choices, selected) {
    for (const { entry, check } of choices) {
      if (entry === selected || entry.library_id !== selected.library_id)
        continue;
      if (!selected.collection_key || !entry.collection_key)
        check.checked = false;
    }
  },
  confirmProcessing(title, message) {
    return Services.prompt.confirm(null, zraT(title), zraT(message));
  },
  async renderProcessingSettings(doc, form, action) {
    let info = await this.api(this.path('/index')),
      q = info.queues,
      busy = false;
    const vector = ZRASettingsUI.switchButton(
      this,
      doc,
      action,
      zraT('文献向量化'),
      () =>
        locked(async () => {
          if (q.vector_paused) {
            if (!this.settings.roles.embedding?.model)
              throw Error(zraT('请先配置文献向量模型。'));
            if (
              !(await this.api(this.path('/authorization'))) &&
              !this.confirmProcessing(
                zraT('授权文献向量化'),
                zraT(
                  '授权全部收藏夹的文献读取，并将已提取正文发送给配置的向量服务？OCR 保持当前开关状态。'
                )
              )
            )
              return;
            await this.ensureLibrarySync(true);
            await this.sync(true);
          }
          await this.api(this.path('/index/control'), 'POST', {
            stage: 'vector',
            paused: !q.vector_paused
          });
        })
    );
    vector.dataset.action = 'toggle-vector';
    form.vectorHeader.head.append(vector);
    form.vectorHeader.removed = () => {
      q.vector_paused = true;
      vector.setAttribute('aria-checked', 'false');
    };
    const ocr = this.el(doc, 'fieldset', undefined, 'zra-ocr-settings');
    const ocrTitle = zraT('文献 OCR');
    ocr.dataset.role = 'ocr';
    ocr.setAttribute('aria-label', ocrTitle);
    const header = ZRASettingsUI.processingHeader(
      this,
      doc,
      ocrTitle,
      zraT(
        'OCR 将扫描页转换为可检索的文字。本地 RapidOCR 在本机识别。使用云端 MinerU 时，先填写并保存 API Key，再打开开关。'
      ),
      zraT(
        '启动后仅将需要识别或解析表格的页面上传至 MinerU。保存密钥和切换选项不会启动 OCR。'
      ),
      zraT('暂停 OCR 后，仍会提取 PDF 已有的文字层。')
    );
    ocr.append(header);
    form.processingList.prepend(ocr);
    const modes = this.el(doc, 'div', undefined, 'zra-ocr-modes zra-segments');
    modes.setAttribute('role', 'radiogroup');
    modes.setAttribute('aria-label', zraT('OCR 模式'));
    const modeNames = {
      local: zraT('本地 RapidOCR'),
      cloud: zraT('云端 MinerU')
    };
    let selected = q.ocr_mode || 'local';
    for (const [mode, label] of Object.entries(modeNames)) {
      const radio = this.el(doc, 'input');
      radio.type = 'radio';
      radio.name = 'zra-ocr-mode';
      radio.value = mode;
      radio.checked = selected === mode;
      radio.dataset.ocrMode = mode;
      const wrap = this.el(doc, 'label');
      wrap.append(radio, this.el(doc, 'span', label));
      modes.append(wrap);
      radio.addEventListener('change', () => {
        if (radio.checked) {
          selected = mode;
          key.type = 'password';
          paint();
        }
      });
    }
    header.append(modes);
    const cloud = this.el(doc, 'div', undefined, 'zra-mineru-settings');
    ocr.append(cloud);
    const secret = ZRASettingsUI.secretField(this, doc, 'zra-mineru-key', zraT);
    const key = secret.input;
    key.dataset.field = 'mineru-key';
    const keyLabel = this.el(doc, 'label', 'MinerU API Key');
    keyLabel.htmlFor = key.id;
    const keyTitle = this.el(doc, 'div', undefined, 'zra-card-heading');
    keyTitle.append(keyLabel);
    const getKey = action(zraT('获取 API Key'), async () =>
      Zotero.launchURL('https://mineru.net/apiManage')
    );
    getKey.classList.add('zra-text-action');
    getKey.append(this.el(doc, 'span', '↗'));
    getKey.lastElementChild.setAttribute('aria-hidden', 'true');
    const keyHeader = this.el(doc, 'div', undefined, 'zra-section-header');
    keyHeader.append(keyTitle, getKey);
    const { session } = secret;
    secret.saved(this.settings.mineru);
    const saveKey = async () => {
      const clear = secret.clearing();
      if (
        clear &&
        !this.confirmProcessing(
          zraT('清除已保存的 MinerU Key'),
          zraT('清除密钥后，正在运行的云端 OCR 将暂停。')
        )
      )
        return;
      if (!clear && !secret.read()) return;
      try {
        this.settings.mineru = await this.api(
          this.path('/settings/mineru'),
          'PUT',
          {
            api_key: secret.read(),
            session_only: session.input.checked,
            clear
          }
        );
        secret.saved(this.settings.mineru);
      } catch (error) {
        secret.onError(error);
        throw error;
      }
    };
    const save = action(zraT('保存'), () => locked(saveKey));
    save.dataset.action = 'save-mineru';
    save.classList.add('zra-primary');
    const footer = this.el(doc, 'div', undefined, 'zra-key-actions');
    footer.append(session.label, save);
    cloud.append(keyHeader, secret.field, footer);
    const status = this.el(doc, 'p', '', 'zra-settings-result');
    status.dataset.status = 'ocr';
    status.setAttribute('role', 'status');
    const toggle = ZRASettingsUI.switchButton(this, doc, action, ocrTitle, () =>
      locked(async () => {
        const paused = q.ocr_paused !== false || q.ocr_mode !== selected;
        if (paused) {
          if (selected === 'cloud') {
            if (secret.clearing()) throw Error(zraT('请先保存 MinerU API Key'));
            if (secret.read()) await saveKey();
            if (!this.settings.mineru?.has_key)
              throw Error(zraT('请先保存 MinerU API Key'));
          }
          if (!q.ocr_authorized?.[selected]) {
            const message =
              selected === 'cloud'
                ? zraT(
                    '授权全部收藏夹的文献处理，并将需要 OCR 或表格解析的页面上传至 MinerU？可随时暂停；已经提交的云端任务可能继续运行。'
                  )
                : zraT(
                    '授权全部收藏夹的文献读取，并在本机启动 RapidOCR 和表格解析？可随时暂停，已完成正文和索引会保留。'
                  );
            if (!this.confirmProcessing(zraT('授权文献 OCR'), message)) return;
          }
          await this.ensureLibrarySync(true);
        }
        await this.api(this.path('/index/ocr-control'), 'POST', {
          mode: selected,
          paused: !paused,
          consent: paused
        });
        if (paused) {
          await this.api(this.path('/sources/retry'), 'POST', { stage: 'ocr' });
          await this.sync(true);
        }
      })
    );
    toggle.dataset.action = 'toggle-ocr';
    header.append(toggle);
    ocr.append(status);
    const refresh = action(zraT('刷新处理状态'), async () =>
      locked(async () => {})
    );
    refresh.dataset.action = 'refresh-processing';
    const retry = action(zraT('重试失败阶段'), async () =>
      locked(async () => {
        await this.api(this.path('/sources/retry'), 'POST', {});
      })
    );
    const actions = this.el(doc, 'div', undefined, 'zra-actions');
    actions.append(refresh, retry);
    form.processing.append(actions);
    const paint = () => {
      vector.setAttribute('aria-checked', String(!q.vector_paused));
      cloud.hidden = selected !== 'cloud';
      const active = q.ocr_paused === false && q.ocr_mode === selected;
      toggle.setAttribute('aria-checked', String(active));
      status.textContent = q.ocr_reason ? zraT(q.ocr_reason) : '';
    };
    const locked = async (fn) => {
      if (busy) return;
      busy = true;
      const buttons = [
        vector,
        ...ocr.querySelectorAll('button,input'),
        ...form.processingList.querySelectorAll(
          '[data-action=remove-role-model]'
        ),
        refresh,
        retry
      ];
      buttons.forEach((c) => {
        c.disabled = true;
      });
      try {
        await fn();
      } finally {
        try {
          info = await this.api(this.path('/index'));
          q = info.queues;
          this.adoptIndex(info);
          paint();
        } finally {
          busy = false;
          buttons.forEach((c) => {
            c.disabled = false;
          });
        }
      }
    };
    paint();
  },
  async renderSettings(win, root) {
    if (!root) return;
    root.className = 'zra-settings';
    root.replaceChildren();
    const doc = win.document;
    root.setAttribute('lang', this.uiLocale());
    const ready = !!(this.base && this.settings && !this.lifecycleLost);
    const header = this.el(doc, 'header', undefined, 'zra-settings-header');
    const brand = this.el(doc, 'div', undefined, 'zra-settings-brand');
    const logo = this.el(doc, 'img');
    logo.src = rootURI + 'icons/agent-128.png';
    logo.alt = '';
    logo.width = logo.height = 36;
    brand.append(logo, this.el(doc, 'h1', 'Agent for Research'));
    const connectionRow = this.el(
      doc,
      'div',
      undefined,
      'zra-runtime-connection'
    );
    const connectionStatus = this.el(
      doc,
      'p',
      ready
        ? zraT('本地组件已连接')
        : zraT(this.runtimeNotice) ||
            (this.lifecycleLost
              ? zraT('本地组件连接失败。')
              : zraT('运行组件会自动准备。连接后可配置模型。'))
    );
    connectionStatus.dataset.status = 'runtime';
    connectionStatus.setAttribute('role', 'status');
    this.runtimeFeedback = connectionStatus;
    const reconnect = this.button(doc, '↻', async () => {
      if (reconnect.disabled) return;
      reconnect.disabled = true;
      try {
        this.setPref('launchConsent', true);
        this.reconnectBlocked = false;
        if (connectionRow.dataset.connected === 'true') {
          try {
            await this.probeBackend();
            return;
          } catch {
            // A once-healthy connection can disappear while settings are open.
          }
        }
        await this.connect(true);
        if (
          root.contains(connectionStatus) &&
          !root.querySelector('#zra-tab-models')
        )
          await this.renderSettings(win, root);
      } catch (e) {
        connectionStatus.textContent = zraT(e.message);
        connectionRow.dataset.connected = 'false';
      } finally {
        reconnect.disabled = false;
      }
    });
    reconnect.dataset.action = 'retry-runtime';
    reconnect.title = zraT('重试连接');
    reconnect.setAttribute('aria-label', reconnect.title);
    connectionRow.dataset.connected = String(ready);
    connectionRow.append(connectionStatus, reconnect);
    header.append(brand, connectionRow);
    root.append(header);
    const feedback = this.el(doc, 'p', '', 'zra-settings-result');
    feedback.setAttribute('role', 'status');
    if (this.requestedSettingsTab && this.base && this.settings) {
      root.dataset.settingsTab = this.requestedSettingsTab;
      this.requestedSettingsTab = null;
    }
    const panels = ZRASettingsUI.tabs(this, doc, root, [
      ['interface', zraT('界面设置')],
      ...(ready
        ? [
            ['models', zraT('模型服务')],
            ['online', zraT('联网检索')],
            ['processing', zraT('文献处理')],
            ...(this.settings.review_skill
              ? [['skills', zraT('扩展技能')]]
              : [])
          ]
        : [])
    ]);
    ZRASettingsUI.apply(this, root);
    const language = this.el(
      doc,
      'div',
      undefined,
      'zra-language-options zra-segments'
    );
    language.id = 'zra-ui-language';
    language.setAttribute('role', 'radiogroup');
    language.setAttribute('aria-label', zraT('界面语言'));
    const preference = this.getPref('uiLanguage', 'auto'),
      languageValue = ['auto', 'zh-CN', 'en-US'].includes(preference)
        ? preference
        : 'auto';
    const languageHint = this.el(
      doc,
      'p',
      zraT(
        '重启 Zotero 后应用界面语言。不会改变回答语言、聊天内容或模型设置。'
      ),
      'zra-note'
    );
    languageHint.hidden = true;
    languageHint.setAttribute('role', 'status');
    for (const [value, label] of [
      ['auto', zraT('跟随 Zotero')],
      ['zh-CN', '简体中文'],
      ['en-US', 'English']
    ]) {
      const option = this.el(doc, 'input');
      option.type = 'radio';
      option.name = 'zra-ui-language';
      option.value = value;
      option.checked = value === languageValue;
      option.dataset.field = 'ui-language';
      const choice = this.el(doc, 'label', undefined, 'zra-language-choice');
      choice.append(option, this.el(doc, 'span', label));
      language.append(choice);
      option.addEventListener('change', async () => {
        if (!option.checked) return;
        this.setPref('uiLanguage', value);
        languageHint.hidden = false;
        await this.publishUILanguage().catch((e) => Zotero.logError(e));
      });
    }
    const updateAppearance = () => {
      ZRASettingsUI.apply(this, root);
      for (const view of this.views.values()) view.applyAppearance();
    };
    ZRASettingsUI.appearance(
      this,
      doc,
      panels.interface,
      language,
      zraT,
      updateAppearance
    );
    panels.interface.append(languageHint);
    const action = (label, fn) => {
      let error;
      const button = this.button(doc, label, async () => {
        try {
          error?.remove();
          await fn();
        } catch (e) {
          error = this.el(doc, 'p', zraT(e.message), 'zra-settings-result');
          error.dataset.kind = 'error';
          error.setAttribute('role', 'alert');
          button.after(error);
        }
      });
      return button;
    };
    if (!this.base || !this.settings || this.lifecycleLost) {
      this.pendingSettings = { win, root, status: connectionStatus };
      this.autoConnect();
      return;
    }
    if (this.settings.credential_store_error) {
      const warning = this.el(
        doc,
        'p',
        this.settings.credential_store_error,
        'zra-feedback'
      );
      warning.setAttribute('role', 'alert');
      panels.models.append(warning);
    }
    const modelForm = await this.renderModelSettings(
      win,
      panels.models,
      feedback,
      action
    );
    const onlineSection = this.el(
      doc,
      'section',
      undefined,
      'zra-online-settings'
    );
    panels.online.append(onlineSection);
    if (this.settings.tinyfish) {
      const online = this.el(
        doc,
        'fieldset',
        undefined,
        'zra-online-subsection zra-tinyfish-settings'
      );
      const heading = ZRASettingsUI.serviceHeading(
        this,
        doc,
        rootURI,
        'TinyFish',
        'tinyfish'
      );
      heading.id = 'zra-tinyfish-title';
      online.setAttribute('aria-labelledby', heading.id);
      const getKey = action(zraT('获取 API Key'), async () =>
        Zotero.launchURL('https://agent.tinyfish.ai/api-keys')
      );
      getKey.classList.add('zra-text-action');
      getKey.append(this.el(doc, 'span', '↗'));
      getKey.lastElementChild.setAttribute('aria-hidden', 'true');
      const enabled = ZRASettingsUI.switchButton(
        this,
        doc,
        action,
        zraT('启用 TinyFish'),
        () => {}
      );
      enabled.dataset.action = 'toggle-tinyfish';
      const description = ZRASettingsUI.help(
        this,
        doc,
        'TinyFish',
        zraT(
          'TinyFish 是公网检索服务。通过 API 调用模型时，Agent 可以用它搜索公开网页、读取文献页面，无需打开本地浏览器。'
        ),
        zraT(
          '获取并填写 TinyFish API Key，点击“保存”后开启。检索词和目标网址会发送给 TinyFish，无法使用本地浏览器的机构登录权限。'
        )
      );
      const body = ZRASettingsUI.serviceDisclosure(
        this,
        doc,
        online,
        heading,
        enabled,
        description
      );
      const secret = ZRASettingsUI.secretField(
        this,
        doc,
        'zra-tinyfish-key',
        zraT
      );
      const key = secret.input;
      const keyLabel = this.el(doc, 'label', 'TinyFish API Key');
      keyLabel.htmlFor = key.id;
      const keyHeader = this.el(doc, 'div', undefined, 'zra-section-header');
      keyHeader.append(keyLabel, getKey);
      body.append(keyHeader, secret.field);
      const status = this.el(doc, 'p', undefined, 'zra-note');
      status.setAttribute('role', 'status');
      status.dataset.tinyfishStatus = '';
      const update = () => {
        enabled.setAttribute(
          'aria-checked',
          String(this.settings.tinyfish.enabled !== false)
        );
        status.textContent = '';
      };
      secret.saved(this.settings.tinyfish);
      update();
      enabled.addEventListener('click', async () => {
        if (enabled.disabled) return;
        enabled.disabled = true;
        try {
          this.settings.tinyfish = await this.api(
            this.path('/settings/tinyfish'),
            'PUT',
            {
              enabled: this.settings.tinyfish.enabled === false
            }
          );
          update();
          this.render();
        } catch (e) {
          status.dataset.kind = 'error';
          status.textContent = zraT(e.message);
        } finally {
          enabled.disabled = false;
        }
      });
      const footer = this.el(doc, 'div', undefined, 'zra-key-actions');
      const { session } = secret;
      footer.append(session.label);
      const testConnection = async () => {
        status.dataset.kind = 'pending';
        status.textContent = zraT('正在检测 TinyFish Search 和 Fetch…');
        try {
          const result = await this.api(
            this.path('/settings/test/tinyfish'),
            'POST'
          );
          status.dataset.kind = result.ok ? 'success' : 'error';
          status.textContent = result.ok
            ? zraT('连接成功：Search 和 Fetch 均可用。')
            : zraT('连接检测未通过：') +
              Object.entries(result.services)
                .filter(([, r]) => !r.ok)
                .map(([name, r]) => name + '：' + zraT(r.error))
                .join('；') +
              zraT('。可再次点击“保存”。');
        } catch (e) {
          status.dataset.kind = 'error';
          status.textContent =
            zraT('连接检测未完成：') +
            zraT(e.message) +
            zraT('。可直接重试，无需重新填写 Key。');
        }
      };
      const locked = async (fn) => {
        if (save.disabled) return;
        const controls = [key, session.input, save, enabled];
        controls.forEach((c) => {
          c.disabled = true;
        });
        try {
          await fn();
        } finally {
          controls.forEach((c) => {
            c.disabled = false;
          });
        }
      };
      const save = action(zraT('保存'), async () =>
        locked(async () => {
          try {
            if (!secret.read() && !secret.clearing()) {
              if (this.settings.tinyfish.has_key) await testConnection();
              else status.textContent = zraT('请先填写 TinyFish API Key。');
              return;
            }
            this.settings.tinyfish = await this.api(
              this.path('/settings/tinyfish'),
              'PUT',
              {
                api_key: secret.read(),
                clear: secret.clearing(),
                session_only: session.input.checked
              }
            );
            secret.saved(this.settings.tinyfish);
            update();
            this.render();
            if (this.settings.tinyfish.has_key) await testConnection();
          } catch (e) {
            secret.onError(e);
            status.dataset.kind = 'error';
            status.textContent = zraT('保存未完成：') + zraT(e.message);
          }
        })
      );
      save.dataset.action = 'save-tinyfish';
      save.classList.add('zra-primary');
      footer.append(save);
      body.append(footer);
      online.append(status);
      onlineSection.append(online);
    }
    if (this.settings.openalex)
      onlineSection.append(
        ZRASettingsUI.openAlexPanel(this, doc, action, zraT, rootURI)
      );
    const browserPanel = this.el(
      doc,
      'section',
      undefined,
      'zra-online-subsection zra-browser-settings'
    );
    const browserTitle = this.el(doc, 'div', undefined, 'zra-browser-heading');
    browserTitle.append(
      this.el(doc, 'h3', zraT('浏览器插件')),
      ZRASettingsUI.help(
        this,
        doc,
        zraT('浏览器插件'),
        zraT(
          '点击 Chrome 或 Edge 安装扩展，并打开对应开关。通过 API 调用模型时，Agent 可以在后台检索网站，读取当前浏览器账号有权访问的文献。'
        ),
        zraT(
          '需要机构权限时，请先在该浏览器登录数据库。直连的客户端使用自己的检索工具。'
        )
      )
    );
    browserPanel.append(browserTitle);
    const storeActions = this.el(doc, 'div', undefined, 'zra-browser-stores');
    const storeStatus = this.el(doc, 'p', '', 'zra-settings-result');
    storeStatus.dataset.status = 'browser-store';
    storeStatus.setAttribute('role', 'status');
    storeStatus.hidden = true;
    const stores = [
      {
        icon: 'chrome',
        label: 'Chrome',
        description: zraT('允许Agent连接Chrome查找答案'),
        url: 'https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil'
      },
      {
        icon: 'edge',
        label: 'Edge',
        description: zraT('允许Agent连接Edge查找答案'),
        url: 'https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg'
      }
    ];
    let preparingStore = false;
    const switches = [];
    const paintBrowsers = () => {
      for (const item of switches) {
        if (item.saving) continue;
        item.input.checked = this.browserEnabled?.[item.browser] === true;
        item.input.disabled = !this.browserEnabled;
        item.input.title = this.browserEnabled
          ? ''
          : zraT('请先更新或连接本地运行组件。');
      }
    };
    this.browserSettingsViews.set(browserPanel, paintBrowsers);
    for (const store of stores) {
      const button = action('', async () => {
        if (preparingStore) return;
        preparingStore = true;
        for (const item of storeActions.querySelectorAll('button'))
          item.disabled = true;
        storeStatus.dataset.kind = '';
        storeStatus.textContent = '';
        storeStatus.hidden = true;
        button.setAttribute('aria-busy', 'true');
        try {
          const result = await this.api(
            '/v1/browser/install?store=true',
            'POST',
            {}
          );
          if (result.store_ready !== true)
            throw new Error(zraT('请先更新本地运行组件，再安装商店扩展。'));
          await Zotero.launchURL(store.url);
        } catch (e) {
          storeStatus.hidden = false;
          storeStatus.dataset.kind = 'error';
          storeStatus.textContent = zraT('商店安装未完成：') + zraT(e.message);
        } finally {
          button.removeAttribute('aria-busy');
          preparingStore = false;
          for (const item of storeActions.querySelectorAll('button'))
            item.disabled = false;
        }
      });
      button.dataset.action = 'install-browser-' + store.icon;
      button.classList.add('zra-integration-main', 'zra-browser-store-link');
      button.title = zraT('打开{0}扩展商店', store.label);
      button.setAttribute('aria-label', button.title);
      const icon = this.el(doc, 'img');
      icon.src = rootURI + 'icons/' + store.icon + '.svg';
      icon.alt = '';
      icon.setAttribute('aria-hidden', 'true');
      icon.width = icon.height = 44;
      icon.className = 'zra-integration-icon';
      button.prepend(icon);
      const entry = this.el(
        doc,
        'div',
        undefined,
        'zra-browser-store zra-integration-row'
      );
      const text = this.el(doc, 'div', undefined, 'zra-integration-copy');
      text.append(this.el(doc, 'span', store.label, 'zra-integration-name'));
      button.append(text);
      const { input, label } = ZRASettingsUI.toggle(
        this,
        doc,
        store.description
      );
      input.dataset.action = 'toggle-browser-' + store.icon;
      const state = { input, browser: store.label, saving: false };
      switches.push(state);
      input.addEventListener('change', async () => {
        state.saving = true;
        input.disabled = true;
        this.browserStateRevision++;
        storeStatus.textContent = '';
        storeStatus.hidden = true;
        try {
          const data = await this.api('/v1/browser/preferences', 'PUT', {
            browser: store.label,
            enabled: input.checked
          });
          this.adoptBrowsers(data);
        } catch (e) {
          storeStatus.textContent =
            zraT('浏览器设置未保存：') + zraT(e.message);
          storeStatus.dataset.kind = 'error';
          storeStatus.hidden = false;
        } finally {
          this.browserStateRevision++;
          state.saving = false;
          this.updateBrowserSettings();
        }
      });
      entry.append(button, label);
      storeActions.append(entry);
    }
    paintBrowsers();
    browserPanel.append(storeActions, storeStatus);
    onlineSection.prepend(browserPanel);
    panels.processing.append(modelForm.processing);
    await this.renderProcessingSettings(doc, modelForm, action);
    if (panels.skills) this.skills.mount(win, panels.skills);
  },
  destroy() {
    if (this.destroyPromise) return this.destroyPromise;
    const expanded = this.expanded;
    this.destroyed = true;
    this.cancelReconnect();
    this.pendingSettings = null;
    this.browserAbort?.abort();
    this.browserSettingsViews.clear();
    ZRARuntime.cancel();
    this.runtimeFeedback = null;
    const lifecycleWin = Zotero.getMainWindow();
    this.cleanupStep(() => ZRAShots.cancel?.());
    for (const name of ['heartbeatTimer', 'statusTimer']) {
      if (this[name])
        this.cleanupStep(() => lifecycleWin?.clearInterval(this[name]));
      this[name] = null;
    }
    for (const name of ['syncTimer', 'streamPaint']) {
      if (this[name])
        this.cleanupStep(() => lifecycleWin?.clearTimeout(this[name]));
      this[name] = null;
    }
    this.streamUpdates.clear();
    this.cleanupStep(() => Zotero.Notifier.unregisterObserver(this.observer));
    this.cleanupStep(() =>
      Zotero.Reader.unregisterEventListener(
        'renderTextSelectionPopup',
        this.readerHandler
      )
    );
    for (const controller of this.streams.values())
      this.cleanupStep(() => controller.abort());
    this.streams.clear();
    this.clientRequests.clear();
    this.settledClientRequests.clear();
    this.clientReplies.clear();
    for (const win of [...this.attached.keys()])
      this.cleanupStep(() => this.detach(win));
    for (const win of [...this.views.keys()])
      this.cleanupStep(() => this.unmount(win));
    this.detailReads.clear();
    if (expanded && !expanded.closed) this.cleanupStep(() => expanded.close());
    // A network promise (including one that ignores abort) cannot hold UI cleanup open.
    this.destroyPromise = (async () => {
      if (!this.base || !this.clientID || !lifecycleWin) return;
      const controller = new lifecycleWin.AbortController();
      let timer;
      try {
        await Promise.race([
          this.api(
            this.path('/lifecycle'),
            'POST',
            { client_id: this.clientID, state: 'closing' },
            controller.signal
          ),
          new Promise((resolve) => {
            timer = lifecycleWin.setTimeout(resolve, 1500);
          })
        ]);
      } catch (e) {
        /* Teardown must finish even if the backend has already stopped. */
      } finally {
        lifecycleWin.clearTimeout(timer);
        controller.abort();
      }
    })();
    return this.destroyPromise;
  }
};
