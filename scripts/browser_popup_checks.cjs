const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/popup.js'),
  'utf8'
);
const BUILD = source.match(/const\s+BUILD\s*=\s*['"]([^'"]+)['"]/)[1];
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
    permission = true,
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
      request: async (p) => {
        assert.equal(
          JSON.stringify(p),
          JSON.stringify({ origins: ['https://*/*'] })
        );
        return permission;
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
    deny: () => (permission = false),
    fail: (s) => (connectError = s)
  };
}
(async () => {
  let h = setup();
  await flush();
  assert.equal(h.elements.connect.textContent, '浏览器已连接');
  assert.ok(h.elements.connect.disabled);
  assert.equal(h.elements.disconnect.disabled, false);
  await h.elements.disconnect.onclick();
  assert.equal(h.elements.connect.textContent, '授权并连接浏览器');
  h.deny();
  await h.elements.connect.onclick();
  assert.match(h.elements.status.textContent, /未授予/);
  await h.poll();
  await flush();
  assert.match(
    h.elements.status.textContent,
    /未授予/,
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
  assert.equal(h.elements.connect.textContent, 'Authorize and connect browser');
  h.deny();
  await h.elements.connect.onclick();
  assert.match(h.elements.status.textContent, /not granted|not authorized/i);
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
