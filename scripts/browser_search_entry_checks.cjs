// Runs the production adapter against DOM fixtures on macOS and Windows.
const { parseHTML } = require(require('path').resolve(process.argv[2]));
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const adapter = fs.readFileSync(
  path.join(__dirname, '../browser-extension/adapter.js'),
  'utf8'
);

function fixture(html, url = 'https://publisher.example/search?q=old') {
  const { window } = parseHTML('<html><body>' + html + '</body></html>');
  const { document, HTMLElement, HTMLInputElement, Event } = window;
  HTMLElement.prototype.getClientRects = function () {
    return this.hasAttribute('hidden') ? [] : [{}];
  };
  HTMLElement.prototype.getBoundingClientRect = () => ({
    width: 100,
    height: 20,
    top: 10,
    bottom: 30,
    left: 10,
    right: 110
  });
  const context = {
    document,
    HTMLInputElement,
    Event,
    URL,
    location: new URL(url),
    innerWidth: 1200,
    innerHeight: 800,
    setTimeout,
    clearTimeout,
    getComputedStyle: (e) => ({
      visibility: 'visible',
      display: e.hasAttribute('hidden') ? 'none' : 'block',
      opacity: '1'
    })
  };
  vm.createContext(context);
  vm.runInContext(adapter, context);
  return {
    document,
    run: (action, payload = {}) => context.researchPage(action, payload)
  };
}

const result =
  '<article><h3><a href="https://publisher.example/article/one">Translation and social practice</a></h3></article>';

