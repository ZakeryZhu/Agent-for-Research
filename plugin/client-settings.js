/* exported ZRAClientSettings */
var ZRAClientSettings = {
  modelName(id) {
    if (id?.startsWith('[')) {
      try {
        const route = JSON.parse(id);
        if (
          Array.isArray(route) &&
          route.length === 2 &&
          route.every((v) => typeof v === 'string')
        )
          return (
            route[1] +
            (route[0] === 'deepseek-official'
              ? ' · API'
              : route[0] === 'deepseek-account'
                ? ' · Account'
                : '')
          );
      } catch {
        // A non-JSON model ID is displayed as supplied by the client.
      }
    }
    return (
      id?.replace(
        /^gpt-(\d+(?:\.\d+)?)-([a-z]+)$/i,
        (_, version, family) =>
          'GPT-' + version + ' ' + family[0].toUpperCase() + family.slice(1)
      ) || ''
    );
  },
  catalog(app, kind) {
    const cfg = app?.settings?.external_clients?.clients[kind];
    const cached = app?.clientCatalogs?.[kind];
    return cached?.path === cfg?.executable &&
      cached?.namespace === app?.namespace
      ? cached?.status
      : null;
  },
  async discover(app, kind, refresh = false) {
    const cfg = app.settings?.external_clients?.clients[kind];
    if (!cfg) return null;
    const catalogs = (app.clientCatalogs ??= {});
    const old = catalogs[kind];
    if (old?.namespace === app.namespace && old?.path === cfg.executable) {
      if (old.pending) return old.pending;
      if (!refresh && old.status) return old.status;
    }
    const record = { namespace: app.namespace, path: cfg.executable };
    catalogs[kind] = record;
    record.pending = app.api(app.path('/clients/' + kind + '/check'), 'POST');
    try {
      const status = await record.pending;
      if (catalogs[kind] === record) {
        record.status = status;
        app.render();
      }
      return status;
    } finally {
      record.pending = null;
    }
  },
  levels(catalog, model) {
    const id = model || catalog?.default_model;
    const matches =
      catalog?.models?.find((m) => m.id === id) ||
      (!model && catalog?.models?.find((m) => m.id === 'default'));
    return matches?.efforts || catalog?.efforts || [];
  },
  defaultEffort(catalog, model) {
    if (!catalog) return '';
    const id = model || catalog.default_model;
    const levels = this.levels(catalog, model);
    if (
      catalog.default_effort &&
      (!model || levels.includes(catalog.default_effort))
    )
      return catalog.default_effort;
    return catalog.models?.find((m) => m.id === id)?.default_effort || '';
  },
  fill(select, items, value) {
    select.replaceChildren();
    for (const [id, label] of items) {
      const option = select.ownerDocument.createElementNS(
        'http://www.w3.org/1999/xhtml',
        'option'
      );
      option.value = id;
      option.textContent = label;
      if (id === value) option.selected = true;
      select.append(option);
    }
    select.value = value;
  },
  options(catalog, value) {
    const current = this.modelName(catalog?.default_model);
    const items = [
      ['', ZRAI18n.t('跟随客户端') + (current ? ' · ' + current : '')]
    ];
    for (const item of catalog?.models || []) {
      if (item.id && item.id !== 'default')
        items.push([
          item.id,
          /^gpt-/.test(item.id)
            ? this.modelName(item.id)
            : item.name || this.modelName(item.id)
        ]);
    }
    if (value && !items.some(([id]) => id === value))
      items.push([value, value]);
    return items;
  },
  choices(settings, app) {
    const saved = app?.conversation
      ? app.savedChatModels()[app.namespace + ':' + app.conversation]
      : null;
    return Object.entries(settings?.external_clients?.clients || {})
      .filter(([, cfg]) => cfg.enabled)
      .map(([backend, cfg]) => {
        const catalog = this.catalog(app, backend);
        const override =
          saved?.connection === 'client:' + backend
            ? saved.client_model
            : undefined;
        const model = override ?? cfg.model ?? '';
        const levels = this.levels(catalog, model);
        const effort = model === cfg.model ? cfg.effort : '';
        return {
          id: 'client:' + backend,
          connection: 'client:' + backend,
          backend,
          model,
          client_model: override,
          catalog,
          displayModel: this.modelName(model || catalog?.default_model),
          defaultEffort: this.defaultEffort(catalog, model),
          name: cfg.name,
          reasoning_choice: effort || 'default',
          reasoning_capabilities: {
            mode: levels.length ? 'effort' : 'none',
            choices: [
              'default',
              ...new Set([...levels, ...(effort && !catalog ? [effort] : [])])
            ]
          }
        };
      });
  },
  render(app, win, root, assetRoot = '') {
    const data = app.settings?.external_clients;
    if (!data) return;
    const doc = win.document,
      t = (text) => ZRAI18n.t(text),
      el = (tag, text, cls) => app.el(doc, tag, text, cls),
      section = el(
        'section',
        undefined,
        'zra-settings-section zra-client-settings'
      );
    section.append(
      el('h2', t('客户端直连')),
      el(
        'p',
        t(
          '登陆Agent客户端，保存并连接，可自行选择客户端模型也可跟随客户端默认选择，用量按客户端套餐计费。'
        ),
        'zra-note'
      )
    );
    const fields = new Map(),
      cards = el('div', undefined, 'zra-card-list');
    if (Object.values(data.clients).some((client) => client.permission_modes))
      section.append(
        el(
          'p',
          t(
            Object.values(data.clients).every(
              (client) => client.permission_policy_version === 2
            )
              ? '工具授权仅适用于客户端交给插件审批的请求。客户端和系统要求本人确认的操作仍需你处理。更改授权后，请重新发起该客户端正在运行的任务。'
              : '工具授权仅处理客户端转交的请求。客户端已放行或禁止的操作，以及系统权限，仍按原设置执行。保存后对该客户端的后续提问生效。'
          ),
          'zra-note'
        )
      );
    section.append(cards);
    const payload = () => ({
      default: fields.get(app.settings.external_clients.default)?.enabled
        .checked
        ? app.settings.external_clients.default
        : 'api',
      clients: Object.fromEntries(
        [...fields].map(([kind, row]) => [
          kind,
          {
            enabled: row.enabled.checked,
            executable: row.executable.value.trim(),
            model: row.model.value.trim(),
            effort: row.effort.value || '',
            ...(row.permission && {
              permission_mode: row.permission.value
            }),
            ...(Number.isInteger(row.saved.permission_revision) && {
              expected_permission_revision: row.saved.permission_revision
            })
          }
        ])
      )
    });
    const save = async () => {
      const previous = app.settings.external_clients.default;
      const next = payload();
      for (const [kind, client] of Object.entries(next.clients)) {
        const row = fields.get(kind);
        const saved = row.saved;
        if (
          client.permission_mode === 'full' &&
          (saved.permission_mode !== 'full' ||
            (!saved.enabled && client.enabled) ||
            client.executable !== saved.executable)
        ) {
          const scoped = saved.permission_policy_version === 2;
          if (
            !app.confirmProcessing(
              saved.name + ' · ' + t('启用完全访问'),
              scoped
                ? '自动批准只读检索、可核实的检索命令和单个网站的访问请求。检索词会发给目标网站。修改或删除文件、其他命令及敏感操作仍需确认。此设置跨对话保留，直到你更改。确定启用吗？'
                : '此客户端以后可通过插件执行命令、修改或删除文件、向外部服务发送数据，无需逐次确认。设置会跨对话保留，直到你更改。确定启用吗？'
            )
          ) {
            if (!saved.enabled) row.enabled.checked = false;
            const permission = row.permission;
            permission.value = saved.permission_mode;
            permission.dispatchEvent(new win.Event('change'));
            return false;
          }
          client.confirm_full_access = true;
        }
      }
      const value = await app.api(app.path('/settings/clients'), 'PUT', next);
      app.settings.external_clients = value;
      if (previous !== value.default) {
        const choice = app.defaultModelChoice();
        if (choice) app.setChatModel(choice.id);
      }
      app.render();
      for (const [kind, row] of fields) {
        row.saved = { ...value.clients[kind] };
        row.paint(row.saved);
      }
      return true;
    };
    const links = {
      codex: 'https://developers.openai.com/codex/cli/',
      claude: 'https://code.claude.com/docs/en/setup',
      antigravity: 'https://antigravity.google/docs/cli/',
      deepseek: 'https://github.com/deepseek-ai/deepseek-harness'
    };
    for (const [kind, cfg] of Object.entries(data.clients)) {
      const card = el('details', undefined, 'zra-client-card');
      card.dataset.client = kind;
      const title = el('span', undefined, 'zra-card-heading');
      const heading = el('summary', undefined, 'zra-card-summary');
      const icon = el('img', undefined, 'zra-card-icon');
      icon.src = assetRoot + 'icons/clients/' + kind + '.svg';
      icon.alt = '';
      icon.setAttribute('aria-hidden', 'true');
      icon.width = icon.height = 36;
      const badge = el('span', t('已启用'), 'zra-settings-badge');
      title.append(el('strong', cfg.name), badge);
      heading.append(icon, title);
      const body = el('div', undefined, 'zra-card-body');
      card.append(heading, body);
      const enabled = el('input');
      enabled.type = 'checkbox';
      enabled.checked = cfg.enabled;
      const enabledLabel = el('label', undefined, 'zra-client-enabled');
      enabledLabel.append(enabled, el('span', t('在聊天菜单中启用')));
      const pathLabel = el('label', t('程序路径（留空自动查找）')),
        executable = el('input');
      executable.type = 'text';
      executable.value = cfg.executable;
      executable.dataset.field = 'client-executable';
      pathLabel.append(executable);
      const advanced = el('details');
      advanced.append(el('summary', t('高级设置')), pathLabel);
      const permission = cfg.permission_mode ? el('select') : null;
      const permissionLabel = el('label', t('工具授权'));
      const permissionNote = el('p', undefined, 'zra-note');
      if (permission) {
        permission.dataset.field = 'client-permission';
        const modes = cfg.permission_modes || ['native', 'ask', 'task'];
        const legacy = !modes.includes(cfg.permission_mode);
        // Older runtimes use the same wire values with much broader permissions.
        const scoped = cfg.permission_policy_version === 2;
        const labels = {
          native: t('跟随客户端（默认）'),
          task: t('便捷模式'),
          ask: t('请求批准'),
          auto: t('帮我批准'),
          full: t('完全访问')
        };
        const notes = {
          native: '保留客户端权限设置。支持会话授权时，可在确认时自行选择。',
          task: '可在本轮重复读取已授权文献，或允许同类检索和链接查询。换网站、改操作或无法核实范围时会再次确认。',
          ask: '逐次确认工具请求。若客户端提供“允许本会话”，你可以选择在本会话内复用该授权。',
          auto: scoped
            ? '自动批准已授权文献的只读操作、可核实的网页检索和阅读，以及浏览器和 Zotero 的运行状态查询。检索词会发给目标网站。'
            : '自动批准范围内的文献读取、常规网页检索和链接查询。检索词会发给目标网站。文件写入、其他脚本及无法核实的操作仍需确认。',
          full: scoped
            ? '在只读检索基础上，自动批准可核实的检索命令和单个网站的访问请求。写入、其他命令及敏感操作仍需确认。'
            : '旧版组件可能自动批准执行命令、修改或删除文件及向外发送数据。建议更新本地运行组件。'
        };
        const items = modes.map((id) => [id, labels[id]]);
        if (legacy)
          items.unshift([
            cfg.permission_mode,
            t('沿用原设置') +
              ' · ' +
              (cfg.permission_mode === 'native'
                ? t('跟随客户端')
                : labels[cfg.permission_mode])
          ]);
        this.fill(permission, items, cfg.permission_mode);
        // Keep a saved legacy value without offering it as another mode.
        if (legacy) permission.firstChild.hidden = true;
        const describe = () => {
          permissionNote.textContent = t(notes[permission.value] || notes.ask);
        };
        permission.addEventListener('change', describe);
        describe();
        permissionLabel.append(permission);
      }
      const modelLabel = el('label', t('客户端模型')),
        model = el('input'),
        modelList = el('select'),
        effortLabel = el('label', t('推理强度')),
        effort = el('select');
      model.type = 'text';
      model.value = cfg.model;
      model.dataset.field = 'client-model';
      modelList.dataset.field = 'client-model-select';
      effort.dataset.field = 'client-effort';
      modelLabel.append(modelList);
      effortLabel.append(effort);
      const manual = el('label', t('模型（留空使用客户端默认）'));
      manual.append(model);
      advanced.append(manual);
      const updateOptions = (catalog, level) => {
        const value = model.value.trim();
        this.fill(modelList, this.options(catalog, value), value);
        const levels = this.levels(catalog, value);
        const fallback = this.defaultEffort(catalog, value);
        const items = [
          [
            '',
            t('跟随客户端') +
              (fallback ? ' · ' + app.reasoningName(fallback) : '')
          ],
          ...levels.map((v) => [v, app.reasoningName(v)])
        ];
        if (level && !levels.includes(level))
          items.push([level, app.reasoningName(level)]);
        this.fill(effort, items, level || '');
        effort.disabled = items.length === 1;
      };
      modelList.addEventListener('change', () => {
        model.value = modelList.value;
        updateOptions(this.catalog(app, kind), '');
      });
      model.addEventListener('change', () =>
        updateOptions(this.catalog(app, kind), '')
      );
      updateOptions(this.catalog(app, kind), cfg.effort);
      const notice = el(
        'p',
        t(
          cfg.installed
            ? cfg.login_supported
              ? '点击登录会先检查连接，需要授权时将打开浏览器。'
              : '已找到程序，请检查连接。'
            : cfg.missing_hint || '尚未找到客户端，请先安装。'
        ),
        'zra-note'
      );
      notice.dataset.status = 'client';
      notice.setAttribute('role', 'status');
      const base = app.path('/clients/' + kind);
      const probe = async (refresh = true) => {
        notice.textContent = t('正在检查客户端…');
        const status = await this.discover(app, kind, refresh);
        notice.textContent = t(status.message);
        notice.dataset.ready = String(status.ready);
        updateOptions(status, effort.value);
        return status;
      };
      const loginLabel = t('登录') + ' ' + cfg.name;
      const installLabel = t('一键安装 CLI');
      let pending = '';
      const setBusy = (busy) => {
        for (const control of [check, login, install, executable])
          control.disabled = busy;
      };
      const run = async (action) => {
        if (check.disabled || (action === 'install' && install.hidden)) return;
        setBusy(true);
        delete notice.dataset.ready;
        try {
          if (action === 'install') {
            const namespace = app.namespace;
            if (executable.value.trim()) return;
            install.textContent = t('正在安装…');
            notice.textContent = t(
              '正在下载并校验官方 CLI，完成后会自动检查连接。'
            );
            const saved = await app.api(base + '/install', 'POST');
            const clients = app.settings?.external_clients?.clients;
            if (
              app.namespace !== namespace ||
              !clients?.[kind] ||
              clients[kind].executable
            )
              return;
            clients[kind] = saved;
            delete app.clientCatalogs?.[kind];
            if (!card.isConnected) return;
            paint(saved);
          } else if (action === 'check') {
            if (!(await save())) return;
          } else if (
            executable.value.trim() !==
            app.settings.external_clients.clients[kind].executable
          ) {
            notice.textContent = t('程序路径已修改，请先保存并检查连接。');
            return;
          }
          const status = await probe();
          if (action === 'install' && status.installed)
            notice.textContent = t('CLI 已安装。') + ' ' + t(status.message);
          if (
            action !== 'login' ||
            status.ready ||
            !status.installed ||
            !card.isConnected
          )
            return;
          let job = await app.api(base + '/login', 'POST');
          if (job.state === 'opened') {
            notice.textContent = t(
              '请在 DeepSeek Harness 中完成登录，然后点击保存并连接。'
            );
            return;
          }
          pending = base + '/login/' + job.id;
          login.textContent = t('取消登录');
          login.disabled = false;
          notice.textContent = t(
            '请在浏览器中完成授权。登录后会自动检查连接。'
          );
          while (job.state === 'pending') {
            await new Promise((resolve) => win.setTimeout(resolve, 1000));
            if (!card.isConnected) return;
            job = await app.api(pending);
          }
          login.disabled = true;
          if (job.state === 'finished') await probe();
          else if (job.state === 'cancelled')
            notice.textContent = t('已取消登录。');
          else if (job.state === 'expired')
            notice.textContent = t('登录超时，请重新登录。');
          else
            notice.textContent = t('登录未完成，请重试或查看安装与登录说明。');
        } catch (error) {
          notice.textContent = t(error.message);
        } finally {
          pending = '';
          login.textContent = loginLabel;
          install.textContent = installLabel;
          setBusy(false);
        }
      };
      const login = app.button(doc, loginLabel, async () => {
        if (!pending) return run('login');
        login.disabled = true;
        try {
          await app.api(pending, 'DELETE');
        } catch (error) {
          notice.textContent = t(error.message);
          login.disabled = false;
        }
      });
      login.dataset.action = 'login-client';
      const check = app.button(doc, t('保存并连接'), () => run('check'));
      check.dataset.action = 'check-client';
      const install = app.button(doc, installLabel, () => run('install'));
      install.dataset.action = 'install-client';
      install.classList.add('zra-primary');
      const info = el('p', undefined, 'zra-note');
      const browserGrants = el('div', undefined, 'zra-client-actions');
      const revokeBrowser = async (browser, revision) => {
        if (check.disabled) return;
        setBusy(true);
        try {
          // Revoke immediately, without committing unrelated edits on this form.
          const saved = await app.api(app.path('/settings/clients'), 'PUT', {
            clients: {
              [kind]: {
                revoke_browser: browser,
                expected_permission_revision: revision
              }
            }
          });
          const next = saved.clients[kind];
          app.settings.external_clients.clients[kind] = next;
          fields.get(kind).saved = { ...next };
          paint(next);
          notice.textContent = t('已撤销浏览器控制权限。');
        } catch (error) {
          notice.textContent = t(error.message);
        } finally {
          setBusy(false);
        }
      };
      const paint = (saved) => {
        browserGrants.replaceChildren();
        for (const [browser, name] of Object.entries(
          saved.allowed_browsers || {}
        )) {
          const revoke = app.button(doc, t('撤销控制权限') + ' · ' + name, () =>
            revokeBrowser(browser, saved.permission_revision)
          );
          revoke.dataset.action = 'revoke-browser';
          browserGrants.append(revoke);
        }
        browserGrants.hidden = !browserGrants.childElementCount;
        badge.hidden = !saved.enabled;
        executable.placeholder =
          saved.detected || t('客户端可执行文件的完整路径');
        const pkg = saved.install;
        const offer =
          pkg &&
          !saved.installed &&
          !saved.executable &&
          !executable.value.trim();
        install.hidden = info.hidden = !offer;
        login.hidden = Boolean(offer) || !saved.login_supported;
        check.classList.toggle('zra-primary', !offer);
        if (offer) {
          info.textContent = [
            cfg.name + ' ' + pkg.version,
            Math.ceil(pkg.size / 1000000) + ' MB',
            t('从官方源下载到插件专用目录，安装后自动检查连接。'),
            ...(kind === 'deepseek'
              ? [t('此 CLI 为预发布版。使用账号登录请安装官方桌面版。')]
              : [])
          ].join(' · ');
        }
      };
      fields.set(kind, {
        // Keep the revision this window actually displayed. Another settings
        // window can replace the shared app.settings before this form is saved.
        saved: { ...cfg },
        enabled,
        executable,
        model,
        effort,
        permission,
        paint
      });
      executable.addEventListener('input', () =>
        paint(app.settings.external_clients.clients[kind])
      );
      paint(cfg);
      const help = app.button(doc, t('安装与登录说明'), () =>
        Zotero.launchURL(links[kind])
      );
      const actions = el('div', undefined, 'zra-client-actions');
      actions.append(install, login, check, help);
      const selectors = el('div', undefined, 'zra-client-selectors');
      selectors.append(modelLabel);
      if (cfg.model_options_supported) selectors.append(effortLabel);
      body.append(enabledLabel, selectors);
      if (permission) body.append(permissionLabel, permissionNote);
      body.append(browserGrants, advanced, info, actions, notice);
      cards.append(card);
      if (cfg.allowed_browsers) {
        // A grant may have been made in chat after Preferences was first loaded.
        card.addEventListener('toggle', async () => {
          if (!card.open) return;
          try {
            const current = await app.api(app.path('/settings/clients'));
            const fresh = current.clients[kind];
            const row = fields.get(kind);
            if (row.saved.permission_revision !== fresh.permission_revision)
              return;
            row.saved.allowed_browsers = fresh.allowed_browsers;
            paint(row.saved);
          } catch (error) {
            notice.textContent = t(error.message);
          }
        });
      }
      if (cfg.model_options_supported && cfg.installed && cfg.enabled) {
        const load = () => {
          if (!card.open) return;
          card.removeEventListener('toggle', load);
          probe(false).catch((error) => {
            notice.textContent = t(error.message);
          });
        };
        card.addEventListener('toggle', load);
      }
    }
    root.append(section);
  }
};
