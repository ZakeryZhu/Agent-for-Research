/* exported startup, shutdown, install, uninstall */
// Real Zotero settings in a disposable profile. All service requests stay on loopback.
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
    report = { phase: 'processing', checks: [] };
  let win;
  const check = (name, ok) => {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  };
  async function wait(fn, label) {
    for (let i = 0; i < 300; i++) {
      const v = await fn();
      if (v) return v;
      await sleep(40);
    }
    throw Error('Timeout ' + label);
  }
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    await a.connect(false);
    const defaults = JSON.parse(JSON.stringify(a.settings));
    const alternative = {
      ...defaults.chat_models[0],
      id: 'alternate-fixture',
      name: 'Alternate model',
      model: 'deepseek-v4-pro'
    };
    a.settings = await a.api(a.path('/settings'), 'PUT', {
      ...defaults,
      chat_models: [...defaults.chat_models, alternative]
    });
    const originalDefault = a.settings.default_model_choice;
    const fixture = async () => {
      const r = await main.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/state');
      return r.json();
    };
    const requests = async (tail) =>
      (await fixture()).requests.filter((r) => r.path.endsWith(tail));
    const baseline = (await fixture()).requests.length;
    await main.fetch(
      env.get('ZRA_UI_FIXTURE') + '/fixture/clear-authorization'
    );
    let approve = false;
    const prompts = [];
    a.confirmProcessing = (title, message) => {
      prompts.push({ title, message });
      return approve;
    };
    win = Zotero.Utilities.Internal.openPreferences(a.pane);
    const root = await wait(
      () => win.document.getElementById('zra-settings'),
      'settings'
    );
    await wait(() => root.querySelector('.zra-locations'), 'rendered');
    const frame = () =>
      new Promise((r) =>
        win.requestAnimationFrame(() => win.requestAnimationFrame(r))
      );
    async function click(node) {
      node.scrollIntoView({ block: 'center' });
      await frame();
      const b = node.getBoundingClientRect();
      check('Pointer target visible', b.width > 0 && b.height > 0);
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
    const language = root.querySelector('.zra-language-settings'),
      processing = root.querySelector('.zra-processing-settings'),
      skill = root.querySelector('.zra-review-settings');
    const connection = language.previousElementSibling,
      connectionStatus = connection.querySelector('[data-status=runtime]'),
      reconnect = connection.querySelector('[data-action=retry-runtime]');
    const connected = connectionStatus?.textContent;
    check(
      'Connection status and retry share the row above language',
      connection.classList.contains('zra-runtime-connection') &&
        connectionStatus &&
        reconnect &&
        !language.open
    );
    check(
      'Language offers three direct radio choices with no nested dropdown',
      [...language.querySelectorAll('input[type=radio]')]
        .map((o) => o.value)
        .join(',') === 'auto,zh-CN,en-US' && !language.querySelector('select')
    );
    await click(language.firstElementChild);
    check(
      'One click exposes all three language choices',
      language.open &&
        [...language.querySelectorAll('.zra-language-choice')].every(
          (n) => n.getBoundingClientRect().height > 0
        )
    );
    const choice = language.querySelector('input[value="en-US"]');
    await click(choice);
    check(
      'Clicking a language persists the preference',
      a.getPref('uiLanguage') === 'en-US' && choice.checked
    );
    await click(language.firstElementChild);
    check(
      'Skill follows processing and is collapsible',
      processing.nextElementSibling === skill &&
        skill.localName === 'details' &&
        !skill.open &&
        skill.firstElementChild.textContent === 'Skill'
    );
    check(
      'Processing roles have requested order',
      [...processing.querySelectorAll(':scope > fieldset')]
        .map((n) => n.dataset.role)
        .join(',') === 'rerank,embedding,ocr'
    );
    check(
      'Old global save controls and automatic PDF blurb removed',
      !root.querySelector('[data-action=save-model-settings]') &&
        !root.querySelector('[data-action=save-test-model]') &&
        !root.textContent.includes('文库中的 PDF 自动同步')
    );
    const opening = (await fixture()).requests.slice(baseline);
    check(
      'Opening settings neither grants scope nor starts OCR',
      !opening.some(
        (r) =>
          (r.method === 'PUT' && r.path.endsWith('/authorization')) ||
          r.path.endsWith('/index/ocr-control')
      ) && prompts.length === 0
    );
    await click(processing.firstElementChild);
    const cloud = root.querySelector('[data-ocr-mode=cloud]'),
      local = root.querySelector('[data-ocr-mode=local]'),
      key = root.querySelector('[data-field=mineru-key]'),
      save = root.querySelector('[data-action=save-mineru]'),
      ocr = root.querySelector('[data-action=toggle-ocr]'),
      vector = root.querySelector('[data-action=toggle-vector]');
    await click(cloud);
    key.value = 'synthetic-mineru-key';
    await click(save);
    await wait(() => !save.disabled, 'key saved');
    check(
      'Cloud key save is explicit but does not authorize OCR',
      (await requests('/settings/mineru')).length === 1 &&
        (await requests('/index/ocr-control')).length === 0 &&
        prompts.length === 0
    );
    await click(ocr);
    await wait(() => !ocr.disabled, 'declined');
    check(
      'Declining cloud permission starts no task',
      prompts.length === 1 &&
        (await requests('/index/ocr-control')).length === 0
    );
    approve = true;
    await click(ocr);
    await wait(() => !ocr.disabled, 'cloud started');
    let control = (await requests('/index/ocr-control')).at(-1);
    check(
      'Starting cloud explicitly authorizes all collections',
      control.body.mode === 'cloud' &&
        !control.body.paused &&
        control.body.consent &&
        (await requests('/authorization'))
          .filter((r) => r.method === 'PUT')
          .at(-1)
          .body.rules.every((r) => !r.collection_key)
    );
    await click(ocr);
    await wait(() => !ocr.disabled, 'cloud paused');
    check(
      'Pause does not request consent again',
      (await requests('/index/ocr-control')).at(-1).body.paused &&
        prompts.length === 2
    );
    await click(local);
    check(
      'Changing OCR radio does not start it',
      (await requests('/index/ocr-control')).length === 2
    );
    await click(ocr);
    await wait(() => !ocr.disabled, 'local started');
    check(
      'Local OCR gets independent first-use consent',
      prompts.length === 3 &&
        (await requests('/index/ocr-control')).at(-1).body.mode === 'local'
    );
    await click(vector);
    await wait(() => !vector.disabled, 'vector pause');
    check(
      'Vector pause leaves OCR running',
      (await a.api(a.path('/index'))).queues.ocr_paused === false &&
        (await requests('/index/control')).at(-1).body.paused
    );
    await click(vector);
    await wait(() => !vector.disabled, 'vector resume');
    check(
      'Vector resume leaves OCR choice and consent unchanged',
      (await a.api(a.path('/index'))).queues.ocr_mode === 'local' &&
        prompts.length === 3
    );
    await click(ocr);
    await wait(() => !ocr.disabled, 'local pause');
    const models = root.querySelector('.zra-model-catalog');
    await click(models.firstElementChild);
    const selected = models.querySelector(
        '[data-chat-model-id=alternate-fixture]'
      ),
      test = selected.querySelector('[data-action=test-chat-model]'),
      remove = selected.querySelector('[data-action=remove-chat-model]');
    check(
      'Each model has adjacent Test and save / Remove actions',
      [...models.querySelectorAll('.zra-selected-model')].every(
        (n) =>
          n.querySelector('[data-action=test-chat-model]') &&
          n.querySelector('[data-action=remove-chat-model]')
      ) && test.nextElementSibling === remove
    );
    await click(test);
    await wait(() => !test.disabled, 'model tested');
    check(
      'Model test targets chosen model without changing default',
      (await requests('/settings/test-model/alternate-fixture')).length === 1 &&
        a.settings.default_model_choice === originalDefault
    );
    const modelStatus = selected.querySelector('[data-status=chat-model]');
    check(
      'Model save/test result stays with that model; connection is unchanged',
      modelStatus.dataset.kind === 'success' &&
        !!modelStatus.textContent &&
        connectionStatus.textContent === connected &&
        !root.querySelector(':scope > .zra-feedback')
    );
    const originalAPI = a.api;
    try {
      a.api = async function (path, ...args) {
        return path.endsWith('/settings/test-model/alternate-fixture')
          ? { ok: false, error: 'synthetic model test failure' }
          : originalAPI.call(this, path, ...args);
      };
      await click(test);
      await wait(() => !test.disabled, 'model failure shown');
      check(
        'Failed model test remains local and does not look like a runtime failure',
        modelStatus.dataset.kind === 'error' &&
          modelStatus.textContent.includes('synthetic model test failure') &&
          connectionStatus.textContent === connected
      );
    } finally {
      a.api = originalAPI;
    }
    const originalConnect = a.connect;
    try {
      a.connect = async () => {
        throw Error('synthetic runtime reconnect failure');
      };
      await click(reconnect);
      await wait(() => !reconnect.disabled, 'retry failed');
      check(
        'Runtime retry failure updates only its own status',
        connectionStatus.textContent ===
          'synthetic runtime reconnect failure' &&
          modelStatus.textContent.includes('synthetic model test failure')
      );
    } finally {
      a.connect = originalConnect;
      a.runtimeStatus(connected);
    }
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      for (const p of root.querySelectorAll('details')) p.open = true;
      await frame();
      check(
        'Expanded settings fit ' + width + 'px',
        root.scrollWidth <= root.clientWidth + 1
      );
    }
    root.style.width = '';
    for (const p of root.querySelectorAll('details')) p.open = false;
    processing.open = true;
    processing.scrollIntoView();
    await frame();
    async function capture(name) {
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
    await capture('processing-settings.png');
    cloud.click();
    root.querySelector('.zra-ocr-settings').scrollIntoView();
    await frame();
    await capture('cloud-ocr-settings.png');
    processing.open = false;
    models.open = true;
    models.scrollIntoView();
    await frame();
    await capture('model-actions.png');
    models.open = false;
    language.open = true;
    root.scrollIntoView();
    await frame();
    await capture('settings-overview.png');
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
