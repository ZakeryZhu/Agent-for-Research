/* exported startup, shutdown, install, uninstall */
/* Trusted pointer/keyboard regression in a disposable Zotero profile only. */

// Do not block Zotero from starting the application plugin when add-on order differs.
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
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { checks: [], phase: 'init' };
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
  async function snapshot(v, name) {
    const b = v.box.getBoundingClientRect(),
      c = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    c.width = b.width;
    c.height = b.height;
    c.getContext('2d').drawWindow(
      win,
      b.x + win.scrollX,
      b.y + win.scrollY,
      c.width,
      c.height,
      'white'
    );
    await IOUtils.write(
      dir + '/' + name,
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
  async function click(el, between) {
    el.scrollIntoView({ block: 'nearest' });
    await new Promise((resolve) =>
      win.requestAnimationFrame(() => win.requestAnimationFrame(resolve))
    );
    await sleep(30);
    const b = el.getBoundingClientRect();
    if (!b.width || !b.height)
      throw Error('Target hidden ' + el.getAttribute('aria-label'));
    win.windowUtils.sendMouseEvent(
      'mousedown',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      1,
      0
    );
    if (between) between();
    win.windowUtils.sendMouseEvent(
      'mouseup',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      1,
      0
    );
    await sleep(50);
  }
  const fix = async (path, body) => {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined
    });
    return r.json();
  };
  try {
    win.document.title = 'ZRA isolated UI test · ' + dir.split(/[\\/]/).pop();
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const v = a.views.get(win);
    win.resizeTo(1140, 860);
    a.resizePanel(win, 520, true);
    win.focus();
    await sleep(300);
    const settings = JSON.parse(JSON.stringify(a.settings));
    settings.connections.push({
      id: 'ui-custom',
      name: 'Custom test',
      provider: 'openai_compatible',
      base_url: 'https://models.example.invalid/v1',
      api_key: 'synthetic-ui-only',
      api_protocol: 'responses'
    });
    for (const [id, model, levels] of [
      ['ui-sol', 'gpt-6-sol', ['low', 'medium', 'high', 'xhigh', 'max']],
      ['ui-astra', 'gpt-6.2-astra', ['low', 'medium', 'high', 'xhigh', 'max']]
    ])
      settings.chat_models.push({
        id,
        name: model,
        model,
        connection: 'ui-custom',
        context_window: 1000000,
        max_output_tokens: 32000,
        reasoning_for: {
          provider: 'openai_compatible',
          base_url: 'https://models.example.invalid/v1',
          model,
          api_protocol: 'responses'
        },
        reasoning_override: { mode: 'effort', wire: 'effort', levels }
      });
    a.settings = await a.api(a.path('/settings'), 'PUT', settings);
    a.render();
    report.phase = 'model-clicks';
    await click(v.modelButton);
    await wait(() => !v.modelMenu.hidden, 'open picker');
    let trusted = false;
    v.model.list.addEventListener('click', (e) => {
      trusted = trusted || e.isTrusted;
    });
    await click(v.model.buttons.get('ui-sol'));
    await wait(() => a.modelChoice === 'ui-sol', 'select sol');
    await click(v.effortChoices.querySelector('[data-effort="medium"]'));
    check(
      'English effort and no separator',
      v.effortText.textContent === 'Medium' &&
        win.getComputedStyle(v.effortButton).borderLeftWidth === '0px'
    );
    await click(v.model.buttons.get('ui-astra'), () => {
      for (let i = 0; i < 12; i++) a.render();
    });
    check(
      'Trusted mouse selects Astra across repaint',
      trusted &&
        a.modelChoice === 'ui-astra' &&
        v.model.text.textContent === 'gpt-6.2-astra'
    );
    check(
      'Model selection restores only its own effort',
      a.selectedReasoning() === 'default'
    );
    await click(v.effortChoices.querySelector('[data-effort="max"]'));
    check(
      'Astra Max appears beside model',
      v.effortText.textContent === 'Max' &&
        v.model.buttons.get('ui-astra').getAttribute('aria-checked') === 'true'
    );
    await snapshot(v, 'model-menu.png');
    v.closeModelMenu();
    await snapshot(v, 'composer.png');
    await a.load('history-2');
    await a.load('history-1');
    check(
      'Switching conversations persists Astra Max',
      a.modelChoice === 'ui-astra' && a.selectedReasoning() === 'max'
    );
    a.modelChoice = null;
    a.model = null;
    await a.load('history-1');
    check(
      'Reload restores saved choice rather than historical response model',
      a.modelChoice === 'ui-astra'
    );
    await a.send('Synthetic Astra routing check');
    let tid = a.active,
      state = await fix('state'),
      body = state.requests
        .filter((r) => r.path.endsWith('/tasks') && r.method === 'POST')
        .at(-1).body;
    check(
      'Submitted request and backend snapshot both use Astra Max',
      body.model === 'gpt-6.2-astra' &&
        body.model_choice === 'ui-astra' &&
        body.model_connection === 'ui-custom' &&
        body.reasoning_choice === 'max' &&
        state.task_roles[tid].main.model === 'gpt-6.2-astra' &&
        state.task_roles[tid].main.reasoning_options.choice === 'max'
    );
    await click(v.modelButton);
    await click(v.model.buttons.get('ui-sol'));
    check(
      'Can change next model while task runs',
      a.modelChoice === 'ui-sol' && a.selectedReasoning() === 'medium'
    );
    v.closeModelMenu();
    await fix('emit', { tid, kind: 'completed' });
    await wait(() => !a.active, 'complete');
    check(
      'Completion does not revert selected model',
      a.modelChoice === 'ui-sol'
    );
    await a.send('Synthetic Sol routing check');
    tid = a.active;
    state = await fix('state');
    check(
      'Next task really uses Sol Medium',
      state.task_roles[tid].main.model === 'gpt-6-sol' &&
        state.task_roles[tid].main.reasoning_options.choice === 'medium'
    );
    await fix('emit', { tid, kind: 'completed' });
    await wait(() => !a.active, 'complete second');
    report.phase = 'history-actions';
    a.draft = 'Keep this draft';
    a.render();
    async function actions(cid) {
      v.openHistory();
      const button = v.history.querySelector(
        `[data-conversation-id="${cid}"] .zra-history-more`
      );
      const events = [];
      const record = (e) =>
        events.push({
          type: e.type,
          target: e.target.className,
          trusted: e.isTrusted
        });
      for (const type of ['pointerdown', 'click', 'scroll'])
        win.document.addEventListener(type, record, true);
      try {
        await click(button);
        await wait(() => v.historyActions, 'row menu');
        check(
          'History ellipsis receives trusted clicks without scrollbar interception',
          events.some(
            (e) =>
              e.type === 'click' && e.target === 'zra-history-more' && e.trusted
          )
        );
      } catch (error) {
        const b = button.getBoundingClientRect();
        report.menuDiagnostic = {
          cid,
          events,
          hidden: v.history.hidden,
          connected: button.isConnected,
          rectangle: b.toJSON(),
          hit: win.document
            .elementsFromPoint(b.x + b.width / 2, b.y + b.height / 2)
            .map((el) => el.localName + '.' + el.className)
        };
        await snapshot(v, 'history-menu-failure.png');
        throw error;
      } finally {
        for (const type of ['pointerdown', 'click', 'scroll'])
          win.document.removeEventListener(type, record, true);
      }
    }
    await actions('history-2');
    check(
      'Each row has ellipsis; no global rename',
      v.history.querySelectorAll('.zra-history-more').length ===
        a.conversations.length &&
        !v.history.querySelector('[aria-label="重命名当前会话"]')
    );
    await snapshot(v, 'history-menu.png');
    await click(v.historyActions.querySelector('[aria-label="重命名"]'));
    const input = v.history.querySelector('input');
    input.value = 'Renamed inactive chat';
    v.history.querySelector('form').requestSubmit();
    await wait(
      () => a.conversations.some((c) => c.title === 'Renamed inactive chat'),
      'rename'
    );
    check(
      'Renames target row without switching current chat or draft',
      a.conversation === 'history-1' && a.draft === 'Keep this draft'
    );
    await actions('history-2');
    await click(v.historyActions.querySelector('[aria-label="删除对话"]'));
    await click(v.history.querySelector('[aria-label="取消"]'));
    check(
      'Cancel delete sends no DELETE request',
      !(await fix('state')).requests.some((r) => r.method === 'DELETE')
    );
    await actions('history-2');
    await click(v.historyActions.querySelector('[aria-label="删除对话"]'));
    await click(v.history.querySelector('.zra-delete-button'));
    await wait(
      () => !a.conversations.some((c) => c.id === 'history-2'),
      'delete inactive'
    );
    check(
      'Delete inactive chat preserves current draft and model',
      a.conversation === 'history-1' &&
        a.draft === 'Keep this draft' &&
        a.modelChoice === 'ui-sol'
    );
    await a.load('history-1');
    check(
      'Deleted chat stays absent after reload',
      !a.conversations.some((c) => c.id === 'history-2')
    );
    await a.send('Synthetic active-delete guard');
    tid = a.active;
    await actions('history-1');
    await click(v.historyActions.querySelector('[aria-label="删除对话"]'));
    await click(v.history.querySelector('.zra-delete-button'));
    await wait(
      () => v.history.textContent.includes('请先停止'),
      'running guard'
    );
    check(
      'Running task deletion rejected without losing conversation',
      a.conversation === 'history-1' &&
        a.active === tid &&
        a.conversations.some((c) => c.id === 'history-1')
    );
    v.closeHistory();
    await a.stopCurrent();
    await wait(() => !a.active, 'stop');
    await actions('history-1');
    await click(v.historyActions.querySelector('[aria-label="删除对话"]'));
    await click(v.history.querySelector('.zra-delete-button'));
    await wait(() => a.conversation?.startsWith('new-'), 'delete last');
    check(
      'Deleting last chat creates usable empty chat with no old draft',
      a.conversations.length === 1 && a.messages.length === 0 && a.draft === ''
    );
    v.closeHistory();
    await a.newConversation();
    const last = a.conversation;
    await a.deleteConversation(last);
    check(
      'Deleting current chat selects remaining one',
      a.conversation !== last && a.conversations.length === 1
    );
    check('No horizontal overflow', v.box.scrollWidth <= v.box.clientWidth + 1);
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
