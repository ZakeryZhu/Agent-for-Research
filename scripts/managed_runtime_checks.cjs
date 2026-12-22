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
  const digest = (b) => crypto.createHash('sha256').update(b).digest('hex');
  const exists = async (p) =>
    fs.access(p).then(
      () => true,
      () => false
    );
  const win = {
    AbortController,
    setTimeout,
    clearTimeout,
    btoa: (value) => Buffer.from(value, 'latin1').toString('base64')
  };
  const Services = {
    appinfo: { XPCOMABI: 'aarch64-gcc3' },
    sysinfo: { getProperty: () => '25.0' },
    dirsvc: { get: () => ({ path: 'C:\\Windows\\System32' }) },
    uuid: { generateUUID: () => '{' + crypto.randomUUID() + '}' },
    storage: {
      openUnsharedDatabase: () => ({ executeSimpleSQL() {}, close() {} })
    }
  };
  const Zotero = {
    isMac: true,
    isWin: false,
    Promise: { delay: async () => {} },
    getMainWindow: () => win,
    File: { pathToFile: (value) => ({ path: value }) }
  };
  const IOUtils = {
    exists,
    stat: fs.stat,
    write: (p, b, options) =>
      fs.writeFile(p, b, { flag: options?.mode === 'append' ? 'a' : 'w' }),
    readJSON: async (p) => JSON.parse(await fs.readFile(p, 'utf8')),
    computeHexDigest: async (p) => digest(await fs.readFile(p)),
    getChildren: async (p) =>
      (await fs.readdir(p)).map((name) => path.join(p, name)),
    remove: (p, o) =>
      fs.rm(p, { recursive: !!o?.recursive, force: !!o?.ignoreAbsent }),
    move: fs.rename,
    makeDirectory: (p) => fs.mkdir(p, { recursive: true })
  };
  let subprocessExit = 0,
    launched;
  const Components = { interfaces: { nsIFile: {} } };
  const ChromeUtils = {
    importESModule: (name) => {
      assert.equal(name, 'resource://gre/modules/Subprocess.sys.mjs');
      return {
        Subprocess: {
          call: async (options) => {
            launched = options;
            return {
              stdout: { readString: async () => '' },
              wait: async () => ({ exitCode: subprocessExit })
            };
          }
        }
      };
    }
  };
  const ctx = vm.createContext({
    Zotero,
    Services,
    IOUtils,
    ChromeUtils,
    Components,
    PathUtils: { ...path, filename: path.basename },
    Uint8Array
  });
  vm.runInContext(
    await fs.readFile(
      path.join(__dirname, '../plugin/runtime-installer.js'),
      'utf8'
    ),
    ctx
  );
  const installer = ctx.ZRARuntime;
  const pkg = {
    asset: 'fake.zip',
    size: data.length,
    sha256: digest(data),
    payload: 'fixture',
    launcher: ['launch'],
    launcherHash: digest('verified launcher'),
    manifest: ['manifest'],
    manifestHash: digest('verified manifest')
  };
  const archive = path.join(temp, 'download');
  const app = { home: temp, runtimeStatus() {}, destroyed: false };
  const serve = (status, bytes, headers = {}) =>
    new Response(bytes, { status, headers });
  try {
    assert.equal(installer.packageForHost(), installer.packages.mac);
    const macPlan = installer.unpackCommand(
      '/tmp/研究 archive.zip',
      '/tmp/stage space'
    );
    assert.equal(macPlan.command, '/usr/bin/ditto');
    assert.deepEqual(Array.from(macPlan.arguments), [
      '-x',
      '-k',
      '/tmp/研究 archive.zip',
      '/tmp/stage space'
    ]);
    Zotero.isMac = false;
    Services.appinfo.OS = 'Linux';
    assert.throws(() => installer.packageForHost());
    Services.appinfo.XPCOMABI = 'x86_64-gcc3';
    assert.equal(installer.packageForHost(), installer.packages.linux);
    const linuxPlan = installer.unpackCommand(
      '/tmp/研究 $file.tgz',
      '/tmp/test dir'
    );
    assert.equal(linuxPlan.command, '/usr/bin/tar');
    assert.deepEqual(Array.from(linuxPlan.arguments).slice(-4), [
      '--file',
      '/tmp/研究 $file.tgz',
      '--directory',
      '/tmp/test dir'
    ]);
    Services.appinfo.OS = 'WINNT';
    Services.appinfo.XPCOMABI = 'aarch64-gcc3';
    Zotero.isWin = true;
    ctx.PathUtils = path.win32;
    const trickyArchive =
      "C:\\Users\\O'Brien ’ $value; Write-Host pwned\\文献 🧪\\file [1].zip";
    const trickyStage = 'C:\\Users\\`notes’\\stage 空格 😀';
    const windowsPlan = installer.unpackCommand(trickyArchive, trickyStage);
    const profile = 'C:\\Users\\' + 'u'.repeat(20);
    const rootDir = profile + '\\AppData\\Local\\ZoteroResearchAgent\\runtimes';
    const scratch = installer.stagingPath(rootDir);
    assert.equal(path.win32.dirname(scratch), rootDir);
    assert.match(path.win32.basename(scratch), /^z-[a-f0-9]{8}$/);
    assert.ok(scratch.length + 1 + 174 < 260);
    assert.notEqual(installer.stagingPath(rootDir), scratch);
    assert.equal(
      windowsPlan.command,
      'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
    );
    assert.deepEqual(Array.from(windowsPlan.arguments).slice(0, -1), [
      '-NoLogo',
      '-NoProfile',
      '-NonInteractive',
      '-EncodedCommand'
    ]);
    const script = Buffer.from(windowsPlan.arguments.at(-1), 'base64').toString(
      'utf16le'
    );
    const paths = [
      ...script.matchAll(/FromBase64String\('([A-Za-z0-9+/=]+)'\)/g)
    ].map((match) => Buffer.from(match[1], 'base64').toString('utf16le'));
    assert.deepEqual(paths, [trickyArchive, trickyStage]);
    assert.equal(script.includes(trickyArchive), false);
    assert.match(
      script,
      /\[System\.IO\.Compression\.ZipFile\]::ExtractToDirectory/
    );
    assert.match(script, /\$ErrorActionPreference = 'Stop'/);
    assert.match(
      script,
      /SetSwitch\('Switch\.System\.IO\.UseLegacyPathHandling', \$false\)/
    );
    assert.match(
      script,
      /SetSwitch\('Switch\.System\.IO\.BlockLongPaths', \$false\)/
    );
    assert.match(script, /catch \{ .*exit 1/);
    assert.doesNotMatch(script, /ExecutionPolicy|Set-ItemProperty/);
    await installer.unpack(trickyArchive, trickyStage);
    assert.equal(launched.command, windowsPlan.command);
    assert.deepEqual(
      Array.from(launched.arguments),
      Array.from(windowsPlan.arguments)
    );
    subprocessExit = 17;
    await assert.rejects(
      installer.unpack(trickyArchive, trickyStage),
      /解压失败/
    );
    subprocessExit = 0;
    Zotero.isMac = true;
    Zotero.isWin = false;
    ctx.PathUtils = { ...path, filename: path.basename };
    Services.appinfo.XPCOMABI = 'x86_64-msvc';
    Zotero.isWin = true;
    Zotero.isMac = false;
    assert.equal(installer.packageForHost(), installer.packages.win);
    Zotero.isWin = false;
    assert.throws(() => installer.packageForHost());
    Zotero.isMac = true;
    Services.appinfo.XPCOMABI = 'aarch64-gcc3';
    await fs.writeFile(archive, data.subarray(0, 19));
    win.fetch = async (_url, options) => {
      assert.equal(options.headers.Range, 'bytes=19-');
      return serve(206, data.subarray(19), {
        'Content-Range': 'bytes 19-' + (data.length - 1) + '/' + data.length
      });
    };
    await installer.download(app, pkg, archive);
    assert.deepEqual(await fs.readFile(archive), data);
    await fs.writeFile(archive, 'stale');
    win.fetch = async () => serve(200, data);
    await installer.download(app, pkg, archive);
    assert.deepEqual(await fs.readFile(archive), data);
    await fs.writeFile(archive, 'untouched');
    win.fetch = async () =>
      serve(206, data, { 'Content-Range': 'bytes 0-1/2' });
    await assert.rejects(installer.download(app, pkg, archive), /分段/);
    assert.equal(await fs.readFile(archive, 'utf8'), 'untouched');
    win.fetch = async () => serve(200, data.subarray(0, 11));
    await assert.rejects(installer.download(app, pkg, archive), /中断/);
    const root = path.join(temp, 'runtimes');
    const bundle = path.join(root, installer.version + '.app');
    await fs.mkdir(root);
    const stale = path.join(root, 'stage-' + crypto.randomUUID());
    await fs.mkdir(stale);
    const shortStale = path.join(root, 'z-1234abcd');
    const unrelated = path.join(root, 'z-1234abcd-extra');
    await fs.mkdir(shortStale);
    await fs.mkdir(unrelated);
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
    assert.equal(await exists(shortStale), false);
    assert.equal(await exists(unrelated), true);
    win.fetch = async () => serve(200, data);
    const successful = installer.unpack;
    installer.unpack = async () => {
      throw Error('disk full');
    };
    await assert.rejects(installer.install(app, pkg), /disk full/);
    assert.equal(await exists(bundle), false);
    installer.unpack = successful;
    win.fetch = () => {
      throw Error('unexpected second download');
    };
    assert.equal(
      await installer.install(app, pkg),
      path.join(bundle, 'launch')
    );
    assert.equal(
      await installer.install(app, pkg),
      path.join(bundle, 'launch')
    );
    assert.equal(unpacked, 1);
    console.log(
      'PASS macOS ditto and Windows Unicode-safe PowerShell extraction, failure propagation, platform selection, range resume, full response, invalid range, short transfer, hash rejection, failed extraction, staging cleanup, archive retry and offline reuse'
    );
  } finally {
    await fs.rm(temp, { recursive: true, force: true });
  }
}
async function exportUnpackCommand() {
  const [archive, root, systemDirectory] = process.argv.slice(3);
  if (!archive || !root || !systemDirectory || process.argv.length !== 6) {
    throw Error(
      'Usage: --unpack-command <archive> <runtime root> <Windows system directory>'
    );
  }
  const ctx = vm.createContext({
    Zotero: {
      isMac: false,
      isWin: true,
      getMainWindow: () => ({
        btoa: (value) => Buffer.from(value, 'latin1').toString('base64')
      })
    },
    Services: {
      appinfo: { OS: 'WINNT', XPCOMABI: 'x86_64-msvc' },
      dirsvc: { get: () => ({ path: systemDirectory }) },
      uuid: { generateUUID: () => '{' + crypto.randomUUID() + '}' }
    },
    Components: { interfaces: { nsIFile: {} } },
    PathUtils: path.win32
  });
  vm.runInContext(
    await fs.readFile(
      path.join(__dirname, '../plugin/runtime-installer.js'),
      'utf8'
    ),
    ctx
  );
  const stage = ctx.ZRARuntime.stagingPath(root);
  console.log(
    JSON.stringify({ stage, ...ctx.ZRARuntime.unpackCommand(archive, stage) })
  );
}
(process.argv[2] === '--unpack-command' ? exportUnpackCommand() : main()).catch(
  (error) => {
    console.error(error);
    process.exitCode = 1;
  }
);
