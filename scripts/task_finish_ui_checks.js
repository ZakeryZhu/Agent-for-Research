/* exported startup, shutdown, install, uninstall */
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
    report = { phase: 'finish', checks: [] };
  const check = (name, ok) => {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  };
  async function wait(fn) {
    for (let i = 0; i < 200; i++) {
      if (fn()) return;
      await sleep(30);
    }
    throw Error('Timeout');
  }
  async function complete(tid, browser_returned) {
    await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/emit', {
      method: 'POST',
      body: JSON.stringify({ tid, kind: 'completed', browser_returned })
    });
  }
  try {
    await wait(() => Zotero.ZRA);
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    let returned = 0;
    const realReturn = a.returnFromBrowser.bind(a);
    a.returnFromBrowser = () => {
      returned++;
      realReturn();
    };
    await a.send('Synthetic browser completion', false);
    const first = a.active;
    await complete(first, true);
    await wait(() => !a.active);
    check('Acknowledged browser completion restores Zotero', returned === 1);
    await a.send('Synthetic offline completion', false);
    await complete(a.active, false);
    await wait(() => !a.active);
    check('Offline completion does not steal focus', returned === 1);
    await a.send('Synthetic stop', false);
    const stopped = a.active,
      start = Date.now();
    await a.stopCurrent();
    await wait(() => !a.active);
    check(
      'Stop acknowledgement promptly unlocks composer',
      Date.now() - start < 1500 && !a.views.get(win).input.disabled
    );
    check(
      'Stopped answer is retained with stopped state',
      a.messages.find((m) => m.task_id === stopped && m.role === 'assistant')
        ?.status === 'stopped'
    );
    await a.send('Synthetic old-chat completion', false);
    const old = a.active;
    await a.load('history-2');
    await complete(old, true);
    await sleep(250);
    check('An old chat completion cannot steal focus', returned === 1);
    a.returnFromBrowser = realReturn;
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
    250
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
