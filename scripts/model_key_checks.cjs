/* Saved keys must be shown as a visual mask, never as a submitted value. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { parseHTML } = require('linkedom');

async function run() {
  const { window: win } = parseHTML('<html><body></body></html>');
  const doc = win.document;
  Object.defineProperty(win.HTMLSelectElement.prototype, 'value', {
    configurable: true,
    get() {
      return this.getAttribute('value') || '';
    },
    set(value) {
      this.setAttribute('value', value);
    }
  });
  Object.defineProperty(win.HTMLSelectElement.prototype, 'selectedOptions', {
    configurable: true,
    get() {
      return [...this.options].filter((o) => o.value === this.value);
    }
  });
  const context = vm.createContext({
    rootURI: 'test/',
    Zotero: { isWin: true }
  });
  for (const file of ['i18n.js', 'controller.js', 'settings-ui.js']) {
    const source = fs.readFileSync(
      path.join(__dirname, '../plugin', file),
      'utf8'
    );
    vm.runInContext(
      source.replace(
        'data.connections.forEach(renderConnection);',
        'data.connections.forEach(renderConnection); return connections;'
      ),
      context
    );
  }
  context.ZRAI18n.init('zh-CN', 'zh-CN');
  const app = context.ZRA;
  const saved = {
    ...app.modelProviders.presets.deepseek,
    id: 'test',
    has_key: true,
    key_length: 37
  };
  assert.ok(saved.base_url);
  app.api = async () => ({
    connections: [
      saved,
      { ...saved, id: 'blank', has_key: false },
      { id: 'new', provider: '', name: '', base_url: '' }
    ],
    roles: {},
    chat_models: []
  });
  app.path = (s) => s;
  const action = (label) => app.el(doc, 'button', label);
  const entries = await app.renderModelSettings(
    win,
    doc.body,
    () => {},
    action
  );
  const entry = entries.get('test');
  const key = entry.body.querySelector('[data-field=api_key]');
  const base = entry.body.querySelector('[data-field=base_url]');
  assert.equal(entry.body.querySelector('[data-field=clear_key]'), null);
  const inspect = (mask) => {
    assert.equal(key.type, 'password');
    assert.equal(key.placeholder, '');
    assert.equal(key.value, mask ? '•'.repeat(saved.key_length) : '');
    assert.equal(entry.get().api_key, '');
  };
  inspect(true);
  const blank = entries.get('blank').body.querySelector('[data-field=api_key]');
  assert.equal(blank.placeholder, '');
  const input = (field) => field.dispatchEvent(new win.Event('input'));
  base.value = 'https://example.invalid/test';
  input(base);
  inspect(false);
  base.value = saved.base_url;
  input(base);
  inspect(true);
  assert.equal(entry.get().clear_key, false);
  key.value = key.value.slice(1);
  input(key);
  inspect(false);
  assert.equal(entry.get().clear_key, true);
  entry.update(saved);
  inspect(true);
  assert.equal(entry.get().clear_key, false);
  key.value = key.value + 'pasted';
  input(key);
  assert.equal(entry.get().api_key, 'pasted');
  assert.equal(entry.get().clear_key, false);
  entry.update(saved);
  key.value = '';
  input(key);
  assert.equal(entry.get().clear_key, true);
  key.value = 'synthetic-test-value';
  input(key);
  assert.equal(key.type, 'password');
  assert.equal(entry.get().api_key, 'synthetic-test-value');
  entry.update(saved);
  inspect(true);
  assert.equal(entry.body.querySelector('.zra-provider-field'), null);
  const fresh = entries.get('new');
  const preset = fresh.body.querySelector('[data-field=preset]');
  assert.ok(preset);
  preset.value = 'openai';
  preset.dispatchEvent(new win.Event('change'));
  assert.equal(fresh.body.querySelector('.zra-provider-field'), null);
  assert.equal(fresh.get().base_url, 'https://api.openai.com/v1');
  assert.equal(fresh.get().api_key, '');
  inspect(true);
  for (const length of [1, 8, 16, 33, 128, 8192]) {
    entry.update({ ...saved, key_length: length });
    assert.equal(key.value, '•'.repeat(length));
    assert.equal(entry.get().api_key, '');
    assert.equal(entry.get().clear_key, false);
  }
  entry.update({ ...saved, has_key: false, key_length: 0 });
  assert.equal(key.value, '');
  assert.equal(entry.get().clear_key, false);
  console.log(
    'PASS: provider selection, empty, masked, edited, changed endpoint, clear and save'
  );
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
