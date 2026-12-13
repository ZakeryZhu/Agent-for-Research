/* exported startup, shutdown, install, uninstall */
function startup() {
  void runChecks();
}
async function runChecks() {
  const env = Components.classes[
    '@mozilla.org/process/environment;1'
  ].getService(Components.interfaces.nsIEnvironment);
  const dir = env.get('ZRA_UI_TEST_DIR');
  if (!dir) return;
  await Zotero.initializationPromise;
  if (
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
    PathUtils.join(dir, 'library').replaceAll('\\', '/')
  )
    return;
  const main = Zotero.getMainWindow();
  const sleep = (ms) => new Promise((r) => main.setTimeout(r, ms));
  const report = { phase: 'preview', checks: [] };
  let win;
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  async function wait(fn, label) {
    for (let i = 0; i < 250; i++) {
      const value = fn();
      if (value) return value;
      await sleep(60);
    }
    throw Error('Timeout: ' + label);
  }
  try {
    const app = await wait(() => Zotero.ZRA, 'plugin');
    await app.connect(false);
    const fixture = await app.api(app.path('/settings'));
    fixture.connections.push({
      id: 'kimi-legacy',
      name: '自定义服务',
      provider: 'openai_compatible',
      base_url: 'https://api.moonshot.cn/v1',
      api_key: 'fixture-kimi'
    });
    fixture.connections.push({
      id: 'glm',
      name:
        env.get('ZRA_UI_LANGUAGE') === 'en-US' ? '智谱（GLM）' : 'Zhipu (GLM)',
      provider: 'openai_compatible',
      base_url: 'https://open.bigmodel.cn/api/paas/v4/',
      api_key: 'fixture-glm'
    });
    const glmModel = {
      id: 'glm-test',
      name: 'glm-5.3-flash',
      model: 'glm-5.3-flash',
      connection: 'glm'
    };
    fixture.chat_models.push(glmModel);
    app.settings = await app.api(app.path('/settings'), 'PUT', fixture);
    const before = JSON.stringify(await app.api(app.path('/settings')));
    win = Zotero.Utilities.Internal.openPreferences(app.pane);
    const root = await wait(
      () => win.document.getElementById('zra-settings'),
      'root'
    );
    await wait(() => root.querySelector('[data-action=toggle-ocr]'), 'render');
    const tab = (id) =>
      root.querySelector('[role=tab][data-settings-tab=' + id + ']');
    const pick = async (id) => {
      tab(id).click();
      await wait(() => tab(id).getAttribute('aria-selected') === 'true', id);
      await sleep(100);
    };
    const screenshot = async (name) => {
      root.scrollIntoView({ block: 'start' });
      await sleep(150);
      const rect = root.getBoundingClientRect();
      const canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
      canvas.width = Math.floor(rect.width);
      canvas.height = Math.floor(
        Math.min(rect.height, win.innerHeight - Math.max(0, rect.top))
      );
      canvas
        .getContext('2d')
        .drawWindow(
          win,
          rect.x,
          Math.max(0, rect.y),
          canvas.width,
          canvas.height,
          '#fff'
        );
      await IOUtils.write(
        PathUtils.join(dir, name),
        Uint8Array.from(
          atob(canvas.toDataURL('image/png').split(',')[1]),
          (c) => c.charCodeAt(0)
        )
      );
    };
    const en = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    const brand = root.querySelector('.zra-settings-brand');
    const logo = brand.querySelector('img');
    await wait(() => logo.naturalWidth >= 128, 'high-resolution logo');
    const runtime = root.querySelector('.zra-runtime-connection');
    check(
      'Top navigation shows localized labels above one panel',
      root.firstElementChild.nextElementSibling.getAttribute('role') ===
        'tablist' &&
        tab('interface').textContent === (en ? 'Appearance' : '界面设置') &&
        root.querySelectorAll('[role=tabpanel]:not([hidden])').length === 1
    );
    const heading = root
      .closest('.pane-container')
      .querySelector(':scope > h1');
    check(
      'Header shows the product logo, name and live runtime pill',
      win.getComputedStyle(heading).display === 'none' &&
        brand.textContent === 'Agent for Research' &&
        brand.parentElement.contains(runtime) &&
        runtime.dataset.connected === 'true' &&
        !runtime.hidden &&
        runtime.querySelector('button').getAttribute('aria-label')
    );
    tab('interface').dispatchEvent(
      new win.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })
    );
    await wait(
      () => tab('models').getAttribute('aria-selected') === 'true',
      'keyboard switch'
    );
    check(
      'Keyboard selects Models and updates tab order',
      tab('models').tabIndex === 0 && tab('interface').tabIndex === -1
    );
    check(
      'Every tab has a vector icon and Web search uses its concise localized name',
      [...root.querySelectorAll('[role=tab]')].every((node) =>
        node.querySelector('svg[aria-hidden=true] path')
      ) && tab('online').textContent === (en ? 'Web search' : '联网检索')
    );
    const api = root.querySelector('.zra-service-settings');
    const glm = api.querySelector('[data-connection-id=glm]');
    const glmLabel = en ? 'BigModel (GLM)' : '智谱（GLM）';
    check(
      'Saved BigModel defaults follow the UI language across settings and chat',
      glm.querySelector('.zra-card-heading strong').textContent === glmLabel &&
        glm.querySelector('.zra-provider-trigger').textContent === glmLabel &&
        glm.querySelector('[data-provider=zhipu]').textContent === glmLabel &&
        glm.querySelector('[data-field=name]').value === glmLabel &&
        app.chatModelTitle(glmModel).includes(glmLabel)
    );
    check(
      'Model summaries distinguish one model from multiple models',
      glm.querySelector('.zra-card-caption').textContent ===
        (en ? '1 model added' : '已添加 1 个模型') + ' · glm-5.3-flash' &&
        api
          .querySelector('[data-connection-id=sf] .zra-card-caption')
          .textContent.startsWith(en ? '2 models added' : '已添加 2 个模型')
    );
    const kimi = api.querySelector('[data-connection-id=kimi-legacy]');
    const kimiTitle = kimi.querySelector('.zra-card-heading strong');
    check(
      'Known Moonshot endpoint replaces the generic legacy title',
      kimiTitle.textContent === 'Moonshot (Kimi)' &&
        !kimi.querySelector('.zra-settings-badge').hidden
    );
    const alias = kimi.querySelector('[data-field=name]');
    alias.value = 'My Kimi';
    alias.dispatchEvent(new win.Event('input', { bubbles: true }));
    check(
      'Custom aliases are preserved for a recognized provider',
      kimiTitle.textContent === 'My Kimi'
    );
    alias.value = '自定义服务';
    alias.dispatchEvent(new win.Event('input', { bubbles: true }));
    const menu = api.querySelector('.zra-provider');
    const trigger = menu.querySelector('button');
    const provider = menu.querySelector('select');
    const key = api.querySelector('[data-field=api_key]');
    check(
      'API and four direct clients are in Model services',
      root.querySelectorAll(
        '#zra-panel-models details.zra-client-card:not([open])'
      ).length === 4 && !root.querySelector('[data-action=save-clients]')
    );
    const clientIcons = [
      ...root.querySelectorAll('.zra-client-card summary img')
    ];
    await wait(
      () => clientIcons.every((icon) => icon.complete && icon.naturalWidth > 0),
      'client icons'
    );
    check(
      'All four clients show bundled vector brand icons',
      clientIcons.length === 4 &&
        clientIcons.every((icon) => icon.src.endsWith('.svg'))
    );
    check(
      'Redundant descriptions are absent',
      !api.textContent.includes('选平台 →') &&
        !api.textContent.includes('输入模型名称即可检索') &&
        !api.textContent.includes('获取模型列表不运行研究任务') &&
        !api.querySelector('[data-current-chat-model]')
    );
    const card = api.querySelector('.zra-service-card');
    const summary = card.querySelector('summary');
    check(
      'Saved providers are initially collapsed with a model summary',
      !card.open &&
        summary.querySelector('.zra-card-caption').textContent &&
        !key.getBoundingClientRect().height
    );
    await screenshot('settings-models-collapsed.png');
    summary.click();
    await sleep(50);
    const fetch = card.querySelector('[data-action=fetch-models]');
    const search = card.querySelector('[data-field=model-search]');
    const apply = card.querySelector('[data-action=apply-model-selection]');
    const rects = [trigger, key, fetch, search].map((node) =>
      node.getBoundingClientRect()
    );
    report.serviceGeometry = rects.map((r) => r.toJSON());
    report.serviceMargins = [key, key.parentElement, fetch].map((node) => {
      const style = win.getComputedStyle(node);
      return { margin: style.margin, width: style.width };
    });
    await screenshot('settings-models.png');
    check(
      'Fetch and add actions are grouped with the search field',
      fetch.previousElementSibling === search &&
        fetch.nextElementSibling === apply &&
        Math.abs(rects[2].top - rects[3].top) < 1 &&
        rects.every((r) => Math.abs(r.height - rects[0].height) < 1)
    );
    check(
      'Model list is collapsed and has no default or per-model test actions',
      !api.querySelector('.zra-model-manager').open &&
        !api.querySelector(
          '[data-action=default-chat-model],[data-action=test-chat-model]'
        )
    );
    trigger.click();
    const options = [...menu.querySelectorAll('[data-provider]')];
    await wait(
      () =>
        options.every(
          (o) => !o.querySelector('img') || o.querySelector('img').naturalWidth
        ),
      'provider images'
    );
    check(
      'All 18 providers display bundled icons',
      options.length === 19 &&
        options.filter((o) => o.querySelector('img')).length === 18 &&
        trigger.getAttribute('aria-expanded') === 'true'
    );
    await screenshot('settings-providers.png');
    key.value = 'fixture-draft';
    options.find((o) => o.dataset.provider === 'gemini').click();
    await wait(() => provider.value === 'gemini', 'selection');
    check(
      'Provider selection loads its URL and clears the prior key',
      api.querySelector('[data-field=base_url]').value ===
        'https://generativelanguage.googleapis.com/v1beta/openai' &&
        !key.value &&
        trigger.textContent === 'Google Gemini' &&
        trigger.getAttribute('aria-expanded') === 'false'
    );
    key.value = 'fixture-unsaved-draft';
    summary.click();
    check(
      'Collapsing a provider retains its in-progress key',
      !card.open && key.value === 'fixture-unsaved-draft'
    );
    await pick('interface');
    const field = (name) => root.querySelector('[data-field=' + name + ']');
    const change = (name, value, type = 'change') => {
      const node = field(name);
      node.value = value;
      node.dispatchEvent(new win.Event(type, { bubbles: true }));
    };
    check(
      'Appearance shows language, three themes and colors, font and 14 sizes',
      root.querySelectorAll('#zra-ui-language input').length === 3 &&
        field('interface-theme').options.length === 3 &&
        root.querySelectorAll('input[type=color]').length === 3 &&
        field('interface-font').options.length === 20 &&
        field('chat-font-size').options.length === 14
    );
    const nav = root.querySelector('[role=tablist]');
    const buttons = [...nav.querySelectorAll('[role=tab]')];
    const initialFont = field('interface-font').value;
    const initialWidth = root.style.width;
    check(
      'Document processing retains its full localized label',
      tab('processing').textContent ===
        (en ? 'Document processing' : '文献处理')
    );
    // Include the first pixel past each layout breakpoint plus the pane padding.
    const widths = [
      290, 320, 355, 400, 437, 475, 550, 555, 600, 640, 700, 705, 740, 920
    ];
    report.navigation = [];
    for (const { value } of field('interface-font').options) {
      change('interface-font', value);
      for (const width of widths) {
        root.style.width = width + 'px';
        const failures = buttons.filter((button) => {
          const label = button.querySelector('span');
          const lineHeight = parseFloat(win.getComputedStyle(label).lineHeight);
          return (
            label.scrollHeight > lineHeight + 1 ||
            label.scrollWidth > label.clientWidth + 1 ||
            button.scrollWidth > button.clientWidth + 1
          );
        });
        if (
          failures.length ||
          nav.scrollWidth > nav.clientWidth + 1 ||
          (width >= 555 && buttons[0].offsetTop !== buttons.at(-1).offsetTop)
        )
          report.navigation.push({
            font: value,
            width,
            tabs: failures.map((button) => button.dataset.settingsTab),
            overflow: nav.scrollWidth - nav.clientWidth
          });
      }
    }
    check(
      'Every font keeps complete, single-line tab labels at all pane widths',
      !report.navigation.length
    );
    win.resizeTo(Math.max(win.outerWidth, 1080), win.outerHeight);
    root.style.width = '740px';
    change('interface-font', 'verdana');
    await screenshot('settings-verdana.png');
    root.style.width = initialWidth;
    change('interface-font', initialFont);
    app.show(main);
    const view = app.views.get(main);
    change('interface-theme', 'dark');
    change('interface-background', '#222329', 'input');
    change('interface-foreground', '#f7f6f5', 'input');
    change('interface-accent', '#4a7eff', 'input');
    change('interface-font', 'serif');
    change('chat-font-size', '24');
    check(
      'Appearance updates preferences and the open chat live',
      root.style.getPropertyValue('--paper') === '#222329' &&
        view.box.style.getPropertyValue('--ink') === '#f7f6f5' &&
        view.box.style.getPropertyValue('--accent') === '#4a7eff' &&
        /Georgia/.test(view.box.style.getPropertyValue('--interface-font')) &&
        view.box.style.getPropertyValue('--zra-text-size') === '24px'
    );
    change('interface-font', 'yahei');
    check(
      'A named Chinese font updates the settings and chat',
      app.getPref('interfaceFont') === 'yahei' &&
        view.box.style
          .getPropertyValue('--interface-font')
          .startsWith("'Microsoft YaHei'")
    );
    change('interface-font', 'times');
    check(
      'A named Latin font persists and updates the chat',
      app.getPref('interfaceFont') === 'times' &&
        view.box.style
          .getPropertyValue('--interface-font')
          .startsWith("'Times New Roman'")
    );
    root.querySelector('.zra-appearance-reset').click();
    await wait(() => field('interface-theme').value === 'light', 'reset');
    check(
      'Reset restores default appearance',
      root.style.getPropertyValue('--paper') === '#ffffff' &&
        view.font.value === '17' &&
        app.getPref('interfaceColor-accent') === ''
    );
    await screenshot('settings-appearance.png');
    await pick('models');
    summary.click();
    check(
      'Tabs preserve unsaved inputs',
      provider.value === 'gemini' && key.value === 'fixture-unsaved-draft'
    );
    trigger.click();
    await wait(
      () => trigger.getAttribute('aria-expanded') === 'true',
      'reopen'
    );
    options.find((o) => o.dataset.provider === 'deepseek').click();
    await wait(() => provider.value === 'deepseek', 'restore selection');
    const client = root.querySelector('.zra-client-card');
    client.querySelector('summary').click();
    check(
      'Client card expands to a single save and connect action',
      client.open &&
        client.querySelectorAll('[data-action=check-client]').length === 1
    );
    client.querySelector('summary').click();
    const addConnection = api.querySelector('[data-action=add-connection]');
    addConnection.click();
    await wait(
      () => api.querySelectorAll('.zra-service-card').length > 1,
      'add provider'
    );
    const draft = [...api.querySelectorAll('.zra-service-card')].at(-1);
    check('Adding a provider opens an editable card', draft.open);
    draft.querySelector('[data-action=remove-connection]').click();
    await wait(() => !draft.isConnected, 'remove provider draft');
    for (const width of [320, 550, 700]) {
      root.style.width = width + 'px';
      for (const id of [
        'interface',
        'models',
        'online',
        'processing',
        'skills'
      ]) {
        await pick(id);
        check(
          id + ' fits ' + width + ' px',
          root.scrollWidth <= root.clientWidth + 1
        );
        if (width === 700 && ['models', 'online'].includes(id))
          await screenshot('settings-' + id + '.png');
      }
      const tabs = [...root.querySelectorAll('[role=tab]')];
      const [first] = tabs.map((node) => node.getBoundingClientRect());
      check(
        'All tabs have equal dimensions at ' + width + ' px',
        tabs.every((node) => {
          const rect = node.getBoundingClientRect();
          return (
            Math.abs(rect.width - first.width) <= 1 &&
            Math.abs(rect.height - first.height) <= 1 &&
            node.scrollHeight <= node.clientHeight + 1
          );
        })
      );
      const selected = win.getComputedStyle(tab('skills'));
      report.tabStyle = {
        background: selected.backgroundColor,
        border: selected.borderBottomWidth,
        weight: selected.fontWeight
      };
      const channels = selected.backgroundColor.match(/[\d.]+/g).map(Number);
      const gray = selected.backgroundColor.startsWith('color(srgb')
        ? channels.slice(0, 3).map((n) => n * 255)
        : channels.slice(0, 3);
      check(
        'Selected tab is light gray with normal font weight at ' +
          width +
          ' px',
        gray.every((n) => n >= 210 && n <= 247) &&
          Math.max(...gray) - Math.min(...gray) < 1 &&
          Number.parseFloat(selected.borderBottomWidth) >= 1 &&
          selected.fontWeight === '400'
      );
    }
    check(
      'Settings are not saved by tab navigation or provider selection',
      JSON.stringify(await app.api(app.path('/settings'))) === before
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'report.json'),
    JSON.stringify(report, null, 2)
  );
  win?.close();
  main.setTimeout(
    () => Services.startup.quit(Components.interfaces.nsIAppStartup.eForceQuit),
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
