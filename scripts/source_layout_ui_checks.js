/* exported startup, shutdown, install, uninstall */
// Verify real Gecko layout of multiline evidence cards in a disposable profile.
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
    report = { phase: 'source-layout', checks: [], geometry: [] };
  const frame = () =>
    new Promise((r) => {
      const timer = win.setTimeout(r, 100);
      win.requestAnimationFrame(() =>
        win.requestAnimationFrame(() => {
          win.clearTimeout(timer);
          r();
        })
      );
    });
  function check(name, ok, data) {
    report.checks.push({ name, ok: !!ok, data });
  }
  async function wait(fn) {
    for (let i = 0; i < 400; i++) {
      const r = fn();
      if (r) return r;
      await sleep(60);
    }
    throw Error('Plugin did not start');
  }
  async function screenshot(v, name) {
    const b = v.box.getBoundingClientRect(),
      c = win.document.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'canvas'
      );
    c.width = Math.ceil(b.width);
    c.height = Math.ceil(b.height);
    c.getContext('2d').drawWindow(win, b.x, b.y, c.width, c.height, 'white');
    await IOUtils.write(
      PathUtils.join(dir, name),
      Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), (c) =>
        c.charCodeAt(0)
      )
    );
  }
  try {
    const a = await wait(() => Zotero.ZRA);
    win.resizeTo(1500, 950);
    await sleep(250);
    await a.connect(false);
    await a.load('history-1');
    a.show(win);
    const v = a.views.get(win);
    const title =
      '从句子图到篇章图——基于抽象语义表示的篇章级共指标注体系设计 (Discourse-Level Anaphora Annotation System Based on Abstract Semantic Representation)';
    const excerpt =
      '摘要篇章共指体现篇章概念的动态转移，成为近年研究热点。本文在梳理共指理论研究的基础上，综述了相关语料库及解析方法，发现共指语料库仍存在以下两个问题：共指关系标注粗疏与基本不考虑整句语义表示的融合。本文以句子级语义标注体系为基础构建篇章共指体系，提供新的框架和数据资源。';
    const refs = [
      {
        name: title,
        short: title,
        pages: [1],
        zotero: { attachment_key: 'SYNTHETIC', library_id: 1, page_index: 0 },
        excerpt
      },
      {
        name: title,
        short: title,
        pages: [2],
        url: 'https://example.invalid/paper',
        excerpt: excerpt + ' ' + excerpt
      },
      { name: title, short: title, pages: [3], excerpt },
      {
        name: 'Unbroken_' + 'ResearchEvidence'.repeat(15),
        pages: [4],
        zotero: { attachment_key: 'SYNTHETIC', library_id: 1, page_index: 3 },
        excerpt
      },
      {
        name: '短标题',
        pages: [5],
        zotero: { attachment_key: 'SYNTHETIC', library_id: 1, page_index: 4 },
        excerpt
      }
    ];
    const originalNodes = [...v.flow.childNodes];
    const article = a.el(
        win.document,
        'article',
        undefined,
        'zra-message assistant'
      ),
      panel = v.detailPanel(
        {
          status: 'completed',
          scope: { total: 1, text_pending: 0, vector_pending: 0 },
          references: refs
        },
        null,
        'history-1',
        'source-layout'
      );
    article.append(panel);
    v.flow.replaceChildren(article);
    v.follow = false;
    for (const width of [320, 420, 640]) {
      const mount = a.attached.get(win).pane;
      mount.style.width = width + 'px';
      for (const font of [14, 17, 19, 22, 25]) {
        a.setChatFont(font);
        await frame();
        v.feed.scrollTop = 0;
        const cards = [...panel.querySelectorAll('.zra-source')];
        const rows = cards.map((card, i) => {
          const header = card.firstElementChild,
            p = card.querySelector('p'),
            h = header.getBoundingClientRect(),
            body = p.getBoundingClientRect(),
            range = win.document.createRange();
          range.selectNodeContents(header);
          const ink = range.getBoundingClientRect(),
            cs = win.getComputedStyle(header),
            box = card.getBoundingClientRect();
          return {
            i,
            isButton: header.localName === 'button',
            header: { top: h.top, bottom: h.bottom, height: h.height },
            ink: { top: ink.top, bottom: ink.bottom, height: ink.height },
            body: { top: body.top, bottom: body.bottom },
            card: { top: box.top, bottom: box.bottom },
            css: {
              maxHeight: cs.maxHeight,
              height: cs.height,
              display: cs.display,
              lineHeight: cs.lineHeight,
              whiteSpace: cs.whiteSpace
            },
            client: card.clientWidth,
            scroll: card.scrollWidth
          };
        });
        report.geometry.push({ width, font, rows });
        check(
          `${width}px/${font}px titles and excerpts do not overlap`,
          rows.every((r) => r.ink.bottom <= r.body.top - 1),
          rows.map((r) => ({ i: r.i, gap: r.body.top - r.ink.bottom }))
        );
        check(
          `${width}px/${font}px titles are contained in their layout boxes`,
          rows
            .filter((r) => r.isButton)
            .every(
              (r) =>
                r.ink.top >= r.header.top - 1 &&
                r.ink.bottom <= r.header.bottom + 1
            )
        );
        check(
          `${width}px/${font}px cards do not overlap each other`,
          rows.every((r, i) => !i || r.card.top >= rows[i - 1].card.bottom + 1)
        );
        check(
          `${width}px/${font}px long and unbroken titles fit card width`,
          rows.every((r) => r.scroll <= r.client + 1)
        );
        if (font === 17) await screenshot(v, `sources-${width}.png`);
      }
    }
    let clicked = null;
    const original = a.openSource;
    a.openSource = async (value) => {
      clicked = value;
    };
    panel.querySelector('.zra-source-link').click();
    await sleep(50);
    check(
      'PDF source click preserves the original source locator',
      clicked?.attachment_key === 'SYNTHETIC' && clicked.page_index === 0
    );
    a.openSource = original;
    // Exercise the user's actual source disclosure, including reopen after resize.
    v.flow.replaceChildren(...originalNodes);
    const row = v.items.get('11'),
      originalDetail = a.taskDetail;
    a.taskDetail = async () => ({
      status: 'completed',
      scope: { total: 1, text_pending: 0, vector_pending: 0 },
      references: refs
    });
    v.restoreBody(row);
    const citation = v.el('a', '〔1〕');
    citation.href = '#zra-cite-1';
    citation.dataset.citationNumber = '1';
    row.body.append(citation);
    for (const width of [320, 640, 420]) {
      a.attached.get(win).pane.style.width = width + 'px';
      await v.showCitation(row, citation, true);
      await wait(() => !v.citationPopover.hidden);
      await frame();
      const fits = [...v.citationPopover.querySelectorAll('.zra-source')].every(
        (card) => {
          const r = win.document.createRange();
          r.selectNodeContents(card.firstElementChild);
          return (
            r.getBoundingClientRect().bottom <=
            card.querySelector('p').getBoundingClientRect().top - 1
          );
        }
      );
      check(
        `Source disclosure reopened at ${width}px preserves text separation`,
        fits
      );
      v.closeCitation();
      await wait(() => v.citationPopover.hidden);
    }
    a.taskDetail = originalDetail;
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
