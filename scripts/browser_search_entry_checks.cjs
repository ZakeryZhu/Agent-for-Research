// Runs the production adapter against DOM fixtures on macOS and Windows.
const {parseHTML} = require(require('path').resolve(process.argv[2]));
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const adapter = fs.readFileSync(path.join(__dirname, '../browser-extension/adapter.js'), 'utf8');

function fixture(html, url = 'https://publisher.example/search?q=old') {
  const {window} = parseHTML('<html><body>' + html + '</body></html>');
  const {document, HTMLElement, HTMLInputElement, Event} = window;
  HTMLElement.prototype.getClientRects = function () { return this.hasAttribute('hidden') ? [] : [{}]; };
  HTMLElement.prototype.getBoundingClientRect = () => ({width:100, height:20, top:10, bottom:30, left:10, right:110});
  const context = {document, HTMLInputElement, Event, URL, location:new URL(url),
    innerWidth:1200, innerHeight:800, setTimeout, clearTimeout,
    getComputedStyle:e => ({visibility:'visible', display:e.hasAttribute('hidden') ? 'none' : 'block', opacity:'1'})};
  vm.createContext(context);
  vm.runInContext(adapter, context);
  return {document, run:(action, payload = {}) => context.researchPage(action, payload)};
}

const result = '<article><h3><a href="https://publisher.example/article/one">Translation and social practice</a></h3></article>';

(async () => {
  // The button's handler represents the browser's native form submission.
  const native = fixture('<form action="/lookup"><label>Search articles<input name="q"></label><input type="submit" value="Search"></form>' + result);
  let submits = 0;
  native.document.querySelector('[type="submit"]').click = () => submits++;
  assert.equal((await native.run('search_entry')).ready, true);
  await native.run('search', {query:'translation'});
  assert.equal(submits, 1);
  assert.equal(native.document.querySelector('[name="q"]').value, 'translation');
  assert.equal((await native.run('snapshot', {query:'translation'})).query_matches, false);

  // JS intercepts the form. Typing and a completed click cannot validate old results.
  const dynamic = fixture('<form role="search"><input type="search"><button type="button">Search</button></form><h2>Results for old</h2>' + result,
    'https://publisher.example/');
  const events = [];
  dynamic.document.querySelector('input').addEventListener('input', () => events.push('input'));
  dynamic.document.querySelector('input').addEventListener('change', () => events.push('change'));
  dynamic.document.querySelector('button').click = () => events.push('click');
  await dynamic.run('search', {query:'translation'});
  assert.deepEqual(events, ['input', 'change', 'click']);
  assert.equal((await dynamic.run('snapshot', {query:'translation'})).query_matches, false);
  dynamic.document.querySelector('h2').textContent = 'Results for translation';
  const completed = await dynamic.run('snapshot', {query:'translation'});
  assert.equal(completed.query_matches, true);
  assert.equal(completed.candidates.length, 1);
  assert.equal((await dynamic.run('search', {query:'translation'})).reuse_results, true);

  const group = fixture('<main><div><label>Search papers<input placeholder="Search papers"></label><button type="button">Search</button></div></main>');
  let grouped = 0;
  group.document.querySelector('button').click = () => grouped++;
  assert.equal((await group.run('search_entry')).ready, true);
  await group.run('search', {query:'社会 翻译'});
  assert.equal(grouped, 1);
  assert.equal(group.document.querySelector('input').value, '社会 翻译');

  // Real HUST structure has no form and declares the nonstandard type="txt".
  const homepage = fixture('<div class="js-search-input"><input type="txt" placeholder="搜索全文资源"><button>全部检索</button></div><div><input type="txt"><button>发送弹幕</button></div>',
    'https://lib.hust.edu.cn/index.html#/resource');
  let librarySubmits = 0;
  homepage.document.querySelector('.js-search-input button').click = () => librarySubmits++;
  assert.equal((await homepage.run('search_entry')).ready, true);
  await homepage.run('search', {query:'translation and society'});
  assert.equal(librarySubmits, 1);
  const library = fixture('<div id="sub-panel"><input id="txtKey"><button id="searchBtn">搜 索</button></div>' +
    '<div class="search-term"><b>"任意字段=translation and society"</b></div><span id="search-count">共 1 条 记 录，以下是1-1</span>' +
    '<div class="search-result-list"><dl><dt><a class="title" href="https://lib.hust.edu.cn/asset/detail/0/203425712674">Technology, translation and society</a></dt>' +
    '<dd class="from"><a>Target</a> 2017年第29卷第2期</dd><dd>作者：<span><a>Olohan, Maeve</a></span><span><a>University</a></span></dd>' +
    '<dd class="cutRemark">A research result.</dd><dd hidden>Hidden material</dd></dl></div>',
    'https://lib.hust.edu.cn/asset/search?key=opaque');
  const found = await library.run('snapshot', {query:'translation and society'});
  assert.equal(found.kind, 'results');
  assert.equal(found.query_matches, true);
  assert.equal(found.candidates[0].year, '2017');
  assert.equal(found.candidates[0].venue, 'Target');
  assert.equal(found.candidates[0].authors.join(), 'Olohan, Maeve');
  library.document.querySelector('.search-result-list').remove();
  library.document.querySelector('#search-count').textContent = '共 0 条 记 录，以下是1-0';
  assert.equal((await library.run('snapshot')).no_results, true);
  library.document.querySelector('.search-term').remove();
  assert.equal((await library.run('snapshot')).no_results, false);

  for (const html of [
    '<form><input type="email"><input name="q"><button>Search</button></form>',
    '<div><input placeholder="Search papers"><input type="email"><button>Search</button></div>',
    '<div><input placeholder="Search papers"><button>Search</button><button>Search archive</button></div>',
    '<div><input placeholder="Search papers"><textarea></textarea><button>Search</button></div>'
  ]) {
    assert.ok((await fixture(html).run('search_entry')).error, 'unrelated or ambiguous form must not be submitted');
  }
  const hidden = fixture('<div hidden><input type="search"><button>Search</button></div>');
  assert.ok((await hidden.run('search_entry')).error);
  console.log('PASS ' + process.platform + ': native form, JS form, formless input, HUST results, async query identity, empty/loading and unrelated controls');
})().catch(error => {console.error(error); process.exitCode = 1;});
