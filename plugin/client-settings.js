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
            ? '已找到程序，请检查连接。'
            : '尚未找到客户端，请安装并登录后检查连接。'
        ),
        'zra-note'
      );
      notice.dataset.status = 'client';
      notice.setAttribute('role', 'status');
      const check = app.button(doc, t('保存并检查连接'), async () => {
        check.disabled = true;
        notice.textContent = t('正在检查客户端…');
        try {
          await save();
          const status = await app.api(
            app.path('/clients/' + kind + '/check'),
            'POST'
          );
          notice.textContent = t(status.message);
          notice.dataset.ready = String(status.ready);
          modelList.replaceChildren();
          for (const entry of status.models || []) {
            const option = el('option');
            option.value = entry.id || entry.modelId;
            option.label = entry.name || option.value;
            modelList.append(option);
          }
        } catch (error) {
          notice.textContent = t(error.message);
        } finally {
          check.disabled = false;
        }
      });
      check.dataset.action = 'check-client';
      const help = app.button(doc, t('安装与登录说明'), () =>
        Zotero.launchURL(links[kind])
      );
      card.append(enabledLabel, pathLabel, modelLabel, notice, check, help);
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
