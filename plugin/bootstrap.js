/* exported startup, onMainWindowLoad, onMainWindowUnload, install, uninstall */
var ZRA, chromeHandle;
async function startup({ id, rootURI }) {
  await Zotero.initializationPromise;
  // Recover an interrupted update before mounting the replacement instance.
  const previous = new Set([
    Zotero.ZRA,
    ...Zotero.getMainWindows().map((win) => win.__zraController)
  ]);
  for (const app of previous)
    if (app) {
      await app.destroy();
      // Pre-0.3.32 reader toolbar buttons retain a callback to their old controller.
      // Hand them to the current instance without reopening the retired controller.
      app.show = (win) => {
        if (Zotero.ZRA && Zotero.ZRA !== app) Zotero.ZRA.show(win);
      };
    }
  const aom = Components.classes[
    '@mozilla.org/addons/addon-manager-startup;1'
  ].getService(Components.interfaces.amIAddonManagerStartup);
  chromeHandle = aom.registerChrome(
    Services.io.newURI(rootURI + 'manifest.json'),
    [['content', 'zra', rootURI]]
  );
  const scope = {
    Zotero,
    Services,
    Components,
    ChromeUtils,
    IOUtils,
    PathUtils,
    rootURI,
    pluginID: id
  };
  Services.scriptloader.loadSubScript(rootURI + 'i18n.js', scope);
  scope.ZRAI18n.init(
    Zotero.Prefs.get('extensions.zra.uiLanguage', true) || 'auto',
    Zotero.locale
  );
  Services.scriptloader.loadSubScript(rootURI + 'screenshot.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'chat-presentation.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'settings-ui.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'paper-picker.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'custom-skills.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'chat-view.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'runtime-installer.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'client-settings.js', scope);
  Services.scriptloader.loadSubScript(rootURI + 'controller.js', scope);
  const instance = scope.ZRA;
  ZRA = instance;
  Zotero.ZRA = instance;
  await instance.init();
  if (ZRA !== instance || Zotero.ZRA !== instance || instance.destroyed) return;
  for (const win of Zotero.getMainWindows()) instance.attach(win);
}
function onMainWindowLoad({ window }) {
  ZRA?.attach(window);
}
function onMainWindowUnload({ window }) {
  ZRA?.detach(window);
}
function shutdown() {
  const app = ZRA,
    handle = chromeHandle;
  ZRA = null;
  chromeHandle = null;
  try {
    app?.destroy().catch((e) => Zotero.logError(e));
    if (app)
      app.show = (win) => {
        if (Zotero.ZRA && Zotero.ZRA !== app) Zotero.ZRA.show(win);
      };
  } finally {
    // Local teardown must finish before waiting for the backend's acknowledgement.
    if (Zotero.ZRA === app) delete Zotero.ZRA;
    handle?.destruct();
  }
}
function install() {}
function uninstall() {
  return shutdown();
}
