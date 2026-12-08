/* exported startup, shutdown, install, uninstall */
/* Isolated native acceptance harness; excluded from the shipped XPI. */
async function startup() {
  await Zotero.initializationPromise;
  const env = Components.classes[
    '@mozilla.org/process/environment;1'
  ].getService(Components.interfaces.nsIEnvironment);
  const dir = env.get('ZRA_TEST_DIR');
  if (
    !dir ||
    Zotero.DataDirectory.dir.replaceAll('\\', '/') !==
      (dir + '/zotero-data').replaceAll('\\', '/')
  )
    return;
  const w = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => w.setTimeout(r, ms)),
    report = {};
  try {
    for (let i = 0; i < 90 && !Zotero.ZRA; i++) await sleep(250);
    const a = Zotero.ZRA;
    await a.connect(false);
    const col = new Zotero.Collection();
    col.name = '独立索引测试';
    await col.saveTx();
    const parent = new Zotero.Item('journalArticle');
    parent.setField('title', '分阶段索引测试论文');
    parent.setCollections([col.id]);
    await parent.saveTx();
    await a.api(a.path('/authorization'), 'PUT', {
      cloud_consent: true,
      rules: [{ library_id: col.libraryID, collection_key: col.key }]
    });
    await a.api(a.path('/index/control'), 'POST', {
      stage: 'all',
      paused: true
    });
    const att = await Zotero.Attachments.linkFromFile({
      file: dir + '\\synthetic.pdf',
      parentItemID: parent.id
    });
    await Zotero.FullText.indexItems([att.id], { complete: true });
    for (let i = 0; i < 40; i++) {
      const s = (await a.api(a.path('/sources'))).sources;
      if (s.some((x) => x.active && x.attachment_key === att.key)) break;
      await sleep(300);
    }
    const rows = (await a.api(a.path('/sources'))).sources;
    report.notifier_synced = rows.some(
      (x) => x.active && x.attachment_key === att.key
    );
    await w.ZoteroPane.selectItem(parent.id);
    const scope = await a.selection('attachments');
    report.native_hit = (await a.nativeHits('narrative', scope)).includes(
      scope.source_ids[0]
    );
    await a.openSettings();
    await sleep(1300);
    const pref = Services.wm.getMostRecentWindow('zotero:pref');
    const root = pref.document.getElementById('zra-settings');
    function btn(label) {
      return [...root.querySelectorAll('button')].find(
        (b) => b.textContent === label
      );
    }
    for (let i = 0; i < 60 && !btn('启动后台向量化'); i++) await sleep(250);
    report.start_button = !!btn('启动后台向量化');
    btn('启动后台向量化').click();
    await sleep(600);
    report.started = !(await a.api(a.path('/sources'))).queues.vector_paused;
    btn('暂停后台向量化').click();
    await sleep(600);
    report.paused = (await a.api(a.path('/sources'))).queues.vector_paused;
    btn('启动本地解析 / OCR').click();
    await sleep(500);
    report.independent =
      !(await a.api(a.path('/sources'))).queues.pdf_paused &&
      (await a.api(a.path('/sources'))).queues.vector_paused;
    for (let i = 0; i < 90; i++) {
      if (
        (await a.api(a.path('/sources'))).sources.some((x) => x.lexical_ready)
      )
        break;
      await sleep(400);
    }
    btn('刷新处理状态').click();
    await sleep(500);
    report.lexical = (await a.api(a.path('/sources'))).sources.some(
      (x) => x.lexical_ready && !x.vector_ready
    );
    const panel = btn('启动后台向量化').closest('fieldset');
    panel.scrollIntoView({ block: 'center' });
    await sleep(300);
    const b = panel.getBoundingClientRect(),
      canvas = pref.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    canvas.width = Math.ceil(b.width) + 12;
    canvas.height = Math.ceil(b.height) + 12;
    const ctx = canvas.getContext('2d');
    ctx.drawWindow(
      pref,
      Math.max(0, b.x + pref.scrollX - 6),
      Math.max(0, b.y + pref.scrollY - 6),
      canvas.width,
      canvas.height,
      'white'
    );
    const bytes = Uint8Array.from(
      atob(canvas.toDataURL('image/png').split(',')[1]),
      (s) => s.charCodeAt(0)
    );
    await IOUtils.write(dir + '\\index-controls.png', bytes);
    report.screenshot = true;
  } catch (e) {
    report.error = String(e) + ' ' + e.stack;
  }
  await IOUtils.writeUTF8(
    dir + '\\native-results.json',
    JSON.stringify(report, null, 2)
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
