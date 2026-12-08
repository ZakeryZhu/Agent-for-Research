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
      !v.onlineSearch.disabled
    );
    const choice = {
      session: 'chrome-session',
      tab: 21,
      label: 'Chrome · 知网检索'
    };
    a.setPref('browserChoice', JSON.stringify(choice));
    a.setPref('onlineSearchEnabled', true);
    a.render();
    check(
      'Online switch persists and legacy choice is ignored',
      !v.onlineSearch.disabled && v.onlineSearch.checked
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
    const sending = a.send('Synthetic browser routing', true);
    a.setPref(
      'browserChoice',
      JSON.stringify({ session: 'edge-session', tab: 32, label: 'Edge · WoS' })
    );
    gate.resolve(await savedSelection.call(a));
    await sending;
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
      a.getPref('onlineSearchEnabled', false) === true
    );
    a.browserSessions = a.browserSessions.filter((s) => s.browser === 'Edge');
    a.render();
    check(
      'Edge-only connection works without selecting a browser',
      !v.onlineSearch.disabled
    );
    a.browserSessions[0].tabs = [];
    a.render();
    check(
      'Connected browser with no open website can start online research',
      !v.onlineSearch.disabled
    );
    a.browserSessions = [];
    a.render();
    check(
      'Disconnected browser does not leave stale manual choice',
      v.onlineSearch.disabled
    );
    await a.send('Synthetic offline routing', false);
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
    for (const panel of root.querySelectorAll(
      ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
    ))
      panel.open = true;
    const panel = root.querySelector('.zra-browser-settings');
    const prepare = panel.querySelector(
        '[data-action="prepare-browser-extension"]'
      ),
      refresh = panel.querySelector(
        '[data-action="refresh-browser-connection"]'
      );
    const installStatus = panel.querySelector(
        '[data-status="browser-install"]'
      ),
      folder = panel.querySelector('[data-status="browser-folder"]');
    check(
      'Full installation guide is visible before preparing files',
      panel.querySelectorAll('ol > li').length === 5 &&
        panel.textContent.includes('管理扩展程序') &&
        panel.textContent.includes('加载未打包的扩展程序') &&
        panel.textContent.includes('第 1 步准备按钮刚刚打开')
    );
    const realAPI = a.api,
      realReveal = Zotero.File.reveal,
      realCopy = a.copyText;
    let revealed = [],
      copied = [],
      prepareCalls = 0,
      failPrepare = false,
      failReveal = false;
    const copyFolder = panel.querySelector(
      '[data-action="copy-browser-extension-path"]'
    );
    check(
      'Copy-folder action starts disabled until a real path is prepared',
      copyFolder && copyFolder.disabled
    );
    let folderPath =
      '/Applications/Agent for Research.app/Contents/Resources/browser-extension';
    try {
      a.api = async function (path, ...args) {
        if (path === '/v1/browser/install') {
          prepareCalls++;
          if (failPrepare) throw new Error('Synthetic prepare failure');
          return { extension_path: folderPath };
        }
        if (path === '/v1/browser')
          return {
            sessions: [{ id: 'guide-chrome', browser: 'Chrome', tabs: [] }]
          };
        return realAPI.call(a, path, ...args);
      };
      Zotero.File.reveal = async (path) => {
        if (failReveal) throw new Error('Synthetic folder failure');
        revealed.push(path);
      };
      a.copyText = async (text) => copied.push(text);
      const click = async (node) => {
        node.scrollIntoView({ block: 'center' });
        await sleep(70);
        const b = node.getBoundingClientRect();
        win.windowUtils.sendMouseEvent(
          'mousedown',
          b.x + b.width / 2,
          b.y + b.height / 2,
          0,
          1,
          0
        );
        win.windowUtils.sendMouseEvent(
          'mouseup',
          b.x + b.width / 2,
          b.y + b.height / 2,
          0,
          1,
          0
        );
      };
      const prepareAndWait = async () => {
        const before = prepareCalls;
        await click(prepare);
        await wait(() => prepareCalls > before && !prepare.disabled);
      };
      await prepareAndWait();
      check(
        'Mac folder reveal receives exactly the returned installation path',
        revealed.at(-1) === folderPath &&
          folder.textContent.endsWith(folderPath) &&
          installStatus.dataset.kind === 'success'
      );
      await click(refresh);
      await wait(() =>
        panel
          .querySelector('[data-status="browser"]')
          .textContent.includes('Chrome：已连接')
      );
      check(
        'Refreshing connection preserves installation folder and guide',
        folder.textContent.endsWith(folderPath) &&
          panel.querySelectorAll('ol > li').length === 5
      );
      folderPath =
        'C:\\Users\\Test User\\Agent for Research\\browser-extension';
      await prepareAndWait();
      check(
        'Windows folder path is displayed and revealed without guessing a translated folder',
        revealed.at(-1) === folderPath &&
          folder.textContent.endsWith(folderPath)
      );
      await click(copyFolder);
      check(
        'Copy-folder action uses the exact stable visible folder',
        copied.at(-1) === folderPath
      );
      failPrepare = true;
      const beforeReveal = revealed.length;
      await prepareAndWait();
      check(
        'Preparation failure clears stale folder and never reports it opened',
        folder.textContent === '' &&
          installStatus.dataset.kind === 'error' &&
          revealed.length === beforeReveal &&
          installStatus.textContent.includes('准备未完成')
      );
      check(
        'Failed preparation also disables copying stale paths',
        copyFolder.disabled
      );
      failPrepare = false;
      failReveal = true;
      await prepareAndWait();
      check(
        'Folder-opening failure preserves exact path with manual recovery instructions',
        folder.textContent.endsWith(folderPath) &&
          installStatus.dataset.kind === 'error' &&
          installStatus.textContent.includes('未能打开文件夹')
      );
      failReveal = false;
      folderPath =
        '/Applications/Agent for Research.app/Contents/Resources/browser-extension';
      await prepareAndWait();
      check(
        'Retry recovers and reopens the current canonical folder',
        installStatus.dataset.kind === 'success' &&
          revealed.at(-1) === folderPath
      );
      for (const width of [320, 700]) {
        root.style.width = width + 'px';
        panel.scrollIntoView({ block: 'start' });
        await sleep(100);
        check(
          'Installation guide and long path fit width ' + width,
          panel.scrollWidth <= panel.clientWidth + 1
        );
      }
      panel.scrollIntoView({ block: 'start' });
      await sleep(100);
      const b = root.getBoundingClientRect(),
        canvas = win.document.createElementNS(
          'http://www.w3.org/1999/xhtml',
          'canvas'
        );
      canvas.width = Math.ceil(b.width);
      canvas.height = Math.ceil(b.height);
      canvas
        .getContext('2d')
        .drawWindow(win, b.x, b.y, canvas.width, canvas.height, 'white');
      await IOUtils.write(
        PathUtils.join(dir, 'browser-install-guide.png'),
        Uint8Array.from(
          atob(canvas.toDataURL('image/png').split(',')[1]),
          (x) => x.charCodeAt(0)
        )
      );
    } finally {
      a.api = realAPI;
      Zotero.File.reveal = realReveal;
      a.copyText = realCopy;
      root.remove();
    }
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
