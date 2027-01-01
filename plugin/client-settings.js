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
    return Object.entries(settings?.external_clients?.clients || {}).map(
      ([backend, cfg]) => {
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
      }
    );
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
    const headingRow = el('div', undefined, 'zra-section-header');
    headingRow.append(
      el('h2', t('本地客户端')),
      ZRASettingsUI.help(
        app,
        doc,
        t('本地客户端'),
        t(
          '点击任意行展开配置。登录本地 Agent 客户端后，点击“保存”。用量按客户端套餐计费。'
        ),
        t(
          '可沿用客户端默认模型，也可选择已有模型和推理强度。连接状态以最近一次检查为准。'
        )
      )
    );
    section.append(headingRow);
    const fields = new Map(),
      cards = el('div', undefined, 'zra-card-list');
    section.append(cards);
    const payload = () => ({
      default: app.settings.external_clients.default || 'api',
      clients: Object.fromEntries(
        [...fields].map(([kind, row]) => [
          kind,
          {
            enabled: true,
            ...(row.showThread && { show_thread: row.showThread.checked }),
            executable: row.executable.value.trim(),
            model: row.model.value.trim(),
            effort: row.effort.value || '',
            ...(row.permission && {
              permission_mode: row.permission.value
            }),
            ...(row.saved.desktop_permission_revision && {
              desktop_permission_revision:
                row.saved.desktop_permission_revision,
              change_desktop_default:
                row.permission.value !== row.saved.permission_mode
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
          [
            'full',
            'danger-full-access',
            'bypassPermissions',
            'fullAccess',
            'turbo'
          ].includes(client.permission_mode) &&
          (saved.permission_mode !== client.permission_mode ||
            (!saved.enabled && client.enabled) ||
            client.executable !== saved.executable)
        ) {
          const scoped = saved.permission_policy_version === 2;
          if (
            !app.confirmProcessing(
              saved.name +
                ' · ' +
                (saved.desktop_permission_revision
                  ? t('确认启用完全权限？')
                  : t('启用完全访问')),
              saved.desktop_permission_revision
                ? t(
                    'DeepSeek 和 Zotero 以后新建的 DeepSeek 对话将使用完全权限，可直接执行命令、修改文件和联网。现有对话的权限保持不变。'
                  )
                : scoped
                  ? '自动批准只读检索、可核实的检索命令和单个网站的访问请求。检索词会发给目标网站。修改或删除文件、其他命令及敏感操作仍需确认。此设置跨对话保留，直到你更改。确定启用吗？'
                  : '此客户端以后可通过插件执行命令、修改或删除文件、向外部服务发送数据，无需逐次确认。设置会跨对话保留，直到你更改。确定启用吗？'
            )
          ) {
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
        if (
          row.saved.desktop_permission_revision &&
          row.permission &&
          row.permission.value !== row.saved.permission_mode
        ) {
          row.permission.value = row.saved.permission_mode;
          row.permission.dispatchEvent(new win.Event('change'));
        }
        row.paint(row.saved);
      }
      return true;
    };
    const links = {
      codex: 'https://developers.openai.com/codex/cli/',
      claude: 'https://code.claude.com/docs/en/setup',
      antigravity: 'https://antigravity.google/docs/cli/',
      workbuddy: 'https://www.workbuddy.cn/',
      deepseek: 'https://github.com/deepseek-ai/deepseek-harness'
    };
    for (const [kind, cfg] of Object.entries(data.clients)) {
      const card = el('details', undefined, 'zra-client-card');
      card.dataset.client = kind;
      const title = el('span', undefined, 'zra-card-heading');
      const heading = el('summary', undefined, 'zra-card-summary');
      const icon = el('img', undefined, 'zra-card-icon');
      const nativeIcon = kind === 'deepseek' || kind === 'workbuddy';
      icon.src =
        assetRoot + 'icons/clients/' + kind + (nativeIcon ? '.png' : '.svg');
      if (nativeIcon) icon.classList.add('zra-client-native-icon');
      icon.alt = '';
      icon.setAttribute('aria-hidden', 'true');
      icon.width = icon.height = 36;
      const badge = el('span', undefined, 'zra-settings-badge');
      const caption = el('span', undefined, 'zra-card-caption');
      const labels = el('span', undefined, 'zra-card-labels');
      title.append(el('strong', cfg.name));
      labels.append(title, caption, badge);
      heading.append(icon, labels);
      const body = el('div', undefined, 'zra-card-body');
      card.append(heading, body);
      const visibilityText = t('在客户端显示 Zotero 会话');
      const visibility =
        typeof cfg.show_thread === 'boolean'
          ? ZRASettingsUI.toggle(app, doc, visibilityText)
          : null;
      const showThread = visibility?.input;
      const fieldRow = (label, control, tip) => {
        const row = el('div', undefined, 'zra-client-field');
        const title = el('div', undefined, 'zra-client-field-name');
        const text = el('label', label);
        control.id = 'zra-' + kind + '-' + control.dataset.field;
        text.htmlFor = control.id;
        title.append(text);
        if (tip) title.append(tip);
        row.append(title, control);
        return row;
      };
      const pathLabel = el('label', t('程序路径（留空自动查找）')),
        executable = el('input');
      executable.type = 'text';
      executable.value = cfg.executable;
      executable.dataset.field = 'client-executable';
      pathLabel.append(executable);
      const advanced = el('details', undefined, 'zra-client-path');
      advanced.append(el('summary', t('高级路径设置')), pathLabel);
      const permission = cfg.permission_mode ? el('select') : null;
      const permissionLabel = cfg.desktop_permission_revision
        ? t('新对话默认权限')
        : t('工具授权策略');
      const permissionNotes = [];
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
        const readNote =
          '读已授权的文献、查网页时，通常不用反复点“允许”。联网时，网站会收到检索词。';
        const notes = {
          native: [
            '按客户端原有的权限设置处理。',
            '如果有“允许本会话”选项，选中后这次对话里的同类操作就不用重复确认。'
          ],
          task: [
            '你可以允许客户端在本轮重复读取已授权的文献，或进行同类检索和链接查询。',
            '换网站、改做其他操作或无法确认用途时，会再问你。'
          ],
          ask: [
            '客户端请求使用工具时，由你决定是否允许。',
            '如果有“允许本会话”选项，选中后这次对话里的同类操作就不用重复确认。'
          ],
          auto: scoped
            ? [
                readNote,
                '检查浏览器和 Zotero 是否在运行时，插件也会自动同意。',
                '运行命令、修改文件或单独申请网站访问权限时，仍会先问你。'
              ]
            : [
                '自动批准范围内的文献读取、常规网页检索和链接查询。检索词会发给目标网站。文件写入、其他脚本及无法核实的操作仍需确认。'
              ],
          full: scoped
            ? [
                readNote,
                '需要访问指定网站或运行检索命令时，插件核实后会替你点“允许”。',
                '新建、修改或删除文件，或执行其他命令前，仍会先问你。'
              ]
            : [
                '旧版组件可能自动批准执行命令、修改或删除文件及向外发送数据。建议更新本地运行组件。'
              ]
        };
        if (cfg.permission_policy_version === 3) {
          Object.assign(labels, {
            follow: t('跟随客户端（默认）'),
            user: t('请求批准'),
            auto_review: t('帮我批准'),
            'danger-full-access': t('完全访问'),
            'request-review': 'Request Review',
            turbo: 'Turbo',
            default: 'Default',
            acceptEdits: 'Accept Edits',
            plan: 'Plan',
            auto: 'Auto',
            dontAsk: 'Don’t Ask',
            bypassPermissions: 'Bypass Permissions',
            'read-only': t('只读'),
            'workspace-write': t('工作区写入'),
            'default-sandbox': t('默认权限'),
            fullAccess: t('允许完全访问')
          });
          const full = [
            '由客户端授予完全访问，可能执行命令、修改文件和访问网络。'
          ];
          Object.assign(notes, {
            follow: ['使用客户端在本次连接中的默认权限。'],
            user: ['Codex 在工作区内运行，超出权限的请求交给你审核。'],
            auto_review: ['由 Codex 原生审核代理处理符合条件的批准请求。'],
            'danger-full-access': full,
            'request-review': [
              '按 Antigravity 的 Request Review 规则请求批准。'
            ],
            turbo: full,
            default: ['采用 Claude Code 的默认审批。'],
            acceptEdits: [
              'Claude Code 自动接受文件编辑，其他操作沿用客户端策略。'
            ],
            plan: ['Claude Code 使用规划模式。'],
            auto: ['使用 Claude Code 的自动审核，需要客户端与账号支持。'],
            dontAsk: ['Claude Code 拒绝需要询问的操作。'],
            bypassPermissions: full,
            'read-only': ['由 DeepSeek Harness 使用只读沙箱。'],
            'workspace-write': ['由 DeepSeek Harness 使用工作区写入权限。'],
            'default-sandbox': ['由 WorkBuddy 处理默认权限。'],
            fullAccess: full
          });
        }
        if (kind === 'deepseek' && cfg.permission_policy_version === 3) {
          Object.assign(labels, {
            'read-only': t('仅可查看'),
            'workspace-write': t('工作区内修改'),
            'danger-full-access': t('完全权限')
          });
          if (cfg.desktop_permission_revision) {
            for (const id of modes)
              notes[id] = [
                ...notes[id],
                '与 DeepSeek 桌面端共用新对话默认权限。当前对话请在输入框旁切换。'
              ];
          }
        }
        const lines = Math.max(
          ...Object.values(notes).map((items) => items.length)
        );
        for (let i = 0; i < lines; i++) permissionNotes.push(el('p'));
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
          const selected = notes[permission.value] || notes.ask;
          permissionNotes.forEach((line, index) => {
            line.textContent = selected[index] ? t(selected[index]) : '';
            line.hidden = !selected[index];
          });
        };
        permission.addEventListener('change', describe);
        describe();
      }
      const model = el('input'),
        modelList = el('select'),
        effort = el('select');
      model.type = 'text';
      model.value = cfg.model;
      model.dataset.field = 'client-model';
      modelList.dataset.field = 'client-model-select';
      effort.dataset.field = 'client-effort';
      const manual = el('label', t('模型（留空使用客户端默认）'));
      manual.append(model);
      advanced.append(manual);
      const showSummary = (saved, catalog) => {
        const changed = executable.value.trim() !== (saved.executable || '');
        if (changed) catalog = null;
        const connected = catalog?.ready === true;
        const installed = catalog?.installed ?? saved.installed;
        badge.dataset.active = String(connected);
        badge.textContent = t(
          changed
            ? '待保存'
            : connected
              ? '已连接'
              : !installed
                ? '未检测到 CLI'
                : !catalog
                  ? '待检测'
                  : /未登录|请.*登录|sign in|log in|login required/i.test(
                        catalog.message || ''
                      )
                    ? '待登录'
                    : '未连接'
        );
        const id = saved.model || catalog?.default_model || '';
        const level = saved.effort || this.defaultEffort(catalog, id);
        const modelName = this.modelName(id);
        caption.textContent =
          changed || !installed
            ? ''
            : [modelName, level && app.reasoningName(level)]
                .filter(Boolean)
                .join(' · ');
        caption.title = caption.textContent;
        canSignInAgain = connected;
        if (!pending) paintLogin();
      };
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
      const notice = el('p', '', 'zra-client-status');
      notice.dataset.status = 'client';
      notice.setAttribute('role', 'status');
      const base = app.path('/clients/' + kind);
      const probe = async (refresh = true) => {
        badge.dataset.active = 'false';
        badge.textContent = t('检测中');
        notice.textContent = t('正在检查客户端…');
        let status;
        try {
          status = await this.discover(app, kind, refresh);
        } catch (e) {
          badge.textContent = t('未连接');
          throw e;
        }
        showSummary(fields.get(kind).saved, status);
        notice.textContent = !refresh && status.ready ? '' : t(status.message);
        notice.dataset.ready = String(status.ready);
        updateOptions(status, effort.value);
        return status;
      };
      const installLabel = t('一键安装 CLI');
      let pending = '',
        canSignInAgain = false;
      const paintLogin = () => {
        const caption = canSignInAgain ? t('重新登录') : t('登录客户端');
        login.textContent = caption;
        login.setAttribute('aria-label', caption + ' ' + cfg.name);
      };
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
            notice.textContent = t('程序路径已修改，请先点击“保存”。');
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
              '请在 DeepSeek Harness 中完成登录，然后点击“保存”。'
            );
            return;
          }
          pending = base + '/login/' + job.id;
          login.textContent = t('取消登录');
          login.setAttribute('aria-label', t('取消登录') + ' ' + cfg.name);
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
          else notice.textContent = t('登录未完成，请重试或查看安装说明。');
        } catch (error) {
          notice.textContent = t(error.message);
        } finally {
          pending = '';
          paintLogin();
          install.textContent = installLabel;
          setBusy(false);
        }
      };
      const login = app.button(doc, t('登录客户端'), async () => {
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
      const check = app.button(doc, t('保存'), () => run('check'));
      check.dataset.action = 'check-client';
      const install = app.button(doc, installLabel, () => run('install'));
      install.dataset.action = 'install-client';
      install.classList.add('zra-primary');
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
        showSummary(saved, this.catalog(app, kind));
        executable.placeholder =
          saved.detected || t('客户端可执行文件的完整路径');
        const pkg = saved.install;
        const offer =
          pkg &&
          !saved.installed &&
          !saved.executable &&
          !executable.value.trim();
        executable.title =
          !saved.installed && !executable.value.trim()
            ? t(saved.missing_hint || '尚未找到客户端，请先安装。')
            : '';
        install.hidden = !offer;
        login.hidden = Boolean(offer) || !saved.login_supported;
        check.classList.toggle('zra-primary', !offer);
        if (offer) {
          install.title = [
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
        showThread,
        executable,
        model,
        effort,
        permission,
        paint
      });
      executable.addEventListener('input', () =>
        paint(app.settings.external_clients.clients[kind])
      );
      const help = app.button(doc, t('安装说明'), () =>
        Zotero.launchURL(links[kind])
      );
      help.classList.add('zra-text-action');
      help.append(el('span', '↗'));
      help.lastElementChild.setAttribute('aria-hidden', 'true');
      const selectors = el('div', undefined, 'zra-client-selectors');
      selectors.append(fieldRow(t('默认模型'), modelList));
      if (cfg.model_options_supported)
        selectors.append(fieldRow(t('推理强度'), effort));
      if (permission) {
        selectors.append(
          fieldRow(
            permissionLabel,
            permission,
            ZRASettingsUI.help(app, doc, permissionLabel, ...permissionNotes)
          )
        );
      }
      if (showThread) {
        showThread.dataset.field = kind + '-show-thread';
        showThread.checked = cfg.show_thread;
        const row = el('div', undefined, 'zra-client-visibility');
        const title = el('div', undefined, 'zra-client-field-name');
        const caption = el('label', visibilityText);
        showThread.id = 'zra-' + kind + '-show-thread';
        caption.htmlFor = showThread.id;
        title.append(
          caption,
          ZRASettingsUI.help(
            app,
            doc,
            visibilityText,
            t(
              kind === 'codex'
                ? '开启后，对话会显示在 Codex 的“最近聊天”里。'
                : '开启后，Zotero 对话会保存在客户端的聊天记录里。是否显示在侧栏由客户端决定。'
            ),
            t(
              kind === 'codex'
                ? '关闭后，每次回答结束时会自动隐藏这段对话。'
                : kind === 'workbuddy' || kind === 'claude'
                  ? '关闭后，新对话只保存在 Zotero。客户端已有的聊天记录会保留。'
                  : '关闭后，新对话会单独保存，不出现在客户端的聊天列表里。已有记录会保留。'
            )
          )
        );
        row.append(title, visibility.label);
        selectors.append(row);
      }
      const actions = el(
        'div',
        undefined,
        'zra-client-actions zra-client-footer'
      );
      const instructions = el('div', undefined, 'zra-client-links');
      instructions.append(help);
      const buttons = el('div', undefined, 'zra-client-buttons');
      buttons.append(install, login, check);
      actions.append(advanced, instructions, buttons);
      body.append(selectors, browserGrants, actions, notice);
      paint(cfg);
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
      if (cfg.model_options_supported && cfg.installed) {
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
