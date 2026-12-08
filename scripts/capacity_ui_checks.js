/* exported startup, shutdown, install, uninstall */
/* Model-menu layout regression in a fresh, synthetic Zotero profile only. */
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
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms));
  const report = { checks: [], geometry: [], phase: 'init' };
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
  const frame = () =>
    new Promise((resolve) =>
      win.requestAnimationFrame(() => win.requestAnimationFrame(resolve))
    );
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

  try {
    win.document.title = 'ZRA isolated capacity settings test';
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const original = JSON.parse(JSON.stringify(a.settings));
    const data = JSON.parse(JSON.stringify(a.settings));
    data.connections.push({
      id: 'capacity-relay',
      name: 'Test relay',
      provider: 'openai_compatible',
      base_url: 'https://relay.example.invalid/v1',
      api_key: 'synthetic-test-key'
    });
    data.chat_models.push({
      id: 'capacity-glm',
      name: 'GLM 5.3 Flash',
      model: 'zai-org/GLM-5.3-Flash',
      connection: 'capacity-relay'
    });
    a.settings = await a.api(a.path('/settings'), 'PUT', data);
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:24px;top:24px;width:700px;height:720px;max-height:85vh;overflow:auto;background:white;z-index:2147483647;padding:18px;border:1px solid #ced5dc;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    for (const panel of root.querySelectorAll(
      ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
    ))
      panel.open = true;
    const row = root.querySelector('[data-chat-model-id="capacity-glm"]');
    row.querySelector('details').open = true;
    const ctx = row.querySelector('[data-field="context_window"]'),
      out = row.querySelector('[data-field="max_output_tokens"]'),
      save = root.querySelector('[data-action="save-model-settings"]');
    check(
      'Known model uses automatic placeholders with blank overrides',
      ctx.value === '' &&
        out.value === '' &&
        ctx.placeholder.includes('1,000,000') &&
        out.placeholder.includes('128,000')
    );
    check(
      'Official default explanation is visible',
      row.textContent.includes('自动匹配') &&
        row.textContent.includes('容量已自动配置')
    );
    check(
      'Capacity labels mark manual override optional',
      ctx.parentElement.textContent.includes('可选覆盖') &&
        out.parentElement.textContent.includes('可选覆盖')
    );
    const changed = (node, value) => {
      node.value = value;
      node.dispatchEvent(new win.Event('input', { bubbles: true }));
    };
    let saves = 0;
    const state = async () => {
      const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/state');
      return r.json();
    };
    const saveSettings = async () => {
      saves = (await state()).requests.filter(
        (r) => r.method === 'PUT' && r.path.endsWith('/settings')
      ).length;
      await click(save);
      for (let i = 0; i < 150; i++) {
        if (
          !save.disabled &&
          (await state()).requests.filter(
            (r) => r.method === 'PUT' && r.path.endsWith('/settings')
          ).length > saves
        )
          return;
        await sleep(50);
      }
      throw Error('settings save timeout');
    };
    await saveSettings();
    check(
      'Saving automatic settings does not convert defaults into overrides',
      !a.settings.chat_models.find((c) => c.id === 'capacity-glm')
        .context_window &&
        !a.settings.chat_models.find((c) => c.id === 'capacity-glm')
          .max_output_tokens
    );
    await a.setChatModel('capacity-glm');
    await a.send('Synthetic capacity routing check');
    let tid = a.active;
    let st = await state();
    check(
      'Actual task snapshot uses manufacturer capacity through relay',
      st.task_roles[tid].main.context_window === 1000000 &&
        st.task_roles[tid].main.max_output_tokens === 128000
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'stop task');
    changed(ctx, '800000');
    await saveSettings();
    check(
      'Manual context override leaves output automatic',
      a.settings.chat_models.find((c) => c.id === 'capacity-glm')
        .context_window === 800000 &&
        !a.settings.chat_models.find((c) => c.id === 'capacity-glm')
          .max_output_tokens
    );
    await a.send('Synthetic partial override routing');
    tid = a.active;
    st = await state();
    check(
      'Task combines manual context and official output',
      st.task_roles[tid].main.context_window === 800000 &&
        st.task_roles[tid].main.max_output_tokens === 128000
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'stop override task');
    const restore = row.querySelector('[data-action="restore-auto-capacity"]');
    check(
      'Manual override enables restore automatic',
      !restore.disabled && row.textContent.includes('手动覆盖')
    );
    await click(restore);
    check(
      'Restore is a draft until saved',
      ctx.value === '' &&
        out.value === '' &&
        a.settings.chat_models.find((c) => c.id === 'capacity-glm')
          .context_window === 800000
    );
    await saveSettings();
    check(
      'Restore persists blank overrides and disables when already automatic',
      !a.settings.chat_models.find((c) => c.id === 'capacity-glm')
        .context_window && restore.disabled
    );
    check(
      'Official source and verification date visible',
      row.querySelector('[data-capacity-sources] a').href ===
        'https://docs.z.ai/guides/vlm/glm-5.3-flash' &&
        row
          .querySelector('[data-capacity-sources]')
          .textContent.includes('2026-11-28')
    );

    check(
      'Clearing overrides restores manufacturer defaults',
      ctx.placeholder.includes('1,000,000') &&
        out.placeholder.includes('128,000')
    );
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await frame();
      check(
        'Settings fit width ' + width,
        row.scrollWidth <= row.clientWidth + 1
      );
    }
    root.style.width = '700px';
    row.scrollIntoView({ block: 'start' });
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
      dir + '/capacity-settings.png',
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
    const model = row.querySelector('[data-field="model"]');
    changed(model, 'unknown-model-variant');
    check(
      'Changing to unknown model clears stale automatic values',
      !ctx.placeholder.includes('1,000,000') &&
        row.textContent.includes('待补充：上下文窗口、最大输出')
    );
    await saveSettings();
    check(
      'Missing fields are shown on save and unavailable restore cannot erase values',
      root
        .querySelector('[data-status=save]')
        .textContent.includes('使用前请补充') && restore.disabled
    );
    const unknown = a.settings.chat_models.find((c) => c.id === 'capacity-glm');
    check(
      'Unknown ID does not receive unrelated defaults',
      unknown.model === 'unknown-model-variant' && !unknown.capacity_defaults
    );
    check(
      'Original default and auxiliary roles stay unchanged',
      a.settings.default_model_choice === original.default_model_choice &&
        ['embedding', 'rerank', 'memory'].every(
          (r) =>
            JSON.stringify(a.settings.roles[r]) ===
            JSON.stringify(original.roles[r])
        )
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    dir + '/report.json',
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
