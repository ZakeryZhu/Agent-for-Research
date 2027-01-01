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

  async function snapshot(w, root, name) {
    await new Promise((r) => {
      const timer = w.setTimeout(r, 100);
      w.requestAnimationFrame(() =>
        w.requestAnimationFrame(() => {
          w.clearTimeout(timer);
          r();
        })
      );
    });
    const b = root.getBoundingClientRect(),
      canvas = w.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    const scale = w.devicePixelRatio;
    canvas.width = Math.ceil(b.width * scale);
    canvas.height = Math.ceil(b.height * scale);
    const context = canvas.getContext('2d');
    context.scale(scale, scale);
    context.drawWindow(
      w,
      b.x + w.scrollX,
      b.y + w.scrollY,
      Math.ceil(b.width),
      Math.ceil(b.height),
      'white'
    );
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
    return [canvas.width, canvas.height];
  }
  let root;
  const trace = async (step) =>
    IOUtils.writeUTF8(PathUtils.join(dir, 'phase.txt'), step);
  try {
    await trace('starting');
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    win.resizeTo(1180, 870);
    a.show(win);
    await a.connect(false);
    await fixture('sync-mode');
    await trace('sync mode');
    const v = a.views.get(win),
      picker = v.paperPicker;
    const change = (select, value) => {
      select.value = value;
      select.dispatchEvent(new win.Event('change', { bubbles: true }));
    };
    const search = (value) => {
      picker.search.value = value;
      picker.search.dispatchEvent(new win.Event('input', { bubbles: true }));
    };
    const ready = async () => {
      await wait(
        () =>
          !picker.panel.hidden &&
          (picker.ready || picker.list.textContent.includes('Error')),
        'paper list: ' + picker.list.textContent
      );
      check('Panel ready', picker.ready);
    };
    report.phase = 'sync';
    const collection = new Zotero.Collection();
    collection.name = 'Methods';
    await collection.saveTx();
    await trace('collection created');
    const items = [],
      attachments = [];
    for (let i = 0; i < 3; i++) {
      const item = new Zotero.Item('journalArticle');
      item.setField(
        'title',
        [
          'Control and methods',
          'Independent replication',
          'A comparison across collections'
        ][i]
      );
      item.setField('date', String(2020 + i));
      item.setCreators([
        { creatorType: 'author', lastName: ['Lee', 'Davis', 'Rodriguez'][i] }
      ]);
      if (i < 2) item.addToCollection(collection.id);
      if (i === 2) item.addTag('cross-group');
      await item.saveTx();
      await trace('article created ' + i);
      items.push(item);
      attachments.push(
        await Zotero.Attachments.importFromFile({
          file: PathUtils.join(dir, 'source.pdf'),
          parentItemID: item.id
        })
      );
    }
    const duplicate = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'scan.pdf'),
      parentItemID: items[0].id
    });
    await a.ensureLibrarySync(true);
    await trace('sync');
    await wait(() => !a.syncing, 'before sync');
    await a.sync(true);
    await wait(() => a.syncRows?.size === 4, '4 sources');
    await a.newConversation();
    const cid = a.conversation;
    await win.ZoteroPane.collectionsView.selectByID('C' + collection.id);
    await trace('select items');
    await win.ZoteroPane.itemsView.selectItems(
      items.slice(0, 2).map((item) => item.id)
    );
    await sleep(180);
    report.phase = 'selection';
    await trace('paper picker');
    change(v.scope.select, 'pick');
    await ready();
    check(
      'Current collection contains two papers, not three attachments',
      picker.tab === 'inCollection' && picker.matches.length === 2
    );
    check('Add native Zotero selection', !picker.add.hidden);
    picker.add.click();
    await sleep(70);
    check('Native selection deduplicated', picker.draft.size === 2);
    picker.cancel.click();
    await sleep(80);
    check('Cancel has no side effects', a.pickedPapers === null);
    a.setPapers([]);
    let blocked = false;
    try {
      await a.selection();
    } catch (e) {
      blocked = e.message.includes('Zotero');
    }
    check('Clear cannot silently reuse a library multi-selection', blocked);
    a.setPapers(null);
    const open = async (att) => {
      const reader = await Zotero.Reader.open(att.id);
      await reader._initPromise;
      await wait(
        () =>
          Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID)?.itemID ===
          att.id,
        'opened reader'
      );
      await sleep(150);
    };
    await open(attachments[0]);
    a.resizePanel(win, 320);
    await sleep(180);
    change(v.scope.select, 'pick');
    await ready();
    check(
      'Current reader prechecked',
      picker.tab === 'open' &&
        picker.draft.size === 1 &&
        picker.matches.length === 1
    );
    const first = [...picker.draft][0];
    search('RODRIGUEZ cross-group 2022');
    check(
      'Cross-collection author, tag and year search',
      picker.matches.length === 1
    );
    picker.list.querySelector('input').click();
    check('Selection kept across searches', picker.draft.size === 2);
    search('');
    picker.tabs.get('all').click();
    await sleep(100);
    check('All papers deduplicated', picker.matches.length === 3);
    report.phase = 'folders';
    const folder = (id) =>
      picker.list.querySelector('[data-key="folder-' + id + '"]');
    const visiblePapers = () =>
      picker.list.querySelectorAll('input[type=checkbox]');
    const toggle = async (id) => {
      const previous = folder(id).getAttribute('aria-expanded');
      folder(id).click();
      await wait(
        () => folder(id)?.getAttribute('aria-expanded') !== previous,
        'toggle folder ' + id
      );
    };
    const unfiled = 'unfiled-' + collection.libraryID;
    const english = env.get('ZRA_UI_LANGUAGE') === 'en-US';
    const label = (zh, en) => (english ? en : zh);
    check(
      'All shows collapsed collections and unfiled, without individual papers',
      folder(collection.id)?.getAttribute('aria-expanded') === 'false' &&
        folder(unfiled) &&
        !visiblePapers().length
    );
    await snapshot(win, picker.panel, 'collapsed.png');
    check(
      'Localized folder names, tabs, count, clear and confirmation',
      folder(unfiled).title === label('未分类文献', 'Unfiled papers') &&
        picker.tabs.get('all').textContent ===
          label('全部文献', 'All documents') &&
        picker.total.textContent === label('已选 2 篇', '2 selected') &&
        picker.clear.textContent === label('清空', 'Clear') &&
        picker.confirm.textContent === label('确定', 'Apply') &&
        Array.from(picker.tabs.values()).every(
          (tab) => tab.scrollWidth <= tab.clientWidth + 1
        )
    );
    await toggle(collection.id);
    check(
      'Opening a folder shows its direct papers once',
      visiblePapers().length === 2
    );
    const child = new Zotero.Collection();
    child.name = 'Nested studies';
    child.parentID = collection.id;
    await child.saveTx();
    await wait(() => folder(child.id), 'new empty subcollection while open');
    check(
      'Parent stays open after live addition',
      folder(collection.id).getAttribute('aria-expanded') === 'true' &&
        picker.draft.size === 2
    );
    await toggle(child.id);
    check(
      'Empty collection is visible with feedback',
      picker.list.querySelector('.zra-paper-note')?.textContent ===
        label('此收藏夹暂无文献', 'No papers in this collection')
    );
    items[1].addToCollection(child.id);
    await items[1].saveTx();
    await wait(() => visiblePapers().length === 3, 'new collection membership');
    const duplicates = [...visiblePapers()].filter((x) =>
      x.parentElement.textContent.includes('Independent replication')
    );
    duplicates[0].click();
    check(
      'One selection for a paper filed twice',
      duplicates.length === 2 &&
        duplicates.every((x) => x.checked) &&
        picker.draft.size === 3
    );
    picker.clear.click();
    await wait(() => !picker.draft.size, 'clear nested folders');
    check(
      'Clear keeps nested folders open and resets every duplicate checkbox',
      picker.ready &&
        !picker.panel.hidden &&
        folder(collection.id).getAttribute('aria-expanded') === 'true' &&
        folder(child.id).getAttribute('aria-expanded') === 'true' &&
        duplicates.every((x) => x.isConnected && !x.checked) &&
        !picker.list.querySelector('input:checked') &&
        picker.total.textContent === label('已选 0 篇', '0 selected')
    );
    for (const box of visiblePapers()) if (!box.checked) box.click();
    await toggle(unfiled);
    [...visiblePapers()].find((box) => !box.checked).click();
    await toggle(unfiled);
    const restored = [...visiblePapers()].filter((x) =>
      x.parentElement.textContent.includes('Independent replication')
    );
    restored[1].click();
    check(
      'Uncheck propagates between folders',
      restored.every((x) => !x.checked) && picker.draft.size === 2
    );
    check(
      'Parent counts unique papers across nested collections',
      folder(collection.id).querySelector('small').textContent === '2' &&
        folder(child.id).querySelector('small').textContent === '1'
    );
    await toggle(collection.id);
    check(
      'Folding a parent hides its descendants, keeps the draft',
      !folder(child.id) && !visiblePapers().length && picker.draft.has(first)
    );
    await toggle(collection.id);
    child.name = 'Renamed studies';
    await child.saveTx();
    await wait(() => folder(child.id)?.title === child.name, 'live rename');
    check(
      'Nested folder keeps its state on rename and parent collapse',
      folder(child.id).getAttribute('aria-expanded') === 'true' &&
        visiblePapers().length === 3
    );
    await snapshot(win, picker.panel, 'nested.png');
    child.parentID = false;
    await child.saveTx();
    await wait(
      () => folder(child.id)?.style.marginInlineStart === '0px',
      'move to top level'
    );
    await toggle(collection.id);
    check(
      'Moved folder independent of former parent',
      visiblePapers().length === 1 && folder(child.id)
    );
    search('replication');
    check(
      'Search crosses folded folders without duplicates',
      visiblePapers().length === 1 && !folder(child.id)
    );
    search('');
    check(
      'Clearing search restores expanded branches',
      folder(child.id)?.getAttribute('aria-expanded') === 'true' &&
        visiblePapers().length === 1
    );
    items[1].removeFromCollection(child.id);
    await items[1].saveTx();
    await wait(() => !visiblePapers().length, 'live membership removal');
    const citation = new Zotero.Item('journalArticle');
    citation.setField('title', 'New citation awaiting an attachment');
    citation.addToCollection(child.id);
    await citation.saveTx();
    await wait(
      () => visiblePapers().length === 1,
      'new metadata without an attachment'
    );
    check(
      'Citation without a synced PDF is visible and disabled',
      visiblePapers()[0].disabled &&
        picker.list.textContent.includes('New citation') &&
        picker.list.querySelector('.zra-paper-warning')?.textContent ===
          label('无 PDF 附件', 'No PDF attachment')
    );
    check(
      'Local-only PDF warning is localized',
      a.unsyncedPaper(items[0], new Set()).row.localReason ===
        label('PDF 尚未同步', 'PDF not synced yet')
    );
    await snapshot(win, picker.panel, 'metadata.png');
    await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'source.pdf'),
      parentItemID: citation.id
    });
    await wait(
      () => visiblePapers().length === 1 && !visiblePapers()[0].disabled,
      'attachment auto-sync'
    );
    check(
      'New PDF becomes selectable after sync, no duplicate or lost draft',
      picker.draft.size === 2 &&
        !visiblePapers()[0].checked &&
        picker.list.textContent.includes('New citation')
    );
    await citation.eraseTx();
    await wait(() => !visiblePapers().length, 'removed citation disappears');
    const batch = [];
    await Zotero.DB.executeTransaction(async () => {
      for (let i = 0; i < 45; i++) {
        const item = new Zotero.Item('journalArticle');
        item.setField('title', 'Large collection study ' + i);
        item.addToCollection(child.id);
        await item.save();
        batch.push(item);
      }
    });
    await wait(
      () => visiblePapers().length >= 35,
      'large collection first page'
    );
    picker.list.scrollTop = picker.list.scrollHeight;
    await wait(
      () => visiblePapers().length === batch.length,
      'scroll to final paper'
    );
    check(
      'All papers in a large collection can be reached',
      picker.list.textContent.includes('Large collection study 44') &&
        picker.draft.size === 2
    );
    await toggle(collection.id);
    picker.list.scrollTop = picker.list.scrollHeight;
    await wait(() => folder(unfiled), 'last folder after expanding parent');
    await toggle(unfiled);
    picker.list.scrollTop = picker.list.scrollHeight;
    await sleep(120);
    const scrolled = picker.list.scrollTop;
    const finalRow = [...visiblePapers()].at(-1);
    picker.clear.click();
    await wait(() => picker.clear.disabled, 'clear on later page');
    check(
      'Clear keeps scroll position, loaded rows and active tab',
      !picker.panel.hidden &&
        picker.tab === 'all' &&
        scrolled > 0 &&
        Math.abs(picker.list.scrollTop - scrolled) <= 1 &&
        finalRow.isConnected &&
        !picker.list.querySelector('input:checked') &&
        folder(child.id).getAttribute('aria-expanded') === 'true' &&
        [...visiblePapers()].filter((box) => box.disabled).length ===
          batch.length
    );
    for (const box of visiblePapers())
      if (
        !box.disabled &&
        !box.parentElement.textContent.includes('Independent replication')
      )
        box.click();
    check('Pick two without reopening the folder', picker.draft.size === 2);
    await toggle(unfiled);
    await toggle(collection.id);
    await Zotero.DB.executeTransaction(async () => {
      for (const item of batch) await item.erase();
    });
    await wait(() => !visiblePapers().length, 'empty after bulk removal');
    const childId = child.id;
    await child.eraseTx();
    await wait(() => !folder(childId), 'live collection deletion');
    await toggle(unfiled);
    check(
      'Unfiled papers accessible and selected',
      visiblePapers().length === 1 &&
        visiblePapers()[0].checked &&
        picker.draft.size === 2
    );
    await toggle(unfiled);
    await toggle(collection.id);
    const box = picker.panel.getBoundingClientRect(),
      sidebar = v.box.getBoundingClientRect();
    report.geometry = { box: box.toJSON(), sidebar: sidebar.toJSON() };
    check(
      'Fits narrow sidebar',
      box.width > 200 &&
        box.left >= sidebar.left &&
        box.right <= sidebar.right + 1 &&
        box.top >= sidebar.top &&
        picker.panel.scrollWidth <= picker.panel.clientWidth + 1
    );
    await snapshot(win, picker.panel, 'papers.png');
    picker.confirm.click();
    await wait(() => a.pickedPapers?.length === 2, 'saved papers');
    const chosen = [...a.pickedPapers];
    check(
      'Selected count replaces scope; no second clear control',
      !picker.toggle.hidden &&
        v.scope.wrap.hidden &&
        !v.composer.querySelector('.zra-paper-reset')
    );
    const addedWhileClosed = new Zotero.Collection();
    addedWhileClosed.name =
      'A collection with a long name — 新建的收藏夹 '.repeat(3);
    await addedWhileClosed.saveTx();
    await picker.open();
    picker.tabs.get('all').click();
    await wait(
      () => folder(addedWhileClosed.id),
      'show a new collection on reopen'
    );
    check(
      'Fresh folder list on reopen, all branches collapsed, selection retained',
      !visiblePapers().length &&
        picker.draft.size === 2 &&
        folder(addedWhileClosed.id).title === addedWhileClosed.name
    );
    check(
      'Long mixed-language folder label stays within the sidebar',
      picker.list.scrollWidth <= picker.list.clientWidth + 1 &&
        folder(addedWhileClosed.id).getAttribute('aria-label') ===
          addedWhileClosed.name
    );
    picker.cancel.click();
    await wait(() => picker.panel.hidden, 'close before new reader');
    await open(duplicate);
    await picker.open();
    check(
      'Keeps original attachment when another edition is open',
      picker.draft.has(first) && picker.matches.length === 2
    );
    picker.list.querySelector('input').click();
    await sleep(50);
    check(
      'Ordinary checkbox changes wait for confirmation',
      picker.draft.size === 1 && a.pickedPapers.length === 2
    );
    picker.cancel.click();
    await sleep(70);
    await a.newConversation();
    check(
      'New chat uses original default',
      a.pickedPapers === null && a.scopeChoice() === 'all'
    );
    await a.load(cid);
    check(
      'Old chat restores exact scope',
      JSON.stringify((await a.selection()).source_ids) ===
        JSON.stringify(chosen)
    );
    report.phase = 'skills';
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
    root.querySelector('#zra-tab-skills').click();
    await wait(
      () =>
        !root.querySelector('.zra-skill-import').closest('[role=tabpanel]')
          .hidden,
      'skills tab'
    );
    const { FilePicker } = ChromeUtils.importESModule(
      'chrome://zotero/content/modules/filePicker.mjs'
    );
    const dialog = new FilePicker();
    dialog.init(win, 'Import Markdown', dialog.modeOpen);
    dialog.appendFilter('Markdown', '*.md');
    check(
      'Native Markdown dialog available',
      typeof dialog.show === 'function' && typeof dialog.returnOK === 'number'
    );
    const file = PathUtils.join(dir, 'SKILL.md');
    await IOUtils.writeUTF8(
      file,
      '---\nname: "Compare methods"\ndescription: methods\n---\nUse a two-row table.\n<script>never()</script>'
    );
    const section = root.querySelector('.zra-skill-import');
    check(
      'Import is in the header and chat stays uncluttered',
      section.firstElementChild.querySelector('.zra-import-skill') &&
        section.querySelector('[role=tooltip]').hidden &&
        v.activeSkill.hidden &&
        v.skillChoices.hidden &&
        !section.querySelector('.zra-note, img')
    );
    const skillHelp = section.querySelector('[role=tooltip]');
    check(
      'Numbered instructions show both slash variants',
      skillHelp.querySelectorAll('ol > li').length === 3 &&
        skillHelp.textContent.includes('/') &&
        skillHelp.textContent.includes('／')
    );
    check(
      'Old skill warning is absent',
      !/本次提问发给所选模型|Check for secrets before importing/.test(
        skillHelp.textContent
      )
    );
    a.skills.choose = async () => file;
    section.querySelector('.zra-import-skill').click();
    await wait(() => section.querySelector('pre'), 'preview');
    check(
      'Preview as text, no script execution',
      !section.querySelector('script') &&
        section.querySelector('pre').textContent.includes('<script>') &&
        !a.skills.entries.length
    );
    section.querySelector('.zra-skill-actions button:last-child').click();
    await wait(() => a.skills.entries.length === 1, 'skill import');
    check(
      'Name from front matter, no metadata in content',
      a.skills.entries[0].name === 'Compare methods' &&
        a.skills.entries[0].content.startsWith('Use a two-row')
    );
    const fresh = new a.skills.constructor(a, PathUtils.join(dir, 'profile'));
    await fresh.load();
    check(
      'Import persists across reload',
      fresh.enabledEntries[0]?.name === 'Compare methods'
    );
    let rejected = false;
    try {
      await a.skills.save(null, {
        name: 'compare methods',
        content: 'duplicate'
      });
    } catch {
      rejected = true;
    }
    check('Collision rejected', rejected && a.skills.entries.length === 1);
    const rowsUI = section.querySelectorAll(
      '.zra-skill-list > .zra-integration-row'
    );
    const switches = [...section.querySelectorAll('input[role=switch]')];
    const custom = switches[1];
    await snapshot(win, section, 'import.png');
    report.geometry.skills = [...rowsUI].map((r) => ({
      edge: r.querySelector('label')?.getBoundingClientRect().right,
      border: win.getComputedStyle(r).borderTopWidth
    }));
    check(
      'Built-in and custom rows have a divider, no badges and aligned switches',
      rowsUI.length === 2 &&
        switches.length === 2 &&
        custom.checked &&
        ![...rowsUI].some((row) => row.querySelector('.zra-skill-badge')) &&
        parseFloat(report.geometry.skills[1].border) > 0 &&
        rowsUI[1].querySelector('.zra-integration-name').textContent ===
          'Compare methods' &&
        rowsUI[0].querySelector('label').getBoundingClientRect().right ===
          rowsUI[1].querySelector('label').getBoundingClientRect().right
    );
    check(
      'Both kinds of skill use the same font size',
      [...rowsUI].every(
        (r) =>
          win.getComputedStyle(r.querySelector('.zra-integration-name'))
            .fontSize === '15px'
      )
    );
    const expand = rowsUI[1].querySelector('.zra-skill-toggle');
    const preview = rowsUI[1].querySelector('pre');
    expand.click();
    await wait(() => !preview.hidden, 'expand imported skill');
    check(
      'Preview uses plain text and does not change the switch',
      preview.textContent.includes('<script>') &&
        !preview.querySelector('script') &&
        custom.checked
    );
    expand.click();
    await wait(() => preview.hidden, 'collapse imported skill');
    check(
      'Collapsed preview does not retain duplicated text',
      !preview.textContent && custom.checked
    );
    check(
      'Labels for imported and built-in skills and their launcher match the app language',
      rowsUI[0].querySelector('h3').textContent ===
        label('文献综述写作', 'Literature review writing') &&
        section.querySelector('.zra-import-skill').textContent ===
          label('+ 导入技能', '+ Import skill') &&
        v.skillChoices.getAttribute('aria-label') ===
          label('本次提问使用的技能', 'Skill for this question') &&
        v.input.title ===
          label('输入 / 选择自定义技能', 'Type / to choose a custom skill')
    );
    const type = (value) => {
      v.input.value = value;
      v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
    };
    const useSkill = async (trigger) => {
      type(trigger);
      check(
        'Slash lists enabled skills',
        !v.skillChoices.hidden &&
          v.skillChoices.firstElementChild.textContent === 'Compare methods'
      );
      v.skillChoices.firstElementChild.click();
      await wait(
        () => a.selectedSkill && v.skillChoices.hidden,
        'choose custom skill'
      );
    };
    await useSkill('/');
    custom.click();
    await wait(() => !custom.disabled, 'disable imported skill');
    await fresh.load();
    check(
      'Switch off clears selected skill and persists without deleting it',
      !a.selectedSkill &&
        v.activeSkill.hidden &&
        v.skillChoices.hidden &&
        !fresh.enabledEntries.length &&
        fresh.entries[0].content === a.skills.entries[0].content &&
        !custom.checked &&
        switches[0].checked &&
        (await IOUtils.exists(file))
    );
    type('/');
    check(
      'Disabled skills cannot be invoked with slash',
      v.skillChoices.hidden
    );
    type('');
    custom.click();
    await wait(() => !custom.disabled, 'enable imported skill');
    await fresh.load();
    check(
      'Switch on restores availability without reselecting',
      custom.checked &&
        fresh.enabledEntries.length === 1 &&
        v.activeSkill.hidden &&
        v.skillChoices.hidden &&
        !a.selectedSkill
    );
    root.remove();
    check(
      'No persistent skill icon or picker in toolbar',
      !v.composer.querySelector('.zra-skill-select') &&
        v.composer.querySelectorAll('.zra-research-tools select').length ===
          1 &&
        v.activeSkill.hidden &&
        v.skillChoices.hidden
    );
    await snapshot(win, v.composer, 'idle.png');
    type('/ordinary/path');
    check(
      'Ordinary input preserved',
      v.skillChoices.hidden && a.draft === '/ordinary/path'
    );
    type('Draft\n/');
    v.input.dispatchEvent(
      new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    );
    check(
      'Escape dismisses skills without losing text',
      v.skillChoices.hidden && a.draft === 'Draft\n'
    );
    await useSkill('／');
    v.activeSkill.click();
    await wait(() => !a.selectedSkill && v.activeSkill.hidden, 'cancel skill');
    await useSkill('/');
    await sleep(100);
    await snapshot(win, v.composer, 'composer.png');
    check(
      'Active skill and paper count fit the narrow sidebar',
      v.composer.scrollWidth <= v.composer.clientWidth + 1 &&
        picker.label.scrollWidth <= picker.label.clientWidth + 1 &&
        !v.activeSkill.hidden &&
        v.activeSkill.textContent === 'Compare methods' &&
        !a.draft &&
        !v.input.value
    );
    await a.newConversation();
    check('Skill does not follow to new chat', !a.selectedSkill);
    await a.load(cid);
    check(
      'Unsent draft keeps skill',
      a.selectedSkill?.name === 'Compare methods'
    );
    report.phase = 'task';
    await a.send('Compare the two papers');
    const request = (await fixture('state')).requests
      .filter((r) => r.path.endsWith('/tasks'))
      .at(-1).body;
    check(
      'Task contains only checked IDs and selected instructions',
      request.scope.mode === 'attachments' &&
        request.scope.require_all &&
        JSON.stringify(request.scope.source_ids) === JSON.stringify(chosen) &&
        request.custom_skill.content === fresh.entries[0].content &&
        !('enabled' in request.custom_skill) &&
        request.question === 'Compare the two papers'
    );
    check(
      'Skill resets after send',
      !a.selectedSkill && v.activeSkill.hidden && v.skillChoices.hidden
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'stop');
    picker.toggle.click();
    await ready();
    picker.tabs.get('all').click();
    await wait(
      () => folder(collection.id),
      'switch from saved papers to folders'
    );
    await toggle(collection.id);
    picker.clear.click();
    await wait(() => a.pickedPapers?.length === 0, 'clear committed list');
    check(
      'Clear saved papers and immediately pick replacements in the same folder',
      !picker.panel.hidden &&
        picker.tab === 'all' &&
        visiblePapers().length === 2 &&
        !picker.list.querySelector('input:checked') &&
        !picker.confirm.disabled &&
        a.restorePapers(cid)?.length === 0
    );
    for (const box of visiblePapers()) box.click();
    const replacements = [...picker.draft];
    picker.confirm.click();
    await wait(() => picker.panel.hidden, 'confirm replacements');
    check(
      'Only the two replacement papers are committed',
      replacements.length === 2 &&
        replacements.some((id) => !chosen.includes(id)) &&
        JSON.stringify((await a.selection()).source_ids) ===
          JSON.stringify(replacements)
    );
    await a.send('Compare the replacement pair');
    const comparison = (await fixture('state')).requests
      .filter((r) => r.path.endsWith('/tasks'))
      .at(-1).body;
    check(
      'The next comparison sends only the replacement pair',
      comparison.question === 'Compare the replacement pair' &&
        comparison.scope.mode === 'attachments' &&
        comparison.scope.require_all &&
        JSON.stringify(comparison.scope.source_ids) ===
          JSON.stringify(replacements)
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'stop comparison');
    await picker.open();
    search('replication');
    const hit = picker.list.querySelector('input');
    picker.clear.click();
    await wait(() => a.pickedPapers?.length === 0, 'clear during search');
    check(
      'Clear preserves the search and lets the user recheck an existing hit',
      !picker.panel.hidden &&
        picker.search.value === 'replication' &&
        hit.isConnected &&
        !hit.checked &&
        !hit.disabled
    );
    hit.click();
    picker.cancel.click();
    await wait(() => picker.panel.hidden, 'cancel only the new draft');
    check(
      'Clear immediately commits an empty selection in this chat',
      a.scopeChoice() === 'selected' &&
        a.pickedPapers?.length === 0 &&
        a.restorePapers(cid)?.length === 0 &&
        picker.toggle.hidden &&
        !v.scope.wrap.hidden &&
        v.scope.select.value === 'selected'
    );
    const single = await a.selection();
    const rows = (await fixture('sync-state')).records;
    check(
      'Reset targets exactly the currently open PDF',
      single.source_ids.length === 1 &&
        single.source_ids[0] ===
          rows.find((row) => row.attachment_key === duplicate.key).source_id
    );
    await a.send('Just the current PDF');
    const second = (await fixture('state')).requests
      .filter((r) => r.path.endsWith('/tasks'))
      .at(-1).body;
    check(
      'Follow-up omits skill and old papers',
      !second.custom_skill &&
        JSON.stringify(second.scope) === JSON.stringify(single)
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'second stop');
    await a.newConversation();
    await a.load(cid);
    await picker.open();
    check(
      'Returning to the chat and reopening after Clear does not preselect any PDF',
      a.scopeChoice() === 'selected' &&
        !picker.draft.size &&
        !picker.list.querySelector('input:checked')
    );
    picker.cancel.click();
    await wait(() => picker.panel.hidden, 'close cleared picker');
    a.setPapers(['missing']);
    await picker.open();
    check(
      'No silent widening on a missing source',
      picker.confirm.disabled && picker.draft.size === 1
    );
    picker.list.querySelector('input').click();
    check(
      'Can still clear committed papers after unchecking the last item',
      !picker.draft.size && !picker.clear.disabled
    );
    picker.clear.click();
    await wait(() => a.scopeChoice() === 'selected', 'clear missing papers');
    check(
      'Clear inside picker restores current PDF',
      !picker.panel.hidden &&
        picker.tab === 'picked' &&
        !picker.matches.length &&
        !picker.confirm.disabled &&
        v.scope.select.value === 'selected'
    );
    picker.confirm.click();
    await wait(() => picker.panel.hidden, 'confirm empty selection');
    a.setPapers(chosen);
    const catalog = a.paperCatalog;
    a.paperCatalog = async () => {
      throw Error('Synthetic offline');
    };
    await picker.open();
    picker.clear.click();
    await wait(() => a.pickedPapers?.length === 0, 'clear offline');
    a.paperCatalog = catalog;
    check(
      'Can clear even when loading the paper list fails',
      !picker.panel.hidden &&
        a.restorePapers(cid)?.length === 0 &&
        a.scopeChoice() === 'selected'
    );
    picker.cancel.click();
    await wait(() => picker.panel.hidden, 'close offline picker');
    report.phase = 'passed';
  } catch (e) {
    const app = Zotero.ZRA;
    report.panel = app?.views
      .get(win)
      ?.paperPicker?.list?.textContent?.slice(0, 300);
    report.error = String(e) + '\n' + e.stack + '\n' + (app?.uiError || '');
  } finally {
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
