/* exported startup, shutdown, install, uninstall */
/* Model-menu layout regression in a fresh, synthetic Zotero profile only. */
function startup() {
  void runChecks().catch((error) => {
    Zotero.logError(error);
  });
}
async function runChecks() {
  const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment),
    dir = env.get('ZRA_UI_TEST_DIR');
  if (!dir) return;
  await Zotero.initializationPromise;
  if (
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
    (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms));
  const report = { checks: [], geometry: [], phase: 'init' };
  async function wait(fn, label) {
    report.phase = label;
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'progress.json'),
      JSON.stringify(report)
    );
    for (let i = 0; i < 250; i++) {
      if (fn()) return;
      await sleep(60);
    }
    throw Error('Timeout ' + label);
  }
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  const frame = () =>
    new Promise((resolve) => {
      // Hidden native test windows may stop delivering animation frames.
      const timer = win.setTimeout(resolve, 100);
      win.requestAnimationFrame(() =>
        win.requestAnimationFrame(() => {
          win.clearTimeout(timer);
          resolve();
        })
      );
    });
  async function click(node) {
    node.scrollIntoView({ block: 'nearest' });
    await frame();
    const b = node.getBoundingClientRect();
    if (!b.width || !b.height) throw Error('Hidden pointer target');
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
    await frame();
  }
  async function key(node, value) {
    node.focus();
    await frame();
    const tip = Components.classes[
      '@mozilla.org/text-input-processor;1'
    ].createInstance(Components.interfaces.nsITextInputProcessor);
    if (!tip.beginInputTransactionForTests(win))
      throw Error('Native keyboard unavailable');
    tip.keydown(new win.KeyboardEvent('keydown', { key: value, code: value }));
    tip.keyup(new win.KeyboardEvent('keyup', { key: value, code: value }));
    await frame();
  }

  try {
    win.document.title = 'ZRA isolated typed model search';
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    const label = (zh, en) => (a.uiLocale().startsWith('en') ? en : zh);
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const data = JSON.parse(JSON.stringify(a.settings));
    for (const id of ['search-a', 'search-b'])
      data.connections.push({
        id,
        name: id,
        provider: 'openai_compatible',
        base_url: 'https://' + id + '.example.invalid/v1',
        api_key: 'synthetic-' + id
      });
    a.settings = await a.api(a.path('/settings'), 'PUT', data);
    const original = JSON.stringify(a.settings),
      root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:24px;top:24px;width:700px;height:720px;max-height:85vh;overflow:auto;background:white;z-index:2147483647;padding:18px;border:1px solid #ced5dc;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    root.querySelector('[data-settings-tab=models]').click();
    await new Promise((resolve) => win.setTimeout(resolve, 100));
    const fx = async (path, body) => {
      const r = await win.fetch(
        env.get('ZRA_UI_FIXTURE') + '/fixture/' + path,
        {
          method: body ? 'POST' : 'GET',
          headers: { 'Content-Type': 'application/json' },
          body: body ? JSON.stringify(body) : undefined
        }
      );
      return r.json();
    };
    const req = async () =>
      (await fx('state')).requests.filter((r) =>
        r.path.endsWith('/settings/models')
      );
    const service = root.querySelector('[data-connection-id=search-a]'),
      picker = service.querySelector('[data-picker-for=chat]'),
      search = picker.querySelector('[data-field=model-search]'),
      connection = picker.querySelector('[data-field=connection]'),
      fetch = service.querySelector('[data-action=fetch-models]');
    service.open = true;
    const type = (value) => {
      search.value = value;
      search.dispatchEvent(new win.Event('input', { bubbles: true }));
    };
    const change = () => {
      const credential = service.querySelector('[data-field=api_key]');
      credential.value += 'x';
      credential.dispatchEvent(new win.Event('input', { bubbles: true }));
    };
    const shown = (id) => {
      const el = picker.querySelector('[data-model-id="' + id + '"]');
      const b = el?.getBoundingClientRect();
      return !!b && b.width > 0 && b.height > 0;
    };
    async function requests(n) {
      report.phase = 'request count ' + n;
      await IOUtils.writeUTF8(
        PathUtils.join(dir, 'progress.json'),
        JSON.stringify(report)
      );
      for (let i = 0; i < 120; i++) {
        if ((await req()).length >= n) return;
        await sleep(25);
      }
      throw Error('request count ' + n);
    }
    const base = (await req()).length;
    check(
      'Model discovery is bound to its API connection',
      connection.hidden &&
        connection.value === 'search-a' &&
        win.getComputedStyle(connection).display === 'none'
    );
    check(
      'Search is visible and usable before fetching',
      !search.hidden &&
        !search.disabled &&
        search.placeholder.includes(label('模型名称', 'model name'))
    );
    check(
      'Opening empty picker sends no requests',
      (await req()).length === base
    );
    type('S');
    type('SHARED');
    type('Shared chat');
    await requests(base + 1);
    await wait(() => shown('shared-chat') && !fetch.disabled, 'typed results');
    check(
      'Typing without Fetch loads once and matches name plus ID across spaces',
      !shown('compact-chat') &&
        search.value === 'Shared chat' &&
        (await req()).length === base + 1
    );
    type('COMPACT');
    check(
      'Subsequent name search filters loaded list without network',
      shown('compact-chat') &&
        !shown('shared-chat') &&
        (await req()).length === base + 1
    );
    type('does-not-exist');
    check(
      'No match gives explicit fallback',
      picker.textContent.includes(label('没有匹配项', 'No matches')) &&
        !shown('compact-chat') &&
        !shown('shared-chat')
    );
    type('');
    check(
      'Clearing query displays all loaded models',
      shown('compact-chat') && shown('shared-chat')
    );
    type('shared');
    await click(picker.querySelector('[data-model-id=shared-chat]'));
    type('compact');
    await click(picker.querySelector('[data-model-id=compact-chat]'));
    type('');
    check(
      'Changing search preserves checked models',
      [...picker.querySelectorAll('[data-model-id]')].every((i) => i.checked)
    );
    type('');
    change();
    type('shared');
    await key(search, 'Escape');
    await sleep(550);
    check(
      'Escape before debounce suppresses network',
      (await req()).length === base + 1
    );
    type('');
    change();
    search.dispatchEvent(
      new win.CompositionEvent('compositionstart', { bubbles: true })
    );
    type('Shared');
    await sleep(550);
    check(
      'IME composition does not fetch incomplete query',
      (await req()).length === base + 1
    );
    search.dispatchEvent(
      new win.CompositionEvent('compositionend', { bubbles: true })
    );
    await requests(base + 2);
    await wait(
      () => shown('shared-chat') && !fetch.disabled,
      'composition results'
    );
    check(
      'Committed composition triggers one fetch',
      (await req()).length === base + 2
    );
    type('');
    change();
    await fx('models-delay', { connection: 'search-a', milliseconds: 700 });
    type('Shared');
    await requests(base + 3);
    type('Compact Research');
    await wait(() => shown('compact-chat') && !fetch.disabled, 'latest query');
    check(
      'Typing during request preserves latest query without extra fetch',
      search.value === 'Compact Research' &&
        !shown('shared-chat') &&
        (await req()).length === base + 3
    );
    type('');
    change();
    type('shared');
    await requests(base + 4);
    change();
    type('shared');
    await requests(base + 5);
    await wait(() => shown('shared-chat') && !fetch.disabled, 'new connection');
    await sleep(750);
    check(
      'Changing credentials discards prior late response and uses the latest configuration',
      (await req()).at(-1).body.connection.api_key ===
        service.querySelector('[data-field=api_key]').value &&
        connection.value === 'search-a' &&
        shown('shared-chat')
    );
    type('');
    change();
    type('shared');
    await requests(base + 6);
    await key(search, 'Escape');
    await sleep(750);
    check(
      'Escape discards an in-flight result and keeps the inline picker visible',
      !picker.hidden && !picker.querySelector('[data-model-id]')
    );
    await fx('models-delay', { connection: 'search-a', milliseconds: 0 });
    type('');
    change();
    type('compact');
    await key(search, 'Enter');
    await requests(base + 7);
    await wait(() => shown('compact-chat') && !fetch.disabled, 'enter results');
    check(
      'Enter immediately searches without submitting settings',
      (await req()).length === base + 7 &&
        JSON.stringify(a.settings) === original
    );
    type('');
    change();
    await fx('models-failure', { connection: 'search-a' });
    type('shared');
    await requests(base + 8);
    await wait(
      () =>
        picker.textContent.includes(label('获取失败', 'Fetch failed')) &&
        !fetch.disabled,
      'failure'
    );
    check(
      'Failure leaves editable query and manual fallback',
      !search.disabled &&
        !search.hidden &&
        !!root.querySelector('[data-manual-model=chat]')
    );
    await fx('models-failure', { connection: 'search-a', failed: false });
    type('');
    change();
    type('shared');
    await requests(base + 9);
    await wait(
      () => shown('shared-chat') && !fetch.disabled,
      'recover after a transient failure'
    );
    check('Retry after failure can search successfully', shown('shared-chat'));
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await frame();
      check(
        'Search controls fit width ' + width,
        picker.scrollWidth <= picker.clientWidth + 1
      );
    }
    root.style.width = '700px';
    picker.scrollIntoView({ block: 'center' });
    await frame();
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
      PathUtils.join(dir, 'typed-model-search.png'),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
    await key(search, 'Escape');
    check(
      'All searches leave persisted model, credential and capacity configuration unchanged',
      JSON.stringify(await a.api(a.path('/settings'))) === original
    );
    type('');
    await click(fetch);
    await wait(
      () => shown('shared-chat') && shown('compact-chat') && !fetch.disabled,
      'both model choices'
    );
    const apply = picker.querySelector('[data-action=apply-model-selection]');
    check(
      'The picker has a single add and test action',
      apply.textContent ===
        label('添加并测试所选模型', 'Add and test selected models') &&
        !root.querySelector(
          '[data-action=default-chat-model],[data-action=test-chat-model]'
        )
    );
    for (const box of picker.querySelectorAll('[data-model-id]'))
      if (!box.checked) await click(box);
    const beforeCommit = (await fx('state')).requests.length;
    const realAPI = a.api;
    try {
      a.api = async function (path, ...args) {
        const result = await realAPI.call(this, path, ...args);
        if (path.includes('/settings/test-model/')) {
          const id = path.split('/').at(-1);
          if (
            this.settings.chat_models.find((model) => model.id === id)
              ?.model === 'compact-chat'
          )
            return { ok: false, error: 'fixture connection rejected' };
        }
        return result;
      };
      await click(apply);
      await wait(
        () => picker.textContent.includes('fixture connection rejected'),
        'batch tests'
      );
    } finally {
      a.api = realAPI;
    }
    const committed = (await fx('state')).requests.slice(beforeCommit);
    const saveIndex = committed.findIndex(
      (r) => r.method === 'PUT' && r.path.endsWith('/settings')
    );
    const saved = await a.api(a.path('/settings'));
    const selected = saved.chat_models.filter(
      (m) => m.connection === 'search-a'
    );
    check(
      'A single save precedes exactly one test per checked model',
      saveIndex >= 0 &&
        committed.filter(
          (r) => r.method === 'PUT' && r.path.endsWith('/settings')
        ).length === 1 &&
        selected.length === 2 &&
        committed
          .slice(saveIndex + 1)
          .filter((r) => r.path.includes('/settings/test-model/')).length ===
          2 &&
        selected.every((m) =>
          committed.some((r) => r.path.endsWith('/settings/test-model/' + m.id))
        ) &&
        !committed.some((r) => r.path.endsWith('/tasks'))
    );
    check(
      'Models appear in chat and failure is reported for its own model',
      selected.every((m) => a.chatModelChoices().some((c) => c.id === m.id)) &&
        picker.textContent.includes(
          label(
            '模型已添加，以下连接测试未通过',
            'Models added. Connection tests failed for'
          )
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
