/* exported ZRAClientSettings */
var ZRAClientSettings = {
  choices(settings) {
    return Object.entries(settings?.external_clients?.clients || {})
      .filter(([, cfg]) => cfg.enabled)
      .map(([backend, cfg]) => ({
        id: 'client:' + backend,
        connection: 'client:' + backend,
        backend,
        model: cfg.model || '',
        name: cfg.name,
        reasoning_capabilities: { mode: 'none', choices: ['default'] }
      }));
  },
  render(app, win, root) {
    const data = app.settings?.external_clients;
    if (!data) return;
    const doc = win.document,
      t = (text) => ZRAI18n.t(text),
      el = (tag, text, cls) => app.el(doc, tag, text, cls),
      section = el(
        'details',
        undefined,
        'zra-settings-section zra-client-settings'
      );
    section.open = data.default !== 'api' || !app.settings.configured;
    section.append(
      el('summary', t('外部客户端')),
      el(
        'p',
        t(
          '在聊天模型菜单选择客户端，即可直接提问。登录和用量沿用客户端，科研工具提供当前范围内的文献。'
        ),
        'zra-note'
      ),
      el(
        'p',
        t(
          '同一聊天会续接客户端会话；切换客户端或改变文献范围时，会使用独立的客户端上下文。'
        ),
        'zra-note'
      )
    );
    const defaultLabel = el('label', t('默认回答方式')),
      defaultSelect = el('select');
    defaultSelect.dataset.field = 'default-client';
    for (const [value, label] of [
      ['api', t('API 模型')],
      ...Object.entries(data.clients).map(([kind, cfg]) => [kind, cfg.name])
    ]) {
      defaultSelect.append(Object.assign(el('option', label), { value }));
    }
    defaultSelect.value = data.default;
    defaultLabel.append(defaultSelect);
    section.append(defaultLabel);
    const fields = new Map(),
      result = el('p', '', 'zra-settings-result');
    result.setAttribute('role', 'status');
    const payload = () => ({
      default: defaultSelect.value,
      clients: Object.fromEntries(
        [...fields].map(([kind, row]) => [
          kind,
          {
            enabled: row.enabled.checked,
            executable: row.executable.value.trim(),
            model: row.model.value.trim()
          }
        ])
      )
    });
    const save = async () => {
      const previous = app.settings.external_clients.default;
      const value = await app.api(
        app.path('/settings/clients'),
        'PUT',
        payload()
      );
      app.settings.external_clients = value;
      if (previous !== value.default) {
        const choice = app.defaultModelChoice();
        if (choice) app.setChatModel(choice.id);
      }
      app.render();
      result.textContent = t('客户端设置已保存。');
    };
    const links = {
      codex: 'https://developers.openai.com/codex/cli/',
      claude: 'https://code.claude.com/docs/en/setup',
      antigravity: 'https://antigravity.google/docs/cli/'
    };
    for (const [kind, cfg] of Object.entries(data.clients)) {
      const card = el('fieldset', undefined, 'zra-client-card');
      card.dataset.client = kind;
      card.append(el('legend', cfg.name));
      const enabled = el('input');
      enabled.type = 'checkbox';
      enabled.checked = cfg.enabled;
      const enabledLabel = el('label', undefined, 'zra-client-enabled');
      enabledLabel.append(enabled, el('span', t('在聊天菜单中启用')));
      const pathLabel = el('label', t('程序路径（留空自动查找）')),
        executable = el('input');
      executable.type = 'text';
      executable.value = cfg.executable;
      executable.placeholder = cfg.detected || t('客户端可执行文件的完整路径');
      executable.dataset.field = 'client-executable';
      pathLabel.append(executable);
      const advanced = el('details');
      advanced.append(el('summary', t('高级设置')), pathLabel);
      const modelLabel = el('label', t('模型（留空使用客户端默认）')),
        model = el('input'),
        modelList = el('datalist');
      model.type = 'text';
      model.value = cfg.model;
      model.dataset.field = 'client-model';
      modelList.id = 'zra-client-models-' + kind;
      model.setAttribute('list', modelList.id);
      modelLabel.append(model, modelList);
      fields.set(kind, { enabled, executable, model });
      const notice = el(
        'p',
        t(
          cfg.installed
            ? cfg.login_supported
              ? '点击登录会先检查连接，需要授权时将打开浏览器。'
              : '已找到程序，请检查连接。'
            : '尚未找到客户端，请先安装。'
        ),
        'zra-note'
      );
      notice.dataset.status = 'client';
      notice.setAttribute('role', 'status');
      const base = app.path('/clients/' + kind);
      const probe = async () => {
        notice.textContent = t('正在检查客户端…');
        const status = await app.api(base + '/check', 'POST');
        notice.textContent = t(status.message);
        notice.dataset.ready = String(status.ready);
        modelList.replaceChildren();
        for (const entry of status.models || []) {
          const option = el('option');
          option.value = entry.id || entry.modelId;
          option.label = entry.name || option.value;
          modelList.append(option);
        }
        return status;
      };
      const loginLabel = t('登录') + ' ' + cfg.name;
      let pending = '';
      const run = async (signIn) => {
        check.disabled = login.disabled = executable.disabled = true;
        delete notice.dataset.ready;
        try {
          if (!signIn) await save();
          else if (
            executable.value.trim() !==
            app.settings.external_clients.clients[kind].executable
          ) {
            notice.textContent = t('程序路径已修改，请先保存并检查连接。');
            return;
          }
          const status = await probe();
          if (!signIn || status.ready || !status.installed || !card.isConnected)
            return;
          let job = await app.api(base + '/login', 'POST');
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
          check.disabled = login.disabled = executable.disabled = false;
        }
      };
      const login = app.button(doc, loginLabel, async () => {
        if (!pending) return run(true);
        login.disabled = true;
        try {
          await app.api(pending, 'DELETE');
        } catch (error) {
          notice.textContent = t(error.message);
          login.disabled = false;
        }
      });
      login.dataset.action = 'login-client';
      const check = app.button(doc, t('保存并检查连接'), () => run(false));
      check.dataset.action = 'check-client';
      const help = app.button(doc, t('安装与登录说明'), () =>
        Zotero.launchURL(links[kind])
      );
      const actions = el('div', undefined, 'zra-client-actions');
      if (cfg.login_supported) actions.append(login);
      actions.append(check, help);
      card.append(enabledLabel, actions, notice, modelLabel, advanced);
      section.append(card);
    }
    const button = app.button(doc, t('保存客户端设置'), async () => {
      button.disabled = true;
      try {
        await save();
      } catch (error) {
        result.textContent = t(error.message);
      } finally {
        button.disabled = false;
      }
    });
    button.dataset.action = 'save-clients';
    section.append(button, result);
    root.append(section);
  }
};
