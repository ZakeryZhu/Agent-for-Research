/* exported startup, shutdown, install, uninstall */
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
    PathUtils.join(dir, 'library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { checks: [], phase: 'init' };
  function gate() {
    let resolve;
    const promise = new Promise((r) => (resolve = r));
    return { promise, resolve };
  }
  async function wait(fn, label) {
    for (let i = 0; i < 300; i++) {
      if (fn()) return;
      await sleep(50);
    }
    throw Error('Timeout ' + label);
  }
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  async function click(el) {
    const b = el.getBoundingClientRect();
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
    await sleep(30);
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
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
  const fix = async (path, body) => {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined
    });
    return r.json();
  };
  const tasks = async () =>
    (await fix('state')).requests.filter(
      (r) => r.method === 'POST' && r.path.endsWith('/tasks')
    );
  try {
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const v = a.views.get(win);
    a.resizePanel(win, 570, true);
    win.focus();
    await sleep(100);
    const realSelection = a.selection.bind(a),
      realAPI = a.api.bind(a),
      cid = a.conversation;
    const quote = {
      source_type: 'assistant',
      source_message_id: 11,
      conversation_id: cid,
      text: a.messages.find((m) => m.id === 11).text.slice(0, 42)
    };
    const draft = (text, q = quote) => {
      a.draft = text;
      a.quote = q;
      a.render();
    };
    const ui = (zh, en) => (a.uiLocale?.() === 'en-US' ? en : zh);
    const stopVisible = () =>
      !v.send.disabled &&
      [
        ui('取消提交', 'Cancel submission'),
        ui('停止任务', 'Stop task')
      ].includes(v.send.getAttribute('aria-label'));
    // Scope preparation: cleared composer, visible selected text, clickable cancel.
    const scopeGate = gate();
    a.selection = () => scopeGate.promise;
    draft('这出自哪篇文献');
    await click(v.send);
    check(
      'Composer clears immediately without losing quote from pending message',
      v.input.value === '' &&
        v.quoteCard.hidden &&
        a.submitting &&
        !v.pendingQuote.hidden &&
        v.pendingQuote.textContent === quote.text
    );
    check(
      'Preparation exposes enabled cancel button',
      stopVisible() &&
        v.send.getAttribute('aria-label') ===
          ui('取消提交', 'Cancel submission')
    );
    check(
      'Pending question and quote appear once',
      [...v.flow.querySelectorAll('.user .zra-body')].filter(
        (n) => n.textContent === '这出自哪篇文献'
      ).length === 1
    );
    await snapshot(v, 'pending-quote-cancel.png');
    await click(v.send);
    await wait(() => !a.submitting, 'cancel preparation');
    check(
      'Cancel preparation restores question and quote',
      v.input.value === '这出自哪篇文献' &&
        !v.quoteCard.hidden &&
        a.quote.source_message_id === 11
    );
    scopeGate.resolve(await realSelection());
    await sleep(120);
    check(
      'Late preparation result cannot submit task',
      (await tasks()).length === 0
    );
    a.selection = realSelection;
    // Hold a history response assembled before the task was stopped.
    const historyGate = gate();
    let loading = false,
      holdHistory = true;
    a.api = async (...args) => {
      const r = await realAPI(...args);
      if (
        holdHistory &&
        args[0] === a.path('/conversations/' + cid) &&
        (!args[1] || args[1] === 'GET')
      ) {
        loading = true;
        await historyGate.promise;
      }
      return r;
    };
    draft('这是哪篇文献');
    await click(v.send);
    await wait(() => loading && a.active, 'accepted task with slow history');
    const first = a.active;
    check(
      'Accepted task is stoppable before full history loads',
      stopVisible() &&
        v.send.getAttribute('aria-label') === ui('停止任务', 'Stop task')
    );
    check(
      'Quote stays visible during slow history load',
      !v.pendingQuote.hidden && v.pendingQuote.textContent === quote.text
    );
    check(
      'Actual POST preserves exact historical quote',
      (await tasks()).at(-1).body.quote.text === quote.text &&
        (await tasks()).at(-1).body.quote.source_message_id === 11
    );
    a.draft = '下一条新草稿';
    a.render();
    await snapshot(v, 'accepted-quote-stop.png');
    await click(v.send);
    await wait(() => !a.active, 'stop while history blocked');
    check(
      'Stop reaches backend despite pending history',
      (await fix('state')).requests.some((r) =>
        r.path.endsWith('/tasks/' + first + '/stop')
      )
    );
    holdHistory = false;
    historyGate.resolve();
    await wait(() => !a.submitting, 'release history');
    check(
      'Late running history cannot revive stopped task',
      !a.active &&
        a.messages.find((m) => m.task_id === first && m.role === 'assistant')
          ?.status === 'stopped'
    );
    check(
      'New draft remains after send and stop',
      v.input.value === '下一条新草稿'
    );
    const saved = a.messages.find(
        (m) => m.role === 'user' && m.task_id === first
      ),
      savedView = v.items.get(String(saved.id));
    check(
      'Saved question retains quoted text without duplicate pending bubble',
      !savedView.quoted.hidden &&
        savedView.quoted.textContent === quote.text &&
        !v.pendingTurn.isConnected
    );
    await a.load(cid);
    check(
      'Reload retains historical quote',
      a.messages.find((m) => m.id === saved.id).quote.text === quote.text
    );
    a.api = realAPI;
    // Cancel after server acceptance but before the client receives its task ID.
    const postGate = gate();
    let posted = false;
    a.api = async (...args) => {
      const r = await realAPI(...args);
      if (args[0].endsWith('/tasks') && args[1] === 'POST') {
        posted = true;
        await postGate.promise;
      }
      return r;
    };
    draft('只核对这个出处');
    await click(v.send);
    await wait(() => posted, 'in-flight task POST');
    check(
      'In-flight POST can be cancelled without waiting for task ID',
      stopVisible()
    );
    await click(v.send);
    check(
      'Cancelling POST gives explicit feedback',
      v.progressLine.textContent.includes(
        ui('已请求取消', 'Cancellation requested')
      ) && !v.pendingQuote.hidden
    );
    postGate.resolve();
    await wait(() => !a.submitting && !a.active, 'late ID stopped');
    check(
      'Late task ID is stopped exactly once',
      (await fix('state')).requests.filter((r) => r.path.endsWith('/stop'))
        .length === 2
    );
    a.api = realAPI;
    // Normal streaming with a quote of the user's own previous question.
    const userQuote = {
      source_type: 'user',
      source_message_id: 10,
      conversation_id: cid,
      text: a.messages.find((m) => m.id === 10).text
    };
    draft('继续解释这个问题', userQuote);
    await click(v.send);
    await wait(() => !a.submitting && a.active, 'normal running task');
    const third = a.active;
    await fix('emit', { tid: third, kind: 'delta' });
    await wait(
      () =>
        a.messages.some(
          (m) => m.task_id === third && m.role === 'assistant' && m.text
        ),
      'streaming answer'
    );
    check('Running answer keeps enabled stop control', stopVisible());
    check(
      'User-message quote is saved too',
      (await tasks()).at(-1).body.quote.source_type === 'user'
    );
    await click(v.send);
    await wait(() => !a.active, 'stop streaming');
    check(
      'Stopped stream clears progress without restoring submitted text',
      !v.progress.isConnected && v.input.value === ''
    );
    a.selection = async () => {
      throw Error('Synthetic submission failure');
    };
    draft('失败后应恢复');
    try {
      await a.send(a.draft);
    } catch (e) {
      /* Best-effort cleanup of the isolated test profile. */
    }
    check(
      'Rejected send restores both text and quote',
      v.input.value === '失败后应恢复' &&
        !v.quoteCard.hidden &&
        a.quote.source_message_id === 11
    );
    a.selection = realSelection;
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
