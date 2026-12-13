/* exported startup, shutdown, install, uninstall */
// Load the old stylesheet, hot-upgrade through AddonManager, then measure new text.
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
    report = { phase: 'source-upgrade', checks: [] };
  const frame = () =>
    new Promise((r) =>
      win.requestAnimationFrame(() => win.requestAnimationFrame(r))
    );
  const { AddonManager } = ChromeUtils.importESModule(
    'resource://gre/modules/AddonManager.sys.mjs'
  );
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
  }
  async function wait(fn) {
    for (let i = 0; i < 400; i++) {
      const v = fn();
      if (v) return v;
      await sleep(60);
    }
    throw Error('Timed out waiting for plugin');
  }
  async function sources(a) {
    a.show(win);
    const v = a.views.get(win);
    a.attached.get(win).pane.style.width = '420px';
    const title =
      '从句子图到篇章图——基于抽象语义表示的篇章级共指标注体系设计 (Discourse-Level Anaphora Annotation System Based on Abstract Semantic Representation)';
    const panel = v.detailPanel(
      {
        references: [
          {
            name: title,
            pages: [1],
            zotero: { attachment_key: 'SYNTHETIC', page_index: 0 },
            excerpt: '这是用于真实窗口布局验证的合成摘录。'.repeat(10)
          }
        ]
      },
      null,
      'history-1',
      'upgrade'
    );
    const article = a.el(
      win.document,
      'article',
      undefined,
      'zra-message assistant'
    );
    article.append(panel);
    v.flow.replaceChildren(article);
    v.follow = false;
    await frame();
    const head = panel.querySelector('.zra-source-link'),
      p = panel.querySelector('.zra-source p'),
      range = win.document.createRange();
    range.selectNodeContents(head);
    const text = range.getBoundingClientRect(),
      box = head.getBoundingClientRect(),
      cs = win.getComputedStyle(head);
    return {
      textHeight: text.height,
      boxHeight: box.height,
      gap: p.getBoundingClientRect().top - text.bottom,
      maxHeight: cs.maxHeight,
      display: cs.display,
      stylesheet: [...v.root.querySelectorAll('link')].map((n) => n.href),
      sidebarCount: win.document.querySelectorAll('#zra-sidebar').length
    };
  }
  try {
    let a = await wait(() => Zotero.ZRA?.attached.has(win) && Zotero.ZRA);
    await a.connect(false);
    await a.load('history-1');
    a.setPref('launchConsent', true);
    win.resizeTo(1400, 900);
    await frame();
    report.before = await sources(a);
    const prefs = Zotero.Utilities.Internal.openPreferences(a.pane);
    await wait(() => prefs.document.querySelector('#zra-ui-language'));
    prefs.close();
    const old = a;
    const install = await AddonManager.getInstallForFile(
      Zotero.File.pathToFile(dir + '/source-upgrade.xpi')
    );
    await install.install();
    a = await wait(
      () => Zotero.ZRA !== old && Zotero.ZRA?.attached.has(win) && Zotero.ZRA
    );
    await wait(() => a.conversation === 'history-1');
    report.after = await sources(a);
    report.version = (
      await AddonManager.getAddonByID('research-agent@zra.local')
    ).version;
    check(
      'Hot upgrade replaces the controller and keeps one sidebar',
      old.destroyed &&
        old.attached.size === 0 &&
        report.after.sidebarCount === 1
    );
    check(
      'Hot upgrade applies new multiline source CSS without restart',
      report.after.maxHeight === 'none' && report.after.display === 'block'
    );
    check(
      'Hot-upgraded source title no longer overlaps the excerpt',
      report.after.gap >= 1 && report.after.boxHeight >= report.after.textHeight
    );
    check(
      'Hot upgrade preserves current conversation',
      a.conversation === 'history-1'
    );
    report.phase = report.checks.every((c) => c.ok) ? 'passed' : 'failed';
    if (report.phase === 'failed')
      report.error = report.checks
        .filter((c) => !c.ok)
        .map((c) => c.name)
        .join('; ');
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    dir + '/report.json',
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
