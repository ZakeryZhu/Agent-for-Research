/* exported ZRAChatPresentation */
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
/* Two display-only receipts are absent from the 0.2.2 detail response. Read the
   current task's own saved projection, only after the conversation detail API
   has authorized the task. Never deserialize a LangGraph object or run a model. */
var ZRAChatPresentation = (() => {
  const joinWrites = `FROM writes a JOIN writes m ON m.thread_id=a.thread_id AND m.checkpoint_ns=a.checkpoint_ns
    AND m.checkpoint_id=a.checkpoint_id AND m.task_id=a.task_id
    WHERE a.thread_id=:tid AND a.checkpoint_ns='' AND a.channel='last_answer' AND a.type='msgpack'
    AND m.channel='messages' AND m.type='msgpack' AND length(a.value) BETWEEN 11 AND 1048576`;
  async function read(app, file, fn) {
    if (!/^[A-Za-z0-9-]{8,80}$/.test(app.namespace)) return null;
    const path = [app.home, 'profiles', app.namespace, file].join(
      Zotero.isWin ? '\\' : '/'
    );
    if (!(await IOUtils.exists(path))) return null;
    const { Sqlite } = ChromeUtils.importESModule(
      'resource://gre/modules/Sqlite.sys.mjs'
    );
    const db = await Sqlite.openConnection({
      path,
      readOnly: true,
      sharedMemoryCache: false
    });
    try {
      return await fn(db);
    } finally {
      await db.close();
    }
  }
  function cursor(blob, decoder) {
    const data = Uint8Array.from(blob);
    let offset = 0;
    const integer = (n) => {
      if (offset + n > data.length) throw Error('short header');
      let v = 0;
      while (n--) v = v * 256 + data[offset++];
      return v;
    };
    const next = () => integer(1);
    const strSize = () => {
      const tag = next();
      if ((tag & 0xe0) === 0xa0) return tag & 31;
      if (tag === 0xd9) return integer(1);
      if (tag === 0xda) return integer(2);
      if (tag === 0xdb) return integer(4);
      throw Error('unsupported string');
    };
    const string = () => {
      const size = strSize();
      if (size > data.length - offset) throw Error('incomplete string');
      const text = decoder.decode(data.subarray(offset, offset + size));
      offset += size;
      return text;
    };
    return { integer, next, strSize, string, position: () => offset };
  }
  function contentRange(header, decoder) {
    const b = cursor(header, decoder);
    if (b.next() !== 0x91) return null;
    const ext = b.next(),
      bytes = { 199: 1, 200: 2, 201: 4 }[ext];
    if (!bytes) return null;
    b.integer(bytes);
    if (
      b.next() !== 5 ||
      b.next() !== 0x94 ||
      b.string() !== 'langchain_core.messages.ai' ||
      !['AIMessage', 'AIMessageChunk'].includes(b.string())
    )
      return null;
    const map = b.next();
    if ((map & 0xf0) !== 0x80) return null;
    if (b.string() !== 'content') return null;
    const size = b.strSize();
    return size > 0 && size <= 1048576
      ? { start: b.position() + 1, size }
      : null;
  }
  async function appendedLimits(app, tid) {
    try {
      return await read(app, 'langgraph.sqlite3', async (db) => {
        const decoder = new (Zotero.getMainWindow().TextDecoder)('utf-8', {
          fatal: true
        });
        const rows = await db.execute(
          `SELECT a.checkpoint_id AS cp,a.task_id AS node,a.value AS answer,
          substr(m.value,1,100) AS head ${joinWrites} ORDER BY a.checkpoint_id DESC LIMIT 1`,
          { tid }
        );
        if (!rows.length) return null;
        const r = rows[0],
          range = contentRange(r.getResultByName('head'), decoder);
        if (!range) return null;
        // Extract only the public content string in this terminal AI message.
        // Tool messages, prompts, response metadata and other fields stay unread.
        const rawRows = await db.execute(
          `SELECT substr(m.value,:start,:size) AS text ${joinWrites}
          AND a.checkpoint_id=:cp AND a.task_id=:node LIMIT 1`,
          {
            tid,
            cp: r.getResultByName('cp'),
            node: r.getResultByName('node'),
            ...range
          }
        );
        if (!rawRows.length) return null;
        let raw = decoder.decode(
          Uint8Array.from(rawRows[0].getResultByName('text'))
        );
        if (/^(?:\{|\x60\x60\x60)/.test(raw.trimStart())) {
          raw = JSON.parse(
            raw
              .trim()
              .replace(/^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$/gi, '')
          ).answer;
        }
        const final = cursor(r.getResultByName('answer'), decoder).string();
        if (typeof raw !== 'string' || !raw || !final.startsWith(raw))
          return null;
        const suffix = final.slice(raw.length);
        const match =
          /^\n\n本轮证据边界\n- ([\s\S]*?)(?:\n\n本答复有 \d+ 条已保存发现未明确纳入，覆盖尚待核查。)?$/.exec(
            suffix
          );
        return match ? match[1].split('\n- ') : [];
      });
    } catch {
      return null;
    } // Legacy, busy, or unfamiliar stores retain the full original prose.
  }
  async function pendingPapers(app, tid) {
    try {
      return await read(app, 'sources.sqlite3', async (db) => {
        const rows = await db.execute(
          `SELECT json_extract(item.value,'$.metadata.title') AS title,
          json_extract(item.value,'$.attachment_key') AS key,json_extract(item.value,'$.text_ready') AS text_ready,
          json_extract(item.value,'$.lexical_ready') AS lexical_ready,json_extract(item.value,'$.vector_ready') AS vector_ready
          FROM task_scopes s,json_each(s.snapshot,'$.attachments') item WHERE s.task_id=:tid
          AND (json_extract(item.value,'$.text_ready')=0 OR json_extract(item.value,'$.lexical_ready')=0
               OR json_extract(item.value,'$.vector_ready')=0)`,
          { tid }
        );
        return rows.map((r) => ({
          title: r.getResultByName('title') || r.getResultByName('key'),
          stages: [
            ['text_ready', zraT('正文')],
            ['lexical_ready', zraT('关键词')],
            ['vector_ready', zraT('向量')]
          ]
            .filter(([k]) => r.getResultByName(k) === 0)
            .map(([, v]) => v)
        }));
      });
    } catch {
      return null;
    }
  }
  return { appendedLimits, pendingPapers };
})();
