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
    activations = [],
    removed = [];
  const tabs = new Map([
    [1, { id: 1, windowId: 7, url: 'https://kns.cnki.net/search' }],
    [2, { id: 2, windowId: 7, url: 'https://www.webofscience.com/search' }],
    [3, { id: 3, windowId: 8, url: 'https://example.org/user', active: true }]
  ]);
  let needs = false,
    publisherGate = false,
    releaseFocus = null,
    holdFocus = false,
    releaseCreate = null,
    holdCreate = false,
    nextTab = 20;
  const port = {
    onMessage: event(),
    onDisconnect: event(),
    postMessage: (m) => messages.push(m)
  };
  const chrome = {
    storage: {
      local: {
        get: async () => ({ browserEnabled: true }),
        set: async () => {},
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
        if (holdCreate) await new Promise((r) => (releaseCreate = r));
        const t = { id: nextTab++, windowId: 7, status: 'complete', ...args };
        tabs.set(t.id, t);
        assert.equal(
          t.active,
          false,
          'research pages are created in the background'
        );
        return t;
      },
      query: async () => [...tabs.values()],
      get: async (id) => {
        if (!tabs.has(id)) throw Error('closed');
        return tabs.get(id);
      },
      update: async (id, args) => {
        if ('active' in args) activations.push({ id, ...args });
        return Object.assign(tabs.get(id), args);
      },
      remove: async (id) => {
        removed.push(id);
        tabs.delete(id);
        chrome.tabs.onRemoved.handlers.forEach((fn) => fn(id));
      },
      onRemoved: event(),
      onCreated: event(),
      onUpdated: event(),
      onActivated: event()
    },
    windows: {
      get: async () => ({ state: 'minimized' }),
      update: async (id, args) => {
        if (args.focused && holdFocus)
          await new Promise((r) => (releaseFocus = r));
        windows.push({ id, ...args });
        return {};
      }
    },
    scripting: {
      executeScript: async ({ target, args }) => {
        const url = tabs.get(target.tabId).url;
        let result = {
          kind: 'article',
          url,
          candidates: [
            {
              title: 'Actual article',
              url,
              sections: [{ text: 'Original text' }]
            }
          ]
        };
        if (needs || (publisherGate && url.includes('publisher.example')))
          result = { status: 'needs_user', url };
        else if (args[0] === 'search_entry') result = { ready: true };
        else if (args[0] === 'search') result = { await_results: true };
        else if (url.includes('bing.com'))
          result = { ...result, kind: 'results', query: 'rhetoric' };
        return [{ result }];
      }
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
      const t = setTimeout(fn, ms <= 350 ? 0 : ms);
      t.unref();
      return t;
    }
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  await vm.runInContext('ready', ctx);
  async function wait(fn) {
    for (let i = 0; i < 400; i++) {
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
  async function create(id) {
    return (
      await command({ id, action: 'create_tab', url: 'https://www.bing.com/' })
    ).tab.id;
  }
  async function snapshot(id, tab, lease) {
    return command({ id, action: 'snapshot', tab_id: tab, lease_id: lease });
  }
  async function finish(lease) {
    return command({
      id: 'finish-' + lease,
      action: 'finish_research',
      lease_id: lease
    });
  }

  await snapshot('a', 1, 'A');
  await snapshot('b', 2, 'B');
  await finish('A');
  await finish('B');
  assert.deepEqual(
    windows,
    [],
    'reading and finishing never focus or minimize windows'
  );
  assert.deepEqual(activations, [], 'snapshots do not activate tabs');
  assert.deepEqual(removed, [], 'user-owned tabs remain open');

  const search = await create('new-search');
  const results = await command({
    id: 'search',
    action: 'search',
    tab_id: search,
    lease_id: 'search',
    query: 'rhetoric'
  });
  assert.equal(results.candidates.length, 1);
  const source = await command({
    id: 'source',
    action: 'open',
    tab_id: search,
    lease_id: 'search',
    url: 'https://example.org/article'
  });
  assert.equal(source.candidates[0].sections[0].text, 'Original text');
  assert.equal(
    (await snapshot('read-again', search, 'search')).url,
    'https://example.org/article'
  );
  assert.deepEqual(windows, []);
  assert.deepEqual(
    activations,
    [],
    'search, source open and reading all stay backgrounded'
  );
  assert.equal(
    (await finish('search')).closed,
    2,
    'owned search and reading tabs are cleaned up'
  );
  assert.ok(tabs.has(1) && tabs.has(2) && tabs.has(3));

  const left = await create('left'),
    right = await create('right');
  await snapshot('left-read', left, 'left');
  await snapshot('right-read', right, 'right');
  assert.equal((await finish('left')).closed, 1);
  assert.ok(tabs.has(right), 'finishing one task leaves another task intact');
  assert.equal((await finish('right')).closed, 1);

  const selected = await create('selected');
  await snapshot('selected-read', selected, 'selected');
  tabs.get(selected).active = true;
  chrome.tabs.onActivated.handlers.forEach((fn) => fn({ tabId: selected }));
  tabs.get(selected).active = false;
  assert.equal((await finish('selected')).closed, 0);
  assert.ok(tabs.has(selected), 'takeover survives switching away');
  const current = await create('current');
  await snapshot('current-read', current, 'current');
  tabs.get(current).active = true;
  assert.equal((await finish('current')).closed, 0);
  assert.ok(
    tabs.has(current),
    'a delayed activation event cannot close the current tab'
  );

  needs = true;
  assert.equal((await snapshot('login', 1, 'login')).status, 'needs_user');
  assert.equal(windows.length, 1, 'first manual gate may be shown');
  assert.equal(windows[0].state, 'normal');
  await snapshot('login-poll', 1, 'login');
  assert.equal(
    windows.length,
    1,
    'waiting polls do not repeatedly steal focus'
  );
  await finish('login');
  needs = false;
  publisherGate = true;
  const gated = await command({
    id: 'publisher',
    action: 'open',
    tab_id: 2,
    lease_id: 'publisher',
    url: 'https://publisher.example/paper.pdf',
    from_url: 'https://publisher.example/article'
  });
  assert.equal(gated.status, 'needs_user');
  assert.equal(gated.retry_action, true);
  assert.equal(
    (await snapshot('publisher-poll', 2, 'publisher')).status,
    'needs_user'
  );
  assert.equal(windows.length, 2);
  const gatedTab = activations.at(-1).id;
  assert.equal((await finish('publisher')).closed, 0);
  assert.ok(tabs.has(gatedTab), 'manual page survives completion');
  publisherGate = false;

  holdCreate = true;
  send({
    id: 'late-open',
    action: 'open',
    tab_id: 2,
    lease_id: 'late',
    url: 'https://example.org/late'
  });
  await wait(() => releaseCreate);
  send({ id: 'finish-late', action: 'finish_research', lease_id: 'late' });
  holdCreate = false;
  releaseCreate();
  await wait(() => messages.some((m) => m.id === 'finish-late'));
  assert.equal(
    messages.find((m) => m.id === 'late-open').result.status,
    'cancelled'
  );
  assert.equal(messages.find((m) => m.id === 'finish-late').result.closed, 1);

  releaseCreate = null;
  holdCreate = true;
  send({
    id: 'cancel-create',
    action: 'create_tab',
    url: 'https://www.bing.com/'
  });
  await wait(() => releaseCreate);
  send({
    id: 'cancel-create-control',
    action: 'cancel',
    target: 'cancel-create'
  });
  const countBeforeCancel = tabs.size;
  holdCreate = false;
  releaseCreate();
  await wait(() => messages.some((m) => m.id === 'cancel-create'));
  assert.equal(
    tabs.size,
    countBeforeCancel,
    'cancelled unbound creation leaves no orphan'
  );

  needs = true;
  holdFocus = true;
  send({ id: 'race', action: 'snapshot', tab_id: 2, lease_id: 'race' });
  await wait(() => releaseFocus);
  send({ id: 'finish-race', action: 'finish_research', lease_id: 'race' });
  holdFocus = false;
  releaseFocus();
  await wait(() => messages.some((m) => m.id === 'finish-race'));
  assert.ok(
    !windows.some((x) => x.state === 'minimized'),
    'completion never minimizes, including cancellation races'
  );
  assert.ok(!windows.some((x) => x.id === 8), 'unrelated window is untouched');
  console.log(
    `PASS ${browser}: background search/read, safe cleanup, concurrent tasks, user takeover, manual gates, cancellation races`
  );
}
(async () => {
  await test('Chrome');
  await test('Edge');
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
