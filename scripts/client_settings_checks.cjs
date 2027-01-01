const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');

const { window } = parseHTML('<html><body><main></main></body></html>');
const context = vm.createContext({ Zotero: { launchURL() {} } });
for (const file of [
  'i18n.js',
  'settings-ui.js',
  'client-settings.js',
  'controller.js'
]) {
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
      ['codex', 'claude', 'antigravity', 'deepseek', 'workbuddy'].map(
        (kind) => [
          kind,
          {
            name: kind,
            enabled: true,
            show_thread: true,
            executable: '',
            model: '',
            permission_mode: 'native',
            detected: null,
            login_supported: true,
            model_options_supported: true,
            installed: false
          }
        ]
      )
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
  root.querySelector(
    '[data-client="antigravity"] [data-field=client-executable]'
  ).title,
  'Install agy'
);
assert.equal(
  root.querySelector('[data-client="codex"] [data-field=client-executable]')
    .title,
  '尚未找到客户端，请先安装。'
);
assert.equal(root.querySelectorAll('[data-client]').length, 5);
assert.ok(!root.textContent.includes('在聊天菜单中启用'));
for (const el of root.querySelectorAll('[data-client]')) {
  const inputs = el.querySelectorAll('input[type=checkbox]');
  assert.equal(inputs.length, 1);
  assert.equal(inputs[0].dataset.field, el.dataset.client + '-show-thread');
  assert.equal(inputs[0].checked, true);
  assert.equal(inputs[0].getAttribute('role'), 'switch');
  assert.ok(inputs[0].closest('.zra-client-visibility'));
  assert.deepEqual(
    [...el.querySelectorAll('.zra-client-field select')].map(
      (field) => field.dataset.field
    ),
    ['client-model-select', 'client-effort', 'client-permission']
  );
  assert.equal(
    el.querySelector('.zra-client-field-name label').textContent,
    '默认模型'
  );
  assert.ok(el.querySelector('.zra-client-field [role=tooltip] ol > li'));
  assert.ok(el.querySelector('.zra-client-visibility .zra-help-trigger'));
  const visibility = el.querySelector('.zra-client-visibility');
  assert.equal(
    visibility.querySelector('.zra-client-field-name label').textContent,
    '在客户端显示 Zotero 会话'
  );
  const steps = [...visibility.querySelectorAll('[role=tooltip] li')];
  assert.equal(steps.length, 2);
  assert.match(steps[0].textContent, /^开启后/);
  assert.match(steps[1].textContent, /^关闭后/);
  assert.ok(!visibility.textContent.includes('归档'));
  if (el.dataset.client === 'codex') {
    assert.ok(steps[0].textContent.includes('最近聊天'));
    assert.ok(steps[1].textContent.includes('隐藏'));
  }
  assert.ok(
    el
      .querySelector('.zra-client-links button')
      .textContent.includes('安装说明')
  );
  assert.equal(el.querySelector('.zra-client-footer .zra-help'), null);
  assert.ok(el.querySelector('.zra-client-footer .zra-client-path summary'));
  assert.ok(el.querySelector('.zra-client-footer [data-action=check-client]'));
}
assert.equal(app.chatModelChoices().length, 5);
assert.equal(app.chatModelChoices()[0].backend, 'codex');
assert.equal(
  app.chatModelTitle(app.chatModelChoices()[0]),
  'codex · 客户端默认模型'
);

