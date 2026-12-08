const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const root = path.join(__dirname, '..'),
  dictionary = JSON.parse(
    fs.readFileSync(path.join(root, 'ui/strings.json'), 'utf8')
  );
const c = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(root, 'plugin/i18n.js'), 'utf8'), c);
const i = c.ZRAI18n;
assert.equal(i.init('auto', 'zh-TW'), 'zh-CN');
assert.equal(i.t('新聊天'), '新聊天');
assert.equal(i.init('auto', 'de-DE'), 'en-US');
assert.equal(i.t('界面语言'), 'Interface language');
assert.equal(i.init('zh-CN', 'en-US'), 'zh-CN');
assert.equal(i.init('en-US', 'zh-CN'), 'en-US');
for (const [k, v] of Object.entries(dictionary)) {
  const slots = (s) => [...s.matchAll(/\{(\d+)\}/g)].map((m) => m[1]).sort();
  assert.deepEqual(slots(k), slots(v), 'Placeholder mismatch: ' + k);
  assert.equal(i.t(k), v);
}
assert.equal(i.t('找到 12 条在线论文候选'), 'Found 12 candidate papers online');
assert.equal(
  i.t('候选 {0} 篇，已核查 {1} 篇，待核查 {2} 篇', 5, 3, 2),
  'Candidates: 5; verified: 3; pending: 2'
);
assert.equal(i.t('PDF 第 {0} 页', '$&'), 'PDF page $&');
const answer = '作者指出：正在生成回答…（张三，2024）。';
assert.equal(i.t(answer), answer);
const event = {
  phase: '流式',
  action: '模型首次公开文本',
  details: { text: answer, source: '文献名', url: 'https://example.org' }
};
const input = JSON.stringify([event]),
  out = JSON.parse(i.diagnostic(input));
assert.deepEqual(out[0].details, event.details);
assert.equal(out[0].phase, 'Streaming');
assert.equal(JSON.stringify([event]), input);
assert.equal(i.diagnostic('raw diagnostic payload'), 'raw diagnostic payload');
console.log(
  'PASS: ' +
    Object.keys(dictionary).length +
    ' translations, locale fallback, placeholders, dynamic progress and immutable source content'
);
