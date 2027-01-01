const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const { parseHTML } = require('linkedom');
async function test(locale) {
  const { window: win } = parseHTML(
    '<html><body><footer></footer></body></html>'
  );
  const callbacks = new Map();
  const host = {
    setTimeout: (f, t) => {
      assert(t >= 2000);
      callbacks.set(f, f);
      return f;
    },
    clearTimeout: (f) => callbacks.delete(f)
  };
  const context = vm.createContext({
    Zotero: { isWin: true, getMainWindow: () => host }
  });
  for (const file of ['i18n.js', 'controller.js', 'chat-view.js']) {
    vm.runInContext(
      fs.readFileSync(path.join(__dirname, '../plugin', file), 'utf8'),
      context
    );
  }
  const app = context.ZRA;
  context.ZRAI18n.init(locale, locale);
  app.active = 't';
  app.conversation = 'c';
  const v = Object.create(context.ZRAChatView.prototype);
  Object.assign(v, {
    app,
    doc: win.document,
    win,
    el: (...a) => app.el(win.document, ...a)
  });
  v.doc.hasFocus = () => true;
  v.buildVerification(win.document.querySelector('footer'));
  app.views.set(win, v);
  const calls = [];
  app.api = async (route, method, data) => {
    assert.equal(route, app.path('/conversations/c/tasks/t/show-verification'));
    assert.equal(method, 'POST');
    calls.push(data.automatic);
    return { status: 'manual' };
  };
  assert.equal(v.verifyBar.hidden, true);
  app.addProgress('t', '请在原浏览器完成登录，Agent 不读取账号或密码。');
  assert.equal(v.verifyBar.hidden, true);
  app.setBrowserPrompt('c', 't', { browser: 'Chrome', id: 'first' });
  const first = v.verifyPrompt;
  assert.equal(v.verifyBar.hidden, false);
  assert.equal(
    v.verifyBar.querySelector('strong').textContent,
    locale === 'en-US'
      ? 'Verification required in your browser'
      : '浏览器需要您完成验证'
  );
  app.setBrowserPrompt('c', 't', { browser: 'Chrome', id: 'first' });
  assert.equal(callbacks.size, 1);
  const fire = () => {
    const fn = [...callbacks.keys()][0];
    callbacks.delete(fn);
    fn();
  };
  fire();
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, [true]);
  assert.match(v.verifyHint.textContent, /Chrome/);
  v.verifyButton.click();
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, [true, false]);
  app.conversation = 'other';
  v.updateVerification();
  assert.equal(v.verifyBar.hidden, true);
  app.conversation = 'c';
  app.setBrowserPrompt('c', 't', null);
  assert.equal(v.verifyBar.hidden, true);
  app.setBrowserPrompt('c', 't', { browser: 'Edge', id: 'second' });
  await app.showVerification(first);
  v.doc.hasFocus = () => false;
  fire();
  assert.deepEqual(calls, [true, false]);
  app.setBrowserPrompt('c', 't', null);
  app.setBrowserPrompt('c', 't', { browser: 'Edge', id: 'third' });
  app.setBrowserPrompt('c', 't', null);
  assert.equal(callbacks.size, 0);
  assert.equal(v.verifyBar.hidden, true);
}
test('zh-CN')
  .then(() => test('en-US'))
  .then(() => console.log('Verification UI checks passed.'));
