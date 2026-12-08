/* exported startup, shutdown, install, uninstall */
// Focused native Zotero settings regression against the synthetic fixture only.
// Do not block Zotero from starting the application plugin when add-on order differs.
function startup() {
  void runChecks();
}
async function runChecks() {
  await Zotero.initializationPromise;
  const env = Components.classes[
    '@mozilla.org/process/environment;1'
  ].getService(Components.interfaces.nsIEnvironment);
  const dir = env.get('ZRA_UI_TEST_DIR');
  if (
    !dir ||
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
      (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { phase: 'settings', checks: [] };
  function check(name, yes) {
    report.checks.push({ name, ok: !!yes });
    if (!yes) throw Error(name);
  }
  async function wait(fn, label) {
    const end = Date.now() + 30000;
    while (Date.now() < end) {
      const v = fn();
      if (v) return v;
      await sleep(100);
    }
    throw Error('Timeout: ' + label);
  }
  async function fix(failed) {
    await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/tinyfish-failure', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ failed })
    });
  }
  async function snapshot(root, name) {
    const b = root.getBoundingClientRect(),
      canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    canvas.width = Math.ceil(b.width);
    canvas.height = Math.ceil(b.height);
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
      dir + '/' + name,
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
  }
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    await a.connect(false);
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:20px;top:20px;width:700px;height:650px;overflow:auto;background:white;z-index:2147483647;padding:14px;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    for (const panel of root.querySelectorAll(
      ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
    ))
      panel.open = true;
    const save = root.querySelector('[data-action="save-tinyfish"]'),
      test = root.querySelector('[data-action="test-tinyfish"]');
    const box = save.closest('fieldset'),
      key = box.querySelector('input[type="password"]'),
      status = box.querySelector('[data-tinyfish-status]');
    check('未保存 Key 时测试按钮禁用', test.disabled && key.value === '');
    key.value = 'synthetic-tinyfish-key';
    await fix(true);
    save.click();
    await wait(
      () => !save.disabled && status.textContent.includes('连接检测未通过'),
      'save-failed-test'
    );
    check(
      '保存成功与检测失败分别显示',
      status.textContent.includes('Key 已保存') &&
        status.textContent.includes('fetch')
    );
    check(
      '检测失败保留 Key 且不回显',
      a.settings.tinyfish.has_key && !test.disabled && key.value === ''
    );
    await fix(false);
    test.click();
    await wait(
      () => !test.disabled && status.textContent.includes('连接成功'),
      'test-saved-key'
    );
    check(
      '复用已保存 Key 连接两个服务',
      status.textContent.includes('Search 和 Fetch 均可用') && key.value === ''
    );
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await sleep(150);
      root.scrollTop +=
        box.getBoundingClientRect().top - root.getBoundingClientRect().top - 12;
      await sleep(150);
      check(
        '宽度 ' + width + ' 无横向溢出',
        box.scrollWidth <= box.clientWidth + 1
      );
      await snapshot(root, 'tinyfish-' + width + '.png');
    }
    await a.renderSettings(win, root);
    for (const panel of root.querySelectorAll(
      ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
    ))
      panel.open = true;
    const next = root.querySelector('[data-action="save-tinyfish"]'),
      nextBox = next.closest('fieldset');
    check(
      '重新打开设置仍保留保存状态',
      nextBox.textContent.includes('Key 已保存') &&
        nextBox.querySelector('input[type="password"]').value === ''
    );
    nextBox.querySelectorAll('input[type="checkbox"]')[1].checked = true;
    next.click();
    await wait(
      () => !next.disabled && !a.settings.tinyfish.has_key,
      'clear-key'
    );
    check(
      '清除 Key 后不请求连接检测',
      root.querySelector('[data-action="test-tinyfish"]').disabled &&
        nextBox.textContent.includes('配置 Key 后')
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
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
