// Run with a path to linkedom (test dependency only); no browser or network.
const { parseHTML } = require(require('path').resolve(process.argv[2]));
const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const code = fs.readFileSync(
  path.join(__dirname, '../browser-extension/adapter.js'),
  'utf8'
);
function setup(
  html,
  url = 'https://unknown-publisher.example/action/doSearch?query=old',
  extra = {}
) {
  const { window } = parseHTML(
    '<!doctype html><html><head></head><body>' + html + '</body></html>'
  );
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
  const loc = new URL(url),
    context = {
      URL,
      document,
      HTMLInputElement,
      Event,
      innerWidth: 1200,
      innerHeight: 800,
      location: loc,
      setTimeout,
      clearTimeout,
      AbortController,
      Uint8Array,
      btoa,
      getComputedStyle: (e) => ({
        visibility: 'visible',
        display: e.hasAttribute('hidden') ? 'none' : 'block',
        opacity: '1'
      }),
      ...extra
    };
  vm.createContext(context);
  vm.runInContext(code, context);
  return {
    document,
    run: (action = 'snapshot', args = {}) => context.researchPage(action, args)
  };
}
const form =
  '<form role="search" action="/action/doSearch"><input type="search" name="query" value="edited but not submitted"><button type="submit" aria-label="Search">Search</button></form>';
const title = 'A study of intertextuality';
const card =
  '<article data-doi="10.1234/paper"><span role="heading"><a href="https://unknown-publisher.example/doi/full/10.1234/paper">' +
  title +
  '</a></span><div class="author"><a>First Scholar</a></div><span class="publication-year">Published online: 2009</span><span role="img" aria-label="You have Full Access"></span><a href="https://unknown-publisher.example/doi/full/10.1234/paper">Full Text</a></article>';
const meta =
  '<meta name="dc.Title" content="' +
  title +
  '"><meta name="dc.Creator" content="First Scholar"><meta name="dc.Date" content="2009-12-22"><meta name="dc.Identifier" content="10.1234/paper">';
const para =
  'Substantive scholarly argument connecting interpretation and intertextuality. '.repeat(
    25
  );
