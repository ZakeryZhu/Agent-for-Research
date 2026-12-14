const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { parseHTML } = require('linkedom');
const { window } = parseHTML('<html><body></body></html>');
const context = vm.createContext({ ZRAI18n: { t: (text) => text } });
for (const file of ['controller.js', 'chat-view.js'])
  vm.runInContext(
    fs.readFileSync(
      require('node:path').join(__dirname, '../plugin', file),
      'utf8'
    ),
    context
  );
const app = context.ZRA;
const view = Object.create(context.ZRAChatView.prototype);
view.doc = window.document;
view.app = app;
view.el = (tag, text, cls) => app.el(window.document, tag, text, cls);
view.clientRequest = window.document.body.appendChild(view.el('section'));
app.conversation = 'chat-1';
app.active = 'task-1';
app.render = () => view.renderClientRequest();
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
  app.active = null;
  app.render();
  assert.equal(view.clientRequest.hidden, true);
  assert.equal(view.clientRequest.textContent, '');
  console.log(
    'PASS: explicit choices, custom answers, drafts, retries, task routing and escaped action details'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
