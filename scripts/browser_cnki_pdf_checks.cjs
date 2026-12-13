const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, '../browser-extension');
const order = 'https://bar.cnki.net/bar/download/order?id=signed-paper';
const nonce = 'a'.repeat(32);
const parent = {
  url: 'https://kns.cnki.net/kcms2/article/abstract?v=record',
  kind: 'article',
  links: [{ url: order, text: 'PDF下载' }]
};
function setup() {
  let listener,
    permitted = true,
    clicked = 0;
  const searches = [],
    suggestions = [],
    cancellations = [],
    items = new Map();
  const event = () => ({ addListener() {} });
  const item = {
    id: 17,
    url: order,
    finalUrl: 'https://docdown.cnki.net/paper.pdf',
    referrer: 'https://kns.cnki.net/',
    startTime: new Date().toISOString(),
    state: 'complete',
    danger: 'safe',
    exists: true,
    fileSize: 100,
    filename:
      'C:\\Users\\researcher\\Downloads\\Agent-for-Research\\' + nonce + '.pdf'
  };
  const chrome = {
    storage: {
      local: {
        get: async () => ({ browserEnabled: false }),
        remove: async () => {}
      },
      session: { remove: async () => {} }
    },
    runtime: { id: 'test', onStartup: event(), onMessage: event() },
    permissions: { contains: async () => permitted, onRemoved: event() },
    alarms: { onAlarm: event() },
    tabs: { onRemoved: event(), onCreated: event(), onUpdated: event() },
    downloads: {
      onDeterminingFilename: {
        addListener: (f) => {
          assert.equal(listener, undefined);
          listener = f;
        }
      },
      search: async (q) => {
        assert.deepEqual(Object.keys(q), ['id']);
        searches.push(q.id);
        return items.has(q.id) ? [items.get(q.id)] : [];
      },
      cancel: async (id) => cancellations.push(id)
    }
  };
  const context = {
    chrome,
    URL,
    importScripts() {},
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval
  };
  vm.createContext(context);
  vm.runInContext(
    fs.readFileSync(path.join(root, 'background.js'), 'utf8'),
    context
  );
  const c = {
    id: 'read',
    lease_id: 'lease',
    generation: 0,
    deadline: Date.now() + 5000,
    native_download_id: nonce
  };
  context.page = async (id, action, args) => {
    assert.equal(id, 202);
    assert.equal(action, 'follow_link');
    assert.equal(args.url, order);
    clicked++;
    const unrelated = { ...item, id: 99, url: 'https://example.org/user.pdf' };
    listener(unrelated, (value) => {
      assert.equal(value, undefined);
    });
    items.set(item.id, item);
    listener(item, (value) => suggestions.push(value));
    return { acted: true };
  };
  return {
    context,
    c,
    item,
    searches,
    suggestions,
    cancellations,
    deny: () => (permitted = false),
    clicked: () => clicked,
    emit: (i) => listener(i, (value) => suggestions.push(value))
  };
}
(async () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(root, 'manifest.json'))
  );
  assert.ok(manifest.permissions.includes('downloads'));
  assert.deepEqual(manifest.host_permissions, ['https://*/*']);
  assert.equal(manifest.optional_permissions, undefined);
  let h = setup();
  await vm.runInContext('ready', h.context);
  vm.runInContext('enabled = true', h.context);
  assert.equal(
    h.context.observedCnkiPDF(order.replace('signed-paper', 'expired'), parent),
    order
  );
  assert.equal(
    h.context.observedCnkiPDF(order, {
      ...parent,
      links: [{ url: order, text: 'CAJ下载' }]
    }),
    ''
  );
  assert.equal(
    h.context.observedCnkiPDF(order, {
      ...parent,
      url: 'https://evil.example/'
    }),
    ''
  );
  assert.equal(
    h.context.observedCnkiPDF(order, {
      ...parent,
      links: [...parent.links, ...parent.links]
    }),
    ''
  );
  const result = await h.context.downloadCnkiPDF(order, 202, h.c);
  assert.equal(result.status, 'native_pdf_ready');
  assert.equal(result.path, h.item.filename);
  assert.deepEqual(h.searches, [17]);
  assert.equal(
    h.suggestions[0].filename,
    'Agent-for-Research/' + nonce + '.pdf'
  );
  assert.equal(h.clicked(), 1);
  h.emit({ ...h.item, id: 88 });
  assert.equal(
    h.suggestions.at(-1),
    undefined,
    'finished tasks cannot rename later user downloads'
  );
  h.deny();
  await assert.rejects(
    h.context.downloadCnkiPDF(order, 202, h.c),
    /尚未授予下载权限/
  );
  assert.equal(h.clicked(), 1, 'no download before consent');
  for (const [patch, message] of [
    [{ filename: 'C:\\Users\\researcher\\secret.pdf' }, /路径已更改/],
    [{ fileSize: 33 * 1024 * 1024 }, /大小限制/],
    [{ finalUrl: 'https://elsewhere.example/paper.pdf' }, /未核实/],
    [{ danger: 'file', state: 'in_progress' }, /已阻止/],
    [{ state: 'interrupted', error: 'USER_CANCELED' }, /USER_CANCELED/]
  ]) {
    h = setup();
    await vm.runInContext('ready', h.context);
    vm.runInContext('enabled = true', h.context);
    Object.assign(h.item, patch);
    await assert.rejects(h.context.downloadCnkiPDF(order, 202, h.c), message);
    if (patch.state === 'in_progress') assert.deepEqual(h.cancellations, [17]);
  }
  h = setup();
  await vm.runInContext('ready', h.context);
  vm.runInContext('enabled = true', h.context);
  await assert.rejects(
    h.context.downloadCnkiPDF(order, 202, {
      ...h.c,
      native_download_id: '../private'
    }),
    /本机 PDF/
  );
  assert.equal(h.clicked(), 0);
  console.log(
    'PASS: install-time download consent, observed native PDF click, exact download matching, unrelated downloads unchanged, bounded file, blocked/changed/cancelled download rejected'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
