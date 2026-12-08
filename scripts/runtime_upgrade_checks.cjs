const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function fixture({
  version = '0.3.60',
  legacy = false,
  busy = false,
  downloadFails = false
} = {}) {
  let now = 0,
    stopping = false;
  const events = [];
  const health = () => ({
    service: 'zotero-research-agent',
    version,
    protocol: 1,
    capabilities: [
      'model_discovery_v1',
      ...(legacy ? [] : ['runtime_upgrade_v1'])
    ]
  });
  const win = {
    AbortController,
    setTimeout,
    clearTimeout,
    fetch: async (url, options) => {
      assert.equal(options.headers.Authorization, 'Bearer synthetic');
      if (url.endsWith('/health')) {
        if (stopping) throw Error('old service stopped');
        return { ok: true, json: async () => health() };
      }
      assert.ok(url.endsWith('/update/prepare'));
      assert.ok(events.includes('verified download'));
      events.push('handover');
      const payload = JSON.parse(options.body);
      assert.equal(payload.expected_version, version);
      assert.equal(payload.target_version, '0.3.61');
      if (busy)
        return {
          ok: false,
          status: 409,
          json: async () => ({ detail: 'runtime_busy' })
        };
      stopping = true;
      return { ok: true, json: async () => ({ state: 'stopping' }) };
    }
  };
  const context = vm.createContext({
    Date: { now: () => now },
    Zotero: {
      getMainWindow: () => win,
      Promise: {
        delay: async () => {
          now += 1000;
        }
      }
    },
    IOUtils: {
      readJSON: async (p) =>
        p === 'pairing.json'
          ? { protocol: 1, token: 'synthetic' }
          : { service: 'zotero-research-agent', protocol: 1, port: 23951 }
    }
  });
  for (const file of ['runtime-installer.js', 'controller.js'])
    vm.runInContext(
      fs.readFileSync(path.join(__dirname, '../plugin', file), 'utf8'),
      context
    );
  const runtime = context.ZRARuntime,
    app = context.ZRA;
  runtime.version = '0.3.61';
  app.homeFile = (p) => p;
  app.runtimeStatus = () => {};
  runtime.prepare = async () => {
    if (downloadFails) throw Error('download failed');
    events.push('verified download');
    return '/verified/launcher';
  };
  runtime.start = async (_app, launcher) => {
    assert.equal(launcher, '/verified/launcher');
    events.push('start');
    version = '0.3.61';
    stopping = false;
  };
  return { app, runtime, events };
}

(async () => {
  let f = fixture();
  await assert.rejects(
    f.app.probeBackend(),
    (e) => e.code === 'backend_upgrade'
  );
  assert.equal(f.app.base, null);
  await f.runtime.upgrade(f.app);
  assert.deepEqual(f.events, ['verified download', 'handover', 'start']);
  await f.app.probeBackend();
  assert.equal(f.app.base, 'http://127.0.0.1:23951');
  f = fixture({ downloadFails: true });
  await assert.rejects(f.runtime.upgrade(f.app), /download failed/);
  assert.deepEqual(f.events, []);
  f = fixture({ busy: true });
  await assert.rejects(f.runtime.upgrade(f.app), /后台仍在使用中/);
  assert.equal(f.events.includes('start'), false);
  f = fixture({ legacy: true });
  await assert.rejects(f.runtime.upgrade(f.app), /重启电脑/);
  assert.deepEqual(f.events, ['verified download']);
  f = fixture({ version: '0.3.62' });
  await assert.rejects(
    f.app.probeBackend(),
    (e) => e.code === 'unsupported_backend'
  );
  assert.deepEqual(f.events, []);
  f = fixture({ version: 'unknown' });
  await assert.rejects(
    f.app.probeBackend(),
    (e) => e.code === 'unsupported_backend'
  );
  f = fixture();
  f.app.destroyed = true;
  await f.runtime.upgrade(f.app);
  assert.equal(f.events.includes('handover'), false);
  console.log(
    'PASS: runtime version handshake, verified staging, idle handover, download failure, busy timeout, legacy migration and no downgrade'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
