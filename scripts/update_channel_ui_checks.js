/* exported startup, shutdown, install, uninstall */
// Exercise native Zotero update discovery and download in an isolated profile.
function startup() {
  void checkUpdates();
}
async function checkUpdates() {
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
  const win = Zotero.getMainWindow(),
    report = { phase: 'update-channel', checks: [] };
  const sleep = (ms) => new Promise((resolve) => win.setTimeout(resolve, ms));
  const check = (name, value) => {
    report.checks.push({ name, ok: !!value });
    if (!value) throw Error(name);
  };
  const wait = async (fn, label) => {
    for (let i = 0; i < 500; i++) {
      const value = fn();
      if (value) return value;
      await sleep(100);
    }
    throw Error('Timeout: ' + label);
  };
  try {
    const { AddonManager } = ChromeUtils.importESModule(
      'resource://gre/modules/AddonManager.sys.mjs'
    );
    const id = 'research-agent@zra.local',
      expected = env.get('ZRA_UPDATE_TARGET_VERSION');
    const old = await wait(
      () => Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
      'initial controller'
    );
    await old.connect(false);
    await old.load('history-1');
    old.setPref('launchConsent', true);
    const addon = await AddonManager.getAddonByID(id);
    check(
      'Baseline uses a fixture-only local feed',
      addon.updateURL.includes('/fixture/updates.json')
    );
    const discover = () =>
      new Promise((resolve, reject) => {
        let available;
        addon.findUpdates(
          {
            onUpdateAvailable(_addon, value) {
              available = value;
              resolve(value);
            },
            onUpdateFinished(_addon, error) {
              if (!available)
                reject(Error('Native discovery returned no update: ' + error));
            }
          },
          AddonManager.UPDATE_WHEN_USER_REQUESTED
        );
      });
    const tamper = (enabled) =>
      win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/update-tamper', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled })
      });
    await tamper(true);
    const corrupt = await discover();
    const failure = await new Promise((resolve, reject) => {
      corrupt.addListener({
        onDownloadFailed: (value) => resolve(value.error),
        onInstallFailed: (value) =>
          reject(Error('Unexpected install failure: ' + value.error)),
        onInstallEnded: () => reject(Error('Corrupt update was installed'))
      });
      Promise.resolve(corrupt.install()).catch(() => {});
    });
    check(
      'Native updater rejects changed XPI bytes by hash',
      failure === AddonManager.ERROR_INCORRECT_HASH
    );
    check(
      'Hash failure keeps the old plugin active',
      Zotero.ZRA === old && !old.destroyed
    );
    await tamper(false);
    const update = await discover();
    check(
      'Native updater finds the paired plugin version',
      update.version === expected
    );
    await new Promise((resolve, reject) => {
      update.addListener({
        onDownloadFailed: (value) =>
          reject(Error('Native download failed: ' + value.error)),
        onInstallFailed: (value) =>
          reject(Error('Native install failed: ' + value.error)),
        onInstallEnded: resolve
      });
      Promise.resolve(update.install()).catch(reject);
    });
    const current = await wait(
      () => Zotero.ZRA !== old && Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
      'updated controller'
    );
    await wait(() => current.conversation === 'history-1', 'restored chat');
    check('Old controller is retired', old.destroyed && old.views.size === 0);
    check(
      'Saved chat survives native update',
      current.conversation === 'history-1' && current.messages.length > 0
    );
    check(
      'Exactly one sidebar remains',
      win.document.querySelectorAll('#zra-sidebar').length === 1
    );
    const installed = await AddonManager.getAddonByID(id);
    check(
      'Installed addon retains its identity and final version',
      installed.id === id && installed.version === expected
    );
    check(
      'Installed addon uses the production HTTPS channel',
      installed.updateURL ===
        'https://github.com/ZakeryZhu/Agent-for-Research/releases/latest/download/updates.json'
    );
    report.phase = 'passed';
  } catch (error) {
    report.error = String(error) + '\n' + error.stack;
  }
  await IOUtils.writeUTF8(
    PathUtils.join(dir, 'report.json'),
    JSON.stringify(report, null, 2)
  );
  win.setTimeout(
    () => Services.startup.quit(Components.interfaces.nsIAppStartup.eForceQuit),
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
