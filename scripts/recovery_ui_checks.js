/* exported startup, shutdown, install, uninstall */
function startup() {
  void runChecks();
}
async function runChecks() {
  await Zotero.initializationPromise;
  const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment),
    dir = env.get('ZRA_UI_TEST_DIR');
  if (
    !dir ||
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
      (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { phase: 'init', checks: [] };
  const check = (name, ok) => {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  };
  try {
    for (let i = 0; !Zotero.ZRA && i < 300; i++) await sleep(100);
    const a = Zotero.ZRA;
    if (!(await IOUtils.exists(dir + '/kill-ready.json'))) {
      a.setPref('launchConsent', true);
      Services.prefs.savePrefFile(null);
      await a.connect(false);
      await IOUtils.writeUTF8(
        dir + '/kill-ready.json',
        JSON.stringify({ client: a.clientID })
      );
      return;
    }
    const previous = JSON.parse(
      await IOUtils.readUTF8(dir + '/kill-ready.json')
    );
    for (
      let i = 0;
      (!a.settings || !a.heartbeatTimer || a.lifecycleLost) && i < 300;
      i++
    )
      await sleep(100);
    check(
      'Plugin restarted with a new lifecycle client',
      a.clientID !== previous.client
    );
    check(
      'Plugin automatically reconnected without clicking',
      !!a.settings && !!a.heartbeatTimer && !a.lifecycleLost
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    dir + '/report.json',
    JSON.stringify(report, null, 2)
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
