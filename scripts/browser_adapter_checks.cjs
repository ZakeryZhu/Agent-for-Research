const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  path = require('path');
const source = fs.readFileSync(
  path.join(__dirname, '../browser-extension/adapter.js'),
  'utf8'
);
function element({
  opacity = '1',
  top = 20,
  parent = null,
  text = '安全验证',
  href = ''
} = {}) {
  return {
    nodeType: 1,
    parentElement: parent,
    innerText: text,
    href,
    style: { visibility: 'visible', display: 'block', opacity },
    cloneNode: () => ({
      textContent: text.replace(/ keyboard_arrow_right/g, ''),
      querySelectorAll: () => []
    }),
    getClientRects: () => [{}],
    getBoundingClientRect: () => ({
      top,
      bottom: top + 200,
      left: 20,
      right: 200,
      width: 180,
      height: 200
    }),
    getAttribute: () => null
  };
}
async function probe(gate, entry = null) {
  const context = {
    URL,
    location: {
      href: 'https://www.cnki.net/',
      hostname: 'www.cnki.net',
      pathname: '/'
    },
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: (e) => e.style,
    document: {
      title: '中国知网',
      querySelector: () => null,
      querySelectorAll: (s) =>
        s.includes('#tCaptchaDyMainWrap')
          ? [gate]
          : s === '#highSearch' && entry
            ? [entry]
            : []
    }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  return vm.runInContext("researchPage('search_entry')", context);
}
async function wosProbe(action, page) {
  const summary = element({ text: 'A research paper' }),
    input = element({ text: '' });
  const crumbs = [
    'Smart Search keyboard_arrow_right',
    'Results for rhetoric keyboard_arrow_right',
    'Results for rhetoric keyboard_arrow_right',
    'Results for rhetoric'
  ].map((text) => element({ text }));
  const home = element({
    href: 'https://www.webofscience.com/wos/woscc/smart-search'
  });
  const context = {
    URL,
    location: {
      href:
        'https://www.webofscience.com/wos/woscc/summary/test/relevance/' + page,
      hostname: 'www.webofscience.com',
      pathname: '/wos/woscc/summary/test/relevance/' + page
    },
    innerWidth: 1200,
    innerHeight: 800,
    getComputedStyle: (e) => e.style,
    document: {
      title: 'WoS',
      querySelector: (s) =>
        s === '#snNextPageTop' ? { value: String(page) } : null,
      querySelectorAll: (s) =>
        ({
          '.cdx-breadcrumb__list-item': crumbs,
          '.summary-record': [summary],
          '#composeQuerySmartSearch,[data-ta="search-criteria-input"]': [input],
          'a[href="/wos/woscc/smart-search"]': [home]
        })[s] || []
    }
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  return vm.runInContext(
    `researchPage('${action}',{query:'rhetoric'})`,
    context
  );
}
(async () => {
  let gate = element({ parent: element({ opacity: '0' }) });
  assert.equal((await probe(gate)).status, undefined);
  gate = element({ top: -1000000 });
  assert.equal((await probe(gate)).status, undefined);
  gate = element();
  assert.equal((await probe(gate)).status, 'needs_user');
  gate = element({ parent: element({ opacity: '0' }) });
  assert.equal(
    (
      await probe(
        gate,
        element({ href: 'https://kns.cnki.net/starter/advanced' })
      )
    ).navigate,
    'https://kns.cnki.net/starter/advanced'
  );
  assert.equal((await wosProbe('search', 1)).reuse_results, true);
  assert.equal(
    (await wosProbe('search_entry', 2)).navigate,
    'https://www.webofscience.com/wos/woscc/smart-search'
  );
  console.log(
    'PASS: hidden/offscreen captcha ignored, visible captcha blocks, observed search entry returned'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