assert.equal(root.querySelector('[data-field="default-client"]'), null);
const clientHelp = root.querySelector(
  '.zra-client-settings .zra-section-header [role=tooltip]'
);
assert.ok(
  clientHelp.hidden && clientHelp.textContent.includes('登录本地 Agent 客户端')
);
assert.ok(
  [...root.querySelectorAll('.zra-client-card')].every(
    (card) =>
      !card.querySelector('[data-status]').textContent &&
      card.querySelector('.zra-settings-badge').textContent === '未检测到 CLI'
  )
);
app.modelChoice = 'client:codex';
const card = root.querySelector('[data-client="codex"]');
const permissionSelector = '[data-field="client-permission"]';
assert.equal(root.querySelectorAll(permissionSelector).length, 5);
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
  assert.equal(root.querySelectorAll('[data-action="login-client"]').length, 5);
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
  assert.equal(signIn.textContent, '重新登录');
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
    'codex'
  );
  assert.equal(app.settings.external_clients.clients.codex.enabled, true);
  assert.equal(app.settings.external_clients.clients.codex.show_thread, false);
  assert.equal(app.chatModelChoices().filter((item) => item.backend).length, 5);
  assert.equal(app.settings.external_clients.default, 'codex');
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
  assert.ok(install.title.includes('1.2.3 · 98 MB'));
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
  assert.equal(root.querySelectorAll(permissionSelector).length, 4);
  assert.equal(app.settings.external_clients.default, 'codex');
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
  // A real mode value, including the client's spelling, must survive the UI.
  const direct = {
    codex: ['user', 'auto_review', 'danger-full-access'],
    claude: [
      'default',
      'acceptEdits',
      'plan',
      'auto',
      'dontAsk',
      'bypassPermissions'
    ],
    antigravity: ['request-review', 'turbo'],
    deepseek: ['read-only', 'workspace-write', 'danger-full-access'],
    workbuddy: ['default-sandbox', 'fullAccess']
  };
  const backupClients = app.settings.external_clients;
  const backupApi = app.api;
  const nextModes = {
    codex: 'auto_review',
    claude: 'plan',
    antigravity: 'turbo',
    deepseek: 'read-only',
    workbuddy: 'fullAccess'
  };
  const posted = [];
  app.settings.external_clients = JSON.parse(JSON.stringify(backupClients));
  for (const [kind, values] of Object.entries(direct)) {
    Object.assign(app.settings.external_clients.clients[kind], {
      permission_mode: 'follow',
      permission_revision: 5,
      permission_policy_version: 3,
      permission_modes: ['follow', ...values],
      ...(kind === 'deepseek' && {
        permission_mode: 'workspace-write',
        permission_modes: values,
        desktop_permission_revision: 'profile1'
      })
    });
  }
  root.replaceChildren();
  context.ZRAClientSettings.render(app, window, root);
  for (const [kind, values] of Object.entries(direct)) {
    const control = root
      .querySelector('[data-client="' + kind + '"]')
      .querySelector(permissionSelector);
    assert.deepEqual(
      [...control.children].map((o) => o.value),
      kind === 'deepseek' ? values : ['follow', ...values]
    );
    assert.equal(
      control.value,
      kind === 'deepseek' ? 'workspace-write' : 'follow'
    );
    if (kind === 'deepseek') {
      assert.deepEqual(
        [...control.children].map((o) => o.textContent),
        ['仅可查看', '工作区内修改', '完全权限']
      );
    }
    assert.ok(
      [...control.children].every(
        (o) => o.textContent.trim() && !o.textContent.includes('undefined')
      )
    );
    Object.defineProperty(control, 'value', {
      value: nextModes[kind],
      writable: true
    });
    control.dispatchEvent(new window.Event('change'));
  }
  const confirmed = [];
  app.confirmProcessing = (title, msg) => {
    assert.ok(msg.trim());
    confirmed.push(title);
    return true;
  };
  app.api = async (url, method, body) => {
    if (method === 'PUT') {
      posted.push(body.clients);
      return app.settings.external_clients;
    }
    return { ready: true, models: [] };
  };
  const saveDirect = root.querySelector(
    '[data-client="codex"] [data-action="check-client"]'
  );
  saveDirect.click();
  for (let i = 0; i < 24 && (!posted.length || saveDirect.disabled); i++)
    await tick();
  assert.equal(posted.length, 1);
  assert.equal(confirmed.length, 2);
  assert.equal(posted[0].deepseek.change_desktop_default, true);
  assert.equal(posted[0].deepseek.desktop_permission_revision, 'profile1');
  for (const [kind, value] of Object.entries(nextModes)) {
    assert.equal(posted[0][kind].permission_mode, value);
    assert.equal(posted[0][kind].expected_permission_revision, 5);
    assert.equal(
      !!posted[0][kind].confirm_full_access,
      ['antigravity', 'workbuddy'].includes(kind)
    );
  }
  app.api = backupApi;
  app.settings.external_clients = backupClients;

  const requested = {
    codex: 'task',
    claude: 'ask',
    antigravity: 'native',
    deepseek: 'auto',
    workbuddy: 'ask'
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
  assert.ok(!root.textContent.includes('客户端交给插件审批的请求'));
  assert.ok(!root.textContent.includes('客户端和系统要求本人确认'));
  assert.ok(!root.textContent.includes('重新发起该客户端正在运行的任务'));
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
  const permissionSteps = (kind) =>
    [
      ...root.querySelectorAll(
        '[data-client="' + kind + '"] .zra-client-field [role=tooltip] li p'
      )
    ]
      .filter((p) => !p.hidden)
      .map((p) => p.textContent);
  assert.equal(permissionSteps('claude').length, 2);
  choose('codex', 'auto');
  assert.equal(permissionSteps('codex').length, 3);
  assert.ok(permissionSteps('codex')[1].includes('浏览器和 Zotero'));
  choose('deepseek', 'full');
  assert.equal(permissionSteps('deepseek').length, 3);
  assert.ok(permissionSteps('deepseek')[1].includes('检索命令'));
  assert.ok(permissionSteps('deepseek')[2].includes('修改或删除文件'));
  await saveModes();
  assert.equal(controls.deepseek.value, 'auto');
  assert.deepEqual(permissionSteps('deepseek'), permissionSteps('codex'));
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
  assert.equal(app.settings.external_clients.clients.deepseek.enabled, true);
  assert.equal(
    app.settings.external_clients.clients.deepseek.show_thread,
    false
  );
  calls.length = 0;
  app.confirmProcessing = () => false;
  for (const el of root.querySelectorAll('[data-client]'))
    el.querySelector('input[type=checkbox]').checked = false;
  await saveModes();
  for (const row of Object.values(calls[0].body.clients)) {
    assert.equal(row.enabled, true);
    assert.equal(row.show_thread, false);
    assert.equal(row.confirm_full_access, undefined);
  }
  assert.equal(calls[0].body.clients.deepseek.expected_permission_revision, 3);
  assert.equal(app.chatModelChoices().filter((item) => item.backend).length, 5);
  app.confirmProcessing = () => true;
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
  assert.ok(root.textContent.includes('editing or deleting files'));
  assert.ok(root.textContent.includes('Codex Recents'));
  assert.equal(
    root.querySelectorAll('.zra-client-visibility .zra-client-field-name label')
      .length,
    5
  );
  for (const label of root.querySelectorAll(
    '.zra-client-visibility .zra-client-field-name label'
  ))
    assert.equal(label.textContent, 'Show Zotero conversations in this client');
  assert.equal(root.querySelector('.zra-client-links .zra-help'), null);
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
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, '../plugin/chat-view.js'), 'utf8'),
    context
  );
  const doc = window.document;
  const el = (tag = 'div') => doc.createElement(tag);
  const view = Object.assign(Object.create(context.ZRAChatView.prototype), {
    doc,
    win: { getSelection: () => null },
    details: new Map(),
    el,
    app: { safeHTML: (_, node, html) => (node.innerHTML = html) },
    restoreGroup() {},
    restoreBody() {},
    watchBody() {}
  });
  const text = '请点击“登录 WorkBuddy”完成直连授权，桌面端登录不会自动同步。';
  for (const locale of ['en-US', 'zh-CN']) {
    context.ZRAI18n.init(locale, locale);
    for (const status of ['failed', 'completed']) {
      for (const html of ['', '<p>' + text + '</p>']) {
        const row = {
          body: el(),
          meta: el(),
          hint: el(),
          incomplete: el(),
          quoted: el(),
          stamp: el()
        };
        view.updateItem(row, { role: 'assistant', status, html, text });
        if (status === 'failed' && locale === 'en-US')
          assert.match(row.body.textContent, /^Click “Sign in to WorkBuddy”/);
        else assert.equal(row.body.textContent, text);
      }
    }
  }
  // Neither a modern nor a legacy server needs a separate Codex routing switch.
  assert.equal(
    root.querySelector('[data-field="codex-desktop-connection"]'),
    null
  );
  const desktopApp = Object.create(app);
  desktopApp.settings = {
    external_clients: {
      default: 'codex',
      clients: {
        codex: {
          name: 'Codex',
          enabled: true,
          executable: '',
          show_thread: false,
          desktop_connection: false,
          desktop_epoch: 4,
          permission_mode: 'danger-full-access',
          permission_modes: [
            'follow',
            'user',
            'auto_review',
            'danger-full-access'
          ],
          permission_policy_version: 3,
          permission_revision: 9
        },
        claude: {
          name: 'Claude Code',
          enabled: true,
          show_thread: true,
          executable: ''
        }
      }
    }
  };
  const desktopWrites = [];
  desktopApp.confirmProcessing = () =>
    assert.fail('No new full access request');
  desktopApp.api = async (url, method, body) => {
    if (method !== 'PUT') return { ready: true, message: 'Connected' };
    desktopWrites.push(body.clients);
    const { clients } = desktopApp.settings.external_clients;
    return {
      default: 'codex',
      clients: {
        ...clients,
        codex: {
          ...clients.codex,
          ...body.clients.codex,
          permission_revision: clients.codex.permission_revision + 1
        }
      }
    };
  };
  for (const enabled of [true, false]) {
    context.ZRAI18n.init(enabled ? 'en-US' : 'zh-CN');
    const panel = window.document.createElement('div');
    root.append(panel);
    context.ZRAClientSettings.render(desktopApp, window, panel);
    const field = panel.querySelector(
      '[data-field="codex-desktop-connection"]'
    );
    assert.equal(panel.querySelectorAll('input[type=checkbox]').length, 2);
    assert.equal(field, null);
    for (const btn of panel.querySelectorAll('[data-action="check-client"]'))
      assert.equal(btn.textContent, enabled ? 'Save' : '保存');
    panel
      .querySelector('[data-client="codex"] [data-action="check-client"]')
      .click();
    await tick();
    const saved = desktopWrites.at(-1);
    assert.ok(!('desktop_connection' in saved.codex));
    assert.equal(saved.codex.show_thread, false);
    assert.equal(saved.codex.expected_permission_revision, enabled ? 9 : 10);
    assert.equal(saved.codex.permission_mode, 'danger-full-access');
    assert.ok(!('confirm_full_access' in saved.codex));
    assert.ok(!('desktop_epoch' in saved.codex));
    assert.ok(!('desktop_connection' in saved.claude));
    panel.remove();
  }
  assert.equal(desktopWrites.length, 2);
  console.log(
    'PASS: client settings, native paths, model choices, install/retry/check and sign-in'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
