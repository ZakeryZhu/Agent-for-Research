const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/popup.js'),
  'utf8'
);
// Exercise the shipped popup against the shipped worker's actual build. A
// popup-derived fixture hid mismatches that repeatedly reloaded real browsers.
const worker = fs.readFileSync(
  path.join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const BUILD = worker.match(/const\s+BUILD\s*=\s*['"]([^'"]+)['"]/)[1];
const flush = async () => {
  for (let n = 0; n < 8; n++) await new Promise(setImmediate);
};
function setup(
  state = { build: BUILD, enabled: true, connected: true, tabs: [{ id: 7 }] },
  saved = {},
  locale = null
) {
  const elements = Object.fromEntries(
    ['status', 'connect', 'disconnect'].map((k) => [
      k,
      { textContent: '', disabled: false }
    ])
  );
  let interval,
    reloads = 0,
    connectError = '';
  const chrome = {
    tabs: {
      query: async () => {
        throw Error('popup must not depend on the active page');
      }
    },
    storage: {
      local: {
        get: async () => ({ ...saved }),
        set: async (v) => Object.assign(saved, v)
      }
    },
    permissions: {
      request: async () => {
        throw Error('No permission prompt belongs in the popup');
      }
    },
    runtime: {
      reload: () => reloads++,
      sendMessage: async (m) => {
        if (m.type === 'status') return state;
        if (m.type === 'connect') {
          if (connectError) return { error: connectError };
          state.enabled = true;
          state.connected = true;
          return { ok: true };
        }
        state.enabled = false;
        state.connected = false;
        return { ok: true };
      }
    }
  };
  const context = {
    chrome,
    URL,
    navigator: { language: locale },
    document: {
      documentElement: {},
      body: {
        nodeType: 1,
        tagName: 'BODY',
        hasAttribute: () => false,
        childNodes: []
      },
      getElementById: (k) => elements[k]
    },
    setInterval: (f) => (interval = f)
  };
  vm.createContext(context);
  if (locale)
    vm.runInContext(
      fs.readFileSync(
        path.join(__dirname, '../browser-extension/i18n.js'),
        'utf8'
      ),
      context
    );
  vm.runInContext(source, context);
  return {
    elements,
    state,
    saved,
    poll: () => interval(),
    get reloads() {
      return reloads;
    },
    fail: (s) => (connectError = s)
  };
}
(async () => {
  let h = setup();
  await flush();
  assert.equal(
    h.reloads,
    0,
    'the packaged popup must accept the packaged worker'
  );
  assert.equal(h.elements.connect.textContent, '浏览器已连接');
  assert.ok(h.elements.connect.disabled);
  assert.equal(h.elements.disconnect.disabled, false);
  assert.equal(
    h.elements.connect.hidden,
    true,
    'connected users need no connect button'
  );
  assert.equal(h.elements.disconnect.hidden, false);
  assert.doesNotMatch(
    fs.readFileSync(
      path.join(__dirname, '../browser-extension/popup.html'),
      'utf8'
    ),
    /id="downloads"|授权并连接浏览器/
  );
  await h.elements.disconnect.onclick();
  assert.equal(h.elements.connect.textContent, '恢复连接');
  assert.equal(h.elements.connect.hidden, false);
  h.fail('本机组件暂不可用');
  await h.elements.connect.onclick();
  assert.match(h.elements.status.textContent, /本机组件暂不可用/);
  await h.poll();
  await flush();
  assert.match(
    h.elements.status.textContent,
    /本机组件暂不可用/,
    'poll must preserve action error'
  );
  h = setup({ build: BUILD, connected: false, tabs: [], error: '' });
  await flush();
  await h.elements.connect.onclick();
  assert.equal(h.elements.connect.textContent, '浏览器已连接');
  h = setup({
    build: BUILD,
    enabled: true,
    connected: false,
    tabs: [{ id: 7 }],
    error: 'Host not found'
  });
  await flush();
  assert.equal(h.elements.connect.textContent, '立即重试连接');
  assert.equal(h.elements.connect.disabled, false);
  h = setup({
    connected: true,
    tabs: [{ id: 7, url: 'https://kns.cnki.net/kns8s/search' }]
  });
  await flush();
  assert.equal(h.reloads, 1);
  assert.equal(h.saved.reloadAttempt, BUILD);
  assert.equal(h.saved.pendingUpdate, undefined);
  await h.poll();
  assert.equal(h.reloads, 1);
  h = setup(
    { enabled: true, connected: true, tabs: [{ id: 7 }] },
    { reloadAttempt: BUILD }
  );
  await flush();
  assert.equal(h.reloads, 0);
  assert.match(h.elements.status.textContent, /更新尚未生效/);
  h = setup(undefined, {}, 'en-GB');
  await flush();
  assert.equal(h.elements.connect.textContent, 'Browser connected');
  await h.elements.disconnect.onclick();
  assert.equal(h.elements.connect.textContent, 'Resume connection');
  await h.elements.connect.onclick();
  assert.equal(h.elements.connect.hidden, true);
  h = setup(undefined, { uiLocale: 'zh-CN' }, 'en-GB');
  await flush();
  assert.equal(h.elements.connect.textContent, '浏览器已连接');
  h = setup(undefined, { uiLocale: 'en-US' }, 'zh-CN');
  await flush();
  assert.equal(h.elements.connect.textContent, 'Browser connected');
  console.log(
    'PASS: connected label, disconnect, permission error persists, reconnect, one-shot update, no reload loop'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
