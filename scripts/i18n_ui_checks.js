/* exported startup, shutdown, install, uninstall */
function startup() {
  void runChecks().catch(async (e) => {
    const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment);
    await IOUtils.writeUTF8(
      PathUtils.join(env.get('ZRA_UI_TEST_DIR'), 'report.json'),
      JSON.stringify({
        phase: 'startup-failed',
        checks: [],
        error: String(e) + '\n' + e.stack
      })
    );
  });
}
async function runChecks() {
  const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment),
    dir = env.get('ZRA_UI_TEST_DIR');
  if (!dir) return;
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'test-progress.txt'),
    'waiting for Zotero'
  );
  await Zotero.initializationPromise;
  if (
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
    PathUtils.join(dir, 'library').replaceAll('\\', '/')
  )
    throw Error('Unexpected library');
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { phase: 'i18n', checks: [] };
  let prefs;
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  async function wait(fn, label) {
    for (let i = 0; i < 300; i++) {
      const v = fn();
      if (v) return v;
      await sleep(60);
    }
    throw Error('Timeout ' + label);
  }
  async function shot(w, element, name) {
    const b = element.getBoundingClientRect(),
      c = w.document.createElementNS('http://www.w3.org/1999/xhtml', 'canvas');
    c.width = Math.ceil(b.width);
    c.height = Math.ceil(b.height);
    c.getContext('2d').drawWindow(w, b.x, b.y, c.width, c.height, 'white');
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'test-progress.txt'),
      'connecting'
    );
    await a.connect(false);
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'test-progress.txt'),
      'loading'
    );
    a.show(win);
    await a.load('history-1');
    const v = a.views.get(win);
    const en = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    check(
      'Explicit language overrides Chinese Zotero locale',
      a.uiLocale() === (en ? 'en-US' : 'zh-CN')
    );
    check(
      'Composer placeholder translated',
      v.input.placeholder === (en ? 'Ask a question…' : '输入问题…')
    );
    const messages = JSON.stringify(a.messages),
      draft = '原文草稿：正在生成回答…（张三，2024）';
    a.draft = draft;
    a.quote = {
      source_type: 'assistant',
      source_message_id: 11,
      conversation_id: a.conversation,
      text: '保留引用原文：新聊天'
    };
    a.render();
    check(
      'Draft and selected quotation remain verbatim',
      v.input.value === draft && v.quoteCard.textContent.includes(a.quote.text)
    );
    a.progressNotice = '正在联网查找论文…';
    a.active = 'synthetic-language-task';
    a.render();
    check(
      'Dynamic server progress localized',
      v.progressLine.textContent ===
        (en ? 'Searching online for papers…' : '正在联网查找论文…')
    );
    check(
      'Stop remains enabled',
      !v.send.disabled &&
        v.send.getAttribute('aria-label') === (en ? 'Stop task' : '停止任务')
    );
    a.active = null;
    a.progressNotice = '';
    a.render();
    check(
      'History not rewritten by rendering',
      JSON.stringify(a.messages) === messages
    );
    a.resizePanel(win, 600, true);
    await sleep(100);
    await shot(win, v.box, 'chat-localized.png');
    const before = JSON.stringify(await a.api(a.path('/settings')));
    prefs = Zotero.Utilities.Internal.openPreferences(a.pane);
    const root = await wait(
      () => prefs.document.getElementById('zra-settings'),
      'settings'
    );
    await wait(() => root.querySelector('.zra-locations'), 'rendered');
    const choices = root.querySelector('#zra-ui-language');
    check(
      'Language offers auto, Chinese and English directly',
      choices &&
        [...choices.querySelectorAll('input[type=radio]')]
          .map((o) => o.value)
          .join(',') === 'auto,zh-CN,en-US'
    );
    check(
      'Settings label localized',
      choices.parentNode.textContent.includes(
        en ? 'Interface language' : '界面语言'
      )
    );
    const password = root.querySelector('input[type=password]');
    password.value = 'synthetic-unsaved-value';
    const languageChoice = choices.querySelector(
      'input[value="' + (en ? 'zh-CN' : 'en-US') + '"]'
    );
    languageChoice.click();
    await sleep(100);
    check(
      'Language stored without rebuilding settings or draft loss',
      password.value === 'synthetic-unsaved-value' &&
        v.input.value === draft &&
        Zotero.Prefs.get('extensions.zra.uiLanguage', true) ===
          languageChoice.value
    );
    check(
      'Language change leaves model/API settings unchanged',
      JSON.stringify(await a.api(a.path('/settings'))) === before
    );
    const publicChoice = JSON.parse(
      await IOUtils.readUTF8(a.homeFile('ui-language.json'))
    );
    check(
      'Browser locale handoff contains only locale',
      Object.keys(publicChoice).join(',') === 'locale' &&
        publicChoice.locale === languageChoice.value
    );
    for (const w of [320, 700]) {
      root.style.width = w + 'px';
      for (const panel of root.querySelectorAll('details')) panel.open = true;
      await sleep(100);
      check(
        'Settings fit ' + w + 'px',
        root.scrollWidth <= root.clientWidth + 1
      );
    }
    root.style.width = '';
    for (const panel of root.querySelectorAll('details')) panel.open = false;
    root.scrollIntoView();
    await sleep(100);
    await shot(prefs, prefs.document.documentElement, 'settings-localized.png');
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'report.json'),
    JSON.stringify(report, null, 2)
  );
  prefs?.close();
  win.setTimeout(
    () => Services.startup.quit(Components.interfaces.nsIAppStartup.eForceQuit),
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
