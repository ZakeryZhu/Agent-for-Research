/* exported startup, shutdown, install, uninstall */
// Do not block Zotero from starting the application plugin when add-on order differs.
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
    sleep = (ms) => new Promise((r) => win.setTimeout(r, ms));
  const report = { checks: [], geometry: {}, phase: 'init' },
    main = 'history-1';
  async function wait(cond, label, limit = 18000) {
    for (let i = 0; i < limit / 80; i++) {
      const value = cond();
      if (value) return value;
      await sleep(80);
    }
    throw Error('Timeout: ' + label);
  }
  function check(name, yes, data) {
    report.checks.push({ name, ok: !!yes, data });
    if (!yes) throw Error('Failed: ' + name + ' ' + JSON.stringify(data || ''));
  }
  function cleanInput(view) {
    const w = view.win,
      input = view.input;
    input.focus();
    const b = input.getBoundingClientRect(),
      c = w.document.createElementNS('http://www.w3.org/1999/xhtml', 'canvas');
    c.width = Math.ceil(b.width);
    c.height = Math.ceil(b.height);
    const cx = c.getContext('2d');
    cx.drawWindow(
      w,
      b.x + w.scrollX,
      b.y + w.scrollY,
      c.width,
      c.height,
      'white'
    );
    const pix = cx.getImageData(0, 0, c.width, c.height).data;
    let longest = 0;
    for (let y = 0; y < c.height; y++) {
      let run = 0;
      for (let x = 0; x < c.width; x++) {
        const i = 4 * (y * c.width + x),
          blue = pix[i + 2];
        run =
          blue > 150 && blue - pix[i] > 55 && blue - pix[i + 1] > 35
            ? run + 1
            : 0;
        longest = Math.max(longest, run);
      }
    }
    const css = w.getComputedStyle(input);
    return (
      w.document.activeElement === input &&
      css.appearance === 'none' &&
      css.borderBottomWidth === '0px' &&
      css.boxShadow === 'none' &&
      longest < c.width * 0.2
    );
  }
  function selectText(w, element, n = 15) {
    const text = element.firstChild,
      range = w.document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, Math.min(n, text.textContent.length));
    const selection = w.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    return selection.toString();
  }
  async function snapshot(w, box, file) {
    await new Promise((resolve) =>
      w.requestAnimationFrame(() => w.requestAnimationFrame(resolve))
    );
    const b = box.getBoundingClientRect();
    if (b.width < 200 || b.height < 180)
      throw Error(
        'Invalid screenshot size ' + JSON.stringify([b.width, b.height])
      );
    const canvas = w.document.createElementNS(
      'http://www.w3.org/1999/xhtml',
      'canvas'
    );
    canvas.width = Math.round(b.width);
    canvas.height = Math.round(b.height);
    const ctx = canvas.getContext('2d');
    ctx.drawWindow(
      w,
      b.x + w.scrollX,
      b.y + w.scrollY,
      canvas.width,
      canvas.height,
      'white'
    );
    const bytes = Uint8Array.from(
      atob(canvas.toDataURL('image/png').split(',')[1]),
      (c) => c.charCodeAt(0)
    );
    await IOUtils.write(PathUtils.join(dir, file), bytes);
    return [canvas.width, canvas.height];
  }
  function geom(v) {
    const names = ['box', 'feed', 'input', 'send', 'header', 'composer'];
    const g = {};
    for (const n of names) {
      const el = v[n],
        b = el.getBoundingClientRect();
      g[n] = {
        w: b.width,
        h: b.height,
        x: b.x,
        y: b.y,
        scroll: el.scrollWidth,
        client: el.clientWidth
      };
    }
    return g;
  }
  function layout(v, label) {
    const g = geom(v);
    report.geometry[label] = g;
    check(
      label + ' · 页面无横向溢出',
      g.box.scroll <= g.box.client + 1 && g.feed.scroll <= g.feed.client + 1
    );
    check(
      label + ' · 输入与三个控件同容器',
      [v.input, v.scope.select, v.modelButton, v.send].every((n) =>
        v.composer.contains(n)
      )
    );
    const a = v.scope.wrap.getBoundingClientRect(),
      b = v.model.wrap.getBoundingClientRect(),
      c = v.send.getBoundingClientRect();
    const apart = (x, y) =>
      x.right <= y.left + 1 ||
      y.right <= x.left + 1 ||
      x.bottom <= y.top + 1 ||
      y.bottom <= x.top + 1;
    check(
      label + ' · 控件互不重叠',
      apart(a, b) &&
        apart(b, c) &&
        c.right <= v.box.getBoundingClientRect().right + 1
    );
    const capture = v.capture.getBoundingClientRect(),
      online = v.onlineSearch.getBoundingClientRect();
    check(
      label + ' · 文献截图联网在左侧同组',
      v.scope.wrap.parentElement === v.capture.parentElement &&
        v.capture.parentElement === v.onlineSearch.parentElement &&
        Math.abs(
          a.left - v.scope.wrap.parentElement.getBoundingClientRect().left
        ) < 2 &&
        capture.left - a.right <= 5
    );
    if (!v.onlineSearch.hidden)
      check(
        label + ' · 截图与联网相邻且不溢出',
        online.left - capture.right <= 5 &&
          online.right <= v.box.getBoundingClientRect().right + 1 &&
          Math.abs(online.top - capture.top) < 10
      );
    check(
      label + ' · 主区域具有独立滚动高度',
      g.feed.h > g.composer.h &&
        v.win.getComputedStyle(v.feed).overflowY === 'auto',
      g.feed.h
    );
    check(
      label + ' · 回答正文没有局部纵向滚动',
      [...v.flow.querySelectorAll('.zra-body')].every(
        (n) => v.win.getComputedStyle(n).overflowY === 'visible'
      )
    );
    check(
      label + ' · 正文字号',
      v.win.getComputedStyle(v.flow.querySelector('.assistant')).fontSize ===
        '17px'
    );
  }
  try {
    const a = await wait(() => Zotero.ZRA, '插件启动', 55000);
    const choiceID = (model, connection = 'ds') => {
      const choice = a
        .chatModelChoices()
        .find((c) => c.model === model && c.connection === connection);
      if (!choice)
        throw Error('Missing configured model ' + connection + '/' + model);
      return choice.id;
    };
    const choose = (model, connection = 'ds') =>
      a.setChatModel(choiceID(model, connection));
    const fix = async (path, body) => {
      const url = env.get('ZRA_UI_FIXTURE') + '/fixture/' + path;
      const r = await win.fetch(url, {
        method: body ? 'POST' : 'GET',
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined
      });
      return await r.json();
    };
    const number = async (kind) =>
      (await fix('state')).requests.filter(
        (r) =>
          r.method === 'POST' &&
          (kind === 'task'
            ? r.path.endsWith('/tasks')
            : r.path.endsWith('/stop'))
      ).length;
    win.resizeTo(1140, 860);
    await sleep(300);
    a.show(win);
    await a.connect(false);
    await a.load(main);
    const v = a.views.get(win);
    a.resizePanel(win, 360, true);
    v.resizeInput();
    report.phase = 'reasoning';
    v.modelButton.click();
    await wait(() => !v.modelMenu.hidden, '模型与推理菜单');
    check(
      'DeepSeek 只显示真实档位',
      [...v.effortChoices.children].map((b) => b.dataset.effort).join(',') ===
        'default,none,low,high,max'
    );
    v.effortChoices.querySelector('[data-effort="low"]').click();
    await wait(() => a.selectedReasoning() === 'low', '选择低强度');
    check('模型旁显示已选推理强度', v.effortButton.textContent === 'Low');
    const lowButton = v.effortChoices.querySelector('[data-effort="low"]');
    lowButton.focus();
    lowButton.dispatchEvent(
      new win.KeyboardEvent('keydown', {
        key: 'ArrowRight',
        bubbles: true,
        cancelable: true
      })
    );
    check(
      '左右方向键选择下一真实档位',
      a.selectedReasoning() === 'high' &&
        v.effortChoices
          .querySelector('[data-effort="high"]')
          .getAttribute('aria-checked') === 'true'
    );
    await snapshot(win, v.box, 'reasoning-menu.png');
    a.setReasoning('low');
    choose('deepseek-v4-pro');
    check('换模型不继承另一模型强度', a.selectedReasoning() === 'default');
    a.setReasoning('high');
    choose('deepseek-flash');
    check('切回模型恢复原强度', a.selectedReasoning() === 'low');
    const flashChoice = a.selectedModelChoice(),
      originalCap = flashChoice.reasoning_capabilities;
    flashChoice.reasoning_capabilities = {
      mode: 'effort',
      choices: ['default', 'none', 'low', 'medium', 'high', 'xhigh', 'max'],
      identity: { api_protocol: 'responses' }
    };
    a.render();
    check(
      '新模型能力驱动菜单而非写死三档',
      v.effortChoices.children.length === 7
    );
    check(
      '强度区保留选项和读屏标签，设置仅从顶部进入',
      !v.modelMenu.querySelector(
        '.zra-effort-heading,.zra-effort-note,.zra-model-settings'
      ) &&
        v.effortChoices.getAttribute('role') === 'radiogroup' &&
        !!v.effortChoices.getAttribute('aria-label') &&
        v.effortChoices.querySelectorAll('[aria-checked=true]').length === 1
    );
    await snapshot(win, v.box, 'reasoning-seven-levels.png');
    flashChoice.reasoning_capabilities = {
      mode: 'budget',
      choices: ['default', 'none', 'enabled'],
      budget_min: 128,
      budget_max: 32768
    };
    a.render();
    v.budgetInput.value = '512';
    v.effortBudget.querySelector('button').click();
    await wait(() => a.selectedReasoning() === 'budget:512', '预算模式');
    check(
      '预算模式显示范围且没有虚构强度',
      !v.effortBudget.hidden &&
        v.budgetInput.min === '128' &&
        v.effortChoices.children.length === 3
    );
    flashChoice.reasoning_capabilities = {
      mode: 'unknown',
      choices: ['default']
    };
    a.render();
    check(
      '未知能力回到默认不沿用失效设置',
      a.selectedReasoning() === 'default' &&
        v.effortChoices.children.length === 1 &&
        v.effortChoices.firstElementChild.dataset.effort === 'default'
    );
    flashChoice.reasoning_capabilities = { mode: 'none', choices: ['default'] };
    a.render();
    check('不支持推理的模型隐藏强度按钮', v.effortButton.hidden);
    flashChoice.reasoning_capabilities = originalCap;
    a.setReasoning('low');
    a.render();
    v.modelButton.dispatchEvent(
      new win.KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    );
    check('Escape 关闭模型菜单', v.modelMenu.hidden);
    await wait(
      () => v.flow.querySelector('.assistant .zra-coverage')?.textContent,
      '覆盖提示'
    );
    const parent = new Zotero.Item('journalArticle');
    parent.setField('title', '叙事时间研究（测试文献）');
    await parent.saveTx();
    const attachment = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'source.pdf'),
      parentItemID: parent.id
    });
    await fix('bind', {
      library_id: attachment.libraryID,
      attachment_key: attachment.key
    });
    a.detailReads.clear();
    v.details.clear();
    const assistant = v.items.get('11');
    assistant.checkedCoverage = false;
    v.render();
    v.loadCoverage(assistant.article);
    await wait(
      () =>
        v.details.has('t-saved') &&
        assistant.hint.textContent.includes('部分文献'),
      '重新加载绑定后的覆盖详情'
    );
    report.phase = 'layout';
    layout(v, '窄侧栏');
    check(
      '标题省略并提供全文',
      v.titleText.scrollWidth > v.titleText.clientWidth &&
        v.titleButton.title === a.conversations.find((c) => c.id === main).title
    );
    check(
      '程序统计折叠为单条提示',
      !assistant.body.textContent.includes('检索范围：本轮返回') &&
        assistant.hint.textContent.includes('部分文献')
    );
    check(
      '已核对的程序追加边界移入详情',
      !assistant.body.textContent.includes('本轮只核查了样本文献'),
      v.details.get('t-saved')?.appendedLimits
    );
    const stamp = assistant.stamp.getAttribute('datetime');
    check('消息时间来自保存记录', stamp === '2026-11-06T10:12:45+00:00');
    v.feed.scrollTop = 0;
    await sleep(120);
    report.sidebar = await snapshot(win, v.box, 'narrow.png');
    a.resizePanel(win, 320, false);
    await sleep(100);
    layout(v, '最窄 320px');
    a.resizePanel(win, 360, true);
    a.expandFrom(win);
    await wait(() => a.expanded && a.views.get(a.expanded), '展开窗口');
    const big = a.expanded,
      vb = a.views.get(big);
    big.resizeTo(970, 780);
    await sleep(260);
    vb.resizeInput();
    await wait(() => vb.items.get('11')?.hint.textContent, '展开窗口提示');
    layout(vb, '展开窗口');
    report.expanded = await snapshot(big, vb.box, 'expanded.png');
    check('展开使用同一会话', vb.cid === main && (await number('task')) === 0);
    check('展开窗口输入聚焦无蓝紫横线', cleanInput(vb));
    a.expandFrom(big);
    await wait(() => !a.expanded || a.expanded.closed, '返回侧栏');
    report.phase = 'history';
    v.titleButton.click();
    await wait(() => !v.history.hidden, '历史菜单');
    check(
      '历史会话只在标题菜单',
      v.history.querySelectorAll('.zra-history-entry').length === 2 &&
        !v.box.querySelector('aside')
    );
    [...v.history.querySelectorAll('.zra-history-entry')]
      .find((b) => b.textContent.includes('阅读笔记'))
      .click();
    await wait(() => a.conversation === 'history-2', '切换历史');
    await wait(() => v.details.has('t-authored'), '原始回答来源核对');
    check(
      '模型原文的同名边界保留',
      v.items.get('91').body.textContent.includes('本轮只核查了样本文献') &&
        v.details.get('t-authored').appendedLimits?.length === 0
    );
    v.titleButton.click();
    await sleep(100);
    v.history
      .querySelector('[data-conversation-id="history-2"] .zra-history-more')
      .click();
    await wait(() => v.historyActions, '逐条会话菜单');
    v.historyActions.querySelector('[aria-label="重命名"]').click();
    await sleep(80);
    const title = v.history.querySelector('input');
    title.value = '修改后的测试会话';
    v.history.querySelector('form').requestSubmit();
    await wait(
      () => v.titleText.textContent === '修改后的测试会话',
      '保存标题'
    );
    v.header.querySelector('button[aria-label="新建聊天"]').click();
    await wait(() => a.conversation.startsWith('new-'), '新建聊天');
    await a.load(main);
    check('重命名切换新建均未创建研究任务', (await number('task')) === 0);
    check(
      '历史恢复沿用原消息时间',
      v.items.get('11').stamp.getAttribute('datetime') === stamp
    );
    report.phase = 'sources';
    await wait(
      () =>
        v.items
          .get('11')
          ?.hint?.textContent.includes(
            '本轮只核查了样本文献，其他作品的情况仍待核查。'
          ) && v.details.has('t-saved'),
      '历史证据范围就绪'
    );
    let row = v.items.get(String(11));
    const sourceCitation = v.el('a', '〔1〕');
    sourceCitation.href = '#zra-cite-1';
    sourceCitation.dataset.citationNumber = '1';
    row.body.append(sourceCitation);
    sourceCitation.click();
    await wait(
      () => v.citationPopover.querySelector('.zra-source'),
      '打开引用卡片'
    );
    check(
      '来源卡片保留原文与PDF定位',
      !!v.citationPopover.querySelector('.zra-source-link') &&
        !!v.citationPopover.querySelector('.zra-source p')
    );
    check(
      '证据边界逐字保留在回答提示中',
      row.hint.textContent.includes(
        '本轮只核查了样本文献，其他作品的情况仍待核查。'
      )
    );
    check(
      '消息下无模型与 Token 常驻',
      !row.article.querySelector('.zra-meta').textContent.includes('deepseek')
    );
    let opened = null;
    const originalOpen = Zotero.Reader.open;
    try {
      Zotero.Reader.open = async function (id, loc, ...rest) {
        opened = { id, page: loc?.pageIndex };
        return await originalOpen.call(this, id, loc, ...rest);
      };
      v.citationPopover.querySelector('.zra-source-link').click();
      await wait(() => opened, '打开原附件');
      await wait(
        () =>
          Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID)?.itemID ===
          attachment.id,
        '实际 PDF 阅读器',
        18000
      );
      const openedReader = Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID);
      await openedReader._initPromise;
      const openedView = openedReader._internalReader._primaryView;
      await openedView.initializedPromise;
      const openedViewer =
        openedView._iframeWindow.PDFViewerApplication.pdfViewer;
      await wait(
        () => openedViewer.currentPageNumber === 2,
        '实际阅读器定位第 2 页'
      );
      check(
        '原 PDF 和物理页正确',
        opened.id === attachment.id &&
          opened.page === 1 &&
          openedViewer.currentPageNumber === 2,
        { ...opened, actualPage: openedViewer.currentPageNumber }
      );
    } finally {
      Zotero.Reader.open = originalOpen;
    }
    check(
      '切换 PDF 保持会话',
      a.conversation === main && (await number('task')) === 0
    );
    v.closeCitation();
    await sleep(70);
    report.phase = 'input';
    const selected = selectText(win, row.body.querySelector('p'));
    await wait(() => !v.quoteAction.hidden, '选区引用浮层');
    check(
      '选中不发送也不破坏复制选区',
      (await number('task')) === 0 && win.getSelection().toString() === selected
    );
    const oldCopy = a.copyText;
    let copied;
    try {
      a.copyText = (s) => {
        copied = s;
      };
      const copyButton = row.article.querySelector('button[aria-label="复制"]');
      check(
        '复制按钮只显示图标',
        copyButton?.querySelector('svg') &&
          !copyButton.textContent.trim() &&
          !copyButton.title
      );
      copyButton.click();
      await wait(() => copied, '复制操作');
      check(
        '复制返回完整已保存正文',
        copied === row.message.text && (await number('task')) === 0
      );
    } finally {
      a.copyText = oldCopy;
    }
    v.quoteAction.click();
    await wait(() => a.quote?.source_message_id === 11, '引用卡片');
    check(
      '助手引用带有会话、消息 ID 及真实角色',
      a.quote.conversation_id === main &&
        a.quote.source_type === 'assistant' &&
        a.quote.text === selected &&
        !v.quoteCard.hidden
    );
    v.quoteCard.querySelector('button[aria-label="移除引用"]').click();
    await wait(() => !a.quote, '移除引用');
    const userBody = v.items.get('10').body;
    const mixed = win.document.createRange();
    mixed.setStart(userBody.firstChild, 0);
    mixed.setEnd(row.body.querySelector('p').firstChild, 4);
    win.getSelection().removeAllRanges();
    win.getSelection().addRange(mixed);
    await wait(() => v.quoteAction.hidden, '跨消息选区不生成引用');
    check(
      '跨消息选区保持单条消息引用边界',
      v.selection() === null && (await number('task')) === 0
    );
    userBody.scrollIntoView({ block: 'center' });
    const quoted = selectText(win, userBody, 11);
    await wait(() => !v.quoteAction.hidden, '用户问题引用浮层');
    check(
      '选择自己问题时保留文字且不发送',
      win.getSelection().toString() === quoted && (await number('task')) === 0
    );
    v.quoteAction.click();
    await wait(() => a.quote?.source_message_id === 10, '用户问题引用卡片');
    check(
      '用户问题引用角色与原消息匹配',
      a.quote.source_type === 'user' &&
        a.quote.conversation_id === main &&
        a.quote.text === quoted &&
        !v.quoteCard.hidden
    );
    await a.load('history-2');
    check('引用不串入其他聊天', !a.quote && v.quoteCard.hidden);
    await a.load(main);
    check(
      '切回聊天恢复用户问题引用',
      a.quote?.source_message_id === 10 &&
        a.quote.source_type === 'user' &&
        a.quote.text === quoted &&
        !v.quoteCard.hidden
    );
    a.expandFrom(win);
    await wait(() => a.expanded && a.views.get(a.expanded), '用户引用展开窗口');
    check(
      '展开窗口保留用户引用卡片',
      !a.views.get(a.expanded).quoteCard.hidden &&
        a.views.get(a.expanded).quoteCard.textContent.includes(quoted)
    );
    a.expandFrom(a.expanded);
    await sleep(150);
    v.input.focus();
    v.input.value = '请解释这句';
    v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
    v.input.dispatchEvent(
      new win.CompositionEvent('compositionstart', { bubbles: true })
    );
    v.input.dispatchEvent(
      new win.KeyboardEvent('keydown', {
        key: 'Enter',
        isComposing: true,
        bubbles: true,
        cancelable: true
      })
    );
    v.input.dispatchEvent(
      new win.CompositionEvent('compositionend', { bubbles: true })
    );
    v.input.dispatchEvent(
      new win.KeyboardEvent('keydown', {
        key: 'Enter',
        bubbles: true,
        cancelable: true
      })
    );
    await sleep(120);
    check('中文确认选字不发送', (await number('task')) === 0);
    const shift = new win.KeyboardEvent('keydown', {
      key: 'Enter',
      shiftKey: true,
      bubbles: true,
      cancelable: true
    });
    v.input.dispatchEvent(shift);
    check(
      'Shift+Enter 保留原生换行',
      !shift.defaultPrevented && (await number('task')) === 0
    );
    v.model.buttons.get(choiceID('deepseek-v4-pro')).click();
    await wait(
      () => a.modelChoice === choiceID('deepseek-v4-pro'),
      '点击切换 deepseek-v4-pro'
    );
    a.setReasoning('high');
    v.scope.select.value = 'selected';
    v.scope.select.dispatchEvent(new win.Event('change', { bubbles: true }));
    v.scope.select.value = 'all';
    v.scope.select.dispatchEvent(new win.Event('change', { bubbles: true }));
    const short = v.input.offsetHeight;
    v.input.value = '段落\n'.repeat(15);
    v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
    check(
      '输入随内容增高且有上限',
      v.input.offsetHeight > short && v.input.offsetHeight <= 185,
      v.input.offsetHeight
    );
    v.input.value = '请解释这句';
    v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
    const handle = v.composer.querySelector('[role=separator]');
    handle.dispatchEvent(
      new win.KeyboardEvent('keydown', {
        key: 'ArrowUp',
        bubbles: true,
        cancelable: true
      })
    );
    const manual = v.input.offsetHeight;
    check('输入区可手动调整高度', manual > short);
    v.latest.click();
    await sleep(80);
    check('侧栏输入聚焦无蓝紫横线', cleanInput(v));
    const discover = a.nativeDiscovery;
    let resume;
    const discoveryGate = new Promise((r) => {
      resume = r;
    });
    a.nativeDiscovery = async function (...args) {
      await discoveryGate;
      return discover.apply(this, args);
    };
    try {
      v.input.dispatchEvent(
        new win.KeyboardEvent('keydown', {
          key: 'Enter',
          bubbles: true,
          cancelable: true
        })
      );
      await wait(
        () => v.progressLine.textContent.includes('正在准备问题'),
        '提交中即时反馈'
      );
      a.setReasoning('low');
      check(
        '提交中问题和进展已经按顺序进入聊天记录',
        v.feed.contains(v.pendingTurn) &&
          v.pendingQuestion.nextElementSibling === v.progress &&
          v.pendingText.textContent === '请解释这句' &&
          !v.composer.parentNode.contains(v.progress)
      );
    } finally {
      a.nativeDiscovery = discover;
      resume();
    }
    await wait(() => !!a.active, '任务发送');
    const tid = a.active;
    await wait(() => a.streams.has(tid), 'SSE 订阅');
    const submitted = (await fix('state')).requests.find(
      (x) => x.method === 'POST' && x.path.endsWith('/tasks')
    );
    check(
      '发送沿用完整 ID、范围、用户问题引用关联',
      submitted.body.model === 'deepseek-v4-pro' &&
        submitted.body.model_choice === choiceID('deepseek-v4-pro') &&
        submitted.body.scope.mode === 'all' &&
        submitted.body.quote.source_message_id === 10 &&
        submitted.body.quote.source_type === 'user' &&
        submitted.body.quote.text === quoted
    );
    check(
      '提交期间改强度只影响后续任务',
      submitted.body.reasoning_choice === 'high' &&
        a.selectedReasoning() === 'low'
    );
    report.phase = 'stream';
    const inputNode = v.input;
    const live = () =>
      a.messages.find((m) => m.task_id === tid && m.role === 'assistant');
    await wait(
      () => v.progressLine.textContent === '正在核查来源',
      '公开任务进展'
    );
    const hostRow = v.items.get(String(live().id));
    check(
      '进展位于本轮助手消息而非输入区',
      v.feed.contains(v.progress) &&
        v.progress.parentNode === hostRow.article &&
        v.progress.nextElementSibling === hostRow.body &&
        hostRow.meta.hidden &&
        !v.pendingTurn.isConnected &&
        !v.composer.parentNode.contains(v.progress) &&
        !v.indexStrip.contains(v.progress)
    );
    check(
      '聊天中提问仅出现一次并排在研究进展之前',
      [...v.flow.querySelectorAll('.user .zra-body')].filter(
        (n) => n.textContent === '请解释这句'
      ).length === 1 &&
        Boolean(
          v.items
            .get(String(live().id - 1))
            .article.compareDocumentPosition(v.progress) & 4
        )
    );
    v.progressToggle.click();
    await wait(() => !v.progressList.hidden, '进展展开');
    check(
      '进展列表显示真实事件',
      v.progressList.textContent.includes('正在核查来源')
    );
    v.input.focus();
    v.feed.scrollTop = v.feed.scrollHeight;
    await snapshot(win, v.box, 'progress.png');
    v.progressToggle.click();
    await fix('emit', { tid, kind: 'delta' });
    await wait(() => live()?.text.includes('增量'), '首个真实 SSE 增量');
    const liveRow = v.items.get(String(live().id));
    await wait(
      () => liveRow.body.querySelector('p')?.textContent.includes('增量'),
      '首段流式正文可见'
    );
    check(
      '正文在进展下面流出，操作栏随正文出现',
      v.progress.parentNode === liveRow.article &&
        !liveRow.meta.hidden &&
        !v.progress.hidden
    );
    const liveText = selectText(win, liveRow.body.querySelector('p'), 7);
    await fix('emit', { tid, kind: 'delta' });
    await sleep(230);
    check(
      '流式不清除选区',
      win.getSelection().toString() === liveText &&
        liveRow.body.contains(win.getSelection().anchorNode)
    );
    win.getSelection().removeAllRanges();
    v.input.focus();
    await fix('emit', { tid, kind: 'delta' });
    await sleep(180);
    check(
      '流式保持输入节点、焦点和手动高度',
      v.input === inputNode &&
        win.document.activeElement === inputNode &&
        v.input.offsetHeight === manual
    );
    a.hide(win);
    a.show(win);
    a.expandFrom(win);
    await wait(() => a.expanded && a.views.get(a.expanded), '运行中展开');
    check(
      '收起展开不重发任务',
      (await number('task')) === 1 &&
        a.active === tid &&
        a.views.get(a.expanded).cid === main
    );
    const expandedTurnView = a.views.get(a.expanded);
    check(
      '展开窗口的进展也属于同一轮助手回答',
      expandedTurnView.progress.parentNode ===
        expandedTurnView.items.get(String(live().id)).article &&
        expandedTurnView.feed.contains(expandedTurnView.progress)
    );
    a.expandFrom(a.expanded);
    await sleep(150);
    v.send.click();
    await wait(() => !a.active, '停止任务');
    check('停止调用原接口一次', (await number('stop')) === 1);
    check(
      '停止后聊天中没有残留实时进展，页脚也没有',
      !v.progress.isConnected && !v.pendingTurn.isConnected
    );
    report.phase = 'scroll';
    await fix('long', {});
    await a.load(main);
    await wait(() => v.feed.scrollHeight > v.feed.clientHeight + 200, '长回答');
    row = v.items.get('11');
    check(
      '宽代码和表格可局部横向滚动',
      [...row.body.querySelectorAll('pre,table')].every(
        (e) => e.scrollWidth > e.clientWidth
      )
    );
    check(
      '研究局限与引用保留',
      row.body.textContent.includes('研究局限是原文的一部分') &&
        row.body.textContent.includes('〔1〕')
    );
    check(
      '没有来源证明的同名标题及学术局限保留',
      row.body.textContent.includes('作者的研究局限与引文〔1〕应保留。')
    );
    // Let the history-load paint finish, then scroll upward as a user would.
    await new Promise((r) =>
      win.requestAnimationFrame(() => win.requestAnimationFrame(r))
    );
    v.feed.dispatchEvent(
      new win.WheelEvent('wheel', { deltaY: -200, bubbles: true })
    );
    v.feed.scrollTop = 0;
    await sleep(160);
    check('上翻显示回到最新', !v.follow && !v.latest.hidden);
    v.input.value = '继续';
    v.input.dispatchEvent(new win.Event('input', { bubbles: true }));
    v.model.buttons.get(choiceID('deepseek-flash')).click();
    await wait(
      () => a.modelChoice === choiceID('deepseek-flash'),
      '点击切换 deepseek-flash'
    );
    v.scope.select.value = 'selected';
    v.scope.select.dispatchEvent(new win.Event('change', { bubbles: true }));
    v.send.click();
    await wait(() => !!a.active, '第二轮');
    const tid2 = a.active;
    const lastRequest = (await fix('state')).requests
      .filter((r) => r.path.endsWith('/tasks') && r.method === 'POST')
      .at(-1);
    check(
      '当前 PDF 范围传递真实附件 ID',
      lastRequest.body.scope.mode === 'attachments' &&
        lastRequest.body.scope.source_ids.includes('paper1')
    );
    await fix('emit', { tid: tid2, kind: 'delta' });
    await sleep(200);
    check(
      '上翻后输出不会抢滚动',
      v.feed.scrollTop < 65 && !v.latest.hidden,
      v.feed.scrollTop
    );
    v.latest.click();
    await sleep(120);
    await fix('emit', { tid: tid2, kind: 'delta' });
    await sleep(180);
    check('回到最新后继续跟随', v.atBottom() && v.follow);
    await fix('emit', { tid: tid2, kind: 'completed' });
    await wait(() => !a.active, '正常完成');
    const proDetail = await a.taskDetail(main, tid, true),
      flashDetail = await a.taskDetail(main, tid2, true);
    check(
      '历史每轮模型来自该次请求而非当前选择',
      proDetail.model === 'deepseek-v4-pro' &&
        flashDetail.model === 'deepseek-flash' &&
        a.messages.find((m) => m.task_id === tid && m.role === 'assistant')
          .model === 'deepseek-v4-pro'
    );
    const roleSnapshots = (await fix('state')).task_roles;
    check(
      '切换主模型保留各任务快照且不再解析 Memory 角色',
      roleSnapshots[tid].main.model === 'deepseek-v4-pro' &&
        roleSnapshots[tid2].main.model === 'deepseek-flash' &&
        !('memory' in roleSnapshots[tid]) &&
        !('memory' in roleSnapshots[tid2])
    );
    layout(v, '窄侧栏长回答');
    report.phase = 'index';
    v.indexButton.click();
    await wait(() => v.indexPanel.textContent.includes('5/12'), '索引详情');
    check(
      '索引摘要、异常原因、真实进度',
      v.indexLabel.textContent.includes('1 项异常') &&
        v.indexPanel.textContent.includes('测试附件缺少可用的文字页')
    );
    [...v.indexPanel.querySelectorAll('button')]
      .find((b) => b.textContent === '重试')
      .click();
    await wait(
      () => !v.indexLabel.textContent.includes('项异常'),
      '重试后刷新'
    );
    check(
      '索引重试只作用于选定项',
      (await fix('state')).requests.some(
        (r) =>
          r.path.endsWith('/sources/retry') && r.body.source_id === 'paper3'
      )
    );
    check('只从两次明确提问创建任务', (await number('task')) === 2);
    report.phase = 'performance';
    const improved = typeof a.queueStreamUpdate === 'function';
    const measurements = (report.performance = {});
    v.closeIndex();
    a.hide(win);
    const reads = async () =>
      (await fix('state')).requests.filter((r) =>
        /\/(index|sources)$/.test(r.path)
      ).length;
    const beforeHidden = await reads();
    await a.updateIndexStatus();
    measurements.hiddenReads = (await reads()) - beforeHidden;
    a.show(win);
    await sleep(120);
    await a.send('synthetic stream performance check');
    const perfTask = a.active;
    await wait(() => a.streams.has(perfTask), '采样 SSE');
    for (let i = 0; i < 100; i++)
      a.messages.unshift({
        id: -(i + 1),
        role: 'user',
        text: '测试历史消息 ' + i,
        timestamp: '2026-11-06T10:12:45+00:00'
      });
    v.render();
    const savedUpdate = v.updateItem;
    measurements.historyVisits = 0;
    measurements.answerPaints = 0;
    v.updateItem = function (row, m) {
      if (m.id < 0) measurements.historyVisits++;
      if (m.task_id === perfTask && m.status === 'running')
        measurements.answerPaints++;
      return savedUpdate.call(this, row, m);
    };
    try {
      await fix('burst', { tid: perfTask });
      const live = a.messages.find(
        (m) => m.task_id === perfTask && m.role === 'assistant'
      );
      await wait(
        () => v.items.get(String(live.id))?.body.textContent.endsWith('增量24'),
        '最后一个流式片段完整显示',
        18000
      );
    } finally {
      v.updateItem = savedUpdate;
    }
    await fix('emit', { tid: perfTask, kind: 'completed' });
    await wait(() => !a.active, '采样任务完成');
    const second = new Zotero.Item('journalArticle');
    second.setField('title', '对照文献');
    await second.saveTx();
    const secondPDF = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'source.pdf'),
      parentItemID: second.id
    });
    const realAPI = a.api,
      allItems = Zotero.Items.getAll;
    let scans = 0,
      snapshots = [];
    try {
      a.api = async function (path, method, body) {
        if (path.endsWith('/authorization'))
          return { rules: [{ library_id: parent.libraryID }] };
        if (path.endsWith('/sources/reconcile')) {
          snapshots.push(body);
          return { sources: [] };
        }
        return realAPI.call(this, path, method, body);
      };
      Zotero.Items.getAll = async function (...args) {
        scans++;
        return allItems.apply(this, args);
      };
      await a.sync();
      scans = 0;
      snapshots = [];
      parent.addTag('性能采样');
      await parent.saveTx();
      await wait(
        () =>
          snapshots.some((p) =>
            p.records.some(
              (r) =>
                r.attachment_key === attachment.key &&
                r.tags.includes('性能采样')
            )
          ),
        '变更标签进入完整快照',
        12000
      );
      measurements.tagFullScans = scans;
      const latest = snapshots.at(-1);
      check(
        '修改标签后保留另一篇文献',
        latest.complete_snapshot &&
          latest.records.some((r) => r.attachment_key === secondPDF.key)
      );
      second.deleted = true;
      await second.saveTx();
      await wait(
        () =>
          snapshots.some(
            (p) =>
              p.records.some((r) => r.attachment_key === attachment.key) &&
              !p.records.some((r) => r.attachment_key === secondPDF.key)
          ),
        '回收站文献移出范围',
        12000
      );
    } finally {
      a.api = realAPI;
      Zotero.Items.getAll = allItems;
    }
    if (improved) {
      check('面板收起时不轮询索引', measurements.hiddenReads === 0);
      check('修改标签仅处理受影响的文献', measurements.tagFullScans === 0);
      check('流式不遍历历史消息', measurements.historyVisits === 0);
    }
    report.phase = 'font-and-capture';
    await a.load(main);
    a.resizePanel(win, 320, false);
    a.expandFrom(win);
    await wait(() => a.expanded && a.views.get(a.expanded), '字号展开测试');
    const full = a.views.get(a.expanded);
    for (const n of [14, 17, 19, 22, 25]) {
      v.font.value = String(n);
      v.font.dispatchEvent(new win.Event('change'));
      await sleep(60);
      for (const view of [v, full]) {
        const rect = view.box.getBoundingClientRect(),
          controls = [
            view.scope.wrap,
            view.capture,
            view.model.wrap,
            view.send
          ].map((el) => el.getBoundingClientRect());
        const sample = await wait(
          () => view.flow.querySelector('.zra-message'),
          '字号样本文字'
        );
        check(
          '字号 ' + n + ' / ' + Math.round(rect.width) + ' px',
          view.win.getComputedStyle(sample).fontSize === n + 'px' &&
            Number(view.font.value) === n &&
            a.getPref('chatFontSize') === n &&
            controls.every(
              (b, i) =>
                b.width > 0 &&
                b.left >= rect.left &&
                b.right <= rect.right + 1 &&
                (!i ||
                  b.left >= controls[i - 1].right - 1 ||
                  b.top >= controls[i - 1].bottom - 1)
            ) &&
            view.feed.scrollWidth <= view.feed.clientWidth + 1 &&
            view.header.scrollWidth <= view.header.clientWidth + 1 &&
            view.stage.clientHeight > 60
        );
      }
    }
    a.setChatFont(17);
    a.expandFrom(a.expanded);
    await sleep(150);
    const raster = await Zotero.Attachments.importFromFile({
      file: PathUtils.join(dir, 'scan.pdf'),
      parentItemID: parent.id
    });
    await fix('bind', {
      library_id: raster.libraryID,
      attachment_key: raster.key
    });
    const rd = await Zotero.Reader.open(raster.id);
    await rd._initPromise;
    const view = rd._internalReader._primaryView;
    await view.initializedPromise;
    const vw = view._iframeWindow,
      viewer = vw.PDFViewerApplication.pdfViewer;
    viewer.currentScaleValue = 'page-fit';
    await sleep(600);
    a.show(win);
    const count = await number('task');
    v.capture.click();
    const board = await wait(
      () => vw.document.querySelector('[aria-label^="在 PDF 的一页内"]'),
      '截图框选入口'
    );
    const pv = viewer.getPageView(0);
    const bb = pv.div.querySelector('.canvasWrapper').getBoundingClientRect();
    report.captureProbe = {
      bb: bb.toJSON(),
      viewport: [vw.innerWidth, vw.innerHeight],
      hit: vw.document
        .elementsFromPoint(bb.left + bb.width * 0.07, bb.top + bb.height * 0.25)
        .map((n) => n.localName + '.' + n.className)
        .slice(0, 9),
      same: Zotero.Reader.getByTabID(win.Zotero_Tabs.selectedID) === rd,
      marks: []
    };
    const outer = rd._iframe.getBoundingClientRect(),
      inner = view._iframe.getBoundingClientRect();
    report.captureProbe.pageAttrs = Array.from(pv.div.attributes, (m) => [
      m.name,
      m.value
    ]);
    report.captureProbe.offset = [outer.x + inner.x, outer.y + inner.y];
    report.captureProbe.events = [];
    board.addEventListener(
      'pointerdown',
      (e) =>
        report.captureProbe.events.push([e.clientX, e.clientY, e.isTrusted]),
      true
    );
    const sendMouse = (type, x, y, button, clickCount, modifiers) => {
      const utils = win.windowUtils;
      if (typeof utils.sendMouseEvent === 'function')
        return utils.sendMouseEvent(type, x, y, button, clickCount, modifiers);
      return win.synthesizeMouseEvent(
        type,
        x,
        y,
        {
          button,
          clickCount,
          modifiers,
          identifier: utils.DEFAULT_MOUSE_POINTER_ID,
          inputSource: win.MouseEvent.MOZ_SOURCE_MOUSE
        },
        {
          isDOMEventSynthesized: true,
          isWidgetEventSynthesized: false,
          isAsyncEnabled: false
        }
      );
    };
    for (const [kind, x, y] of [
      ['mousedown', 0.07, 0.25],
      ['mousemove', 0.9, 0.61],
      ['mouseup', 0.9, 0.61]
    ]) {
      sendMouse(
        kind,
        outer.x + inner.x + bb.left + bb.width * x,
        outer.y + inner.y + bb.top + bb.height * y,
        0,
        1,
        0
      );
      await sleep(50);
      report.captureProbe.marks.push([
        kind,
        board.isConnected,
        board.lastChild?.hidden
      ]);
    }
    await wait(() => {
      if (a.uiError) throw Error(a.uiError);
      return a.quote?.shot;
    }, '生成实际扫描 PDF 截图');
    await wait(() => a.quote.stage !== 'reading', '本地 OCR 返回', 30000);
    check(
      '扫描图真实 OCR、原页、矩形、不自动发送',
      a.quote.text.replace(/\s/g, '').includes('截图测试256') &&
        a.quote.page_index === 0 &&
        a.quote.position.rects[0].length === 4 &&
        a.quote.attachment_key === raster.key &&
        a.quote.image.startsWith('data:image/jpeg') &&
        (await number('task')) === count,
      { text: a.quote.text, issue: a.quote.issue }
    );
    await snapshot(win, v.box, 'capture.png');
    v.shotThumb.click();
    await wait(() => !v.shotDialog.hidden, '放大截图预览');
    v.shotClose.click();
    await wait(() => v.shotDialog.hidden, '关闭预览');
    check(
      '放大预览不发送或更改截图',
      a.quote?.shot && (await number('task')) === count
    );
    v.shotEdit.click();
    await wait(() => !v.shotEditor.hidden, '校对截图');
    v.shotEditor.value = '截图测试 256（校对）';
    v.shotEditor.dispatchEvent(new win.Event('input'));
    await a.send('截图里写了什么？');
    const shotTask = a.active;
    const submittedShot = (await fix('state')).requests
      .filter((r) => r.method === 'POST' && r.path.endsWith('/tasks'))
      .at(-1).body;
    check(
      '发送的是校对文字与原页、没有像素或路径',
      submittedShot.quote.text.includes('256（校对）') &&
        submittedShot.quote.position.origin === 'screenshot-ocr' &&
        submittedShot.quote.attachment_key === raster.key &&
        !JSON.stringify(submittedShot).includes('data:image')
    );
    await fix('emit', { tid: shotTask, kind: 'completed' });
    await wait(() => !a.active, '截图回合完成');
    v.capture.click();
    const cancelBoard = await wait(
      () => vw.document.querySelector('[aria-label^="在 PDF 的一页内"]'),
      '取消框选入口'
    );
    const tip = Components.classes[
      '@mozilla.org/text-input-processor;1'
    ].createInstance(Components.interfaces.nsITextInputProcessor);
    if (!tip.beginInputTransactionForTests(win))
      throw Error('无法发送原生 Esc');
    tip.keydown(
      new win.KeyboardEvent('keydown', { key: 'Escape', code: 'Escape' })
    );
    tip.keyup(
      new win.KeyboardEvent('keyup', { key: 'Escape', code: 'Escape' })
    );
    await sleep(60);
    check(
      'Esc 取消不留选区或新请求',
      !cancelBoard.isConnected &&
        !a.quote &&
        (await number('task')) === count + 1
    );
    report.phase = 'model-selection';
    const beforeModelChecks = await number('task'),
      flash = 'deepseek-flash',
      pro = 'deepseek-v4-pro';
    await a.load(main);
    choose(pro);
    await a.load('history-2');
    check(
      '会话 B 不继承会话 A 的模型选择',
      a.selectedModel() === flash &&
        v.model.list.querySelector('[aria-checked="true"]')?.dataset
          .modelChoice === choiceID(flash)
    );
    choose(flash);
    await a.load(main);
    check(
      '回到会话 A 恢复其 Pro 选择',
      a.selectedModel() === pro &&
        v.model.list.querySelector('[aria-checked="true"]')?.dataset
          .modelChoice === choiceID(pro)
    );
    a.model = undefined;
    a.modelChoice = undefined;
    a.restoreChatModel(main, a.messages);
    a.render();
    check(
      '清除运行时选择后从持久化恢复而非最近回答模型',
      a.selectedModel() === pro &&
        a.messages.findLast((m) => m.role === 'assistant').model === flash
    );
    const legacyModels = a.savedChatModels(),
      legacyModelKey = a.namespace + ':' + main;
    legacyModels[legacyModelKey] = { model: pro, connection: 'ds' };
    a.setPref('conversationModels', JSON.stringify(legacyModels));
    a.modelChoice = undefined;
    a.restoreChatModel(main, a.messages);
    a.render();
    check(
      '旧版会话连接和模型选择迁移后保持 Pro',
      a.selectedModelChoice().id === choiceID(pro) &&
        a.savedChatModels()[legacyModelKey].choice_id === choiceID(pro)
    );
    const settingsRoot = a.el(win.document, 'section');
    settingsRoot.style.cssText =
      'position:fixed;left:24px;top:24px;width:700px;height:720px;max-height:85vh;overflow:auto;background:white;z-index:2147483647;padding:18px;border:1px solid #ced5dc;';
    win.document.documentElement.append(settingsRoot);
    const checkModelManager = async () => {
      const root = settingsRoot;
      const tab = () =>
        root.querySelector('[role=tab][data-settings-tab=models]').click();
      const action = (row, name) =>
        row.querySelector('[data-action="' + name + '"]');
      const field = (row, name) =>
        row.querySelector('[data-field="' + name + '"]');
      const edit = (node, value, event = 'input') => {
        node.value = value;
        node.dispatchEvent(new win.Event(event, { bubbles: true }));
      };
      const rowFor = (id) =>
        root.querySelector('[data-chat-model-id="' + id + '"]');
      const status = (row) =>
        row.querySelector('[data-status=chat-model]').dataset.kind;
      const chipAction = (row, kind) => {
        const card = row.closest('.zra-service-card');
        card.open = true;
        const chip = [
          ...card.querySelectorAll('[data-action=edit-chat-model]')
        ].find((b) => b.getAttribute('aria-controls') === row.id);
        return action(chip.parentElement, kind + '-chat-model');
      };
      const installed = () => a.api(a.path('/settings'));
      const checked = () =>
        v.model.list.querySelector('[aria-checked=true]')?.dataset.modelChoice;
      const isCurrent = (id) =>
        a.selectedModelChoice()?.id === id && checked() === id;
      const calls = async (path) =>
        (await fix('state')).requests.filter(
          (r) => r.method === 'POST' && r.path.includes('/settings/' + path)
        );
      const roles = (settings) =>
        ['memory', 'rerank', 'embedding'].map((r) => {
          const role = settings.roles[r];
          return [role?.connection, role?.model, !!role?.follow_main];
        });
      const originalRoles = JSON.stringify(roles(a.settings));
      const flashID = choiceID(flash),
        proID = choiceID(pro);
      // Simulate a saved configuration where the default is not the first
      // row. This must survive an actual save through the current UI.
      const prior = await installed();
      prior.chat_models.sort(
        (x, y) => Number(x.id === flashID) - Number(y.id === flashID)
      );
      a.settings = await a.api(a.path('/settings'), 'PUT', prior);
      await a.renderSettings(win, root);
      check(
        '载入已有配置时默认模型可以排在第二位',
        a.settings.chat_models[1]?.id === flashID &&
          a.settings.default_model_choice === flashID &&
          a.defaultModelChoice()?.id === flashID &&
          isCurrent(proID)
      );
      tab();
      check(
        '模型管理使用逐项保存，聊天栏保留本会话选择',
        !action(root, 'save-model-settings') &&
          !action(root, 'default-chat-model') &&
          !root.querySelector('[data-role=main]') &&
          !!action(rowFor(proID), 'save-chat-model') &&
          a.defaultModelChoice()?.id === flashID &&
          isCurrent(proID)
      );
      check(
        '检索模型按用途获取，行内添加时测试，历史摘要无单独的选项',
        ['rerank', 'embedding'].every((r) => {
          const picker = root.querySelector('[data-picker-for=' + r + ']');
          return (
            picker &&
            !picker.hidden &&
            field(picker, 'connection') &&
            action(picker, 'fetch-models') &&
            field(picker, 'model-search') &&
            !action(root, 'test-' + r) &&
            !action(picker, 'apply-model-selection')
          );
        }) && !root.querySelector('[data-role=memory],[data-role=expansion]')
      );
      check(
        '打开模型管理不触发发现或连接测试',
        !(await calls('models')).length && !(await calls('test-model/')).length
      );
      const proRow = rowFor(proID);
      chipAction(proRow, 'edit').click();
      await wait(() => !proRow.hidden, '点击名称展开模型');
      check(
        '已有容量信息保留，模型高级设置提供可编辑的覆盖项',
        !!field(proRow, 'context_window') &&
          !!field(proRow, 'max_output_tokens') &&
          !proRow.hidden &&
          !field(proRow, 'api_protocol') &&
          !field(proRow, 'connection') &&
          !field(proRow, 'model') &&
          !proRow.querySelector('[data-action=remove-chat-model]') &&
          proRow.closest('.zra-service-card').dataset.connectionId === 'ds'
      );
      const other = field(
        root.querySelector('[data-connection-id=sf]'),
        'api_key'
      );
      const sfKey = prior.connections.find((x) => x.id === 'sf');
      check(
        '已保存的 Key 仅显示实际长度的掩码',
        sfKey.key_length > 0 && other.value === '•'.repeat(sfKey.key_length)
      );
      edit(other, '');
      const newName = 'Pro for existing chat';
      edit(field(proRow, 'name'), newName);
      check(
        '编辑未提交时，存储中的名称和默认模型不变',
        (await installed()).chat_models.find((m) => m.id === proID).name !==
          newName && a.defaultModelChoice()?.id === flashID
      );
      action(proRow, 'save-chat-model').click();
      await wait(
        () => status(proRow) === 'success' || status(proRow) === 'warning',
        '保存模型名称'
      );
      const saved = await installed();
      check(
        '保存另一个服务商的模型不会提交这边尚未保存的清空操作',
        !other.value &&
          saved.connections.find((x) => x.id === 'sf').key_length ===
            sfKey.key_length &&
          !action(other.closest('.zra-service-card'), 'save-connection').hidden
      );
      check(
        '保存非默认模型后，修改写入后端且旧会话仍用 Pro',
        saved.chat_models.find((m) => m.id === proID).name === newName &&
          saved.roles.main.model === flash &&
          saved.default_model_choice === flashID &&
          JSON.stringify(roles(saved)) === originalRoles &&
          isCurrent(proID)
      );
      await a.newConversation();
      check(
        '新聊天采用原有默认的 Flash，菜单与实际选择一致',
        isCurrent(flashID)
      );
      await a.load(main);
      check(
        '切回旧聊天仍使用重命名后的 Pro',
        isCurrent(proID) && a.selectedModelChoice().name === newName
      );
      await a.load('history-2');
      check('移除前第二个会话仍使用 Flash', isCurrent(flashID));
      const removed = rowFor(flashID);
      chipAction(removed, 'remove').click();
      await wait(() => !removed.isConnected, '移除默认模型');
      const afterRemoval = await installed();
      check(
        '移除原默认模型后，后端、当前会话和菜单一致回退到 Pro 并有提示',
        afterRemoval.default_model_choice === proID &&
          afterRemoval.roles.main.model === pro &&
          isCurrent(proID) &&
          !!a.uiError &&
          !afterRemoval.chat_models.some((m) => m.id === flashID)
      );
      check(
        '模型移除不改写历史回答的实际模型',
        a.messages.findLast((m) => m.role === 'assistant')?.model === flash
      );
      await a.newConversation();
      check('移除旧默认后的新聊天使用保留的模型', isCurrent(proID));
      if (afterRemoval.chat_models.length !== 1)
        throw Error('Expected two fixture chat models');
      chipAction(proRow, 'remove').click();
      await wait(
        () =>
          proRow.closest('.zra-service-card').querySelector('.zra-key-state')
            .dataset.kind === 'error',
        '阻止删除最后一个模型'
      );
      check(
        '不能删除最后一个可用的聊天模型',
        proRow.isConnected &&
          (await installed()).default_model_choice === proID &&
          isCurrent(proID)
      );
      check(
        '改名、切换和移除模型不会发送研究请求或测试连接',
        (await number('task')) === beforeModelChecks &&
          !(await calls('test-model/')).length
      );
      await snapshot(win, root, 'model-manager-default.png');

      report.phase = 'first-use-model-settings';
      a.settings = await fix('fresh-settings');
      a.modelChoice = a.model = undefined;
      a.uiError = '';
      await a.newConversation();
      await a.renderSettings(win, root);
      tab();
      const cards = () => [...root.querySelectorAll('[data-connection-id]')];
      const first = cards()[0];
      check(
        '首次使用没有预设服务商或模型，选择平台前禁用密钥输入',
        !a.settings.configured &&
          !a.settings.connections.length &&
          !a.settings.chat_models.length &&
          !rowFor(proID) &&
          cards().length === 1 &&
          field(first, 'preset').value === '' &&
          field(first, 'api_key').disabled
      );
      check(
        '首次使用不自动配置精排和向量模型',
        ['rerank', 'embedding'].every(
          (r) => !a.settings.roles[r].connection && !a.settings.roles[r].model
        )
      );
      const configure = (card, provider, url) => {
        card.open = true;
        edit(field(card, 'preset'), provider, 'change');
        check(
          '预设填入服务地址并启用密钥输入 ' + provider,
          field(card, 'base_url').value.replace(/\/$/, '') === url &&
            !field(card, 'api_key').disabled
        );
        edit(field(card, 'api_key'), 'synthetic-' + provider);
        return card.dataset.connectionId;
      };
      const inlineChecks = async () =>
        (await fix('state')).requests.filter(
          (r) =>
            r.method === 'PUT' &&
            r.path.endsWith('/settings') &&
            r.body.test_chat_model
        );
      const add = async (card, ids) => {
        const start = (await calls('models')).length,
          tests = (await inlineChecks()).length;
        action(card, 'fetch-models').click();
        const box = (model) =>
          card.querySelector('[data-model-id="' + model + '"]');
        await wait(() => ids.every(box), '获得服务模型列表');
        check(
          '获取模型只调用一次列表且尚未测试 ' + card.dataset.connectionId,
          (await calls('models')).length === start + 1 &&
            (await inlineChecks()).length === tests
        );
        for (const model of ids) {
          const addModel = box(model);
          check(
            '模型行添加 ' + model,
            addModel.dataset.action === 'add-discovered-model'
          );
          addModel.click();
          await wait(
            () =>
              !action(card, 'fetch-models').disabled &&
              box(model)?.disabled &&
              a.settings.chat_models.some(
                (m) =>
                  m.model === model &&
                  m.connection === card.dataset.connectionId
              ),
            '添加并验证 ' + model
          );
        }
        const actual = (await inlineChecks())
          .slice(tests)
          .map((r) => r.body.test_chat_model);
        check(
          '逐一测试本次新增模型且没有重复 ' + card.dataset.connectionId,
          actual.length === ids.length &&
            ids.every((m) =>
              actual.includes(choiceID(m, card.dataset.connectionId))
            ) &&
            field(card, 'api_key').value ===
              '•'.repeat(
                a.settings.connections.find(
                  (c) => c.id === card.dataset.connectionId
                ).key_length
              )
        );
      };
      const urlA = 'https://api.siliconflow.cn/v1',
        urlB = 'https://open.bigmodel.cn/api/paas/v4';
      const connA = configure(first, 'siliconflow', urlA);
      check(
        '首次选择服务和填写密钥不会发起发现或测试',
        !(await calls('models')).length && !(await calls('test-model/')).length
      );
      await add(first, ['shared-chat', 'compact-chat']);
      const idA = choiceID('shared-chat', connA),
        idSmall = choiceID('compact-chat', connA);
      await a.newConversation();
      check(
        '首次逐个添加模型后首项成为默认值，新聊天能直接使用',
        a.settings.configured &&
          a.settings.default_model_choice === idA &&
          isCurrent(idA)
      );
      action(root, 'add-connection').click();
      const second = await wait(
        () => cards().find((card) => card.dataset.connectionId !== connA),
        '第二个服务独立呈现'
      );
      const connB = configure(second, 'zhipu', urlB);
      await add(second, ['shared-chat']);
      const idB = choiceID('shared-chat', connB);
      const now = await installed();
      check(
        '同名模型在不同服务各有独立标识，新增服务不改变默认模型',
        idA !== idB &&
          now.chat_models.length === 3 &&
          now.default_model_choice === idA &&
          now.connections.every((c) => c.has_key && !c.api_key) &&
          isCurrent(idA)
      );
      check(
        '设置模型不会启动研究任务',
        (await number('task')) === beforeModelChecks
      );
      await snapshot(win, root, 'configured-custom-models.png');

      report.phase = 'service-routing';
      // A failed list request must leave the saved configuration intact.
      await fix('models-failure', { connection: connB });
      action(second, 'fetch-models').click();
      await wait(
        () =>
          second.textContent.includes('模拟模型列表不可用') &&
          !action(second, 'fetch-models').disabled,
        '服务返回模拟失败'
      );
      check(
        '发现失败保留已保存的配置且不显示手动入口',
        !root.querySelector(
          '.zra-model-manager,[data-manual-model],[data-action=add-chat-model]'
        ) &&
          !second.querySelector('[data-action=add-discovered-model]') &&
          JSON.stringify((await installed()).chat_models) ===
            JSON.stringify(now.chat_models)
      );
      await fix('models-failure', { connection: connB, failed: false });
      await fix('models-delay', { connection: connB, milliseconds: 700 });
      const requestsBefore = (await calls('models')).length;
      action(second, 'fetch-models').click();
      for (
        let i = 0;
        i < 30 && (await calls('models')).length === requestsBefore;
        i++
      )
        await sleep(25);
      check(
        '推迟的列表请求已发出',
        action(second, 'fetch-models').disabled &&
          (await calls('models')).length === requestsBefore + 1
      );
      const firstRow = rowFor(idA);
      chipAction(firstRow, 'edit').click();
      action(firstRow, 'save-chat-model').click();
      await wait(() => status(firstRow) === 'success', '发现期间保存');
      await sleep(800);
      check(
        '保存后旧请求不能覆盖新配置或重绘失效的列表',
        !second.querySelector('[data-action=add-discovered-model]') &&
          isCurrent(idA) &&
          !action(second, 'fetch-models').disabled &&
          a.settings.chat_models.length === 3 &&
          a.settings.default_model_choice === idA
      );
      await fix('models-delay', { connection: connB, milliseconds: 0 });
      await a.load('history-2');
      const customTaskIDs = [];
      for (const [id, connection, model, url] of [
        [idA, connA, 'shared-chat', urlA],
        [idSmall, connA, 'compact-chat', urlA],
        [idB, connB, 'shared-chat', urlB]
      ]) {
        a.setChatModel(id);
        await a.send('离线验证选择器模型路由 ' + id);
        const task = a.active;
        customTaskIDs.push(task);
        const state = await fix('state'),
          request = state.requests
            .filter((r) => r.method === 'POST' && r.path.endsWith('/tasks'))
            .at(-1).body,
          rolesUsed = state.task_roles[task];
        check(
          '候选 ' + id + ' 使用对应连接和容量，未泄漏凭据',
          request.model_choice === id &&
            request.model === model &&
            request.model_connection === connection &&
            rolesUsed.main.id === connection &&
            rolesUsed.main.base_url === url &&
            rolesUsed.main.model === model &&
            rolesUsed.main.context_window === 1000000 &&
            rolesUsed.main.max_output_tokens === 32000 &&
            !('memory' in rolesUsed) &&
            !('key' in rolesUsed.main)
        );
        await fix('emit', { tid: task, kind: 'completed' });
        await wait(() => !a.active, '本地测试回合完成');
      }
      a.setChatModel(idB);
      await a.newConversation();
      check(
        '同名模型切换服务不改变新聊天的默认连接',
        isCurrent(idA) && a.selectedModelChoice().connection === connA
      );
      await a.load('history-2');
      check(
        '旧会话保留同名模型的原服务',
        isCurrent(idB) && a.selectedModelChoice().connection === connB
      );
      const taskCountBeforeMismatch = Object.keys(
        (await fix('state')).task_roles
      ).length;
      let mismatchRejected = false;
      try {
        await a.api(a.path('/conversations/history-2/tasks'), 'POST', {
          question: '离线校验连接错配',
          request_id: 'fixture-mismatched-connection',
          model_choice: idB,
          model: 'shared-chat',
          model_connection: connA,
          scope: { mode: 'all' }
        });
      } catch {
        mismatchRejected = true;
      }
      check(
        '提交连接与候选不一致时拒绝且不创建任务',
        mismatchRejected &&
          Object.keys((await fix('state')).task_roles).length ===
            taskCountBeforeMismatch
      );
      chipAction(rowFor(idB), 'remove').click();
      await wait(() => !rowFor(idB), '移除跨服务同名模型');
      const recorded = await a.taskDetail('history-2', customTaskIDs[2], true);
      check(
        '删除当前模型明确提示切回默认服务，历史仍保留原记录',
        !!a.uiError &&
          isCurrent(idA) &&
          a.selectedModelChoice().connection === connA &&
          recorded.model === 'shared-chat' &&
          (await fix('state')).task_roles[customTaskIDs[2]].main.id === connB
      );
    };
    const checkLegacySettings = async () => {
      for (const panel of settingsRoot.querySelectorAll(
        ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
      ))
        panel.open = true;
      const current = settingsRoot.querySelector('[data-current-chat-model]');
      const save = settingsRoot.querySelector(
        '[data-action="save-model-settings"]'
      );
      const originalRoles = JSON.parse(JSON.stringify(a.settings.roles));
      const originalAuxiliaryRolesPreserved = () =>
        ['memory', 'rerank', 'embedding'].every(
          (role) =>
            a.settings.roles[role].connection ===
              originalRoles[role].connection &&
            a.settings.roles[role].model === originalRoles[role].model &&
            !!a.settings.roles[role].follow_main ===
              !!originalRoles[role].follow_main
        );
      const shown = (node) => {
        if (!node || node.closest('[hidden]')) return false;
        for (
          let parent = node.parentElement;
          parent;
          parent = parent.parentElement
        ) {
          if (
            parent.localName === 'details' &&
            !parent.open &&
            !parent.querySelector(':scope > summary')?.contains(node)
          )
            return false;
        }
        return [...node.getClientRects()].some(
          (r) => r.width > 0 && r.height > 0
        );
      };
      const rowForID = (id) =>
        settingsRoot.querySelector('[data-chat-model-id="' + id + '"]');
      const draftModelRow = (connection, model) =>
        [...settingsRoot.querySelectorAll('[data-chat-model-id]')].find(
          (row) =>
            row.querySelector('[data-field="connection"]')?.value ===
              connection &&
            row.querySelector('[data-field="model"]')?.value === model
        );
      const defaultButton = (id) =>
        rowForID(id)?.querySelector('[data-action="default-chat-model"]');
      const modelRequests = async () =>
        (await fix('state')).requests.filter((r) =>
          r.path.endsWith('/settings/models')
        );
      const saveRequests = async () =>
        (await fix('state')).requests.filter(
          (r) => r.method === 'PUT' && r.path.endsWith('/settings')
        );
      check(
        '聊天模型仅一处配置默认值，没有重复主模型表单',
        !settingsRoot.querySelector('[data-role="main"]') &&
          !!defaultButton(choiceID(flash)) &&
          defaultButton(choiceID(flash)).checked &&
          !!current &&
          current.textContent.includes('Pro')
      );
      check(
        '高级用途默认收起且不出现 Memory 或查询扩词配置',
        ['rerank', 'embedding'].every((role) => {
          const node = settingsRoot.querySelector('[data-role="' + role + '"]');
          return (
            node &&
            !shown(node) &&
            node.closest('details') &&
            !node.closest('details').open
          );
        }) &&
          !settingsRoot.querySelector('[data-role="expansion"]') &&
          !settingsRoot.querySelector('[data-role="memory"]')
      );
      check(
        '历史压缩说明跟随本次主模型且旧 Memory 仍保存',
        settingsRoot.textContent.includes('历史压缩跟随本次主模型') &&
          !!a.settings.roles.memory &&
          !settingsRoot.querySelector('[data-action="test-memory"]')
      );
      check(
        '检索高级用途仍保留显式保存并测试入口',
        ['rerank', 'embedding'].every(
          (role) =>
            !!settingsRoot.querySelector('[data-action="test-' + role + '"]')
        )
      );
      const capacityRow = rowForID(choiceID(flash)),
        capacityDetails = capacityRow.querySelector('details');
      capacityDetails.open = true;
      check(
        '已收录模型显示官方自动容量且保留空白覆盖值',
        capacityRow.textContent.includes('自动匹配') &&
          capacityRow
            .querySelector('[data-field="context_window"]')
            .placeholder.includes('1,048,576') &&
          capacityRow.querySelector('[data-field="context_window"]').value ===
            '' &&
          capacityRow.querySelector('[data-field="max_output_tokens"]')
            .value === ''
      );
      settingsRoot.scrollTop +=
        capacityRow.getBoundingClientRect().top -
        settingsRoot.getBoundingClientRect().top -
        12;
      await sleep(100);
      await snapshot(win, settingsRoot, 'model-capabilities-unknown.png');
      const setCapacity = (node, field, value) => {
        const input = node.querySelector('[data-field="' + field + '"]');
        input.value = String(value);
        input.dispatchEvent(new win.Event('input', { bubbles: true }));
      };
      setCapacity(capacityRow, 'context_window', 1000000);
      setCapacity(capacityRow, 'max_output_tokens', 32000);
      for (const width of [320, 700]) {
        settingsRoot.style.width = width + 'px';
        await sleep(60);
        check(
          '模型高级能力控件宽度 ' + width + ' 不溢出',
          capacityRow.scrollWidth <= capacityRow.clientWidth + 1 &&
            [...capacityRow.querySelectorAll('input,select')].every(
              (input) =>
                input.getBoundingClientRect().right <=
                settingsRoot.getBoundingClientRect().right + 1
            )
        );
      }
      settingsRoot.style.width = '700px';
      capacityDetails.open = false;
      check(
        '打开设置不自动获取模型或测试模型',
        (await modelRequests()).length === 0 &&
          !(await fix('state')).requests.some((r) =>
            r.path.includes('/settings/test/')
          )
      );
      settingsRoot.scrollTop = 0;
      await sleep(100);
      await snapshot(win, settingsRoot, 'simple-settings.png');
      defaultButton(choiceID(pro)).click();
      await wait(
        () => defaultButton(choiceID(pro)).checked,
        '选择未保存的默认 Pro'
      );
      choose(flash);
      check(
        '当前提示实时同步且未保存默认选择不重置',
        current.isConnected &&
          current.textContent.includes('Flash') &&
          defaultButton(choiceID(pro)).checked &&
          a.settings.roles.main.model === flash
      );
      choose(pro);
      await a.load('history-2');
      check(
        '设置提示跟随聊天，默认草稿和 Memory 保持独立',
        current.textContent.includes('Flash') &&
          defaultButton(choiceID(pro)).checked &&
          a.settings.roles.memory.model === flash
      );
      await a.load(main);
      choose(flash);
      save.click();
      await wait(
        () => a.settings.roles.main.model === pro && !save.disabled,
        '保存默认主模型'
      );
      check(
        '保存新默认不覆盖已有聊天',
        a.selectedModel() === flash &&
          current.textContent.includes('Flash') &&
          a.settings.roles.memory.model === flash
      );
      await a.newConversation();
      check(
        '新建聊天使用保存的默认模型',
        a.selectedModel() === pro &&
          v.model.list.querySelector('[aria-checked="true"]')?.dataset
            .modelChoice === choiceID(pro)
      );
      await a.load(main);
      check('旧会话继续保留独立模型选择', a.selectedModel() === flash);
      defaultButton(choiceID(flash)).click();
      await wait(
        () => defaultButton(choiceID(flash)).checked,
        '恢复默认 Flash'
      );
      save.click();
      await wait(
        () => a.settings.roles.main.model === flash && !save.disabled,
        '保存恢复后的默认模型'
      );
      check(
        '改变默认和聊天模型未创建研究请求',
        (await number('task')) === beforeModelChecks
      );
      check('保存默认模型保留原有辅助配置', originalAuxiliaryRolesPreserved());
      await a.load('history-2');
      report.phase = 'simple-model-picker';
      const addConnection = settingsRoot.querySelector(
        '[data-action="add-connection"]'
      );
      async function makeConnection(preset) {
        const before = settingsRoot.querySelectorAll(
          '[data-connection-id]'
        ).length;
        if (addConnection.closest('details'))
          addConnection.closest('details').open = true;
        addConnection.click();
        await wait(
          () =>
            settingsRoot.querySelectorAll('[data-connection-id]').length ===
            before + 1,
          '新增服务连接'
        );
        const field = [
            ...settingsRoot.querySelectorAll('[data-connection-id]')
          ].at(-1),
          selector = field.querySelector('[data-field="preset"]');
        selector.value = preset;
        selector.dispatchEvent(new win.Event('change', { bubbles: true }));
        const expected =
          preset === 'openai'
            ? 'https://api.openai.com/v1'
            : preset === 'zhipu'
              ? 'https://open.bigmodel.cn/api/paas/v4'
              : 'https://api.siliconflow.cn/v1';
        await wait(
          () =>
            field
              .querySelector('[data-field="base_url"]')
              .value.replace(/\/$/, '') === expected,
          '服务预设自动填写地址'
        );
        check(
          '服务预设 ' + preset + ' 自动填地址和名称，常规只需 Key',
          !!field.querySelector('[data-field="name"]').value &&
            !shown(field.querySelector('[data-field="name"]')) &&
            !shown(field.querySelector('[data-field="base_url"]')) &&
            shown(field.querySelector('[data-field="api_key"]'))
        );
        const key = field.querySelector('[data-field="api_key"]');
        key.value = 'fixture-only-' + preset;
        key.dispatchEvent(new win.Event('input', { bubbles: true }));
        return field.dataset.connectionId;
      }
      const connA = await makeConnection('siliconflow'),
        connB = await makeConnection('zhipu');
      const connOpenAI = await makeConnection('openai');
      const openAICard = settingsRoot.querySelector(
        '[data-connection-id="' + connOpenAI + '"]'
      );
      check(
        'OpenAI 预设自动选择 Responses，协议选项放在高级设置',
        openAICard.querySelector('[data-field="api_protocol"]').value ===
          'responses' &&
          !shown(openAICard.querySelector('[data-field="api_protocol"]'))
      );
      const selectedProtocol = capacityRow.querySelector(
        '[data-field="api_protocol"]'
      );
      check(
        '模型可独立覆盖连接协议，默认继承',
        selectedProtocol.value === '' &&
          selectedProtocol.querySelector('option[value="responses"]')
      );
      selectedProtocol.value = 'responses';
      selectedProtocol.dispatchEvent(new win.Event('input', { bubbles: true }));
      check(
        '选择服务和填写 Key 不会自动联网获取模型',
        (await modelRequests()).length === 0
      );
      async function openPicker(role, connection) {
        if (role === 'chat')
          settingsRoot
            .querySelector('[data-action="choose-chat-models"]')
            .click();
        else {
          const field = settingsRoot.querySelector(
            '[data-role="' + role + '"]'
          );
          if (field.closest('details')) field.closest('details').open = true;
          field.querySelector('[data-action="choose-role-model"]').click();
        }
        const picker = await wait(
          () => {
            const node = settingsRoot.querySelector(
              '[data-picker-for="' + role + '"]'
            );
            return shown(node) && node;
          },
          '打开 ' + role + ' 模型选择器'
        );
        const selection = picker.querySelector('[data-field="connection"]');
        selection.value = connection;
        selection.dispatchEvent(new win.Event('change', { bubbles: true }));
        return picker;
      }
      async function fetchModels(picker) {
        const count = (await modelRequests()).length,
          button = picker.querySelector('[data-action="fetch-models"]');
        button.click();
        for (
          let i = 0;
          i < 100 && (await modelRequests()).length === count;
          i++
        )
          await sleep(40);
        await wait(
          () => picker.querySelector('[data-model-id]') && !button.disabled,
          '明确获取模型列表'
        );
        check(
          '每次明确获取模型才发一次发现请求',
          (await modelRequests()).length === count + 1
        );
      }
      const savesBeforeFetch = (await saveRequests()).length;
      let picker = await openPicker('chat', connA);
      check(
        '打开模型选择器不自动请求模型列表',
        (await modelRequests()).length === 0
      );
      await fetchModels(picker);
      const query = picker.querySelector('[data-field="model-search"]');
      query.value = 'compact';
      query.dispatchEvent(new win.Event('input', { bubbles: true }));
      await wait(
        () => !shown(picker.querySelector('[data-model-id="shared-chat"]')),
        '搜索过滤模型列表'
      );
      check(
        '搜索模型仅本地过滤且仍显示完整准确 ID',
        shown(picker.querySelector('[data-model-id="compact-chat"]')) &&
          (await modelRequests()).length === 1 &&
          picker.textContent.includes('compact-chat')
      );
      check(
        '搜索不匹配的行实际不占据显示空间',
        picker
          .querySelector('[data-model-id="shared-chat"]')
          .closest('label')
          .getBoundingClientRect().height === 0
      );
      query.value = '';
      query.dispatchEvent(new win.Event('input', { bubbles: true }));
      const selectModel = (box, id) => {
        const input = box.querySelector('[data-model-id="' + id + '"]');
        if (!input.checked) input.click();
      };
      selectModel(picker, 'shared-chat');
      selectModel(picker, 'compact-chat');
      settingsRoot.scrollTop +=
        picker.getBoundingClientRect().top -
        settingsRoot.getBoundingClientRect().top -
        12;
      await sleep(100);
      await snapshot(win, settingsRoot, 'model-picker.png');
      picker.querySelector('[data-action="apply-model-selection"]').click();
      await wait(
        () =>
          draftModelRow(connA, 'shared-chat') &&
          draftModelRow(connA, 'compact-chat'),
        '选择列表模型加入聊天'
      );
      const modelA = draftModelRow(connA, 'shared-chat'),
        modelSmall = draftModelRow(connA, 'compact-chat'),
        idA = modelA.dataset.chatModelId,
        idSmall = modelSmall.dataset.chatModelId;
      check(
        '勾选模型自动填精确 ID，无需手写或复制',
        modelA.querySelector('[data-field="model"]').value === 'shared-chat' &&
          modelSmall.querySelector('[data-field="model"]').value ===
            'compact-chat' &&
          !shown(modelA.querySelector('[data-field="model"]'))
      );
      picker = await openPicker('chat', connB);
      await fetchModels(picker);
      const genericSearch = picker.querySelector('[data-field="model-search"]');
      genericSearch.value = 'shared';
      genericSearch.dispatchEvent(new win.Event('input', { bubbles: true }));
      check(
        '通用模型列表在搜索后仍保留用途限制提示',
        picker.textContent.includes('服务商未标注模型用途') &&
          shown(picker.querySelector('[data-model-id="shared-chat"]')) &&
          !shown(picker.querySelector('[data-model-id="compact-chat"]'))
      );
      selectModel(picker, 'shared-chat');
      picker.querySelector('[data-action="apply-model-selection"]').click();
      await wait(
        () => draftModelRow(connB, 'shared-chat'),
        '另一服务添加同名模型'
      );
      const modelB = draftModelRow(connB, 'shared-chat'),
        idB = modelB.dataset.chatModelId;
      check(
        '获取和选择模型不自动保存配置或启动研究',
        (await saveRequests()).length === savesBeforeFetch &&
          (await number('task')) === beforeModelChecks
      );
      save.click();
      await wait(
        () => a.chatModelChoices().some((c) => c.id === idB) && !save.disabled,
        '保存选出的聊天模型'
      );
      const urlA = a.settings.connections.find((c) => c.id === connA).base_url,
        urlB = a.settings.connections.find((c) => c.id === connB).base_url;
      check(
        '保留旧连接 Key，新服务每条连接只保存一次',
        a.settings.connections
          .filter((c) => ['ds', 'sf', connA, connB].includes(c.id))
          .every((c) => c.has_key) &&
          settingsRoot.querySelector(
            '[data-connection-id="' + connA + '"] [data-field="api_key"]'
          ).value === ''
      );
      check(
        '多模型和跨服务同名模型均可区分',
        [idA, idSmall, idB].every((id) => v.model.buttons.has(id)) &&
          idA !== idB &&
          a.chatModelChoices().find((c) => c.id === idA).connection === connA &&
          a.chatModelChoices().find((c) => c.id === idB).connection === connB
      );
      await fix('models-delay', { connection: connB, milliseconds: 650 });
      picker = await openPicker('chat', connB);
      const pendingFetches = (await modelRequests()).length,
        pendingSaves = (await saveRequests()).length;
      picker.querySelector('[data-action="fetch-models"]').click();
      for (
        let i = 0;
        i < 100 && (await modelRequests()).length === pendingFetches;
        i++
      )
        await sleep(20);
      check(
        '延迟模型列表已发起且尚未完成',
        (await modelRequests()).length === pendingFetches + 1 &&
          picker.querySelector('[data-action="fetch-models"]').disabled
      );
      save.click();
      for (
        let i = 0;
        i < 100 && (await saveRequests()).length === pendingSaves;
        i++
      )
        await sleep(20);
      await wait(() => !save.disabled, '获取模型时仍可完成设置保存');
      await sleep(750);
      check(
        '保存时取消未完成列表，不让旧响应重新打开或填入模型',
        !shown(picker) &&
          !picker.querySelector('[data-model-id]') &&
          a.chatModelChoices().some((c) => c.id === idB) &&
          a.settings.roles.main.model === flash
      );
      await fix('models-delay', { connection: connB, milliseconds: 0 });
      a.setChatModel(idA);
      check(
        '设置当前模型同步候选名称和所用服务',
        current.title.includes('shared-chat') &&
          current.textContent.includes(
            a.settings.connections.find((c) => c.id === connA).name
          )
      );
      a.resizePanel(win, 320, false);
      a.render();
      check(
        '模型名称和服务提示不挤破窄侧栏',
        v.model.wrap.getBoundingClientRect().right <=
          v.send.getBoundingClientRect().left + 1 &&
          v.box.scrollWidth <= v.box.clientWidth + 1 &&
          v.feed.scrollWidth <= v.feed.clientWidth + 1
      );
      const customTaskIDs = [];
      for (const [id, connection, model, url] of [
        [idA, connA, 'shared-chat', urlA],
        [idSmall, connA, 'compact-chat', urlA],
        [idB, connB, 'shared-chat', urlB]
      ]) {
        a.setChatModel(id);
        await a.send('离线验证选择器模型路由 ' + id);
        const task = a.active;
        customTaskIDs.push(task);
        const state = await fix('state'),
          request = state.requests
            .filter((r) => r.method === 'POST' && r.path.endsWith('/tasks'))
            .at(-1).body,
          roles = state.task_roles[task];
        check(
          '选择器候选 ' + id + ' 使用对应连接和能力且无 Memory 调用',
          request.model_choice === id &&
            request.model === model &&
            request.model_connection === connection &&
            roles.main.id === connection &&
            roles.main.base_url === url &&
            roles.main.model === model &&
            roles.main.context_window === 1000000 &&
            roles.main.max_output_tokens === 32000 &&
            !('memory' in roles) &&
            !('key' in roles.main)
        );
        await fix('emit', { tid: task, kind: 'completed' });
        await wait(() => !a.active, '选择器离线回合完成');
      }
      a.setChatModel(idA);
      await a.load(main);
      choose(pro);
      await a.load('history-2');
      check(
        '跨服务商模型按会话恢复，模型 ID 相同也不混淆',
        a.selectedModelChoice().id === idA &&
          a.selectedModelChoice().connection === connA
      );
      a.modelChoice = undefined;
      a.model = undefined;
      a.restoreChatModel(a.conversation, a.messages);
      a.render();
      check(
        '恢复运行时按候选和连接标识选择模型',
        a.selectedModelChoice().id === idA &&
          a.selectedModelChoice().connection === connA
      );
      defaultButton(idB).click();
      await wait(() => defaultButton(idB).checked, '选择自定义默认模型');
      check(
        '默认单选只改配置草稿，不立即切换聊天',
        a.selectedModelChoice().id === idA &&
          a.settings.roles.main.model === flash
      );
      save.click();
      await wait(
        () => a.settings.roles.main.connection === connB && !save.disabled,
        '保存自定义默认模型'
      );
      check(
        '保存后 OpenAI 协议和 Key 保持绑定，模型协议覆盖可持久化',
        a.settings.connections.some(
          (c) =>
            c.id === connOpenAI && c.api_protocol === 'responses' && c.has_key
        ) &&
          a.settings.chat_models.find(
            (c) => c.connection === 'ds' && c.model === flash
          )?.api_protocol === 'responses'
      );
      check(
        '保存默认不覆盖另一服务上的当前聊天',
        a.selectedModelChoice().id === idA
      );
      await a.newConversation();
      check(
        '新聊天使用列表选定的默认服务和模型',
        a.selectedModelChoice().id === idB &&
          a.selectedModelChoice().connection === connB
      );
      await a.load('history-2');
      report.phase = 'picker-fallback';
      await fix('models-failure', { connection: connB });
      picker = await openPicker('chat', connB);
      const failedFetch = picker.querySelector('[data-action="fetch-models"]');
      failedFetch.click();
      await wait(
        () =>
          picker.textContent.includes('模拟模型列表不可用') &&
          !failedFetch.disabled,
        '显示模型获取失败'
      );
      const manual = settingsRoot.querySelector('[data-manual-model="chat"]');
      check(
        '模型列表失败保留原配置并提供折叠的手动后备',
        !!manual &&
          !manual.open &&
          a.chatModelChoices().some((c) => c.id === idA) &&
          a.settings.roles.main.connection === connB
      );
      manual.open = true;
      const manualConnection = manual.querySelector(
        '[data-field="connection"]'
      );
      manualConnection.value = connB;
      manualConnection.dispatchEvent(
        new win.Event('change', { bubbles: true })
      );
      manual.querySelector('[data-field="model"]').value = 'manual-chat';
      if (manual.querySelector('[data-field="name"]'))
        manual.querySelector('[data-field="name"]').value = 'Manual fallback';
      manual.querySelector('[data-action="add-chat-model"]').click();
      await wait(
        () => draftModelRow(connB, 'manual-chat'),
        '失败后的手动模型后备'
      );
      check(
        '手动后备也绑定明确服务，且不立即发请求',
        draftModelRow(connB, 'manual-chat').querySelector(
          '[data-field="connection"]'
        ).value === connB && !a.active
      );
      await fix('models-failure', { connection: connB, failed: false });
      report.phase = 'advanced-model-pickers';
      for (const [role, connection, model, kind] of [
        ['rerank', 'sf', 'fixture-rerank', 'rerank'],
        ['embedding', 'sf', 'fixture-embedding', 'embedding']
      ]) {
        picker = await openPicker(role, connection);
        await fetchModels(picker);
        selectModel(picker, model);
        picker.querySelector('[data-action="apply-model-selection"]').click();
        await wait(() => !shown(picker), '应用 ' + role + ' 模型选择');
        const request = (await modelRequests()).at(-1);
        check(
          '高级 ' + role + ' 通过对应类型列表选择模型',
          request.body.kind === kind &&
            request.body.connection.id === connection
        );
      }
      save.click();
      await wait(
        () =>
          a
            .chatModelChoices()
            .some((c) => c.model === 'manual-chat' && c.connection === connB) &&
          !save.disabled,
        '保存手动后备和高级用途'
      );
      check(
        '高级选择未破坏既有 Memory 精排和索引模型',
        originalAuxiliaryRolesPreserved()
      );
      modelA.querySelector('[data-action="remove-chat-model"]').click();
      await wait(() => !modelA.isConnected, '移除聊天候选');
      save.click();
      await wait(
        () => !a.chatModelChoices().some((c) => c.id === idA) && !save.disabled,
        '移除候选后保存'
      );
      check(
        '移除当前候选会明确回退，不误用同名模型连接',
        !!a.uiError &&
          a.selectedModelChoice().id === idB &&
          a.selectedModelChoice().connection === connB
      );
      const firstCustom = await a.taskDetail(
          'history-2',
          customTaskIDs[0],
          true
        ),
        originalModel = await a.taskDetail(main, tid, true);
      check(
        '改默认或移除候选不改写历史实际模型',
        firstCustom.model === 'shared-chat' && originalModel.model === pro
      );
      const taskCountBeforeMismatch = Object.keys(
        (await fix('state')).task_roles
      ).length;
      let mismatchRejected = false;
      try {
        await a.api(a.path('/conversations/history-2/tasks'), 'POST', {
          question: '离线校验连接错配',
          request_id: 'fixture-mismatched-connection',
          model_choice: idB,
          model: 'shared-chat',
          model_connection: connA,
          scope: { mode: 'all' }
        });
      } catch {
        mismatchRejected = true;
      }
      check(
        '提交连接与候选不一致时拒绝且不创建任务',
        mismatchRejected &&
          Object.keys((await fix('state')).task_roles).length ===
            taskCountBeforeMismatch
      );
      check(
        '模型列表与设置操作未调用模型生成或测试接口',
        !(await fix('state')).requests.some((r) =>
          r.path.includes('/settings/test/')
        )
      );
      report.phase = 'first-use-model-settings';
      const discoveriesBeforeFresh = (await modelRequests()).length;
      a.settings = await fix('fresh-settings');
      a.modelChoice = undefined;
      a.model = undefined;
      a.notice = '本地组件已连接';
      a.uiError = '';
      await a.newConversation();
      await a.renderSettings(win, settingsRoot);
      for (const panel of settingsRoot.querySelectorAll(
        ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
      ))
        panel.open = true;
      const freshCards = [
          ...settingsRoot.querySelectorAll('[data-connection-id]')
        ],
        freshCard = freshCards[0];
      check(
        '全新安装没有预设服务商连接或聊天模型',
        a.settings.configured === false &&
          a.settings.connections.length === 0 &&
          a.chatModelChoices().length === 0 &&
          settingsRoot.querySelectorAll('[data-chat-model-id]').length === 0 &&
          freshCards.length === 1 &&
          freshCard.querySelector('[data-field="preset"]').value === ''
      );
      check(
        '首次使用从中立的平台选择开始，Key 在选平台后启用',
        freshCard.querySelector('[data-field="api_key"]').disabled &&
          freshCard.querySelector('[data-field="base_url"]').value === '' &&
          !!settingsRoot.querySelector('[data-empty-chat-models]')
      );
      check(
        '未配置模型时禁止发送且展示首用页面不自动请求模型',
        v.send.disabled &&
          (await modelRequests()).length === discoveriesBeforeFresh
      );
      check(
        '首次使用不显示 Memory，精排和向量未替用户指定',
        !settingsRoot.querySelector('[data-role="memory"]') &&
          settingsRoot.textContent.includes('历史压缩跟随本次主模型') &&
          ['rerank', 'embedding'].every(
            (role) =>
              !a.settings.roles[role].connection &&
              !a.settings.roles[role].model &&
              settingsRoot
                .querySelector('[data-role="' + role + '"]')
                .textContent.includes('未配置')
          ) &&
          !settingsRoot.querySelector('[data-role="expansion"]')
      );
      settingsRoot.scrollTop = 0;
      await sleep(100);
      await snapshot(win, settingsRoot, 'first-use-settings.png');
      const freshConnection = freshCard.dataset.connectionId,
        freshPreset = freshCard.querySelector('[data-field="preset"]');
      freshPreset.value = 'custom';
      freshPreset.dispatchEvent(new win.Event('change', { bubbles: true }));
      await wait(
        () => !freshCard.querySelector('[data-field="api_key"]').disabled,
        '选择通用兼容平台'
      );
      const freshBase = freshCard.querySelector('[data-field="base_url"]'),
        freshKey = freshCard.querySelector('[data-field="api_key"]');
      freshBase.value = 'https://fixture-generic.example.invalid/v1';
      freshBase.dispatchEvent(new win.Event('input', { bubbles: true }));
      freshKey.value = 'fixture-first-use-key';
      freshKey.dispatchEvent(new win.Event('input', { bubbles: true }));
      const firstUseDiscoveryCount = (await modelRequests()).length;
      picker = await openPicker('chat', freshConnection);
      check(
        '首次选择平台和填写 Key 不自动获取或调用模型',
        (await modelRequests()).length === firstUseDiscoveryCount && !a.active
      );
      await fetchModels(picker);
      selectModel(picker, 'shared-chat');
      selectModel(picker, 'compact-chat');
      picker.querySelector('[data-action="apply-model-selection"]').click();
      await wait(
        () =>
          draftModelRow(freshConnection, 'shared-chat') &&
          draftModelRow(freshConnection, 'compact-chat'),
        '首用从模型列表选出聊天模型'
      );
      const firstChoice = draftModelRow(freshConnection, 'shared-chat').dataset
          .chatModelId,
        secondChoice = draftModelRow(freshConnection, 'compact-chat').dataset
          .chatModelId;
      defaultButton(firstChoice).click();
      await wait(
        () => defaultButton(firstChoice).checked,
        '首次设置默认聊天模型'
      );
      const freshSave = settingsRoot.querySelector(
        '[data-action="save-model-settings"]'
      );
      freshSave.click();
      await wait(
        () =>
          a.settings.configured === true &&
          a.chatModelChoices().some((c) => c.id === firstChoice) &&
          !freshSave.disabled,
        '只配置一个平台和聊天模型即可保存'
      );
      check(
        '首用只保存所选平台和精确模型，不补入默认服务商或模型',
        a.settings.connections.length === 1 &&
          a.settings.connections[0].id === freshConnection &&
          a.settings.connections[0].provider === 'openai_compatible' &&
          a.settings.connections[0].has_key &&
          a.chatModelChoices().length === 2 &&
          a
            .chatModelChoices()
            .every(
              (c) =>
                c.connection === freshConnection &&
                ['shared-chat', 'compact-chat'].includes(c.model)
            ) &&
          a.settings.roles.memory.follow_main === true &&
          !a.settings.roles.rerank.model &&
          !a.settings.roles.embedding.model
      );
      await a.newConversation();
      check(
        '首次配置后新聊天使用所选默认模型',
        a.selectedModelChoice().id === firstChoice
      );
      for (const [id, model] of [
        [firstChoice, 'shared-chat'],
        [secondChoice, 'compact-chat']
      ]) {
        a.setChatModel(id);
        await a.send('首用离线验证 ' + model);
        const task = a.active;
        const state = await fix('state'),
          roles = state.task_roles[task];
        check(
          '首用 ' + model + ' 的扩词跟随当前聊天且能力已发现',
          ['main', 'expansion'].every(
            (role) =>
              roles[role].id === freshConnection &&
              roles[role].model === model &&
              roles[role].context_window === 1000000
          ) &&
            !('memory' in roles) &&
            ['rerank', 'embedding'].every(
              (role) => !roles[role].id && !roles[role].model
            ) &&
            Object.values(roles).every((role) => !('key' in role))
        );
        await fix('emit', { tid: task, kind: 'completed' });
        await wait(() => !a.active, '首用离线回合完成');
      }
      await a.renderSettings(win, settingsRoot);
      for (const panel of settingsRoot.querySelectorAll(
        ':scope > .zra-service-settings,:scope > .zra-model-catalog,:scope > .zra-online-settings'
      ))
        panel.open = true;
      check(
        '重新打开仍保留自定义平台和能力，Key 不回显',
        settingsRoot.querySelectorAll('[data-connection-id]').length === 1 &&
          settingsRoot.querySelectorAll('[data-chat-model-id]').length === 2 &&
          settingsRoot.querySelector(
            '[data-connection-id] [data-field="preset"]'
          ).value === 'custom' &&
          settingsRoot.querySelector(
            '[data-connection-id] [data-field="api_key"]'
          ).value === '' &&
          !settingsRoot.querySelector('[data-role="memory"]') &&
          [
            ...settingsRoot.querySelectorAll(
              '[data-chat-model-id] [data-field="context_window"]'
            )
          ].every((input) => input.value === '1000000')
      );
      const knownCapacityRow = settingsRoot.querySelector(
        '[data-chat-model-id]'
      );
      knownCapacityRow.querySelector('details').open = true;
      settingsRoot.scrollTop +=
        knownCapacityRow.getBoundingClientRect().top -
        settingsRoot.getBoundingClientRect().top -
        12;
      await sleep(100);
      await snapshot(win, settingsRoot, 'model-capabilities-configured.png');
      knownCapacityRow.querySelector('details').open = false;
      settingsRoot.scrollTop = 0;
      await sleep(100);
      await snapshot(win, settingsRoot, 'configured-custom-models.png');
    };
    try {
      await a.renderSettings(win, settingsRoot);
      if (settingsRoot.querySelector('.zra-service-settings .zra-service-card'))
        await checkModelManager();
      else await checkLegacySettings();
    } finally {
      settingsRoot.remove();
      a.render();
    }
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
    try {
      report.pluginErrors = Services.console
        .getMessageArray()
        .map((e) => e.message || '')
        .filter(
          (s) => s.includes('screenshot.js') || s.includes('chat-view.js')
        )
        .slice(-6);
    } catch {
      /* Console diagnostics may be unavailable during shutdown. */
    }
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
