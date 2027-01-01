/* exported ZRARuntime */
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
/* Install only the platform archives pinned in this XPI. User data lives outside
 * the versioned runtime directory and is never unpacked into or replaced. */
var ZRARuntime = {
  version: '0.3.129',
  packages: {
    linux: {
      asset: 'Agent-for-Research-0.3.129-Linux-x86_64.tar.gz',
      size: 186407157,
      sha256:
        '541057d9ea4857b3c7cfc8b10a5625425f712486eb727843aef4d0e145368d52',
      payload: 'Agent-for-Research-0.3.129-Linux-x86_64',
      launcher: ['zra-launcher'],
      launcherHash:
        '9d4e1e5912090579b8cde762e6eeb8774979226835147d7439710e68e5cdaf53',
      manifest: ['runtime.sha256'],
      manifestHash:
        'a84d77f4ebed56c6286a7882e8a46894c4bc124619f5be033e97d4c02ea3c4da'
    },
    mac: {
      asset: 'Agent-for-Research-0.3.129-macOS-arm64.zip',
      size: 236062982,
      sha256:
        '51d1ea25d46a771d09e70ead0eee46970fce0b5f6c6ac4aa51b3908e8cd12ddb',
      payload: 'Agent for Research.app',
      launcher: ['Contents', 'MacOS', 'zra-launcher'],
      launcherHash:
        '047a8b41a796b359d8d0437b3ef52cc2e6d71c8814e3702baf0215dda2c89c91',
      manifest: ['Contents', 'Resources', 'runtime-manifest.json'],
      manifestHash:
        'b8d374a8bc97fedfc4037f390a8d23aa5a507cdc3bfa30942da900babbf6321e'
    },
    win: {
      asset: 'Agent-for-Research-0.3.129-Windows-x64.zip',
      size: 223621235,
      sha256:
        '8db5867b6a43d5a28b8fc6a687c6cf31c426a0cbe1d6cc0695136eb1e7c70ad3',
      payload: 'Agent-for-Research-0.3.129-Windows-x64',
      launcher: ['启动科研助手.exe'],
      launcherHash:
        '4fe2dbcee593ab1530345fa9a7fb2a101476bb8c950736bc891a85654bdcd0f3',
      manifest: ['runtime-manifest.json'],
      manifestHash:
        '5bcc8d394cd1180202843456ca0f6ac116c9b1efd527cc715534236e652d66a7'
    }
  },

  packageForHost() {
    const cpu = Services.appinfo.XPCOMABI.split('-')[0];
    if (Zotero.isMac && cpu === 'aarch64') {
      // Gecko reports the Darwin kernel version on macOS. Darwin 24 is macOS 15.
      const darwin = parseInt(Services.sysinfo.getProperty('version'), 10);
      if (darwin < 24) throw Error(zraT('自动安装需要 macOS 15 或更新版本。'));
      return this.packages.mac;
    }
    if (Zotero.isWin && cpu === 'x86_64') return this.packages.win;
    if (Services.appinfo.OS === 'Linux' && cpu === 'x86_64')
      return this.packages.linux;
    throw Error(
      zraT('本地运行组件支持 Apple Silicon Mac、Windows x64 和 Linux x86-64。')
    );
  },

  async matches(path, expected) {
    return (
      (await IOUtils.exists(path)) &&
      (await IOUtils.computeHexDigest(path, 'sha256')) === expected
    );
  },

  async recordedLauncher(home, pkg) {
    try {
      const record = await IOUtils.readJSON(
        PathUtils.join(home, 'installation.json')
      );
      if (
        record.service !== 'zotero-research-agent' ||
        record.protocol !== 1 ||
        record.sha256 !== pkg.launcherHash ||
        typeof record.launcher !== 'string' ||
        !PathUtils.isAbsolute(record.launcher)
      )
        return null;
      const file = Zotero.File.pathToFile(record.launcher);
      let parent = file;
      for (const name of [...pkg.launcher].reverse()) {
        if (parent.leafName !== name) return null;
        parent = parent.parent;
      }
      if (Zotero.isMac && !parent.leafName.endsWith('.app')) return null;
      if (
        pkg === this.packages.linux &&
        !(await this.verifiedPayload(parent.path, pkg))
      )
        return null;
      const metadata = PathUtils.join(
        parent.path,
        ...pkg.manifest.slice(0, -1),
        'versions.json'
      );
      if ((await IOUtils.readJSON(metadata)).backend !== this.version)
        return null;
      return (await this.matches(file.path, pkg.launcherHash))
        ? file.path
        : null;
    } catch {
      return null;
    }
  },

  async verifiedPayload(path, pkg) {
    return (
      (await this.matches(
        PathUtils.join(path, ...pkg.launcher),
        pkg.launcherHash
      )) &&
      (await this.matches(
        PathUtils.join(path, ...pkg.manifest),
        pkg.manifestHash
      ))
    );
  },

  async offlineLinux(pkg, archive) {
    if (
      pkg !== this.packages.linux ||
      typeof rootURI === 'undefined' ||
      !String(rootURI).startsWith('jar:file:')
    )
      return false;
    const ci = Components.interfaces;
    const xpi = Services.io
      .newURI(String(rootURI))
      .QueryInterface(ci.nsIJARURI)
      .JARFile.QueryInterface(ci.nsIFileURL).file;
    const reader = Components.classes[
      '@mozilla.org/libjar/zip-reader;1'
    ].createInstance(ci.nsIZipReader);
    reader.open(xpi);
    try {
      const entry = 'runtime/' + pkg.asset;
      if (!reader.hasEntry(entry)) return false;
      if (reader.getEntry(entry).realSize !== pkg.size)
        throw Error(zraT('运行组件大小超出发布记录。'));
      await IOUtils.remove(archive, { ignoreAbsent: true });
      reader.extract(entry, Zotero.File.pathToFile(archive));
      // install() always verifies the extracted archive against the pinned hash.
      return true;
    } finally {
      reader.close();
    }
  },

  async download(app, pkg, archive) {
    const url =
      'https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v' +
      this.version +
      '/' +
      pkg.asset;
    let offset = (await IOUtils.exists(archive))
      ? (await IOUtils.stat(archive)).size
      : 0;
    if (offset > pkg.size) {
      await IOUtils.remove(archive);
      offset = 0;
    }
    if (offset === pkg.size) return;
    if (await this.offlineLinux(pkg, archive)) return;
    const win = Zotero.getMainWindow();
    const controller = new win.AbortController();
    this.transfer = controller;
    let timer;
    const resetTimeout = () => {
      win.clearTimeout(timer);
      timer = win.setTimeout(() => controller.abort(), 90000);
    };
    const progress = () =>
      app.runtimeStatus(
        zraT('正在下载本地运行组件 · ') +
          Math.floor((100 * offset) / pkg.size) +
          '%'
      );
    progress();
    try {
      resetTimeout();
      const response = await win.fetch(url, {
        credentials: 'omit',
        referrerPolicy: 'no-referrer',
        cache: 'no-store',
        headers: offset ? { Range: 'bytes=' + offset + '-' } : {},
        signal: controller.signal
      });
      if (!response.ok || !response.body)
        throw Error(zraT('运行组件下载失败（HTTP ') + response.status + '）。');
      if (response.status === 206) {
        const expected =
          'bytes ' + offset + '-' + (pkg.size - 1) + '/' + pkg.size;
        if (response.headers.get('Content-Range') !== expected)
          throw Error(zraT('下载服务器返回了不匹配的分段。'));
      } else if (response.status === 200) {
        offset = 0;
      } else {
        throw Error(zraT('下载服务器返回了不支持的状态。'));
      }
      if (!offset) await IOUtils.write(archive, new Uint8Array(0));
      const buffer = new Uint8Array(1024 * 1024);
      let used = 0;
      const flush = async () => {
        if (offset + used > pkg.size)
          throw Error(zraT('运行组件大小超出发布记录。'));
        await IOUtils.write(archive, buffer.subarray(0, used), {
          mode: 'append'
        });
        offset += used;
        used = 0;
        progress();
      };
      const reader = response.body.getReader();
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          resetTimeout();
          for (let i = 0; i < value.length;) {
            const n = Math.min(buffer.length - used, value.length - i);
            buffer.set(value.subarray(i, i + n), used);
            used += n;
            i += n;
            if (used === buffer.length) await flush();
          }
        }
        if (used) await flush();
      } finally {
        reader.releaseLock();
      }
      if (offset !== pkg.size)
        throw Error(zraT('下载中断，已保留收到的数据。'));
    } finally {
      win.clearTimeout(timer);
      controller.abort();
      this.transfer = null;
    }
  },

  stagingPath(root) {
    // Windows PowerShell 5 can cache legacy MAX_PATH handling before the
    // extraction script runs. Keep space for the archive's nested filenames.
    const uuid = Services.uuid.generateUUID().toString().slice(1, -1);
    return PathUtils.join(
      root,
      Zotero.isWin ? 'z-' + uuid.slice(0, 8) : 'stage-' + uuid
    );
  },

  unpackCommand(archive, stage) {
    if (Services.appinfo.OS === 'Linux')
      return {
        command: '/usr/bin/tar',
        arguments: [
          '--extract',
          '--gzip',
          '--no-same-owner',
          '--no-same-permissions',
          '--file',
          archive,
          '--directory',
          stage
        ]
      };
    if (Zotero.isMac)
      return {
        command: '/usr/bin/ditto',
        arguments: ['-x', '-k', archive, stage]
      };
    const command = PathUtils.join(
      Services.dirsvc.get('SysD', Components.interfaces.nsIFile).path,
      'WindowsPowerShell',
      'v1.0',
      'powershell.exe'
    );
    const win = Zotero.getMainWindow();
    // Encode UTF-16 code units, including both halves of a surrogate pair.
    // Only Base64 enters the PowerShell source; paths are never script syntax.
    const encode = (value) =>
      win.btoa(
        value
          .split('')
          .map((c) =>
            String.fromCharCode(c.charCodeAt(0) & 255, c.charCodeAt(0) >>> 8)
          )
          .join('')
      );
    const decoded = (value) =>
      "[System.Text.Encoding]::Unicode.GetString([System.Convert]::FromBase64String('" +
      encode(value) +
      "'))";
    // Some Windows tar versions skip valid UTF-8 ZIP names outside the ANSI
    // code page. The built-in .NET ZIP reader preserves those names.
    const script =
      "$ErrorActionPreference = 'Stop'; try { " +
      "[AppContext]::SetSwitch('Switch.System.IO.UseLegacyPathHandling', $false); " +
      "[AppContext]::SetSwitch('Switch.System.IO.BlockLongPaths', $false); " +
      'Add-Type -AssemblyName System.IO.Compression.FileSystem; ' +
      '[System.IO.Compression.ZipFile]::ExtractToDirectory(' +
      decoded(archive) +
      ', ' +
      decoded(stage) +
      ', [System.Text.Encoding]::UTF8); exit 0 ' +
      '} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }';
    return {
      command,
      arguments: [
        '-NoLogo',
        '-NoProfile',
        '-NonInteractive',
        '-EncodedCommand',
        encode(script)
      ]
    };
  },

  async unpack(archive, stage) {
    const { Subprocess } = ChromeUtils.importESModule(
      'resource://gre/modules/Subprocess.sys.mjs'
    );
    const child = await Subprocess.call({
      ...this.unpackCommand(archive, stage),
      stderr: 'stdout'
    });
    const [, result] = await Promise.all([
      child.stdout.readString(),
      child.wait()
    ]);
    if (result.exitCode !== 0)
      throw Error(zraT('运行组件解压失败，请检查磁盘空间后重试。'));
  },

  async install(app, pkg) {
    const root = PathUtils.join(app.home, 'runtimes');
    await IOUtils.makeDirectory(root, { permissions: 0o700 });
    const dest = PathUtils.join(
      root,
      this.version + (Zotero.isMac ? '.app' : '')
    );
    const launcher = PathUtils.join(dest, ...pkg.launcher);
    // The OS releases this SQLite write lock on process death. Distinct profiles
    // sharing an OS account may start together and must never append to one file.
    const file = Zotero.File.pathToFile(
      PathUtils.join(root, 'install-lock.sqlite')
    );
    const db = Services.storage.openUnsharedDatabase(file);
    const archive = PathUtils.join(root, pkg.asset + '.part');
    let stage;
    try {
      db.executeSimpleSQL('PRAGMA busy_timeout=0');
      for (;;) {
        if (app.destroyed) throw Error(zraT('插件已关闭。'));
        try {
          db.executeSimpleSQL('BEGIN IMMEDIATE');
          break;
        } catch (e) {
          if (db.lastError !== 5 && db.lastError !== 6) throw e;
          app.runtimeStatus(
            zraT('正在等待另一个 Zotero 窗口完成运行组件安装…')
          );
          await Zotero.Promise.delay(500);
        }
      }
      // Interrupted unpacking can leave a private staging tree. Use new stage
      // names and only remove directories created by this installer under lock.
      for (const entry of await IOUtils.getChildren(root)) {
        if (
          /^(?:stage-[a-f0-9-]{36}|z-[a-f0-9]{8})$/i.test(
            PathUtils.filename(entry)
          )
        ) {
          await IOUtils.remove(entry, { recursive: true, ignoreAbsent: true });
        }
      }
      if (await this.verifiedPayload(dest, pkg)) {
        await IOUtils.remove(archive, { ignoreAbsent: true });
        return launcher;
      }
      for (let attempt = 0; ; attempt++) {
        if (app.destroyed) throw Error(zraT('插件已关闭。'));
        try {
          await this.download(app, pkg, archive);
          app.runtimeStatus(zraT('正在校验运行组件…'));
          if (!(await this.matches(archive, pkg.sha256))) {
            await IOUtils.remove(archive);
            throw Error(zraT('运行组件 SHA-256 校验失败。'));
          }
          break;
        } catch (error) {
          if (app.destroyed || attempt >= 2) throw error;
          app.runtimeStatus(zraT('下载未完成，正在重试…'));
          await Zotero.Promise.delay(1000 * (attempt + 1));
        }
      }
      app.runtimeStatus(zraT('正在安装本地运行组件…'));
      const scratch = this.stagingPath(root);
      await IOUtils.makeDirectory(scratch, {
        permissions: 0o700,
        ignoreExisting: false
      });
      stage = scratch;
      await this.unpack(archive, stage);
      const payload = PathUtils.join(stage, pkg.payload);
      if (!(await this.verifiedPayload(payload, pkg)))
        throw Error(zraT('解压后的运行组件与发布清单不符。'));
      if (app.destroyed) throw Error(zraT('插件已关闭。'));
      let backup;
      if (await IOUtils.exists(dest)) {
        backup = PathUtils.join(stage, 'previous');
        await IOUtils.move(dest, backup, { noOverwrite: true });
      }
      try {
        await IOUtils.move(payload, dest, { noOverwrite: true });
      } catch (error) {
        if (backup) await IOUtils.move(backup, dest, { noOverwrite: true });
        throw error;
      }
      await IOUtils.remove(archive);
      return launcher;
    } finally {
      try {
        if (stage) await IOUtils.remove(stage, { recursive: true });
      } finally {
        db.close();
      }
    }
  },

  compareVersions(a, b) {
    const stable = /^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/;
    if (
      typeof a !== 'string' ||
      typeof b !== 'string' ||
      !stable.test(a) ||
      !stable.test(b)
    ) {
      const error = Error(zraT('本地运行组件版本无效，请更新运行组件。'));
      error.code = 'unsupported_backend';
      throw error;
    }
    const left = a.split('.').map(Number),
      right = b.split('.').map(Number);
    for (let i = 0; i < 3; i++) {
      if (left[i] !== right[i]) return left[i] < right[i] ? -1 : 1;
    }
    return 0;
  },

  async prepare(app) {
    const pkg = this.packageForHost();
    const previous = await this.recordedLauncher(app.home, pkg);
    return previous || (await this.install(app, pkg));
  },

  async upgrade(app) {
    // Download and verify first. A network/integrity failure must leave the old
    // service and all running research tasks untouched.
    app.runtimeStatus(zraT('正在准备更新本地运行组件…'));
    const path = await this.prepare(app);
    const deadline = Date.now() + 120000;
    let stopping = false;
    while (!app.destroyed) {
      let connection;
      try {
        connection = await app.readBackend();
      } catch (error) {
        if (error.code === 'unsupported_backend') throw error;
        if (stopping) break;
        // The old process may have exited independently while downloading.
        return this.start(app, path);
      }
      const { base, token, health } = connection;
      if (health.version === this.version) return;
      if (this.compareVersions(health.version, this.version) > 0)
        throw Error(zraT('本地组件版本较新，请先更新 Zotero 插件。'));
      if (!health.capabilities.includes('runtime_upgrade_v1')) {
        throw Error(
          zraT(
            '新版运行组件已准备好。旧版后台不支持自动退出，请完成任务后重启电脑，再打开 Zotero。聊天和索引会保留。'
          )
        );
      }
      if (!stopping) {
        const win = Zotero.getMainWindow(),
          controller = new win.AbortController();
        this.handover = controller;
        const timer = win.setTimeout(() => controller.abort(), 5000);
        try {
          const response = await win.fetch(base + '/v1/update/prepare', {
            method: 'POST',
            headers: {
              Authorization: 'Bearer ' + token,
              'Content-Type': 'application/json'
            },
            body: JSON.stringify({
              expected_version: health.version,
              target_version: this.version
            }),
            signal: controller.signal
          });
          const result = await response.json();
          if (response.ok && result.state === 'stopping') stopping = true;
          else if (response.status !== 409 || result.detail !== 'runtime_busy')
            throw Error(zraT('运行组件升级协商失败，请重试连接。'));
        } finally {
          win.clearTimeout(timer);
          this.handover = null;
        }
      }
      if (Date.now() >= deadline)
        throw Error(
          zraT(
            '后台仍在使用中。请等待任务完成并关闭其他 Zotero 窗口，然后在设置中重试连接。'
          )
        );
      app.runtimeStatus(zraT('正在等待后台空闲，聊天和索引数据会保留…'));
      await Zotero.Promise.delay(1000);
    }
    if (!app.destroyed) await this.start(app, path);
  },

  async start(app, preparedPath) {
    const path = preparedPath || (await this.prepare(app));
    if (app.destroyed) return;
    app.runtimeStatus(zraT('正在启动本地运行组件…'));
    const process = Components.classes[
      '@mozilla.org/process/util;1'
    ].createInstance(Components.interfaces.nsIProcess);
    let file = Zotero.File.pathToFile(path);
    let args = [];
    if (Zotero.isMac) {
      // Ask Launch Services to open the actual bundle so normal system policies apply.
      const logs = PathUtils.join(app.home, 'logs');
      await IOUtils.makeDirectory(logs, { permissions: 0o700 });
      args = [
        '-g',
        '-n',
        '--stderr',
        PathUtils.join(logs, 'runtime-start.log'),
        '--env',
        'ZRA_HOME=' + app.home,
        file.parent.parent.parent.path
      ];
      // A second, isolated data home must not claim the user's browser hosts.
      const standardHome = PathUtils.join(
        Services.dirsvc.get('Home', Components.interfaces.nsIFile).path,
        'Library',
        'Application Support',
        'ZoteroResearchAgent'
      );
      if (app.home !== standardHome)
        args.push('--args', '--no-browser-register');
      file = Zotero.File.pathToFile('/usr/bin/open');
    }
    process.init(file);
    await new Promise((resolve, reject) =>
      process.runwAsync(args, args.length, {
        observe(subject, topic) {
          if (topic === 'process-finished' && subject.exitValue === 0)
            resolve();
          else
            reject(
              Error(zraT('系统未能启动本地运行组件，请检查系统提示后重试。'))
            );
        }
      })
    );
  },

  cancel() {
    this.transfer?.abort();
    this.handover?.abort();
  }
};
