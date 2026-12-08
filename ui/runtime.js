/* exported zraT */
/* Display-only localization. Never run this over answers, quotes, document
 * titles, API payloads or persisted research records. */
var ZRAI18n = (() => {
  const strings = __ZRA_STRINGS__;
  let locale = 'zh-CN';
  const format = (text, values) =>
    text.replace(/\{(\d+)\}/g, (all, n) =>
      values[n] == null ? all : String(values[n])
    );
  const patterns = Object.entries(strings)
    .filter(([key]) => /\{\d+\}/.test(key))
    .map(([key, value]) => {
      const slots = [...key.matchAll(/\{(\d+)\}/g)].map((m) => Number(m[1]));
      const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const parts = key.split(/\{\d+\}/).map(escape);
      return {
        re: new RegExp('^' + parts.join('([\\s\\S]*?)') + '$'),
        slots,
        value
      };
    });
  function resolve(preference, hostLocale) {
    const candidate = ['zh-CN', 'en-US'].includes(preference)
      ? preference
      : hostLocale;
    return String(candidate || 'en-US')
      .toLowerCase()
      .startsWith('zh')
      ? 'zh-CN'
      : 'en-US';
  }
  function init(preference = 'auto', hostLocale = 'en-US') {
    locale = resolve(preference, hostLocale);
    return locale;
  }
  function t(key, ...values) {
    if (typeof key !== 'string') return key;
    if (locale === 'zh-CN') return format(key, values);
    if (Object.prototype.hasOwnProperty.call(strings, key))
      return format(strings[key], values);
    // Legacy status/progress responses contain rendered sentences, not keys.
    // Match the entire known sentence; never replace words inside arbitrary text.
    if (!values.length)
      for (const p of patterns) {
        const match = p.re.exec(key);
        if (match) {
          const args = [];
          p.slots.forEach((n, i) => {
            args[n] = match[i + 1];
          });
          return format(p.value, args);
        }
      }
    return format(key, values);
  }
  function staticDOM(root) {
    // Call once on a static UI template, before any user or model content enters.
    const visit = (node) => {
      if (node.nodeType === 3) {
        node.nodeValue = node.nodeValue.replace(
          /^(\s*)(.*?)(\s*)$/s,
          (_, a, b, c) => a + t(b) + c
        );
        return;
      }
      if (node.nodeType !== 1 || ['SCRIPT', 'STYLE'].includes(node.tagName))
        return;
      for (const attr of ['title', 'placeholder', 'aria-label'])
        if (node.hasAttribute(attr))
          node.setAttribute(attr, t(node.getAttribute(attr)));
      for (const child of node.childNodes) visit(child);
    };
    visit(root);
  }
  function diagnostic(raw) {
    try {
      const events = JSON.parse(raw);
      if (!Array.isArray(events)) return raw;
      // Keep tool arguments, document text and identifiers byte-for-byte intact.
      return JSON.stringify(
        events.map((e) => ({ ...e, phase: t(e.phase), action: t(e.action) })),
        null,
        2
      );
    } catch {
      return raw;
    }
  }
  return {
    t,
    init,
    resolve,
    staticDOM,
    diagnostic,
    get locale() {
      return locale;
    }
  };
})();
var zraT = (...args) => ZRAI18n.t(...args);
globalThis.ZRAI18n = ZRAI18n;
