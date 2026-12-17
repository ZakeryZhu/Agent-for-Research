const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');

const { window } = parseHTML('<html><body><main></main></body></html>');
const context = vm.createContext({ Zotero: { launchURL() {} } });
for (const file of ['i18n.js', 'client-settings.js', 'controller.js']) {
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
          permission_mode: 'native',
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
const permissionSelector = '[data-field="client-permission"]';
assert.equal(root.querySelectorAll(permissionSelector).length, 4);
const permission = card.querySelector(permissionSelector);
assert.equal(permission.value, 'native');
assert.deepEqual(
  [...permission.children].map((o) => o.value),
  ['native', 'ask', 'task']
);
Object.defineProperty(permission, 'value', { value: 'ask', writable: true });
permission.dispatchEvent(new window.Event('change'));
assert.ok(card.textContent.includes('请求批准'));
permission.value = 'task';
permission.dispatchEvent(new window.Event('change'));
assert.ok(card.textContent.includes('本轮重复读取'));
assert.ok(card.textContent.includes('同类检索和链接查询'));
assert.equal(calls.length, 0);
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
  assert.equal(calls[0].body.clients.codex.permission_mode, 'task');
  assert.equal(calls[0].body.clients.antigravity.permission_mode, 'native');
  assert.ok(!('expected_permission_revision' in calls[0].body.clients.codex));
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
  // Installation is opt-in and separate from the settings save and sign-in flows.
  const agy = app.settings.external_clients.clients.antigravity;
  agy.install = { version: '1.2.3', size: 98000000 };
  agy.login_supported = true;
  agy.installed = false;
  agy.missing_hint = 'Install agy';
  const installs = [];
  let finishInstall;
  app.api = async (url, method, body) => {
    installs.push([url.split('/clients/')[1], method, body]);
    if (url.endsWith('/check'))
      return { installed: true, ready: false, message: 'Please sign in' };
    if (installs.length === 1) throw new Error('Retry download');
    return new Promise((resolve) => {
      finishInstall = resolve;
    });
  };
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  const agyCard = root.querySelector('[data-client="antigravity"]');
  const install = agyCard.querySelector('[data-action="install-client"]');
  const pathField = agyCard.querySelector('[data-field="client-executable"]');
  const status = agyCard.querySelector('[data-status]');
  const modelField = agyCard.querySelector('[data-field="client-model"]');
  const unsavedMode = agyCard.querySelector(permissionSelector);
  Object.defineProperty(unsavedMode, 'value', { value: 'ask', writable: true });
  modelField.value = 'unsaved-model';
  assert.equal(install.hidden, false);
  assert.ok(agyCard.textContent.includes('1.2.3 · 98 MB'));
  assert.equal(
    agyCard.querySelector('[data-action="login-client"]').hidden,
    true
  );
  assert.equal(
    root.querySelector('[data-client="codex"] [data-action="install-client"]')
      .hidden,
    true
  );
  pathField.value = '/custom/path';
  pathField.dispatchEvent(new window.Event('input'));
  assert.ok(install.hidden);
  install.click();
  await tick();
  assert.deepEqual(installs, []);
  pathField.value = '';
  pathField.dispatchEvent(new window.Event('input'));
  install.click();
  await tick();
  assert.equal(status.textContent, 'Retry download');
  assert.equal(install.disabled, false);
  install.click();
  install.click();
  await tick();
  assert.ok(install.disabled && pathField.disabled);
  assert.equal(installs.length, 2);
  finishInstall({
    ...agy,
    install: undefined,
    detected: '/managed/agy',
    installed: true
  });
  await tick();
  assert.deepEqual(installs, [
    ['antigravity/install', 'POST', undefined],
    ['antigravity/install', 'POST', undefined],
    ['antigravity/check', 'POST', undefined]
  ]);
  assert.equal(status.textContent, 'CLI 已安装。 Please sign in');
  assert.equal(status.dataset.ready, 'false');
  assert.ok(install.hidden);
  assert.equal(
    agyCard.querySelector('[data-action="login-client"]').hidden,
    false
  );
  assert.equal(pathField.placeholder, '/managed/agy');
  assert.equal(pathField.value, '');
  assert.equal(modelField.value, 'unsaved-model');
  assert.equal(unsavedMode.value, 'ask');
  assert.equal(
    app.settings.external_clients.clients.antigravity.permission_mode,
    'native'
  );
  delete app.settings.external_clients.clients.claude.permission_mode;
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  assert.equal(root.querySelectorAll(permissionSelector).length, 3);
  assert.equal(app.settings.external_clients.default, 'api');
  assert.ok(app.settings.external_clients.clients.antigravity.installed);
  // A modern service exposes exactly three choices. A legacy value remains
  // selected until its owner deliberately switches to a different policy.
  const conflict = '客户端授权设置已在其他窗口更改，请重新打开设置。';
  app.api = async (url, method, body) => {
    const response = await saveApi(url, method, body);
    if (method === 'PUT') {
      for (const [kind, row] of Object.entries(response.clients)) {
        const before = app.settings.external_clients.clients[kind];
        if (before.permission_revision !== row.expected_permission_revision)
          throw Error(conflict);
        row.permission_revision = before.permission_revision + 1;
        row.permission_policy_version = 2;
        row.permission_modes = before.permission_modes;
      }
    }
    return response;
  };
  const requested = {
    codex: 'task',
    claude: 'ask',
    antigravity: 'native',
    deepseek: 'auto'
  };
  for (const [kind, row] of Object.entries(
    app.settings.external_clients.clients
  )) {
    row.permission_modes = ['ask', 'auto', 'full'];
    row.permission_policy_version = 2;
    row.permission_revision = 0;
    row.permission_mode = requested[kind];
    row.name = kind;
  }
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  assert.ok(root.textContent.includes('客户端交给插件审批的请求'));
  assert.ok(root.textContent.includes('客户端和系统要求本人确认'));
  assert.ok(root.textContent.includes('重新发起该客户端正在运行的任务'));
  const controls = {};
  for (const [kind, mode] of Object.entries(requested)) {
    const panel = root.querySelector('[data-client="' + kind + '"]');
    const select = panel.querySelector(permissionSelector);
    controls[kind] = select;
    assert.equal(select.value, mode);
    assert.deepEqual(
      [...select.children].filter((o) => !o.hidden).map((o) => o.textContent),
      ['请求批准', '帮我批准', '完全访问']
    );
    if (mode === 'native' || mode === 'task')
      assert.ok(select.firstChild.textContent.includes('沿用原设置'));
    Object.defineProperty(select, 'value', { value: mode, writable: true });
  }
  const choose = (name, mode) => {
    controls[name].value = mode;
    controls[name].dispatchEvent(new window.Event('change'));
  };
  const checkButton = root.querySelector(
    '[data-client="codex"] [data-action="check-client"]'
  );
  const saveModes = async (button = checkButton) => {
    button.click();
    await tick();
    for (let i = 0; i < 20 && button.disabled; i++) await tick();
    assert.equal(button.disabled, false);
  };
  const confirmations = [];
  app.confirmProcessing = (title, message) => {
    confirmations.push(title);
    assert.ok(message.includes('修改或删除文件、其他命令及敏感操作仍需确认'));
    return confirmations.length !== 1;
  };
  calls.length = 0;
  choose('codex', 'auto');
  assert.ok(root.textContent.includes('自动批准已授权文献的只读操作'));
  choose('deepseek', 'full');
  assert.ok(root.textContent.includes('写入、其他命令及敏感操作仍需确认'));
  await saveModes();
  assert.equal(controls.deepseek.value, 'auto');
  assert.equal(calls.length, 0);
  choose('deepseek', 'full');
  await saveModes();
  const saved = calls[0].body.clients;
  assert.equal(saved.codex.permission_mode, 'auto');
  assert.equal(saved.antigravity.permission_mode, 'native');
  assert.equal(saved.claude.permission_mode, 'ask');
  assert.equal(saved.deepseek.permission_mode, 'full');
  assert.equal(saved.deepseek.confirm_full_access, true);
  for (const row of Object.values(saved))
    assert.equal(row.expected_permission_revision, 0);
  assert.ok(!saved.codex.confirm_full_access);
  calls.length = 0;
  await saveModes();
  for (const row of Object.values(calls[0].body.clients))
    assert.equal(row.expected_permission_revision, 1);
  assert.equal(calls[0].body.clients.deepseek.confirm_full_access, undefined);
  assert.deepEqual(confirmations, [
    'deepseek · 启用完全访问',
    'deepseek · 启用完全访问'
  ]);
  // A stale window must keep the revision it displayed, even when both windows
  // share the controller and the active one successfully saved newer settings.
  const other = parseHTML('<html><body></body></html>').window;
  context.ZRAClientSettings.render(app, other, other.document.body);
  const on = root.querySelector('[data-client="deepseek"] [type=checkbox]');
  on.checked = false;
  await saveModes();
  calls.length = 0;
  const stale = other.document.querySelector('[data-client="codex"]');
  await saveModes(stale.querySelector('[data-action="check-client"]'));
  assert.equal(calls[0].body.clients.deepseek.expected_permission_revision, 2);
  assert.ok(stale.textContent.includes(conflict));
  assert.equal(app.settings.external_clients.clients.deepseek.enabled, false);
  calls.length = 0;
  app.confirmProcessing = () => false;
  on.checked = true;
  await saveModes();
  assert.equal(on.checked, false);
  assert.equal(calls.length, 0);
  app.confirmProcessing = () => true;
  on.checked = true;
  await saveModes();
  assert.equal(calls[0].body.clients.deepseek.confirm_full_access, true);
  assert.equal(calls[0].body.clients.deepseek.expected_permission_revision, 3);
  // A legacy runtime accepts the same "full" value but can grant arbitrary
  // writes. Never present the narrower policy or its confirmation in that case.
  app.api = saveApi;
  for (const row of Object.values(app.settings.external_clients.clients)) {
    row.permission_modes = ['ask', 'auto', 'full'];
    delete row.permission_policy_version;
    delete row.permission_revision;
  }
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  assert.ok(root.textContent.includes('完全访问'));
  assert.ok(root.textContent.includes('旧版组件可能自动批准执行命令'));
  const legacy = root.querySelector('[data-client="codex"]');
  const legacyMode = legacy.querySelector(permissionSelector);
  Object.defineProperty(legacyMode, 'value', { value: 'full', writable: true });
  let warning;
  app.confirmProcessing = (title, message) => {
    warning = { title, message };
    return false;
  };
  calls.length = 0;
  legacy.querySelector('[data-action="check-client"]').click();
  await tick();
  assert.equal(warning.title, 'codex · 启用完全访问');
  assert.ok(warning.message.includes('向外部服务发送数据，无需逐次确认'));
  assert.equal(legacyMode.value, 'auto');
  assert.equal(calls.length, 0);
  context.ZRAI18n.init('en-US');
  assert.equal(
    context.ZRAI18n.t(conflict),
    'Client permissions changed in another window. Reopen Settings.'
  );
  for (const row of Object.values(app.settings.external_clients.clients))
    row.permission_policy_version = 2;
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  assert.ok(root.textContent.includes('Ask for approval'));
  assert.ok(root.textContent.includes('Approve for me'));
  assert.ok(root.textContent.includes('Full access'));
  assert.ok(root.textContent.includes('Writes, other commands'));
  assert.doesNotMatch(root.textContent, /[\u4e00-\u9fff]/u);
  const codex = app.settings.external_clients.clients.codex;
  codex.permission_revision = 7;
  codex.allowed_browsers = {};
  const browserWrites = [];
  app.api = async (url, method, body) => {
    if (!url.endsWith('/settings/clients')) return {};
    if (method === 'PUT') browserWrites.push(JSON.parse(JSON.stringify(body)));
    return {
      clients: {
        codex: {
          ...codex,
          permission_revision: method === 'PUT' ? 8 : 7,
          allowed_browsers:
            method === 'PUT' ? {} : { 'chrome.exe': 'Google Chrome' }
        }
      }
    };
  };
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  const clientCard = root.querySelector('[data-client="codex"]');
  clientCard.open = true;
  clientCard.dispatchEvent(new window.Event('toggle'));
  await tick();
  const revoke = clientCard.querySelector('[data-action="revoke-browser"]');
  assert.equal(revoke.textContent, 'Revoke control · Google Chrome');
  const unsaved = clientCard.querySelector('[data-field="client-model"]');
  unsaved.value = 'local-change';
  revoke.click();
  await tick();
  assert.deepEqual(browserWrites, [
    {
      clients: {
        codex: { revoke_browser: 'chrome.exe', expected_permission_revision: 7 }
      }
    }
  ]);
  assert.equal(unsaved.value, 'local-change');
  assert.equal(
    clientCard.querySelector('[data-action="revoke-browser"]'),
    null
  );
  assert.ok(
    clientCard.textContent.includes('Browser control permission revoked.')
  );
  console.log(
    'PASS: client settings, native paths, model choices, install/retry/check and sign-in'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
