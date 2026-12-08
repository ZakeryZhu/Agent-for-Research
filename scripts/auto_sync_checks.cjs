const fs = require('node:fs'),
  vm = require('node:vm'),
  assert = require('node:assert/strict'),
  path = require('node:path');
const win = { performance, setTimeout, clearTimeout, AbortController };
let uuid = 0,
  auth = { rules: [{ library_id: 1, collection_key: 'OLD' }] },
  snapshots = [];
const items = new Map();
for (let id = 1; id <= 3; id++)
  items.set(id, { id, isAttachment: () => true, isPDFAttachment: () => true });
const ctx = {
  Services: { uuid: { generateUUID: () => '{id-' + ++uuid + '}' } },
  Zotero: {
    getMainWindow: () => win,
    debug: () => {},
    Libraries: {
      getAll: () => [{ libraryID: 1, libraryType: 'user' }],
      get: () => ({ waitForDataLoad: async () => {} })
    },
    Items: {
      getAsync: async (id) => items.get(id),
      getAll: async () => [...items.values()]
    }
  }
};
vm.createContext(ctx);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/controller.js'), 'utf8'),
  ctx
);
(async () => {
  const a = ctx.ZRA;
  a.namespace = 'fixture';
  a.base = 'local';
  a.updateIndexStatus = async () => {};
  a.scheduleSync = () => {};
  const prefs = new Map();
  a.getPref = (k, d) => prefs.get(k) ?? d;
  a.setPref = (k, v) => prefs.set(k, v);
  a.api = async (p, method, body) => {
    if (p.endsWith('/authorization')) {
      if (method === 'PUT') auth = body;
      return auth;
    }
    if (p.endsWith('/reconcile')) {
      snapshots.push(body);
      return { sources: body.records };
    }
    throw Error(p);
  };
  a.sourceRecord = async (item) => {
    if (item.id === 2) throw Error('bad attachment');
    return {
      library_id: 1,
      item_key: 'I' + item.id,
      attachment_key: 'A' + item.id,
      path: '/test.pdf'
    };
  };
  assert.equal(await a.sync(), true);
  assert.equal(auth.rules[0].collection_key, 'OLD');
  auth = null;
  const previous = snapshots.length;
  await a.sync();
  assert.equal(auth, null);
  assert.equal(snapshots.length, previous);
  await a.ensureLibrarySync(true);
  assert.equal(await a.sync(), true);
  assert.equal(auth.rules.length, 1);
  assert.equal(auth.rules[0].collection_key, null);
  assert.equal(auth.cloud_consent, true);
  assert.equal(snapshots.at(-1).records.length, 2);
  assert.ok(snapshots.at(-1).records.some((r) => r.attachment_key === 'A3'));
  items.set(4, {
    id: 4,
    isAttachment: () => true,
    isPDFAttachment: () => true
  });
  a.libraryChanged('add', 'item', [4]);
  await a.sync(false);
  assert.equal(snapshots.at(-1).records.length, 3);
  a.sourceRecord = async (item) => ({
    library_id: 1,
    item_key: 'I' + item.id,
    attachment_key: 'A' + item.id,
    path: item.id === 1 ? '' : '/test.pdf'
  });
  a.libraryChanged('download', 'file', [1]);
  await a.sync(false);
  assert.equal(
    snapshots.at(-1).records.find((r) => r.attachment_key === 'A1').path,
    ''
  );
  assert.equal(snapshots.at(-1).records.length, 3);
  console.log(
    'PASS: opening never grants scope; explicit authorization covers all collections; broken attachment does not block; incremental updates retain other records'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
