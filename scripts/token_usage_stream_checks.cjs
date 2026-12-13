/* Consume real backend SSE in the plugin decoder when a recording is supplied. */
const fs = require('node:fs'),
  path = require('node:path'),
  vm = require('node:vm'),
  assert = require('node:assert/strict');
const cid = 'chat-a',
  tid = 'task-a';
const fixture = process.argv[2]
  ? JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
  : {
      cid,
      tid,
      stream:
        'data: ' +
        JSON.stringify({
          type: 'token_usage',
          conversation_id: cid,
          task_id: tid,
          token_usage: {
            revision: [1, 9],
            total_tokens: 1040,
            cache_hit_rate: 0.8
          }
        }) +
        '\n\n'
    };
const event = fixture.stream
  .split('\n\n')
  .filter(Boolean)
  .map((s) => JSON.parse(s.slice(6)))
  .find((e) => e.type === 'token_usage');
assert.ok(event);
let stream = fixture.stream,
  renders = 0;
const context = {
  Zotero: {
    getMainWindow: () => ({
      AbortController,
      TextDecoder,
      fetch: async () => new Response(stream)
    })
  }
};
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/controller.js'), 'utf8'),
  context
);
const a = context.ZRA;
a.conversation = fixture.cid;
a.base = 'http://127.0.0.1';
a.path = (p) => p;
a.render = () => {};
a.addProgress = () => {};
a.visibleViews = () => [
  { renderTokenUsage: () => renders++, renderContextUsage: () => {} }
];
a.api = async () => ({ conversations: [] });
a.error = (e) => {
  throw Error(e);
};
(async () => {
  assert.equal(a.tokenUsage.has(fixture.cid), false);
  await a.stream(fixture.cid, fixture.tid);
  assert.equal(
    a.tokenUsage.get(fixture.cid)?.total_tokens,
    1040,
    'First turn SSE must make usage visible without reloading'
  );
  assert.equal(a.tokenUsage.get(fixture.cid)?.cache_hit_rate, 0.8);
  assert.ok(renders > 0);
  const receipt = a.tokenUsage.get(fixture.cid);
  const encode = (e) => 'data: ' + JSON.stringify(e) + '\n\n';
  stream = encode({
    ...event,
    task_id: 'wrong-task',
    token_usage: { revision: [99, 99], total_tokens: 99 }
  });
  await a.stream(fixture.cid, fixture.tid);
  assert.equal(
    a.tokenUsage.get(fixture.cid),
    receipt,
    'Do not accept another task receipt'
  );
  const next = { ...receipt, revision: [2, 100], total_tokens: 2040 };
  stream = encode({ ...event, token_usage: next });
  a.conversation = 'chat-b';
  const before = renders;
  await a.stream(fixture.cid, fixture.tid);
  assert.equal(
    renders,
    before,
    'Background chat receipt must not render in the active chat'
  );
  assert.equal(a.tokenUsage.has('chat-b'), false);
  a.conversation = fixture.cid;
  assert.equal(
    a.tokenUsage.get(fixture.cid).total_tokens,
    2040,
    'Follow-up totals survive switching chats'
  );
  a.adoptTokenUsage(fixture.cid, receipt);
  assert.equal(
    a.tokenUsage.get(fixture.cid).total_tokens,
    2040,
    'Stale reload cannot erase the new receipt'
  );
  console.log(
    'PASS: real usage SSE, first turn, cache, follow-up, chat isolation, stale history'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
