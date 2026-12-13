const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const source = fs.readFileSync(
  path.join(__dirname, '../plugin/controller.js'),
  'utf8'
);

function fixture() {
  const timers = new Map();
  let next = 0;
  const context = {
    Zotero: {
      getMainWindow: () => ({
        AbortController,
        setTimeout: (fn) => {
          timers.set(++next, fn);
          return next;
        },
        clearTimeout: (id) => timers.delete(id)
      })
    }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  const app = context.ZRA;
  app.base = 'http://127.0.0.1:12345';
  app.settings = { tinyfish: { has_key: false } };
  const renders = [0, 0];
  app.visibleViews = () =>
    renders.map((_, i) => ({ renderComposer: () => renders[i]++ }));
  return { app, timers, renders };
}

(async () => {
  const { app, timers, renders } = fixture();
  let resolve,
    calls = 0;
  app.api = () => {
    calls++;
    return new Promise((r) => {
      resolve = r;
    });
  };
  const first = app.refreshBrowsers();
  assert.equal(
    app.refreshBrowsers(),
    first,
    'focus and periodic discovery share one request'
  );
  assert.equal(calls, 1);
  resolve({ sessions: [{ id: 'chrome', browser: 'Chrome', tabs: [] }] });
  await first;
  assert.equal(app.onlineReady(), true);
  assert.deepEqual(renders, [1, 1], 'all open chat views become usable');
  assert.equal(timers.size, 0);
  app.api = async () => ({
    sessions: [{ id: 'chrome', tabs: [{ title: 'changed' }] }]
  });
  await app.refreshBrowsers();
  assert.deepEqual(renders, [1, 1], 'tab changes do not repaint the composer');
  app.api = async () => ({ sessions: [] });
  await app.refreshBrowsers();
  assert.deepEqual(renders, [2, 2], 'disconnect updates every chat');
  app.api = async () => ({ sessions: [{ id: 'edge', browser: 'Edge' }] });
  await app.refreshBrowsers();
  assert.deepEqual(renders, [3, 3]);
  app.api = (_path, _method, _body, signal) =>
    new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(Error('timed out')), {
        once: true
      });
    });
  const timed = app.refreshBrowsers();
  const rejected = assert.rejects(timed, /timed out/);
  [...timers.values()][0]();
  await rejected;
  assert.equal(app.onlineReady(), false);
  assert.equal(app.browserRefresh, null);
  assert.equal(timers.size, 0);
  app.api = async () => ({ sessions: [{ id: 'reconnected' }] });
  await app.refreshBrowsers();
  assert.equal(app.onlineReady(), true, 'timeout is retryable');
  app.settings.tinyfish.has_key = true;
  const before = renders.slice();
  app.api = async () => {
    throw Error('backend restarted');
  };
  await assert.rejects(app.refreshBrowsers(), /backend restarted/);
  assert.equal(app.browserSessions.length, 0);
  assert.equal(
    app.onlineReady(),
    true,
    'cloud search remains available independently'
  );
  assert.deepEqual(renders, before);
  app.settings.tinyfish.enabled = false;
  assert.equal(
    app.onlineReady(),
    false,
    'a saved disabled key does not enable web search'
  );
  app.browserSessions = [{ id: 'browser-only', browser: 'Edge' }];
  assert.equal(
    app.onlineReady(),
    true,
    'the browser works independently of disabled TinyFish'
  );
  app.browserSessions = [];
  app.api = () =>
    new Promise((r) => {
      resolve = r;
    });
  const late = app.refreshBrowsers();
  app.destroyed = true;
  resolve({ sessions: [{ id: 'late-response' }] });
  await late;
  assert.equal(
    app.browserSessions.length,
    0,
    'a closed plugin ignores in-flight replies'
  );
  assert.equal(timers.size, 0);
  app.api = () => {
    throw Error('must not fetch after shutdown');
  };
  await app.refreshBrowsers();
  console.log(
    'PASS: automatic browser discovery, multiple chats, deduplication, disconnect, timeout, recovery and shutdown'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
