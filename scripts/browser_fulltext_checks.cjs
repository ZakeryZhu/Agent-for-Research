const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/adapter.js'),
  'utf8'
);
function node(tag, txt, options = {}) {
  return {
    tagName: tag,
    nodeType: 1,
    parentElement: null,
    innerText: txt,
    getClientRects: () => (options.hidden ? [] : [{}]),
    getBoundingClientRect: () => ({
      width: 100,
      height: 20,
      top: 10,
      bottom: 30,
      left: 0,
      right: 100
    }),
    getAttribute: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: (s) =>
      options.excluded && s.includes('.references-box') ? {} : null,
    ...options
  };
}
async function probe(action, payload = {}, gate = false) {
  let clicked = 0;
  const title = node('H1', '测试论文'),
    abstract = node('P', '摘要：不是正文', { excluded: true });
  const parts = [
    title,
    abstract,
    node('H2', '一、引言'),
    node('P', '原始正文段落'),
    node('P', '隐藏试读', { hidden: true }),
    node('H2', '二、结语'),
    node('P', '结论证据'),
    node('H2', '参考文献'),
    node('P', '参考文献不能算正文')
  ];
  const body = node('DIV', '', {
    querySelectorAll: (s) =>
      s === 'h1'
        ? [title]
        : s === 'h1,h2,h3,h4,p,table'
          ? parts
          : s === 'a[href*="/author/detail"]'
            ? [node('A', '郑晓婷1,2'), node('A', '牛学智3')]
            : []
  });
  let linkTarget = '_blank';
  const link = node('A', 'HTML阅读', {
    href: 'https://bar.cnki.net/bar/download/order?id=observed',
    getAttribute: () => linkTarget,
    setAttribute: (key, v) => (linkTarget = v),
    removeAttribute: () => (linkTarget = null),
    click: () => {
      assert.equal(linkTarget, '_self');
      clicked++;
    }
  });
  const document = {
    title: 'HTML阅读',
    querySelector: () => null,
    querySelectorAll: (s) =>
      ({
        '#XMLContent': [body],
        '#js-handler': gate ? [node('SPAN', '滑动验证')] : [],
        'a[href]': [link]
      })[s] || []
  };
  const context = {
    URL,
    document,
    location: {
      href: 'https://kns.cnki.net/reader/xml?paper=1',
      hostname: 'kns.cnki.net',
      pathname: '/reader/xml'
    },
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: () => ({
      visibility: 'visible',
      display: 'block',
      opacity: '1'
    })
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  const result = await context.researchPage(action, payload);
  assert.equal(linkTarget, '_blank');
  return { result, clicked };
}
async function metadataProbe(publisher) {
  const selectors = publisher
    ? {
        'meta[name="citation_author"]': [
          { content: 'Mahran, Karim' },
          { content: 'Elamer, Ahmed A.' }
        ],
        '[itemprop="articleBody"],[role="doc-body"],.article-body,.article__body,.article-body-content,.c-article-body':
          [
            node('DIV', '', {
              querySelectorAll: () => [
                node('P', 'Abstract teaser', { excluded: true }),
                node('H2', 'Introduction'),
                node('P', 'Actual body evidence'),
                node('H2', 'Conclusion'),
                node('P', 'Final evidence'),
                node('H2', 'References'),
                node('P', 'Other paper')
              ]
            })
          ]
      }
    : {
        '[data-ta="FullRHomeTa-fullRecordtitle-0"]': [
          node('H1', 'Navigating the Corporate Ego')
        ],
        '.full-record-title-card__journal': [
          node(
            'DIV',
            'Journal of Business Ethics (2026) 10.1007/s10551-025-06090-x',
            {
              querySelector: () =>
                node('A', 'Journal of Business Ethics arrow_drop_down')
            }
          )
        ],
        '[data-ta^="SumAuthTa-FrAuthStandard-author-"]': [
          node('A', 'Mahran, Karim')
        ]
      };
  const metadata = {
    citation_title: 'Navigating the Corporate Ego',
    citation_doi: '10.1007/s10551-025-06090-x',
    citation_publication_date: '2026/03',
    citation_journal_title: 'Journal of Business Ethics'
  };
  const context = {
    URL,
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: () => ({
      visibility: 'visible',
      display: 'block',
      opacity: '1'
    }),
    location: {
      href: publisher
        ? 'https://link.springer.com/article/10.1007/s10551-025-06090-x'
        : 'https://www.webofscience.com/wos/woscc/full-record/WOS:1',
      hostname: publisher ? 'link.springer.com' : 'www.webofscience.com',
      pathname: publisher
        ? '/article/10.1007/s10551-025-06090-x'
        : '/wos/woscc/full-record/WOS:1'
    },
    document: {
      title: 'Paper',
      querySelectorAll: (s) => selectors[s] || [],
      querySelector: (s) => {
        const key = s.match(/^meta\[name="([^"]+)"/);
        return publisher && key && metadata[key[1]]
          ? { content: metadata[key[1]] }
          : null;
      }
    }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  return context.researchPage('snapshot');
}
(async () => {
  const { result } = await probe('snapshot');
  assert.deepEqual(Array.from(result.candidates[0].authors), [
    '郑晓婷',
    '牛学智'
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(result.candidates[0].sections)), [
    { title: '一、引言', text: '原始正文段落' },
    { title: '二、结语', text: '结论证据' }
  ]);
  assert.equal((await probe('snapshot', {}, true)).result.status, 'needs_user');
  assert.equal(
    (await probe('search_entry')).result.navigate,
    'https://kns.cnki.net/kns8s/search'
  );
  assert.equal(
    (
      await probe('follow_link', {
        url: 'https://bar.cnki.net/bar/download/order?id=observed'
      })
    ).clicked,
    1
  );
  assert.equal(
    (await probe('follow_link', { url: 'https://bar.cnki.net/guessed' }))
      .clicked,
    0
  );
  assert.equal(
    (
      await probe(
        'follow_link',
        { url: 'https://bar.cnki.net/bar/download/order?id=observed' },
        true
      )
    ).clicked,
    0
  );
  const wos = (await metadataProbe(false)).candidates[0],
    publisher = (await metadataProbe(true)).candidates[0];
  assert.equal(wos.doi, '10.1007/s10551-025-06090-x');
  assert.equal(wos.year, '2026');
  assert.equal(wos.venue, 'Journal of Business Ethics');
  assert.equal(wos.title, publisher.title);
  assert.equal(wos.doi, publisher.doi);
  assert.equal(publisher.sections.length, 2);
  assert.equal(publisher.sections.at(-1).text, 'Final evidence');
  console.log(
    'PASS: original CNKI sections, conclusion, abstract/reference/hidden exclusion, captcha gate, observed-link click, reader search entry'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
