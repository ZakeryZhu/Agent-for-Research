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
    const wasReady = this.onlineReady();
    this.browserSessions = Array.isArray(data.sessions) ? data.sessions : [];
    this.browserEnabled =
      typeof data.enabled?.Chrome === 'boolean' &&
      typeof data.enabled?.Edge === 'boolean'
        ? data.enabled
        : null;
    if (wasReady !== this.onlineReady())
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
    if (this.getPref('launchConsent', true))
      this.connect(true).catch((e) => {
        if (!this.destroyed) this.error(e);
      });
  },
  attach(win) {
    if (this.destroyed) return;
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
  connect(launch = false) {
    if (!this.connectionTask)
      this.connectionTask = this.connectBackend(launch).finally(() => {
        this.connectionTask = null;
      });
    return this.connectionTask;
  },
  async connectBackend(launch) {
    if (this.destroyed) return false;
    try {
      try {
        await this.probeBackend();
      } catch (first) {
        if (this.destroyed) return false;
        if (first.code === 'unsupported_backend' || !launch) throw first;
        this.uiError = '';
        if (first.code === 'backend_upgrade') await ZRARuntime.upgrade(this);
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
      this.runtimeStatus(zraT('本地组件已连接'));
      this.runtimeNotice = '';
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
    await this.heartbeat().catch(() => {});
    if (this.destroyed) return false;
    if (!this.heartbeatTimer)
      this.heartbeatTimer = Zotero.getMainWindow().setInterval(
        () => this.heartbeat().catch(() => {}),
        10000
      );
    await this.refreshBrowsers().catch(() => {});
    if (this.destroyed) return false;
    const history = await this.api(this.path('/conversations'));
    this.conversations = history.conversations;
    if (!this.conversation) {
      const saved = this.getPref('conversation');
      if (saved && this.conversations.some((c) => c.id === saved))
        await this.load(saved);
      else if (this.conversations.length)
        await this.load(this.conversations[0].id);
      else await this.newConversation();
    } else await this.load(this.conversation);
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
    const win = Zotero.getMainWindow(),
      controller = new win.AbortController();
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
  reasoningKey(choice = this.selectedModelChoice()) {
    const conn = this.settings?.connections?.find(
      (c) => c.id === choice?.connection
    );
    return JSON.stringify([
      this.namespace,
      this.conversation,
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
  reasoningEditor(doc, parent, source, getIdentity) {
    const detail = this.el(doc, 'details', undefined, 'zra-reasoning-edit');
    detail.append(this.el(doc, 'summary', zraT('推理能力（高级）')));
    const note = this.el(doc, 'p', '', 'zra-note');
    detail.append(note);
    const select = (caption, key, options) => {
      const label = this.el(doc, 'label', caption),
        input = this.el(doc, 'select');
      input.dataset.field = key;
      for (const [value, text] of options)
        input.append(Object.assign(this.el(doc, 'option', text), { value }));
      label.append(input);
      detail.append(label);
      return input;
    };
    const mode = select(zraT('能力来源／控制方式'), 'reasoning_mode', [
      ['auto', zraT('自动匹配服务商与模型')],
      ['effort', zraT('手动声明：固定强度')],
      ['toggle', zraT('手动声明：思考开关')],
      ['budget', zraT('手动声明：Token 预算')],
      ['none', zraT('手动声明：不支持推理设置')]
    ]);
    const fields = this.el(doc, 'div', undefined, 'zra-chat-model-grid');
    detail.append(fields);
    const wire = select(zraT('服务商参数格式'), 'reasoning_wire', [
      ['effort', 'reasoning_effort / reasoning.effort'],
      ['thinking', 'thinking.type + reasoning_effort'],
      ['enable_thinking', 'enable_thinking + effort / budget']
    ]);
    fields.append(wire.parentNode);
    const levels = this.el(doc, 'input');
    levels.dataset.field = 'reasoning_levels';
    levels.placeholder = zraT('例如 low, medium, high（仅填写文档支持值）');
    const levelsLabel = this.el(doc, 'label', zraT('支持的强度（逗号分隔）'));
    levelsLabel.append(levels);
    fields.append(levelsLabel);
    const toggle = this.el(doc, 'input');
    toggle.type = 'checkbox';
    toggle.dataset.field = 'reasoning_toggle';
    const toggleLabel = this.el(doc, 'label', zraT('支持关闭思考'));
    toggleLabel.append(toggle);
    fields.append(toggleLabel);
    const budgets = [];
    for (const [key, title] of [
      ['budget_min', zraT('最小思考 Token')],
      ['budget_max', zraT('最大思考 Token')]
    ]) {
      const label = this.el(doc, 'label', title),
        input = this.el(doc, 'input');
      input.type = 'number';
      input.min = '1';
      input.max = '10000000';
      input.step = '1';
      input.dataset.field = 'reasoning_' + key;
      label.append(input);
      fields.append(label);
      budgets.push(input);
    }
    let identity = '',
      cap = { mode: 'unknown', choices: ['default'] },
      defaultChoice = 'default';
    const paint = () => {
      const next = JSON.stringify(getIdentity());
      if (identity !== next) {
        mode.value = 'auto';
        cap = { mode: 'unknown', choices: ['default'] };
        defaultChoice = 'default';
        identity = next;
      }
      fields.hidden = mode.value === 'auto' || mode.value === 'none';
      levelsLabel.hidden = mode.value !== 'effort';
      for (const input of budgets)
        input.parentNode.hidden = mode.value !== 'budget';
      note.textContent =
        zraT('推理强度在聊天框中选择。') +
        (mode.value === 'auto'
          ? cap.mode === 'unknown'
            ? zraT('服务商暂未声明能力；使用默认设置。')
            : zraT('已确认的选项：') +
              (cap.choices || ['default'])
                .map((x) => this.reasoningName(x))
                .join('、')
          : zraT('仅填写此服务商文档明确支持的参数；不会根据模型名称猜测。'));
    };
    const update = (next) => {
      identity = JSON.stringify(getIdentity());
      cap = next.reasoning_capabilities || {
        mode: 'unknown',
        choices: ['default']
      };
      defaultChoice = this.validReasoning(
        next.reasoning_choice || next.reasoning_effort,
        cap
      )
        ? next.reasoning_choice || next.reasoning_effort
        : 'default';
      const v = next.reasoning_override || {};
      mode.value = v.mode || 'auto';
      wire.value = v.wire || 'effort';
      levels.value = (v.levels || []).join(', ');
      toggle.checked = !!v.toggle;
      budgets[0].value = v.budget_min || '';
      budgets[1].value = v.budget_max || '';
      paint();
    };
    mode.addEventListener('change', () => {
      defaultChoice = 'default';
      if (mode.value === 'toggle' && wire.value === 'effort')
        wire.value = 'thinking';
      if (mode.value === 'budget') wire.value = 'enable_thinking';
      paint();
    });
    parent.append(detail);
    update(source);
    return {
      paint,
      update,
      get: () => {
        paint();
        const manual =
          mode.value === 'auto'
            ? null
            : {
                mode: mode.value,
                wire: wire.value,
                levels:
                  mode.value === 'effort'
                    ? levels.value
                        .split(',')
                        .map((x) => x.trim())
                        .filter(Boolean)
                    : [],
                toggle: toggle.checked,
                ...(mode.value === 'budget'
                  ? {
                      budget_min: Number(budgets[0].value),
                      budget_max: Number(budgets[1].value)
                    }
                  : {})
              };
        return {
          reasoning_effort: null,
          reasoning_choice: defaultChoice,
          reasoning_override: manual,
          reasoning_for: manual ? getIdentity() : null
        };
      }
    };
  },
  cacheEditor(doc, parent, source, getIdentity) {
    const detail = this.el(doc, 'details', undefined, 'zra-cache-edit');
    detail.append(this.el(doc, 'summary', zraT('缓存保留时间')));
    const note = this.el(doc, 'p', '', 'zra-note');
    note.dataset.cacheNote = '';
    detail.append(note);
    const label = this.el(doc, 'label', zraT('保留策略')),
      retention = this.el(doc, 'select');
    retention.dataset.field = 'cache_retention';
    label.append(retention);
    detail.append(label);
    const manual = this.el(doc, 'details');
    manual.append(this.el(doc, 'summary', zraT('兼容服务的手动能力声明')));
    const formatLabel = this.el(doc, 'label', zraT('服务商文档中的参数')),
      format = this.el(doc, 'select');
    format.dataset.field = 'cache_wire';
    for (const [value, text] of [
      ['auto', zraT('自动匹配')],
      ['prompt_cache_options', 'Responses：prompt_cache_options.ttl'],
      ['prompt_cache_retention', 'prompt_cache_retention']
    ])
      format.append(Object.assign(this.el(doc, 'option', text), { value }));
    formatLabel.append(format);
    manual.append(formatLabel);
    const valuesLabel = this.el(doc, 'label', zraT('支持时长（逗号分隔）')),
      values = this.el(doc, 'input');
    values.dataset.field = 'cache_values';
    values.placeholder = zraT('例如 30m, 12h；仅填服务商明确支持值');
    valuesLabel.append(values);
    manual.append(valuesLabel);
    manual.append(
      this.el(
        doc,
        'p',
        zraT(
          '能力声明仅适用于当前模型、地址和协议。切换后自动清除；保存不会发起模型请求。'
        ),
        'zra-note'
      )
    );
    detail.append(
      manual,
      this.el(
        doc,
        'p',
        zraT(
          '同一模型和相同输入前缀才可能复用缓存。设置从下一次任务生效；延长时间不保证每次命中。'
        ),
        'zra-note'
      )
    );
    parent.append(detail);
    let ident = '',
      cap = { values: [] },
      selected = 'default';
    const paint = () => {
      const next = JSON.stringify(getIdentity());
      if (next !== ident) {
        ident = next;
        cap = { values: [] };
        selected = 'default';
        format.value = 'auto';
        values.value = '';
      }
      const supported =
        format.value === 'auto'
          ? cap.values || []
          : [
              ...new Set(
                values.value
                  .split(',')
                  .map((x) => x.trim())
                  .filter(Boolean)
              )
            ];
      if (!supported.includes(selected)) selected = 'default';
      retention.replaceChildren(
        Object.assign(this.el(doc, 'option', zraT('服务商默认')), {
          value: 'default'
        })
      );
      for (const value of supported)
        retention.append(
          Object.assign(
            this.el(
              doc,
              'option',
              {
                '30m': zraT('30 分钟'),
                '12h': zraT('12 小时'),
                '24h': zraT('最长 24 小时'),
                in_memory: zraT('内存缓存（服务商管理）')
              }[value] || value
            ),
            { value }
          )
        );
      retention.value = selected;
      valuesLabel.hidden = format.value === 'auto';
      note.textContent =
        format.value === 'auto'
          ? cap.note ||
            zraT('保存后自动核对模型能力；未确认支持时仅使用服务商默认。')
          : zraT(
              '使用手动声明的时长；计费与实际保留时间请以此服务商文档为准。'
            );
    };
    const update = (next) => {
      ident = JSON.stringify(getIdentity());
      cap = next.cache_capabilities || { values: [] };
      selected = next.cache_retention || 'default';
      format.value = next.cache_override?.wire || 'auto';
      values.value = (next.cache_override?.values || []).join(', ');
      paint();
    };
    retention.addEventListener('change', () => {
      selected = retention.value;
    });
    format.addEventListener('change', () => {
      selected = 'default';
      paint();
    });
    values.addEventListener('input', paint);
    update(source);
    return {
      paint,
      update,
      get: () => {
        paint();
        return {
          cache_retention: selected,
          cache_override:
            format.value === 'auto'
              ? null
              : {
                  wire: format.value,
                  values: values.value
                    .split(',')
                    .map((x) => x.trim())
                    .filter(Boolean)
                },
          cache_for: getIdentity()
        };
      }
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
  async send(text, online_search = false) {
    if (this.submitting) return;
    if (this.active)
      throw new Error(zraT('当前会话有任务运行，可停止后再提问。'));
    if (!text.trim()) return;
    const quote = this.quote,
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
    const skill = this.selectedSkill;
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
      if (!authorized) {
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
        this.selection(scopeChoice, submission.controller.signal, cleared)
      );
      this.checkSubmission(submission);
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
        const found = await this.prepareSubmission(submission, () =>
          this.nativeDiscovery(text, scope, submission.controller.signal)
        );
        native_source_ids = found.source_ids;
        native_matches = found.matches;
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
      this.restoreSubmission(submission);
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
    const serviceTitle = this.el(doc, 'h2');
    const paintServiceTitle = () => {
      serviceTitle.textContent = zraT(
        'API 连接（{0}）',
        data.connections.length
      );
    };
    paintServiceTitle();
    serviceHeader.append(serviceTitle);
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
      paintServiceTitle();
    };
    const invalidateConnections = (id) => {
      for (const picker of pickers)
        if (picker.connection.value === id)
          picker.invalidate(zraT('服务配置已改变，请重新获取模型列表。'));
    };
    const roleViews = new Map();
    const renderConnection = (c) => {
      let saved = { ...c },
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
      const badge = this.el(doc, 'span', zraT('已保存'), 'zra-settings-badge');
      const count = this.el(doc, 'span', undefined, 'zra-card-caption');
      const labels = this.el(doc, 'span', undefined, 'zra-card-labels');
      heading.append(title, badge);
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
      row.append(platform);
      const keyLabel = this.el(doc, 'label'),
        keyCaption = this.el(doc, 'span'),
        key = this.el(doc, 'input');
      key.type = 'password';
      key.autocomplete = 'off';
      key.dataset.field = 'api_key';
      key.setAttribute('aria-label', 'API Key');
      keyLabel.append(keyCaption, key);
      row.append(keyLabel);
      body.append(row);
      const chips = this.el(doc, 'div', undefined, 'zra-model-chips');
      body.append(chips);
      const detail = this.el(doc, 'details', undefined, 'zra-service-extra');
      detail.append(this.el(doc, 'summary', zraT('高级设置（Base URL）')));
      const footer = this.el(doc, 'div', undefined, 'zra-service-footer');
      const remove = action(zraT('移除此配置'), async () => {
        if (
          [...models.values()].some((m) => m.get().connection === c.id) ||
          ['rerank', 'embedding'].some(
            (role) =>
              roleValues[role]?.connection === c.id && roleValues[role].model
          )
        ) {
          state.textContent = zraT(
            '模型仍在使用此连接。请先移除这些模型或为它们更换服务商。'
          );
          return;
        }
        if (data.connections.some((connection) => connection.id === c.id)) {
          if (
            !this.confirmProcessing(
              zraT('移除此配置'),
              zraT('移除此服务商连接？')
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
      footer.append(detail, remove);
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
      const session = this.el(doc, 'input'),
        clear = this.el(doc, 'input');
      session.type = clear.type = 'checkbox';
      session.dataset.field = 'session_only';
      clear.dataset.field = 'clear_key';
      for (const [caption, input] of [
        [zraT('仅本次后端会话保存 Key'), session],
        [zraT('清除已保存 Key'), clear]
      ]) {
        const label = this.el(doc, 'label', undefined, 'zra-check');
        label.append(input, this.el(doc, 'span', caption));
        detail.append(label);
      }
      const note = this.el(
        doc,
        'p',
        zraT(
          '支持 Chat Completions 和 Responses 兼容接口。聊天模型需支持工具调用和流式输出；Responses 自动使用 max_output_tokens。'
        ),
        'zra-note'
      );
      note.hidden = preset.value !== 'custom';
      detail.append(note);
      const state = this.el(doc, 'p', '', 'zra-key-state');
      state.setAttribute('role', 'status');
      row.after(state);
      serviceList.append(card);
      const storedUsable = () =>
        saved.has_key &&
        provider === saved.provider &&
        normalizeURL(base.value) === normalizeURL(saved.base_url) &&
        !clear.checked;
      const paintKey = () => {
        key.disabled = busy || !preset.value;
        keyCaption.textContent = storedUsable()
          ? zraT('API Key · 已保存')
          : 'API Key';
        key.placeholder = storedUsable()
          ? zraT('留空保持已保存的 Key')
          : zraT('填写此平台的 Key');
        state.textContent =
          saved.has_key && !storedUsable() && !clear.checked
            ? zraT('服务地址已变更，请填写对应的新 Key。')
            : '';
      };
      const paint = () => {
        const id = preset.value;
        const branded = !!id && id !== 'custom';
        brand.src =
          rootURI +
          (branded ? 'icons/providers/' + id + '.png' : 'icons/agent-64.png');
        title.textContent =
          providerLabel({ name: name.value }, id) || zraT('添加服务商');
        badge.hidden = !storedUsable();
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
          (installed.length === 1
            ? zraT('已添加 1 个模型')
            : zraT('已添加 {0} 个模型', installed.length)) +
          (names ? ' · ' + names : '');
        count.title = count.textContent;
        chips.replaceChildren(
          ...installed.map((model) => {
            const chip = this.el(doc, 'span', model.name, 'zra-model-chip');
            if (model.id) {
              const close = action('×', () => removeChatModel(model.id, state));
              close.title = zraT('移除此聊天模型') + ' · ' + model.name;
              close.setAttribute('aria-label', close.title);
              chip.append(close);
            }
            return chip;
          })
        );
      };
      const changed = () => {
        revision++;
        paintKey();
        badge.hidden = !storedUsable();
        invalidateConnections(c.id);
      };
      const entry = {
        body,
        chips,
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
          api_key: key.value,
          session_only: session.checked,
          clear_key: clear.checked
        }),
        revision: () => revision,
        update: (next) => {
          saved = { ...next };
          provider = next.provider;
          name.value = providerLabel(next) || '';
          base.value = next.base_url;
          protocol.value = next.api_protocol || '';
          outputParameter.value = next.output_token_parameter || '';
          preset.value = presetFor(next);
          menu.paint();
          key.value = '';
          clear.checked = false;
          session.checked = false;
          note.hidden = preset.value !== 'custom';
          revision++;
          paintKey();
          invalidateConnections(c.id);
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
        key.value = '';
        session.checked = false;
        clear.checked = false;
        note.hidden = preset.value !== 'custom';
        if (preset.value === 'custom') detail.open = true;
        changed();
        refreshConnections();
      });
      for (const input of [
        name,
        base,
        key,
        session,
        clear,
        protocol,
        outputParameter
      ])
        input.addEventListener('input', () => {
          changed();
          if (input === name) refreshConnections();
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
    const manager = this.el(doc, 'details', undefined, 'zra-model-manager');
    manager.append(this.el(doc, 'summary', zraT('管理模型')));
    const modelsList = this.el(doc, 'div', undefined, 'zra-selected-models');
    manager.append(modelsList);
    modelSection.append(manager);
    const removeDraft = (id) => {
      const entry = models.get(id);
      if (!entry) return;
      models.delete(id);
      connectionSelects.delete(entry.connectionField);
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
      const row = this.el(doc, 'div', undefined, 'zra-selected-model-row');
      const summary = this.el(doc, 'div', undefined, 'zra-selected-model-text'),
        title = this.el(doc, 'strong'),
        subtitle = this.el(doc, 'span');
      summary.append(title, subtitle);
      const modelFeedback = this.el(doc, 'p', '', 'zra-settings-result');
      modelFeedback.dataset.status = 'chat-model';
      modelFeedback.setAttribute('role', 'status');
      const remove = action(zraT('移除'), () =>
        removeChatModel(c.id, modelFeedback)
      );
      remove.dataset.action = 'remove-chat-model';
      remove.setAttribute('aria-label', zraT('移除此聊天模型'));
      const modelActions = this.el(doc, 'div', undefined, 'zra-model-actions');
      modelActions.append(remove);
      row.append(summary, modelActions);
      field.append(row, modelFeedback);
      const detail = this.el(doc, 'details', undefined, 'zra-model-edit');
      detail.append(this.el(doc, 'summary', zraT('模型高级设置')));
      const grid = this.el(doc, 'div', undefined, 'zra-chat-model-grid'),
        name = this.el(doc, 'input'),
        select = this.el(doc, 'select'),
        model = this.el(doc, 'input');
      name.value = c.name;
      name.dataset.field = 'name';
      select.dataset.field = 'connection';
      model.value = c.model;
      model.dataset.field = 'model';
      for (const id of connections.keys())
        select.append(
          Object.assign(this.el(doc, 'option', connectionName(id)), {
            value: id
          })
        );
      select.value = c.connection;
      connectionSelects.add(select);
      for (const [caption, input] of [
        [zraT('显示名称'), name],
        [zraT('服务'), select],
        [zraT('模型 ID'), model]
      ]) {
        const label = this.el(doc, 'label', caption);
        label.append(input);
        grid.append(label);
      }
      const protocol = optionSelect(
        'api_protocol',
        [['', zraT('跟随服务连接')], ...protocolOptions.slice(1)],
        c.api_protocol
      );
      const outputParameter = optionSelect(
        'output_token_parameter',
        [['', zraT('跟随服务连接')], ...outputOptions.slice(1)],
        c.output_token_parameter
      );
      for (const [caption, input] of [
        [zraT('接口协议（此模型）'), protocol],
        [zraT('Chat Completions 输出参数（此模型）'), outputParameter]
      ]) {
        const label = this.el(doc, 'label', caption);
        label.append(input);
        grid.append(label);
      }
      const contextWindow = this.el(doc, 'input'),
        maxOutput = this.el(doc, 'input');
      for (const [key, input, value, caption] of [
        [
          'context_window',
          contextWindow,
          c.context_window,
          zraT('上下文窗口（可选覆盖）')
        ],
        [
          'max_output_tokens',
          maxOutput,
          c.max_output_tokens,
          zraT('最大输出（可选覆盖）')
        ]
      ]) {
        input.type = 'number';
        input.min = '1';
        input.max = '100000000';
        input.step = '1';
        input.value = value || '';
        input.placeholder = zraT('留空自动匹配，或手动填写');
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
        const conn = connections.get(select.value)?.get() || {};
        return JSON.stringify([
          select.value,
          model.value.trim(),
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
      detail.append(grid, capacityNote, capacitySources, restoreCapacity);
      field.append(detail);
      modelsList.append(field);
      const reasoningIdentity = () => {
        const conn = connections.get(select.value)?.get() || {},
          base = (conn.base_url || '').replace(/\/+$/, '');
        let chosen = protocol.value || conn.api_protocol;
        if (!chosen || chosen === 'auto')
          chosen =
            conn.provider === 'openai_compatible' &&
            base === 'https://api.openai.com/v1'
              ? 'responses'
              : 'chat_completions';
        return {
          provider: conn.provider,
          base_url: base,
          model: model.value.trim(),
          api_protocol: chosen
        };
      };
      const reasoning = this.reasoningEditor(doc, detail, c, reasoningIdentity);
      const cache = this.cacheEditor(doc, detail, c, reasoningIdentity);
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
            ? zraT('自动 · ') +
              Number(defaults[key]).toLocaleString() +
              ' Token'
            : zraT('留空自动匹配，或手动填写');
        title.textContent = name.value || model.value || zraT('未命名模型');
        const missing = missingCapacity(),
          overridden = !!(contextWindow.value || maxOutput.value);
        subtitle.textContent =
          connectionName(select.value) +
          ' · ' +
          (missing.length
            ? zraT('待补充：') + missing.join('、')
            : overridden
              ? zraT('容量已配置（手动覆盖）')
              : zraT('容量已自动配置'));
        summary.title = connectionName(select.value) + ' · ' + model.value;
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
            missing.join('、') +
            zraT(
              '。可以先保存；使用此模型前需补齐未收录的容量。手动添加的型号会在保存时匹配官网资料。'
            ) +
            (capacityDefaults.note || '');
      };
      const entry = {
        field,
        connectionField: select,
        missingCapacity,
        paintCapacity: paint,
        paint: () => {
          paint();
          reasoning.paint();
          cache.paint();
        },
        get: () => ({
          id: c.id,
          name: name.value.trim() || model.value.trim(),
          connection: select.value,
          model: model.value.trim(),
          api_protocol: protocol.value || null,
          output_token_parameter: outputParameter.value || null,
          ...reasoning.get(),
          ...cache.get(),
          context_window: contextWindow.value
            ? Number(contextWindow.value)
            : null,
          max_output_tokens: maxOutput.value ? Number(maxOutput.value) : null,
          capabilities_for: {
            connection: select.value,
            model: model.value.trim(),
            provider: connections.get(select.value)?.get().provider,
            base_url: connections.get(select.value)?.get().base_url
          },
          capabilities_source: capacitySource,
          capabilities_note: capacityExplanation || null,
          tokenizer_encoding: tokenizerEncoding || null
        }),
        update: (next) => {
          name.value = next.name;
          model.value = next.model;
          select.value = next.connection;
          protocol.value = next.api_protocol || '';
          outputParameter.value = next.output_token_parameter || '';
          reasoning.update(next);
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
      for (const input of [name, select, model, protocol])
        input.addEventListener('input', entry.paint);
      for (const input of [contextWindow, maxOutput])
        input.addEventListener('input', () => {
          capacitySource = 'manual';
          capacityExplanation = '';
          paint();
        });
      paint();
      const saveModel = action(zraT('保存更改'), () =>
        locked(() => persist(modelFeedback), modelFeedback)
      );
      saveModel.dataset.action = 'save-chat-model';
      detail.append(saveModel);
    };
    data.chat_models.forEach(renderChatModel);
    const addAndTestChatModels = (connection, choices, target) =>
      locked(async () => {
        const added = [];
        const selected = choices.map((choice) => {
          for (const [id, entry] of models) {
            const current = entry.get();
            if (
              current.connection === connection &&
              current.model === choice.id
            )
              return { id, name: current.name };
          }
          const id =
            'model-' + Services.uuid.generateUUID().toString().slice(1, -1);
          const name = choice.name || choice.id;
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
          added.push(id);
          return { id, name };
        });
        try {
          await persist(target);
        } catch (e) {
          for (const id of added) removeDraft(id);
          throw e;
        }
        const errors = [];
        for (const [index, { id, name }] of selected.entries()) {
          report(
            zraT('正在测试模型 {0}/{1}：{2}', index + 1, selected.length, name),
            'pending',
            target
          );
          try {
            const result = await this.api(
              this.path('/settings/test-model/' + encodeURIComponent(id)),
              'POST'
            );
            if (!result.ok) errors.push(name + ' · ' + zraT(result.error));
          } catch (e) {
            errors.push(name + ' · ' + zraT(e.message));
          }
        }
        report(
          errors.length
            ? zraT('模型已添加，以下连接测试未通过：') + errors.join('；')
            : zraT('已添加并通过测试：{0} 个模型', selected.length),
          errors.length ? 'error' : 'success',
          target
        );
      }, target);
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
      box.hidden = !fixedConnection;
      parent.append(box);
      const toolbar = this.el(
          doc,
          'div',
          undefined,
          'zra-model-browser-toolbar'
        ),
        connection = this.el(doc, 'select');
      connection.dataset.field = 'connection';
      connection.setAttribute('aria-label', zraT('选择模型服务'));
      for (const id of connections.keys())
        connection.append(
          Object.assign(this.el(doc, 'option', connectionName(id)), {
            value: id
          })
        );
      connectionSelects.add(connection);
      connection.value =
        fixedConnection || selected()?.connection || roleValues.main.connection;
      connection.hidden = !!fixedConnection;
      if (fixedConnection) connectionSelects.delete(connection);
      const status = this.el(doc, 'p', '', 'zra-model-browser-status');
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      const search = this.el(doc, 'input');
      search.type = 'search';
      search.placeholder = zraT('输入模型名称或 ID，例如 GLM 5.3 Flash');
      search.dataset.field = 'model-search';
      search.setAttribute('aria-label', zraT('搜索服务商模型'));
      const list = this.el(doc, 'div', undefined, 'zra-discovered-models');
      list.setAttribute('aria-label', zraT('服务商模型列表'));
      const controls = this.el(
        doc,
        'div',
        undefined,
        'zra-model-browser-actions'
      );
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
        apply.disabled = true;
        status.textContent = message || '';
        fetch.disabled = busy;
        fetch.textContent = zraT('获取模型');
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
        apply.disabled = true;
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
            result.notice,
            result.truncated ? zraT('列表已截断') : ''
          ]
            .filter(Boolean)
            .join(' · ');
          for (const model of available) {
            const label = this.el(
                doc,
                'label',
                undefined,
                'zra-discovered-model'
              ),
              input = this.el(doc, 'input');
            input.type = role === 'chat' ? 'checkbox' : 'radio';
            input.name = 'zra-picker-' + role;
            input.dataset.modelId = model.id;
            input.value = model.id;
            const existing = selected();
            input.checked =
              role !== 'chat' &&
              existing?.connection === cid &&
              existing?.model === model.id;
            const text = this.el(doc, 'span'),
              name = this.el(doc, 'strong', model.name || model.id),
              id = this.el(doc, 'small', model.id);
            text.append(name);
            if (model.name && model.name !== model.id) text.append(id);
            label.append(input, text);
            label.dataset.search = normalize(
              (model.name || '') + ' ' + model.id
            );
            label.title = model.id;
            list.append(label);
            input.addEventListener('change', () => {
              apply.disabled = ![...list.querySelectorAll('input')].some(
                (i) => i.checked
              );
            });
          }
          paintList();
          apply.disabled = ![...list.querySelectorAll('input')].some(
            (i) => i.checked
          );
        } catch (e) {
          if (serial === sequence)
            status.textContent =
              zraT('获取失败：') +
              zraT(e.message) +
              zraT(' 可重试，或在“管理模型”中手动添加。');
        } finally {
          if (serial === sequence) {
            loading = false;
            fetch.disabled = busy;
            fetch.textContent = zraT('重新获取');
          }
        }
      };
      const fetch = action(zraT('获取模型'), loadModels);
      fetch.dataset.action = 'fetch-models';
      const apply = action(
        role === 'chat' ? zraT('添加并测试所选模型') : zraT('使用此模型'),
        async () => {
          const selectedIDs = new Set(
            [...list.querySelectorAll('input')]
              .filter((i) => i.checked)
              .map((i) => i.value)
          );
          const choices = available.filter((m) => selectedIDs.has(m.id));
          if (!choices.length) return;
          await onChoose(connection.value, choices, status);
          box.hidden = !fixedConnection;
          clearSearchTimer();
          sequence++;
        }
      );
      apply.dataset.action = 'apply-model-selection';
      apply.disabled = true;
      const closePicker = () => {
        box.hidden = !fixedConnection;
        invalidate('');
      };
      const close = action(zraT('取消'), async () => closePicker());
      close.dataset.action = 'close-model-picker';
      close.hidden = !!fixedConnection;
      if (fixedConnection) {
        const query = this.el(doc, 'div', undefined, 'zra-model-query');
        const fieldLabel = this.el(doc, 'label', zraT('模型列表'));
        search.id = 'zra-model-search-' + fixedConnection;
        fieldLabel.htmlFor = search.id;
        apply.classList.add('zra-primary');
        query.append(search, fetch, apply);
        box.append(connection, fieldLabel, query, list, status);
      } else {
        toolbar.append(connection, fetch);
        controls.append(apply, close);
        box.append(toolbar, search, list, controls, status);
      }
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
          closePicker();
        }
      });
      const picker = {
        connection,
        fixed: !!fixedConnection,
        invalidate,
        open: () => {
          box.hidden = false;
          const existing = selected(),
            current = existing?.connection;
          if (
            current &&
            connections.has(current) &&
            connection.value !== current
          ) {
            connection.value = current;
            invalidate('');
          }
          for (const input of list.querySelectorAll('input'))
            input.checked =
              role !== 'chat' &&
              existing?.connection === connection.value &&
              existing?.model === input.value;
          apply.disabled = ![...list.querySelectorAll('input')].some(
            (i) => i.checked
          );
          if (!loaded) status.textContent = '';
          else paintList();
          search.focus();
        },
        box
      };
      pickers.add(picker);
      return picker;
    };
    const makeManual = (parent, role, onChoose, currentValue) => {
      const details = this.el(doc, 'details', undefined, 'zra-manual-model');
      details.dataset.manualModel = role;
      details.append(this.el(doc, 'summary', zraT('手动添加模型')));
      const grid = this.el(doc, 'div', undefined, 'zra-chat-model-grid'),
        connection = this.el(doc, 'select'),
        model = this.el(doc, 'input'),
        name = this.el(doc, 'input');
      connection.dataset.field = 'connection';
      model.dataset.field = 'model';
      name.dataset.field = 'name';
      for (const id of connections.keys())
        connection.append(
          Object.assign(this.el(doc, 'option', connectionName(id)), {
            value: id
          })
        );
      connectionSelects.add(connection);
      connection.value =
        currentValue()?.connection || roleValues.main.connection;
      model.placeholder = zraT('服务商提供的模型 ID');
      name.placeholder = zraT('可选');
      for (const [caption, input] of [
        [zraT('服务'), connection],
        [zraT('模型 ID'), model],
        [zraT('显示名称（可选）'), name]
      ]) {
        const label = this.el(doc, 'label', caption);
        label.append(input);
        grid.append(label);
      }
      const add = action(
        role === 'chat' ? zraT('添加并测试模型') : zraT('使用此模型'),
        async () => {
          if (!model.value.trim()) {
            model.focus();
            feedback.textContent = zraT('请填写模型 ID。');
            return;
          }
          await onChoose(
            connection.value,
            [
              {
                id: model.value.trim(),
                name: name.value.trim() || model.value.trim()
              }
            ],
            feedback
          );
          model.value = '';
          name.value = '';
          details.open = false;
        }
      );
      add.dataset.action =
        role === 'chat' ? 'add-chat-model' : 'apply-manual-role-model';
      details.append(grid, add);
      parent.append(details);
    };
    attachPicker = (id) => {
      const entry = connections.get(id);
      const picker = makePicker(
        entry.body,
        'chat',
        'chat',
        addAndTestChatModels,
        () => models.get(defaultId)?.get(),
        id
      );
      entry.chips.before(picker.box);
    };
    for (const id of connections.keys()) attachPicker(id);
    makeManual(manager, 'chat', addAndTestChatModels, () =>
      models.get(defaultId)?.get()
    );
    const advanced = this.el(
      doc,
      'section',
      undefined,
      'zra-processing-settings'
    );
    let vectorHeader;
    for (const [role, label, kind] of [
      ['rerank', zraT('文献召回精排'), 'rerank'],
      ['embedding', zraT('文献向量化'), 'embedding']
    ]) {
      const field = this.el(doc, 'fieldset');
      field.dataset.role = role;
      field.setAttribute('aria-label', label);
      const header = ZRASettingsUI.processingHeader(this, doc, label);
      const note = this.el(
        doc,
        'p',
        role === 'rerank'
          ? zraT('未配置时使用基础排序；选择的服务需提供精排接口。')
          : zraT(
              '未配置时使用关键词检索和正文阅读；已有向量索引时需保持模型一致。'
            ),
        'zra-note zra-processing-note'
      );
      field.append(header.head, note);
      const row = this.el(doc, 'div', undefined, 'zra-role-choice'),
        summary = this.el(doc, 'p', undefined, 'zra-role-model'),
        choose = action(zraT('选择模型'), async () => picker.open());
      choose.dataset.action = 'choose-role-model';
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
        header.head.append(rerankSwitch);
      } else vectorHeader = header;
      const paint = () => {
        const r = roleValues[role];
        summary.textContent = r.model
          ? this.modelName(r.model) + ' · ' + connectionName(r.connection)
          : zraT('未配置');
        summary.title = r.model;
        if (rerankSwitch) {
          const configured = !!data.roles.rerank?.model;
          const enabled = configured && this.settings.rerank_enabled !== false;
          rerankSwitch.setAttribute('aria-checked', String(enabled));
          header.state(
            zraT(configured ? (enabled ? '已启用' : '已暂停') : '未配置'),
            enabled
          );
        }
      };
      const onChoose = (connection, choices) => {
        roleValues[role] = { connection, model: choices[0].id };
        paint();
        result.textContent = label + zraT('已选择，保存后生效。');
        result.dataset.kind = '';
      };
      const test = action(zraT('保存并测试'), async () =>
        locked(async () => {
          await persist(result);
          result.textContent = zraT('正在测试') + label + '…';
          result.dataset.kind = 'pending';
          try {
            const r = await this.api(
              this.path('/settings/test/' + role),
              'POST'
            );
            result.textContent = r.ok
              ? label +
                zraT('连接成功') +
                (r.dimension ? ' · ' + r.dimension + zraT(' 维') : '')
              : label + zraT('测试未通过：') + zraT(r.error);
            result.dataset.kind = r.ok ? 'success' : 'error';
          } catch (e) {
            result.textContent = label + zraT('测试失败：') + zraT(e.message);
            result.dataset.kind = 'error';
          }
        }, result)
      );
      test.dataset.action = 'test-' + role;
      test.setAttribute('aria-label', zraT('保存并测试') + label);
      test.classList.add('zra-primary');
      row.append(summary, choose, test);
      field.append(row, result);
      advanced.append(field);
      const picker = makePicker(
        field,
        role,
        kind,
        onChoose,
        () => roleValues[role]
      );
      makeManual(field, role, onChoose, () => roleValues[role]);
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
      excludedConnection
    ) => {
      const selectedModels = [...models.entries()]
        .filter(([id]) => id !== excludedId)
        .map(([, entry]) => entry.get());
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
        connections: [...connections.values()]
          .map((e) => e.get())
          .filter((c) => c.provider && c.id !== excludedConnection),
        chat_models: selectedModels,
        roles: {
          ...roleValues,
          main: { connection: main.connection, model: main.model }
        }
      };
      const saved = await this.api(this.path('/settings'), 'PUT', payload);
      data = saved;
      this.settings = saved;
      for (const c of saved.connections) connections.get(c.id)?.update(c);
      for (const c of saved.chat_models) {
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
      const savedNotice =
        zraT('模型设置已保存') +
        (incomplete.length
          ? zraT('；使用前请补充：') + incomplete.join('；')
          : '');
      this.render();
      report(savedNotice, incomplete.length ? 'warning' : 'success', target);
    };
    const locked = async (fn, target = saveFeedback) => {
      if (busy) return;
      // A pending discovery must not repaint or enable new controls while a
      // settings save is committing a different connection configuration.
      for (const picker of pickers) {
        picker.invalidate('');
        picker.box.hidden = !picker.fixed;
      }
      busy = true;
      const controls = [services, modelSection, advanced, saveRow]
        .flatMap((p) => [...p.querySelectorAll('input,select,button')])
        .map((c) => [c, c.disabled]);
      controls.forEach(([c]) => {
        c.disabled = true;
      });
      try {
        await fn();
      } catch (e) {
        report(e.message, 'error', target);
      } finally {
        busy = false;
        controls.forEach(([c, disabled]) => {
          c.disabled = disabled;
        });
        for (const entry of models.values()) entry.paintCapacity();
      }
    };
    saveRow.append(saveFeedback);
    if (data.external_clients) {
      this.settings ??= data;
      this.settings.external_clients = data.external_clients;
      ZRAClientSettings.render(this, win, modelServices, rootURI);
    }
    return { processing: advanced, vectorHeader, persist };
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
            await form.persist();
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
    const ocr = this.el(doc, 'fieldset', undefined, 'zra-ocr-settings');
    const ocrTitle = zraT('文献 OCR');
    ocr.dataset.role = 'ocr';
    ocr.setAttribute('aria-label', ocrTitle);
    const header = ZRASettingsUI.processingHeader(this, doc, ocrTitle);
    ocr.append(header.head);
    form.processing.append(ocr);
    const modes = this.el(doc, 'div', undefined, 'zra-ocr-modes');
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
    const controls = this.el(doc, 'div', undefined, 'zra-ocr-controls');
    controls.append(modes);
    header.head.append(controls);
    const cloud = this.el(doc, 'div', undefined, 'zra-mineru-settings');
    ocr.append(cloud);
    const secret = ZRASettingsUI.secretField(this, doc, 'zra-mineru-key');
    const key = secret.input;
    key.dataset.field = 'mineru-key';
    const keyLabel = this.el(doc, 'label', 'MinerU API Key');
    keyLabel.htmlFor = key.id;
    const keyState = this.el(
      doc,
      'span',
      zraT('密钥已保存'),
      'zra-settings-badge'
    );
    keyState.setAttribute('role', 'status');
    const keyTitle = this.el(doc, 'div', undefined, 'zra-card-heading');
    keyTitle.append(keyLabel, keyState);
    const getKey = action(zraT('获取 API Key'), async () =>
      Zotero.launchURL('https://mineru.net/apiManage')
    );
    getKey.classList.add('zra-text-action');
    getKey.append(this.el(doc, 'span', '↗'));
    getKey.lastElementChild.setAttribute('aria-hidden', 'true');
    const keyHeader = this.el(doc, 'div', undefined, 'zra-section-header');
    keyHeader.append(keyTitle, getKey);
    const session = ZRASettingsUI.toggle(
      this,
      doc,
      zraT('仅本次后端会话保存'),
      true
    );
    session.input.checked = this.settings.mineru?.key_storage === 'session';
    const saveKey = async (clear = false) => {
      this.settings.mineru = await this.api(
        this.path('/settings/mineru'),
        'PUT',
        {
          api_key: clear ? '' : key.value,
          session_only: session.input.checked,
          clear
        }
      );
      key.value = '';
      key.type = 'password';
      session.input.checked = this.settings.mineru.key_storage === 'session';
    };
    const reveal = action('', async () => {
      if (!key.value) return;
      key.type = key.type === 'password' ? 'text' : 'password';
      paintKey();
    });
    reveal.classList.add('zra-secret-eye');
    reveal.dataset.action = 'reveal-mineru-key';
    const clear = action('×', async () => {
      if (key.value) {
        key.value = '';
        key.type = 'password';
        paintKey();
        key.focus();
      } else if (
        this.confirmProcessing(
          zraT('清除已保存的 MinerU Key'),
          zraT('清除密钥后，正在运行的云端 OCR 将暂停。')
        )
      ) {
        await locked(() => saveKey(true));
      }
    });
    clear.dataset.action = 'clear-mineru-key';
    const paintKey = () => {
      const saved = !!this.settings.mineru?.has_key;
      keyState.hidden = !saved;
      secret.setSaved(saved);
      reveal.hidden = !key.value;
      reveal.title = zraT(
        key.type === 'password' ? '显示输入的密钥' : '隐藏输入的密钥'
      );
      reveal.setAttribute('aria-label', reveal.title);
      clear.hidden = !key.value && !saved;
      clear.title = zraT(key.value ? '清除输入' : '清除已保存的 MinerU Key');
      clear.setAttribute('aria-label', clear.title);
    };
    key.addEventListener('input', () => {
      if (!key.value) key.type = 'password';
      paintKey();
    });
    const keyActions = this.el(doc, 'div', undefined, 'zra-secret-actions');
    keyActions.append(reveal, clear);
    secret.field.append(keyActions);
    const save = action(zraT('保存密钥'), () => locked(saveKey));
    save.dataset.action = 'save-mineru';
    save.classList.add('zra-primary');
    const footer = this.el(doc, 'div', undefined, 'zra-key-actions');
    footer.append(session.label, save);
    cloud.append(
      keyHeader,
      secret.field,
      footer,
      this.el(
        doc,
        'p',
        zraT(
          '启动后仅将需要识别或解析表格的页面上传至 MinerU。保存密钥和切换选项不会启动 OCR。'
        ),
        'zra-note'
      )
    );
    const status = this.el(doc, 'p', '', 'zra-settings-result');
    status.dataset.status = 'ocr';
    status.setAttribute('role', 'status');
    const toggle = ZRASettingsUI.switchButton(this, doc, action, ocrTitle, () =>
      locked(async () => {
        const paused = q.ocr_paused !== false || q.ocr_mode !== selected;
        if (paused) {
          if (selected === 'cloud') {
            if (key.value.trim()) await saveKey();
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
    controls.append(toggle);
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
      form.vectorHeader.state(
        zraT(q.vector_paused ? '已暂停' : '运行中') +
          (q.vector_paused && q.vector_inflight
            ? zraT('（已发送的请求正在收尾）')
            : ''),
        !q.vector_paused
      );
      cloud.hidden = selected !== 'cloud';
      const active = q.ocr_paused === false && q.ocr_mode === selected;
      toggle.setAttribute('aria-checked', String(active));
      header.state(
        q.ocr_paused !== false
          ? zraT('已暂停（保留文字层提取）')
          : zraT('运行中 · {0}', modeNames[q.ocr_mode]),
        q.ocr_paused === false
      );
      status.textContent = q.ocr_reason ? zraT(q.ocr_reason) : '';
      paintKey();
    };
    const locked = async (fn) => {
      if (busy) return;
      busy = true;
      const buttons = [
        vector,
        ...ocr.querySelectorAll('button,input'),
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
        : this.lifecycleLost
          ? zraT('本地组件连接失败。')
          : zraT(this.runtimeNotice) ||
            zraT('运行组件会自动准备。连接后可配置模型。')
    );
    connectionStatus.dataset.status = 'runtime';
    connectionStatus.setAttribute('role', 'status');
    this.runtimeFeedback = connectionStatus;
    const reconnect = this.button(doc, '↻', async () => {
      if (reconnect.disabled) return;
      reconnect.disabled = true;
      try {
        if (connectionRow.dataset.connected === 'true') {
          await this.probeBackend();
          return;
        }
        this.setPref('launchConsent', true);
        await this.connect(true);
        if (root.contains(connectionStatus))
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
      ...(this.base && this.settings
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
    const language = this.el(doc, 'div', undefined, 'zra-language-options');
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
    if (!this.base || !this.settings) {
      this.connectionTask
        ?.then(() => {
          if (
            !this.destroyed &&
            root.isConnected &&
            root.contains(connectionStatus) &&
            this.settings
          )
            return this.renderSettings(win, root);
        })
        .catch(() => {});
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
      const heading = this.el(doc, 'h3', 'TinyFish');
      heading.id = 'zra-tinyfish-title';
      online.setAttribute('aria-labelledby', heading.id);
      const badge = this.el(
        doc,
        'span',
        zraT('Key 已保存'),
        'zra-settings-badge'
      );
      const title = this.el(doc, 'div', undefined, 'zra-card-heading');
      title.append(heading, badge);
      const getKey = action(zraT('获取 API Key'), async () =>
        Zotero.launchURL('https://agent.tinyfish.ai/api-keys')
      );
      getKey.classList.add('zra-text-action');
      getKey.append(this.el(doc, 'span', '↗'));
      getKey.lastElementChild.setAttribute('aria-hidden', 'true');
      const top = this.el(doc, 'div', undefined, 'zra-section-header');
      const enabled = ZRASettingsUI.switchButton(
        this,
        doc,
        action,
        zraT('启用 TinyFish'),
        () => {}
      );
      enabled.dataset.action = 'toggle-tinyfish';
      top.append(title, enabled);
      online.append(top);
      const secret = ZRASettingsUI.secretField(this, doc, 'zra-tinyfish-key');
      const key = secret.input;
      const keyLabel = this.el(doc, 'label', 'TinyFish API Key');
      keyLabel.htmlFor = key.id;
      const keyHeader = this.el(doc, 'div', undefined, 'zra-section-header');
      keyHeader.append(keyLabel, getKey);
      online.append(keyHeader, secret.field);
      const status = this.el(doc, 'p', undefined, 'zra-note');
      status.setAttribute('role', 'status');
      status.dataset.tinyfishStatus = '';
      const update = () => {
        badge.hidden = !this.settings.tinyfish.has_key;
        secret.setSaved(this.settings.tinyfish.has_key);
        enabled.setAttribute(
          'aria-checked',
          String(this.settings.tinyfish.enabled !== false)
        );
        status.textContent = '';
      };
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
          status.textContent = zraT(e.message);
        } finally {
          enabled.disabled = false;
        }
      });
      const footer = this.el(doc, 'div', undefined, 'zra-key-actions');
      const session = ZRASettingsUI.toggle(
        this,
        doc,
        zraT('仅本次后端会话保存'),
        true
      );
      session.input.checked = this.settings.tinyfish.key_storage === 'session';
      footer.append(session.label);
      const testConnection = async () => {
        status.textContent = zraT(
          'Key 已保存，正在检测 TinyFish Search 和 Fetch…'
        );
        try {
          const result = await this.api(
            this.path('/settings/test/tinyfish'),
            'POST'
          );
          status.textContent = result.ok
            ? zraT('连接成功：Search 和 Fetch 均可用。')
            : zraT('Key 已保存，连接检测未通过：') +
              Object.entries(result.services)
                .filter(([, r]) => !r.ok)
                .map(([name, r]) => name + '：' + zraT(r.error))
                .join('；') +
              zraT('。可再次点击“保存并测试”。');
        } catch (e) {
          status.textContent =
            zraT('Key 已保存，连接检测未完成：') +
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
      const save = action(zraT('保存并测试'), async () =>
        locked(async () => {
          try {
            if (!key.value.trim()) {
              if (this.settings.tinyfish.has_key) await testConnection();
              else status.textContent = zraT('请先填写 TinyFish API Key。');
              return;
            }
            this.settings.tinyfish = await this.api(
              this.path('/settings/tinyfish'),
              'PUT',
              {
                api_key: key.value,
                session_only: session.input.checked
              }
            );
            key.value = '';
            update();
            this.render();
            if (this.settings.tinyfish.has_key) await testConnection();
          } catch (e) {
            status.textContent = zraT('保存未完成：') + zraT(e.message);
          }
        })
      );
      save.dataset.action = 'save-tinyfish';
      save.classList.add('zra-primary');
      footer.append(save);
      online.append(footer, status);
      onlineSection.append(online);
    }
    const browserPanel = this.el(
      doc,
      'section',
      undefined,
      'zra-online-subsection zra-browser-settings'
    );
    browserPanel.append(this.el(doc, 'h3', zraT('浏览器插件')));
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
      const note = this.el(
        doc,
        'p',
        store.description,
        'zra-note zra-browser-store-note'
      );
      note.id = 'zra-browser-store-note-' + store.icon;
      button.setAttribute('aria-describedby', note.id);
      text.append(note);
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
