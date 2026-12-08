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
(async () => {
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
