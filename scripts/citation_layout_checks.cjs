/* Verify source display independently of model output and native Zotero. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { parseHTML } = require('linkedom');
const root = path.resolve(__dirname, '..');
const strings = JSON.parse(fs.readFileSync(path.join(root, 'ui/strings.json')));
for (const locale of ['zh-CN', 'en-US']) {
  const { document } = parseHTML('<html><body></body></html>');
  const context = vm.createContext({
    ZRAI18n: {
      t: (key, ...values) =>
        (locale === 'en-US' ? strings[key] || key : key).replace(
          /\{(\d+)\}/g,
          (_, i) => values[i] ?? ''
        )
    }
  });
  vm.runInContext(
    fs.readFileSync(path.join(root, 'plugin/chat-view.js'), 'utf8'),
    context
  );
  const view = Object.create(context.ZRAChatView.prototype);
  view.app = { uiLocale: () => locale };
  view.el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const refs = [
    {
      name: 'Partial text',
      pages: [87],
      chunk_id: 'stable-source',
      excerpt: '可读正文\r\n的续行\n\n后续<原文>片段',
      excerpt_parts: [
        { text: '可读正文\r\n的续行', gap_before: false },
        { text: '后续<原文>片段', gap_before: true }
      ]
    },
    {
      name: 'English',
      excerpt: 'Readable English\nline wraps.\n\nA real paragraph.'
    },
    {
      name: 'Historical online abstract',
      excerpt_kind: 'abstract',
      excerpt: 'Original abstract from the source.\n\nA second paragraph.'
    },
    {
      name: 'Unavailable historical excerpt',
      excerpt_kind: 'unavailable',
      excerpt: ''
    },
    {
      name: 'Search result',
      excerpt_kind: 'snippet',
      excerpt: 'An actual search snippet.'
    }
  ];
  const before = JSON.stringify(refs);
  const panel = view.detailPanel({ references: refs });
  const excerpts = panel.querySelectorAll('.zra-source-excerpt');
  assert.equal(excerpts[0].textContent, '可读正文的续行[…]后续<原文>片段');
  assert.equal(excerpts[0].querySelectorAll('.zra-source-gap').length, 1);
  assert.equal(
    excerpts[0].querySelector('原文'),
    null,
    'Source text must not become HTML'
  );
  assert.equal(
    excerpts[1].textContent,
    'Readable English line wraps.\n\nA real paragraph.'
  );
  assert.equal(excerpts[1].querySelector('.zra-source-gap'), null);
  assert.equal(excerpts[2].textContent, refs[2].excerpt);
  const sources = panel.querySelectorAll('.zra-source');
  assert.match(
    sources[2].textContent,
    locale === 'en-US' ? /Abstract excerpt/ : /摘要片段/
  );
  assert.match(
    sources[3].textContent,
    locale === 'en-US' ? /No source excerpt was saved/ : /未保存原文片段/
  );
  assert.equal(sources[3].querySelector('.zra-source-excerpt'), null);
  assert.match(
    sources[4].textContent,
    locale === 'en-US' ? /Search snippet/ : /检索片段/
  );
  assert.ok(!panel.textContent.includes('沿用历史来源'));
  assert.match(
    panel.querySelector('.zra-source-notice').textContent,
    locale === 'en-US' ? /unreadable source characters/ : /未能识别的原文字符/
  );
  assert.equal(
    JSON.stringify(refs),
    before,
    'Display must not rewrite saved evidence'
  );
}
console.log(
  'PASS: inline gaps, CJK/English reflow, genuine paragraphs, bilingual notices and safe source text'
);
