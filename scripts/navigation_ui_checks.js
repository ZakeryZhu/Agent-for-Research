/* exported startup, shutdown, install, uninstall */
/* Native interaction checks against synthetic data in a disposable profile. */
// Do not block Zotero from starting the application plugin when add-on order differs.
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
    report = { phase: 'init', checks: [] };
  function check(name, ok) {
    report.checks.push({ name, ok: !!ok });
    void IOUtils.writeUTF8(
      PathUtils.join(dir, 'progress.json'),
      JSON.stringify(report)
    );
    if (!ok) throw Error(name);
  }
  async function wait(fn, name) {
    for (let i = 0; i < 200; i++) {
      if (fn()) return;
      await sleep(50);
    }
    throw Error('Timeout ' + name);
  }
  async function click(el, w = win) {
    el.scrollIntoView({ block: 'nearest' });
    await sleep(40);
    const r = el.getBoundingClientRect();
    w.windowUtils.sendMouseEvent(
      'mousedown',
      r.x + r.width / 2,
      r.y + r.height / 2,
      0,
      1,
      0
    );
    w.windowUtils.sendMouseEvent(
      'mouseup',
      r.x + r.width / 2,
      r.y + r.height / 2,
      0,
      1,
      0
    );
    await sleep(100);
  }
  async function snapshot(v, name) {
    const r = v.box.getBoundingClientRect(),
      w = v.win,
      c = w.document.createElementNS('http://www.w3.org/1999/xhtml', 'canvas');
    c.width = r.width;
    c.height = r.height;
    c.getContext('2d').drawWindow(
      w,
      r.x + w.scrollX,
      r.y + w.scrollY,
      r.width,
      r.height,
      'white'
    );
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (x) =>
        x.charCodeAt(0)
      )
    );
  }
  try {
    await wait(() => Zotero.ZRA, 'plugin');
    const a = Zotero.ZRA;
    a.show(win);
    await a.connect(false);
    await a.load('history-1');
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'progress.json'),
      JSON.stringify({ phase: 'loaded' })
    );
    const v = a.views.get(win);
    win.resizeTo(1220, 900);
    a.resizePanel(win, 520, true);
    await sleep(300);
    report.phase = 'citation-popover';
    const row = v.items.get('11'),
      originalDetail = a.taskDetail.bind(a);
    const citationDetail = {
      references: Array.from({ length: 45 }, (_, i) => ({
        citation_number: i + 1,
        chunk_id: 'fixture-' + i,
        name: 'Citation ' + (i + 1),
        excerpt: ('Long reference excerpt ' + i + '. ').repeat(40)
      }))
    };
    a.taskDetail = async () => {
      await sleep(80);
      return citationDetail;
    };
    const link = v.el('a', 'Locate citation');
    link.href = '#';
    link.dataset.citationNumber = '22';
    row.body.append(link);
    v.jumpToMessage('11');
    await click(link);
    await wait(
      () => v.citationPopover.querySelector('.zra-source'),
      'citation target'
    );
    check(
      'Citation opens only its own source with accessible dismissal',
      v.citationPopover.querySelector('.zra-source').dataset.citationNumber ===
        '22' &&
        win.document.activeElement ===
          v.citationPopover.querySelector('.zra-citation-close')
    );
    await snapshot(v, 'citation-exact-target.png');
    v.closeCitation();
    link.dataset.citationNumber = '1';
    link.dataset.citationChunk = 'fixture-29';
    await click(link);
    await wait(
      () => v.citationPopover.querySelector('.zra-source'),
      'exact chunk'
    );
    check(
      'Exact chunk takes precedence over fallback number',
      v.citationPopover.querySelector('.zra-source').dataset.citationNumber ===
        '30'
    );
    await click(v.citationPopover.querySelector('.zra-citation-close'));
    check('Close dismisses citation card', v.citationPopover.hidden);
    a.taskDetail = originalDetail;
    link.remove();
    report.phase = 'navigation';
    a.messages = Array.from({ length: 80 }, (_, i) => ({
      id: 1000 + i,
      role: i % 2 ? 'assistant' : 'user',
      task_id: i % 2 ? 'fixture-task-' + i : null,
      text:
        (i % 2 ? '回答' : '问题') +
        ' ' +
        i +
        '：' +
        (i % 2
          ? '这是用于检验长回答定位的段落。'.repeat(110)
          : '这是对应用户问题的文字。'),
      timestamp: '2026-11-20T00:00:00Z',
      status: 'completed'
    }));
    a.render();
    await sleep(600);
    check(
      'Separate marker for every question and answer',
      v.navButtons.size === 80 &&
        v.navList.querySelectorAll('[data-role="user"]').length === 40 &&
        v.navList.querySelectorAll('[data-role="assistant"]').length === 40
    );
    check(
      'Old history is virtualized before jump',
      [...v.groups.values()].some((g) => g.parked)
    );
    for (const id of ['1000', '1001', '1040', '1079']) {
      const mark = v.navButtons.get(id);
      await click(mark);
      await sleep(150);
      const target = v.items.get(id),
        rect = target.article.getBoundingClientRect(),
        feed = v.feed.getBoundingClientRect();
      report.jump = {
        id,
        parkedGroup: !!target.group.parked,
        parkedBody: !!target.parked,
        rect: rect.toJSON(),
        feed: feed.toJSON(),
        active: v.activeNav,
        scrollTop: v.feed.scrollTop
      };
      check(
        'Marker jumps to restored message ' + id,
        !target.group.parked &&
          !target.parked &&
          rect.bottom > feed.top &&
          rect.top < feed.bottom &&
          v.activeNav === id
      );
    }
    v.jumpToMessage('1040');
    await sleep(150);
    const mark = v.navButtons.get('1040');
    mark.scrollIntoView({ block: 'nearest' });
    const b = mark.getBoundingClientRect();
    win.windowUtils.sendMouseEvent(
      'mousemove',
      b.x + b.width / 2,
      b.y + b.height / 2,
      0,
      0,
      0
    );
    await sleep(150);
    check(
      'Hover shows the corresponding question',
      !v.navPreview.hidden && v.navPreview.textContent.includes('问题 40：')
    );
    await snapshot(v, 'navigation-hover.png');
    v.hideMessagePreview();
    const latest = a.messages.at(-1);
    latest.status = 'running';
    latest.text = '正在生成的回答';
    a.render();
    const stable = v.navButtons.get(String(latest.id));
    latest.text += '，继续输出';
    a.render();
    check(
      'Streaming updates reuse markers',
      stable === v.navButtons.get(String(latest.id)) && v.navButtons.size === 80
    );
    latest.status = 'completed';
    a.render();
    a.resizePanel(win, 320, true);
    await sleep(250);
    check(
      'Narrow sidebar does not overflow',
      v.box.scrollWidth <= v.box.clientWidth + 1
    );
    await snapshot(v, 'navigation-narrow.png');
    a.expandFrom(win);
    await wait(() => a.expanded && a.views.get(a.expanded), 'expanded');
    const full = a.views.get(a.expanded);
    a.expanded.resizeTo(1000, 850);
    await sleep(250);
    await click(full.navButtons.get('1001'), a.expanded);
    check(
      'Expanded window navigation works',
      full.activeNav === '1001' && full.navButtons.size === 80
    );
    await snapshot(full, 'navigation-expanded.png');
    a.expandFrom(a.expanded);
    await sleep(150);
    await a.load('history-2');
    check(
      'Switch chat clears old markers',
      v.navButtons.size === 1 && !v.navButtons.has('1001')
    );
    await a.load('history-1');
    check(
      'Reopen chat restores question and answer markers',
      v.navButtons.size === 2 &&
        v.navButtons.has('10') &&
        v.navButtons.has('11')
    );
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
    await IOUtils.writeUTF8(
      PathUtils.join(dir, 'report.json'),
      JSON.stringify(report, null, 2)
    );
    try {
      await snapshot(Zotero.ZRA.views.get(win), 'failure.png');
    } catch {
      /* Best-effort cleanup of the isolated test profile. */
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
