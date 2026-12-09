/* exported startup, shutdown, install, uninstall */
// Exercise the real preferences host using a disposable profile and local fixtures.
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
  const main = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => main.setTimeout(r, ms)),
    report = { phase: 'settings-layout', checks: [], geometry: [] };
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  async function wait(fn, label) {
    for (let i = 0; i < 300; i++) {
      const value = fn();
      if (value) return value;
      await sleep(60);
    }
    throw Error('Timeout: ' + label);
  }
  let win;
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    await a.connect(false);
    const before = JSON.stringify(await a.api(a.path('/settings')));
    win = Zotero.Utilities.Internal.openPreferences(a.pane);
    const root = await wait(
      () => win.document.getElementById('zra-settings'),
      'preference root'
    );
    await wait(() => root.querySelector('.zra-locations'), 'settings rendered');
    const frame = () =>
      new Promise((r) => {
        const timer = win.setTimeout(r, 100);
        win.requestAnimationFrame(() =>
          win.requestAnimationFrame(() => {
            win.clearTimeout(timer);
            r();
          })
        );
      });
    const click = async (node) => {
      node.scrollIntoView({ block: 'center' });
      await frame();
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
      await frame();
    };
    const pane = root.closest('.pane-container'),
      headings = [...pane.querySelectorAll('h1,h2')].filter(
        (n) => n.textContent === 'Agent for Research'
      );
    check(
      'Native preferences show exactly one bold page title',
      headings.length === 1 &&
        Number(win.getComputedStyle(headings[0]).fontWeight) >= 700
    );
    const modelServices = root.querySelector('.zra-model-services'),
      api = modelServices.querySelector('.zra-service-settings'),
      clients = modelServices.querySelector('.zra-client-settings'),
      panels = [modelServices, api, root.querySelector('.zra-online-settings')];
    check(
      'Model services contains API connection and direct client sections',
      api.parentElement === modelServices &&
        clients?.parentElement === modelServices &&
        api.firstElementChild.textContent === 'API连接' &&
        clients.firstElementChild.textContent === '客户端直连' &&
        api.contains(root.querySelector('.zra-model-catalog'))
    );
    check(
      'Each API connection has model discovery directly after credentials',
      [...api.querySelectorAll('.zra-service-card')].every((card) =>
        card
          .querySelector('.zra-service-row')
          .nextElementSibling?.classList.contains('zra-model-browser')
      )
    );
    check(
      'Direct clients include Harness and omit the default answer selector',
      clients.querySelectorAll('.zra-client-card').length === 4 &&
        clients.querySelector('[data-client=deepseek]') &&
        !clients.querySelector('[data-field=client-default]') &&
        clients.textContent.includes(
          '登陆Agent客户端，保存并连接，可自行选择客户端模型也可跟随客户端默认选择，用量按客户端套餐计费。'
        )
    );
    for (const panel of panels) {
      const summary = panel.querySelector(':scope > summary'),
        label = summary.textContent;
      panel.open = false;
      await click(summary);
      check(label + ' opens with pointer', panel.open);
      await click(summary);
      check(label + ' collapses with pointer', !panel.open);
      await click(summary);
      check(label + ' expands again with pointer', panel.open);
    }
    const online = panels[2],
      tiny = online.querySelector('.zra-tinyfish-settings'),
      browser = online.querySelector('.zra-browser-settings');
    check(
      'Online search contains both requested subtitles',
      tiny.querySelector('legend').textContent === 'Tinyfish·公网检索' &&
        browser.querySelector('h3').textContent === '浏览器插件·定向检索'
    );
    check(
      'Browser installation keeps its five steps and both actions',
      browser.querySelectorAll('ol > li').length === 5 &&
        browser.querySelector('[data-action=prepare-browser-extension]') &&
        browser.querySelector('[data-action=refresh-browser-connection]')
    );
    const review = root.querySelector('.zra-review-settings'),
      processing = root.querySelector('.zra-processing-settings');
    check(
      'Document processing follows online search; collapsible Skill follows processing',
      online.nextElementSibling === processing &&
        processing.nextElementSibling === review &&
        review.localName === 'details' &&
        review.firstElementChild.textContent === 'Skill'
    );
    const password = tiny.querySelector('input[type=password]');
    password.value = 'synthetic-unsaved-draft';
    const model = root.querySelector('.zra-model-catalog [data-field=model]'),
      originalModel = model.value;
    model.value = 'unsaved-synthetic-model';
    for (const panel of [online, panels[1]]) {
      await click(panel.firstElementChild);
      await click(panel.firstElementChild);
    }
    check(
      'Collapsing and reopening preserves unsaved Key and model input',
      password.value === 'synthetic-unsaved-draft' &&
        model.value === 'unsaved-synthetic-model'
    );
    password.value = '';
    model.value = originalModel;
    check(
      'Disclosure interactions do not save settings',
      JSON.stringify(await a.api(a.path('/settings'))) === before
    );
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await frame();
      for (const panel of panels) {
        check(
          panel.firstElementChild.textContent + ' fits ' + width + 'px',
          panel.scrollWidth <= panel.clientWidth + 1
        );
      }
      const controls = [...tiny.querySelectorAll('button')];
      check(
        'Tinyfish buttons have space between them at ' + width + 'px',
        controls.every(
          (node, i) =>
            !i ||
            (() => {
              const a = controls[i - 1].getBoundingClientRect(),
                b = node.getBoundingClientRect();
              return b.left >= a.right + 8 || b.top >= a.bottom + 8;
            })()
        )
      );
      report.geometry.push({
        width,
        scroll: root.scrollWidth,
        client: root.clientWidth
      });
      check(
        'Full settings fit ' + width + 'px',
        root.scrollWidth <= root.clientWidth + 1
      );
    }
    root.style.width = '';
    for (const panel of panels) panel.open = false;
    headings[0].scrollIntoView();
    await frame();
    async function screenshot(name) {
      const canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
      canvas.width = win.innerWidth;
      canvas.height = win.innerHeight;
      canvas
        .getContext('2d')
        .drawWindow(win, 0, 0, canvas.width, canvas.height, 'white');
      await IOUtils.write(
        PathUtils.join(dir, name),
        Uint8Array.from(
          atob(canvas.toDataURL('image/png').split(',')[1]),
          (c) => c.charCodeAt(0)
        )
      );
    }
    await screenshot('settings-collapsed.png');
    modelServices.open = true;
    api.open = true;
    modelServices.scrollIntoView();
    await frame();
    await screenshot('settings-api-connection.png');
    clients.open = true;
    clients.scrollIntoView();
    await frame();
    await screenshot('settings-direct-clients.png');
    online.open = true;
    online.scrollIntoView();
    await frame();
    await screenshot('settings-online-expanded.png');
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
