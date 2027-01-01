/* exported startup, shutdown, install, uninstall */
// Do not block Zotero from starting the application plugin when add-on order differs.
function startup() {
  void runChecks();
}
async function runChecks() {
  const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment),
    dir = env.get('ZRA_UI_TEST_DIR');
  if (!dir) return;
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'browser-progress.txt'),
    'waiting for Zotero initialization'
  );
  await Zotero.initializationPromise;
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'browser-progress.txt'),
    'Zotero initialized: ' + Zotero.DataDirectory.dir
  );
  if (
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
    (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { checks: [], phase: 'init' };
  async function wait(fn) {
    for (let i = 0; i < 200; i++) {
      if (fn()) return;
      await sleep(60);
    }
    throw Error('Timeout');
  }
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  const fixture = async (path) => {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path);
    return r.json();
  };
  try {
    await wait(() => Zotero.ZRA);
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'browser-progress.txt'),
      'connecting fixture'
    );
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const v = a.views.get(win);
    const available = () => v.onlineSearch.hasAttribute('aria-pressed');
    const pressed = () =>
      v.onlineSearch.getAttribute('aria-pressed') === 'true';
    const submit = (text) => {
      v.input.value = text;
      v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
      v.send.click();
    };
    const originalBrowserAPI = a.api;
    let liveBrowserSessions = null,
      browserUnavailable = false,
      browserReads = 0;
    a.api = async function (path, ...args) {
      if (path === '/v1/browser') {
        browserReads++;
        if (browserUnavailable) throw Error('Synthetic backend restart');
        return { sessions: liveBrowserSessions ?? a.browserSessions };
      }
      return originalBrowserAPI.call(a, path, ...args);
    };

    a.browserSessions = [
      {
        id: 'chrome-session',
        browser: 'Chrome',
        tabs: [
          { id: 21, title: '知网旧检索词', url: 'https://kns.cnki.net/search' }
        ]
      },
      {
        id: 'edge-session',
        browser: 'Edge',
        tabs: [
          {
            id: 32,
            title: 'rhetoric旧检索词',
            url: 'https://www.webofscience.com/wos/woscc/smart-search'
          }
        ]
      }
    ];
    a.settings.tinyfish.has_key = false;
    a.setPref('browserChoice', 'null');
    a.render();
    check(
      'Connected websites enable online search without a cloud key',
      available() && !v.onlineSearch.disabled
    );
    const choice = {
      session: 'chrome-session',
      tab: 21,
      label: 'Chrome · 知网检索'
    };
    a.setPref('browserChoice', JSON.stringify(choice));
    a.setPref('onlineSearchEnabled', true);
    a.render();
    check('Legacy global opt-in is not applied to chats', !pressed());
    v.onlineSearch.click();
    await wait(pressed);
    a.expandFrom(win);
    await wait(
      () =>
        a.views.get(a.expanded)?.onlineSearch?.getAttribute('aria-pressed') ===
        'true'
    );
    const other = a.views.get(a.expanded).onlineSearch;
    other.click();
    await wait(() => !pressed());
    v.onlineSearch.click();
    await wait(() => other.getAttribute('aria-pressed') === 'true');
    check('Both windows reflect changes to the current chat', pressed());
    a.expanded.close();
    await wait(() => !a.expanded);
    await a.newConversation();
    check('New conversations default to offline', available() && !pressed());
    const newId = a.conversation;
    v.onlineSearch.click();
    await wait(pressed);
    await a.load('history-2');
    check('Other chats remain offline', !pressed());
    await a.deleteConversation(newId);
    check(
      'Removed chat preference is cleared',
      !a.getPref(a.webSearchPref(newId), false)
    );
    await a.load('history-1');
    check(
      'The original conversation restores web search',
      !v.onlineSearch.disabled && pressed()
    );
    a.browserSessions[0].tabs[0].title = '阎连科检索结果';
    a.render();
    check(
      'Composer has no engine/tab picker or old query title',
      !v.composer.querySelector('.zra-browser-select') &&
        !v.composer.textContent.includes('旧检索词') &&
        !v.composer.textContent.includes('阎连科检索结果')
    );
    const savedSelection = a.selection,
      gate = {};
    gate.promise = new Promise((r) => (gate.resolve = r));
    a.selection = () => gate.promise;
    submit('Synthetic browser routing');
    await wait(() => a.submitting);
    check('Globe is locked during submission', v.onlineSearch.disabled);
    a.setPref(
      'browserChoice',
      JSON.stringify({ session: 'edge-session', tab: 32, label: 'Edge · WoS' })
    );
    gate.resolve(await savedSelection.call(a));
    await wait(() => a.active && !a.submitting);
    const state = await fixture('state'),
      body = state.requests
        .filter((r) => r.path.endsWith('/tasks') && r.method === 'POST')
        .at(-1).body;
    check(
      'Online request asks backend to route by question',
      body.online_search === true &&
        !('browser_session' in body) &&
        !('browser_tab' in body)
    );
    a.render();
    check('Online switch disabled during task', v.onlineSearch.disabled);
    await a.stopCurrent();
    await wait(() => !a.active);
    a.selection = savedSelection;
    check(
      'Online choice persists after stop',
      a.webSearchEnabled() && pressed()
    );
    a.browserSessions = a.browserSessions.filter((s) => s.browser === 'Edge');
    a.render();
    check(
      'Edge-only connection works without selecting a browser',
      pressed() && !v.onlineSearch.disabled
    );
    a.browserSessions[0].tabs = [];
    a.render();
    check(
      'Connected browser with no open website can start online research',
      pressed() && !v.onlineSearch.disabled
    );
    a.browserSessions = [];
    a.render();
    check(
      'Disconnected globe becomes a settings shortcut',
      !available() && !v.onlineSearch.disabled && a.webSearchEnabled()
    );
    const open = Zotero.Utilities.Internal.openPreferences;
    let prefs;
    try {
      Zotero.Utilities.Internal.openPreferences = function (...args) {
        prefs = open.apply(this, args);
        return prefs;
      };
      v.onlineSearch.click();
      await wait(
        () =>
          prefs?.document
            .getElementById('zra-tab-online')
            ?.getAttribute('aria-selected') === 'true'
      );
      check(
        'Globe opens Web search directly in a new settings window',
        a.webSearchEnabled() && !available()
      );
    } finally {
      Zotero.Utilities.Internal.openPreferences = open;
      prefs?.close();
    }
    submit('Synthetic offline routing');
    await wait(() => a.active && !a.submitting);
    const offline = (await fixture('state')).requests
      .filter((r) => r.path.endsWith('/tasks') && r.method === 'POST')
      .at(-1).body;
    check(
      'Online off never sends a saved browser',
      offline.online_search === false &&
        !('browser_session' in offline) &&
        !('browser_tab' in offline)
    );
    await a.stopCurrent();
    await wait(() => !a.active);
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:20px;top:20px;width:700px;height:750px;max-height:88vh;overflow:auto;background:white;z-index:2147483647;padding:18px;border:1px solid #ced5dc;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    root.querySelector('[data-settings-tab=online]').click();
    await new Promise((resolve) => win.setTimeout(resolve, 100));
    const panel = root.querySelector('.zra-browser-settings');

    check(
      'Browser settings group instructions in one tooltip and preserve distinct browser buttons',
      panel.querySelectorAll('h3').length === 1 &&
        panel.querySelectorAll('.zra-browser-stores button').length === 2 &&
        !panel.querySelector(
          'details,ol,[data-action="refresh-browser-connection"]'
        ) &&
        panel.querySelectorAll('.zra-browser-stores [role=switch]').length ===
          2 &&
        panel.querySelector('[role=tooltip]').hidden &&
        panel.querySelector('[role=tooltip]').textContent.includes('Chrome') &&
        !panel.querySelector('.zra-browser-store-note')
    );
    a.settings.tinyfish.has_key = false;
    a.browserSessions = [];
    a.render();
    liveBrowserSessions = [{ id: 'new-chrome', browser: 'Chrome', tabs: [] }];
    const beforeReads = browserReads;
    await wait(available);
    check(
      'Authorization is detected automatically without refresh, hover or settings interaction',
      browserReads > beforeReads &&
        a.browserSessions[0].browser === 'Chrome' &&
        pressed()
    );
    v.onlineSearch.click();
    await wait(() => !pressed());
    liveBrowserSessions = [];
    await wait(() => !available());
    check(
      'Browser disconnect automatically clears readiness',
      !a.onlineReady()
    );
    liveBrowserSessions = [{ id: 'new-edge', browser: 'Edge', tabs: [] }];
    const focusReads = browserReads;
    win.dispatchEvent(new win.Event('focus'));
    await wait(() => browserReads > focusReads && available());
    check(
      'Returning to Zotero immediately detects Edge authorization',
      a.browserSessions[0].browser === 'Edge' && !pressed()
    );
    browserUnavailable = true;
    win.dispatchEvent(new win.Event('focus'));
    await wait(() => !available());
    check(
      'Backend failure does not leave a stale connected browser',
      a.browserSessions.length === 0
    );
    browserUnavailable = false;
    win.dispatchEvent(new win.Event('focus'));
    await wait(available);
    check(
      'Backend recovery automatically restores browser availability',
      a.onlineReady()
    );
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      panel.scrollIntoView({ block: 'start' });
      await sleep(100);
      check(
        'Simple browser settings fit width ' + width,
        panel.scrollWidth <= panel.clientWidth + 1
      );
    }
    root.remove();
    a.api = originalBrowserAPI;
    const b = v.box.getBoundingClientRect(),
      c = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    c.width = b.width;
    c.height = b.height;
    c.getContext('2d').drawWindow(
      win,
      b.x + win.scrollX,
      b.y + win.scrollY,
      c.width,
      c.height,
      'white'
    );
    await IOUtils.write(
      PathUtils.join(dir, 'browser-ui.png'),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'report.json'),
    JSON.stringify(report, null, 2)
  );
  win.setTimeout(
    () => Services.startup.quit(Components.interfaces.nsIAppStartup.eForceQuit),
    300
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
