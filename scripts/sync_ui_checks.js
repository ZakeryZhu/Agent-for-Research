/* exported startup, shutdown, install, uninstall */
function startup() {
  void runChecks();
}
async function runChecks() {
  await Zotero.initializationPromise;
  const env = Components.classes[
    '@mozilla.org/process/environment;1'
  ].getService(Components.interfaces.nsIEnvironment);
  const dir = env.get('ZRA_UI_TEST_DIR');
  if (
    !dir ||
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
      (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms)),
    report = { checks: [], phase: 'init' };
  const check = (name, ok) => {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  };
  async function wait(fn, label) {
    for (let i = 0; i < 350; i++) {
      if (fn()) return;
      await sleep(80);
    }
    throw Error('Timeout: ' + label);
  }
  const fixture = async (path) =>
    (await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path)).json();
  let root, restore;
  try {
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await fixture('sync-mode');
    const collection = new Zotero.Collection();
    collection.name = 'test';
    await collection.saveTx();
    const attachments = [];
    for (let i = 0; i < 5; i++) {
      const item = new Zotero.Item('journalArticle');
      item.setField(
        'title',
        (i < 4 ? 'Scope test ' : 'Outside collection ') + (i + 1)
      );
      if (i < 4) item.addToCollection(collection.id);
      await item.saveTx();
      attachments.push(
        await Zotero.Attachments.importFromFile({
          file: PathUtils.join(dir, 'source.pdf'),
          parentItemID: item.id
        })
      );
    }
    root = a.el(win.document, 'div');
    Object.assign(root.style, {
      position: 'fixed',
      inset: '40px',
      overflow: 'auto',
      background: 'white',
      zIndex: '100000'
    });
    win.document.documentElement.append(root);
    await a.renderSettings(win, root);
    check(
      'Collection authorization UI removed',
      !root.querySelector('[data-sync-scope]')
    );
    for (const action of ['toggle-ocr', 'toggle-vector', 'refresh-processing'])
      check(
        'Processing control: ' + action,
        root.querySelector('[data-action="' + action + '"]')
      );
    check('Retry failed stages', root.textContent.includes('重试失败阶段'));
    check(
      'No authorization just by opening settings',
      !(await fixture('sync-state')).authorization
    );
    // Simulate user consent in this disposable library before testing sync.
    await a.ensureLibrarySync(true);
    while (a.syncing) await sleep(80);
    await a.sync();
    let state = await fixture('sync-state');
    check(
      'Automatically syncs whole library',
      state.authorization.rules.length === 1 &&
        !state.authorization.rules[0].collection_key
    );
    check(
      'Includes PDFs outside test collection',
      state.records.filter((r) => r.active).length === 5 &&
        state.records.some((r) => r.attachment_key === attachments[4].key)
    );
    const added = new Zotero.Item('journalArticle');
    added.setField('title', 'Automatically added later');
    await added.saveTx();
    const newAttachment = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'source.pdf'),
      parentItemID: added.id
    });
    await wait(
      () => a.syncRows?.has(newAttachment.id) && !a.syncing,
      'new attachment automatic sync'
    );
    check(
      'New PDF automatically synced without clicking',
      a.syncRows.size === 6
    );
    const original = a.sourceRecord;
    a.sourceRecord = async function (attachment, rules) {
      if (attachment.id === attachments[1].id)
        throw Error('Injected metadata failure');
      return original.call(this, attachment, rules);
    };
    try {
      await a.sync();
    } finally {
      a.sourceRecord = original;
    }
    check(
      'Broken metadata skips only one attachment',
      a.syncRows.size === 6 && a.syncRows.get(attachments[1].id).path === ''
    );
    await a.sync();
    const path = await attachments[0].getFilePathAsync(),
      temp = path + '.download-test';
    await IOUtils.move(path, temp);
    restore = { path, temp };
    await a.sync();
    check(
      'Missing local file is represented without losing metadata',
      !a.syncRows.get(attachments[0].id).path && a.syncRows.size === 6
    );
    await IOUtils.move(temp, path);
    restore = null;
    await Zotero.Notifier.trigger('download', 'file', [attachments[0].id]);
    await wait(
      () => !!a.syncRows.get(attachments[0].id).path && !a.syncing,
      'download-triggered refresh'
    );
    state = await fixture('sync-state');
    check(
      'Actual file-download notification refreshes the stored path',
      state.records.find((r) => r.attachment_key === attachments[0].key)
        .path === path
    );
    check(
      'Incremental download refresh retains all six sources',
      state.records.filter((r) => r.active).length === 6
    );
    check(
      'Lifecycle heartbeat received',
      state.requests.some(
        (r) => r.path.endsWith('/lifecycle') && r.body.state === 'active'
      )
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  } finally {
    if (restore) await IOUtils.move(restore.temp, restore.path);
    root?.remove();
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
