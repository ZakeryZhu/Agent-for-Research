/* exported ZRAShots */
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
// Interaction is confined to the PDF viewer. No desktop capture or annotation is created.
var ZRAShots = {
  async ocr(win, image) {
    const { Subprocess } = ChromeUtils.importESModule(
      'resource://gre/modules/Subprocess.sys.mjs'
    );
    const env = Components.classes[
      '@mozilla.org/process/environment;1'
    ].getService(Components.interfaces.nsIEnvironment);
    const system = env.get('SystemRoot');
    if (!Zotero.isMac && (!system || !/^[A-Za-z]:[\\/]/.test(system)))
      throw Error(zraT('本机不支持截图文字识别，可手动填写文字。'));
    if (!this.script) {
      const response = await win.fetch(
        rootURI + (Zotero.isMac ? 'shot-ocr-macos.js' : 'shot-ocr.ps1')
      );
      if (!response.ok) throw Error(zraT('无法加载本地识别工具'));
      const source = await response.text();
      this.script = Zotero.isMac
        ? source
        : win.btoa(
            Array.from(source, (c) =>
              String.fromCharCode(c.charCodeAt(0) & 255, c.charCodeAt(0) >> 8)
            ).join('')
          );
    }
    const p = await Subprocess.call({
      command: Zotero.isMac
        ? '/usr/bin/osascript'
        : system + '\\System32\\WindowsPowerShell\\v1.0\\powershell.exe',
      arguments: Zotero.isMac
        ? ['-l', 'JavaScript', '-e', this.script]
        : [
            '-NoLogo',
            '-NoProfile',
            '-NonInteractive',
            '-EncodedCommand',
            this.script
          ],
      stderr: 'pipe'
    });
    let timeout;
    try {
      const work = async () => {
        const drain = async (pipe) => {
          let output = '',
            part;
          while ((part = await pipe.readString())) output += part;
          return output;
        };
        const stdout = drain(p.stdout),
          stderr = drain(p.stderr);
        await p.stdin.write(image.split(',')[1]);
        await p.stdin.close();
        const [out, , exit] = await Promise.all([stdout, stderr, p.wait()]);
        const result = JSON.parse(out);
        if (exit.exitCode || !result.ok)
          throw Error(zraT('本机文字识别未成功，可校对或重新框选。'));
        // Windows inserts a space between each recognized Chinese glyph.
        return (result.text || '')
          .replace(/([\u3400-\u9fff]) +(?=[\u3400-\u9fff])/g, '$1')
          .trim();
      };
      return await Promise.race([
        work(),
        new Promise((_, reject) => {
          timeout = win.setTimeout(() => {
            p.kill();
            reject(Error(zraT('识别超时，可重新框选或手动填入文字。')));
          }, 20000);
        })
      ]);
    } finally {
      if (timeout) win.clearTimeout(timeout);
    }
  },
  views(reader) {
    const internal = reader?._internalReader;
    return [
      ...new Set([
        internal?._lastView,
        internal?._primaryView,
        internal?._secondaryView
      ])
    ].filter(
      (v) =>
        (typeof v?._pdfRenderer?.renderRegionCrops === 'function' ||
          typeof v?._pdfRenderer?._renderAnnotationImage === 'function') &&
        v._iframeWindow?.PDFViewerApplication
    );
  },
  async renderCrop(reader, view, pageIndex, rect) {
    const renderer = view._pdfRenderer;
    const clone = (value) =>
      Components.utils.cloneInto(value, reader._iframeWindow);
    if (typeof renderer.renderRegionCrops === 'function') {
      const [png] = await renderer.renderRegionCrops(pageIndex, clone([rect]));
      return png;
    }
    // Zotero 8/9 can render a single PDF rectangle without creating an
    // annotation. Pass only its geometry, never the reader or desktop pixels.
    return renderer._renderAnnotationImage(
      clone({ type: 'image', position: { pageIndex, rects: [rect] } })
    );
  },
  start(app, hostWin) {
    this.cancel?.();
    const sequence = (this.sequence = (this.sequence || 0) + 1);
    const main = Zotero.getMainWindow(),
      reader = Zotero.Reader.getByTabID(main.Zotero_Tabs.selectedID);
    const views = this.views(reader),
      item = reader && Zotero.Items.get(reader.itemID),
      cid = app.conversation;
    if (!item || !views.length) throw Error(zraT('请先打开要截图提问的 PDF。'));
    if (!cid) throw Error(zraT('请先连接 Agent 并打开会话。'));
    if (hostWin !== main) main.focus();
    const removers = [],
      nodes = [];
    let drag = null,
      finished = false;
    const listen = (n, type, fn) => {
      n.addEventListener(type, fn, true);
      removers.push(() => n.removeEventListener(type, fn, true));
    };
    const cleanup = () => {
      if (finished) return;
      finished = true;
      removers.splice(0).forEach((f) => f());
      nodes.forEach((n) => n.remove());
      if (this.cancel === cleanup) this.cancel = null;
    };
    this.cancel = cleanup;
    const originalQuote = app.quote;
    const current = () =>
      !app.destroyed &&
      this.sequence === sequence &&
      app.quote === originalQuote &&
      app.conversation === cid &&
      Zotero.Reader.getByTabID(main.Zotero_Tabs.selectedID) === reader;
    const tabObserver = Zotero.Notifier.registerObserver(
      {
        notify: () => {
          if (!current()) cleanup();
        }
      },
      ['tab'],
      'zra-shot'
    );
    removers.push(() => Zotero.Notifier.unregisterObserver(tabObserver));
    for (const view of views) {
      const win = view._iframeWindow,
        doc = win.document;
      const board = app.el(doc, 'div');
      board.tabIndex = 0;
      board.setAttribute(
        'aria-label',
        zraT('在 PDF 的一页内拖动框选截图，Esc 取消')
      );
      board.style.cssText =
        'position:fixed;inset:0;z-index:2147483646;cursor:crosshair;touch-action:none;user-select:none;background:transparent';
      const hint = app.el(doc, 'span', zraT('拖动框选本页内容 · Esc 取消')),
        mark = app.el(doc, 'div');
      hint.style.cssText =
        'position:absolute;top:8px;left:12px;background:#444444;color:white;border-radius:5px;padding:4px 9px;font:13px system-ui;pointer-events:none';
      mark.style.cssText =
        'position:fixed;border:2px solid #666666;background:#77777726;pointer-events:none;box-sizing:border-box';
      mark.hidden = true;
      board.append(hint, mark);
      doc.documentElement.append(board);
      nodes.push(board);
      const aim = (e) => {
        const b = drag.bounds;
        return [
          Math.max(b.left, Math.min(b.right, e.clientX)),
          Math.max(b.top, Math.min(b.bottom, e.clientY))
        ];
      };
      const draw = (e) => {
        const [x, y] = aim(e);
        mark.style.left = Math.min(x, drag.x) + 'px';
        mark.style.top = Math.min(y, drag.y) + 'px';
        mark.style.width = Math.abs(x - drag.x) + 'px';
        mark.style.height = Math.abs(y - drag.y) + 'px';
      };
      listen(board, 'pointerdown', (e) => {
        if (e.button !== 0 || drag) return;
        e.preventDefault();
        e.stopPropagation();
        const node = doc
          .elementsFromPoint(e.clientX, e.clientY)
          .map((n) => n.closest?.('.page[data-page-number]'))
          .find(Boolean);
        if (!node) return;
        const idx = Number(node.dataset.pageNumber) - 1,
          pv = win.PDFViewerApplication.pdfViewer.getPageView(idx);
        const surface =
          node.querySelector('.canvasWrapper') || node.querySelector('canvas');
        if (!pv?.viewport || !surface) return;
        const bounds = surface.getBoundingClientRect();
        if (
          !bounds.width ||
          e.clientX < bounds.left ||
          e.clientX > bounds.right ||
          e.clientY < bounds.top ||
          e.clientY > bounds.bottom
        )
          return;
        drag = {
          board,
          idx,
          pv,
          bounds,
          x: e.clientX,
          y: e.clientY,
          id: e.pointerId
        };
        try {
          board.setPointerCapture(e.pointerId);
        } catch {
          /* Some PDF surfaces do not support pointer capture. */
        }
        mark.hidden = false;
        draw(e);
      });
      listen(board, 'pointermove', (e) => {
        if (drag?.board === board && drag.id === e.pointerId) draw(e);
      });
      listen(board, 'pointerup', async (e) => {
        if (drag?.board !== board || drag.id !== e.pointerId) return;
        e.preventDefault();
        e.stopPropagation();
        const d = drag,
          [x, y] = aim(e);
        drag = null;
        if (Math.abs(x - d.x) < 5 || Math.abs(y - d.y) < 5) {
          mark.hidden = true;
          return;
        }
        cleanup();
        if (!current()) return;
        try {
          const vp = d.pv.viewport,
            b = d.bounds,
            toPdf = (xx, yy) =>
              vp.convertToPdfPoint(
                ((xx - b.left) * vp.width) / b.width,
                ((yy - b.top) * vp.height) / b.height
              );
          const [x1, y1] = toPdf(d.x, d.y),
            [x2, y2] = toPdf(x, y),
            rect = [
              Math.min(x1, x2),
              Math.min(y1, y2),
              Math.max(x1, x2),
              Math.max(y1, y2)
            ];
          const raw = await this.renderCrop(reader, view, d.idx, rect);
          if (!current()) return;
          const uri = await this.bound(main, raw);
          if (!current()) return;
          const q = {
            source_type: 'pdf',
            shot: true,
            text: '',
            image: uri,
            stage: 'reading',
            library_id: item.libraryID,
            attachment_key: item.key,
            page_index: d.idx,
            position: {
              pageIndex: d.idx,
              rects: [rect],
              origin: 'screenshot-ocr'
            }
          };
          app.quote = q;
          app.uiError = '';
          app.show(main);
          if (hostWin !== main && !hostWin.closed) hostWin.focus();
          app.render();
          try {
            q.text = await this.ocr(main, uri);
            q.stage = q.text ? 'ready' : 'empty';
          } catch (err) {
            q.stage = 'empty';
            q.issue = err.message;
          }
          if (app.quote === q) app.render();
        } catch (err) {
          if (current()) app.error(err);
        }
      });
      listen(board, 'pointercancel', cleanup);
      listen(board, 'contextmenu', (e) => {
        e.preventDefault();
        cleanup();
      });
      listen(doc, 'keydown', (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          cleanup();
        }
      });
      listen(win, 'pagehide', cleanup);
    }
    listen(main, 'keydown', (e) => {
      if (e.key === 'Escape') cleanup();
    });
    nodes[0].focus();
  },
  async bound(win, raw) {
    if (!raw?.startsWith('data:image/png;base64,'))
      throw Error(zraT('未能读取该页的截图，请缩小选区重试。'));
    const img = new win.Image();
    img.src = raw;
    await img.decode();
    const scale = Math.min(
      1,
      2400 / Math.max(img.width, img.height),
      Math.sqrt(3700000 / (img.width * img.height))
    );
    const canvas = win.document.createElementNS(
      'http://www.w3.org/1999/xhtml',
      'canvas'
    );
    canvas.width = Math.max(1, Math.round(img.width * scale));
    canvas.height = Math.max(1, Math.round(img.height * scale));
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = 'white';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const out = canvas.toDataURL('image/jpeg', 0.9);
    canvas.width = canvas.height = 0;
    return out;
  },
  wire(q) {
    if (!q?.shot) return q;
    if (q.stage === 'reading' || !q.text.trim())
      throw Error(zraT('请先完成截图文字识别，或点“校对”填写截图内容。'));
    const text = '【截图文字转写】\n' + q.text.trim();
    if (text.length > 4000)
      throw Error(zraT('截图文字超过 4000 字，请校对缩短或重新框选。'));
    return {
      source_type: 'pdf',
      library_id: q.library_id,
      attachment_key: q.attachment_key,
      page_index: q.page_index,
      position: q.position,
      text
    };
  }
};
