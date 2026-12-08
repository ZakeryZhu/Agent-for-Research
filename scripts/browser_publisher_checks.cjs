const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const code = fs.readFileSync(
  path.join(__dirname, '../browser-extension/adapter.js'),
  'utf8'
);
function element(tag, txt, attrs = {}) {
  return {
    tagName: tag,
    nodeType: 1,
    parentElement: null,
    innerText: txt,
    getClientRects: () => [{}],
    getBoundingClientRect: () => ({
      width: 100,
      height: 30,
      top: 10,
      bottom: 40,
      left: 10,
      right: 110
    }),
    getAttribute: (k) => attrs[k] || null,
    querySelectorAll: () => [],
    closest: () => null,
    ...attrs
  };
}
async function probe({
  verification = false,
  restricted = false,
  loginOnly = false,
  semantic = false,
  wrongTitle = false,
  action = 'snapshot',
  target = 'https://publisher.example/paper.pdf'
} = {}) {
  const title = 'A study of narrative and rhetoric';
  const paragraphs = [
    element('H1', wrongTitle ? 'Unrelated paper' : title),
    element('H2', 'Introduction'),
    element('P', 'Original discussion of rhetoric. '.repeat(35)),
    element('H2', 'Conclusion'),
    element('P', 'Original concluding evidence.'),
    element('H2', 'References'),
    element('P', 'Another paper, not part of the body.')
  ];
  const article = element('ARTICLE', '', {
    querySelectorAll: (s) =>
      s === 'h1,h2,h3'
        ? paragraphs.filter((p) => p.tagName.startsWith('H'))
        : s === 'p'
          ? paragraphs.filter((p) => p.tagName === 'P')
          : paragraphs
  });
  const body = element(
    'BODY',
    verification
      ? 'Please complete the security verification'
      : restricted || loginOnly
        ? 'You are not currently authenticated.'
        : 'Article page'
  );
  const metadata = {
    citation_title: title,
    citation_pdf_url: 'https://publisher.example/paper.pdf',
    citation_author: 'A. Researcher'
  };
  const map = {
    'main,[role="main"],body': [body],
    '.frc-captcha,.frc-container': verification
      ? [element('DIV', 'Verify')]
      : [],
    'img[alt],[aria-label],h1,h2,[role="alert"]': restricted
      ? [element('IMG', '', { alt: 'restricted access' })]
      : [],
    article: semantic ? [article] : []
  };
  const ctx = {
    URL,
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: () => ({
      display: 'block',
      visibility: 'visible',
      opacity: '1'
    }),
    location: {
      href:
        'https://publisher.example/' + (verification ? 'verify' : 'article/1'),
      hostname: 'publisher.example',
      pathname: verification ? '/verify' : '/article/1'
    },
    document: {
      title: verification ? 'Security verification' : title,
      querySelectorAll: (s) => map[s] || [],
      querySelector: (s) => {
        const m = s.match(/^meta\[name="([^"]+)"/);
        return m && metadata[m[1]] ? { content: metadata[m[1]] } : null;
      }
    }
  };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  return ctx.researchPage(action, { url: target });
}
(async () => {
  assert.equal((await probe({ verification: true })).status, 'needs_user');
  assert.equal(
    (await probe({ verification: true, action: 'follow_link' })).status,
    'needs_user'
  );
  const denied = await probe({ restricted: true, semantic: true });
  assert.equal(denied.status, 'access_denied');
  assert.equal(denied.links.length, 0);
  assert.ok(!denied.candidates[0].sections);
  assert.equal(
    (await probe({ loginOnly: true })).status,
    undefined,
    'a normal sign-in notice alone is not a paywall'
  );
  const body = (await probe({ semantic: true })).candidates[0];
  assert.equal(body.sections.length, 2);
  assert.equal(body.sections.at(-1).text, 'Original concluding evidence.');
  assert.ok(
    !(await probe({ semantic: true, wrongTitle: true })).candidates[0].sections
  );
  assert.equal(
    (await probe({ action: 'follow_link' })).navigate,
    'https://publisher.example/paper.pdf'
  );
  assert.ok(
    (
      await probe({
        action: 'follow_link',
        target: 'https://publisher.example/guessed.pdf'
      })
    ).error
  );
  console.log(
    'PASS: publisher-independent verification, explicit access restriction, semantic article fallback, metadata PDF, unobserved-link rejection'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
