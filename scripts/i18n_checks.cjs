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
for (const locale of ['en-US', 'zh-CN']) {
  i.init(locale);
  for (const title of [undefined, null, '', '新聊天'])
    assert.equal(
      i.conversationTitle(title),
      locale === 'en-US' ? 'New chat' : '新聊天'
    );
  for (const title of [
    '新聊天记录',
    '讨论新聊天',
    '界面语言',
    'New chat',
    '取消',
    'PDF 第 2 页'
  ])
    assert.equal(i.conversationTitle(title), title);
}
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
assert.equal(
  i.t('TinyFish 检索网络连接或响应超时（已自动尝试 3 次）'),
  'TinyFish search: connection or response timed out (automatically attempted 3 times)'
);
for (const operation of ['检索', '读取', 'Search', 'Fetch']) {
  for (const reason of [
    '网络连接或响应超时',
    '连接超时（尚未收到服务响应）',
    '网络连接失败（包括 TLS 或连接中断）',
    '响应过大',
    '结果格式有误',
    '返回了无效 JSON'
  ]) {
    const raw = `TinyFish ${operation}${reason}（已自动尝试 3 次）`;
    assert.doesNotMatch(i.t(raw), /[\u3400-\u9fff]/);
    assert.doesNotMatch(
      i.t('原文暂不可用，仍可查看检索结果：' + raw),
      /[\u3400-\u9fff]/
    );
  }
  for (const reason of [
    'API Key 未通过验证',
    '额度不足',
    '访问受限',
    '请求过于频繁',
    '服务请求失败'
  ])
    assert.doesNotMatch(
      i.t(`TinyFish ${operation}：${reason}（HTTP 503）（已自动尝试 3 次）`),
      /[\u3400-\u9fff]/
    );
}
assert.equal(i.t('PDF 第 {0} 页', '新聊天'), 'PDF page 新聊天');
assert.equal(
  i.t('论文标题：TinyFish 检索网络连接或响应超时'),
  '论文标题：TinyFish 检索网络连接或响应超时'
);
i.init('zh-CN', 'en-US');
assert.equal(
  i.t('TinyFish 检索网络连接或响应超时（已自动尝试 3 次）'),
  'TinyFish 检索网络连接或响应超时（已自动尝试 3 次）'
);
vm.runInContext(
  fs.readFileSync(path.join(root, 'plugin/controller.js'), 'utf8'),
  c
);
const { providerLabel } = c.ZRA.modelProviders;
const bigModel = {
  provider: 'openai_compatible',
  base_url: 'https://open.bigmodel.cn/api/paas/v4/'
};
for (const locale of ['en-US', 'zh-CN']) {
  i.init(locale);
  const expected = locale === 'en-US' ? 'BigModel (GLM)' : '智谱（GLM）';
  for (const name of [
    '智谱',
    'Zhipu',
    '智谱（GLM）',
    'Zhipu (GLM)',
    'BigModel (GLM)',
    '自定义服务',
    'Custom service',
    ''
  ])
    assert.equal(providerLabel({ ...bigModel, name }), expected);
  for (const name of ['智谱（GLM）· 自用', 'Zhipu Lab', '新聊天', '研究组'])
    assert.equal(providerLabel({ ...bigModel, name }), name);
  assert.equal(
    providerLabel({
      ...bigModel,
      name: '智谱（GLM）',
      base_url: 'https://api.z.ai/api/paas/v4'
    }),
    '智谱（GLM）'
  );
}
console.log(
  'PASS: ' +
    Object.keys(dictionary).length +
    ' translations, locale fallback, placeholders, dynamic progress and immutable source content'
);
