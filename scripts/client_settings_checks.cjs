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
    default: 'codex',
    clients: Object.fromEntries(
      ['codex', 'claude', 'antigravity', 'deepseek'].map((kind) => [
        kind,
        {
          name: kind,
          enabled: true,
          executable: '',
          model: '',
          detected: null,
          login_supported: true,
          model_options_supported: true,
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
    default_model: 'gpt-6-astra',
    default_effort: 'xhigh',
    models: [
      { id: 'native-model', name: 'Native Model', efforts: ['low', 'high'] },
      {
        id: 'gpt-6-astra',
        name: 'GPT-6-Astra',
        efforts: ['low', 'high', 'xhigh']
      }
    ]
  };
};
const root = window.document.querySelector('main');
const saveApi = app.api;
app.settings.external_clients.clients.antigravity.missing_hint = 'Install agy';
context.ZRAClientSettings.render(app, window, root);
assert.equal(
  root.querySelector('[data-client="antigravity"] [data-status]').textContent,
  'Install agy'
);
assert.equal(
  root.querySelector('[data-client="codex"] [data-status]').textContent,
  '尚未找到客户端，请先安装。'
);
assert.equal(root.querySelectorAll('[data-client]').length, 4);
assert.equal(app.chatModelChoices().length, 4);
assert.equal(app.chatModelChoices()[0].backend, 'codex');
assert.equal(
  app.chatModelTitle(app.chatModelChoices()[0]),
  'codex · 客户端默认模型'
);

assert.equal(root.querySelector('[data-field="default-client"]'), null);
assert.ok(root.textContent.includes('登陆Agent客户端，保存并连接'));
app.modelChoice = 'client:codex';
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
  assert.ok(!('missing_hint' in calls[0].body.clients.antigravity));
  assert.equal(calls[1].method, 'POST');
  assert.ok(calls[1].url.endsWith('/clients/codex/check'));
  assert.equal(card.querySelector('[data-status]').textContent, 'Connected');
  const menu = card.querySelector('[data-field="client-model-select"]');
  const effort = card.querySelector('[data-field="client-effort"]');
  assert.equal(menu.querySelectorAll('option').length, 3);
  assert.ok(menu.firstChild.textContent.includes('GPT-6 Astra'));
  assert.deepEqual(
    [...effort.children].map((o) => o.value),
    ['', 'low', 'high']
  );
  Object.defineProperty(menu, 'value', { value: '', writable: true });
  menu.dispatchEvent(new window.Event('change'));
  assert.equal(card.querySelector('[data-field="client-model"]').value, '');
  assert.deepEqual(
    [...effort.children].map((o) => o.value),
    ['', 'low', 'high', 'xhigh']
  );
  assert.ok(effort.firstChild.textContent.includes('XHigh'));
  assert.equal(
    app.clientRunLabel({
      name: 'Codex',
      model: 'gpt-6-astra',
      effort: 'xhigh'
    }),
    'Codex · GPT-6 Astra · XHigh'
  );
  assert.equal(
    app.clientRunLabel({ name: 'Claude Code', model: 'opus', effort: '' }),
    'Claude Code · opus · 强度未报告'
  );
  assert.equal(app.modelChoice, 'client:codex');
  assert.equal(root.querySelectorAll('[data-action="login-client"]').length, 4);
  const claude = root.querySelector('[data-client="claude"]');
  assert.equal(claude.querySelector('details').hasAttribute('open'), false);
  const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
  let wake;
  const fakeWin = {
    document: window.document,
    setTimeout: (fn) => {
      wake = fn;
    }
  };
  const history = [];
  let connected = false,
    cancelled = false;
  app.api = async (url, method = 'GET') => {
    history.push([url.split('/clients/')[1], method]);
    if (url.endsWith('/check'))
      return {
        installed: true,
        ready: connected,
        message: connected ? 'Connected' : 'Offline'
      };
    if (url.endsWith('/login')) return { id: 'job1', state: 'pending' };
    assert.ok(url.endsWith('/login/job1'));
    if (method === 'DELETE') cancelled = true;
    return { state: cancelled ? 'cancelled' : 'finished' };
  };
  // Re-render with a controllable clock and server capabilities.
  for (const cfg of Object.values(app.settings.external_clients.clients))
    cfg.login_supported = true;
  const extra = window.document.body.appendChild(
    window.document.createElement('div')
  );
  context.ZRAClientSettings.render(app, fakeWin, extra);
  const active = extra.querySelector('[data-client="claude"]');
  const signIn = active.querySelector('[data-action="login-client"]');
  signIn.click();
  await tick();
  assert.equal(signIn.textContent, '取消登录');
  connected = true;
  wake();
  await tick();
  assert.deepEqual(history, [
    ['claude/check', 'POST'],
    ['claude/login', 'POST'],
    ['claude/login/job1', 'GET'],
    ['claude/check', 'POST']
  ]);
  assert.equal(active.querySelector('[data-status]').textContent, 'Connected');
  signIn.click();
  await tick();
  assert.equal(history.length, 5);
  assert.deepEqual(history.at(-1), ['claude/check', 'POST']);
  connected = false;
  signIn.click();
  await tick();
  signIn.click();
  await tick();
  wake();
  await tick();
  assert.ok(cancelled);
  assert.equal(
    active.querySelector('[data-status]').textContent,
    '已取消登录。'
  );
  assert.equal(signIn.disabled, false);
  assert.equal(app.modelChoice, 'client:codex');
  const prefs = new Map();
  app.getPref = (key, fallback) => prefs.get(key) ?? fallback;
  app.setPref = (key, value) => prefs.set(key, value);
  app.namespace = 'test-profile';
  app.conversation = 'one';
  app.settings.external_clients.clients.codex.model = '';
  app.clientCatalogs.codex = {
    namespace: app.namespace,
    path: app.settings.external_clients.clients.codex.executable,
    status: {
      default_model: 'gpt-6-astra',
      default_effort: 'xhigh',
      models: [
        { id: 'gpt-6-astra', efforts: ['high', 'xhigh'] },
        { id: 'other', efforts: ['low', 'medium'] }
      ]
    }
  };
  assert.equal(
    app.chatModelTitle(app.selectedModelChoice()),
    'codex · GPT-6 Astra · XHigh'
  );
  app.setClientModel('other');
  assert.equal(app.selectedModelChoice().model, 'other');
  assert.deepEqual(
    [...app.reasoningCapability().choices],
    ['default', 'low', 'medium']
  );
  app.setReasoning('medium');
  assert.equal(app.selectedReasoning(), 'medium');
  app.conversation = 'two';
  assert.equal(app.selectedModelChoice().model, '');
  assert.equal(app.selectedReasoning(), 'default');
  app.conversation = 'one';
  app.setClientModel('');
  assert.equal(app.selectedModelChoice().model, '');
  assert.equal(app.selectedReasoning(), 'default');
  app.api = saveApi;
  card.querySelector('input[type=checkbox]').checked = false;
  assert.equal(root.querySelector('[data-action=save-clients]'), null);
  card.querySelector('[data-action=check-client]').click();
  await tick();
  assert.equal(
    calls.filter((call) => call.method === 'PUT').at(-1).body.default,
    'api'
  );
  assert.equal(app.settings.external_clients.clients.codex.enabled, false);
  assert.equal(app.settings.external_clients.default, 'api');
  console.log(
    'PASS: client settings save/probe, native paths, model choices and default selection'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
