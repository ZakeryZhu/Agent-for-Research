/* exported startup, shutdown, install, uninstall */
// Real AddonManager upgrade/disable cycles, restricted to a disposable profile.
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
    report = { phase: 'lifecycle', checks: [], cycles: [], events: [] };
  const { AddonManager } = ChromeUtils.importESModule(
    'resource://gre/modules/AddonManager.sys.mjs'
  );
  const id = 'research-agent@zra.local';
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  async function wait(fn, label) {
    for (let i = 0; i < 350; i++) {
      const v = fn();
      if (v) return v;
      await sleep(60);
    }
    throw Error('Timeout ' + label);
  }
  const counts = () =>
    Object.fromEntries(
      ['zra-sidebar', 'zra-entry', 'zra-splitter'].map((id) => [
        id,
        win.document.querySelectorAll('#' + id).length
      ])
    );
  const one = () => Object.values(counts()).every((n) => n === 1);
  Zotero.Plugins.addObserver({
    shutdown: ({ id: pluginID, version }) => {
      if (pluginID === id) report.events.push({ event: 'shutdown', version });
    },
    startup: ({ id: pluginID, version }) => {
      if (pluginID === id) report.events.push({ event: 'startup', version });
    }
  });
  AddonManager.addAddonListener({
    onInstalling: (addon) => {
      if (addon.id === id)
        report.events.push({
          event: 'onInstalling',
          version: addon.version,
          isActive: addon.isActive,
          existingActive: addon.existingAddon?.isActive
        });
    }
  });
  try {
    let a = await wait(
      () => Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
      'initial attach'
    );
    await a.connect(false);
    await a.load('history-1');
    a.show(win);
    a.setPref('launchConsent', true);
    let readerEntry, readerDocument;
    if (env.get('ZRA_LIFECYCLE_READER') === '1') {
      const parent = new Zotero.Item('journalArticle');
      parent.setField('title', 'Synthetic lifecycle PDF');
      await parent.saveTx();
      const attachment = await Zotero.Attachments.importFromFile({
        file: PathUtils.join(dir, 'source.pdf'),
        parentItemID: parent.id
      });
      const reader = await Zotero.Reader.open(attachment.id);
      await reader._initPromise;
      readerDocument = reader._iframeWindow.document;
      readerEntry = win.document.getElementById('zra-entry');
      check(
        'PDF toolbar does not duplicate the main entry',
        !Array.from(readerDocument.querySelectorAll('button')).some(
          (n) => n.textContent.trim() === 'Agent for Research'
        )
      );
      a.expandFrom(win);
      await wait(() => a.expanded && a.views.has(a.expanded), 'expanded');
      a.expanded.close();
      await sleep(100);
      const prefs = Zotero.Utilities.Internal.openPreferences(a.pane);
      await wait(
        () => prefs.document.querySelector('#zra-ui-language'),
        'preferences'
      );
      prefs.close();
      a.show(win);
    }
    check('Fresh startup has exactly one sidebar, splitter and entry', one());
    for (let i = 1; i <= 3; i++) {
      const old = a,
        originalDestroy = old.destroy;
      let destroys = 0;
      if (env.get('ZRA_LIFECYCLE_SLOW_CLOSE') === '1') {
        const api = old.api;
        old.api = async function (path, method, body, ...rest) {
          if (path.endsWith('/lifecycle') && body?.state === 'closing')
            await sleep(1200);
          return api.call(this, path, method, body, ...rest);
        };
      }
      old.destroy = async function () {
        destroys++;
        return originalDestroy.call(this);
      };
      const install = await AddonManager.getInstallForFile(
        Zotero.File.pathToFile(PathUtils.join(dir, 'upgrade-' + i + '.xpi'))
      );
      await install.install();
      a = await wait(
        () => Zotero.ZRA !== old && Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
        'updated plugin'
      );
      await wait(() => a.conversation === 'history-1', 'restored conversation');
      a.show(win);
      await sleep(300);
      report.cycles.push({
        i,
        destroys,
        oldDestroyed: old.destroyed,
        oldAttached: old.attached.size,
        oldViews: old.views.size,
        counts: counts()
      });
      check(
        'Update ' + i + ' removes the previous controller',
        old.destroyed && old.attached.size === 0 && old.views.size === 0
      );
      check(
        'Update ' + i + ' has exactly one sidebar, splitter and entry',
        one()
      );
      if (readerEntry) {
        check(
          'Update ' + i + ' leaves PDF toolbar clean',
          !Array.from(readerDocument.querySelectorAll('button')).some(
            (n) => n.textContent.trim() === 'Agent for Research'
          )
        );
        readerEntry = win.document.getElementById('zra-entry');
        a.hide(win);
        readerEntry.click();
        await sleep(80);
        check(
          'Update ' + i + ' main entry opens the current panel',
          one() && !a.attached.get(win).pane.hidden && old.attached.size === 0
        );
      }
      check(
        'Update ' + i + ' retains the current conversation',
        a.conversation === 'history-1' && a.views.get(win).items.size > 0
      );
    }
    const view = a.views.get(win),
      mount = a.attached.get(win);
    for (const node of [mount.pane, mount.splitter, mount.button])
      node.parentNode.append(node.cloneNode(true));
    a.attach(win);
    check(
      'Attachment removes stale duplicate nodes without replacing the live view',
      one() && a.views.get(win) === view
    );
    // A closing request must never hold the local UI open, even if fetch does not settle.
    if (env.get('ZRA_LIFECYCLE_HUNG_CLOSE') === '1') {
      const old = a,
        api = a.api;
      let release;
      a.api = function (path, method, body, ...rest) {
        if (path.endsWith('/lifecycle') && body?.state === 'closing')
          return new Promise((r) => (release = r));
        return api.call(this, path, method, body, ...rest);
      };
      const closing = a.destroy();
      await sleep(40);
      report.hungClose = {
        destroyed: a.destroyed,
        attached: a.attached.size,
        views: a.views.size,
        counts: counts()
      };
      check(
        'Local UI is removed before the closing request completes',
        Object.values(counts()).every((n) => n === 0) &&
          a.attached.size === 0 &&
          a.views.size === 0
      );
      const settled = await Promise.race([
        closing.then(() => true),
        sleep(2200).then(() => false)
      ]);
      check('Closing is bounded even when fetch ignores cancellation', settled);
      old.show(win);
      old.attach(win);
      check(
        'Retired controller cannot recreate its UI',
        Object.values(counts()).every((n) => n === 0)
      );
      release?.({});
      a.api = api;
      const addon = await AddonManager.getAddonByID(id);
      await addon.disable();
      await wait(() => !Zotero.ZRA, 'shutdown after interrupted request');
      await addon.enable();
      a = await wait(
        () => Zotero.ZRA !== old && Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
        'recover after hung close'
      );
      await wait(() => a.conversation === 'history-1', 'recovered history');
      a.show(win);
    }
    const addon = await AddonManager.getAddonByID(id),
      old = a;
    await addon.disable();
    await wait(() => old.destroyed && !Zotero.ZRA, 'disabled');
    check(
      'Disabling removes all plugin main-window UI',
      Object.values(counts()).every((n) => n === 0)
    );
    await addon.enable();
    a = await wait(
      () => Zotero.ZRA?.attached.has(win) && Zotero.ZRA,
      'enabled'
    );
    await wait(() => a.conversation === 'history-1', 'enabled history');
    a.show(win);
    check('Re-enabling creates one working panel', one() && a.views.size === 1);
    for (let i = 0; i < 5; i++) {
      a.attach(win);
      a.show(win);
      a.hide(win);
      a.show(win);
    }
    check('Repeated attachment and toggling stays single', one());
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
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
