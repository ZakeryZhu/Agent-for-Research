/* exported startup, shutdown, install, uninstall */
/* Cache configuration acceptance against a synthetic loopback fixture only. */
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
  await Zotero.initializationPromise;
  if (
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
    (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { checks: [], phase: 'init' };
  async function wait(fn, label) {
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
  const fix = async (path, body) => {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined
    });
    return r.json();
  };
  try {
    win.document.title =
      'ZRA cache settings acceptance ' + dir.split(/[\\/]/).pop();
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const data = JSON.parse(JSON.stringify(a.settings));
    data.connections.push({
      id: 'official',
      name: 'OpenAI test',
      provider: 'openai_compatible',
      base_url: 'https://api.openai.com/v1',
      api_key: 'synthetic-only'
    });
    for (const [id, model] of [
      ['sol', 'gpt-6-sol'],
      ['astra', 'gpt-6.2-astra'],
      ['older', 'gpt-5.2']
    ])
      data.chat_models.push({
        id,
        name: model,
        model,
        connection: 'official',
        context_window: 1000000,
        max_output_tokens: 32000
      });
    a.settings = await a.api(a.path('/settings'), 'PUT', data);
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:24px;top:24px;width:700px;height:720px;max-height:85vh;overflow:auto;background:white;z-index:2147483647;padding:18px;border:1px solid #ced5dc;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    const row = (id) => root.querySelector('[data-chat-model-id="' + id + '"]'),
      field = (id, key) => row(id).querySelector('[data-field="' + key + '"]');
    const values = (id) =>
      [...field(id, 'cache_retention').options].map((o) => o.value);
    check(
      'Official modern models offer only default, 30m, 12h',
      JSON.stringify(values('sol')) ===
        JSON.stringify(['default', '30m', '12h']) &&
        JSON.stringify(values('astra')) ===
          JSON.stringify(['default', '30m', '12h'])
    );
    check(
      'Legacy model offers its actual retention parameter',
      JSON.stringify(values('older')) ===
        JSON.stringify(['default', 'in_memory', '24h'])
    );
    const ds = a.settings.chat_models.find((c) => c.connection === 'ds').id;
    check(
      'No single-choice cache menu for unsupported providers',
      !field(ds, 'cache_retention') && !row(ds).querySelector('.zra-cache-edit')
    );
    const openSol = async () => {
      row('sol').closest('.zra-service-card').open = true;
      root.querySelector('[aria-controls="' + row('sol').id + '"]').click();
      await wait(() => !row('sol').hidden, 'expand Sol');
    };
    await openSol();
    check(
      'Default remains the provider default',
      field('sol', 'cache_retention').value === 'default'
    );
    const retention = field('sol', 'cache_retention');
    const english = a.uiLocale() === 'en-US';
    const extended = field('older', 'cache_retention').title;
    check(
      'Localized retention tooltip keeps both write rates',
      retention.title.includes('1.25') &&
        retention.title.includes('2.5') &&
        (english
          ? !/[一-鿿]/.test(retention.title) &&
            retention.title.includes('30 minutes') &&
            retention.title.includes('12 hours')
          : retention.title.includes('30 分钟') &&
            retention.title.includes('12 小时'))
    );
    check(
      'Localized 24h tooltip names the maximum',
      english
        ? !/[一-鿿]/.test(extended) && extended.includes('24 hours')
        : extended.includes('最长可保留 24 小时')
    );
    retention.value = '12h';
    retention.dispatchEvent(new win.Event('change', { bubbles: true }));
    const save = row('sol').querySelector('[data-action="save-chat-model"]');
    save.click();
    await wait(
      () =>
        a.settings.chat_models.find((c) => c.id === 'sol').cache_retention ===
          '12h' && !save.disabled,
      'save retention'
    );
    check(
      'UI save persists 12h without changing Astra',
      a.settings.chat_models.find((c) => c.id === 'astra').cache_retention ===
        'default'
    );
    await a.renderSettings(win, root);
    check(
      'Reopening settings retains 12h',
      field('sol', 'cache_retention').value === '12h'
    );
    await openSol();
    row('sol').scrollIntoView();
    await sleep(100);
    const b = root.getBoundingClientRect(),
      canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    canvas.width = b.width;
    canvas.height = b.height;
    canvas
      .getContext('2d')
      .drawWindow(
        win,
        b.x + win.scrollX,
        b.y + win.scrollY,
        canvas.width,
        canvas.height,
        'white'
      );
    await IOUtils.write(
      PathUtils.join(dir, 'cache-settings.png'),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await sleep(60);
      check(
        'Cache settings fit width ' + width,
        row('sol').scrollWidth <= row('sol').clientWidth + 1
      );
    }
    root.remove();
    a.setChatModel('sol');
    await a.send('Synthetic cache task one');
    let tid = a.active,
      state = await fix('state');
    check(
      'First task snapshot requests 12h',
      state.task_roles[tid].main.cache_options.value === '12h' &&
        state.task_roles[tid].expansion.cache_options === null
    );
    await fix('emit', { tid, kind: 'completed' });
    await wait(() => !a.active, 'complete one');
    await a.send('Synthetic follow-up same conversation');
    tid = a.active;
    state = await fix('state');
    check(
      'Follow-up task keeps same policy',
      state.task_roles[tid].main.cache_options.value === '12h'
    );
    await fix('emit', { tid, kind: 'completed' });
    await wait(() => !a.active, 'complete two');
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    const base = row('sol')
      .closest('.zra-service-card')
      .querySelector('[data-field=base_url]');
    base.value = 'https://test.invalid/v1';
    base.dispatchEvent(new win.Event('input', { bubbles: true }));
    check(
      'Changing the provider hides stale cache options',
      !field('sol', 'cache_retention')
    );
    check(
      'Unknown capacities have no placeholder text',
      field('sol', 'context_window').placeholder === '' &&
        field('sol', 'max_output_tokens').placeholder === ''
    );
    check(
      'No provider request or auto test on settings edits',
      !(await fix('state')).requests.some((r) =>
        r.path.includes('/settings/test/')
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
