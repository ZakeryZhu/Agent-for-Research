const fs = require('node:fs'),
  vm = require('node:vm'),
  assert = require('node:assert/strict'),
  path = require('node:path');
let observer,
  types,
  scheduled = 0,
  scans = 0;
const window = { performance, setTimeout, clearTimeout };
const context = {
  rootURI: 'test://',
  PathUtils: { join: path.join },
  IOUtils: { exists: async () => false },
  pluginID: 'test',
  Services: {
    uuid: { generateUUID: () => '{test-client}' },
    dirsvc: { get: () => ({ path: '/Users/test' }) }
  },
  Components: {
    interfaces: { nsIFile: {} },
    classes: {
      '@mozilla.org/process/environment;1': {
        getService: () => ({ get: () => '' })
      }
    }
  },
  Zotero: {
    Libraries: { getAll: () => [{ libraryID: 1, libraryType: 'user' }] },
    isMac: true,
    Prefs: { get: (k) => (k.endsWith('.namespace') ? 'test-profile' : false) },
    PreferencePanes: { register: async () => 1 },
    Notifier: {
      registerObserver: (o, t) => {
        observer = o;
        types = t;
        return 'test';
      }
    },
    Reader: { registerEventListener: () => {} },
    getMainWindow: () => window
  }
};
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/custom-skills.js'), 'utf8'),
  context
);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/controller.js'), 'utf8'),
  context
);
(async () => {
  const a = context.ZRA;
  a.publishUILanguage = async () => {};
  await a.init();
  assert.ok(types.includes('file'));
  const rule = { library_id: 1, collection_key: null, include_children: false },
    old = { library_id: 1, attachment_key: 'A', path: '' },
    kept = { library_id: 1, attachment_key: 'B', path: '/kept.pdf' };
  a.base = 'test';
  a.fullSyncPending = false;
  a.syncRows = new Map([
    [101, old],
    [202, kept]
  ]);
  a.syncRules = JSON.stringify([rule]);
  a.scheduleSync = () => scheduled++;
  a.updateIndexStatus = async () => {};
  const snapshots = [];
  a.api = async (url, method, body) => {
    if (url.endsWith('/authorization')) return { rules: [rule] };
    snapshots.push(body);
    return { sources: body.records };
  };
  context.Zotero.Items = {
    getAsync: async (id) => ({ id, isAttachment: () => true }),
    getAll: async () => {
      scans++;
      return [];
    }
  };
  a.sourceRecord = async (item) =>
    item.id === 101 ? { ...old, path: '/downloaded.pdf' } : kept;
  observer.notify('download', 'file', [101]);
  assert.equal(scheduled, 1);
  assert.ok(a.syncIDs.has(101));
  assert.equal(await a.sync(false), true);
  assert.equal(scans, 0);
  assert.equal(snapshots.length, 1);
  assert.equal(snapshots[0].complete_snapshot, true);
  assert.equal(snapshots[0].records.length, 2);
  assert.equal(
    snapshots[0].records.find((x) => x.attachment_key === 'A').path,
    '/downloaded.pdf'
  );
  assert.equal(
    snapshots[0].records.find((x) => x.attachment_key === 'B').path,
    '/kept.pdf'
  );
  observer.notify('upload', 'file', [101]);
  assert.equal(scheduled, 1);
  console.log(
    'PASS: downloaded-file refresh preserves the complete snapshot without a full scan; automatic full-library scope retained'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
