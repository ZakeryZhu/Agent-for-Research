const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict');
const code = fs.readFileSync(
  require('path').join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const event = () => ({
  handlers: [],
  addListener(fn) {
    this.handlers.push(fn);
  }
});
async function test(browser) {
  const messages = [],
    windows = [],
    tabs = new Map([
      [1, { id: 1, windowId: 7, url: 'https://kns.cnki.net/search' }],
      [2, { id: 2, windowId: 7, url: 'https://www.webofscience.com/search' }],
      [3, { id: 3, windowId: 8, url: 'https://example.org/user' }]
    ]);
  let needs = false,
    releaseFocus = null,
    holdFocus = false,
    publisherGate = false;
  let nextTab = 20;
  const port = {
    onMessage: event(),
    onDisconnect: event(),
    postMessage: (m) => messages.push(m)
  };
  const chrome = {
    storage: {
      local: {
        get: async () => ({ browserEnabled: true }),
        remove: async () => {}
      },
      session: { remove: async () => {} }
    },
    permissions: { contains: async () => true, onRemoved: event() },
    runtime: {
      id: 'fixture',
      onMessage: event(),
      onStartup: event(),
      connectNative: () => port
    },
    alarms: { create: async () => {}, onAlarm: event() },
    tabs: {
      create: async (args) => {
        const t = { id: nextTab++, windowId: 7, ...args };
        tabs.set(t.id, t);
        return t;
      },
      query: async () => [...tabs.values()],
      get: async (id) => tabs.get(id),
      update: async (id, args) => Object.assign(tabs.get(id), args),
      onRemoved: event(),
      onCreated: event(),
      onUpdated: event()
    },
    windows: {
      get: async () => ({ state: 'normal' }),
      update: async (id, args) => {
        if (args.focused && holdFocus)
          await new Promise((r) => (releaseFocus = r));
        windows.push({ id, ...args });
        return {};
      }
    },
    scripting: {
      executeScript: async ({ target }) => [
        {
          result:
            needs || (publisherGate && target.tabId >= 20)
              ? { status: 'needs_user', url: tabs.get(target.tabId).url }
              : { kind: 'article', url: tabs.get(target.tabId).url }
        }
      ]
    }
  };
  const ctx = {
    chrome,
    URL,
    navigator: { userAgent: browser === 'Edge' ? 'Edg/143' : 'Chrome/143' },
    importScripts() {},
    researchPage() {},
    clearTimeout,
    setTimeout(fn, ms) {
      const t = setTimeout(fn, ms);
      t.unref();
      return t;
    }
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  await vm.runInContext('ready', ctx);
  async function wait(fn) {
    for (let i = 0; i < 300; i++) {
      if (fn()) return;
      await new Promise((r) => setTimeout(r, 5));
    }
    throw Error('timeout');
  }
  function send(c) {
    port.onMessage.handlers[0]({ command: c });
  }
  async function command(c) {
    send(c);
    await wait(() => messages.some((m) => m.id === c.id));
    return messages.find((m) => m.id === c.id).result;
  }
  await command({ id: 'a', action: 'snapshot', tab_id: 1, lease_id: 'A' });
  await command({ id: 'b', action: 'snapshot', tab_id: 2, lease_id: 'B' });
  assert.equal(
    (await command({ id: 'fa', action: 'finish_research', lease_id: 'A' }))
      .minimized,
    0,
    'other task retains shared window'
  );
  assert.equal(
    (await command({ id: 'fb', action: 'finish_research', lease_id: 'B' }))
      .minimized,
    1
  );
  assert.deepEqual(
    windows.filter((x) => x.state === 'minimized'),
    [{ id: 7, state: 'minimized' }]
  );
  assert.ok(
    !windows.some((x) => x.id === 8),
    'unrelated browser window is untouched'
  );
  needs = true;
  await command({
    id: 'login',
    action: 'snapshot',
    tab_id: 1,
    lease_id: 'login'
  });
  assert.equal(
    (
      await command({
        id: 'flogin',
        action: 'finish_research',
        lease_id: 'login'
      })
    ).minimized,
    0,
    'keep manual verification visible'
  );
  needs = false;
  publisherGate = true;
  const gated = await command({
    id: 'publisher',
    action: 'open',
    tab_id: 1,
    lease_id: 'publisher',
    url: 'https://publisher.example/paper.pdf',
    from_url: 'https://publisher.example/article'
  });
  assert.equal(gated.status, 'needs_user');
  assert.equal(gated.retry_action, true);
  const poll = await command({
    id: 'publisher-poll',
    action: 'snapshot',
    tab_id: 1,
    lease_id: 'publisher'
  });
  assert.equal(
    poll.status,
    'needs_user',
    'polls the publisher companion, never the old search tab'
  );
  assert.equal(
    (
      await command({
        id: 'publisher-finish',
        action: 'finish_research',
        lease_id: 'publisher'
      })
    ).minimized,
    0,
    'publisher challenge remains visible'
  );
  publisherGate = false;
  holdFocus = true;
  send({ id: 'race', action: 'snapshot', tab_id: 2, lease_id: 'race' });
  await wait(() => releaseFocus);
  send({ id: 'frace', action: 'finish_research', lease_id: 'race' });
  holdFocus = false;
  releaseFocus();
  await wait(() => messages.some((m) => m.id === 'frace'));
  assert.equal(
    windows.at(-1).state,
    'minimized',
    'late focus completes before return'
  );
  assert.equal(
    messages.find((m) => m.id === 'race').result.status,
    'cancelled',
    'released task cannot keep operating'
  );
  console.log(
    `PASS ${browser}: owned window return, concurrent tasks, unrelated windows, verification, cancel/focus race`
  );
}
(async () => {
  await test('Chrome');
  await test('Edge');
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
