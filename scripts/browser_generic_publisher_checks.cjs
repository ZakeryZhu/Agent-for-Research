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
  const { document, Element, HTMLInputElement, Event } = window;
  Element.prototype.getClientRects = function () {
    return this.hasAttribute('hidden') ? [] : [{}];
  };
  Element.prototype.getBoundingClientRect = () => ({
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
  for (const voiceLabel of ['语音搜索', 'Search by voice']) {
    const bing = setup(
      '<header><form id="sb_form" action="/search"><input id="sb_form_go" type="submit" name="go" value="搜索"><input id="sb_form_q" type="search" name="q" value="old"><div role="button" aria-label="' +
        voiceLabel +
        '"></div></form></header><main><ol><li><h2><a href="https://publisher.example/article">An actual search result</a></h2></li></ol></main>',
      'https://cn.bing.com/search?q=old'
    );
    let submitted = 0;
    bing.document.querySelector('#sb_form_go').click = () => submitted++;
    bing.document.querySelector('[role="button"]').click = () =>
      assert.fail('voice search must not be invoked');
    assert.equal((await bing.run('search_entry')).ready, true);
    assert.equal(
      (await bing.run('search', { query: 'rhetoric research' })).acted,
      true
    );
    assert.equal(submitted, 1);
    assert.equal(
      bing.document.querySelector('#sb_form_q').value,
      'rhetoric research'
    );
    assert.equal((await bing.run()).candidates.length, 1);
  }
  const arxivMarkup =
    '<main><form action="/search/"><input type="text" name="query" value="1706.03762"><button type="submit">Search</button></form>' +
    '<ol><li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/1706.03762">arXiv:1706.03762</a>' +
    '<span><a href="https://arxiv.org/pdf/1706.03762">pdf</a></span></p>' +
    '<p class="title is-5">Attention Is All You Need</p><p class="authors"><a href="https://arxiv.org/search/?searchtype=author">Ashish Vaswani</a></p>' +
    '<p class="abstract">The dominant sequence transduction models use complex recurrent networks.</p>' +
    '<p class="is-size-7">Submitted 12 June, 2017.</p></li></ol>' +
    '<a rel="next" href="https://arxiv.org/search/?query=1706.03762&amp;start=50">Next</a></main>';
  const arxiv = setup(
    arxivMarkup,
    'https://arxiv.org/search/?query=1706.03762'
  );
  const arxivResults = await arxiv.run();
  assert.equal(arxivResults.kind, 'results');
  assert.equal(arxivResults.candidates.length, 1);
  assert.equal(arxivResults.candidates[0].title, 'Attention Is All You Need');
  assert.equal(
    arxivResults.candidates[0].url,
    'https://arxiv.org/abs/1706.03762'
  );
  assert.equal(arxivResults.candidates[0].authors.join(','), 'Ashish Vaswani');
  assert.equal(arxivResults.candidates[0].year, '2017');
  assert.equal(arxivResults.has_next, true);
  assert.equal(
    (await arxiv.run('search', { query: '1706.03762' })).reuse_results,
    true
  );
  const arxivLater = setup(
    arxivMarkup,
    'https://arxiv.org/search/?query=1706.03762&start=50'
  );
  let arxivSubmits = 0;
  arxivLater.document.querySelector('button').click = () => arxivSubmits++;
  await arxivLater.run('search', { query: '1706.03762' });
  assert.equal(
    arxivSubmits,
    1,
    'same query on a later arXiv page starts from page one'
  );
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
  const overlay = setup(
    '<header><a href="/search" aria-controls="ds-search-overlay" aria-expanded="false">Search</a></header>' +
      '<div id="ds-search-overlay" hidden><form method="GET" action="https://arxiv.org/search"><label for="ds-search-input">Search arXiv</label><input type="text" name="query" id="ds-search-input" placeholder="Search papers by title, author, abstract, or ID..."><input type="hidden" name="searchtype" value="all"></form></div>',
    'https://arxiv.org/'
  );
  const overlayToggle = overlay.document.querySelector('a');
  overlayToggle.click = () => {
    overlayToggle.setAttribute('aria-expanded', 'true');
    overlay.document
      .querySelector('#ds-search-overlay')
      .removeAttribute('hidden');
  };
  let implicitSubmits = 0;
  overlay.document.querySelector('form').requestSubmit = () =>
    implicitSubmits++;
  assert.equal((await overlay.run('search_entry')).wait, true);
  assert.equal((await overlay.run('search_entry')).ready, true);
  assert.equal(
    (await overlay.run('search', { query: 'Attention Is All You Need' })).acted,
    true
  );
  assert.equal(implicitSubmits, 1);
  assert.equal(
    overlay.document.querySelector('#ds-search-input').value,
    'Attention Is All You Need'
  );
  const unsafeImplicit = setup(
    '<form action="/search" method="POST"><input name="query"></form>'
  );
  unsafeImplicit.document.querySelector('form').requestSubmit = () =>
    assert.fail('do not implicitly submit a non-GET form');
  assert.ok((await unsafeImplicit.run('search', { query: 'anything' })).error);
  const invalidEntry = setup(
    '<svg><a href="#top">Top</a></svg><a href="/search">Search</a>'
  );
  assert.equal(
    (await invalidEntry.run('search_entry')).navigate,
    'https://unknown-publisher.example/search'
  );
  const wiki = setup(
    '<main><h1 id="firstHeading">Mikhail Bakhtin</h1><div class="mw-parser-output"><table class="infobox"><tr><td>Sidebar facts</td></tr></table><p>' +
      para +
      '</p><div class="mw-heading"><h2>References</h2></div><p>Bibliography entry only.</p></div></main>',
    'https://sco.wikipedia.org/wiki/Mikhail_Bakhtin'
  );
  const wikiPage = await wiki.run();
  assert.equal(wikiPage.kind, 'article');
  assert.equal(wikiPage.candidates[0].title, 'Mikhail Bakhtin');
  assert.equal(wikiPage.candidates[0].sections[0].text, para.trim());
  const webArticle = setup(
    '<main><article><h1>HTTP versions</h1><p>' +
      para +
      '</p><h2>Transport</h2><p>HTTP/3 uses QUIC.</p><aside><p>Unrelated recommendation.</p></aside></article></main>',
    'https://web.example/http'
  );
  const webPage = await webArticle.run();
  assert.equal(webPage.kind, 'article');
  assert.equal(webPage.candidates[0].sections.at(-1).text, 'HTTP/3 uses QUIC.');
  const chapterHeadings = setup(
    '<meta property="og:type" content="article"><meta property="og:title" content="HTTP/3 transport">' +
      '<aside><h1>Example blog</h1></aside><main><article class="main-article"><header><h2 class="article-title">HTTP/3 transport</h2></header>' +
      '<section class="article-content"><h1>Introduction</h1><p>' +
      para +
      '</p><h1>Protocol</h1><p>QUIC provides streams over UDP.</p></section></article>' +
      '<article><h2>A related post</h2></article></main>'
  );
  const blogPage = await chapterHeadings.run();
  assert.equal(blogPage.kind, 'article');
  assert.equal(blogPage.candidates[0].title, 'HTTP/3 transport');
  assert.equal(blogPage.candidates[0].sections.at(-1).title, 'Protocol');
  assert.equal(
    blogPage.candidates[0].sections.at(-1).text,
    'QUIC provides streams over UDP.'
  );
  const documentation = setup(
    '<main><div class="vp-doc"><h1>HTTP/3 transport</h1><p>' +
      para +
      '</p><h2>Streams</h2><p>Each stream is delivered independently.</p></div></main>' +
      '<aside><div class="vp-doc"><p>Unrelated sidebar</p></div></aside>'
  );
  const documentationPage = await documentation.run();
  assert.equal(documentationPage.kind, 'article');
  assert.equal(
    documentationPage.candidates[0].sections.at(-1).text,
    'Each stream is delivered independently.'
  );
  const unrelatedMetadata = setup(
    '<meta property="og:type" content="article"><meta property="og:title" content="A missing title">' +
      '<main><h1>Search</h1><article><h1>Result one</h1><p>' +
      para +
      '</p></article><article><h1>Result two</h1><p>' +
      para +
      '</p></article></main>'
  );
  assert.notEqual(
    (await unrelatedMetadata.run()).kind,
    'article',
    'metadata without a matching visible article title cannot authorize a result listing as body'
  );
  const technicalArticle = setup(
    '<meta property="og:type" content="article"><h1>HTTP versions</h1><div class="text"><div class="html-chunk"><p>' +
      para +
      '</p><h2>Features</h2><ul><li>QUIC uses UDP.</li><li><p>TCP is used by HTTP/2.</p></li></ul></div></div>',
    'https://www.geeksforgeeks.org/computer-networks/http-versions/'
  );
  assert.equal(
    (await technicalArticle.run()).candidates[0].sections.at(-1).text,
    'QUIC uses UDP.\n\nTCP is used by HTTP/2.'
  );
  const webTeaser = setup(
    '<h1>Article directory</h1><article><h2>A different article</h2><p>Only a short excerpt.</p></article>',
    'https://web.example/browse'
  );
  assert.equal((await webTeaser.run()).kind, 'navigation');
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
  const cnkiPurchase = setup(
    '<h1>A CNKI article</h1><p>单篇下载 ￥ 0.75</p><p>[您的账户]：机构账户没有订购此产品。</p>',
    'https://bar.cnki.net/bar/fee_AI.html'
  );
  assert.equal((await cnkiPurchase.run()).status, 'access_denied');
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
  const cnkiUnavailable = setup(
    '<input id="txt_search" value="paper title author"><div id="briefBox"><p class="no-content">抱歉，暂无数据，请稍后重试。</p></div>',
    'https://kns.cnki.net/kns8s/search'
  );
  const unavailable = await cnkiUnavailable.run();
  assert.match(unavailable.error, /暂无数据/);
  assert.notEqual(
    unavailable.no_results,
    true,
    'site failure is not zero hits'
  );
  cnkiUnavailable.document
    .querySelector('.no-content')
    .setAttribute('hidden', '');
  assert.equal((await cnkiUnavailable.run()).error, undefined);
  cnkiUnavailable.document
    .querySelector('.no-content')
    .removeAttribute('hidden');
  cnkiUnavailable.document
    .querySelector('#briefBox')
    .setAttribute('aria-busy', 'true');
  assert.equal(
    (await cnkiUnavailable.run()).error,
    undefined,
    'loading old notice must not terminate a new search'
  );
  const cnkiChallenge = setup(
    form +
      '<div id="tCaptchaDyContent" class="tencent-captcha-dy__content"><div class="tencent-captcha-dy__header-text">拖动下方拼图完成验证</div><div class="tencent-captcha-dy__footer-title">安全验证</div></div>',
    'https://kns.cnki.net/kns8s/search'
  );
  cnkiChallenge.document.querySelector('button').click = () =>
    assert.fail(
      'do not resubmit search while the visible verification blocks it'
    );
  for (const action of ['snapshot', 'search_entry', 'search']) {
    assert.equal(
      (await cnkiChallenge.run(action, { query: 'rhetoric' })).status,
      'needs_user',
      'visible Tencent verification content blocks further search actions'
    );
  }
  cnkiChallenge.document
    .querySelector('#tCaptchaDyContent')
    .setAttribute('hidden', '');
  assert.equal(
    (await cnkiChallenge.run('search_entry')).status,
    undefined,
    'hidden verification widget does not block a usable page'
  );
  const login = setup(
    '<main><form action="/login"><input type="password"><input name="q"><button type="submit">Search</button></form></main>'
  );
  assert.equal(
    (await login.run('search', { query: 'rhetoric' })).status,
    'needs_user'
  );
  const cnkiPDF = setup(
    '<h1><span class="study-name">机器学习方法用于评估 PM2.5 管控成效</span><a class="pdfhref">环境化学</a></h1>' +
      '<input id="pageIndex" title="当前页"><div id="read_scollbox">' +
      '<div id="load-box1"><canvas></canvas><div class="textLayer"><span>摘要内容</span></div></div>' +
      '<div id="load-box2"><canvas></canvas></div></div>' +
      '<aside>请登录个人账号继续使用 AI 功能</aside>',
    'https://kns.cnki.net/reader/flowpdf?filename=TEST2026&tablename=capjlast&scope=trial'
  );
  let pdfSnapshot = await cnkiPDF.run();
  assert.equal(pdfSnapshot.kind, 'article');
  assert.equal(pdfSnapshot.candidates[0].body_truncated, true);
  assert.deepEqual(Array.from(pdfSnapshot.paged_reader.loaded), [1]);
  assert.equal(
    pdfSnapshot.status,
    undefined,
    'trial URL / AI sign-in is not an access denial'
  );
  const laterPage = cnkiPDF.document.querySelector('#load-box2');
  let scrolled = 0;
  laterPage.scrollIntoView = () => {
    scrolled++;
    laterPage.innerHTML +=
      '<div class="textLayer"><span>模型</span><span>参数：</span><span>n_estimators = 150</span><br><span>训练集比例 75%</span></div>';
  };
  assert.equal(
    (await cnkiPDF.run('materialize_pdf_page', { page: 2 })).acted,
    true
  );
  pdfSnapshot = await cnkiPDF.run();
  assert.equal(scrolled, 1);
  assert.equal(pdfSnapshot.candidates[0].body_truncated, false);
  assert.equal(pdfSnapshot.candidates[0].sections[1].title, 'PDF file page 2');
  assert.equal(
    pdfSnapshot.candidates[0].sections[1].text,
    '模型参数：n_estimators = 150\n训练集比例 75%'
  );
  assert.ok((await cnkiPDF.run('materialize_pdf_page', { page: 999 })).error);
  cnkiPDF.document.querySelector('aside').innerHTML =
    '<div role="alert">机构账户没有订购此产品</div>';
  pdfSnapshot = await cnkiPDF.run();
  assert.equal(pdfSnapshot.status, 'access_denied');
  assert.equal(
    pdfSnapshot.candidates[0].sections,
    undefined,
    'explicit restriction still blocks extraction'
  );
  console.log(
    'PASS: generic real search form, applied query identity, result access hints, external title, humanities sections, DC metadata, abstract/reference exclusion, explicit denial, zero results, login guard'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