(async () => {
  // The button's handler represents the browser's native form submission.
  const native = fixture(
    '<form action="/lookup"><label>Search articles<input name="q"></label><input type="submit" value="Search"></form>' +
      result
  );
  let submits = 0;
  native.document.querySelector('[type="submit"]').click = () => submits++;
  assert.equal((await native.run('search_entry')).ready, true);
  await native.run('search', { query: 'translation' });
  assert.equal(submits, 1);
  assert.equal(
    native.document.querySelector('[name="q"]').value,
    'translation'
  );
  assert.equal(
    (await native.run('snapshot', { query: 'translation' })).query_matches,
    false
  );

  // JS intercepts the form. Typing and a completed click cannot validate old results.
  const dynamic = fixture(
    '<form role="search"><input type="search"><button type="button">Search</button></form><h2>Results for old</h2>' +
      result,
    'https://publisher.example/'
  );
  const events = [];
  dynamic.document
    .querySelector('input')
    .addEventListener('input', () => events.push('input'));
  dynamic.document
    .querySelector('input')
    .addEventListener('change', () => events.push('change'));
  dynamic.document.querySelector('button').click = () => events.push('click');
  await dynamic.run('search', { query: 'translation' });
  assert.deepEqual(events, ['input', 'change', 'click']);
  assert.equal(
    (await dynamic.run('snapshot', { query: 'translation' })).query_matches,
    false
  );
  dynamic.document.querySelector('h2').textContent = 'Results for translation';
  const completed = await dynamic.run('snapshot', { query: 'translation' });
  assert.equal(completed.query_matches, true);
  assert.equal(completed.candidates.length, 1);
  assert.equal(
    (await dynamic.run('search', { query: 'translation' })).reuse_results,
    true
  );

  const group = fixture(
    '<main><div><label>Search papers<input placeholder="Search papers"></label><button type="button">Search</button></div></main>'
  );
  let grouped = 0;
  group.document.querySelector('button').click = () => grouped++;
  assert.equal((await group.run('search_entry')).ready, true);
  await group.run('search', { query: '社会 翻译' });
  assert.equal(grouped, 1);
  assert.equal(group.document.querySelector('input').value, '社会 翻译');

  // Real HUST structure has no form and declares the nonstandard type="txt".
  const homepage = fixture(
    '<div class="js-search-input"><input type="txt" placeholder="搜索全文资源"><button>全部检索</button></div><div><input type="txt"><button>发送弹幕</button></div>',
    'https://lib.hust.edu.cn/index.html#/resource'
  );
  let librarySubmits = 0;
  homepage.document.querySelector('.js-search-input button').click = () =>
    librarySubmits++;
  assert.equal((await homepage.run('search_entry')).ready, true);
  await homepage.run('search', { query: 'translation and society' });
  assert.equal(librarySubmits, 1);
  const library = fixture(
    '<div id="sub-panel"><input id="txtKey"><button id="searchBtn">搜 索</button></div>' +
      '<div class="search-term"><b>"任意字段=translation and society"</b></div><span id="search-count">共 1 条 记 录，以下是1-1</span>' +
      '<div class="search-result-list"><dl><dt><a class="title" href="https://lib.hust.edu.cn/asset/detail/0/203425712674">Technology, translation and society</a></dt>' +
      '<dd class="from"><a>Target</a> 2017年第29卷第2期</dd><dd>作者：<span><a>Olohan, Maeve</a></span><span><a>University</a></span></dd>' +
      '<dd class="cutRemark">A research result.</dd><dd hidden>Hidden material</dd></dl></div>',
    'https://lib.hust.edu.cn/asset/search?key=opaque'
  );
  const found = await library.run('snapshot', {
    query: 'translation and society'
  });
  assert.equal(found.kind, 'results');
  assert.equal(found.query_matches, true);
  assert.equal(found.candidates[0].year, '2017');
  assert.equal(found.candidates[0].venue, 'Target');
  assert.equal(found.candidates[0].authors.join(), 'Olohan, Maeve');
  library.document.querySelector('.search-result-list').remove();
  library.document.querySelector('#search-count').textContent =
    '共 0 条 记 录，以下是1-0';
  assert.equal((await library.run('snapshot')).no_results, true);
  library.document.querySelector('.search-term').remove();
  assert.equal((await library.run('snapshot')).no_results, false);

  const libraryRecord = fixture(
    '<div class="article-summary"><h1>Translation and society</h1><em>Traducción y sociedad</em></div>' +
      '<div class="article-detail"><p class="author"><strong>作者：</strong><a>Marina Gil Aranda</a></p>' +
      '<p class="organ"><a>University affiliation</a></p><p><a href="https://lib.hust.edu.cn/asset/journal/0/12">《Cedille》</a></p>' +
      '<p class="from">2026年第29期</p><p class="abstrack">摘要：This is only the abstract.</p></div>' +
      '<a href="https://lib.hust.edu.cn/down?id=123&key=rotating-signature" target="_blank">Scopus期刊</a>',
    'https://lib.hust.edu.cn/asset/detail/0/123'
  );
  const record = await libraryRecord.run('snapshot');
  assert.equal(record.kind, 'article');
  assert.equal(record.candidates[0].abstract, 'This is only the abstract.');
  assert.equal(record.candidates[0].authors.join(), 'Marina Gil Aranda');
  assert.equal(
    record.candidates[0].alternate_titles.join(),
    'Traducción y sociedad'
  );
  assert.equal(record.candidates[0].venue, 'Cedille');
  assert.ok(
    !record.candidates[0].sections,
    'library abstract must never become full text'
  );
  const resolver = record.links.find((l) => l.text.startsWith('电子馆藏：'));
  assert.equal(resolver.url, 'https://lib.hust.edu.cn/down?id=123');
  assert.ok(!JSON.stringify(record).includes('rotating-signature'));
  let resolved = 0;
  const resolverAnchor = libraryRecord.document.querySelector('a[target]');
  resolverAnchor.setAttribute(
    'href',
    'https://lib.hust.edu.cn/down?id=123&key=new-signature'
  );
  resolverAnchor.click = () => {
    assert.equal(resolverAnchor.getAttribute('target'), '_self');
    resolved++;
  };
  await libraryRecord.run('follow_link', { url: resolver.url });
  assert.equal(
    resolved,
    1,
    'click the current signed link using its stable public identity'
  );

  const indexRecord = fixture(
    '<main><article><h2 data-testid="publication-titles">Translation and society</h2>' +
      '<h2 data-testid="publication-titles">[Traducción y sociedad]</h2><span data-testid="publication-year">2026</span>' +
      '<span data-testid="publication-doi">DOI: 10.25145/j.cedille.2026.29.12</span></article></main>',
    'https://www.scopus.com/pages/publications/123'
  );
  const index = await indexRecord.run('snapshot');
  assert.equal(index.kind, 'article');
  assert.equal(index.candidates[0].doi, '10.25145/j.cedille.2026.29.12');
  assert.ok(
    !index.candidates[0].sections,
    'Scopus Preview is bibliographic metadata'
  );
  const doi = index.links.find((l) => l.text === 'DOI').url;
  assert.equal(
    (await indexRecord.run('follow_link', { url: doi })).navigate,
    doi
  );
  assert.ok(
    (
      await indexRecord.run('follow_link', {
        url: 'https://doi.org/10.9999/guessed'
      })
    ).error
  );

  for (const html of [
    '<form><input type="email"><input name="q"><button>Search</button></form>',
    '<div><input placeholder="Search papers"><input type="email"><button>Search</button></div>',
    '<div><input placeholder="Search papers"><button>Search</button><button>Search archive</button></div>',
    '<div><input placeholder="Search papers"><textarea></textarea><button>Search</button></div>'
  ]) {
    assert.ok(
      (await fixture(html).run('search_entry')).error,
      'unrelated or ambiguous form must not be submitted'
    );
  }
  const hidden = fixture(
    '<div hidden><input type="search"><button>Search</button></div>'
  );
  assert.ok((await hidden.run('search_entry')).error);
  console.log(
    'PASS ' +
      process.platform +
      ': native form, JS form, formless input, HUST results, async query identity, empty/loading and unrelated controls'
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
