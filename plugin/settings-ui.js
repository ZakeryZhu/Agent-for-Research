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
  // The first palette is the original glass background. Keep this separate
  // from the interface theme so changing a backdrop never clears custom colors.
  const backgrounds = [
    ['mist', '雾蓝', '#94cffc', '#c2b3fc', '#8adfef'],
    ['mint', '薄荷', '#70ddc1', '#86dced', '#b7e48d'],
    ['lilac', '丁香', '#b898f8', '#ef9fce', '#a394fc'],
    ['peach', '蜜桃', '#ffab86', '#fa9fac', '#ffcc96'],
    ['amber', '琥珀', '#ffd270', '#ffc16a', '#f6ab88'],
    ['white', '纯白', '#ffffff', '#ffffff', '#ffffff'],
    ['bay', '海湾', '#39aeea', '#53d9de', '#447cf5'],
    ['lime', '青柠', '#c0e94e', '#81d980', '#f5da66'],
    ['rose', '樱花', '#ff89bc', '#ffb6cd', '#e88bd2'],
    ['dusk', '暮霞', '#8370ed', '#ff9887', '#cf7bd2'],
    ['slate', '月岩', '#889aba', '#acb4ca', '#90abb6'],
    ['oat', '燕麦', '#dab38b', '#d3c1a5', '#acbfa0']
  ];
  const defaultBackground = backgrounds.find(([id]) => id === 'white');
  function chatBackground(app) {
    const selected = app.getPref('chatBackground', defaultBackground[0]);
    return backgrounds.find(([id]) => id === selected) || defaultBackground;
  }
  function paintBackground(node, [id, , top, side, bottom]) {
    node.dataset.chatBackground = id;
    node.style.setProperty('--chat-top', top);
    node.style.setProperty('--chat-side', side);
    node.style.setProperty('--chat-bottom', bottom);
  }
  function apply(app, node) {
    const chat = node.classList.contains('zra');
    const background = chatBackground(app);
    if (chat) paintBackground(node, background);
    // White stays readable even when the surrounding application is dark.
    const [paper, ink, accent] =
      chat && background[0] === 'white' ? palettes.light : colors(app);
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
    const rows = app.el(doc, 'div', undefined, 'zra-appearance-list');
    const row = (name, control) => {
      const label = app.el(doc, 'div', undefined, 'zra-appearance-row');
      control.setAttribute('aria-label', name);
      label.append(app.el(doc, 'strong', name), control);
      rows.append(label);
    };
    const select = (name, choices, selected, change, field) => {
      const input = app.el(doc, 'select');
      input.dataset.field = field;
      for (const [value, label] of choices)
        input.append(Object.assign(app.el(doc, 'option', label), { value }));
      input.value = selected;
      input.addEventListener('change', () => change(input.value));
      row(name, input);
    };
    row(t('界面语言'), language);
    const preset = app.el(
      doc,
      'div',
      undefined,
      'zra-segments zra-theme-options'
    );
    preset.setAttribute('role', 'radiogroup');
    for (const [value, text] of [
      ['light', t('浅色')],
      ['dark', t('深色')],
      ['paper', t('纸张')]
    ]) {
      const option = app.el(doc, 'input');
      option.type = 'radio';
      option.name = 'zra-theme';
      option.value = value;
      option.dataset.field = 'interface-theme';
      option.checked = theme(app) === value;
      option.addEventListener('change', () => {
        if (!option.checked) return;
        app.setPref('interfaceTheme', value);
        for (const name of colorNames)
          app.setPref('interfaceColor-' + name, '');
        repaint();
      });
      const choice = app.el(doc, 'label');
      choice.append(option, app.el(doc, 'span', text));
      preset.append(choice);
    }
    row(t('外观主题'), preset);
    const choices = app.el(doc, 'div', undefined, 'zra-chat-backgrounds');
    choices.setAttribute('role', 'radiogroup');
    const current = chatBackground(app)[0];
    for (const background of backgrounds) {
      const [value, name] = background;
      const choice = app.el(doc, 'label');
      const option = app.el(doc, 'input');
      option.type = 'radio';
      option.name = 'zra-chat-background';
      option.dataset.field = 'chat-background';
      option.value = value;
      option.checked = current === value;
      option.addEventListener('change', () => {
        if (!option.checked) return;
        app.setPref('chatBackground', value);
        onChange();
      });
      const sample = app.el(doc, 'span', undefined, 'zra-background-swatch');
      sample.setAttribute('aria-hidden', 'true');
      paintBackground(sample, background);
      choice.append(option, sample, app.el(doc, 'span', t(name)));
      choices.append(choice);
    }
    row(t('聊天背景'), choices);
    const swatches = app.el(doc, 'div', undefined, 'zra-swatches');
    swatches.setAttribute('role', 'group');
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
      const label = app.el(doc, 'label');
      label.append(
        input,
        app.el(doc, 'span', t(['背景', '前景', '强调色'][i]))
      );
      swatches.append(label);
      return input;
    });
    row(t('配色微调'), swatches);
    const preferredFont = app.getPref('interfaceFont', 'system');
    select(
      t('界面字体'),
      [
        ['system', t('系统字体（默认）')],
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
    select(
      t('聊天正文字号'),
      app.chatFontSizes.map((n) => [
        String(n),
        n === 17 ? t('17 px（推荐）') : n + ' px'
      ]),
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
    panel.append(rows);
  }
  // Keep the help text in the same document as its control, including in
  // detached Zotero preferences windows. Register outside listeners only while open.
  let tipNumber = 0;
  const activeTips = new WeakMap();
  function help(app, doc, caption, ...paragraphs) {
    const wrap = app.el(doc, 'span', undefined, 'zra-help');
    const button = app.el(doc, 'button', '?', 'zra-help-trigger');
    button.type = 'button';
    button.setAttribute('aria-label', caption + ' ?');
    const tip = app.el(doc, 'span', undefined, 'zra-help-pop');
    tip.setAttribute('role', 'tooltip');
    tip.id = 'zra-help-' + ++tipNumber;
    tip.hidden = true;
    button.setAttribute('aria-describedby', tip.id);
    button.setAttribute('aria-controls', tip.id);
    button.setAttribute('aria-expanded', 'false');
    const list = app.el(doc, 'ol', undefined, 'zra-help-list');
    for (const part of paragraphs) {
      const item = app.el(doc, 'li');
      item.append(typeof part === 'string' ? app.el(doc, 'p', part) : part);
      list.append(item);
    }
    tip.append(list);
    wrap.append(button, tip);
    let pinned = false;
    const win = doc.defaultView;
    function close() {
      if (tip.hidden) return;
      tip.hidden = true;
      pinned = false;
      button.setAttribute('aria-expanded', 'false');
      activeTips.delete(doc);
      doc.removeEventListener('pointerdown', outside, true);
      doc.removeEventListener('keydown', dismiss, true);
      win.removeEventListener('resize', close);
      win.removeEventListener('blur', close);
    }
    function outside(event) {
      if (!wrap.contains(event.target)) close();
    }
    function dismiss(event) {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      close();
    }
    function show() {
      if (!tip.hidden) return;
      activeTips.get(doc)?.();
      activeTips.set(doc, close);
      tip.hidden = false;
      button.setAttribute('aria-expanded', 'true');
      const panel = wrap.closest('.zra-settings') || doc.documentElement;
      const bounds = panel.getBoundingClientRect();
      const anchor = wrap.getBoundingClientRect();
      const left = Math.max(8, bounds.left + 18);
      const right = Math.min(win.innerWidth - 12, bounds.right - 18);
      tip.style.width = Math.min(360, right - left) + 'px';
      tip.style.left =
        Math.max(
          left - anchor.left,
          Math.min(-12, right - anchor.left - tip.offsetWidth)
        ) + 'px';
      const below = win.innerHeight - anchor.bottom - 22;
      const above = anchor.top - 22;
      const up = tip.scrollHeight > below && above > below;
      tip.dataset.above = String(up);
      tip.style.maxHeight = Math.max(72, up ? above : below) + 'px';
      tip.scrollTop = 0;
      doc.addEventListener('pointerdown', outside, true);
      doc.addEventListener('keydown', dismiss, true);
      win.addEventListener('resize', close);
      win.addEventListener('blur', close);
    }
    wrap.addEventListener('mouseenter', () => {
      // Moving across another question mark must not dismiss a pinned explanation.
      if (!activeTips.has(doc)) show();
    });
    wrap.addEventListener('mouseleave', () => {
      if (!pinned && !button.matches(':focus-visible')) close();
    });
    button.addEventListener('focus', () => {
      if (button.matches(':focus-visible')) show();
    });
    wrap.addEventListener('focusout', (e) => {
      if (!wrap.contains(e.relatedTarget)) close();
    });
    button.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (pinned) close();
      else {
        show();
        pinned = true;
      }
    });
    return wrap;
  }
  function serviceDisclosure(app, doc, panel, heading, enable, tip) {
    const head = app.el(doc, 'div', undefined, 'zra-online-head');
    const toggle = app.el(doc, 'button', undefined, 'zra-disclose');
    toggle.type = 'button';
    const body = app.el(doc, 'div', undefined, 'zra-online-body');
    body.id = heading.id + '-options';
    toggle.setAttribute('aria-labelledby', heading.id);
    toggle.setAttribute('aria-controls', body.id);
    const fold = (hide) => {
      body.hidden = hide;
      toggle.setAttribute('aria-expanded', String(!hide));
    };
    fold(true);
    head.addEventListener('click', (event) => {
      if (event.target.closest('.zra-help, .zra-toggle, [role=alert]')) return;
      fold(!body.hidden);
    });
    head.append(heading, tip, enable, toggle);
    panel.append(head, body);
    return body;
  }
  const tabIcons = {
    interface:
      'M6 4h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3ZM9 4v16',
    models: 'm12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
    online:
      'M12 2.7a9.3 9.3 0 1 1 0 18.6 9.3 9.3 0 1 1 0-18.6ZM12 2.7a4 9.3 0 1 1 0 18.6 4 9.3 0 1 1 0-18.6ZM3 12h18',
    processing:
      'M7 2H4a2 2 0 0 0-2 2v3m15-5h3a2 2 0 0 1 2 2v3M2 17v3a2 2 0 0 0 2 2h3m15-5v3a2 2 0 0 1-2 2h-3M8 5h8q1.5 0 1.5 1.5v11Q17.5 19 16 19H8q-1.5 0-1.5-1.5v-11Q6.5 5 8 5ZM10 10h4m-4 4h3',
    skills:
      'M3 7a2 2 0 0 1 2-2h4V4a2.5 2.5 0 0 1 5 0v1h3a2 2 0 0 1 2 2v3h1a2.5 2.5 0 0 1 0 5h-1v4a2 2 0 0 1-2 2h-4v-1a2.5 2.5 0 0 0-5 0v1H5a2 2 0 0 1-2-2v-4h1a2.5 2.5 0 0 0 0-5H3z'
  };
  function tabIcon(doc, id) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = doc.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.75');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    const path = doc.createElementNS(ns, 'path');
    path.setAttribute('d', tabIcons[id]);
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
      activeTips.get(doc)?.();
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
      tab.replaceChildren(tabIcon(doc, id), app.el(doc, 'span', name));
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
  function processingHeader(app, doc, caption, ...hints) {
    const head = app.el(doc, 'div', undefined, 'zra-processing-heading');
    const title = app.el(doc, 'div', undefined, 'zra-card-heading');
    title.append(app.el(doc, 'h3', caption), help(app, doc, caption, ...hints));
    head.append(title);
    return head;
  }
  // Gecko exposes its native password eye only to agent sheets. Scope the
  // rule to the settings document and to this plugin's password inputs.
  const styledDocuments = new WeakSet();
  function hidePasswordEye(doc) {
    if (styledDocuments.has(doc)) return;
    const utils = doc.defaultView?.windowUtils;
    if (!utils?.loadSheetUsingURIString) return;
    const rule =
      '.zra-settings input[type="password"]::-moz-reveal {display:none !important;visibility:hidden !important;width:0 !important;pointer-events:none !important;}';
    try {
      utils.loadSheetUsingURIString(
        'data:text/css;charset=utf-8,' + encodeURIComponent(rule),
        utils.AGENT_SHEET
      );
      styledDocuments.add(doc);
    } catch (error) {
      // Older Gecko builds can lack this sheet API. Keep the native mask.
      Zotero.debug('ZRA: ' + error.message);
    }
  }
  // Saved keys never cross the service boundary. The password control holds
  // one inert character per saved character, so selection and deletion work.
  function secretField(app, doc, id, t, settings = app.settings) {
    hidePasswordEye(doc);
    const field = app.el(doc, 'div', undefined, 'zra-secret-field');
    const input = app.el(doc, 'input');
    if (id) input.id = id;
    input.type = 'password';
    input.autocomplete = 'off';
    input.placeholder = '';
    const session = toggle(app, doc, t('仅本次使用'), true);
    const temporary =
      settings?.credential_store_available === false ||
      !!settings?.credential_store_error;
    session.label.hidden = true;
    let stored = false,
      mask = '',
      edited = false,
      usable = true;
    const display = () => {
      if (edited) return;
      const value = usable ? mask : '';
      input.type = 'password';
      if (input.value !== value) input.value = value;
    };
    const read = () => input.value.replace(/•/g, '').trim();
    input.addEventListener('input', () => {
      // Pasting over, typing into, or deleting part of an opaque mask
      // replaces the whole credential. Never send a partial mask.
      if (input.value.includes('•'))
        input.value = input.value.replace(/•/g, '');
      edited = true;
      if (!input.value) input.type = 'password';
    });
    field.append(input);
    return {
      field,
      input,
      session,
      read,
      clearing: () => stored && edited && !input.value,
      setUsable(value) {
        usable = value;
        display();
      },
      saved(config) {
        stored = !!config?.has_key;
        const length = config?.key_length;
        mask =
          stored && Number.isSafeInteger(length) && length > 0
            ? '•'.repeat(length)
            : '';
        edited = false;
        usable = true;
        session.input.checked = config?.key_storage === 'session';
        session.label.hidden = !temporary && !session.input.checked;
        display();
      },
      onError(error) {
        if (/凭据|钥匙串|keychain|credential/i.test(error.message))
          session.label.hidden = false;
      }
    };
  }
  function serviceHeading(app, doc, assetRoot, name, id) {
    const heading = app.el(doc, 'h3', undefined, 'zra-service-heading');
    const icon = app.el(doc, 'img');
    icon.src = assetRoot + 'icons/' + id + '.png';
    icon.alt = '';
    icon.setAttribute('aria-hidden', 'true');
    icon.width = icon.height = 28;
    heading.append(icon, app.el(doc, 'span', name));
    return heading;
  }
  function openAlexPanel(app, doc, action, t, assetRoot) {
    const field = (kind, text, style) => app.el(doc, kind, text, style);
    const panel = field('fieldset', undefined, 'zra-online-subsection');
    const heading = serviceHeading(app, doc, assetRoot, 'OpenAlex', 'openalex');
    heading.id = 'zra-openalex-title';
    panel.setAttribute('aria-labelledby', heading.id);
    const secret = secretField(app, doc, 'zra-openalex-key', t);
    const label = field('label', 'OpenAlex API Key');
    label.htmlFor = secret.input.id;
    const { session } = secret;
    const status = field('p', undefined, 'zra-note');
    status.setAttribute('role', 'status');
    const footer = field('div', undefined, 'zra-key-actions');
    async function update(body) {
      if (enabled.disabled) return;
      const inputs = [enabled, save, secret.input, session.input];
      inputs.forEach((x) => {
        x.disabled = true;
      });
      status.textContent = '';
      try {
        app.settings.openalex = await app.api(
          app.path('/settings/openalex'),
          'PUT',
          body
        );
        if (body.api_key || body.clear) secret.saved(app.settings.openalex);
        paint();
        app.render();
      } catch (error) {
        secret.onError(error);
        throw error;
      } finally {
        inputs.forEach((x) => {
          x.disabled = false;
        });
      }
    }
    const enabled = switchButton(app, doc, action, t('启用 OpenAlex'), () =>
      update({ enabled: !app.settings.openalex.enabled })
    );
    enabled.dataset.action = 'toggle-openalex';
    const save = action(t('保存'), async () => {
      if (secret.clearing()) return update({ clear: true });
      const value = secret.read();
      if (!value) {
        secret.input.focus();
        return;
      }
      await update({ api_key: value, session_only: session.input.checked });
    });
    save.dataset.action = 'save-openalex';
    save.classList.add('zra-primary');
    function paint() {
      const config = app.settings.openalex;
      enabled.setAttribute('aria-checked', String(config.enabled));
    }
    const instructions = help(
      app,
      doc,
      'OpenAlex',
      t('为Agent提供查证和分析文献引文网络的能力'),
      t('可查询一篇文献引用了谁、又被谁引用。仅查引文关系时无需打开浏览器。')
    );
    const body = serviceDisclosure(
      app,
      doc,
      panel,
      heading,
      enabled,
      instructions
    );
    secret.saved(app.settings.openalex);
    footer.append(session.label, save);
    body.append(label, secret.field, footer);
    panel.append(status);
    paint();
    return panel;
  }
  return {
    help,
    serviceDisclosure,
    serviceHeading,
    openAlexPanel,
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
