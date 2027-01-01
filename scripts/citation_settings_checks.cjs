/* Citation settings must coexist with the existing browser and TinyFish switches. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const { parseHTML } = require('linkedom');

async function run() {
  const { document } = parseHTML('<html><body></body></html>');
  const context = vm.createContext({});
  for (const source of ['controller.js', 'settings-ui.js']) {
    vm.runInContext(
      fs.readFileSync(path.resolve(__dirname, '../plugin', source), 'utf8'),
      context
    );
  }
  const { ZRA: app, ZRASettingsUI: ui } = context;
  app.settings = {};
  assert.equal(app.onlineReady(), false);
  app.settings.openalex = { enabled: true, has_key: false };
  assert.equal(app.onlineReady(), true);
  assert.equal(app.webReady(), false);
  app.browserSessions = [{ browser: 'Chrome' }];
  assert.equal(app.webReady(), true);
  app.browserSessions = [];
  const calls = [];
  app.path = (url) => url;
  app.render = () => {};
  app.api = async (url, method, body) => {
    assert.equal(url, '/settings/openalex');
    assert.equal(method, 'PUT');
    calls.push(body);
    const value = { ...app.settings.openalex };
    if ('enabled' in body) value.enabled = body.enabled;
    if (body.api_key) {
      value.has_key = true;
      value.key_length = body.api_key.length;
      value.key_storage = body.session_only ? 'session' : 'system';
    }
    if (body.clear) {
      value.has_key = false;
      value.key_length = 0;
    }
    return value;
  };
  const action = (label, fn) => {
    const button = app.el(document, 'button', label);
    button.press = fn;
    return button;
  };
  const panel = ui.openAlexPanel(app, document, action, (s) => s, 'test/');
  assert.equal(panel.querySelector('h3').textContent, 'OpenAlex');
  assert.equal(panel.querySelector('h3 img').src, 'test/icons/openalex.png');
  assert.equal(
    panel.querySelector('[role=tooltip] p').textContent,
    '为Agent提供查证和分析文献引文网络的能力'
  );
  const control = panel.querySelector('[data-action=toggle-openalex]');
  assert.equal(control.getAttribute('aria-checked'), 'true');
  const fold = panel.querySelector('.zra-disclose');
  const body = panel.querySelector('.zra-online-body');
  assert.ok(body.hidden && panel.querySelector('[role=tooltip]').hidden);
  fold.click();
  assert.equal(fold.getAttribute('aria-expanded'), 'true');
  assert.equal(body.hidden, false);
  const draft = body.querySelector('input[type=password]');
  draft.value = 'unsaved-draft';
  fold.click();
  assert.ok(body.hidden);
  fold.click();
  assert.equal(draft.value, 'unsaved-draft');
  draft.value = '';
  assert.equal(control.getAttribute('aria-checked'), 'true');
  await control.press();
  assert.equal(app.onlineReady(), false);
  app.settings.tinyfish = { enabled: true, has_key: true };
  assert.equal(app.onlineReady(), true);
  const password = panel.querySelector('input[type=password]');
  const [save] = panel.querySelectorAll('.zra-key-actions button');
  assert.equal(panel.querySelectorAll('.zra-key-actions button').length, 1);
  assert.equal(save.dataset.action, 'save-openalex');
  await save.press();
  assert.equal(calls.length, 1);
  password.value = 'mock-test-value';
  panel.querySelector('input[type=checkbox]').checked = true;
  await save.press();
  assert.equal(calls[1].session_only, true);
  assert.equal(password.value, '•'.repeat('mock-test-value'.length));
  assert.equal(panel.textContent.includes('mock-test-value'), false);
  await save.press();
  assert.equal(calls.length, 2);
  password.value = '';
  password.dispatchEvent(new document.defaultView.Event('input'));
  assert.equal(calls.length, 2);
  await save.press();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].clear, true);
  assert.equal(password.value, '');
  assert.equal(app.settings.openalex.has_key, false);
  assert.equal(app.settings.tinyfish.has_key, true);
  console.log(
    'Citation settings, key handling, and existing online routes passed.'
  );
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
