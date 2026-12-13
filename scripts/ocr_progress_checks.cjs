/* Exercise the same controller polling and panel used by both Zotero views. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');

async function exercise(locale) {
  const { document } = parseHTML('<html><body></body></html>');
  const context = vm.createContext({});
  for (const file of ['i18n.js', 'controller.js', 'chat-view.js'])
    vm.runInContext(
      fs.readFileSync(path.join(__dirname, '../plugin', file), 'utf8'),
      context
    );
  context.ZRAI18n.init(locale);
  const en = locale === 'en-US';
  const app = context.ZRA;
  const view = Object.create(context.ZRAChatView.prototype);
  view.app = app;
  view.doc = document;
  view.el = (tag, text, cls) => app.el(document, tag, text, cls);
  view.box = document.body;
  view.indexButton = view.el('button');
  view.indexPanel = document.body.appendChild(view.el('section'));
  view.closeHistory = () => {};
  app.visibleViews = () => [view];
  app.refreshStatus = () => {};
  app.error = (e) => {
    throw e;
  };
  app.base = 'local';
  app.namespace = 'test';
  const pending = Array.from({ length: 532 }, (_, i) => ({
    active: true,
    source_id: 'q' + i,
    title: 'Queued paper ' + i,
    status: 'awaiting_ocr',
    ocr_status: 'queued'
  }));
  const paper = {
    active: true,
    source_id: 'a',
    title: 'Scanned book',
    status: 'awaiting_ocr',
    ocr_status: 'running',
    ocr_completed: 1
  };
  const requests = [];
  app.api = async (p) => {
    requests.push(p);
    return {
      sources: [...pending, paper],
      queues: { ocr_paused: paper.ocr_status === 'queued' },
      pages: [
        {
          source_id: 'a',
          ocr_completed: paper.ocr_completed,
          ocr_candidates: 243
        }
      ]
    };
  };
  const panel = view.indexPanel;
  await view.openIndex();
  assert.equal(panel.querySelectorAll('.zra-index-row').length, 1);
  assert.ok(
    panel.textContent.includes(
      en ? 'Processing OCR or tables' : '正在补充 OCR 或表格'
    )
  );
  assert.ok(
    panel.textContent.includes(en ? 'Waiting for OCR · 532' : '等待 OCR · 532')
  );
  assert.ok(panel.textContent.includes('1/243'));
  assert.ok(!panel.textContent.includes('Queued paper'));
  paper.ocr_completed++;
  await app.updateIndexStatus();
  assert.ok(
    panel.textContent.includes('2/243') && !panel.textContent.includes('1/243')
  );
  paper.ocr_status = 'queued';
  await app.updateIndexStatus();
  assert.ok(panel.textContent.includes('2/243'));
  assert.ok(
    panel
      .querySelector('.zra-index-row')
      .textContent.includes(en ? 'Paused' : '已暂停')
  );
  paper.ocr_status = 'partial';
  paper.ocr_reason = '第 44 页未完整识别，其他页面已保留，可单独重试。';
  await app.updateIndexStatus();
  assert.ok(
    panel.textContent.includes(
      en ? 'incomplete on pages 44' : '第 44 页未完整识别'
    )
  );
  assert.ok(
    panel
      .querySelector('.zra-index-row button')
      .textContent.includes(en ? 'Retry' : '重试')
  );
  assert.ok(requests.every((p) => p === '/v1/test/index?include_size=false'));
  view.closeIndex();
  await app.updateIndexStatus();
  assert.equal(requests.at(-1), '/v1/test/sources');
}

(async () => {
  for (const locale of ['zh-CN', 'en-US']) await exercise(locale);
  console.log('OCR queue and live progress passed in both locales');
})();
