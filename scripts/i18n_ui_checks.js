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
    const defaultTitle = en ? 'New chat' : '新聊天';
    await a.newConversation();
    const fresh = a.conversation;
    await a.load('history-1');
    await a.load(fresh);
    a.resizePanel(win, 600, true);
    v.titleButton.click();
    await sleep(100);
    await shot(win, v.box, 'new-chat-localized.png');
    const current = v.history.querySelector(
      '.zra-history-entry[aria-current=true]'
    );
    check(
      'Reloaded default chat uses the interface language in the header and tooltip',
      v.titleText.textContent === defaultTitle &&
        v.titleButton.title === defaultTitle &&
        v.titleButton.getAttribute('aria-label') ===
          (en ? 'Switch chat · New chat' : '切换历史会话 · 新聊天')
    );
    check(
      'History row, tooltip and accessible actions use the same localized title',
      current.textContent === defaultTitle &&
        current.title === defaultTitle &&
        current.getAttribute('aria-label') === defaultTitle &&
        current.nextElementSibling.getAttribute('aria-label') ===
          (en ? 'Chat options · New chat' : '会话选项 · 新聊天')
    );
    const record = a.conversations.find((c) => c.id === fresh);
    v.confirmDelete(record);
    check(
      'Delete prompt uses localized title and punctuation',
      v.history.querySelector('.zra-delete-confirm p').textContent ===
        (en ? 'Delete “New chat”?' : '删除“新聊天”？')
    );
    v.openHistory();
    v.rename(record);
    check(
      'Rename field shows localized default',
      v.history.querySelector('input').value === defaultTitle
    );
    v.history.querySelector('form').requestSubmit();
    await wait(() => v.history.hidden, 'close unchanged title');
    await a.load(fresh);
    check(
      'Saving without editing leaves the stored default available for automatic naming',
      a.conversations.find((c) => c.id === fresh).title === '新聊天'
    );
    await a.renameConversation(fresh, '界面语言');
    v.openHistory();
    check(
      'User titles matching translation keys stay verbatim in both places',
      v.titleText.textContent === '界面语言' &&
        v.history.querySelector('.zra-history-entry[aria-current=true]')
          .textContent === '界面语言'
    );
    v.closeHistory();
    await a.load('history-1');
    await a.refreshBrowsers();
    const globe = v.onlineSearch;
    check(
      'Web search starts off with a localized icon next to capture',
      !globe.hidden &&
        !globe.disabled &&
        globe.previousElementSibling === v.capture &&
        globe.querySelector('svg path') &&
        !globe.textContent &&
        globe.getAttribute('aria-pressed') === 'false' &&
        globe.getAttribute('aria-label') === (en ? 'Web search' : '联网检索') &&
        globe.title === (en ? 'Web search · Off' : '联网检索 · 已关闭')
    );
    a.resizePanel(win, 600, true);
    await sleep(100);
    await shot(win, v.composer, 'web-search-off.png');
    const offBackground = win.getComputedStyle(globe).backgroundColor;
    globe.click();
    await wait(
      () => globe.getAttribute('aria-pressed') === 'true',
      'web search enabled'
    );
    check(
      'Pressed globe has a distinct background and a localized tooltip',
      win.getComputedStyle(globe).backgroundColor !== offBackground &&
        globe.title === (en ? 'Web search · On' : '联网检索 · 已开启')
    );
    await shot(win, v.composer, 'web-search-on.png');
    globe.click();
    await wait(() => !a.webSearchEnabled(), 'web search disabled');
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
    const clientNotices = [
      '客户端正在调用工具…',
      '客户端正在检索和读取文献…',
      '客户端正在执行命令…',
      '客户端正在联网检索…'
    ];
    for (const text of clientNotices) a.addProgress(a.active, text);
    v.progressToggle.click();
    await wait(() => !v.progressList.hidden, 'open research progress');
    check(
      'Expanding research progress shows each client action in the chosen language',
      v.progressList.childElementCount === clientNotices.length &&
        (en
          ? !/[\u3400-\u9fff]/.test(v.progress.textContent)
          : v.progressList.textContent === clientNotices.join(''))
    );
    await shot(win, v.progress, 'progress-localized.png');
    const progressNotices = [
      '已读取 〔网12〕 的结论片段',
      '已读取 〔网13〕 的网页正文片段',
      '模型服务商限制了请求频率（HTTP 429）；服务商未提供更具体的原因。5 秒后进行第 1/5 次重试，可随时中止。',
      'TinyFish 检索网络连接或响应超时（已自动尝试 3 次）',
      '公网检索暂不可用，正在通过已连接的浏览器继续检索…',
      '原文读取服务暂不可用，正在通过已连接的浏览器打开来源…',
      '浏览器连接已断开，请重新连接原浏览器',
      '请在原浏览器完成网页验证，完成后会继续。'
    ];
    for (const notice of progressNotices) {
      a.addProgress(a.active, notice);
      check(
        'Progress line and history localized: ' + notice,
        v.progressLine.textContent ===
          v.progressList.lastElementChild.textContent &&
          (en
            ? !/[\u3400-\u9fff]/.test(v.progressList.textContent)
            : v.progressLine.textContent === notice)
      );
    }
    v.progressToggle.click();
    await wait(() => v.progressList.hidden, 'close research progress');
    a.progressNotice = progressNotices[0];
    a.render();
    v.fillProgress();
    a.resizePanel(win, 600, true);
    await sleep(100);
    await shot(win, v.box, 'network-localized.png');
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
    prefs = Zotero.Utilities.Internal.openPreferences(a.pane);
    const root = await wait(
      () => prefs.document.getElementById('zra-settings'),
      'settings'
    );
    await wait(() => root.querySelector('.zra-browser-settings'), 'rendered');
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
    const browserPanel = root.querySelector('.zra-browser-settings');
    const storeButtons = [
      ...browserPanel.querySelectorAll('.zra-browser-stores button')
    ];
    const storeStatus = browserPanel.querySelector(
      '[data-status="browser-store"]'
    );
    check(
      'Store buttons show browser names without developer steps or refresh',
      storeButtons
        .map((b) => b.querySelector('.zra-integration-name').textContent)
        .join('|') === 'Chrome|Edge' &&
        !browserPanel.querySelector(
          '.zra-browser-manual,[data-action="refresh-browser-connection"]'
        )
    );
    await wait(
      () => storeButtons.every((b) => b.querySelector('img')?.naturalWidth > 0),
      'browser icons'
    );
    check(
      'Chrome and Edge vector icons are packaged, distinct and decorative',
      storeButtons.every(
        (b) => b.querySelector('img').getAttribute('aria-hidden') === 'true'
      ) &&
        storeButtons[0].querySelector('img').src.endsWith('/chrome.svg') &&
        storeButtons[1].querySelector('img').src.endsWith('/edge.svg')
    );
    check(
      'Browser instructions are grouped in a localized tooltip and switches keep accessible labels',
      browserPanel.querySelector('[role=tooltip]').hidden &&
        browserPanel
          .querySelector('[role=tooltip]')
          .textContent.includes(en ? 'institutional' : '机构') &&
        !browserPanel.querySelector('.zra-browser-store-note') &&
        storeButtons.every((button, index) => {
          const browser = index === 0 ? 'Chrome' : 'Edge';
          return (
            button
              .closest('.zra-browser-store')
              .querySelector('[role=switch]')
              .getAttribute('aria-label') ===
            (en
              ? 'Allow Agent to connect to ' + browser + ' to find answers'
              : '允许Agent连接' + browser + '查找答案')
          );
        })
    );
    const realAPI = a.api,
      realLaunch = Zotero.launchURL,
      realReveal = Zotero.File.reveal;
    const operations = [];
    let mode = 'ready',
      release;
    try {
      a.api = async function (path, ...args) {
        if (path !== '/v1/browser/install?store=true')
          return realAPI.call(a, path, ...args);
        operations.push(['prepare', ...args]);
        if (mode === 'fail') throw Error('Browser connection unavailable');
        if (mode === 'pending')
          await new Promise((resolve) => {
            release = resolve;
          });
        return { store_ready: mode !== 'old' };
      };
      Zotero.launchURL = async (url) => operations.push(['open', url]);
      Zotero.File.reveal = async () => {
        throw Error('Store setup must not open a developer folder');
      };
      for (const [index, url] of [
        'https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil',
        'https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg'
      ].entries()) {
        operations.length = 0;
        storeButtons[index].click();
        await wait(
          () => operations.length === 2 && !storeButtons[index].disabled,
          'store prepared'
        );
        check(
          'Store opens only after local registration: ' + index,
          operations[0][0] === 'prepare' &&
            operations[0][1] === 'POST' &&
            operations[1][0] === 'open' &&
            operations[1][1] === url &&
            storeStatus.hidden &&
            !storeStatus.textContent
        );
        check(
          'Successful setup adds no persistent status paragraph: ' + index,
          !browserPanel.querySelector(':scope > p:not([hidden])') &&
            browserPanel.querySelector('[role=tooltip]').hidden
        );
      }
      for (const failure of ['fail', 'old']) {
        mode = failure;
        operations.length = 0;
        storeButtons[0].click();
        await wait(
          () => operations.length > 0 && !storeButtons[0].disabled,
          'store failure'
        );
        check(
          'Failed/old runtime never reports a working store connection: ' +
            failure,
          operations.length === 1 &&
            storeStatus.dataset.kind === 'error' &&
            storeStatus.textContent.startsWith(
              en ? 'Store setup did not complete:' : '商店安装未完成：'
            ) &&
            (!en || !/[\u3400-\u9fff]/.test(storeStatus.textContent))
        );
      }
      mode = 'pending';
      operations.length = 0;
      storeButtons[0].click();
      await wait(() => release, 'pending preparation');
      check(
        'Both store buttons disable during a pending registration',
        storeButtons.every((b) => b.disabled)
      );
      storeButtons[1].click();
      await sleep(80);
      check(
        'Repeated clicks do not open a second store during registration',
        operations.length === 1
      );
      release();
      await wait(() => !storeButtons[0].disabled, 'registration recovered');
      check(
        'Retry recovers from earlier setup errors',
        operations.length === 2 &&
          storeStatus.hidden &&
          !storeStatus.textContent
      );
    } finally {
      a.api = realAPI;
      Zotero.launchURL = realLaunch;
      Zotero.File.reveal = realReveal;
    }
    const browserSwitches = [
      ...browserPanel.querySelectorAll('input[role=switch]')
    ];
    await a.refreshBrowsers();
    check(
      'Separate browser switches reflect the saved access policy',
      browserSwitches.length === 2 &&
        browserSwitches.every((input) => input.checked && !input.disabled)
    );
    const switchBrowser = async (index, value) => {
      const input = browserSwitches[index];
      input.checked = value;
      input.dispatchEvent(new prefs.Event('change', { bubbles: true }));
      await wait(() => !input.disabled, 'browser switch saved');
    };
    await switchBrowser(0, false);
    let browserState = await a.api('/v1/browser');
    check(
      'Disabling Chrome removes Chrome from task routing and keeps Edge enabled',
      !browserState.enabled.Chrome &&
        browserState.enabled.Edge &&
        browserState.sessions.every(
          (session) => session.browser !== 'Chrome'
        ) &&
        browserState.sessions.some((session) => session.browser === 'Edge')
    );
    const previousCloudKey = a.settings.tinyfish.has_key;
    const previousOpenAlex = a.settings.openalex.enabled;
    a.settings.openalex.enabled = true;
    a.settings.tinyfish.has_key = false;
    await switchBrowser(1, false);
    await a.refreshBrowsers();
    v.renderComposer();
    check(
      'OpenAlex alone keeps citation tracking available without browser search',
      !a.webReady() &&
        a.onlineReady() &&
        globe.getAttribute('aria-label') ===
          (en ? 'Citation tracking only' : '仅引文追踪')
    );
    a.settings.openalex.enabled = false;
    v.renderComposer();
    check(
      'Turning off browsers and OpenAlex disables online search without a cloud key',
      !a.onlineReady() && browserSwitches.every((input) => !input.checked)
    );
    check(
      'Unavailable web search offers localized configuration',
      !globe.hasAttribute('aria-pressed') &&
        !globe.disabled &&
        globe.title ===
          (en
            ? 'Web search unavailable. Click to open Web search settings.'
            : '暂无可用渠道，点击打开联网检索设置')
    );
    root.querySelector('#zra-tab-models').click();
    await wait(() => root.dataset.settingsTab === 'models', 'models tab');
    globe.click();
    await wait(
      () => root.dataset.settingsTab === 'online',
      'web search settings'
    );
    check(
      'Globe opens the Web search tab in existing preferences without opting in',
      !browserPanel.closest('[role=tabpanel]').hidden && !a.webSearchEnabled()
    );
    await switchBrowser(1, true);
    check(
      'Re-enabling Edge does not re-enable Chrome',
      a.onlineReady() &&
        !browserSwitches[0].checked &&
        browserSwitches[1].checked
    );
    const browserAPI = a.api;
    try {
      a.api = async function (path, ...args) {
        if (path === '/v1/browser/preferences')
          throw Error('Synthetic failure');
        return browserAPI.call(a, path, ...args);
      };
      await switchBrowser(0, true);
      check(
        'Failed browser save restores the actual switch state and shows an error',
        !browserSwitches[0].checked &&
          !storeStatus.hidden &&
          storeStatus.textContent.startsWith(
            en ? 'Browser settings were not saved:' : '浏览器设置未保存：'
          )
      );
    } finally {
      a.api = browserAPI;
    }
    await switchBrowser(0, true);
    a.settings.tinyfish.has_key = previousCloudKey;
    a.settings.openalex.enabled = previousOpenAlex;
    v.renderComposer();
    browserState = await a.api('/v1/browser');
    check(
      'Both browser switches recover',
      browserState.enabled.Chrome && browserState.enabled.Edge
    );
    root.querySelector('[data-settings-tab=online]').click();
    await wait(
      () => !browserPanel.closest('[role=tabpanel]').hidden,
      'online tab'
    );
    browserPanel.scrollIntoView({ block: 'start' });
    await sleep(100);
    await shot(prefs, browserPanel, 'browser-stores-localized.png');
    root.querySelector('[data-settings-tab=skills]').click();
    const skillPanel = root.querySelector('.zra-review-settings');
    const skillSwitch = skillPanel.querySelector('input[role=switch]');
    for (const enabled of [false, true]) {
      skillSwitch.checked = enabled;
      skillSwitch.dispatchEvent(new prefs.Event('change', { bubbles: true }));
      await wait(() => !skillSwitch.disabled, 'skill switch saved');
      check(
        'Skill row keeps the original persisted toggle: ' + enabled,
        (await a.api(a.path('/settings'))).review_skill.enabled === enabled
      );
    }
    check(
      'Skills header is localized without badges, built-in switch stays independent',
      !skillPanel.querySelector('img,.zra-note,button') &&
        skillPanel.querySelector('h3').textContent ===
          skillSwitch.getAttribute('aria-label') &&
        !skillPanel.querySelector('.zra-skill-badge') &&
        skillPanel
          .closest('.zra-skill-import')
          .querySelector('.zra-section-header h2').textContent ===
          (en ? 'Installed skills' : '已安装技能') &&
        skillPanel
          .closest('.zra-skill-import')
          .querySelector('.zra-import-skill').textContent ===
          (en ? '+ Import skill' : '+ 导入技能')
    );
    skillPanel.scrollIntoView({ block: 'start' });
    await sleep(100);
    await shot(prefs, skillPanel, 'skill-row-localized.png');
    const before = JSON.stringify(await a.api(a.path('/settings')));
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
      'Changing language preserves both browser icons',
      browserPanel.querySelectorAll('.zra-browser-stores img').length === 2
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
