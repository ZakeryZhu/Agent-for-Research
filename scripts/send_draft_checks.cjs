const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict');
const source = fs.readFileSync(
  require('path').join(__dirname, '../plugin/controller.js'),
  'utf8'
);
function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => {
    resolve = a;
    reject = b;
  });
  return { promise, resolve, reject };
}
function setup() {
  const context = {
    Zotero: { getMainWindow: () => ({ AbortController }) },
    ZRAShots: { wire: (q) => q },
    Services: { uuid: { generateUUID: () => 'synthetic-request' } }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  const a = context.ZRA,
    selection = deferred(),
    submitted = [];
  a.conversation = 'chat-a';
  a.getPref = (_key, fallback) => fallback;
  a.draft = '这出自哪篇文献';
  a.quote = { text: 'Cheng 的学位论文', source_message_id: 210 };
  a.render = () => {};
  a.selectedModelChoice = () => ({
    model: 'model',
    id: 'choice',
    connection: 'connection'
  });
  a.selectedReasoning = () => 'default';
  a.selection = () => selection.promise;
  a.nativeDiscovery = async () => ({ source_ids: [], matches: [] });
  a.addProgress = () => {};
  a.load = async () => {};
  a.stream = () => {};
  a.refreshStatus = () => {};
  a.api = async (path, method, body) => {
    if (path.endsWith('/authorization')) return { rules: [{ library_id: 1 }] };
    submitted.push(body);
    return { task_id: 'task', id: 'chat-new' };
  };
  return { a, selection, submitted };
}
(async () => {
  let { a, selection, submitted } = setup(),
    quote = a.quote;
  let sending = a.send(a.draft, true);
  assert.equal(a.draft, '');
  assert.equal(a.quote, null);
  assert.equal(a.submittingText, '这出自哪篇文献');
  assert.equal(a.submittingQuote, quote);
  await a.send('duplicate');
  assert.equal(submitted.length, 0);
  a.draft = '下一条问题';
  selection.resolve({ mode: 'current' });
  await sending;
  assert.equal(submitted[0].quote, quote);
  assert.equal(submitted[0].online_search, true);
  assert.equal(a.draft, '下一条问题');
  ({ a, selection, submitted } = setup());
  a.selectedModelChoice = () => ({
    id: 'client:codex',
    connection: 'client:codex',
    model: '',
    backend: 'codex'
  });
  const skill = { name: 'custom', content: 'Use a timeline', enabled: true };
  a.supportsSkills = true;
  a.skills = { entries: [skill] };
  a.selectedSkill = skill;
  a.pickedPapers = ['one', 'two'];
  let choice;
  a.selection = (selected) => {
    choice = selected;
    return selection.promise;
  };
  sending = a.send('从 Zotero 使用 Codex', true);
  a.pickedPapers = [];
  selection.resolve({ mode: 'attachments', source_ids: ['one', 'two'] });
  await sending;
  assert.deepEqual(choice, ['one', 'two']);
  assert.deepEqual(
    { ...submitted[0].custom_skill },
    { name: skill.name, content: skill.content }
  );
  assert.equal(a.selectedSkill, null);
  assert.equal(submitted[0].question, '从 Zotero 使用 Codex');
  assert.equal(submitted[0].agent_backend, 'codex');
  assert.equal(submitted[0].model_choice, null);
  assert.equal(submitted[0].online_search, false);
  ({ a, selection } = setup());
  a.skills = { entries: [skill] };
  a.selectedSkill = skill;
  await assert.rejects(a.send(a.draft), /自定义技能/);
  a.supportsSkills = true;
  sending = a.send(a.draft);
  selection.reject(Error('scope failure'));
  await assert.rejects(sending);
  assert.equal(a.selectedSkill, skill);
  assert.equal(a.draft, '这出自哪篇文献');
  assert.equal(a.quote.source_message_id, 210);
  assert.equal(a.submitting, false);
  const disabled = { ...skill, enabled: false };
  a.skills.entries = [disabled];
  await assert.rejects(a.send(a.draft), /技能列表已变化/);
  a.selectedSkill = disabled;
  await assert.rejects(a.send(a.draft), /技能列表已变化/);
  assert.equal(a.draft, '这出自哪篇文献');
  ({ a, selection } = setup());
  sending = a.send(a.draft);
  a.draft = '新草稿';
  selection.reject(Error('failure'));
  await assert.rejects(sending);
  assert.equal(a.draft, '新草稿');
  a.recoverDraft();
  assert.equal(a.draft, '这出自哪篇文献');
  a.recoverDraft();
  assert.equal(a.draft, '新草稿');
  ({ a, selection } = setup());
  sending = a.send(a.draft);
  a.drafts.set('chat-a', { text: '', quote: null });
  a.conversation = 'chat-b';
  a.draft = '另一个聊天';
  selection.reject(Error('failure'));
  await assert.rejects(sending);
  assert.equal(a.draft, '另一个聊天');
  assert.equal(a.drafts.get('chat-a').text, '这出自哪篇文献');
  ({ a, selection } = setup());
  a.load = async () => {
    throw Error('reload failed after accept');
  };
  sending = a.send(a.draft);
  selection.resolve({});
  await assert.rejects(sending);
  assert.equal(a.draft, '');
  assert.equal(a.quote, null);
  assert.equal(a.active, 'task');
  ({ a, selection } = setup());
  a.conversation = null;
  sending = a.send(a.draft);
  a.draft = '创建时的新草稿';
  selection.resolve({});
  await sending;
  assert.equal(a.drafts.get('chat-new').text, '创建时的新草稿');
  // Cancel while scope resolution is blocked. A late result must not POST.
  ({ a, selection, submitted } = setup());
  sending = a.send(a.draft);
  await a.stopCurrent();
  await sending;
  assert.equal(a.submitting, false);
  assert.equal(a.draft, '这出自哪篇文献');
  assert.equal(a.quote.source_message_id, 210);
  selection.resolve({});
  await new Promise((r) => setImmediate(r));
  assert.equal(submitted.length, 0);
  // Cancel native discovery, then send again before the old native promise returns.
  ({ a, selection, submitted } = setup());
  const native = deferred();
  let nativeEntered = false;
  a.nativeDiscovery = () => {
    nativeEntered = true;
    return native.promise;
  };
  sending = a.send(a.draft);
  selection.resolve({});
  while (!nativeEntered) await new Promise((r) => setImmediate(r));
  await a.stopCurrent();
  await sending;
  a.nativeDiscovery = async () => ({ source_ids: [], matches: [] });
  const retry = a.send(a.draft);
  native.resolve({ source_ids: ['old-result'], matches: [] });
  await retry;
  assert.equal(submitted.length, 1);
  assert.deepEqual(Array.from(submitted[0].native_source_ids), []);
  // Task POST cancellation is carried to its actual ID, not discarded.
  ({ a, selection } = setup());
  const post = deferred();
  const stops = [];
  let posting = false;
  a.api = async (path, _method, _body) => {
    if (path.endsWith('/authorization')) return { rules: [{ library_id: 1 }] };
    if (path.endsWith('/stop')) {
      stops.push(path);
      return { requested: true };
    }
    posting = true;
    return post.promise;
  };
  sending = a.send(a.draft);
  selection.resolve({});
  while (!posting) await new Promise((r) => setImmediate(r));
  await a.stopCurrent();
  assert.equal(a.submission.cancelled, true);
  assert.equal(stops.length, 0);
  post.resolve({ task_id: 'accepted-late' });
  await sending;
  assert.equal(stops.length, 1);
  assert.ok(stops[0].includes('/chat-a/tasks/accepted-late/stop'));
  assert.equal(a.draft, '');
  // Stop remains possible while accepted-task history is still loading.
  ({ a, selection } = setup());
  const history = deferred(),
    stopGate = deferred();
  let loading = false,
    streaming = false,
    stopCalls = 0;
  a.load = async () => {
    loading = true;
    return history.promise;
  };
  a.stream = () => {
    streaming = true;
  };
  a.api = async (path) => {
    if (path.endsWith('/authorization')) return { rules: [{ library_id: 1 }] };
    if (path.endsWith('/stop')) {
      stopCalls++;
      return stopGate.promise;
    }
    return { task_id: 'running' };
  };
  sending = a.send(a.draft);
  selection.resolve({});
  while (!loading) await new Promise((r) => setImmediate(r));
  assert.equal(streaming, true);
  assert.equal(a.submitting, true);
  assert.equal(a.active, 'running');
  const stopping = a.stopCurrent(),
    secondStop = a.stopCurrent();
  assert.equal(stopCalls, 1);
  stopGate.resolve({ requested: true });
  await Promise.all([stopping, secondStop]);
  history.resolve();
  await sending;
  assert.equal(a.submitting, false);
  // A late running snapshot cannot undo a received stopped/completed event.
  const full = {
    Zotero: { getMainWindow: () => ({ AbortController }) },
    ZRAShots: { cancel: () => {} }
  };
  vm.createContext(full);
  vm.runInContext(source, full);
  const c = full.ZRA;
  c.conversation = 'chat-a';
  c.api = async (p) =>
    p.endsWith('/conversations')
      ? { conversations: [] }
      : {
          messages: [
            { id: 2, role: 'assistant', status: 'running', task_id: 'done' }
          ]
        };
  c.setPref = () => {};
  c.restoreChatModel = () => {};
  c.render = () => {};
  c.stream = () => {
    throw Error('Finished task restarted stream');
  };
  c.terminalMessages = new Map([
    [
      'done',
      {
        cid: 'chat-a',
        message: {
          id: 2,
          role: 'assistant',
          status: 'stopped',
          task_id: 'done',
          text: 'partial'
        }
      }
    ]
  ]);
  await c.load('chat-a');
  assert.equal(c.active, null);
  assert.equal(c.messages[0].status, 'stopped');
  console.log(
    'PASS: immediate clear; exact quote snapshot; duplicate guard; failure restore; concurrent edits; chat switch; accepted reload failure; new-chat draft'
  );
  console.log(
    'PASS: cancel scope; cancel native search; late completion cannot resubmit; cancel in-flight POST; stop before history load; stop deduplication; stale history preserves terminal event'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
