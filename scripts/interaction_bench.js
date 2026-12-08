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
  const w = Zotero.getMainWindow(),
    sleep = (ms) => new Promise((r) => w.setTimeout(r, ms));
  const frame = () => new Promise((r) => w.requestAnimationFrame(r));
  const report = { phase: 'starting', checks: [] };
  const trace = !!env.get('ZRA_UI_TRACE');
  report.spikes = [];
  function stats(ns) {
    const v = ns.slice().sort((a, b) => a - b);
    return {
      n: v.length,
      p50: v[Math.floor(v.length * 0.5)],
      p95: v[Math.floor(v.length * 0.95)],
      max: v.at(-1)
    };
  }
  async function wait(f) {
    for (let i = 0; i < 200; i++) {
      if (f()) return;
      await sleep(40);
    }
    throw Error('timed out');
  }
  try {
    await wait(() => Zotero.ZRA?.attached.has(w));
    const app = Zotero.ZRA;
    w.resizeTo(1500, 900);
    const pdf = await Zotero.Attachments.importFromFile({
      file: dir + '/source.pdf'
    });
    const reader = await Zotero.Reader.open(pdf.id);
    await reader?._initPromise;
    await sleep(1300);
    app.show(w);
    await app.connect(false);
    app.resizePanel(w, 509, false);
    const v = app.views.get(w),
      unit = '作者讨论文学叙事与方法，结合段落说明原文。';
    const shape = JSON.parse(await IOUtils.readUTF8(dir + '/shape.json'));
    const messages = shape.map((s, i) => {
      const parts = s.paragraphs.map((n) =>
        unit.repeat(Math.ceil(n / unit.length)).slice(0, n)
      );
      return {
        id: 1000 + i,
        role: s.role,
        text: parts.join('\n'),
        html:
          s.role === 'assistant'
            ? parts.map((t) => '<p>' + t + '</p>').join('')
            : '',
        timestamp: '2026-11-07T00:00:00Z',
        status: 'completed'
      };
    });
    const now = () => w.performance.now();
    if (trace) {
      report.timeOrigin = w.performance.timeOrigin;
      await Services.profiler.StartProfiler(
        2000000,
        1,
        ['js', 'stackwalk', 'cpu'],
        ['GeckoMain', 'Compositor', 'Renderer']
      );
    }
    function timed(label, begin, array) {
      const end = now();
      array.push(end - begin);
      if (end - begin >= 50)
        report.spikes.push({
          label,
          begin: w.performance.timeOrigin + begin,
          end: w.performance.timeOrigin + end
        });
    }
    const tip = Components.classes[
      '@mozilla.org/text-input-processor;1'
    ].createInstance(Components.interfaces.nsITextInputProcessor);
    report.support = {
      fieldSizing: w.CSS.supports('field-sizing', 'content'),
      compositor: w.windowUtils.layerManagerType
    };
    function inputIME(ch) {
      tip.startComposition();
      tip.setPendingCompositionString(ch);
      tip.flushPendingComposition();
      tip.commitComposition();
    }
    async function exercise(label, items) {
      app.messages = items;
      app.render();
      await frame();
      await frame();
      await sleep(150);
      v.input.value = '';
      v.input.dispatchEvent(new w.Event('input', { bubbles: true }));
      v.input.focus();
      if (!tip.beginInputTransactionForTests(w))
        throw Error('IME transaction unavailable');
      const ime = [],
        present = [],
        scroll = [],
        wheel = [],
        flushes = [],
        frameCount = () => w.windowUtils.framesReflowed;
      const begin = frameCount();
      for (let i = 0; i < 54; i++) {
        await frame();
        const start = now(),
          before = frameCount();
        inputIME(i % 4 ? '文' : '研');
        ime.push(now() - start);
        flushes.push(frameCount() - before);
        await frame();
        timed(label + '/ime', start, present);
      }
      if (v.input.value.length !== 54)
        throw Error(
          'Incomplete IME input: ' +
            v.input.value.length +
            ' focus=' +
            w.document.activeElement?.localName +
            ' selection=' +
            v.input.selectionStart +
            '/' +
            v.input.selectionEnd +
            ' value=' +
            v.input.value
        );
      const scroller = v.feed;
      const limit = scroller.scrollHeight - scroller.clientHeight;
      const bodyChars = () =>
        Array.from(v.flow.querySelectorAll('.zra-body')).reduce(
          (n, e) => n + e.textContent.length,
          0
        );
      const attachedAtStart = bodyChars();
      const box = scroller.getBoundingClientRect();
      for (let i = 0; i < 65; i++) {
        await frame();
        const start = now();
        scroller.scrollTop = Math.max(0, limit * (1 - (i + 1) / 65));
        await frame();
        timed(label + '/thumb', start, scroll);
      }
      scroller.scrollTop = 0;
      await sleep(150);
      for (let i = 0; i < 36; i++) {
        await frame();
        const start = now();
        w.windowUtils.sendWheelEvent(
          box.left + box.width / 2,
          box.top + box.height / 2,
          0,
          100,
          0,
          0,
          0,
          0,
          1,
          0
        );
        await frame();
        timed(label + '/wheel', start, wheel);
      }
      report[label] = {
        ime_ms: stats(ime),
        next_frame_ms: stats(present),
        per_key_reflows: stats(flushes),
        scrollbar_frame_ms: stats(scroll),
        wheel_frame_ms: stats(wheel),
        wheel_distance: scroller.scrollTop,
        total_reflows: frameCount() - begin,
        scroll_height: limit
      };
      report[label].attachedChars = attachedAtStart;
      if (items.length > 2 && v.bodyObserver) {
        const far = [...v.groups.values()].find((g) => g.parked);
        if (!far) throw Error('No off-screen groups released');
        far.shell.scrollIntoView({ block: 'start' });
        await wait(() => !far.parked);
        const target = [...far.rows].find(
            (r) => r.message.role === 'assistant'
          ),
          saved = target.message.text.replaceAll('\n', '');
        target.article.scrollIntoView({ block: 'start' });
        await wait(() => !target.parked && !far.parked);
        if (target.body.textContent !== saved)
          throw Error('Scrolling lost saved text');
        if (
          Math.abs(limit - (scroller.scrollHeight - scroller.clientHeight)) > 3
        )
          throw Error('Scroll range changed');
        const other = [...v.groups.values()].find((g) => g.parked);
        other.shell.querySelector('button').click();
        await wait(() => !other.parked);
        const body = [...other.rows][0].body;
        if (!body.textContent.length || w.document.activeElement !== body)
          throw Error('Keyboard read did not restore answer');
        if (!scroller.scrollHeight || report[label].wheel_distance < 1)
          throw Error('Wheel did not scroll');
        const sel = w.getSelection(),
          range = w.document.createRange();
        range.selectNodeContents(body);
        sel.removeAllRanges();
        sel.addRange(range);
        await wait(() => v.hadChatSelection);
        if (
          [...v.groups.values()].some((g) => g.parked) ||
          [...v.items.values()].some((r) => r.parked) ||
          sel.toString() !== body.textContent
        )
          throw Error('Discontinuous native selection');
        scroller.scrollTop = limit;
        await frame();
        await frame();
        if (sel.toString() !== body.textContent)
          throw Error('Scrolling lost selection');
        sel.removeAllRanges();
        await wait(() => !v.hadChatSelection);
        app.resizePanel(w, 360, false);
        await sleep(160);
        const narrow = scroller.scrollHeight;
        app.resizePanel(w, 509, false);
        await sleep(180);
        if (
          narrow <= scroller.scrollHeight ||
          Math.abs(limit - (scroller.scrollHeight - scroller.clientHeight)) > 3
        )
          throw Error('Width change lost history heights');
      }
    }
    await exercise('short', messages.slice(0, 2));
    await exercise('currentShape', messages);
    await exercise('repeat', messages);
    // A plain editor in the same PDF reader, with the research sidebar hidden.
    app.hide(w);
    const reference = app.el(w.document, 'textarea');
    reference.setAttribute('aria-label', '隔离测试输入');
    reference.style.cssText =
      'position:fixed;top:30px;right:30px;z-index:100000;width:460px;height:62px';
    w.document.documentElement.append(reference);
    reference.focus();
    await sleep(140);
    if (!tip.beginInputTransactionForTests(w))
      throw Error('Reference IME unavailable');
    const frames = [];
    for (let i = 0; i < 150; i++) {
      await frame();
      const start = now();
      inputIME('测');
      await frame();
      timed('plainEditor/ime', start, frames);
    }
    if (reference.value.length !== 150) throw Error('Reference input was lost');
    report.plainEditorFrame = stats(frames);
    reference.remove();
    if (trace) {
      await Services.profiler.dumpProfileToFileAsync(
        dir + '/gecko-profile.json'
      );
      await Services.profiler.StopProfiler();
    }
    report.phase = 'passed';
  } catch (e) {
    report.error = String(e) + '\n' + e.stack;
  }
  await IOUtils.writeUTF8(
    dir + '/report.json',
    JSON.stringify(report, null, 2)
  );
  w.setTimeout(
    () => Services.startup.quit(Components.interfaces.nsIAppStartup.eForceQuit),
    200
  );
}
function shutdown() {}
function install() {}
function uninstall() {}
