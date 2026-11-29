// Exercise transfer and integrity failures with a temporary directory and the
// same installer loaded by Zotero. The native smoke run covers the OS tools.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');

async function main() {
  const temp = await fs.mkdtemp(path.join(os.tmpdir(), 'zra-runtime-'));
  const data = Buffer.alloc(2 * 1024 * 1024 + 17, 65);
  const digest = b => crypto.createHash('sha256').update(b).digest('hex');
  const exists = async p => fs.access(p).then(() => true, () => false);
  const win = {AbortController, setTimeout, clearTimeout};
  const Services = {
    appinfo: {XPCOMABI: 'aarch64-gcc3'}, sysinfo: {getProperty: () => '25.0'},
    uuid: {generateUUID: () => '{' + crypto.randomUUID() + '}'},
    storage: {openUnsharedDatabase: () => ({executeSimpleSQL() {}, close() {}})}
  };
  const Zotero = {isMac: true, isWin: false, Promise: {delay: async () => {}},
    getMainWindow: () => win, File: {pathToFile: value => ({path: value})}};
  const IOUtils = {
    exists, stat: fs.stat,
    write: (p, b, options) => fs.writeFile(p, b, {flag: options?.mode === 'append' ? 'a' : 'w'}),
    readJSON: async p => JSON.parse(await fs.readFile(p, 'utf8')),
    computeHexDigest: async p => digest(await fs.readFile(p)),
    getChildren: async p => (await fs.readdir(p)).map(name => path.join(p, name)),
    remove: (p, o) => fs.rm(p, {recursive: !!o?.recursive, force: !!o?.ignoreAbsent}),
    move: fs.rename, makeDirectory: p => fs.mkdir(p, {recursive: true})
  };
  const ctx = vm.createContext({Zotero, Services, IOUtils, PathUtils: {...path, filename: path.basename}, Uint8Array});
  vm.runInContext(await fs.readFile(path.join(__dirname, '../plugin/runtime-installer.js'), 'utf8'), ctx);
  const installer = ctx.ZRARuntime;
  const pkg = {asset: 'fake.zip', size: data.length, sha256: digest(data), payload: 'fixture',
    launcher: ['launch'], launcherHash: digest('verified launcher'), manifest: ['manifest'], manifestHash: digest('verified manifest')};
  const archive = path.join(temp, 'download');
  const app = {home: temp, runtimeStatus() {}, destroyed: false};
  const serve = (status, bytes, headers = {}) => new Response(bytes, {status, headers});
  try {
    assert.equal(installer.packageForHost(), installer.packages.mac);
    Services.appinfo.XPCOMABI = 'x86_64-msvc'; Zotero.isWin = true; Zotero.isMac = false;
    assert.equal(installer.packageForHost(), installer.packages.win);
    Zotero.isWin = false; assert.throws(() => installer.packageForHost());
    Zotero.isMac = true; Services.appinfo.XPCOMABI = 'aarch64-gcc3';
    await fs.writeFile(archive, data.subarray(0, 19));
    win.fetch = async (_url, options) => {
      assert.equal(options.headers.Range, 'bytes=19-');
      return serve(206, data.subarray(19), {'Content-Range': 'bytes 19-' + (data.length - 1) + '/' + data.length});
    };
    await installer.download(app, pkg, archive);
    assert.deepEqual(await fs.readFile(archive), data);
    await fs.writeFile(archive, 'stale');
    win.fetch = async () => serve(200, data);
    await installer.download(app, pkg, archive);
    assert.deepEqual(await fs.readFile(archive), data);
    await fs.writeFile(archive, 'untouched');
    win.fetch = async () => serve(206, data, {'Content-Range': 'bytes 0-1/2'});
    await assert.rejects(installer.download(app, pkg, archive), /分段/);
    assert.equal(await fs.readFile(archive, 'utf8'), 'untouched');
    win.fetch = async () => serve(200, data.subarray(0, 11));
    await assert.rejects(installer.download(app, pkg, archive), /中断/);
    const root = path.join(temp, 'runtimes');
    const bundle = path.join(root, installer.version + '.app');
    await fs.mkdir(root);
    const stale = path.join(root, 'stage-' + crypto.randomUUID());
    await fs.mkdir(stale);
    let unpacked = 0;
    installer.unpack = async (_archive, stage) => {
      unpacked++;
      const dest = path.join(stage, pkg.payload);
      await fs.mkdir(dest);
      await fs.writeFile(path.join(dest, 'launch'), 'verified launcher');
      await fs.writeFile(path.join(dest, 'manifest'), 'verified manifest');
    };
    win.fetch = async () => serve(200, Buffer.alloc(data.length, 66));
    await assert.rejects(installer.install(app, pkg), /SHA-256/);
    assert.equal(unpacked, 0);
    assert.equal(await exists(bundle), false);
    assert.equal(await exists(stale), false);
    win.fetch = async () => serve(200, data);
    const successful = installer.unpack;
    installer.unpack = async () => { throw Error('disk full'); };
    await assert.rejects(installer.install(app, pkg), /disk full/);
    assert.equal(await exists(bundle), false);
    installer.unpack = successful;
    win.fetch = () => {throw Error('unexpected second download');};
    assert.equal(await installer.install(app, pkg), path.join(bundle, 'launch'));
    assert.equal(await installer.install(app, pkg), path.join(bundle, 'launch'));
    assert.equal(unpacked, 1);
    console.log('PASS platform selection, range resume, full response, invalid range, short transfer, hash rejection, failed extraction, staging cleanup, archive retry and offline reuse');
  } finally { await fs.rm(temp, {recursive:true, force:true}); }
}
main().catch(error => {console.error(error);process.exitCode = 1;});
