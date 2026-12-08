/* exported startup, shutdown, install, uninstall */
/* Test-only bootstrap. Never included in the release plugin. Synthetic isolated library only. */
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
  const report = { version: Zotero.version, checks: [], errors: [] };
  const save = () =>
    IOUtils.writeUTF8(
      dir + '\\native-smoke.json',
      JSON.stringify(report, null, 2)
    );
  const check = (name, ok, detail) => {
    report.checks.push({ name, passed: !!ok, detail });
  };
  const delay = (ms) =>
    new Promise((r) => Zotero.getMainWindow().setTimeout(r, ms));
  const geometry = (node) => {
    if (!node) return null;
    const b = node.getBoundingClientRect(),
      s = node.ownerDocument.defaultView.getComputedStyle(node);
    return {
      tag: node.localName,
      id: node.id,
      cls: node.className?.baseVal ?? node.className,
      x: b.x,
      y: b.y,
      width: b.width,
      height: b.height,
      scrollWidth: node.scrollWidth,
      clientWidth: node.clientWidth,
      css: Object.fromEntries(
        [
          'display',
          'width',
          'minWidth',
          'maxWidth',
          'height',
          'minHeight',
          'maxHeight',
          'boxSizing',
          'fontSize',
          'lineHeight',
          'whiteSpace',
          'flex',
          'padding',
          'margin'
        ].map((k) => [k, s[k]])
      )
    };
  };
  const layoutChecks = async (a, w, d) => {
    const pane = d.getElementById('zra-sidebar');
    report.layout = {
      viewport: {
        width: w.innerWidth,
        height: w.innerHeight,
        dpr: w.devicePixelRatio
      },
      chat: [],
      settings: []
    };
    const within = (inner, outer) => {
      const i = inner.getBoundingClientRect(),
        o = outer.getBoundingClientRect();
      return (
        i.left >= o.left - 1 &&
        i.right <= o.right + 1 &&
        i.top >= o.top - 1 &&
        i.bottom <= o.bottom + 1
      );
    };
    const overflow = (el) => el.scrollWidth > el.clientWidth + 1;
    const visible = (el) => {
      for (
        let n = el.parentElement;
        n && n !== el.ownerDocument.documentElement;
        n = n.parentElement
      ) {
        if (
          n.localName === 'details' &&
          !n.open &&
          !n.querySelector(':scope > summary')?.contains(el)
        )
          return false;
      }
      return el.getBoundingClientRect().height > 0;
    };
    const textFits = (el) => {
      const s = el.ownerDocument.defaultView.getComputedStyle(el),
        b = el.getBoundingClientRect();
      return (
        b.height + 1 >=
        parseFloat(s.lineHeight) +
          parseFloat(s.paddingTop) +
          parseFloat(s.paddingBottom) +
          parseFloat(s.borderTopWidth) +
          parseFloat(s.borderBottomWidth)
      );
    };
    const savedMessages = a.messages;
    a.messages = [
      {
        id: 999,
        role: 'assistant',
        model: 'layout-fixture',
        text:
          '这是用于检查布局的合成文字，不是模型生成的回答。'.repeat(12) +
          ' https://example.invalid/' +
          'a'.repeat(150)
      }
    ];
    a.render();
    for (const width of [320, 420, 560]) {
      a.resizePanel(w, width);
      await delay(150);
      const box = d.querySelector('.zra'),
        header = d.querySelector('.zra-header'),
        compose = d.querySelector('.zra-compose'),
        feed = d.querySelector('.zra-feed');
      const major = [header, compose, feed, d.querySelector('.zra-status')];
      const controls = [...box.querySelectorAll('button,select,textarea')];
      const expectedWidth = Math.max(
        320,
        Math.min(width, w.innerWidth * 0.52, 640)
      );
      check(
        'chat_' + width + '_actual_width',
        Math.abs(pane.getBoundingClientRect().width - expectedWidth) < 1,
        geometry(pane)
      );
      check(
        'chat_' + width + '_bounds',
        major.every((n) => within(n, pane)) &&
          controls.every((n) => within(n, box))
      );
      check(
        'chat_' + width + '_no_horizontal_overflow',
        [
          pane,
          box,
          ...major,
          ...box.querySelectorAll('.zra-message,.zra-controls')
        ].every((n) => !overflow(n))
      );
      check(
        'chat_' + width + '_button_text',
        controls.filter((n) => n.localName === 'button').every(textFits)
      );
      const b = feed.getBoundingClientRect(),
        hit = d.elementFromPoint(b.x + 8, b.y + 8);
      check(
        'chat_' + width + '_not_covered_by_zotero',
        !!hit?.closest('.zra'),
        { hit: hit?.id || hit?.className }
      );
      check(
        'chat_' + width + '_input_readable',
        w.getComputedStyle(compose.querySelector('textarea')).fontSize ===
          '17px' &&
          w.getComputedStyle(feed.querySelector('.zra-message')).fontSize ===
            '18px'
      );
      report.layout.chat.push({
        requested_width: width,
        pane: geometry(pane),
        feed: geometry(feed),
        textarea: geometry(compose.querySelector('textarea')),
        header: geometry(header),
        controls: controls.map(geometry),
        native: geometry(d.getElementById('appcontent'))
      });
    }
    const splitter = d.getElementById('zra-splitter');
    a.resizePanel(w, 420);
    await delay(50);
    splitter.dispatchEvent(
      new w.MouseEvent('mousedown', { button: 0, clientX: 700, bubbles: true })
    );
    w.dispatchEvent(
      new w.MouseEvent('mousemove', { clientX: 640, bubbles: true })
    );
    w.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
    await delay(50);
    check(
      'splitter_mouse_drag_and_save',
      Math.abs(pane.getBoundingClientRect().width - 480) < 1 &&
        a.getPref('width') === 480
    );
    splitter.dispatchEvent(
      new w.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })
    );
    await delay(50);
    check(
      'splitter_keyboard_resize',
      Math.abs(pane.getBoundingClientRect().width - 460) < 1
    );
    a.resizePanel(w, 420, true);
    a.messages = savedMessages;
    a.render();
    a.hide(w);
    check(
      'closing_panel_restores_native_style',
      !d.getElementById('browser').classList.contains('zra-panel-open')
    );
    a.show(w);
    const pop = w.openDialog(
      'chrome://zra/content/chat-window.xhtml',
      'zra-test-expanded',
      'chrome,dialog=no,resizable',
      a
    );
    await delay(500);
    const popbox = pop.document.querySelector('.zra');
    check(
      'expanded_view_layout',
      popbox &&
        popbox.clientWidth > 600 &&
        !overflow(popbox) &&
        within(pop.document.querySelector('.zra-compose'), popbox)
    );
    pop.close();
    await a.openSettings();
    await delay(800);
    const pref = Services.wm.getMostRecentWindow('zotero:pref'),
      root = pref?.document.getElementById('zra-settings');
    check(
      'settings_three_primary_roles',
      JSON.stringify(
        [...root.querySelectorAll('.zra-roles [data-role]')].map(
          (n) => n.dataset.role
        )
      ) === JSON.stringify(['main', 'memory', 'rerank'])
    );
    check(
      'embedding_is_collapsed_advanced',
      root.querySelector('.zra-advanced [data-role=embedding]') &&
        !root.querySelector('.zra-advanced').open
    );
    check('no_expansion_editor', !root.querySelector('[data-role=expansion]'));
    for (const width of [360, 560]) {
      root.style.width = width + 'px';
      root.querySelector('.zra-advanced').open = true;
      await delay(150);
      const controls = [
        ...root.querySelectorAll('input:not([type=checkbox]),select,button')
      ].filter(visible);
      check(
        'settings_' + width + '_controls_fit',
        controls.every((n) => within(n, n.closest('fieldset') || root)),
        controls
          .filter((n) => !within(n, n.closest('fieldset') || root))
          .map(geometry)
      );
      check(
        'settings_' + width + '_no_horizontal_overflow',
        [
          root,
          ...root.querySelectorAll('fieldset,.zra-row,.zra-connection-grid')
        ]
          .filter((n) => n.getBoundingClientRect().height > 0)
          .every((n) => !overflow(n))
      );
      check(
        'settings_' + width + '_button_text',
        controls.filter((n) => n.localName === 'button').every(textFits)
      );
      report.layout.settings.push({
        requested_width: width,
        root: geometry(root),
        role: geometry(root.querySelector('[data-role=main]')),
        controls: controls.map(geometry)
      });
    }
    // Actual native form events, intercepted settings/test endpoints. No credential storage or model call.
    const originalAPI = a.api,
      settings = await originalAPI.call(a, a.path('/settings'));
    let submitted;
    const settled = async (predicate) => {
      for (let i = 0; i < 80; i++) {
        if (predicate()) return;
        await delay(50);
      }
      throw new Error('settings test did not settle');
    };
    a.api = async function (path, method, body) {
      if (path === a.path('/settings') && method === 'PUT') {
        submitted = body;
        return settings;
      }
      return originalAPI.call(this, path, method, body);
    };
    try {
      const saveButton = root.querySelector(
          '[data-action=save-model-settings]'
        ),
        mainButton = root.querySelector('[data-action=test-main]'),
        mainResult = root.querySelector('[data-status=main]');
      root.querySelector('[data-role=main] input').value = 'synthetic-model';
      saveButton.click();
      await settled(() => submitted && !saveButton.disabled);
      check(
        'saving_visible_roles_preserves_expansion',
        submitted?.roles.main.model === 'synthetic-model' &&
          JSON.stringify(submitted.roles.expansion) ===
            JSON.stringify(settings.roles.expansion)
      );
      check(
        'save_feedback_is_local',
        root.querySelector('[data-status=save]').textContent.includes('已保存')
      );
      const key = root.querySelector('input[type=password]'),
        clear = key
          .closest('fieldset')
          .querySelectorAll('input[type=checkbox]')[1];
      key.value = 'fixture-only-not-a-credential';
      let calls = [],
        releaseTest,
        saveFails = false,
        testFails = false;
      a.api = async function (path, method, body) {
        if (path === a.path('/settings') && method === 'PUT') {
          calls.push('save');
          submitted = body;
          if (saveFails) throw new Error('synthetic_save_failure');
          return {
            ...settings,
            roles: body.roles,
            connections: settings.connections.map((c) => ({
              ...c,
              has_key: true,
              key_storage: 'system'
            }))
          };
        }
        if (path === a.path('/settings/test/main') && method === 'POST') {
          calls.push('test');
          if (testFails) throw new Error('synthetic_auth_failure');
          await new Promise((resolve) => {
            releaseTest = resolve;
          });
          return { ok: true, seconds: 0.1, usage: { total_tokens: 3 } };
        }
        return originalAPI.call(this, path, method, body);
      };
      mainButton.click();
      await settled(() => !!releaseTest);
      check(
        'test_saves_current_key_first',
        JSON.stringify(calls) === '["save","test"]' &&
          submitted.connections[0].api_key === 'fixture-only-not-a-credential'
      );
      check(
        'test_uses_current_model',
        submitted.roles.main.model === 'synthetic-model'
      );
      check(
        'test_pending_visible_locally',
        mainResult.textContent.includes('正在测试') &&
          mainButton.disabled &&
          saveButton.disabled &&
          key.disabled
      );
      mainButton.click();
      saveButton.click();
      await delay(50);
      check('double_click_does_not_duplicate_requests', calls.length === 2);
      releaseTest();
      await settled(() => !mainButton.disabled);
      check(
        'test_success_visible_locally',
        mainResult.textContent.includes('测试成功') &&
          mainResult.textContent.includes('3')
      );
      check(
        'saved_key_not_echoed',
        key.value === '' &&
          key.closest('label').textContent.includes('已保存') &&
          !root.textContent.includes('fixture-only-not-a-credential')
      );
      check(
        'test_updates_chat_settings',
        a.settings.connections.every((c) => c.has_key) &&
          a.settings.roles.main.model === 'synthetic-model'
      );
      key.value = 'another-fixture-not-a-credential';
      saveFails = true;
      calls = [];
      mainButton.click();
      await settled(() => calls.length && !mainButton.disabled);
      check(
        'save_failure_blocks_test',
        JSON.stringify(calls) === '["save"]' &&
          mainResult.textContent.includes('未发送测试请求')
      );
      check(
        'save_failure_preserves_input',
        key.value === 'another-fixture-not-a-credential' && !key.disabled
      );
      saveFails = false;
      testFails = true;
      calls = [];
      mainButton.click();
      await settled(() => calls.length === 2 && !mainButton.disabled);
      check(
        'test_error_visible_locally_after_save',
        mainResult.textContent.includes('配置已保存') &&
          mainResult.textContent.includes('synthetic_auth_failure')
      );
      check(
        'failed_test_does_not_undo_saved_key',
        key.value === '' && a.settings.connections.every((c) => c.has_key)
      );
      clear.checked = true;
      saveButton.click();
      await settled(() => !clear.checked && !saveButton.disabled);
      check('clear_key_action_not_replayed', !clear.checked);
      saveButton.click();
      await settled(
        () =>
          !saveButton.disabled && submitted.connections[0].clear_key === false
      );
      check(
        'blank_input_preserves_saved_key',
        submitted.connections[0].api_key === '' &&
          submitted.connections[0].clear_key === false
      );
    } finally {
      a.api = originalAPI;
      a.settings = settings;
    }
    await delay(250);
    root.style.width = '';
    root.querySelector('.zra-advanced').open = false;
    await IOUtils.writeUTF8(
      dir + '\\layout-after.json',
      JSON.stringify(report.layout, null, 2)
    );
    pref.close();
  };
  try {
    for (let i = 0; i < 60 && !Zotero.ZRA; i++) await delay(500);
    const a = Zotero.ZRA,
      w = Zotero.getMainWindow(),
      d = w.document;
    check('release_plugin_initialized', a && a.pane);
    a.show(w);
    await delay(300);
    if (env.get('ZRA_LAYOUT_PROBE') === '1') {
      report.viewport = {
        width: w.innerWidth,
        height: w.innerHeight,
        dpr: w.devicePixelRatio
      };
      report.chat = [
        '#browser',
        '#appcontent',
        '#zra-sidebar',
        '#zra-sidebar > div',
        '.zra',
        '.zra-header',
        '.zra-history',
        '.zra-feed',
        '.zra-feed p',
        '.zra-compose',
        '.zra-compose textarea',
        '.zra-controls',
        '.zra-controls select',
        '.zra-controls button',
        '.zra-status'
      ].map((q) => ({ selector: q, ...geometry(d.querySelector(q)) }));
      await a.openSettings();
      await delay(800);
      const pref = Services.wm.getMostRecentWindow('zotero:pref');
      report.settings = [
        '#zra-settings',
        '#zra-settings fieldset',
        '#zra-settings fieldset input',
        '#zra-settings fieldset select',
        '#zra-settings fieldset button'
      ].map((q) => ({
        selector: q,
        ...geometry(pref?.document.querySelector(q))
      }));
      await IOUtils.writeUTF8(
        dir + '\\layout-before.json',
        JSON.stringify(report, null, 2)
      );
      return;
    }
    check(
      'native_sidebar_no_selection',
      !d.getElementById('zra-sidebar').hidden &&
        !!d.querySelector('.zra-compose textarea')
    );
    await a.connect(false);
    check('real_loopback_handshake', a.settings && a.conversation);
    if (env.get('ZRA_LAYOUT_ONLY') === '1') {
      await layoutChecks(a, w, d);
      await save();
      return;
    }
    const cid = a.conversation;
    const col = new Zotero.Collection();
    col.name = 'ZRA isolated synthetic test';
    await col.saveTx();
    const item = new Zotero.Item('journalArticle');
    item.setField('title', 'Synthetic Rhetoric Study');
    item.setField('date', '2026');
    item.setField(
      'abstractNote',
      'A synthetic integration fixture, not research evidence.'
    );
    item.setCreators([
      { firstName: 'Test', lastName: 'Author', creatorType: 'author' }
    ]);
    item.setCollections([col.id]);
    await item.saveTx();
    const attachment = await Zotero.Attachments.linkFromFile({
      file: dir + '\\synthetic.pdf',
      parentItemID: item.id
    });
    const auth = {
      cloud_consent: true,
      rules: [
        {
          library_id: item.libraryID,
          collection_key: col.key,
          include_children: false
        }
      ]
    };
    await a.api(a.path('/authorization'), 'PUT', auth);
    await a.sync();
    const rows = (await a.api(a.path('/sources'))).sources.filter(
      (r) => r.active
    );
    check(
      'native_api_attachment_sync',
      rows.length === 1 &&
        rows[0].attachment_key === attachment.key &&
        rows[0].title === 'Synthetic Rhetoric Study',
      { count: rows.length, status: rows[0]?.status }
    );
    item.setField('title', 'Synthetic Revised Metadata');
    await item.saveTx();
    await a.sync();
    check(
      'metadata_update_stable_mapping',
      (await a.api(a.path('/sources'))).sources.find((r) => r.active)
        .source_id === rows[0].source_id
    );
    await w.ZoteroPane.selectItem(item.id);
    a.setPref('scope', 'selected');
    const selected = await a.selection();
    check('selected_item_scope', selected.source_ids.length === 1);
    check('item_change_keeps_conversation', a.conversation === cid);
    const reader = await Zotero.Reader.open(attachment.id, { pageIndex: 1 });
    await delay(1500);
    check(
      'reader_sidebar_and_page_open',
      !!reader &&
        !!d.getElementById('zra-sidebar') &&
        !d.getElementById('zra-sidebar').hidden
    );
    check(
      'pdf_scope_uses_current_attachment',
      (await a.selection()).source_ids[0] === rows[0].source_id
    );
    let pdfButton;
    a.readerHandler({
      reader,
      doc: d,
      params: {
        annotation: {
          text: 'Synthetic PDF selection',
          position: { pageIndex: 1, rects: [[20, 20, 100, 40]] }
        }
      },
      append: (b) => {
        pdfButton = b;
      }
    });
    pdfButton.click();
    await delay(100);
    check(
      'reader_quote_preserves_source',
      a.quote?.source_type === 'pdf' &&
        a.quote.page_index === 1 &&
        a.quote.attachment_key === attachment.key
    );
    const oldsend = a.send;
    let sends = 0;
    a.send = async () => {
      sends++;
    };
    a.quote = null;
    a.render();
    let input = d.querySelector('.zra-compose textarea');
    input.value = 'test';
    input.dispatchEvent(
      new w.KeyboardEvent('keydown', {
        key: 'Enter',
        bubbles: true,
        isComposing: true
      })
    );
    input.dispatchEvent(
      new w.KeyboardEvent('keydown', {
        key: 'Enter',
        bubbles: true,
        shiftKey: true
      })
    );
    check('ime_and_shift_enter_do_not_send', sends === 0);
    input.dispatchEvent(
      new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
    );
    await delay(50);
    check('enter_sends_once', sends === 1);
    a.send = oldsend;
    a.messages = [
      {
        id: 100,
        role: 'assistant',
        text: 'Synthetic explanation for quote test.',
        model: 'fixture',
        status: 'completed'
      }
    ];
    a.render();
    d.activeElement?.blur();
    const article = d.querySelector('.zra-message.assistant'),
      content = article.querySelector('div'),
      range = d.createRange();
    range.selectNodeContents(content);
    w.getSelection().removeAllRanges();
    w.getSelection().addRange(range);
    article.querySelector('button').click();
    await delay(100);
    check(
      'assistant_quote_preserves_message',
      a.quote?.source_message_id === 100 && a.quote.source_type === 'assistant',
      { quote: a.quote, notice: a.notice }
    );
    a.quote = null;
    await a.load(cid);
    const pop = w.openDialog(
      'chrome://zra/content/chat-window.xhtml',
      'zra-test-expanded',
      'chrome,dialog=no,resizable',
      a
    );
    await delay(500);
    check(
      'expanded_view_shares_controller',
      a.views.has(pop) && a.conversation === cid
    );
    pop.close();
    await a.openSettings();
    await delay(800);
    const pref = Services.wm.getMostRecentWindow('zotero:pref');
    const root = pref?.document.getElementById('zra-settings');
    check(
      'official_settings_pane_loaded',
      root && root.textContent.includes('API Base URL')
    );
    check(
      'native_readable_font',
      w.getComputedStyle(d.querySelector('.zra-compose textarea')).fontSize ===
        '17px'
    );
    await layoutChecks(a, w, d);
    report.namespace = a.namespace;
    report.conversation_id = cid;
    report.attachment = {
      library_id: item.libraryID,
      item_key: item.key,
      attachment_key: attachment.key
    };
  } catch (e) {
    report.errors.push({ name: e.name, message: e.message, stack: e.stack });
  }
  await save();
}
function shutdown() {}
function install() {}
function uninstall() {}
