/* Regression cases for the Zotero 8–11 adapters. No library, network or model required. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const plugin = path.resolve(__dirname, '../plugin');
const frame = {};
const context = vm.createContext({
  Components: {
    utils: {
      cloneInto(value, target) {
        assert.equal(target, frame);
        return JSON.parse(JSON.stringify(value));
      }
    }
  }
});
for (const file of ['controller.js', 'chat-view.js', 'screenshot.js']) {
  vm.runInContext(fs.readFileSync(path.join(plugin, file), 'utf8'), context, {
    filename: file
  });
}
const { ZRA, ZRAChatView, ZRAShots } = context;
function checkCollections() {
  const one = { id: 9 },
    two = { id: 13 };
  const unloaded = {
    collectionsView: null,
    getSelectedCollections() {
      throw Error('Tried to read the missing library view');
    },
    getSelectedCollection() {
      throw Error('Tried the single-collection fallback without a tree');
    }
  };
  context.Zotero = {
    Collections: { getLoaded: () => [one, two, { id: 14, deleted: true }] }
  };
  const tabs = {
    getUnloadedLibraryTabData() {
      return {
        state: { collections: ['C13', 'L1', 'C14', 'S9', 'C404', 'C9'] }
      };
    }
  };
  assert.deepEqual(Array.from(ZRA.selectedCollections(unloaded, tabs)), [
    two,
    one
  ]);
  assert.equal(ZRA.selectedCollections(unloaded, {}).length, 0);
  assert.equal(
    ZRA.selectedCollections(unloaded, { getUnloadedLibraryTabData: () => null })
      .length,
    0
  );
  assert.equal(
    ZRA.selectedCollections({ ...unloaded, collectionsView: false }).length,
    0
  );
  assert.equal(ZRA.selectedCollections(null, tabs).length, 0);
  assert.equal(
    ZRA.selectedCollections(
      { ...unloaded, collectionsView: {}, getSelectedCollections: () => [] },
      tabs
    ).length,
    0
  );
  const old = {
    getSelectedCollection() {
      return one;
    }
  };
  assert.equal(ZRA.selectedCollections(old)[0], one);
  assert.equal(
    ZRA.selectedCollections({ getSelectedCollection: () => false }).length,
    0
  );
  assert.equal(
    ZRA.selectedCollections({ getSelectedCollection: () => null }).length,
    0
  );
  const modern = {
    getSelectedCollection() {
      throw Error('Unexpected fallback');
    },
    getSelectedCollections() {
      return [one, two];
    }
  };
  assert.deepEqual(ZRA.selectedCollections(modern), [one, two]);
  assert.deepEqual(
    ZRA.selectedCollections({ ...modern, getSelectedCollections: () => [] }),
    []
  );
}
async function checkCropping() {
  const rect = [10, 40, 75, 82];
  const old = {
    _renderAnnotationImage(image) {
      assert.equal(this, old);
      assert.deepEqual(image, {
        type: 'image',
        position: { pageIndex: 2, rects: [rect] }
      });
      return 'legacy-crop';
    }
  };
  const modern = {
    _renderAnnotationImage() {
      throw Error('Unexpected fallback');
    },
    renderRegionCrops(index, rects) {
      assert.equal(this, modern);
      assert.equal(index, 2);
      assert.deepEqual(rects, [rect]);
      return ['crop'];
    }
  };
  const view = (_pdfRenderer) => ({
    _pdfRenderer,
    _iframeWindow: { PDFViewerApplication: {} }
  });
  const primary = view(old),
    secondary = view(modern);
  const reader = {
    _iframeWindow: frame,
    _internalReader: {
      _lastView: primary,
      _primaryView: primary,
      _secondaryView: secondary
    }
  };
  const list = ZRAShots.views(reader);
  assert.equal(list.length, 2);
  assert.equal(
    await ZRAShots.renderCrop(reader, primary, 2, rect),
    'legacy-crop'
  );
  assert.equal(await ZRAShots.renderCrop(reader, secondary, 2, rect), 'crop');
  assert.equal(
    ZRAShots.views({ _internalReader: { _primaryView: view({}) } }).length,
    0
  );
}
function checkPages() {
  const v = Object.create(ZRAChatView.prototype);
  const source = { pages: [4, 5], origins: [{ attachment_key: 'TEST' }] };
  const ref = { pages: [4, 5], zotero: source, printed_pages: ['1', '2'] };
  const siblings = [];
  const link = (before, after = '', chunk = 'x', number = '2') => ({
    dataset: { citationChunk: chunk, citationNumber: number },
    parentElement: {},
    closest: (selector) =>
      selector === '.zra-body' ? { querySelectorAll: () => siblings } : null,
    ownerDocument: {
      createRange: () => ({
        selectNodeContents() {},
        setEndBefore() {
          this.value = before;
        },
        setStartAfter() {
          this.value = after;
        },
        toString() {
          return this.value;
        }
      })
    }
  });
  const dest = (anchor) => v.citationSource(ref, anchor);
  assert.equal(dest(null), source);
  assert.equal(dest(link('第2页')).pages[0], 5);
  assert.equal(dest(link('原文物理页 2')).pages[0], 5);
  assert.equal(dest(link('原文页 2')).pages[0], 5);
  assert.equal(dest(link('A 第1页；B', '（第 2 页）')).pages[0], 5);
  assert.equal(dest(link('See p. 2')).pages[0], 5);
  assert.equal(dest(link('第 99 页')), source);
  assert.equal(dest(link('第1页和第2页')), source);
  assert.equal(dest(link('第 2 页。其他结论')), source);
  assert.equal(
    v.citationSource({ zotero: source }, link('page 5')).pages[0],
    5
  );
  assert.equal(
    v.citationSource({ ...ref, printed_pages: ['2', '2'] }, link('第2页')),
    source
  );
  siblings.push(link('第2页', '', 'different'), link('第2页', '', 'x', '1'));
  assert.equal(dest(link('repeated')), source);
  siblings.push(link('第2页'));
  assert.equal(dest(link('repeated')).pages[0], 5);
  siblings.push(link('第1页'));
  assert.equal(dest(link('conflicting')), source);
  assert.deepEqual(source.pages, [4, 5]);
  assert.equal(dest(link('第2页')).origins, source.origins);
}
function checkPinnedCard() {
  const v = Object.create(ZRAChatView.prototype);
  const link = { top: 90, bottom: 106 };
  v.feed = { getBoundingClientRect: () => ({ top: 80, bottom: 200 }) };
  v.citationAnchor = { isConnected: true, getBoundingClientRect: () => link };
  v.positionCitation = () => 'visible';
  v.closeCitation = () => {
    v.closed = true;
  };
  v.citationPinned = true;
  assert.equal(v.onCitationScroll(), 'visible');
  link.top = 190;
  link.bottom = 201;
  assert.equal(v.onCitationScroll(), 'visible');
  link.top = 211;
  link.bottom = 221;
  v.onCitationScroll();
  assert.equal(v.closed, true);
  v.closed = false;
  link.top = 92;
  link.bottom = 103;
  v.citationPinned = false;
  v.onCitationScroll();
  assert.equal(v.closed, true);
  v.closed = false;
  v.citationPinned = true;
  v.citationAnchor.isConnected = false;
  v.onCitationScroll();
  assert.equal(v.closed, true);
}
async function checkSpanningCitations() {
  const v = Object.create(ZRAChatView.prototype);
  const before = [
    'A 增幅 17.4（原文第3页）',
    '，B 增幅 9.1（原文第2页）',
    '。'
  ];
  const anchors = [];
  const block = { querySelectorAll: () => anchors };
  const doc = {
    createRange() {
      let start, end;
      return {
        selectNodeContents() {
          start = 0;
          end = before.length;
        },
        setStartAfter(a) {
          start = anchors.indexOf(a) + 1;
        },
        setEndBefore(a) {
          end = anchors.indexOf(a) + 1;
        },
        toString() {
          return before.slice(start, end).join('');
        }
      };
    }
  };
  for (const id of ['a', 'b'])
    anchors.push({
      parentElement: block,
      ownerDocument: doc,
      dataset: { citationChunk: id, citationNumber: id },
      closest: () => block
    });
  const source = { pages: [1, 2], origins: [{ available: true }] };
  const ref = { pages: source.pages, zotero: source };
  assert.equal(v.citationPageLabel(anchors[0]), '3');
  assert.equal(v.citationSource(ref, anchors[1]).pages[0], 2);
  before[0] = 'A 的增幅为 17.4，B 为 9.1。A 高 8.3';
  before[1] = '';
  const hints = v.citationSource(ref, anchors[1]).pageEvidence;
  assert(hints.includes('9.1'));
  const data = ['Baseline 19.1, 9.11', 'B increased by 9.1 percentage points.'];
  const pdfDocument = {
    numPages: 2,
    async getPageData({ pageIndex }) {
      return { chars: Array.from(data[pageIndex], (u) => ({ u })) };
    }
  };
  frame.PDFViewerApplication = { pdfDocument };
  const view = { _iframeWindow: frame };
  const reader = { _internalReader: { _primaryView: view } };
  const resolve = (values) => ZRA.evidencePage(reader, source.pages, values);
  assert.equal(await resolve(hints), 2);
  assert.equal(await resolve(['9.1 percentage points']), 2);
  assert.equal(await resolve(['19.1', '9.1']), null);
  assert.equal(await resolve(['7.1']), null);
  data[0] = 'another 9.1';
  assert.equal(await resolve(hints), null);
  data[0] = '';
  assert.equal(await resolve(hints), null);
  assert.deepEqual(source.pages, [1, 2]);
}
async function run() {
  checkPinnedCard();
  checkCollections();
  await checkCropping();
  checkPages();
  await checkSpanningCitations();
  console.log('Zotero collection, PDF crop and citation regressions passed.');
}
run().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
