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
    const english = env.get('ZRA_UI_LANGUAGE') === 'en-US';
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
    await wait(
      () => root.querySelector('[data-action=toggle-ocr]'),
      'rendered'
    );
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
    const language = root.querySelector('#zra-ui-language'),
      processing = root.querySelector('.zra-processing-settings'),
      skill = root.querySelector('.zra-review-settings');
    const connection = root.querySelector('.zra-runtime-connection'),
      connectionStatus = connection.querySelector('[data-status=runtime]'),
      reconnect = connection.querySelector('[data-action=retry-runtime]');
    const connected = connectionStatus?.textContent;
    check(
      'Connection status and retry share the settings header',
      connection.classList.contains('zra-runtime-connection') &&
        connectionStatus &&
        reconnect &&
        root.firstElementChild.contains(connection) &&
        connection.dataset.connected === 'true' &&
        !connection.hidden
    );
    check(
      'Language offers three direct radio choices with no nested dropdown',
      [...language.querySelectorAll('input[type=radio]')]
        .map((o) => o.value)
        .join(',') === 'auto,zh-CN,en-US' && !language.querySelector('select')
    );
    check(
      'Appearance shows all three language choices',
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
    check(
      'Skills has its own tab after Document processing',
      processing.closest('[role=tabpanel]').nextElementSibling ===
        skill.closest('[role=tabpanel]') &&
        skill.closest('[role=tabpanel]').hidden
    );
    check(
      'Processing roles have requested order',
      [...processing.querySelectorAll('.zra-processing-list > fieldset')]
        .map((n) => n.dataset.role)
        .join(',') === 'ocr,embedding,rerank'
    );
    check(
      'Old global save controls and automatic PDF blurb removed',
      !root.querySelector('[data-action=save-model-settings]') &&
        !root.querySelector('[data-action=save-test-model]') &&
        !root.textContent.includes('文库中的 PDF 自动同步') &&
        !root.querySelector('.zra-index-settings,.zra-locations')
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
    await click(root.querySelector('[role=tab][data-settings-tab=processing]'));
    const cloud = root.querySelector('[data-ocr-mode=cloud]'),
      local = root.querySelector('[data-ocr-mode=local]'),
      key = root.querySelector('[data-field=mineru-key]'),
      save = root.querySelector('[data-action=save-mineru]'),
      ocr = root.querySelector('[data-action=toggle-ocr]'),
      vector = root.querySelector('[data-action=toggle-vector]');
    const ocrHeading = ocr.closest('.zra-processing-heading');
    const modes = ocrHeading.querySelector('.zra-ocr-modes');
    const ocrWidth = root.style.width;
    for (const width of [320, 570, 700]) {
      root.style.width = width + 'px';
      await frame();
      const y = (node) => {
        const r = node.getBoundingClientRect();
        return r.top + r.height / 2;
      };
      const narrow = width === 320;
      for (const row of processing.querySelectorAll(
        '.zra-processing-heading'
      )) {
        const title = row.querySelector('h3').getBoundingClientRect();
        const help = row
          .querySelector('.zra-help-trigger')
          .getBoundingClientRect();
        const toggle = row
          .querySelector('[role=switch]')
          .getBoundingClientRect();
        check(
          'Help remains at the top right of ' +
            row.querySelector('h3').textContent +
            ' ' +
            width,
          help.width > 0 &&
            help.left >= title.right - 1 &&
            help.top < title.top + 8 &&
            help.right < toggle.left
        );
      }
      check(
        'OCR title, mode and switch fit ' + width + 'px',
        ocrHeading.scrollWidth <= ocrHeading.clientWidth + 1 &&
          (narrow
            ? modes.getBoundingClientRect().top >=
              ocr.getBoundingClientRect().bottom - 1
            : [ocrHeading.querySelector('h3'), ocr].every(
                (el) => Math.abs(y(el) - y(modes)) < 3
              ))
      );
    }
    root.style.width = ocrWidth;
    await frame();
    const rerank = root.querySelector('[data-role=rerank]');
    const rerankSwitch = rerank.querySelector('[data-action=toggle-rerank]');
    const choose = rerank.querySelector('[data-action=choose-role-model]');
    const picker = rerank.querySelector('[data-picker-for=rerank]');
    check(
      'The local OCR card shows only the segmented selector and header controls',
      root.querySelector('.zra-mineru-settings').hidden &&
        root
          .querySelector('.zra-ocr-settings .zra-ocr-modes')
          .getAttribute('role') === 'radiogroup' &&
        !root.querySelector('.zra-ocr-settings > .zra-note')
    );
    check(
      'Processing switches report their initial real states',
      [rerankSwitch, vector, ocr].every(
        (button) => button.getAttribute('role') === 'switch'
      ) &&
        rerankSwitch.getAttribute('aria-checked') === 'true' &&
        vector.getAttribute('aria-checked') === 'true' &&
        ocr.getAttribute('aria-checked') === 'false'
    );
    for (const role of ['embedding', 'rerank']) {
      const field = processing.querySelector('[data-role=' + role + ']');
      const help = field.querySelector('.zra-help-trigger'),
        tip = field.querySelector('[role=tooltip]');
      check(role + ' help initially hidden', tip.hidden);
      await click(help);
      check(
        role + ' help includes provider setup, model selection and test',
        !tip.hidden &&
          [
            english ? 'Fetch models' : '模型获取',
            english ? 'Add' : '添加',
            english ? 'test passes' : '测试通过'
          ].every((s) => tip.textContent.includes(s))
      );
      await click(help);
      check(
        role + ' closes help independently',
        tip.hidden && !field.querySelector('.zra-manual-model')
      );
    }
    check(
      'Provider and search are visible and model rows own the add action',
      !choose &&
        !picker.hidden &&
        picker.querySelector('[data-field=connection]').value === 'sf' &&
        picker.querySelector('[data-field=model-search]') &&
        picker.querySelector('[data-action=fetch-models]') &&
        !processing.querySelector(
          '[data-action=test-embedding],[data-action=test-rerank],[data-action=apply-model-selection]'
        ) &&
        !processing.querySelector('.zra-processing-status')
    );
    const beforeToggle = await a.api(a.path('/settings'));
    await click(rerankSwitch);
    await wait(
      () =>
        !rerankSwitch.disabled &&
        rerankSwitch.getAttribute('aria-checked') === 'false',
      'rerank disabled'
    );
    const paused = await a.api(a.path('/settings'));
    check(
      'Pausing rerank persists only the switch and retains the configured model',
      !paused.rerank_enabled &&
        JSON.stringify(paused.roles.rerank) ===
          JSON.stringify(beforeToggle.roles.rerank) &&
        (await requests('/settings/rerank')).at(-1).body.enabled === false &&
        (await requests('/index/control')).length === 0
    );
    check(
      'The paused model stays visible with no extra test request',
      rerankSwitch.getAttribute('aria-checked') === 'false' &&
        rerank.querySelector('.zra-role-model').title ===
          paused.roles.rerank.model &&
        (await requests('/settings/test/rerank')).length === 0
    );
    await click(rerankSwitch);
    await wait(
      () =>
        !rerankSwitch.disabled &&
        rerankSwitch.getAttribute('aria-checked') === 'true',
      'rerank re-enabled'
    );
    await click(cloud.closest('label'));
    check(
      'Cloud key field is blank and masked',
      key.type === 'password' && !key.placeholder && !key.value
    );
    key.value = 'synthetic-mineru-key';
    key.dispatchEvent(new win.Event('input', { bubbles: true }));
    const reveal = root.querySelector('[data-action=reveal-mineru-key]');
    check('No eye on the masked key', !reveal && key.type === 'password');
    await click(save);
    await wait(() => !save.disabled, 'key saved');
    check(
      'Cloud key save is explicit but does not authorize OCR',
      (await requests('/settings/mineru')).length === 1 &&
        (await requests('/index/ocr-control')).length === 0 &&
        prompts.length === 0 &&
        key.type === 'password' &&
        key.value === '•'.repeat('synthetic-mineru-key'.length) &&
        !root.querySelector('.zra-mineru-settings .zra-settings-badge')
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
    await click(local.closest('label'));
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
    const models = root.querySelector('.zra-service-settings');
    await click(root.querySelector('[role=tab][data-settings-tab=models]'));
    check(
      'No second model manager',
      !models.querySelector('.zra-model-manager')
    );
    const selected = models.querySelector(
      '[data-chat-model-id=alternate-fixture]'
    );
    selected.closest('.zra-service-card').open = true;
    const edit = models.querySelector('[aria-controls="' + selected.id + '"]');
    await click(edit);
    check('Clicking the model opens its own editor', !selected.hidden);
    const saveModel = selected.querySelector('[data-action=save-chat-model]');
    const modelStatus = selected.querySelector('[data-status=chat-model]');
    check(
      'Model management retains save and remove without a second test button',
      saveModel &&
        edit.parentElement.querySelector('[data-action=remove-chat-model]') &&
        !selected.querySelector('[data-action=remove-chat-model]') &&
        !selected.querySelector(
          '[data-action=test-chat-model],[data-action=default-chat-model]'
        )
    );
    const beforeSave = (await requests('/settings')).length;
    await click(saveModel);
    await wait(() => !saveModel.disabled, 'model edits saved');
    check(
      'Save is committed without a success banner',
      (await requests('/settings')).length > beforeSave &&
        !modelStatus.textContent
    );
    check(
      'Saving edits keeps the existing fallback and stays in the model row',
      a.settings.default_model_choice === originalDefault &&
        connection.dataset.connected === 'true' &&
        !modelStatus.textContent
    );
    const originalConnect = a.connect;
    try {
      a.connect = async () => {
        throw Error('synthetic runtime reconnect failure');
      };
      a.runtimeStatus('synthetic runtime disconnected');
      await click(reconnect);
      await wait(() => !reconnect.disabled, 'retry failed');
      check(
        'Runtime retry failure updates only its own status',
        connectionStatus.textContent ===
          'synthetic runtime reconnect failure' && !modelStatus.textContent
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
    await click(root.querySelector('[role=tab][data-settings-tab=processing]'));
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
    for (const role of ['embedding', 'rerank']) {
      const field = processing.querySelector('[data-role=' + role + ']');
      const remove = field.querySelector('[data-action=remove-role-model]');
      const prior = await a.api(a.path('/settings'));
      const peer = role === 'embedding' ? 'rerank' : 'embedding';
      check(
        role + ' has a named remove action',
        remove?.textContent === '×' &&
          remove.getAttribute('aria-label').includes(prior.roles[role].model)
      );
      await click(remove);
      await wait(() => !remove.disabled, 'remove ' + role);
      const next = await a.api(a.path('/settings'));
      check(
        role + ' removal is scoped to the selected model',
        !next.roles[role].model &&
          !next.roles[role].connection &&
          !field.querySelector('.zra-role-model') &&
          field.querySelector('[role=switch]').getAttribute('aria-checked') ===
            'false' &&
          next.connections.find((c) => c.id === 'sf').has_key &&
          JSON.stringify(next.roles[peer]) ===
            JSON.stringify(prior.roles[peer]) &&
          JSON.stringify(next.chat_models) === JSON.stringify(prior.chat_models)
      );
      check(
        role + ' sends only the expected role identity',
        Object.keys(
          (await requests('/settings/roles/' + role + '/remove')).at(-1).body
        )
          .sort()
          .join(',') === 'connection,model'
      );
    }
    cloud.click();
    root.querySelector('.zra-ocr-settings').scrollIntoView();
    await frame();
    await capture('cloud-ocr-settings.png');
    await click(root.querySelector('[role=tab][data-settings-tab=models]'));
    models.scrollIntoView();
    await frame();
    await capture('model-actions.png');
    await click(root.querySelector('[role=tab][data-settings-tab=interface]'));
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
