const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const event = () => ({
  handlers: [],
  addListener(fn) {
    this.handlers.push(fn);
  }
});

async function fixture(mode = 'recover') {
  const events = [],
    removed = [],
    results = [],
    timers = new Set();
  const tabs = new Map([
    [
      1,
      {
        id: 1,
        url: 'https://kns.cnki.net/kns8s/search',
        active: true,
        status: 'complete'
      }
    ]
  ]);
  let submitted = false;
  const port = { postMessage: (m) => results.push(m) };
  const chrome = {
    storage: {
      local: {
        get: async () => ({ browserPaused: true }),
        remove: async () => {}
      },
      session: { remove: async () => {} }
    },
    runtime: { onMessage: event(), onStartup: event() },
    alarms: { onAlarm: event() },
    permissions: { contains: async () => true, onRemoved: event() },
    tabs: {
      get: async (id) => {
        if (!tabs.has(id)) throw Error('closed');
        return tabs.get(id);
      },
      query: async () => [...tabs.values()],
      create: async (args) => {
        assert.equal(
          args.url,
          tabs.get(1).url,
          'recovery uses the observed URL'
        );
        assert.equal(args.active, false, 'recovery never steals focus');
        const tab = { id: tabs.size + 1, status: 'complete', ...args };
        tabs.set(tab.id, tab);
        events.push({ action: 'create', tab: tab.id });
        if (mode === 'cancel')
          vm.runInContext("cancelled.add('search')", context);
        return tab;
      },
      remove: async (id) => {
        removed.push(id);
        tabs.delete(id);
        chrome.tabs.onRemoved.handlers.forEach((fn) => fn(id));
      },
      update: async () => {
        throw Error('must not navigate or activate the user tab');
      },
      onCreated: event(),
      onRemoved: event(),
      onUpdated: event()
    },
    scripting: {
      executeScript: async ({ target, args }) => {
        const [action] = args,
          tab = target.tabId;
        events.push({ action, tab });
        if (
          (tab === 1 && mode !== 'mutation') ||
          (mode === 'both_frozen' && tab === 2) ||
          (mode === 'mutation' && action === 'search')
        )
          return new Promise(() => {});
        if (action === 'search_entry') return [{ result: { ready: true } }];
        if (action === 'search' || action === 'next') {
          submitted = true;
          return [{ result: { acted: true, reuse_results: true } }];
        }
        return [
          {
            result: {
              url: tabs.get(tab).url,
              search_ready: true,
              loading: false,
              kind: submitted ? 'results' : 'navigation',
              candidates: submitted
                ? [
                    {
                      title: 'Actual result',
                      url: 'https://kns.cnki.net/kcms2/article'
                    }
                  ]
                : []
            }
          }
        ];
      }
    }
  };
  const context = vm.createContext({
    chrome,
    URL,
    console,
    importScripts() {},
    researchPage() {},
    nativePort: port,
    setTimeout(fn, ms) {
      if (ms === 120000) return null;
      const id = setTimeout(
        () => {
          timers.delete(id);
          fn();
        },
        ms >= 10000 ? 8 : 0
      );
      timers.add(id);
      return id;
    },
    clearTimeout(id) {
      timers.delete(id);
      clearTimeout(id);
    }
  });
  vm.runInContext(source, context);
  await vm.runInContext('ready', context);
  vm.runInContext('enabled = true; port = nativePort;', context);
  const run = (id, action) =>
    vm.runInContext(
      `run({ id: '${id}', action: '${action}', tab_id: 1, generation: 0, lease_id: 'lease', query: 'machine learning' })`,
      context
    );
  return {
    context,
    events,
    removed,
    results,
    tabs,
    run,
    close: () => timers.forEach(clearTimeout)
  };
}

(async () => {
  const recovered = await fixture();
  try {
    await recovered.run('search', 'search');
    assert.equal(
      recovered.results.find((m) => m.id === 'search').result.candidates[0]
        .title,
      'Actual result'
    );
    assert.deepEqual(
      recovered.events.filter((e) => e.action === 'search'),
      [{ action: 'search', tab: 2 }]
    );
    assert.deepEqual(
      Array.from(
        await vm.runInContext('tabs()', recovered.context),
        (t) => t.id
      ),
      [1],
      'companion is not offered as a separate task tab'
    );
    await recovered.run('next', 'next');
    assert.deepEqual(
      recovered.events.filter((e) => e.action === 'next'),
      [{ action: 'next', tab: 2 }],
      'pagination stays on recovered results'
    );
    await recovered.run('finish', 'finish_research');
    assert.deepEqual(
      recovered.removed,
      [2],
      'only the task companion is closed'
    );
    assert.equal(vm.runInContext('searchTabs.size', recovered.context), 0);
    assert.equal(recovered.tabs.get(1).active, true);
  } finally {
    recovered.close();
  }

  for (const mode of ['mutation', 'cancel', 'both_frozen']) {
    const test = await fixture(mode);
    try {
      await test.run('search', 'search');
      const response = test.results.find((m) => m.id === 'search').result;
      assert.ok(response.error || response.status === 'cancelled', mode);
      assert.equal(
        test.events.filter((e) => e.action === 'create').length,
        mode === 'mutation' ? 0 : 1,
        'never repeatedly clone a failing page'
      );
      assert.equal(
        test.events.filter((e) => e.action === 'search').length,
        mode === 'mutation' ? 1 : 0,
        'never replay a submitted action or proceed after cancellation'
      );
      await test.run('finish', 'finish_research');
      assert.ok(test.tabs.has(1), 'user tab is preserved');
      assert.equal(test.tabs.size, 1, 'temporary tab is cleaned up');
    } finally {
      test.close();
    }
  }
  console.log(
    'PASS: frozen search recovery, background-only clone, pagination, cancellation, no mutation replay and scoped cleanup'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
