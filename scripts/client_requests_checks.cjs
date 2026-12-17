const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');
const { window } = parseHTML('<html><body></body></html>');
const context = vm.createContext({});
for (const file of ['i18n.js', 'controller.js', 'chat-view.js'])
  vm.runInContext(
    fs.readFileSync(
      require('node:path').join(__dirname, '../plugin', file),
      'utf8'
    ),
    context
  );
const app = context.ZRA;
const realApi = app.api;
function makeView(doc) {
  const v = Object.create(context.ZRAChatView.prototype);
  v.doc = doc;
  v.app = app;
  v.el = (tag, text, cls) => app.el(doc, tag, text, cls);
  v.clientRequest = doc.body.appendChild(v.el('section'));
  return v;
}
const view = makeView(window.document);
const second = makeView(parseHTML('<html><body></body></html>').document);
app.conversation = 'chat-1';
app.active = 'task-1';
app.render = () => {
  view.renderClientRequest();
  second.renderClientRequest();
};
const calls = [];
app.api = async (url, method, payload) => {
  calls.push({ url, method, payload });
  return { ok: true };
};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
function question(id) {
  app.clientRequests.set(app.active, {
    id,
    client: 'Codex',
    title: 'Choose sources',
    questions: [
      {
        id: 'scope',
        question: 'Which sources?',
        options: [
          { label: 'Local' },
          { label: 'Web', description: 'Current sources' }
        ]
      }
    ],
    options: [
      { id: 'submit', label: 'Submit' },
      { id: 'cancel', label: 'Cancel' }
    ]
  });
  app.render();
}
(async () => {
  question('q1');
  assert.equal(view.clientRequest.hidden, false);
  const radios = view.clientRequest.querySelectorAll('input[type=radio]');
  assert.equal(radios.length, 2);
  assert.equal(
    [...radios].some((input) => input.checked),
    false
  );
  assert.equal(calls.length, 0);
  radios[1].checked = true;
  radios[1].dispatchEvent(new window.Event('change'));
  app.render();
  assert.equal(
    view.clientRequest.querySelectorAll('input[type=radio]')[1],
    radios[1]
  );
  view.clientRequest.querySelector('[data-client-answer=submit]').click();
  await tick();
  assert.equal(calls.length, 1);
  assert.ok(
    calls[0].url.endsWith(
      '/conversations/chat-1/tasks/task-1/client-requests/q1'
    )
  );
  assert.equal(calls[0].payload.answers.scope, 'Web');
  assert.equal(view.clientRequest.hidden, true);
  question('q2');
  const custom = view.clientRequest.querySelector('[data-question-id=scope]');
  custom.value = 'Compare both';
  custom.dispatchEvent(new window.Event('input'));
  app.render();
  assert.equal(
    view.clientRequest.querySelector('[data-question-id=scope]').value,
    'Compare both'
  );
  app.api = async () => {
    throw Error('temporary connection failure');
  };
  view.clientRequest.querySelector('[data-client-answer=submit]').click();
  await tick();
  assert.ok(
    view.clientRequest.textContent.includes('temporary connection failure')
  );
  assert.equal(custom.value, 'Compare both');
  assert.equal(view.clientRequest.querySelector('button').disabled, false);
  app.active = 'task-2';
  app.clientRequests.set(app.active, {
    id: 'permission',
    title: 'Native command',
    action: 'exampleqa / show_card <img src=x>',
    scope_note: 'Session access affects later calls.',
    detail: '<img src=x onerror=alert(1)>',
    options: [
      { id: 'allow', label: 'Allow once' },
      { id: 'session', label: 'Allow for this session' },
      { id: 'reject', label: 'Reject' }
    ]
  });
  app.render();
  assert.equal(view.clientRequest.querySelector('img'), null);
  assert.ok(
    view.clientRequest.querySelector('details pre').textContent.includes('<img')
  );
  assert.ok(
    view.clientRequest
      .querySelector('.zra-client-action')
      .textContent.includes('exampleqa')
  );
  assert.ok(
    view.clientRequest
      .querySelector('.zra-client-scope')
      .textContent.includes('later calls')
  );
  assert.equal(view.clientRequest.querySelector('details').open, false);
  assert.equal(calls.length, 1);
  app.api = async (url, method, payload) =>
    calls.push({ url, method, payload });
  view.clientRequest.querySelector('[data-client-answer=session]').click();
  await tick();
  assert.equal(calls[1].payload.option, 'session');
  assert.ok(calls[1].url.endsWith('/tasks/task-2/client-requests/permission'));
  app.clientRequests.set(app.active, {
    id: 'scope-1',
    client: 'Antigravity',
    title: '打开检索页',
    action: 'https://search.example.org/find · water',
    scope_note: 'Only this search endpoint for this task.',
    detail: 'osascript ' + 'x'.repeat(2000),
    options: [
      { id: 'yes', label: '允许本次' },
      { id: 'task_similar', label: '本轮允许同类操作' },
      { id: 'no', label: '拒绝' },
      { id: 'cancel', label: '取消' }
    ]
  });
  app.render();
  assert.equal(view.clientRequest.querySelector('details').open, false);
  assert.equal(view.clientRequest.querySelectorAll('pre').length, 1);
  assert.ok(
    !view.clientRequest
      .querySelector('strong')
      .textContent.includes('osascript')
  );
  assert.ok(
    view.clientRequest
      .querySelector('.zra-client-action')
      .textContent.includes('water')
  );
  assert.equal(calls.length, 2);
  view.clientRequest.querySelector('[data-client-answer=task_similar]').click();
  await tick();
  assert.equal(calls[2].payload.option, 'task_similar');
  assert.ok(calls[2].url.endsWith('/tasks/task-2/client-requests/scope-1'));
  question('private-answer');
  view.clientRequest.querySelector('[data-question-id=scope]').value =
    'private';
  view.clientRequest.querySelector('[data-client-answer=cancel]').click();
  await tick();
  assert.equal(calls.at(-1).payload.option, 'cancel');
  assert.equal(Object.keys(calls.at(-1).payload.answers).length, 0);

  context.ZRAI18n.init('en-US');
  const show = (id, repeat = false) => {
    app.clientRequests.set(app.active, {
      id,
      client: 'Codex',
      title: '客户端请求操作确认',
      action: 'Allow Codex to use Google Chrome?',
      scope_note: repeat
        ? '客户端仅提供单次授权，后续访问可能需要再次确认。'
        : '此授权由客户端管理，可能延续到其他网站。关闭客户端连接后可能需要重新授权。',
      repeat,
      options: [
        { id: 'allow', label: '允许本次' },
        ...(!repeat ? [{ id: 'session', label: '允许本会话' }] : []),
        { id: 'reject', label: '拒绝' }
      ]
    });
    app.render();
    assert.doesNotMatch(view.clientRequest.textContent, /[\u4e00-\u9fff]/u);
  };
  const button = (id, v = view) =>
    v.clientRequest.querySelector('[data-client-answer=' + id + ']');
  const stop = (v = view) =>
    v.clientRequest.querySelector('[data-action=stop-client-task]');
  const requests = [];
  let complete;
  app.api = (url, method, payload) =>
    new Promise((resolve) => {
      requests.push({ url, method, payload });
      complete = resolve;
    });
  show('native-session');
  assert.equal(button('session').textContent, 'Allow for this session');
  assert.equal(stop(), null);
  assert.ok(
    view.clientRequest.textContent.includes('may extend to other sites')
  );
  const stale = button('session');
  stale.click();
  stale.click();
  button('reject', second).click();
  await tick();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].payload.option, 'session');
  assert.ok(button('allow').disabled && button('reject', second).disabled);
  // A new prompt can arrive before the first POST has finished.
  show('repeat', true);
  complete({ ok: true });
  await tick();
  stale.click();
  await tick();
  assert.equal(requests.length, 1);
  assert.equal(button('session'), null);
  assert.equal(button('allow').disabled, false);
  assert.ok(view.clientRequest.textContent.includes('one-time access'));
  assert.ok(view.clientRequest.textContent.includes('previous decision'));
  assert.equal(stop().textContent, 'Stop this turn');
  const pendingApi = app.api;
  app.api = async () => {
    throw Error('Stop failed');
  };
  stop().click();
  await tick();
  assert.ok(view.clientRequest.textContent.includes('Stop failed'));
  assert.equal(stop(second).disabled, false);
  app.api = pendingApi;
  stop().click();
  stop(second).click();
  button('allow').click();
  await tick();
  assert.equal(requests.length, 2);
  assert.ok(requests[1].url.endsWith('/tasks/task-2/stop'));
  assert.ok(stop().disabled && button('allow', second).disabled);
  complete({ ok: true });
  await tick();
  assert.ok(view.clientRequest.hidden && second.clientRequest.hidden);

  // Exercise real HTTP status handling. Validation failures stay editable.
  app.api = realApi;
  app.base = 'http://127.0.0.1';
  app.token = 'test';
  let status;
  const main = {
    AbortController,
    TextDecoder,
    fetch: async () => ({
      ok: false,
      status,
      json: async () => ({ detail: 'Invalid response' })
    })
  };
  context.Zotero = { getMainWindow: () => main };
  for (status of [422, 409, 404, 410]) {
    app.active = 'task-' + status;
    show('expired-' + status);
    button('reject').click();
    await tick();
    assert.equal(view.clientRequest.hidden, status !== 422);
    assert.equal(second.clientRequest.hidden, status !== 422);
    if (status === 422) {
      assert.equal(button('reject', second).disabled, false);
      assert.ok(view.clientRequest.textContent.includes('Invalid response'));
    }
  }
  const emit = async (tid, event) => {
    const data = { task_id: tid, conversation_id: 'chat-1', ...event };
    main.fetch = async () =>
      new Response('data: ' + JSON.stringify(data) + '\n\n');
    await app.stream('chat-1', tid);
  };
  await emit('task-410', {
    type: 'client_request',
    request: { id: 'expired-410' }
  });
  await emit('task-2', {
    type: 'client_request',
    request: { id: 'after-stop' }
  });
  assert.ok(!app.clientRequests.has('task-410'));
  assert.ok(!app.clientRequests.has('task-2'));
  app.conversation = 'chat-2';
  await emit('task-422', { type: 'error' });
  await emit('task-2', { type: 'stopped' });
  assert.ok(!app.clientRequests.has('task-422'));
  assert.ok(!app.settledClientRequests.has('task-2'));
  app.active = null;
  app.render();
  assert.equal(view.clientRequest.hidden, true);
  assert.equal(view.clientRequest.textContent, '');
  console.log(
    'PASS: client requests, two-window deduplication, expiration, native sessions, repeated requests and cancellation'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
