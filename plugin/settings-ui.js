/* exported ZRASettingsUI */
var ZRASettingsUI = (() => {
  const fonts = {
    system: "system-ui, 'Microsoft YaHei', sans-serif",
    sans: "Arial, 'Microsoft YaHei', sans-serif",
    serif: "Georgia, 'Songti SC', SimSun, serif",
    mono: "Consolas, 'SF Mono', 'Microsoft YaHei', monospace",
    yahei: "'Microsoft YaHei', 'PingFang SC', sans-serif",
    simsun: "SimSun, 'Songti SC', serif",
    kaiti: "KaiTi, 'Kaiti SC', serif",
    fangsong: "FangSong, 'STFangsong', serif",
    pingfang: "'PingFang SC', 'Microsoft YaHei', sans-serif",
    notoSans: "'Noto Sans CJK SC', 'Source Han Sans SC', sans-serif",
    notoSerif: "'Noto Serif CJK SC', 'Source Han Serif SC', serif",
    segoe: "'Segoe UI', 'Microsoft YaHei', sans-serif",
    arial: "Arial, 'Microsoft YaHei', sans-serif",
    helvetica: "'Helvetica Neue', Arial, sans-serif",
    verdana: "Verdana, 'Microsoft YaHei', sans-serif",
    tahoma: "Tahoma, 'Microsoft YaHei', sans-serif",
    georgia: "Georgia, 'Songti SC', SimSun, serif",
    times: "'Times New Roman', SimSun, serif",
    consolas: "Consolas, 'SF Mono', monospace",
    jetbrains: "'JetBrains Mono', Consolas, monospace"
  };
  const palettes = {
    light: ['#ffffff', '#222222', '#333333'],
    dark: ['#1e1e1e', '#eeeeee', '#c8d4ef'],
    paper: ['#f7f3e9', '#302820', '#77553a']
  };
  const colorNames = ['background', 'foreground', 'accent'];
  const isColor = (value) =>
    typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value);
  const theme = (app) => {
    const value = app.getPref('interfaceTheme', 'light');
    return Object.hasOwn(palettes, value) ? value : 'light';
  };
  function colors(app) {
    const palette = palettes[theme(app)];
    return colorNames.map((name, index) => {
      const color = app.getPref('interfaceColor-' + name, '');
      return isColor(color) ? color : palette[index];
    });
  }
  function luminance(hex) {
    const [r, g, b] = hex
      .slice(1)
      .match(/../g)
      .map((byte) => {
        const n = parseInt(byte, 16) / 255;
        return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4;
      });
    return r * 0.2126 + g * 0.7152 + b * 0.0722;
  }
  function apply(app, node) {
    const [paper, ink, accent] = colors(app);
    const font = app.getPref('interfaceFont', 'system');
    node.style.setProperty('--paper', paper);
    node.style.setProperty('--ink', ink);
    node.style.setProperty('--accent', accent);
    node.style.setProperty(
      '--on-accent',
      luminance(accent) > 0.179 ? '#000' : '#fff'
    );
    node.style.setProperty(
      '--interface-font',
      Object.hasOwn(fonts, font) ? fonts[font] : fonts.system
    );
    node.style.colorScheme = luminance(paper) < 0.179 ? 'dark' : 'light';
  }
  function appearance(app, doc, panel, language, t, onChange) {
    const row = (name, control) => {
      const label = app.el(doc, 'div', undefined, 'zra-appearance-row');
      control.setAttribute('aria-label', name);
      label.append(app.el(doc, 'strong', name), control);
      panel.append(label);
    };
    const select = (name, choices, selected, change, field) => {
      const input = app.el(doc, 'select');
      input.dataset.field = field;
      for (const [value, label] of choices)
        input.append(Object.assign(app.el(doc, 'option', label), { value }));
      input.value = selected;
      input.addEventListener('change', () => change(input.value));
      row(name, input);
      return input;
    };
    row(t('界面语言'), language);
    const preset = select(
      t('主题'),
      [
        ['light', t('浅色')],
        ['dark', t('深色')],
        ['paper', t('纸张')]
      ],
      theme(app),
      (value) => {
        app.setPref('interfaceTheme', value);
        for (const name of colorNames)
          app.setPref('interfaceColor-' + name, '');
        repaint();
      },
      'interface-theme'
    );
    const colorInputs = colorNames.map((name, i) => {
      const input = app.el(doc, 'input');
      input.type = 'color';
      input.dataset.field = 'interface-' + name;
      input.value = colors(app)[i];
      input.addEventListener('input', () => {
        if (isColor(input.value))
          app.setPref('interfaceColor-' + name, input.value);
        onChange();
      });
      row(t(['背景', '前景', '强调色'][i]), input);
      return input;
    });
    const preferredFont = app.getPref('interfaceFont', 'system');
    const font = select(
      t('字体'),
      [
        ['system', t('系统字体')],
        ['sans', t('无衬线')],
        ['serif', t('衬线')],
        ['mono', t('等宽')],
        ['yahei', t('微软雅黑')],
        ['simsun', t('宋体')],
        ['kaiti', t('楷体')],
        ['fangsong', t('仿宋')],
        ['pingfang', t('苹方')],
        ['notoSans', t('思源黑体')],
        ['notoSerif', t('思源宋体')],
        ['segoe', 'Segoe UI'],
        ['arial', 'Arial'],
        ['helvetica', 'Helvetica Neue'],
        ['verdana', 'Verdana'],
        ['tahoma', 'Tahoma'],
        ['georgia', 'Georgia'],
        ['times', 'Times New Roman'],
        ['consolas', 'Consolas'],
        ['jetbrains', 'JetBrains Mono']
      ],
      Object.hasOwn(fonts, preferredFont) ? preferredFont : 'system',
      (value) => {
        app.setPref('interfaceFont', value);
        onChange();
      },
      'interface-font'
    );
    const size = select(
      t('聊天字号'),
      app.chatFontSizes.map((n) => [String(n), n + ' px']),
      String(app.chatFontSize()),
      (value) => app.setChatFont(Number(value)),
      'chat-font-size'
    );
    const repaint = () => {
      colors(app).forEach((color, i) => {
        colorInputs[i].value = color;
      });
      onChange();
    };
    const reset = app.button(doc, t('恢复默认外观'), () => {
      app.setPref('interfaceTheme', 'light');
      app.setPref('interfaceFont', 'system');
      for (const name of colorNames) app.setPref('interfaceColor-' + name, '');
      app.setChatFont(17);
      preset.value = 'light';
      font.value = 'system';
      size.value = '17';
      repaint();
    });
    reset.classList.add('zra-appearance-reset');
    panel.append(reset);
  }
  function navigationIcon(doc, id) {
    const paths = {
      interface: 'M4 3h16v12H4z M8 21h8 M12 15v6 M7 7h10 M7 11h6',
      models:
        'M7 7h10v10H7z M10 10h4v4h-4z M9 3v4 M15 3v4 M9 17v4 M15 17v4 M3 9h4 M3 15h4 M17 9h4 M17 15h4',
      online:
        'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3c-5 5-5 13 0 18 M12 3c5 5 5 13 0 18',
      processing: 'M14 3H5v18h14V8z M14 3v5h5 M8 12h8 M8 16h6',
      skills:
        'M9 3H4v6a3 3 0 1 1 0 6v5h5a3 3 0 1 1 6 0h5v-5a3 3 0 1 0 0-6V3h-5a3 3 0 1 1-6 0'
    };
    const svg = doc.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'zra-nav-icon');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    const path = doc.createElementNS(svg.namespaceURI, 'path');
    for (const [name, value] of Object.entries({
      d: paths[id] || paths.interface,
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '1.6',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round'
    }))
      path.setAttribute(name, value);
    svg.append(path);
    return svg;
  }
  function tabs(app, doc, root, labels) {
    const nav = app.el(doc, 'div', undefined, 'zra-settings-nav');
    nav.setAttribute('role', 'tablist');
    root.append(nav);
    const panels = {};
    const available = [];
    const select = (id, focus = false) => {
      for (const { tab, panel } of available) {
        const selected = tab.dataset.settingsTab === id;
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
        panel.hidden = !selected;
        if (selected && focus) tab.focus();
      }
      root.dataset.settingsTab = id;
    };
    const previous = root.dataset.settingsTab;
    for (const [id, name] of labels) {
      const panel = app.el(doc, 'section', undefined, 'zra-settings-panel');
      const tab = app.button(doc, name, () => select(id));
      tab.replaceChildren(navigationIcon(doc, id), app.el(doc, 'span', name));
      tab.id = 'zra-tab-' + id;
      tab.dataset.settingsTab = id;
      panel.id = 'zra-panel-' + id;
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', panel.id);
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      nav.append(tab);
      root.append(panel);
      panels[id] = panel;
      available.push({ tab, panel });
    }
    nav.addEventListener('keydown', (event) => {
      const idx = available.findIndex(({ tab }) => tab === event.target);
      if (idx < 0) return;
      let next;
      if (event.key === 'ArrowRight') next = (idx + 1) % available.length;
      else if (event.key === 'ArrowLeft')
        next = (idx + available.length - 1) % available.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = available.length - 1;
      else return;
      event.preventDefault();
      select(available[next].tab.dataset.settingsTab, true);
    });
    select(panels[previous] ? previous : available[0].tab.dataset.settingsTab);
    return panels;
  }
  function providerMenu(app, doc, select, presets, caption, assetRoot) {
    const wrapper = app.el(doc, 'div', undefined, 'zra-provider');
    const list = app.el(doc, 'div', undefined, 'zra-provider-options');
    list.hidden = true;
    const face = (id, label) => {
      const span = app.el(doc, 'span', undefined, 'zra-provider-label');
      if (id && id !== 'custom') {
        const icon = app.el(doc, 'img');
        icon.src = assetRoot + 'icons/providers/' + id + '.png';
        icon.alt = '';
        icon.width = icon.height = 20;
        span.append(icon);
      }
      span.append(app.el(doc, 'span', label));
      return span;
    };
    const close = (restoreFocus = false) => {
      list.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      if (restoreFocus) button.focus();
    };
    const button = app.button(doc, '', () => {
      if (!list.hidden) return close();
      list.hidden = false;
      button.setAttribute('aria-expanded', 'true');
      (choices.get(select.value) || list.firstElementChild).focus();
    });
    button.className = 'zra-provider-trigger';
    button.setAttribute('aria-expanded', 'false');
    select.hidden = true;
    const choices = new Map();
    for (const [id, preset] of Object.entries(presets)) {
      const option = app.button(doc, '', () => {
        if (select.value !== id) {
          select.value = id;
          select.dispatchEvent(
            new doc.defaultView.Event('change', { bubbles: true })
          );
        }
        close(true);
      });
      option.dataset.provider = id;
      option.append(face(id, preset.name));
      choices.set(id, option);
      list.append(option);
    }
    list.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close(true);
      } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const item =
          event.key === 'ArrowDown'
            ? event.target.nextElementSibling
            : event.target.previousElementSibling;
        (
          item ||
          (event.key === 'ArrowDown'
            ? list.firstElementChild
            : list.lastElementChild)
        ).focus();
      }
    });
    // macOS does not focus a button on click, so a press would move focus out
    // of the menu and close the list before the click arrives.
    list.addEventListener('mousedown', (event) => event.preventDefault());
    wrapper.addEventListener('focusout', (event) => {
      if (!wrapper.contains(event.relatedTarget)) close();
    });
    const paint = () => {
      const name = select.selectedOptions[0]?.textContent || '';
      button.replaceChildren(face(select.value, name));
      button.setAttribute('aria-label', caption + ' · ' + name);
      for (const [id, option] of choices)
        option.setAttribute('aria-pressed', String(id === select.value));
    };
    select.addEventListener('change', paint);
    wrapper.append(button, select, list);
    paint();
    return { wrapper, button, paint };
  }
  function toggle(app, doc, caption, showLabel = false) {
    const label = app.el(doc, 'label', undefined, 'zra-toggle');
    const input = app.el(doc, 'input');
    input.type = 'checkbox';
    input.setAttribute('role', 'switch');
    input.setAttribute('aria-label', caption);
    label.append(input, app.el(doc, 'span', undefined, 'zra-toggle-track'));
    if (showLabel) label.append(app.el(doc, 'span', caption));
    return { label, input };
  }
  function switchButton(app, doc, action, caption, fn) {
    const button = action('', fn);
    button.classList.add('zra-toggle');
    button.setAttribute('role', 'switch');
    button.setAttribute('aria-label', caption);
    button.setAttribute('aria-checked', 'false');
    button.append(app.el(doc, 'span', undefined, 'zra-toggle-track'));
    return button;
  }
  function processingHeader(app, doc, caption) {
    const head = app.el(doc, 'div', undefined, 'zra-processing-heading');
    const title = app.el(doc, 'div', undefined, 'zra-card-heading');
    const status = app.el(doc, 'span', '', 'zra-processing-status');
    status.setAttribute('role', 'status');
    title.append(app.el(doc, 'h3', caption), status);
    head.append(title);
    return {
      head,
      state(text, active = false) {
        status.textContent = text;
        status.dataset.active = String(active);
      }
    };
  }
  function secretField(app, doc, id) {
    const field = app.el(doc, 'div', undefined, 'zra-secret-field');
    const input = app.el(doc, 'input');
    input.id = id;
    input.type = 'password';
    input.autocomplete = 'off';
    const dots = app.el(doc, 'span', '••••••••••••••••', 'zra-secret-dots');
    dots.setAttribute('aria-hidden', 'true');
    const update = () => {
      dots.hidden = field.dataset.saved !== 'true' || !!input.value;
    };
    input.addEventListener('input', update);
    field.append(input, dots);
    return {
      field,
      input,
      setSaved(saved) {
        field.dataset.saved = String(!!saved);
        update();
      }
    };
  }
  return {
    apply,
    appearance,
    tabs,
    providerMenu,
    toggle,
    switchButton,
    processingHeader,
    secretField
  };
})();
