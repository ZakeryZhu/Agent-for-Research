const fs = require('node:fs'),
  vm = require('node:vm'),
  assert = require('node:assert/strict');
const path = require('node:path');
const context = { Zotero: {} };
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../plugin/controller.js'), 'utf8'),
  context
);
const a = context.ZRA;
const terms = a.nativeTerms('修辞原型是什么？');
assert.equal(terms[0][0], '修辞原型');
assert.equal(terms[0][1], true);
assert.ok(terms.length <= 16);
assert.equal(
  a.nativeTerms('what is narrative pattern?')[0][0],
  'narrative pattern'
);
const eligible = [
  { library_id: 1, attachment_key: 'A', source_id: 's1' },
  { library_id: 1, attachment_key: 'B', source_id: 's2' }
];
a.path = (x) => x;
a.api = async () => eligible;
const scans = [];
context.Zotero.Items = {
  getByLibraryAndKey: (lib, key) => ({ id: key === 'A' ? 101 : 102 })
};
context.Zotero.FullText = {
  async findItemsWithContent(term, lib, scope) {
    assert.equal(lib, 1);
    assert.equal(JSON.stringify(scope), '[101,102]');
    if (term === '修辞原型') return [102];
    if (term === '修辞') return [101, 102, 999];
    if (term === 'unindexed') return null;
    return [];
  },
  async findTextInItems(ids, term) {
    scans.push({ ids, term });
    assert.ok(ids.every((id) => id === 101 || id === 102));
    if (term === '修辞原型')
      return [{ id: 102, match: '修辞原型在这一章节有明确界定。' }];
    if (term === 'unindexed')
      return [{ id: 101, match: 'unindexed native cached text' }];
    return [];
  }
};
(async () => {
  const result = await a.nativeDiscovery('修辞原型是什么？', { mode: 'all' });
  assert.equal(JSON.stringify(result.source_ids), '["s1","s2"]');
  const candidate = result.matches.find((row) => row.source_id === 's2');
  assert.equal(candidate.phrase_hit, true);
  assert.match(candidate.excerpt, /明确界定/);
  assert.equal(
    result.matches.find((row) => row.source_id === 's1').excerpt,
    ''
  );
  assert.equal(scans.length, 1); // Broad bigram hits do not trigger full-library cache reads.
  const fallback = await a.nativeDiscovery('unindexed', { mode: 'all' });
  assert.equal(fallback.matches[0].phrase_hit, true);
  assert.equal(fallback.source_ids[0], 's1');
  assert.equal(
    JSON.stringify(await a.nativeHits('修辞原型是什么？', { mode: 'all' })),
    '["s1","s2"]'
  );
  console.log(
    'native discovery: phrase hints, scope, bounded cache reads, null fallback, legacy IDs PASS'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
