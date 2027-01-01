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
      PathUtils.join(dir, 'library').replaceAll('\\', '/')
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
      PathUtils.join(dir, name),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
  }
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    await a.connect(false);
    const en = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:20px;top:20px;width:700px;height:650px;overflow:auto;background:white;z-index:2147483647;padding:14px;';
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    root.querySelector('[data-settings-tab=online]').click();
    await new Promise((resolve) => win.setTimeout(resolve, 100));
    const save = root.querySelector('[data-action="save-tinyfish"]');
    const box = save.closest('fieldset'),
      key = box.querySelector('input[type="password"]'),
      status = box.querySelector('[data-tinyfish-status]'),
      session = box.querySelector('input[role=switch]'),
      getKey = box.querySelector('.zra-text-action'),
      enabled = box.querySelector('[data-action=toggle-tinyfish]');
    const fold = box.querySelector('.zra-disclose');
    const body = box.querySelector('.zra-online-body');
    const help = box.querySelector('.zra-help-trigger');
    check(
      '初始折叠且显示启用开关',
      body.hidden &&
        !enabled.hidden &&
        fold.getAttribute('aria-expanded') === 'false'
    );
    help.click();
    check(
      '说明气泡不展开密钥设置',
      body.hidden && !box.querySelector('[role=tooltip]').hidden
    );
    help.click();
    fold.click();
    check(
      '展开后可保存并测试或获取 API Key',
      !body.hidden &&
        body.querySelectorAll('button').length === 2 &&
        getKey.firstChild.textContent ===
          (en ? 'Get API key' : '获取 API Key') &&
        getKey.lastElementChild.textContent === '↗' &&
        save.textContent === (en ? 'Save' : '保存')
    );
    check(
      '只有临时保存开关，空白密码框没有占位文字',
      session?.type === 'checkbox' &&
        box.querySelectorAll('input[type=checkbox]').length === 1 &&
        !key.value &&
        !key.placeholder &&
        !box.querySelector('.zra-secret-dots')
    );
    save.click();
    await wait(() => !save.disabled && status.textContent, 'empty key');
    check(
      '空白且没有保存密钥时提示填写',
      status.textContent.includes('TinyFish API')
    );
    const masked = '•'.repeat('synthetic-tinyfish-key'.length);
    session.click();
    key.value = 'synthetic-tinyfish-key';
    key.dispatchEvent(new win.Event('input', { bubbles: true }));
    check(
      '输入始终只使用原生密码显示',
      key.type === 'password' &&
        !getKey.parentElement.textContent.includes(key.value)
    );
    await fix(true);
    save.click();
    await wait(
      () =>
        !save.disabled &&
        status.textContent.includes(en ? 'did not pass' : '连接检测未通过'),
      'save-failed-test'
    );
    check(
      '显示检测失败，省略密钥保存提示',
      !status.textContent.includes(en ? 'Key saved' : 'Key 已保存') &&
        status.textContent.includes('fetch')
    );
    check(
      '检测失败保留 Key 且不回显',
      a.settings.tinyfish.has_key &&
        a.settings.tinyfish.key_storage === 'session' &&
        !save.disabled &&
        key.value === masked
    );
    await fix(false);
    save.click();
    await wait(
      () =>
        !save.disabled &&
        status.textContent.includes(en ? 'Connected:' : '连接成功'),
      'test-saved-key'
    );
    check(
      '复用已保存 Key 连接两个服务',
      status.textContent.includes(
        en ? 'Search and Fetch' : 'Search 和 Fetch 均可用'
      ) && key.value === masked
    );
    check(
      '浏览器卡片在前且两个标题没有检索范围后缀',
      root
        .querySelector('.zra-online-settings')
        .firstElementChild.classList.contains('zra-browser-settings') &&
        root.querySelector('.zra-browser-settings h3').textContent ===
          (en ? 'Browser extension' : '浏览器插件') &&
        box.querySelector('h3').textContent === 'TinyFish'
    );
    enabled.click();
    await wait(
      () =>
        !enabled.disabled && enabled.getAttribute('aria-checked') === 'false',
      'disable TinyFish'
    );
    check(
      '关闭 TinyFish 保留密钥且聊天不会把关闭的密钥当作可用',
      a.settings.tinyfish.has_key &&
        !a.settings.tinyfish.enabled &&
        a.onlineReady() === a.browserSessions.length > 0 &&
        key.value === masked
    );
    save.click();
    await wait(
      () =>
        !save.disabled &&
        status.textContent.includes(en ? 'Connected:' : '连接成功'),
      'test while disabled'
    );
    check(
      '手动测试已保存的密钥不会重新启用 TinyFish',
      !a.settings.tinyfish.enabled &&
        enabled.getAttribute('aria-checked') === 'false'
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
    root.querySelector('[data-settings-tab=online]').click();
    await new Promise((resolve) => win.setTimeout(resolve, 100));
    const next = root.querySelector('[data-action="save-tinyfish"]'),
      nextBox = next.closest('fieldset');
    check(
      '重新打开设置仍保留保存状态',
      !nextBox.querySelector('.zra-settings-badge') &&
        nextBox.querySelector('input[role=switch]').checked &&
        nextBox.querySelector('input[type="password"]').value === masked
    );
    check(
      '重新打开后停用状态保持',
      nextBox
        .querySelector('[data-action=toggle-tinyfish]')
        .getAttribute('aria-checked') === 'false'
    );
    nextBox.querySelector('[data-action=toggle-tinyfish]').click();
    await wait(
      () => a.settings.tinyfish.enabled === true,
      'reenable without entering key'
    );
    check(
      '重新启用无需填写密钥',
      a.settings.tinyfish.has_key &&
        nextBox.querySelector('input[type=password]').value === masked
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
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
