const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');

const { window } = parseHTML('<html><body><main></main></body></html>');
const context = vm.createContext({
  ZRAI18n: { t: (text) => text },
  zraT: (text) => text,
  Zotero: { launchURL() {} }
});
for (const file of ['client-settings.js', 'controller.js']) {
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, '../plugin', file), 'utf8'),
    context
  );
}
const app = context.ZRA;
app.settings = {
  configured: false,
  roles: {},
  chat_models: [],
  external_clients: {
    default: 'api',
    clients: Object.fromEntries(
      ['codex', 'claude', 'antigravity'].map((kind) => [
        kind,
        {
          name: kind,
          enabled: true,
          executable: '',
          model: '',
          detected: null,
          installed: false
        }
      ])
    )
  }
};
app.render = () => {};
app.setChatModel = (id) => {
  app.modelChoice = id;
};
const calls = [];
app.api = async (url, method, body) => {
  calls.push({ url, method, body });
  if (method === 'PUT')
    return {
      ...body,
      clients: Object.fromEntries(
        Object.entries(body.clients).map(([kind, cfg]) => [
          kind,
          { ...cfg, name: kind }
        ])
      )
    };
  return {
    ready: true,
    message: 'Connected',
    models: [{ id: 'native-model', name: 'Native Model' }]
  };
};
const root = window.document.querySelector('main');
context.ZRAClientSettings.render(app, window, root);
assert.equal(root.querySelectorAll('[data-client]').length, 3);
assert.equal(app.chatModelChoices().length, 3);
assert.equal(app.chatModelChoices()[0].backend, 'codex');
assert.equal(
  app.chatModelTitle(app.chatModelChoices()[0]),
  'codex · 客户端默认模型'
);

// linkedom exposes selected options rather than a writable select.value.
const defaults = root.querySelector('[data-field="default-client"]');
Object.defineProperty(defaults, 'value', { value: 'codex', writable: true });
const card = root.querySelector('[data-client="codex"]');
card.querySelector('[data-field="client-executable"]').value =
  '/Applications/Codex.app/Contents/Resources/codex';
card.querySelector('[data-field="client-model"]').value = 'native-model';

(async () => {
  card.querySelector('[data-action="check-client"]').click();
  for (
    let tries = 0;
    tries < 30 && card.querySelector('[data-status]').dataset.ready !== 'true';
    tries++
  ) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  assert.equal(calls[0].method, 'PUT');
  assert.equal(calls[0].body.default, 'codex');
  assert.equal(calls[0].body.clients.codex.model, 'native-model');
  assert.equal(calls[1].method, 'POST');
  assert.ok(calls[1].url.endsWith('/clients/codex/check'));
  assert.equal(card.querySelector('[data-status]').textContent, 'Connected');
  assert.equal(card.querySelector('datalist option').value, 'native-model');
  assert.equal(app.modelChoice, 'client:codex');
  console.log(
    'PASS: client settings save/probe, native paths, model choices and default selection'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
