// The same lifecycle contract for Chromium Chrome and Edge. No real credentials.
const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const code = fs.readFileSync(
  path.join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const event = () => ({
  handlers: [],
  addListener(f) {
    this.handlers.push(f);
  },
  async fire(...a) {
    for (const f of this.handlers) await f(...a);
  }
});
const flush = async () => {
  for (let i = 0; i < 15; i++) await new Promise(setImmediate);
};
function worker(browser, storage, permissions, tabs) {
  const ports = [],
    timers = new Map(),
    alarms = new Set(),
    scripts = [];
  let timer = 0,
    closed = 0;
  const chrome = {
    storage: {
      local: {
        get: async () => ({ ...storage }),
        set: async (v) => Object.assign(storage, v),
        remove: async (k) => delete storage[k]
      },
      session: { remove: async () => {} }
    },
    action: { setBadgeText() {} },
    permissions: {
      contains: async () => permissions.all,
      onRemoved: event(),
      onAdded: event()
    },
    alarms: {
      create: async (name) => alarms.add(name),
      clear: async (name) => alarms.delete(name),
      onAlarm: event()
    },
    runtime: {
      id: 'self',
      onMessage: event(),
      onStartup: event(),
      onInstalled: event(),
      connectNative() {
        const p = {
          onMessage: event(),
          onDisconnect: event(),
          sent: [],
          postMessage(m) {
            this.sent.push(m);
          },
          disconnect() {
            closed++;
            this.onDisconnect.fire();
          }
        };
        ports.push(p);
        return p;
      }
    },
    windows: {
      get: async () => ({ state: 'normal' }),
      update: async () => ({})
    },
    tabs: {
      query: async () => Array.from(tabs.values()),
      get: async (id) => {
        if (!tabs.has(id)) throw Error('closed');
        return tabs.get(id);
      },
      update: async (id, args) => Object.assign(tabs.get(id), args),
      create: async (args) => {
        const t = {
          id: Math.max(0, ...tabs.keys()) + 1,
          title: 'new',
          ...args
        };
        tabs.set(t.id, t);
        return t;
      },
      onCreated: event(),
      onRemoved: event(),
      onUpdated: event()
    },
    scripting: {
      executeScript: async (args) => {
        scripts.push(args);
        return [
          {
            result: { kind: 'navigation', url: tabs.get(args.target.tabId).url }
          }
        ];
      }
    }
  };
  const ctx = {
    chrome,
    URL,
    navigator: {
      userAgent: browser === 'Edge' ? 'Mozilla Edg/143' : 'Mozilla Chrome/143'
    },
    importScripts() {},
    researchPage() {},
    setTimeout(fn, ms) {
      timers.set(++timer, { fn, ms });
      return timer;
    },
    clearTimeout: (n) => timers.delete(n)
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  const request = (m) =>
    new Promise((resolve) =>
      chrome.runtime.onMessage.handlers[0](m, { id: 'self' }, resolve)
    );
  return {
    chrome,
    ctx,
    ports,
    alarms,
    scripts,
    timers,
    request,
    ready: vm.runInContext('ready', ctx),
    async tick(ms) {
      for (const [id, t] of Array.from(timers)) {
        if (t.ms === ms) {
          timers.delete(id);
          await t.fn();
        }
      }
      await flush();
    },
    get closed() {
      return closed;
    }
  };
}
(async () => {
  for (const browser of ['Chrome', 'Edge']) {
    const saved = {},
      permissions = { all: false },
      tabs = new Map([[1, { id: 1, url: 'https://kns.cnki.net/search' }]]);
    let w = worker(browser, saved, permissions, tabs);
    await w.ready;
    assert.equal(w.ports.length, 0);
    assert.ok((await w.request({ type: 'connect' })).error);
    assert.equal(
      saved.browserPaused,
      false,
      'withheld access must not be confused with a manual pause'
    );
    permissions.all = true;
    await w.chrome.permissions.onAdded.fire({ origins: ['https://*/*'] });
    await flush();
    const first = w.ports[0];
    assert.equal(saved.browserEnabled, true);
    assert.equal(first.sent[0].browser, browser);
    await first.onMessage.fire({ connected: true });
    assert.equal((await w.request({ type: 'status' })).connected, true);
    tabs.set(2, {
      id: 2,
      url: 'https://www.webofscience.com/wos/woscc/basic-search'
    });
    tabs.set(3, { id: 3, url: 'chrome://settings' });
    tabs.set(4, { id: 4, url: 'https://127.0.0.1' });
    tabs.set(5, { id: 5, url: 'https://example.com/private', incognito: true });
    for (let n = 10; n < 40; n++)
      tabs.set(n, { id: n, url: `https://example.com/paper/${n}` });
    await w.chrome.tabs.onCreated.fire(tabs.get(2));
    await w.tick(150);
    const list = first.sent.at(-1).tabs;
    assert.equal(list.length, 32);
    assert.ok(list.some((t) => t.id === 2));
    assert.equal(w.scripts.length, 0, 'inventory must not read page bodies');
    await first.onMessage.fire({
      command: { id: 'new-page', tab_id: 2, action: 'snapshot' }
    });
    await flush();
    assert.equal(
      first.sent.find((m) => m.id === 'new-page').result.kind,
      'navigation'
    );
    await first.onMessage.fire({
      command: {
        id: 'create',
        action: 'create_tab',
        url: 'https://publisher.example/paper'
      }
    });
    await flush();
    assert.equal(
      first.sent.find((m) => m.id === 'create').result.tab.url,
      'https://publisher.example/paper'
    );
    await first.onDisconnect.fire();
    await w.tick(1000);
    assert.equal(w.ports.length, 2, 'native host recovery');
    const next = w.ports[1];
    await next.onMessage.fire({ connected: true });
    await first.onDisconnect.fire();
    assert.equal(
      (await w.request({ type: 'status' })).connected,
      true,
      'stale port cannot disconnect replacement'
    );
    await first.onMessage.fire({
      command: { id: 'stale', tab_id: 1, action: 'snapshot' }
    });
    assert.ok(!next.sent.some((m) => m.id === 'stale'));
    // Service worker/browser restart retains consent, re-enumerates current IDs.
    tabs.delete(1);
    tabs.set(70, { id: 70, url: 'https://kns.cnki.net/search' });
    w = worker(browser, saved, permissions, tabs);
    await w.ready;
    assert.equal(w.ports.length, 1);
    assert.ok(w.ports[0].sent[0].tabs.some((t) => t.id === 70));
    assert.ok(!w.ports[0].sent[0].tabs.some((t) => t.id === 1));
    assert.ok(w.alarms.has('browser-reconnect'));
    await w.request({ type: 'disconnect' });
    await w.chrome.alarms.onAlarm.fire({ name: 'browser-reconnect' });
    await flush();
    assert.equal(saved.browserEnabled, false);
    assert.equal(w.ports.length, 1);
    w = worker(browser, saved, permissions, tabs);
    await w.ready;
    assert.equal(w.ports.length, 0, 'manual disconnect persists');
    await w.chrome.runtime.onInstalled.fire({ reason: 'update' });
    await w.chrome.permissions.onAdded.fire({ permissions: ['downloads'] });
    await flush();
    assert.equal(
      w.ports.length,
      0,
      'updates and permission events respect pause'
    );
    await w.request({ type: 'connect' });
    permissions.all = false;
    await w.chrome.permissions.onRemoved.fire({ origins: ['https://*/*'] });
    await flush();
    assert.equal(saved.browserEnabled, false);
    assert.equal((await w.request({ type: 'status' })).enabled, false);
    permissions.all = true;
    await w.chrome.permissions.onAdded.fire({ origins: ['https://*/*'] });
    await flush();
    assert.equal((await w.request({ type: 'status' })).enabled, true);
    // A store installation with its permissions granted needs no popup action.
    const fresh = worker(browser, {}, permissions, tabs);
    await fresh.ready;
    assert.equal(fresh.ports.length, 1, 'fresh install connects automatically');
    await fresh.chrome.runtime.onInstalled.fire({ reason: 'install' });
    await fresh.chrome.runtime.onStartup.fire();
    await flush();
    assert.equal(
      fresh.ports.length,
      1,
      'startup events do not create duplicate ports'
    );
    assert.equal(
      fresh.scripts.length,
      0,
      'connecting does not read any page body'
    );
    const previouslyPaused = worker(
      browser,
      { browserEnabled: false },
      permissions,
      tabs
    );
    await previouslyPaused.ready;
    assert.equal(
      previouslyPaused.ports.length,
      0,
      'legacy disconnect is preserved'
    );
    console.log(
      `PASS ${browser}: install-time consent, automatic connection, host recovery, restart, revoke/restore, persistent pause, no unsolicited reading`
    );
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