(async () => {
  const search = setup(
    '<main>' +
      form +
      card +
      '<a rel="next" href="https://unknown-publisher.example/action/doSearch?query=old&page=2">Next page</a></main>'
  );
  const before = await search.run('snapshot', { query: 'rhetoric' });
  assert.equal(before.kind, 'results');
  assert.equal(before.query, 'old');
  assert.equal(before.query_matches, false);
  assert.equal(before.candidates.length, 1);
  assert.equal(before.candidates[0].title, title);
  assert.match(before.candidates[0].snippet, /Full Access/);
  assert.equal(before.has_next, true);
  let clicks = 0;
  search.document.querySelector('button').click = () => clicks++;
  assert.equal((await search.run('search', { query: 'rhetoric' })).acted, true);
  assert.equal(clicks, 1);
  assert.equal(search.document.querySelector('input').value, 'rhetoric');
  assert.equal(
    (await search.run('snapshot', { query: 'rhetoric' })).query_matches,
    false,
    'typing must not validate old results'
  );
  assert.equal(
    (await search.run('search', { query: 'old' })).reuse_results,
    true,
    'same committed first page must not be submitted again'
  );
  const iconNext = setup(
    '<main>' +
      form +
      card +
      '<a href="https://unknown-publisher.example/action/doSearch?query=old&page=2"><img alt="Next page"></a></main>'
  );
  assert.equal(
    (await iconNext.run()).has_next,
    true,
    'image alternative text identifies next-page control'
  );
  let nextClicks = 0;
  iconNext.document.querySelector('a > img').parentElement.click = () =>
    nextClicks++;
  assert.equal((await iconNext.run('next')).acted, true);
  assert.equal(nextClicks, 1);
  const labelledNext = setup(
    '<main>' + form + card + '<button aria-label="Next page">→</button></main>'
  );
  assert.equal(
    (await labelledNext.run()).has_next,
    true,
    'icon glyph must not obscure aria label'
  );
  const listResults = setup(
    '<main>' +
      form +
      '<ul><li><h3><a href="https://unknown-publisher.example/article/10.1234/a">First scholarly paper</a></h3><p>Open access. An actual result.</p></li><li><h3><a href="https://unknown-publisher.example/article/10.1234/b">Second scholarly paper</a></h3></li></ul></main><footer><ul><li><h3><a href="https://unknown-publisher.example/journals">Browse journal products</a></h3></li></ul></footer>'
  );
  assert.equal(
    (await listResults.run()).candidates.length,
    2,
    'semantic list result cards work without publisher classes; footer excluded'
  );
  const defaultSubmit = setup(
    '<form action="/search"><input type="text" name="query"><button>Search</button></form><ol><li><h3><a href="https://unknown-publisher.example/article/10.1234/a">A readable scholarly article</a></h3><span>Open access</span></li></ol>'
  );
  assert.equal(
    (await defaultSubmit.run('search_entry')).ready,
    true,
    'HTML default submit button is a real search control'
  );
  assert.equal((await defaultSubmit.run()).candidates.length, 1);
  const collapsed = setup(
    '<button aria-controls="search-panel" aria-expanded="false">Search</button><div id="search-panel"><form action="/search" hidden><input type="search" name="query"><button type="submit">Search</button></form></div>'
  );
  const toggle = collapsed.document.querySelector('button[aria-controls]');
  toggle.click = () => {
    toggle.setAttribute('aria-expanded', 'true');
    collapsed.document.querySelector('form').removeAttribute('hidden');
  };
  assert.equal((await collapsed.run('search_entry')).wait, true);
  assert.equal((await collapsed.run('search_entry')).ready, true);
  const body = setup(
    meta +
      '<main><h1>' +
      title +
      '</h1><article><div class="hlFld-Abstract"><h2>Abstract</h2><p>Abstract only.</p></div><h2></h2><p>' +
      para +
      '</p><h2>Adaptation</h2><p>Original adaptation argument.</p><h2>Retro</h2><p>Original final section.</p><h2>Works Cited</h2><p>Unrelated referenced paper.</p></article></main>',
    'https://unknown-publisher.example/doi/full/10.1234/paper'
  );
  const paper = (await body.run()).candidates[0];
  assert.equal(paper.authors[0], 'First Scholar');
  assert.equal(paper.year, '2009');
  assert.equal(paper.doi, '10.1234/paper');
  assert.equal(paper.sections.length, 3);
  assert.equal(paper.sections.at(-1).text, 'Original final section.');
  assert.ok(!JSON.stringify(paper.sections).includes('Abstract only'));
  assert.ok(!JSON.stringify(paper.sections).includes('Unrelated referenced'));
  const unrelated = setup(
    meta +
      '<h1>Different title</h1><article><h2>Interpretation</h2><p>' +
      para +
      '</p></article>'
  );
  assert.ok(!(await unrelated.run()).candidates[0].sections);
  const teaser = setup(
    meta +
      '<h1>' +
      title +
      '</h1><article><h2>Abstract</h2><p>Only a short teaser.</p></article>'
  );
  assert.ok(!(await teaser.run()).candidates[0].sections);
  const keywords = setup(
    meta +
      '<main><h1>' +
      title +
      '</h1><div class="article-body"><p>KEYWORDS:</p></div></main>'
  );
  assert.equal(
    (await keywords.run()).candidates[0].sections.length,
    0,
    'a label cannot become a body section'
  );
  const purchaseGate = setup(
    meta +
      '<main><h1>' +
      title +
      '</h1><article><div class="hlFld-Abstract"><h2>Abstract</h2><p>Abstract only.</p></div><p>KEYWORDS:</p><h2>Notes</h2><p>' +
      para +
      '</p></article><div id="accessDenialWidget"><h2>Log in via your institution</h2><h2>Purchase options</h2></div></main>'
  );
  const restricted = await purchaseGate.run();
  assert.equal(restricted.status, 'access_denied');
  assert.ok(
    !restricted.candidates[0].sections,
    'public notes and keywords must not be called article body'
  );
  const preview = setup(
    meta +
      '<main><h1>' +
      title +
      '</h1><div class="article-body"><p>This is a preview of subscription content, <a href="https://institution.example/">log in via an institution</a> to check access.</p><h2>Notes</h2><p>' +
      para +
      '</p></div></main>'
  );
  assert.equal(
    (await preview.run()).status,
    'preview_only',
    'a subscription preview is not article body even when notes are public'
  );
  const onlineDate = setup(
    '<meta name="citation_title" content="' +
      title +
      '"><meta name="citation_online_date" content="2026/08/11"><meta name="DC.IDENTIFIER" content="10.1234/paper">'
  );
  assert.equal((await onlineDate.run()).candidates[0].year, '2026');
  assert.equal((await onlineDate.run()).candidates[0].doi, '10.1234/paper');
  const dcDate = setup(
    '<meta name="DC.TITLE" content="' +
      title +
      '"><meta name="dc.date" content="2026-08-11">'
  );
  assert.equal(
    (await dcDate.run()).candidates[0].year,
    '2026',
    'standard metadata names must be case insensitive'
  );
  const viewer = setup(
    '<main><button aria-haspopup="true" aria-label="Download" aria-expanded="false">Download</button><div role="menu" hidden><a href="https://unknown-publisher.example/document.pdf?download=true">PDF • 305.1 KB</a></div></main>'
  );
  const menuButton = viewer.document.querySelector('button');
  let menuClicks = 0;
  menuButton.click = () => {
    menuClicks++;
    menuButton.setAttribute('aria-expanded', 'true');
    viewer.document.querySelector('[role="menu"]').removeAttribute('hidden');
  };
  assert.equal((await viewer.run()).reader_menu, true);
  assert.equal((await viewer.run()).links.length, 0);
  assert.equal((await viewer.run('reveal_reading_links')).acted, true);
  assert.equal((await viewer.run()).links[0].text, 'PDF • 305.1 KB');
  await viewer.run('reveal_reading_links');
  assert.equal(
    menuClicks,
    1,
    'do not toggle an already expanded download menu closed'
  );
  const buyButton = setup(
    '<button aria-label="Buy article PDF" aria-haspopup="true">Buy article PDF</button>'
  );
  assert.equal((await buyButton.run()).reader_menu, false);
  let downloads = 0;
  const pdfReader = setup(
    '<a href="https://unknown-publisher.example/paper.pdf">PDF • 305.1 KB</a>',
    'https://unknown-publisher.example/reader',
    {
      fetch: async (url, options) => {
        downloads++;
        assert.equal(options.credentials, 'include');
        assert.equal(options.redirect, 'error');
        return new Response('%PDF-1.7\nActual PDF bytes', { status: 200 });
      }
    }
  );
  const pdfBytes = await pdfReader.run('fetch_pdf', {
    url: 'https://unknown-publisher.example/paper.pdf'
  });
  assert.equal(
    Buffer.from(pdfBytes.pdf_base64, 'base64').toString(),
    '%PDF-1.7\nActual PDF bytes'
  );
  assert.ok(
    (
      await pdfReader.run('fetch_pdf', {
        url: 'https://unknown-publisher.example/unobserved.pdf'
      })
    ).error
  );
  assert.ok(
    (
      await pdfReader.run('fetch_pdf', {
        url: 'https://other.example/paper.pdf'
      })
    ).error
  );
  assert.equal(downloads, 1);
  const notPdf = setup(
    '<a href="https://unknown-publisher.example/paper.pdf">PDF</a>',
    'https://unknown-publisher.example/reader',
    { fetch: async () => new Response('<html>Login required</html>') }
  );
  assert.ok(
    (
      await notPdf.run('fetch_pdf', {
        url: 'https://unknown-publisher.example/paper.pdf'
      })
    ).error
  );
  const denied = setup(
    '<main><h1>Content unavailable</h1><p>This content is not available within Example University.</p></main>'
  );
  assert.equal((await denied.run()).status, 'access_denied');
  const verification = setup(
    '<title>请稍候…</title><main><h1>publisher.example</h1><h2>正在进行安全验证</h2><p>正在验证您不是自动程序。</p></main>'
  );
  verification.document.title = '请稍候…';
  assert.equal(
    (await verification.run()).status,
    'needs_user',
    'challenge can keep the original search URL'
  );
  const zero = setup(
    '<main>' +
      form +
      '<h1>Search results</h1><h2>Your search did not match any articles.</h2></main>'
  );
  assert.equal((await zero.run()).no_results, true);
  const login = setup(
    '<main><form action="/login"><input type="password"><input name="q"><button type="submit">Search</button></form></main>'
  );
  assert.equal(
    (await login.run('search', { query: 'rhetoric' })).status,
    'needs_user'
  );
  console.log(
    'PASS: generic real search form, applied query identity, result access hints, external title, humanities sections, DC metadata, abstract/reference exclusion, explicit denial, zero results, login guard'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
