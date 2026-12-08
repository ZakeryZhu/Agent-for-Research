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
    report = { phase: 'context', checks: [] };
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
  const fixture = (path, body) =>
    win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path, {
      method: 'POST',
      body: JSON.stringify(body)
    });
  try {
    await wait(() => Zotero.ZRA);
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const view = a.views.get(win),
      choice = a.selectedModelChoice(),
      connection = a.settings.connections.find(
        (c) => c.id === choice.connection
      ),
      en = a.uiLocale() === 'en-US';
    choice.context_window = 128000;
    a.render();
    const tip = () => view.contextTooltip.textContent;
    check(
      'No invented percentage before first request',
      view.contextMeter.dataset.state === 'unknown' && !tip().includes('%')
    );
    check(
      'Unknown occupancy has a broken ring, not a full remaining circle',
      win
        .getComputedStyle(view.contextMeter.querySelector('.zra-context-track'))
        .strokeDasharray.includes('5')
    );
    await a.send('Synthetic context request', false);
    const tid = a.active;
    const metric = {
      task_id: tid,
      event_id: 100,
      model: {
        id: 'legacy-connection',
        model: choice.model,
        model_choice: 'legacy-choice',
        provider: connection.provider,
        base_url: connection.base_url,
        tokenizer_encoding: choice.tokenizer_encoding,
        api_protocol: 'chat_completions'
      },
      window_tokens: 128000,
      input_tokens: 64000,
      output_tokens: null,
      basis: 'estimate'
    };
    await fixture('context-usage', { tid, value: metric });
    await wait(() => tip().includes('50%'));
    check(
      'Live estimate arrives over SSE',
      view.contextMeter.dataset.state === 'ready'
    );
    check(
      'Estimate is identified without a long tooltip',
      tip().includes('≈') && view.contextTooltip.children.length === 3
    );
    await fixture('context-usage', {
      tid,
      value: {
        ...metric,
        event_id: 101,
        input_tokens: 60000,
        output_tokens: 4000,
        basis: 'provider'
      }
    });
    await wait(() => !tip().includes('≈'));
    check(
      'Provider usage includes input and output once',
      tip().includes('50%') && tip().includes('64k / 128k')
    );
    a.adoptContextUsage(a.conversation, {
      ...metric,
      event_id: 99,
      input_tokens: 127000
    });
    check(
      'Older response cannot overwrite current occupancy',
      tip().includes('50%')
    );
    await fixture('context-usage', {
      tid,
      value: {
        ...metric,
        event_id: 102,
        input_tokens: 120000,
        output_tokens: 1000,
        basis: 'provider'
      }
    });
    await wait(() => view.contextMeter.dataset.state === 'low');
    check(
      'Low remaining context reports both percentages',
      tip().includes('95%') && tip().includes('5%')
    );
    await fixture('context-usage', {
      tid,
      value: {
        ...metric,
        event_id: 103,
        input_tokens: 32000,
        output_tokens: 0,
        basis: 'estimate'
      }
    });
    await wait(() => tip().includes('75%'));
    check('Follow-up after compression replaces previous size', true);
    await a.stopCurrent();
    await wait(() => !a.active);
    a.contextUsage.clear();
    await a.load('history-1');
    check(
      'Reload restores occupancy despite changed local model IDs',
      tip().includes('75%')
    );
    await a.load('history-2');
    check(
      'Other conversations do not inherit occupancy',
      view.contextMeter.dataset.state === 'unknown'
    );
    await a.load('history-1');
    const alternate = {
      ...choice,
      id: 'different-model',
      model: 'different-model',
      context_window: 64000
    };
    a.settings.chat_models.push(alternate);
    a.setChatModel(alternate.id);
    check(
      'Switching model never reuses a stale percentage',
      view.contextMeter.dataset.state === 'unknown' && tip().includes('64k')
    );
    a.setChatModel(choice.id);
    check(
      'Switching back restores the matching measurement',
      tip().includes('75%')
    );
    const base = connection.base_url;
    connection.base_url = 'https://different.invalid/v1';
    a.render();
    check(
      'Changing provider endpoint invalidates old measurement',
      view.contextMeter.dataset.state === 'unknown'
    );
    connection.base_url = base;
    a.render();
    await sleep(150);
    const translated = a.views.get(win);
    check(
      'Localized three-line tooltip',
      tip().includes(en ? '75% remaining' : '75% 剩余') &&
        tip().includes(en ? 'tokens used' : '个 token 已使用')
    );
    const strip = translated.indexStrip.getBoundingClientRect(),
      meter = translated.contextMeter.getBoundingClientRect(),
      composer = translated.composer.getBoundingClientRect();
    check(
      'Below composer and within sidebar bounds',
      meter.top >= composer.bottom &&
        meter.left >= strip.left &&
        meter.right <= strip.right + 1
    );
    check(
      'Ring arc represents used context, not remaining',
      translated.contextMeter.textContent === '' &&
        meter.width <= 22 &&
        meter.height <= 22 &&
        translated.contextRing.getAttribute('stroke-dasharray') === '25 100'
    );
    check('No competing native tooltip', !translated.contextMeter.title);
    check(
      'Popover is hidden at rest',
      win.getComputedStyle(translated.contextTooltip).visibility === 'hidden'
    );
    choice.context_window = 1000000;
    a.adoptContextUsage(a.conversation, {
      ...metric,
      event_id: 104,
      input_tokens: 30000,
      output_tokens: 0,
      basis: 'provider',
      window_tokens: 1000000
    });
    check(
      'Reference design shows 3 percent used and short token counts',
      tip().includes('3%') &&
        tip().includes('97%') &&
        tip().includes('30k / 1M') &&
        translated.contextRing.getAttribute('stroke-dasharray') === '3 100'
    );
    win.focus();
    translated.contextMeter.focus();
    await wait(
      () =>
        win.document.activeElement === translated.contextMeter &&
        win.getComputedStyle(translated.contextTooltip).visibility === 'visible'
    );
    check(
      'Keyboard focus opens custom rounded popover',
      win.getComputedStyle(translated.contextTooltip).visibility ===
        'visible' &&
        parseFloat(
          win.getComputedStyle(translated.contextTooltip).borderRadius
        ) >= 12
    );
    translated.contextMeter.dispatchEvent(
      new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    );
    check(
      'Escape dismisses the popover',
      win.getComputedStyle(translated.contextTooltip).visibility === 'hidden'
    );
    translated.contextMeter.blur();
    translated.contextMeter.focus();
    await sleep(80);
    report.sidebar = { width: strip.width, meterWidth: meter.width };
    const box = translated.box.getBoundingClientRect(),
      canvas = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    canvas.width = Math.ceil(box.width);
    canvas.height = Math.ceil(box.height);
    canvas
      .getContext('2d')
      .drawWindow(win, box.x, box.y, canvas.width, canvas.height, 'white');
    await IOUtils.write(
      PathUtils.join(dir, 'context-circle.png'),
      Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
    a.resizePanel(win, 320);
    await sleep(100);
    const small = translated.box.getBoundingClientRect(),
      bubble = translated.contextTooltip.getBoundingClientRect();
    check(
      'Popover fits a narrow sidebar',
      bubble.left >= small.left &&
        bubble.right <= small.right &&
        bubble.top >= small.top
    );
    // Actual PDF reader DOM must no longer receive the redundant branded button.
    const parent = new Zotero.Item('journalArticle');
    parent.setField('title', 'Toolbar fixture');
    await parent.saveTx();
    const attachment = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'source.pdf'),
      parentItemID: parent.id
    });
    const reader = await Zotero.Reader.open(attachment.id);
    await reader._initPromise;
    const doc = reader._iframeWindow.document;
    check(
      'PDF toolbar has no duplicate Agent entry',
      !Array.from(doc.querySelectorAll('button')).some(
        (n) => n.textContent.trim() === 'Agent for Research'
      )
    );
    const legacy = doc.createElement('button');
    legacy.dataset.zraReaderEntry = '';
    legacy.textContent = 'Agent for Research';
    doc.body.append(legacy);
    const unrelated = doc.createElement('button');
    unrelated.textContent = 'Other plugin';
    doc.body.append(unrelated);
    a.repairReaderEntries();
    check(
      'Upgrade removes only owned legacy reader controls',
      !legacy.isConnected && unrelated.isConnected
    );
    unrelated.remove();
    check(
      'Main toolbar entry remains usable',
      !!win.document.getElementById('zra-entry')
    );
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
