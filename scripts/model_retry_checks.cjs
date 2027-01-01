const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const { parseHTML } = require('linkedom');

async function exercise(locale) {
  const { window: win } = parseHTML('<html><body></body></html>');
  win.getSelection = () => null;
  const context = vm.createContext({ Zotero: { isWin: true } });
  for (const file of ['i18n.js', 'controller.js', 'chat-view.js']) {
    vm.runInContext(
      fs.readFileSync(path.join(__dirname, '../plugin', file), 'utf8'),
      context
    );
  }
  context.ZRAI18n.init(locale, locale);
  const app = context.ZRA;
  const view = Object.create(context.ZRAChatView.prototype);
  const user = {
    role: 'user',
    id: 1,
    task_id: 't',
    text: '这篇文献有什么启发？',
    quote: { text: '选中的句子' }
  };
  const failure = {
    role: 'assistant',
    id: 2,
    task_id: 't',
    text: '模型服务暂时不可用。',
    status: 'failed',
    model_retry: {
      online: false,
      selection: { mode: 'attachments', source_ids: ['x'] }
    }
  };
  const sends = [];
  const errors = [];
  Object.assign(app, {
    messages: [user, failure],
    active: null,
    submitting: false,
    draft: '',
    quote: null,
    selectedSkill: null,
    selectedModelChoice: () => ({ model: 'deepseek-flash' }),
    send: async (...args) => sends.push(args),
    error: (e) => errors.push(e)
  });
  Object.assign(view, {
    app,
    doc: win.document,
    win,
    details: new Map(),
    el: (...args) => app.el(win.document, ...args),
    items: new Map(),
    groups: new Map(),
    flow: win.document.body
  });
  const row = view.createItem(failure);
  view.updateItem(row, failure);
  view.updateItem(row, failure);
  const button = win.document.querySelector('.zra-retry-model');
  assert.equal(win.document.querySelectorAll('.zra-retry-model').length, 1);
  assert.equal(
    button.textContent,
    locale === 'en-US' ? 'Continue answer' : '继续回答'
  );
  assert(!button.hidden);
  button.click();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(errors.length, 0);
  assert.equal(sends.length, 1);
  assert.equal(sends[0][0], user.text);
  assert.equal(sends[0][1], false);
  assert.equal(sends[0][2].quote, user.quote);
  failure.model_retry.citation_pending = true;
  await app.retryModel(failure);
  assert.match(sends[1][0], locale === 'en-US' ? /citations/ : /引用/);
  app.draft = '保留输入';
  await assert.rejects(app.retryModel(failure));
  assert.equal(app.draft, '保留输入');
  app.draft = '';
  app.active = 'next';
  await app.retryModel(failure);
  app.active = null;
  app.messages.push({ id: 3, role: 'user' });
  view.updateItem(row, failure);
  assert(button.hidden);
  await app.retryModel(failure);
  assert.equal(sends.length, 2);
}
exercise('zh-CN')
  .then(() => exercise('en-US'))
  .then(() =>
    console.log('Model retry controls passed in Chinese and English.')
  );
