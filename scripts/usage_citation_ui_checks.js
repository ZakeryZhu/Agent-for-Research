/* exported startup, shutdown, install, uninstall */
/* Usage and citation hover in a fresh, synthetic Zotero profile only. */
function startup() {
  void runChecks().catch((error) => {
    Zotero.logError(error);
  });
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
    (dir + '/library').replaceAll('\\', '/')
  )
    return;
  const win = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms));
  const report = { checks: [], geometry: [], phase: 'init' };
  async function wait(fn, label) {
    report.phase = label;
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'progress.json'),
      JSON.stringify(report)
    );
    for (let i = 0; i < 250; i++) {
      if (fn()) return;
      await sleep(60);
    }
    throw Error('Timeout ' + label);
  }
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    if (!ok) throw Error(name);
  }
  const frame = () =>
    new Promise((resolve) => {
      // Hidden native test windows may stop delivering animation frames.
      const timer = win.setTimeout(resolve, 100);
      win.requestAnimationFrame(() =>
        win.requestAnimationFrame(() => {
          win.clearTimeout(timer);
          resolve();
        })
      );
    });
  async function click(node) {
    node.scrollIntoView({ block: 'nearest' });
    await frame();
    const b = node.getBoundingClientRect();
    if (!b.width || !b.height) throw Error('Hidden pointer target');
    win.windowUtils.sendMouseEvent(
      'mousedown',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      1,
      0
    );
    win.windowUtils.sendMouseEvent(
      'mouseup',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      1,
      0
    );
    await frame();
  }
  async function key(node, value) {
    node.focus();
    await frame();
    const tip = Components.classes[
      '@mozilla.org/text-input-processor;1'
    ].createInstance(Components.interfaces.nsITextInputProcessor);
    if (!tip.beginInputTransactionForTests(win))
      throw Error('Native keyboard unavailable');
    tip.commitCompositionWith(value);
    await frame();
  }

  async function snapshot(v, name) {
    const owner = v.win,
      b = v.box.getBoundingClientRect(),
      c = owner.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    c.width = Math.ceil(b.width);
    c.height = Math.ceil(b.height);
    c.getContext('2d').drawWindow(owner, b.x, b.y, c.width, c.height, 'white');
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
  async function move(node) {
    const b = node.getBoundingClientRect();
    win.windowUtils.sendMouseEvent(
      'mousemove',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      0,
      0
    );
    await sleep(180);
  }
  try {
    win.document.title = 'ZRA isolated usage and citation hover';
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    const v = a.views.get(win),
      en = a.uiLocale() === 'en-US';
    win.focus();
    a.resizePanel(win, 570, true);
    check(
      'No metrics before the first usage receipt',
      v.tokenWrap.hidden && v.contextWrap.hidden
    );
    check(
      'Usage indicator sits immediately left of context',
      v.tokenWrap.nextElementSibling === v.contextWrap
    );
    await a.send('Synthetic spending update', false);
    const tid = a.active;
    const value = {
      revision: [1, 100],
      total_tokens: 14308048,
      input_tokens: 14179295,
      output_tokens: 128753,
      cached_tokens: 13799936,
      uncached_tokens: 379359,
      cache_hit_rate: 13799936 / 14179295
    };
    await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/token-usage', {
      method: 'POST',
      body: JSON.stringify({ tid, value })
    });
    await wait(() => v.tokenSummary.textContent.includes('14.3M'), 'usage SSE');
    check(
      'Usage appears after the first reported consumption',
      !v.tokenWrap.hidden
    );
    check(
      'Cache usage shares the index color without a pill',
      win.getComputedStyle(v.tokenMeter).color ===
        win.getComputedStyle(v.indexButton).color &&
        win.getComputedStyle(v.tokenMeter).backgroundColor ===
          'rgba(0, 0, 0, 0)' &&
        win.getComputedStyle(v.tokenMeter).boxShadow === 'none' &&
        win.getComputedStyle(v.tokenMeter).borderTopWidth === '0px'
    );
    check(
      'Actual counts, not context occupancy',
      v.tokenTooltip.textContent.includes('14,308,048') &&
        v.tokenTooltip.textContent.includes('379,359') &&
        v.tokenSummary.textContent.includes('97%')
    );
    a.adoptTokenUsage(a.conversation, {
      ...value,
      revision: [1, 99],
      total_tokens: 0
    });
    check(
      'Stale event cannot replace newer usage',
      v.tokenSummary.textContent.includes('14.3M')
    );
    await a.stopCurrent();
    await wait(() => !a.active, 'stop fixture');
    a.tokenUsage.clear();
    await a.load('history-1');
    check(
      'Usage survives reload',
      v.tokenSummary.textContent.includes('14.3M')
    );
    await move(v.tokenMeter);
    await wait(
      () => win.getComputedStyle(v.tokenTooltip).visibility === 'visible',
      'usage hover'
    );
    check(
      'Hover shows details while keeping the meter transparent',
      win.getComputedStyle(v.tokenMeter).backgroundColor ===
        'rgba(0, 0, 0, 0)' && v.tokenTooltip.textContent.includes('14,308,048')
    );
    await snapshot(v, 'usage-hover.png');
    await move(v.input);
    await wait(
      () => win.getComputedStyle(v.tokenTooltip).visibility === 'hidden',
      'usage hover cleared'
    );
    const meter = (node) => node.getBoundingClientRect();
    for (const width of [340, 570]) {
      a.resizePanel(win, width, true);
      await frame();
      win.focus();
      v.tokenMeter.focus();
      await frame();
      const tip = meter(v.tokenTooltip),
        box = meter(v.box);
      check(
        'Usage tooltip fits width ' + width,
        tip.left >= box.left - 1 && tip.right <= box.right + 1
      );
      check(
        'Tooltip appears on focus',
        win.getComputedStyle(v.tokenTooltip).visibility === 'visible'
      );
    }
    check(
      'Usage labels match the selected language',
      v.tokenTooltip.textContent.includes(
        en ? 'Uncached input' : '未缓存输入'
      ) &&
        v.tokenTooltip.textContent.includes(en ? 'Cache read' : '缓存读取') &&
        v.tokenTooltip.textContent.includes(en ? 'Output' : '输出')
    );
    check('No database icon beside usage', !v.tokenMeter.querySelector('svg'));
    await snapshot(v, 'token-usage.png');
    a.adoptTokenUsage(a.conversation, {
      revision: [1, 101],
      total_tokens: null,
      cached_tokens: null,
      cache_hit_rate: null
    });
    check('Missing client usage is hidden', v.tokenWrap.hidden);
    a.adoptTokenUsage(a.conversation, {
      ...value,
      revision: [1, 102],
      cache_hit_rate: null,
      cached_tokens: null,
      uncached_tokens: null
    });
    check(
      'Known tokens remain visible without unsupported cache fields',
      !v.tokenWrap.hidden &&
        v.tokenSummary.textContent === '14.3M tok' &&
        !v.tokenTooltip.textContent.includes(en ? 'Cache hit' : '缓存命中') &&
        !v.tokenTooltip.textContent.includes('Unknown')
    );
    a.adoptTokenUsage(a.conversation, {
      ...value,
      revision: [1, 103],
      complete: false,
      cache_complete: false
    });
    check(
      'Partial history does not hide known usage or cache',
      !v.tokenWrap.hidden &&
        v.tokenSummary.textContent.includes('97%') &&
        v.tokenSummary.textContent.includes(en ? 'Recorded' : '已记录')
    );
    check(
      'Partial receipts are explained in both languages',
      v.tokenTooltip.textContent.includes(en ? 'Some calls' : '部分调用') &&
        v.tokenTooltip.textContent.includes(en ? 'cache details' : '缓存明细')
    );
    a.messages.push({
      id: 89001,
      role: 'assistant',
      task_id: 'hover-fixture',
      status: 'completed',
      text: 'Citation hover fixture',
      html: '<p>测试文献论证 <a href="#zra-cite-1">〔1〕</a>。另一篇文献 <a href="#zra-cite-2">〔2〕</a>。Historical source <a href="#zra-cite-3">〔3〕</a>.</p>',
      timestamp: '2026-12-09T00:00:00Z'
    });
    a.render();
    await frame();
    const row = v.items.get('89001'),
      links = row.body.querySelectorAll('[data-citation-number]');
    check(
      'No source/process button in message footer',
      !row.meta.textContent.includes('来源') &&
        !row.meta.textContent.includes('过程')
    );
    check(
      'Inline citations remain keyboard accessible',
      links.length === 3 && links[0].localName === 'a'
    );
    const refs = [
      {
        citation_number: 1,
        name: '叙事时间研究（完整文献名）.pdf',
        short: '短名',
        pages: [2, 3],
        printed_pages: ['iv', 'v'],
        excerpt: '两个段落通过反复出现的\r\n桥连接起来。',
        chunk_id: 'doc_0123456789abcdef_chunk_0001',
        zotero: { page_index: 1, attachment_key: 'SYNTHETIC' }
      },
      {
        citation_number: 1,
        name: '叙事时间研究（完整文献名）.pdf',
        pages: [4],
        excerpt: '同一处引用的\r\n第二个原文片段\n\n可读的后续正文。',
        excerpt_parts: [
          { text: '同一处引用的\r\n第二个原文片段', gap_before: false },
          { text: '可读的后续正文。', gap_before: true }
        ],
        chunk_id: 'doc_0123456789abcdef_chunk_0002'
      },
      {
        citation_number: 2,
        name: '另一篇文献.pdf',
        pages: [7],
        excerpt: '另一个引用的独立内容。',
        chunk_id: 'doc_fedcba9876543210_chunk_0001'
      },
      {
        citation_number: 3,
        name: 'Historical online publication',
        pages: [],
        excerpt_kind: 'abstract',
        excerpt:
          'An original paragraph about rhetoric. '.repeat(28) +
          '\n\nA second original paragraph.',
        url: 'https://example.invalid/paper'
      }
    ];
    let delayed = false;
    const realDetail = a.taskDetail.bind(a);
    a.taskDetail = async (cid, task) => {
      if (task !== 'hover-fixture') return realDetail(cid, task);
      if (delayed) await sleep(180);
      return { references: refs };
    };
    links[0].scrollIntoView({ block: 'center' });
    await frame();
    await sleep(300);
    v.tokenMeter.blur();
    const before = v.feed.scrollTop;
    await move(links[0]);
    await wait(
      () => v.citationPopover.querySelectorAll('.zra-source').length === 2,
      'hover sources'
    );
    check(
      'Hover preserves title, physical pages, excerpt and chunk',
      v.citationPopover.textContent.includes(refs[0].name) &&
        v.citationPopover.textContent.includes(en ? '2, 3' : '2、3') &&
        v.citationPopover.textContent.includes(
          refs[0].excerpt.replace('\r\n', '')
        ) &&
        v.citationPopover.textContent.includes(refs[0].chunk_id)
    );
    check(
      'Physical pages and printed labels are separate',
      v.citationPopover
        .querySelector('.zra-source-pages')
        .textContent.includes(en ? 'Printed page' : '文本页码') &&
        v.citationPopover
          .querySelector('.zra-source-pages')
          .textContent.includes(en ? 'iv, v' : 'iv、v')
    );
    check(
      'Missing printed page is explicit without inventing a number',
      v.citationPopover
        .querySelectorAll('.zra-source-pages')[1]
        .textContent.includes(
          en ? 'Printed page number not detected' : '未识别到文本页码'
        )
    );
    check(
      'PDF hard wraps are reflowed',
      !v.citationPopover
        .querySelector('.zra-source-excerpt')
        .textContent.includes('\n')
    );
    const partialExcerpt = v.citationPopover.querySelectorAll(
      '.zra-source-excerpt'
    )[1];
    check(
      'Undecodable boundaries stay inline and visible',
      partialExcerpt.textContent ===
        '同一处引用的第二个原文片段[…]可读的后续正文。' &&
        partialExcerpt.querySelectorAll('.zra-source-gap').length === 1
    );
    check(
      'Gap explanation follows the selected language',
      v.citationPopover
        .querySelector('.zra-source-notice')
        .textContent.includes(
          en ? 'unreadable source characters' : '未能识别的原文字符'
        )
    );
    check(
      'Only the corresponding citation appears',
      !v.citationPopover.textContent.includes('另一篇文献')
    );
    check('Hover does not jump the conversation', v.feed.scrollTop === before);
    await move(v.citationPopover.querySelector('.zra-source'));
    await sleep(300);
    check('Pointer can enter the source card', !v.citationPopover.hidden);
    let opened = null;
    const realOpen = a.openSource;
    a.openSource = async (value) => {
      opened = value;
    };
    await click(v.citationPopover.querySelector('.zra-source-link'));
    check(
      'Original PDF locator is retained',
      opened?.attachment_key === 'SYNTHETIC' && opened.page_index === 1
    );
    a.openSource = realOpen;
    for (const width of [340, 570]) {
      a.resizePanel(win, width, true);
      await frame();
      links[0].scrollIntoView({ block: 'center' });
      await frame();
      await v.showCitation(row, links[0], true);
      await frame();
      const pop = meter(v.citationPopover),
        box = meter(v.box);
      check(
        'Citation card fits panel ' + width,
        pop.left >= box.left - 1 &&
          pop.right <= box.right + 1 &&
          pop.top >= box.top - 1 &&
          pop.bottom <= box.bottom + 1
      );
      check(
        'No horizontal overflow ' + width,
        v.citationPopover.scrollWidth <= v.citationPopover.clientWidth + 1
      );
    }
    await snapshot(v, 'citation-hover.png');
    for (const width of [340, 570]) {
      a.resizePanel(win, width, true);
      await frame();
      links[2].scrollIntoView({ block: 'center' });
      await frame();
      await v.showCitation(row, links[2], true);
      await frame();
      check(
        'Historical citation displays its saved abstract ' + width,
        v.citationPopover.querySelector('.zra-source-excerpt').textContent ===
          refs[3].excerpt &&
          !v.citationPopover.textContent.includes('沿用历史来源') &&
          v.citationPopover.textContent.includes(
            en ? 'Abstract excerpt' : '摘要片段'
          )
      );
      check(
        'Historical excerpt retains a clickable source ' + width,
        !!v.citationPopover.querySelector('.zra-source-link') &&
          !v.citationPopover.querySelector('.zra-source-chunk')
      );
      check(
        'Long online excerpt fits the citation popup ' + width,
        v.citationPopover.scrollWidth <= v.citationPopover.clientWidth + 1 &&
          meter(v.citationPopover).bottom <= meter(v.box).bottom + 1
      );
    }
    await snapshot(v, 'online-citation-hover.png');
    delayed = true;
    const first = v.showCitation(row, links[0]),
      second = v.showCitation(row, links[1]);
    await Promise.all([first, second]);
    check(
      'Rapid hover cannot show the wrong source',
      v.citationPopover.textContent.includes('另一篇文献') &&
        !v.citationPopover.textContent.includes(refs[0].name)
    );
    v.closeCitation();
    const pending = v.showCitation(row, links[0]);
    v.closeCitation();
    await pending;
    check(
      'Late response cannot reopen dismissed card',
      v.citationPopover.hidden
    );
    delayed = false;
    a.taskDetail = async () => {
      throw Error('synthetic disconnect');
    };
    await v.showCitation(row, links[0]);
    check(
      'Load failure offers retry',
      !!v.citationPopover.querySelector('.zra-citation-content button')
    );
    a.taskDetail = async () => ({ references: refs });
    await click(
      v.citationPopover.querySelector('.zra-citation-content button')
    );
    await wait(() => v.citationPopover.querySelector('.zra-source'), 'retry');
    check(
      'Retry recovers the same source',
      v.citationPopover.textContent.includes(refs[0].chunk_id)
    );
    v.closeCitation();
    a.taskDetail = realDetail;
    await key(v.input, 'a');
    const style = win.getComputedStyle(v.send),
      button = meter(v.send);
    check(
      'Black and white circular send button',
      style.borderRadius === '50%' &&
        style.backgroundColor === 'rgb(51, 51, 51)' &&
        style.color === 'rgb(255, 255, 255)' &&
        Math.abs(button.width - button.height) < 1
    );
    a.draft = '';
    a.render();
    const nonNeutral = [];
    for (const node of [v.box, ...v.box.querySelectorAll('*')]) {
      if (!node.getBoundingClientRect().width) continue;
      const css = win.getComputedStyle(node);
      for (const key of ['color', 'backgroundColor', 'borderTopColor']) {
        const parts = css[key].match(/^rgba?\((\d+), (\d+), (\d+)/);
        if (parts && (parts[1] !== parts[2] || parts[2] !== parts[3]))
          nonNeutral.push({
            cls: node.className?.baseVal || node.className,
            key,
            value: css[key]
          });
      }
    }
    report.palette = nonNeutral;
    check('Visible UI uses neutral black, white and gray', !nonNeutral.length);
    await a.newConversation();
    check(
      'New empty conversation hides all previous metrics',
      !a.messages.length && v.tokenWrap.hidden && v.contextWrap.hidden
    );
    const emptyChat = a.conversation;
    a.expandFrom(win);
    await wait(
      () => a.expanded && a.views.get(a.expanded),
      'usage expanded window'
    );
    const expanded = a.views.get(a.expanded),
      sampled = [];
    check(
      'Empty chat hides metrics in both windows',
      expanded.tokenWrap.hidden && v.tokenWrap.hidden
    );
    for (const [total, hits] of [
      [27825, 0.587],
      [1564, 0],
      [8904, 0.92]
    ]) {
      await a.newConversation();
      check(
        'Another new chat hides metrics in both windows ' + total,
        expanded.tokenWrap.hidden && v.tokenWrap.hidden
      );
      await a.send('Synthetic multi-window usage ' + total, false);
      const task = a.active,
        chat = a.conversation;
      await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/token-usage', {
        method: 'POST',
        body: JSON.stringify({
          tid: task,
          value: {
            revision: [1, 100],
            total_tokens: total,
            input_tokens: total - 100,
            output_tokens: 100,
            cache_hit_rate: hits
          }
        })
      });
      await wait(
        () =>
          !expanded.tokenWrap.hidden &&
          !v.tokenWrap.hidden &&
          expanded.tokenSummary.textContent.includes(
            Math.round(hits * 100) + '%'
          ),
        'live usage in both windows ' + total
      );
      check(
        'Same live receipt in sidebar and expanded ' + total,
        expanded.tokenSummary.textContent === v.tokenSummary.textContent &&
          expanded.tokenTooltip.textContent.includes(
            total.toLocaleString('en-US')
          )
      );
      sampled.push({ chat, summary: v.tokenSummary.textContent });
      await a.stopCurrent();
      await wait(() => !a.active, 'finish multi-window fixture');
    }
    for (const { chat, summary } of sampled.reverse()) {
      a.tokenUsage.clear();
      await a.load(chat);
      check(
        'Reload restores each chat independently ' + chat,
        v.tokenSummary.textContent === summary &&
          expanded.tokenSummary.textContent === summary
      );
    }
    await snapshot(expanded, 'token-usage-expanded.png');
    await a.load(emptyChat);
    check(
      'Returning to an empty chat clears both windows',
      v.tokenWrap.hidden && expanded.tokenWrap.hidden
    );
    await a.load('history-1');
    check(
      'Original chat does not inherit another chat totals',
      v.tokenSummary.textContent.includes('14.3M') &&
        expanded.tokenSummary.textContent.includes('14.3M')
    );
    a.expandFrom(a.expanded);
    await wait(
      () => !a.expanded || a.expanded.closed,
      'close expanded usage window'
    );
    check(
      'Returning to sidebar preserves usage',
      !v.tokenWrap.hidden && v.tokenSummary.textContent.includes('14.3M')
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
    report.errors = Services.console
      .getMessageArray()
      .map((e) => e.message || '')
      .filter((s) => s.includes('chat-view.js'))
      .slice(-8);
    await snapshot(Zotero.ZRA.views.get(win), 'failure.png');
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
