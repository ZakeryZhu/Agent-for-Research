// PDF transport regression: document-origin bytes, bounded native chunks, no credential export.
const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict'),
  crypto = require('crypto');
const source = fs.readFileSync(
  require('path').join(__dirname, '../browser-extension/background.js'),
  'utf8'
);
const start = source.search(/\bconst\s+pdfFiles\s*=/);
const end = source.search(/\bconst\s+ready\s*=/);
assert(start >= 0 && end > start, 'PDF transport section must be present');
const code = source.slice(start, end);
let backgroundRequests = 0,
  inlineRequests = 0,
  cancelled = false;
const pdf = Buffer.from('%PDF-1.7\nVerified PDF bytes');
const context = {
  Map,
  Uint8Array,
  URL,
  crypto,
  AbortController,
  atob,
  btoa,
  setTimeout: () => 0,
  clearTimeout() {},
  setInterval: () => 0,
  clearInterval() {},
  validURL: (s) => new URL(s),
  permitted: async () => true,
  active: () => !cancelled,
  checkCommand: () => {
    if (cancelled) throw Error('cancelled');
  },
  readingTabs: new Map([[1, 2]]),
  openReading: async () => ({
    kind: 'navigation',
    url: 'https://publisher.example/reader'
  }),
  page: async (tab, action, _payload) => {
    inlineRequests++;
    assert.equal(tab, 2);
    assert.equal(action, 'fetch_pdf');
    return { pdf_base64: pdf.toString('base64'), size: pdf.length };
  },
  fetch: async () => {
    backgroundRequests++;
    throw Error('extension-origin request is blocked');
  }
};
vm.createContext(context);
vm.runInContext(code, context);
(async () => {
  const command = {
    action: 'read_pdf',
    tab_id: 1,
    lease_id: 'lease',
    url: 'https://publisher.example/paper.pdf',
    from_url: 'https://publisher.example/reader',
    deadline: Date.now() + 10000
  };
  const result = await context.pdfCommand(command);
  assert.equal(result.status, 'pdf_ready');
  assert.equal(result.size, pdf.length);
  assert.equal(inlineRequests, 1);
  assert.equal(backgroundRequests, 0);
  const part = await context.pdfCommand({
    ...command,
    action: 'pdf_chunk',
    ticket: result.ticket,
    offset: 0
  });
  assert.equal(Buffer.from(part.data, 'base64').toString(), pdf.toString());
  await assert.rejects(() =>
    context.pdfCommand({
      ...command,
      action: 'pdf_chunk',
      lease_id: 'other',
      ticket: result.ticket,
      offset: 0
    })
  );
  await context.pdfCommand({
    ...command,
    action: 'pdf_release',
    ticket: result.ticket
  });
  await assert.rejects(() =>
    context.pdfCommand({
      ...command,
      action: 'pdf_chunk',
      ticket: result.ticket,
      offset: 0
    })
  );
  cancelled = true;
  await assert.rejects(() => context.pdfCommand(command), /cancelled/);
  console.log(
    'PASS: same-origin PDF transport, chunk integrity, lease isolation, release and cancelled result rejection'
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
