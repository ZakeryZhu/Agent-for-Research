/* exported startup, shutdown, install, uninstall */
// Native UI regression: disposable profile, synthetic credentials, no model calls.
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
  const report = { phase: 'settings', checks: [], geometry: {} };
  function check(name, yes, data) {
    report.checks.push({ name, ok: !!yes, data });
    if (!yes) throw Error(name + ' ' + JSON.stringify(data || ''));
  }
  async function wait(fn, label) {
    const end = Date.now() + 30000;
    while (Date.now() < end) {
      const v = fn();
      if (v) return v;
      await sleep(100);
    }
    throw Error('Timeout: ' + label);
  }
  async function fix(path, body) {
    const r = await win.fetch(env.get('ZRA_UI_FIXTURE') + '/fixture/' + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined
    });
    return await r.json();
  }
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
    canvas.width = Math.ceil(b.width);
    canvas.height = Math.ceil(b.height);
    canvas
      .getContext('2d')
      .drawWindow(
        w,
        b.x + w.scrollX,
        b.y + w.scrollY,
        canvas.width,
        canvas.height,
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
  try {
    const a = await wait(() => Zotero.ZRA, 'plugin');
    win.resizeTo(1140, 860);
    await sleep(200);
    await a.connect(false);
    const root = a.el(win.document, 'section');
    root.style.cssText =
      'position:fixed;left:20px;top:20px;width:700px;height:650px;overflow:auto;background:white;z-index:2147483647;padding:14px;';
    win.document.documentElement.append(root);
    const skill = () => root.querySelector('.zra-review-settings');
    const toggle = () => skill()?.querySelector('input[role="switch"]');
    const reopen = async () => {
      a.settings = await a.api(a.path('/settings'));
      await a.renderSettings(win, root);
      root.querySelector('#zra-tab-skills').click();
      await wait(
        () => !skill()?.closest('[role=tabpanel]').hidden,
        'skills tab'
      );
    };
    await reopen();
    check(
      '可选 skill 默认可用且启用',
      skill()?.querySelector('h3')?.textContent === '文献综述写作' &&
        toggle()?.checked &&
        !toggle().disabled
    );
    toggle().checked = false;
    toggle().dispatchEvent(new win.Event('change', { bubbles: true }));
    await wait(
      () => !toggle().disabled && a.settings.review_skill.enabled === false,
      'save-off'
    );
    await reopen();
    check(
      '关闭 skill 后重开设置仍关闭',
      !toggle().checked && !toggle().disabled
    );
    toggle().checked = true;
    toggle().dispatchEvent(new win.Event('change', { bubbles: true }));
    await wait(
      () => !toggle().disabled && a.settings.review_skill.enabled === true,
      'save-on'
    );
    await reopen();
    check('重新启用 skill 并持久化', toggle().checked && !toggle().disabled);
    for (const width of [320, 700]) {
      root.style.width = width + 'px';
      await sleep(150);
      root.scrollTop +=
        skill().getBoundingClientRect().top -
        root.getBoundingClientRect().top -
        12;
      await sleep(120);
      const box = skill();
      report.geometry['settings-' + width] = {
        scroll: root.scrollWidth,
        client: root.clientWidth,
        skillScroll: box.scrollWidth,
        skillClient: box.clientWidth
      };
      check(
        '设置 ' + width + 'px 无横向溢出',
        root.scrollWidth <= root.clientWidth + 1 &&
          box.scrollWidth <= box.clientWidth + 1,
        report.geometry['settings-' + width]
      );
      await snapshot(win, root, 'review-settings-' + width + '.png');
    }
    await fix('review-skill-available', { available: false });
    await reopen();
    check(
      '技能文件不可用时禁用入口并明确说明',
      toggle().disabled &&
        skill().title.includes('技能文件已移除') &&
        toggle().getAttribute('aria-description') === skill().title
    );
    await fix('review-skill-available', { available: null });
    await reopen();
    check('技能重新可用后恢复设置入口', !toggle().disabled && toggle().checked);
    root.remove();
    report.phase = 'citations';
    await fix('review-citations', {});
    a.show(win);
    await a.load('history-1');
    const v = a.views.get(win);
    a.resizePanel(win, 320, false);
    v.resizeInput();
    const originalSend = a.send,
      originalTinyfish = a.settings.tinyfish;
    const sent = [];
    const pressed = () =>
      v.onlineSearch.getAttribute('aria-pressed') === 'true';
    try {
      a.settings.tinyfish = { ...(originalTinyfish || {}), has_key: true };
      v.renderComposer();
      check('联网检索初始关闭', !pressed());
      v.onlineSearch.click();
      await wait(pressed, 'web search on');
      check('手动开启后保存开关', pressed() && a.webSearchEnabled());
      a.send = async (text, online) => {
        sent.push(online);
      };
      v.input.value = 'synthetic send';
      v.send.click();
      await wait(() => sent.length === 1, 'first-online-submit');
      await sleep(30);
      check('发送一次后仍保持开启', sent[0] === true && pressed());
      v.send.click();
      await wait(() => sent.length === 2, 'second-online-submit');
      await sleep(30);
      check('连续发送仍使用联网且保持开启', sent[1] === true && pressed());
      await a.load('history-2');
      check('其他聊天默认关闭联网', !pressed());
      await a.load('history-1');
      check('回到原聊天恢复联网选择', pressed());
      a.settings.tinyfish = { has_key: false };
      v.renderComposer();
      check(
        '密钥暂不可用时仍保留选择，联网可用性取决于浏览器',
        a.webSearchEnabled() && pressed() === a.browserSessions.length > 0
      );
      a.settings.tinyfish = { has_key: true };
      v.renderComposer();
      v.onlineSearch.click();
      await wait(() => !pressed(), 'web search off');
      v.send.click();
      await wait(() => sent.length === 3, 'offline-submit');
      await sleep(30);
      check(
        '再次点击才关闭且发送不联网',
        !pressed() && sent[2] === false && !a.webSearchEnabled()
      );
    } finally {
      a.send = originalSend;
      a.settings.tinyfish = originalTinyfish;
      v.renderComposer();
    }
    const row = await wait(() => v.items.get('11'), 'saved-review');
    await wait(
      () => row.body.querySelectorAll('[data-citation-number]').length === 3,
      'citation-markers'
    );
    const links = [...row.body.querySelectorAll('[data-citation-number]')];
    check(
      '同一文献不同片段显示同一作者年份',
      links[0].textContent === '测试甲，2026' &&
        links[1].textContent === '测试甲，2026'
    );
    check(
      '安全 HTML 保留每处引用的准确片段',
      links[0].dataset.citationChunk === 'doc_0123456789abcdef_chunk_0001' &&
        links[1].dataset.citationChunk === 'doc_0123456789abcdef_chunk_0002'
    );
    check(
      '在线文献显示作者年份并保留来源身份',
      links[2].textContent === 'Test Author，2025' &&
        links[2].dataset.citationNumber === '2'
    );
    check(
      '正文与文献表没有裸数字编号',
      !row.body.textContent.includes('[1]') &&
        !row.body.textContent.includes('[2]')
    );
    links[1].click();
    await wait(
      () => v.citationPopover.querySelector('[data-chunk-id]'),
      'citation-details'
    );
    check(
      '点击第二处引用显示第二个片段而非第一个',
      v.citationPopover.querySelectorAll('.zra-source').length === 1 &&
        v.citationPopover.querySelector('[data-chunk-id]').dataset.chunkId ===
          'doc_0123456789abcdef_chunk_0002'
    );
    let opened = null;
    const oldOpen = a.openSource;
    try {
      a.openSource = async (source) => {
        opened = source;
      };
      v.citationPopover.querySelector('.zra-source-link').click();
      await wait(() => opened, 'source-callback');
      check('第二个片段保留 PDF 第3页定位', opened.pages[0] === 3);
    } finally {
      a.openSource = oldOpen;
    }
    let online = null;
    const launch = Zotero.launchURL;
    // Opening details updates the body projection; resolve the live anchor.
    try {
      Zotero.launchURL = (url) => {
        online = url;
      };
      row.body.querySelectorAll('[data-citation-number]')[2].click();
      await wait(
        () => v.citationPopover.querySelector('[data-citation-number="2"]'),
        'online-source'
      );
      v.citationPopover.querySelector('.zra-source-link').click();
      await wait(() => online, 'online-link');
      check(
        '在线来源仍可打开原始网址',
        online === 'https://example.invalid/review-source'
      );
    } finally {
      Zotero.launchURL = launch;
    }
    v.closeCitation();
    report.phase = 'incomplete-answer';
    const originalBody = row.body.textContent,
      originalTimestamp = row.stamp.textContent;
    const savedStatus = async (status) => {
      const result = await fix('review-status', { status });
      // Mirror the cache invalidation of a real task's terminal event after
      // changing the synthetic saved status, without opening an SSE task.
      a.detailReads.delete('history-1/t-saved');
      for (const view of a.views.values()) view.details.delete('t-saved');
      await a.load('history-1');
      return result;
    };
    const failed = await savedStatus('budget_exhausted');
    let partial = await wait(
      () =>
        v.items.get('11')?.incomplete &&
        !v.items.get('11').incomplete.hidden &&
        v.items.get('11'),
      'time-limit-notice'
    );
    check(
      '时间上限后的保存回答显示未完成提示',
      partial.incomplete.textContent === failed.notice &&
        failed.notice.includes('任务执行时间已用完')
    );
    check(
      '未完成提示独立显示于正文下方',
      partial.body.nextElementSibling === partial.incomplete &&
        partial.incomplete.getBoundingClientRect().top >=
          partial.body.getBoundingClientRect().bottom - 1
    );
    check(
      '提示不改写已保存正文和消息时间',
      partial.body.textContent === originalBody &&
        partial.stamp.textContent === originalTimestamp &&
        !partial.body.textContent.includes('本次回答尚未完成')
    );
    check('用户消息不显示未完成提示', v.items.get('10').incomplete.hidden);
    await a.load('history-2');
    await a.load('history-1');
    partial = await wait(
      () =>
        v.items.get('11')?.incomplete &&
        !v.items.get('11').incomplete.hidden &&
        v.items.get('11'),
      'reopened-time-limit'
    );
    check(
      '关闭再打开聊天保留未完成提示及正文',
      partial.incomplete.textContent === failed.notice &&
        partial.body.textContent === originalBody
    );
    await savedStatus('completed');
    partial = v.items.get('11');
    check(
      '正常完成回答清除未完成提示',
      partial.incomplete.hidden && !partial.incomplete.textContent
    );
    // Exercise the same item update used by streaming without creating a task
    // or opening a real SSE request. Even a stale notice must remain hidden.
    v.updateItem(partial, {
      ...partial.message,
      status: 'running',
      incomplete_notice: failed.notice
    });
    check(
      '正在输出的回答不显示过期未完成提示',
      partial.incomplete.hidden && !partial.incomplete.textContent
    );
    await savedStatus('budget_exhausted');
    partial = await wait(
      () =>
        v.items.get('11')?.incomplete &&
        !v.items.get('11').incomplete.hidden &&
        v.items.get('11'),
      'restored-time-limit'
    );
    const checkLayout = (view, label) => {
      const box = view.box,
        feed = view.feed;
      report.geometry[label] = {
        width: box.getBoundingClientRect().width,
        scroll: box.scrollWidth,
        client: box.clientWidth,
        feedScroll: feed.scrollWidth,
        feedClient: feed.clientWidth
      };
      check(
        label + ' 引用与详情无横向溢出',
        box.scrollWidth <= box.clientWidth + 1 &&
          feed.scrollWidth <= feed.clientWidth + 1,
        report.geometry[label]
      );
    };
    checkLayout(v, 'sidebar-320');
    v.feed.scrollTop = 0;
    report.sidebar = await snapshot(
      win,
      v.box,
      'review-time-limit-sidebar-320.png'
    );
    a.expandFrom(win);
    const big = await wait(
      () => a.expanded && a.views.get(a.expanded) && a.expanded,
      'expanded'
    );
    const vb = a.views.get(big);
    big.resizeTo(720, 800);
    await sleep(200);
    big.resizeTo(
      big.outerWidth + 700 - vb.box.getBoundingClientRect().width,
      800
    );
    await sleep(200);
    vb.resizeInput();
    await wait(
      () =>
        vb.items.get('11')?.body.querySelectorAll('[data-citation-number]')
          .length === 3,
      'expanded-citations'
    );
    const br = vb.items.get('11');
    br.body.querySelector('[data-citation-number]').click();
    await wait(
      () => vb.citationPopover.querySelector('.zra-source'),
      'expanded-details'
    );
    check(
      '展开窗口同样显示已保存的未完成提示',
      !br.incomplete.hidden && br.incomplete.textContent === failed.notice
    );
    check(
      '来源卡片不重复显示过程状态',
      !vb.citationPopover.textContent.includes('达到时间上限')
    );
    vb.closeCitation();
    checkLayout(vb, 'expanded-700');
    check(
      '展开窗口约700px',
      Math.abs(vb.box.getBoundingClientRect().width - 700) < 2,
      vb.box.getBoundingClientRect().width
    );
    vb.feed.scrollTop = 0;
    report.expanded = await snapshot(
      big,
      vb.box,
      'review-time-limit-expanded-700.png'
    );
    // Optional local history replay; projections contain no model settings or
    // credentials. This runs only inside the verified disposable test profile.
    const replayPath = env.get('ZRA_CITATION_REPLAY');
    if (replayPath) {
      report.phase = 'followup-replay';
      const messages = JSON.parse(await IOUtils.readUTF8(replayPath));
      let turns = 0,
        bibliographyTurns = 0;
      for (let index = 0; index < messages.length; index++) {
        const current = messages[index];
        if (current.role !== 'assistant') continue;
        a.conversation = 'local-replay-' + index;
        a.messages = messages.slice(0, index + 1);
        a.active = null;
        a.render();
        const row = await wait(
          () => vb.items.get(String(current.id)),
          'replay-answer-' + index
        );
        await wait(
          () => row.body.textContent.length > 100,
          'replay-body-' + index
        );
        check(
          '追问 ' + ++turns + ' 正文不泄漏内部编号或联网候选表',
          !/〔网\d+〕|〔〔|doc_[a-f0-9]{16}_chunk_\d+|联网检索结果/.test(
            row.body.textContent
          )
        );
        if (
          /^#{1,6}\s+参考文献\s*$/m.test(current.text || '') ||
          current.expectBibliography
        ) {
          bibliographyTurns++;
          const headings = [...row.body.querySelectorAll('h1,h2,h3,h4')].filter(
            (h) => h.textContent === '参考文献'
          );
          check('修改综述后只保留一份原有文献表', headings.length === 1);
          headings[0].scrollIntoView({ block: 'start' });
          await sleep(120);
          report.followupBibliography = await snapshot(
            big,
            vb.box,
            'followup-bibliography-700.png'
          );
        }
        if (index === messages.length - 1) {
          const items = row.body.querySelectorAll('ol>li');
          check(
            '最后一次合并请求保留77条连续条目',
            items.length === 77,
            items.length
          );
          check('最后清单没有分类标题', !row.body.querySelector('h1,h2,h3,h4'));
          const oldCopy = a.copyText;
          let copied;
          try {
            a.copyText = (value) => {
              copied = value;
            };
            row.article.querySelector('button[aria-label="复制"]').click();
            await wait(() => copied !== undefined, 'replay-copy');
            check(
              '复制得到同一份清洁文献清单',
              copied === current.text && !/〔网\d+〕|联网检索结果/.test(copied)
            );
          } finally {
            a.copyText = oldCopy;
          }
          items[0].scrollIntoView({ block: 'start' });
          await sleep(120);
          report.followupMerged = await snapshot(
            big,
            vb.box,
            'followup-merged-700.png'
          );
          checkLayout(vb, 'followup-expanded-700');
        }
      }
      check(
        '至少一轮检验参考文献标题',
        bibliographyTurns > 0,
        bibliographyTurns
      );
      check('完整覆盖连续七轮真实追问', turns === 7, turns);
    }
    const state = await fix('state');
    check(
      '设置、引用和展开均未发起研究任务',
      state.requests.filter(
        (r) => r.method === 'POST' && r.path.endsWith('/tasks')
      ).length === 0
    );
    check(
      '开关仅保存布尔配置',
      state.requests.filter((r) => r.path.endsWith('/settings/review-skill'))
        .length === 2 &&
        state.requests
          .filter((r) => r.path.endsWith('/settings/review-skill'))
          .every((r) => Object.keys(r.body).join(',') === 'enabled')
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
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
