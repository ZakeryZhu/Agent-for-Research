/* exported startup, shutdown, install, uninstall */
/* Model-menu layout regression in a fresh, synthetic Zotero profile only. */
function startup() {
  void runChecks().catch((error) => {
    Zotero.logError(error);
  });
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
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms));
  const report = { checks: [], geometry: [], phase: 'init' };
  async function wait(fn, label) {
    report.phase = label;
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'progress.json'),
      JSON.stringify(report)
    );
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
    new Promise((resolve) => {
      // Hidden native test windows may stop delivering animation frames.
      const timer = win.setTimeout(resolve, 100);
      win.requestAnimationFrame(() =>
        win.requestAnimationFrame(() => {
          win.clearTimeout(timer);
          resolve();
        })
      );
    });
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
    tip.commitCompositionWith(value);
    await frame();
  }

  try {
    win.document.title = 'ZRA isolated client interactions';
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const v = a.views.get(win);
    a.resizePanel(win, 570, true);
    const realAPI = a.api.bind(a),
      calls = [];
    let fail = false;
    a.api = async (...args) => {
      if (args[0].includes('/client-requests/')) {
        if (fail) throw Error('Synthetic connection failure');
        calls.push(args);
        return { ok: true };
      }
      return realAPI(...args);
    };
    const tid = 'synthetic-client-task';
    a.active = tid;
    const question = (id) => {
      a.clientRequests.set(tid, {
        id,
        client: 'Codex',
        title: '客户端需要补充信息',
        questions: [
          {
            id: 'sources',
            question: '本轮需要使用哪些来源？',
            options: [
              { label: '当前文献', description: '检索选定的 Zotero 文献' },
              { label: '文献和网页', description: '同时使用客户端原生联网检索' }
            ]
          }
        ],
        options: [
          { id: 'submit', label: '提交回答' },
          { id: 'cancel', label: '取消' }
        ]
      });
      v.renderComposer();
    };
    question('q1');
    await frame();
    check('Question visible in native composer', !v.clientRequest.hidden);
    check(
      'No automatic choice',
      !v.clientRequest.querySelector('input:checked') && calls.length === 0
    );
    await click(v.clientRequest.querySelectorAll('input[type=radio]')[1]);
    v.renderComposer();
    check(
      'Choice survives rerender',
      v.clientRequest.querySelectorAll('input[type=radio]')[1].checked
    );
    await click(v.clientRequest.querySelector('[data-client-answer=submit]'));
    await wait(() => calls.length === 1, 'answer submitted');
    check(
      'Choice reaches exact task and question',
      calls[0][0].endsWith('/tasks/' + tid + '/client-requests/q1') &&
        calls[0][2].answers.sources === '文献和网页'
    );
    check('Answered card disappears', v.clientRequest.hidden);
    question('q2');
    const custom = v.clientRequest.querySelector('[data-question-id=sources]');
    await key(custom, 'a');
    check('Native typing accepts a custom answer', custom.value === 'a');
    fail = true;
    await click(v.clientRequest.querySelector('[data-client-answer=submit]'));
    await wait(
      () =>
        v.clientRequest.textContent.includes('Synthetic connection failure'),
      'retry error'
    );
    check(
      'Failed answer remains editable',
      custom.value === 'a' && !custom.disabled
    );
    fail = false;
    await click(v.clientRequest.querySelector('[data-client-answer=cancel]'));
    check('Cancellation is explicit', calls.at(-1)[2].option === 'cancel');
    a.clientRequests.set(tid, {
      id: 'approve',
      client: 'Antigravity',
      title: 'other / library_status',
      detail: 'Synthetic native action\n<img src=x onerror=alert(1)>',
      options: [
        { id: 'allow', label: '允许本次' },
        { id: 'reject', label: '拒绝' }
      ]
    });
    v.renderComposer();
    check('Action content is text only', !v.clientRequest.querySelector('img'));
    const details = v.clientRequest.querySelector('details');
    const en = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    check(
      'Approval identifies the server and hides technical details by default',
      !details.open &&
        v.clientRequest.querySelector('strong').textContent ===
          (en
            ? 'Antigravity · Review action: other / library_status'
            : 'Antigravity · 请确认操作：other / library_status')
    );
    const before = calls.length;
    await click(details.querySelector('summary'));
    v.renderComposer();
    check(
      'Expanding details preserves the request without approving it',
      details.open &&
        details
          .querySelector('pre')
          .textContent.includes('Synthetic native action') &&
        calls.length === before
    );
    await click(details.querySelector('summary'));
    for (const width of [340, 570]) {
      a.resizePanel(win, width, true);
      await frame();
      check(
        'Action card fits panel ' + width,
        v.clientRequest.scrollWidth <= v.clientRequest.clientWidth + 1
      );
    }
    const realChoice = a.selectedModelChoice.bind(a);
    a.selectedModelChoice = () => ({
      id: 'client:codex',
      backend: 'codex',
      name: 'Codex',
      model: ''
    });
    v.renderComposer();
    check('Direct clients have no plugin web toggle', v.onlineSearch.hidden);
    a.selectedModelChoice = realChoice;
    v.renderComposer();
    check('API web toggle retained', !v.onlineSearch.hidden);
    await frame();
    const b = v.box.getBoundingClientRect(),
      canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    canvas.width = Math.ceil(b.width);
    canvas.height = Math.ceil(b.height);
    canvas
      .getContext('2d')
      .drawWindow(win, b.x, b.y, canvas.width, canvas.height, 'white');
    await IOUtils.write(
      PathUtils.join(dir, 'client-interaction.png'),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
    await click(v.clientRequest.querySelector('[data-client-answer=reject]'));
    check('Rejection reaches client', calls.at(-1)[2].option === 'reject');
    a.active = null;
    v.renderComposer();
    check('Ended task clears interaction', v.clientRequest.hidden);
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
    300
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
