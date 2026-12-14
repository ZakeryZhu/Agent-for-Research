/* exported zraT */
/* Display-only localization. Never run this over answers, quotes, document
 * titles, API payloads or persisted research records. */
var ZRAI18n = (() => {
  const strings = __ZRA_STRINGS__;
  // Only these slots contain another program message. Other slots can be
  // document titles, queries or URLs and must remain verbatim.
  const messageSlots = {
    '{0}（已自动尝试 {1} 次）': [0],
    'TinyFish {0}：{1}（HTTP {2}）': [0, 1],
    'TinyFish {0}网络连接或响应超时': [0],
    'TinyFish {0}连接超时（尚未收到服务响应）': [0],
    'TinyFish {0}网络连接失败（包括 TLS 或连接中断）': [0],
    'TinyFish {0}响应超时': [0],
    'TinyFish {0}网络请求超时': [0],
    'TinyFish {0}响应过大': [0],
    'TinyFish {0}结果格式有误': [0],
    'TinyFish {0}返回了无效 JSON': [0],
    '原文暂不可用，仍可查看检索结果：{0}': [0],
    '{0}网页暂不可用：{1}': [0, 1],
    '尚未连接{0}可用的浏览器。请在扩展中一次性授权连接{1}。': [0, 1]
  };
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
        key,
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
  // The server joins a known label and action around a provider diagnostic.
  // Only translate the app's own text, even if the diagnostic looks like a key.
  function rateLimitProgress(text) {
    const parts =
      /^(模型[^（]+)（HTTP 429）(?:；(服务商未提供更具体的原因)|：(.+?))(?:。([^。]+。))?$/.exec(
        text
      );
    if (!parts || !Object.hasOwn(strings, parts[1])) return text;
    const [, label, fallback, detail, step] = parts;
    const reason = detail || t(fallback);
    const status = `${t(label)} (HTTP 429). ${reason}`;
    // Completed tasks have a diagnostic but no retry or stop action.
    if (!step) return status;
    const action = t(step);
    if (action === step) return `${status}。${step}`;
    const end = /[.!?。！？]$/.test(reason) ? '' : '.';
    return `${status}${end} ${action}`;
  }
  function t(key, ...values) {
    if (typeof key !== 'string') return key;
    if (locale === 'zh-CN') return format(key, values);
    values = values.map((v, n) => (messageSlots[key]?.includes(n) ? t(v) : v));
    if (Object.prototype.hasOwnProperty.call(strings, key))
      return format(strings[key], values);
    if (
      !values.length &&
      key.startsWith('模型') &&
      key.includes('（HTTP 429）')
    )
      return rateLimitProgress(key);
    // Legacy status/progress responses contain rendered sentences, not keys.
    // Match the entire known sentence; never replace words inside arbitrary text.
    if (!values.length)
      for (const p of patterns) {
        const match = p.re.exec(key);
        if (match) {
          const args = [];
          p.slots.forEach((n, i) => {
            args[n] = messageSlots[p.key]?.includes(n)
              ? t(match[i + 1])
              : match[i + 1];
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
    conversationTitle(title) {
      // The store uses this exact value until the first question names the chat.
      // Never pass custom titles or text taken from questions through t().
      return !title || title === '新聊天' ? t('新聊天') : title;
    },
    isLabel(key, value) {
      return (
        key === value || (Object.hasOwn(strings, key) && strings[key] === value)
      );
    },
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
