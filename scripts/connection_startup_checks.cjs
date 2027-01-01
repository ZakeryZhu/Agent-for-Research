const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict');
const source = fs.readFileSync(
  require('path').join(__dirname, '../plugin/controller.js'),
  'utf8'
);
async function check({
  failedHeartbeat = false,
  closeDuringLoad = false
} = {}) {
  let warmed = false,
    loaded = false,
    rendered = false,
    timers = 0;
  const requests = [];
  const win = {
    AbortController,
    setTimeout: (fn) => setTimeout(fn, 10),
    clearTimeout,
    setInterval: () => ++timers,
    fetch: async (url, options) => {
      requests.push(url.split('/').at(-1));
      const wait = warmed ? 0 : 65;
      await new Promise((resolve, reject) => {
        const timer = setTimeout(resolve, wait);
        options.signal?.addEventListener(
          'abort',
          () => {
            clearTimeout(timer);
            reject(new DOMException('Aborted', 'AbortError'));
          },
          { once: true }
        );
      });
      warmed = true;
      if (url.endsWith('/lifecycle') && failedHeartbeat)
        throw Error('temporary heartbeat failure');
      const value = url.endsWith('/settings')
        ? { connections: [{ id: 'saved-model' }] }
        : url.endsWith('/conversations')
          ? { conversations: [{ id: 'restored-chat' }] }
          : {};
      if (closeDuringLoad && url.endsWith('/settings')) app.destroyed = true;
      return { ok: true, json: async () => value };
    }
  };
  const context = {
    Zotero: { getMainWindow: () => win },
    IOUtils: {
      readUTF8: async () =>
        JSON.stringify({
          service: 'zotero-research-agent',
          protocol: 1,
          port: 23951
        })
    }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  const app = context.ZRA;
  app.namespace = 'fixture';
  app.base = 'http://127.0.0.1:23951';
  app.token = 'synthetic';
  app.probeBackend = async () => {};
  app.runtimeStatus = () => {};
  app.refreshBrowsers = async () => {};
  app.getPref = () => 'restored-chat';
  app.load = async (cid) => {
    assert.equal(cid, 'restored-chat');
    loaded = true;
  };
  app.scheduleSync = () => {};
  app.updateIndexStatus = async () => {};
  app.render = () => {
    rendered = true;
  };
  const result = await app.connectBackend(false);
  assert.equal(requests[0], 'settings');
  assert.equal(result, !closeDuringLoad);
  assert.equal(loaded, !closeDuringLoad);
  assert.equal(rendered, !closeDuringLoad);
  assert.equal(app.settings.connections[0].id, 'saved-model');
  if (closeDuringLoad) assert.equal(timers, 0);
  else {
    assert.equal(timers, 2);
    assert.equal(app.lifecycleLost, failedHeartbeat);
    assert.equal(app.conversations.length, 1);
  }
}
async function checkRetry() {
  const timers = new Map();
  const delays = [];
  const win = {
    setTimeout(fn, delay) {
      const id = delays.push(delay);
      timers.set(id, fn);
      return id;
    },
    clearTimeout: (id) => timers.delete(id)
  };
  const context = { Zotero: { getMainWindow: () => win }, zraT: (s) => s };
  vm.createContext(context);
  vm.runInContext(source, context);
  const app = context.ZRA;
  let consent = false;
  let ready = false;
  const calls = [];
  app.runtimeStatus = () => {};
  app.getPref = (key) => key === 'launchConsent' && consent;
  app.connectBackend = async (launch, recovery) => {
    calls.push([launch, recovery]);
    if (!ready) throw Error('not ready');
    app.lifecycleLost = false;
    return true;
  };
  app.autoConnect();
  app.scheduleReconnect(Error('offline'));
  assert.equal(calls.length + timers.size, 0);
  consent = true;
  app.autoConnect();
  const first = app.connectionTask;
  assert.equal(first, app.connect(true));
  await assert.rejects(first, /not ready/);
  assert.deepEqual(calls, [[true, false]]);
  async function tick() {
    app.scheduleReconnect(Error('repeated heartbeat'));
    assert.equal(timers.size, 1);
    const [[id, retry]] = timers.entries();
    timers.delete(id);
    retry();
    if (ready) await app.connectionTask;
    else await assert.rejects(app.connectionTask, /not ready/);
  }
  for (let i = 0; i < 5; i++) await tick();
  assert.deepEqual(delays, [2000, 4000, 8000, 16000, 30000, 30000]);
  ready = true;
  await tick();
  assert.deepEqual(calls.at(-1), [true, true]);
  assert.equal(timers.size, 0);
  assert.equal(app.reconnectAttempts, 0);
  app.scheduleReconnect(Error('lost'));
  assert.equal(delays.at(-1), 2000);
  app.scheduleReconnect({
    code: 'unsupported_backend',
    message: 'incompatible'
  });
  app.autoConnect();
  assert.equal(timers.size, 0);
  assert.equal(calls.length, 7);
  app.reconnectBlocked = false;
  app.destroyed = true;
  app.autoConnect();
  app.scheduleReconnect(Error('closed'));
  assert.equal(timers.size, 0);
  assert.equal(calls.length, 7);
}
(async () => {
  await checkRetry();
  await check();
  await check({ failedHeartbeat: true });
  await check({ closeDuringLoad: true });
  console.log(
    'PASS: cold profile initialization outlives heartbeat deadline; transient heartbeat does not hide saved models/history; closing cannot resume startup'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
