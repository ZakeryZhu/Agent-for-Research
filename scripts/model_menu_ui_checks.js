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
    PathUtils.join(dir, 'library').replaceAll('\\', '/')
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
  function rectangle(node) {
    const r = node.getBoundingClientRect();
    return {
      left: r.left,
      top: r.top,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height
    };
  }
  async function snapshot(v, name) {
    const b = v.box.getBoundingClientRect(),
      c = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    c.width = Math.ceil(b.width);
    c.height = Math.ceil(b.height);
    c.getContext('2d').drawWindow(
      win,
      b.x + win.scrollX,
      b.y + win.scrollY,
      c.width,
      c.height,
      'white'
    );
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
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
  const fix = async () => {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/state');
    return r.json();
  };
  let v;
  try {
    win.document.title =
      'ZRA isolated model-menu test · ' + dir.split(/[\\/]/).pop();
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    v = a.views.get(win);
    win.resizeTo(1140, 860);
    win.focus();
    await sleep(200);
    const startingState = await fix(),
      startingTasks = startingState.requests.filter(
        (r) => r.method === 'POST' && r.path.endsWith('/tasks')
      ).length;
    const startingConversation = a.conversation,
      draft = '模型菜单布局验收：保留草稿，不发送。';
    const cap = {
      mode: 'effort',
      choices: ['default', 'none', 'low', 'high', 'max'],
      identity: { api_protocol: 'chat_completions' }
    };
    const choices = [
      {
        id: 'menu-flash',
        name: 'DeepSeek-V4.1-Flash',
        model: 'deepseek-flash',
        connection: 'ds',
        reasoning_capabilities: cap
      },
      {
        id: 'menu-glm',
        name: 'zai-org/GLM-5.3-Flash',
        model: 'zai-org/GLM-5.3-Flash',
        connection: 'sf',
        reasoning_capabilities: cap
      }
    ];
    a.settings.chat_models = choices;
    a.settings.default_model_choice = 'menu-flash';
    a.modelChoice = 'menu-flash';
    a.model = 'deepseek-flash';
    a.draft = draft;
    a.render();
    let trustedClick = false,
      trustedKey = false;
    v.model.list.addEventListener('click', (e) => {
      trustedClick = trustedClick || e.isTrusted;
    });
    v.modelMenu.addEventListener('keydown', (e) => {
      trustedKey = trustedKey || e.isTrusted;
    });
    await click(v.modelButton);
    await wait(() => !v.modelMenu.hidden, 'open menu');

    async function layout(label, width, imageName) {
      report.phase = label;
      a.resizePanel(win, width, true);
      v.resizeInput();
      v.model.list.scrollTop = 0;
      v.modelMenu.scrollTop = 0;
      await frame();
      const rows = [...v.model.buttons.values()].map((button) => {
        const info = button.querySelector('.zra-model-info'),
          style = win.getComputedStyle(button);
        return {
          id: button.dataset.modelChoice,
          button: rectangle(button),
          info: rectangle(info),
          title: rectangle(info.firstElementChild),
          subtitle: rectangle(info.lastElementChild),
          text: {
            title: info.firstElementChild.textContent,
            subtitle: info.lastElementChild.textContent
          },
          style: {
            height: style.height,
            maxHeight: style.maxHeight,
            lineHeight: style.lineHeight,
            whiteSpace: style.whiteSpace,
            flexShrink: style.flexShrink
          }
        };
      });
      const geometry = {
        label,
        requestedWidth: width,
        sidebar: rectangle(v.box),
        menu: rectangle(v.modelMenu),
        list: rectangle(v.model.list),
        listScroll: {
          height: v.model.list.scrollHeight,
          clientHeight: v.model.list.clientHeight,
          width: v.model.list.scrollWidth,
          clientWidth: v.model.list.clientWidth
        },
        rows
      };
      report.geometry.push(geometry);
      await snapshot(v, imageName);
      const inside = (outer, inner) =>
        inner.top >= outer.top - 1 &&
        inner.bottom <= outer.bottom + 1 &&
        inner.left >= outer.left - 1 &&
        inner.right <= outer.right + 1;
      check(
        label + ': every title and subtitle fits its model row',
        rows.every(
          (r) =>
            inside(r.button, r.title) &&
            inside(r.button, r.subtitle) &&
            inside(r.button, r.info)
        )
      );
      check(
        label + ': title and subtitle do not overlap',
        rows.every((r) => r.title.bottom <= r.subtitle.top + 1)
      );
      check(
        label + ': adjacent model rows do not overlap',
        rows.every(
          (r, i) => !i || rows[i - 1].button.bottom <= r.button.top + 1
        )
      );
      check(
        label + ': model menu remains inside sidebar horizontally',
        geometry.menu.left >= geometry.sidebar.left - 1 &&
          geometry.menu.right <= geometry.sidebar.right + 1
      );
      check(
        label + ': no horizontal model-list overflow',
        v.model.list.scrollWidth <= v.model.list.clientWidth + 1
      );
      check(
        label + ': controls preserve current conversation and draft',
        a.conversation === startingConversation &&
          a.draft === draft &&
          v.input.value === draft
      );
      return geometry;
    }

    const normal = await layout('normal-549', 549, 'model-menu-normal.png');
    check(
      'Model title and provider subtitle match reported menu',
      normal.rows[0].text.title === 'DeepSeek-V4.1-Flash' &&
        normal.rows[0].text.subtitle === 'DeepSeek · deepseek-flash' &&
        normal.rows[1].text.title === 'zai-org/GLM-5.3-Flash' &&
        normal.rows[1].text.subtitle === 'SiliconFlow'
    );
    await layout('normal-320', 320, 'model-menu-narrow.png');
    await click(v.model.buttons.get('menu-glm'));
    check(
      'Trusted pointer selects second model',
      trustedClick && a.modelChoice === 'menu-glm'
    );
    await key(v.model.buttons.get('menu-glm'), 'Home');
    check(
      'Home moves keyboard focus to first model',
      win.document.activeElement === v.model.buttons.get('menu-flash')
    );
    await key(win.document.activeElement, 'Enter');
    check(
      'Enter selects keyboard-focused model',
      trustedKey && a.modelChoice === 'menu-flash'
    );
    await key(
      v.effortChoices.querySelector('[data-effort="default"]'),
      'ArrowRight'
    );
    check(
      'Native arrow key selects reasoning level',
      a.selectedReasoning() === 'none' &&
        v.effortChoices
          .querySelector('[data-effort="none"]')
          .getAttribute('aria-checked') === 'true'
    );

    const longName =
      'research-organization/Very-Long-Multilingual-Research-Model-中文模型名称-Extended-Context-2026';
    a.settings.chat_models = [
      ...choices,
      ...Array.from({ length: 10 }, (_, i) => ({
        id: 'menu-long-' + i,
        name: longName + '-' + i,
        model: 'research/long-context-' + i,
        connection: 'sf',
        reasoning_capabilities: cap
      }))
    ];
    a.render();
    const narrow = await layout(
      'many-long-320',
      320,
      'model-menu-many-narrow.png'
    );
    const longRow = narrow.rows.find((r) => r.id === 'menu-long-0');
    check(
      'Long model name wraps onto multiple lines',
      longRow.title.height > parseFloat(longRow.style.lineHeight) * 1.5
    );
    check(
      'Many models use a scrollable list',
      narrow.listScroll.height > narrow.listScroll.clientHeight + 10
    );
    const last = v.model.buttons.get('menu-long-9');
    await click(last);
    check(
      'Last model remains reachable and selectable by pointer',
      a.modelChoice === 'menu-long-9' && v.model.list.scrollTop > 0
    );
    await snapshot(v, 'model-menu-last.png');
    await key(last, 'Home');
    await key(win.document.activeElement, 'Enter');
    check(
      'Keyboard returns from scrolled list to first model',
      a.modelChoice === 'menu-flash' &&
        win.document.activeElement === v.model.buttons.get('menu-flash')
    );
    await layout('many-long-549', 549, 'model-menu-many-wide.png');
    await key(v.model.buttons.get('menu-flash'), 'Escape');
    check(
      'Escape closes menu and preserves draft',
      v.modelMenu.hidden && a.draft === draft && v.input.value === draft
    );
    await click(v.modelButton);
    check(
      'Menu reopens with selected model and reasoning intact',
      !v.modelMenu.hidden &&
        a.modelChoice === 'menu-flash' &&
        a.selectedReasoning() === 'none'
    );
    const en = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    a.settings.connections.push({
      id: 'bigmodel',
      name: en ? '智谱（GLM）' : 'BigModel (GLM)',
      provider: 'openai_compatible',
      base_url: 'https://open.bigmodel.cn/api/paas/v4'
    });
    a.settings.chat_models = [
      choices[0],
      { ...choices[1], connection: 'bigmodel' }
    ];
    a.render();
    await frame();
    check(
      'GLM menu subtitle uses the localized name of its actual provider',
      v.model.buttons.get('menu-glm').querySelector('.zra-model-info small')
        .textContent === (en ? 'BigModel (GLM)' : '智谱（GLM）')
    );
    const endingState = await fix();
    check(
      'Layout and selection never create a research/model request',
      endingState.requests.filter(
        (r) => r.method === 'POST' && r.path.endsWith('/tasks')
      ).length === startingTasks &&
        !endingState.requests.some(
          (r) =>
            r.path.includes('/settings/test/') ||
            r.path.endsWith('/settings/models')
        )
    );
    check(
      'Final conversation and draft unchanged',
      a.conversation === startingConversation &&
        a.draft === draft &&
        v.input.value === draft
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
    if (v)
      try {
        await snapshot(v, 'model-menu-failure.png');
      } catch {
        /* Best-effort cleanup of the isolated test profile. */
      }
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
