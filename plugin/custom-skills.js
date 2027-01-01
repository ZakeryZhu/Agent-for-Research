/* exported ZRACustomSkills */
// Only user-selected Markdown is imported. No file references or executable
// front matter are resolved, and task requests never include local paths.
var ZRACustomSkills = (() => {
  const t = (...args) => ZRAI18n.t(...args);
  const key = (value) => value.trim().normalize('NFKC').toLowerCase();
  const invalid = () =>
    Error(t('请使用 UTF-8 编码的 Markdown 文件，正文需为 1 至 24000 个字符。'));
  function validate(skill) {
    if (
      !skill ||
      typeof skill.name !== 'string' ||
      !skill.name.trim() ||
      skill.name.length > 80 ||
      /[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(skill.name)
    )
      throw Error(t('技能名称需为 1 至 80 个字符。'));
    if (
      typeof skill.content !== 'string' ||
      !skill.content.trim() ||
      skill.content.length > 24000 ||
      skill.content.includes('\0')
    )
      throw invalid();
    // Skills imported before switches were introduced remain available.
    return {
      name: skill.name.trim(),
      content: skill.content.trim(),
      enabled: skill.enabled === undefined || skill.enabled === true
    };
  }
  function parse(text, filename) {
    let content = text
        .replace(/^\uFEFF/u, '')
        .replace(/\r\n?/g, '\n')
        .trim(),
      name = '';
    if (/^---[ \t]*\n/.test(content)) {
      const lines = content.split('\n');
      const end = lines.findIndex(
        (line, i) => i > 0 && /^(---|\.\.\.)[ \t]*$/.test(line)
      );
      if (end < 0) throw Error(t('技能文件开头的元数据缺少结束标记。'));
      name =
        lines
          .slice(1, end)
          .find((line) => /^name\s*:/.test(line))
          ?.replace(/^name\s*:/, '')
          .trim() || '';
      name = name.replace(/^(['"])(.*)\1$/, '$2');
      content = lines
        .slice(end + 1)
        .join('\n')
        .trim();
    }
    name ||=
      content.match(/^#\s+([^\n]+)/m)?.[1] || filename.replace(/\.md$/i, '');
    return { name, content };
  }
  async function readFile(path) {
    if (!/\.md$/i.test(path) || (await IOUtils.stat(path)).size > 128 * 1024)
      throw invalid();
    const data = await IOUtils.read(path, { maxBytes: 128 * 1024 + 1 });
    if (data.length > 128 * 1024) throw invalid();
    let text;
    try {
      const Decoder = Zotero.getMainWindow().TextDecoder;
      text = new Decoder('utf-8', { fatal: true }).decode(data);
    } catch {
      throw invalid();
    }
    const draft = parse(text, PathUtils.filename(path));
    return validate({ ...draft, name: draft.name.slice(0, 80) });
  }
  async function choose(win) {
    const { FilePicker } = ChromeUtils.importESModule(
      'chrome://zotero/content/modules/filePicker.mjs'
    );
    const picker = new FilePicker();
    picker.init(win, t('导入技能'), picker.modeOpen);
    picker.appendFilter('Markdown', '*.md');
    return (await picker.show()) === picker.returnOK ? picker.file : null;
  }
  class Library {
    constructor(app, profile) {
      this.app = app;
      this.path = PathUtils.join(profile, 'zra-custom-skills.json');
      this.entries = [];
      this.writing = Promise.resolve();
    }
    get enabledEntries() {
      return this.entries.filter((item) => item.enabled);
    }
    async load() {
      if (await IOUtils.exists(this.path)) {
        try {
          const data = await IOUtils.readJSON(this.path);
          this.entries = data.map(validate);
        } catch {
          // Never overwrite an unreadable library with a new empty one.
          this.unreadable = true;
        }
      }
    }
    save(previous, next) {
      // Each edit rewrites the library. Queue changes to different switches.
      const saved = this.writing.then(() => this.write(previous, next));
      this.writing = saved.catch(() => {});
      return saved;
    }
    async write(previous, next) {
      if (this.unreadable || (previous && !this.entries.includes(previous)))
        throw Error(t('技能列表已变化，请重新打开设置。'));
      const entries = this.entries.slice();
      next = validate(next);
      if (entries.some((s) => s !== previous && key(s.name) === key(next.name)))
        throw Error(t('已有同名技能，请修改名称。'));
      if (previous) entries[entries.indexOf(previous)] = next;
      else entries.push(next);
      await IOUtils.writeUTF8(this.path, JSON.stringify(entries), {
        tmpPath: this.path + '.tmp'
      });
      this.entries = entries;
      const app = this.app;
      if (previous) {
        if (app.selectedSkill === previous) app.selectedSkill = null;
        for (const drafts of [app.drafts, app.failedDrafts])
          for (const draft of drafts?.values() || [])
            if (draft.skill === previous) delete draft.skill;
      }
      for (const view of app.views.values()) view.renderSkills();
      return next;
    }
    mount(win, panel) {
      const doc = win.document,
        app = this.app,
        el = (...args) => app.el(doc, ...args);
      const section = el('section', undefined, 'zra-skill-import');
      panel.append(section);
      const status = el('p', '', 'zra-settings-result');
      status.setAttribute('role', 'status');
      const list = el('div', undefined, 'zra-skill-list');
      const form = el('div', undefined, 'zra-skill-form');
      const button = (caption, fn) =>
        app.button(doc, caption, async () => {
          status.textContent = '';
          try {
            await fn();
          } catch (e) {
            status.textContent = e.message;
          }
        });
      const importButton = button('+ ' + t('导入技能'), async () => {
        const path = await this.choose(win);
        if (path) preview(await readFile(path));
      });
      const bar = el('div', undefined, 'zra-section-header');
      bar.append(
        el('h2', t('已安装技能')),
        ZRASettingsUI.help(
          app,
          doc,
          t('已安装技能'),
          t('点击“+ 导入技能”，选择文件并确认导入。'),
          t(
            '在聊天框行首输入 / 或 ／，选择已启用的自定义技能，再输入问题并发送。'
          ),
          t(
            '点击技能名称可预览正文。关闭右侧开关后，该技能不再出现在斜杠菜单里。'
          )
        ),
        importButton
      );
      importButton.classList.add('zra-import-skill');
      section.append(bar, status, form, list);
      let order = 0;
      const row = (name, checked, update, content) => {
        const entry = el('div', undefined, 'zra-integration-row');
        const { input, label } = ZRASettingsUI.toggle(app, doc, name);
        input.checked = checked;
        input.addEventListener('change', async () => {
          input.disabled = true;
          status.textContent = '';
          try {
            checked = await update(input.checked);
          } catch (e) {
            status.textContent = e.message;
          } finally {
            input.checked = checked;
            input.disabled = false;
          }
        });
        const nameplate = el('div', undefined, 'zra-skill-title');
        const nameNode = el(
          content ? 'span' : 'h3',
          name,
          'zra-integration-name'
        );
        if (content) {
          const preview = el('pre', undefined, 'zra-skill-preview');
          preview.id = 'zra-skill-preview-' + ++order;
          preview.hidden = true;
          preview.tabIndex = 0;
          const expand = app.button(doc, '', () => {
            preview.hidden = !preview.hidden;
            expand.setAttribute('aria-expanded', String(!preview.hidden));
            preview.textContent = preview.hidden ? '' : content;
          });
          expand.classList.add('zra-skill-toggle');
          expand.setAttribute('aria-expanded', 'false');
          expand.setAttribute('aria-controls', preview.id);
          expand.append(nameNode);
          nameplate.append(expand);
          entry.append(nameplate, label, preview);
        } else {
          nameplate.append(nameNode);
          entry.append(nameplate, label);
        }
        list.append(entry);
        return { entry, input };
      };
      const review = row(
        t('文献综述写作'),
        app.settings.review_skill.enabled,
        async (enabled) => {
          app.settings.review_skill = await app.api(
            app.path('/settings/review-skill'),
            'PUT',
            { enabled }
          );
          return app.settings.review_skill.enabled;
        }
      );
      review.entry.classList.add('zra-review-settings');
      if (!app.settings.review_skill.available) {
        review.input.disabled = true;
        review.entry.title = t('技能文件已移除，普通问答和检索仍可用。');
        review.input.setAttribute('aria-description', review.entry.title);
      }
      if (this.unreadable) {
        importButton.disabled = true;
        status.textContent = t('无法读取已导入的技能，原文件已保留。');
        return;
      }
      const addCustom = (item) => {
        row(
          item.name,
          item.enabled,
          async (enabled) => {
            item = await this.save(item, { ...item, enabled });
            return item.enabled;
          },
          item.content
        );
      };
      this.entries.forEach(addCustom);
      const closePreview = () => {
        form.replaceChildren();
        list.hidden = false;
        importButton.disabled = false;
        importButton.focus();
      };
      const preview = (item) => {
        importButton.disabled = true;
        list.hidden = true;
        const name = el('input');
        name.type = 'text';
        name.maxLength = 80;
        name.setAttribute('aria-label', t('技能名称'));
        name.value = item.name;
        const content = el('pre', item.content, 'zra-skill-preview');
        const actions = el('div', undefined, 'zra-skill-actions');
        const cancel = button(t('取消'), closePreview);
        const save = button(t('确认导入'), async () => {
          save.disabled = cancel.disabled = true;
          try {
            addCustom(
              await this.save(null, { name: name.value, content: item.content })
            );
            closePreview();
          } finally {
            save.disabled = cancel.disabled = false;
          }
        });
        actions.append(name, cancel, save);
        form.replaceChildren(actions, content);
        name.focus();
      };
    }
    choose(win) {
      return choose(win);
    }
  }
  return Library;
})();
