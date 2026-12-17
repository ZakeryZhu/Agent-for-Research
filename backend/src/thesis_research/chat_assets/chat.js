import './i18n.js';
const ZRAI18n = globalThis.ZRAI18n;
ZRAI18n.init(
  localStorage.getItem('zra-ui-language') || 'auto',
  navigator.language
);
var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
const api = '/workspace';
const dateFormat = new Intl.DateTimeFormat(ZRAI18n.locale, {
  year: 'numeric',
  month: 'long',
  day: 'numeric'
});
const timeFormat = new Intl.DateTimeFormat(ZRAI18n.locale, {
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23'
});
const fullTime = new Intl.DateTimeFormat(ZRAI18n.locale, {
  dateStyle: 'full',
  timeStyle: 'medium'
});

function node(tag, className = '', text = '') {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text) el.textContent = text;
  return el;
}
function action(name, label) {
  const el = node('button', '', label);
  el.type = 'button';
  el.dataset.action = name;
  return el;
}
async function request(path, method = 'GET', data) {
  const response = await fetch(api + path, {
    method,
    cache: 'no-store',
    headers: data === undefined ? {} : { 'Content-Type': 'application/json' },
    body: data === undefined ? undefined : JSON.stringify(data)
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(
      typeof error.detail === 'string'
        ? error.detail
        : zraT('请求未成功，请重试。')
    );
  }
  return response.json();
}

export function mount(element) {
  const root = element.matches?.('[data-workspace]')
    ? element
    : element.querySelector('[data-workspace]');
  if (!root || root.dataset.mounted) return;
  root.dataset.mounted = '1';
  root.lang = ZRAI18n.locale;
  ZRAI18n.staticDOM(root);
  const language = root.querySelector('[data-ui-language]');
  language.value = localStorage.getItem('zra-ui-language') || 'auto';
  language.onchange = () => {
    localStorage.setItem('zra-ui-language', language.value);
    root.querySelector('[data-language-note]').hidden = false;
  };
  const $ = (key) => root.querySelector(`[data-${key}]`);
  const history = $('history'),
    scroll = $('scroll'),
    feed = $('messages'),
    input = $('question');
  const send = $('send'),
    model = $('model'),
    quoteButton = root.querySelector('[data-action=quote]');
  const latest = root.querySelector('[data-action=latest]');
  const prefs = JSON.parse(localStorage.getItem('thesis-chat-layout') || '{}');
  const drafts = new Map();
  const views = new Map();
  let cid,
    activeTask,
    stream,
    epoch = 0,
    submitting = false,
    composing = false;
  let follow = true,
    quote = null,
    selection = null,
    renderQueued = false;
  let browserList = [];
  const persist = () =>
    localStorage.setItem('thesis-chat-layout', JSON.stringify(prefs));
  const path = (id) => `/conversations/${encodeURIComponent(id)}`;
  const taskPath = (conversation, id) =>
    `${path(conversation)}/tasks/${encodeURIComponent(id)}`;
  const notice = (text) => {
    $('notice').textContent = zraT(text);
  };
  const handle = (fn) =>
    Promise.resolve()
      .then(fn)
      .catch((err) => notice(err.message));
  const narrow = () => matchMedia('(max-width: 720px)').matches;

  function setLibrary(open) {
    const library = document.querySelector('#workspace-library');
    if (!library) return;
    library.classList.toggle('library-is-open', open);
    root.classList.toggle('library-open', open);
  }

  function layout() {
    root.style.setProperty(
      '--sidebar-width',
      `${Math.min(440, Math.max(200, prefs.width || 278))}px`
    );
    root.classList.toggle('sidebar-closed', !!prefs.closed);
    root.classList.toggle('read-mode', !!prefs.read);
    $('read-button').textContent = prefs.read
      ? zraT('恢复布局')
      : zraT('展开阅读');
    resizeInput();
  }
  function resizeInput() {
    input.style.height = 'auto';
    input.style.height = `${Math.min(Math.max(input.scrollHeight, prefs.inputHeight || 54), innerHeight * 0.34, 320)}px`;
  }
  function renderQuote() {
    $('quote').hidden = !quote;
    $('quote-text').textContent = quote?.text || '';
    resizeInput();
  }
  function updateSend() {
    send.disabled =
      submitting || (!activeTask && (!cid || !input.value.trim()));
    send.title = activeTask ? zraT('停止当前任务') : zraT('发送（Enter）');
    send.setAttribute(
      'aria-label',
      activeTask ? zraT('停止当前任务') : zraT('发送')
    );
    send.firstElementChild.textContent = activeTask ? '■' : '↑';
  }
  function setChatTitle(raw) {
    const title = ZRAI18n.conversationTitle(raw);
    $('title').textContent = title;
    $('title').title = title;
  }
  function paintHistory() {
    history.replaceChildren();
    let day;
    for (const row of browserList) {
      const label = row.updated_at
        ? dateFormat.format(new Date(row.updated_at))
        : zraT('日期未记录');
      if (day !== label) history.append(node('div', 'history-day', label));
      day = label;
      const wrap = node(
        'div',
        `history-row${row.id === cid ? ' selected' : ''}`
      );
      wrap.dataset.conversation = row.id;
      const title = action('open', '');
      const labelText = ZRAI18n.conversationTitle(row.title);
      title.className = 'history-title';
      title.title = labelText;
      title.append(node('span', '', labelText));
      if (row.id === cid) title.setAttribute('aria-current', 'page');
      const more = node('details');
      const summary = node('summary', '', '⋯');
      summary.setAttribute('aria-label', zraT('{0}的操作', labelText));
      summary.title = zraT('会话操作');
      const menu = node('div', 'history-menu');
      menu.append(
        action('rename', zraT('重命名')),
        action('archive', zraT('删除'))
      );
      more.append(summary, menu);
      wrap.append(title, more);
      history.append(wrap);
    }
  }
  async function refreshHistory() {
    const data = await request('/conversations');
    browserList = data.conversations;
    paintHistory();
    if (!model.options.length) {
      for (const name of data.models) model.add(new Option(name, name));
      model.value = data.models.includes(prefs.model)
        ? prefs.model
        : data.default_model;
    }
    return data;
  }
  function messageView(data) {
    const article = node('article', `chat-message ${data.role}`);
    article.dataset.messageId = data.id;
    if (data.quote)
      article.append(node('blockquote', 'message-quote', data.quote.text));
    const body = node('div', 'message-body');
    if (data.role === 'assistant') body.innerHTML = data.html || '';
    else body.textContent = data.text;
    const meta = node('div', 'message-meta');
    if (data.timestamp) {
      const t = new Date(data.timestamp);
      const stamp = node('time', '', timeFormat.format(t));
      stamp.dateTime = data.timestamp;
      stamp.title = fullTime.format(t);
      meta.append(stamp);
    }
    const view = {
      article,
      body,
      data,
      sequence: data.sequence ?? -1,
      timeline: [],
      progressSequence: -1
    };
    if (data.role === 'assistant') {
      if (data.model) meta.append(node('span', '', data.model));
      meta.append(action('copy', zraT('复制')));
      const makePanel = (label, kind) => {
        const details = node('details', 'task-panel');
        details.dataset.panel = kind;
        details.append(node('summary', '', label));
        const content = node('div');
        details.append(content);
        details.addEventListener('toggle', () => {
          if (details.open && data.task_id && kind !== 'progress')
            handle(() => loadDetail(view, kind, content));
        });
        return [details, content];
      };
      if (data.task_id) {
        const [progress, timeline] = makePanel(
          zraT(data.state_text) || zraT('查看过程'),
          'progress'
        );
        view.progress = progress.firstElementChild;
        view.timelineNode = timeline;
        article.append(body, progress, meta);
        const [sources] = makePanel(zraT('来源'), 'sources');
        const [detail] = makePanel(zraT('详情'), 'detail');
        meta.append(sources, detail);
      } else article.append(body, meta);
    } else article.append(body, meta);
    return view;
  }
  function paintMessages(data) {
    feed.replaceChildren();
    views.clear();
    let day;
    for (const message of data.messages) {
      const label =
        message.timestamp && dateFormat.format(new Date(message.timestamp));
      if (label && label !== day) feed.append(node('div', 'chat-date', label));
      day = label || day;
      const view = messageView(message);
      views.set(String(message.id), view);
      feed.append(view.article);
    }
    if (!data.messages.length)
      feed.append(node('div', 'empty-chat', zraT('开始一段新的研究对话')));
    if (data.legacy.length) {
      const list = node('details', 'task-panel');
      list.append(node('summary', '', zraT('会话详情 · 旧任务')));
      for (const task of data.legacy) {
        const row = node('details');
        const content = node('div');
        row.append(node('summary', '', task.question), content);
        row.addEventListener('toggle', () => {
          if (row.open)
            handle(() => loadDetail({ data: task }, 'legacy', content));
        });
        list.append(row);
      }
      feed.append(list);
    }
    if (follow) scroll.scrollTop = scroll.scrollHeight;
  }
  async function openConversation(id, reset = true) {
    const version = ++epoch;
    if (reset && cid) drafts.set(cid, { text: input.value, quote });
    stream?.close();
    stream = null;
    activeTask = null;
    selection = null;
    quoteButton.hidden = true;
    if (reset) {
      cid = undefined;
      follow = true;
      updateSend();
    }
    const data = await request(path(id));
    if (version !== epoch) return;
    cid = id;
    localStorage.setItem('thesis-active-chat', id);
    setChatTitle(data.title);
    if (reset) {
      const draft = drafts.get(id);
      input.value = draft?.text || '';
      quote = draft?.quote || null;
      renderQuote();
    }
    paintHistory();
    paintMessages(data);
    const running = data.messages.find(
      (m) => m.role === 'assistant' && m.status === 'running'
    );
    if (running) listen(id, running.task_id, running.id);
    updateSend();
  }
  function followLatest() {
    follow = true;
    scroll.scrollTop = scroll.scrollHeight;
    latest.hidden = true;
  }
  function selectionActive() {
    const sel = document.getSelection();
    return !!(sel && !sel.isCollapsed && root.contains(sel.anchorNode));
  }
  function applyBody(view, data) {
    view.data = { ...view.data, ...data };
    view.body.innerHTML = data.html || '';
    if (follow) scroll.scrollTop = scroll.scrollHeight;
  }
  function schedulePaint() {
    if (renderQueued || selectionActive()) return;
    renderQueued = true;
    requestAnimationFrame(() => {
      renderQueued = false;
      if (selectionActive()) return;
      for (const view of views.values()) {
        if (!view.pending) continue;
        const data = view.pending;
        view.pending = null;
        applyBody(view, data);
        if (!view.firstShown && data.type === 'answer_delta' && data.text) {
          view.firstShown = true;
          root.dispatchEvent(
            new CustomEvent('thesis:first-text', {
              bubbles: true,
              detail: {
                conversation_id: cid,
                task_id: view.data.task_id,
                at: performance.timeOrigin + performance.now()
              }
            })
          );
        }
      }
      latest.hidden = follow;
    });
  }
  function listen(id, task, message) {
    stream?.close();
    activeTask = task;
    updateSend();
    const connection = new EventSource(`${api}${taskPath(id, task)}/events`);
    stream = connection;
    connection.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (
        cid !== id ||
        stream !== connection ||
        data.conversation_id !== id ||
        data.task_id !== task ||
        data.message_id !== message
      )
        return;
      const view = views.get(String(message));
      if (!view) return;
      if (data.type === 'progress') {
        if (data.sequence <= view.progressSequence) return;
        view.progressSequence = data.sequence;
        const notice = zraT(data.text);
        view.progress.textContent = notice;
        view.timeline.push(data);
        view.timelineNode.append(
          node(
            'div',
            '',
            `${data.at ? timeFormat.format(new Date(data.at)) + ' · ' : ''}${notice}`
          )
        );
        root.dispatchEvent(
          new CustomEvent('thesis:progress', { bubbles: true, detail: data })
        );
        return;
      }
      if (data.type === 'answer_delta') {
        if (data.sequence <= view.sequence) return;
        view.sequence = data.sequence;
        view.pending = data;
        schedulePaint();
        return;
      }
      if (data.type === 'sources') {
        view.detail = null;
        return;
      }
      if (!['completed', 'stopped', 'error'].includes(data.type)) return;
      connection.close();
      stream = null;
      activeTask = null;
      updateSend();
      view.pending = data.message;
      view.progress.textContent = zraT(
        '{0} · 查看过程',
        zraT(data.message.state_text)
      );
      view.detail = null;
      notice('');
      schedulePaint();
      for (const panel of view.article.querySelectorAll(
        'details.task-panel[open]'
      )) {
        if (panel.dataset.panel !== 'progress')
          handle(() =>
            loadDetail(view, panel.dataset.panel, panel.lastElementChild)
          );
      }
      refreshHistory().catch(() => {});
      root.dispatchEvent(
        new CustomEvent('thesis:finished', { bubbles: true, detail: data })
      );
    };
    connection.onerror = () => {
      if (cid === id && stream === connection)
        notice(zraT('连接中断，正在恢复已保存的回答…'));
    };
  }
  async function loadDetail(view, kind, content) {
    const id = cid,
      task = view.data.task_id;
    if (!id || !task) return;
    content.replaceChildren(node('span', '', zraT('读取中…')));
    const data = await request(taskPath(id, task));
    if (cid !== id || !content.isConnected) return;
    content.replaceChildren();
    if (kind === 'sources') {
      if (!data.references.length)
        content.append(node('p', '', zraT('本次暂无可核查来源。')));
      if (data.unresolved_citations)
        content.append(
          node('p', '', zraT('部分引用编号无法对应到已核验的文献片段。'))
        );
      data.references.forEach((ref, index) => {
        const card = node('section', 'source-card');
        const title = node('strong', '', `〔${index + 1}〕${ref.short}`);
        title.title = ref.name;
        card.append(
          title,
          node(
            'p',
            '',
            ref.pages.length
              ? zraT('PDF 第 {0} 页', ref.pages.join('、'))
              : zraT('PDF 页码未定位')
          ),
          node('p', '', ref.excerpt)
        );
        if (ref.pdf) {
          const link = node('a', '', zraT('打开原 PDF'));
          link.href = `${api}${taskPath(id, task)}/pdf/${encodeURIComponent(ref.chunk_id)}${ref.pages[0] ? '#page=' + ref.pages[0] : ''}`;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          card.append(link);
        }
        content.append(card);
      });
    } else {
      if (kind === 'legacy') content.append(node('p', '', data.legacy_answer));
      const duration =
        data.elapsed == null
          ? zraT('耗时未记录')
          : zraT('{0} 秒', data.elapsed.toFixed(1));
      content.append(
        node(
          'p',
          '',
          `${data.model || zraT('模型未记录')} · ${duration} · ${data.status} · ${data.end_reason || zraT('进行中')}`
        )
      );
      content.append(
        node(
          'p',
          '',
          zraT(
            '实际 Token 输入 {0} / 输出 {1}{2}',
            data.input_tokens,
            data.output_tokens,
            data.estimated_tokens
              ? zraT(
                  ' · 另有 {0} Token 用量未知，按估算计入预算',
                  data.estimated_tokens
                )
              : ''
          )
        )
      );
      if (data.prompt_cache) {
        const cache = node('section', 'cache-usage');
        const format = new Intl.NumberFormat('zh-CN');
        const rowText = (name, row) => {
          const known = row.hit_tokens + row.miss_tokens;
          const rate = known
            ? ((100 * row.hit_tokens) / known).toFixed(1) + '%'
            : row.known_calls
              ? zraT('无输入')
              : zraT('未记录');
          const pieces = [`${name} · ${rate}`];
          if (row.known_calls)
            pieces.push(
              zraT(
                '命中 {0} / 未命中 {1} Token',
                format.format(row.hit_tokens),
                format.format(row.miss_tokens)
              )
            );
          if (row.unclassified_tokens)
            pieces.push(
              zraT(
                '{0} 输入 Token 缺少缓存数据',
                format.format(row.unclassified_tokens)
              )
            );
          if (row.unknown_input_calls)
            pieces.push(zraT('{0} 次输入用量未知', row.unknown_input_calls));
          return pieces.join(' · ');
        };
        cache.append(
          node('strong', '', zraT('输入缓存命中率')),
          node('p', '', rowText(zraT('本轮合计'), data.prompt_cache.total))
        );
        const groups = node('ul');
        for (const [name, row] of Object.entries(data.prompt_cache.groups))
          groups.append(node('li', '', rowText(name, row)));
        if (groups.childElementCount) cache.append(groups);
        if (data.accounting_pending)
          cache.append(node('p', '', zraT('收尾用量仍在更新…')));
        content.append(cache);
      }
      const timeList = node('ol');
      for (const item of data.timeline)
        timeList.append(
          node(
            'li',
            '',
            `${item.at ? timeFormat.format(new Date(item.at)) + ' · ' : ''}${zraT(item.text)}`
          )
        );
      content.append(timeList);
      const diagnostics = node('details');
      diagnostics.append(
        node('summary', '', zraT('完整执行日志')),
        node('pre', '', data.log),
        node('pre', '', ZRAI18n.diagnostic(data.diagnostics))
      );
      content.append(diagnostics);
      if (data.accounting_pending)
        setTimeout(() => {
          if (
            cid === id &&
            diagnostics.isConnected &&
            content.parentElement.open
          )
            handle(() => loadDetail(view, kind, content));
        }, 1000);
    }
  }
  async function submit() {
    const id = cid;
    if (!id || submitting || composing) return;
    if (activeTask) {
      await request(taskPath(id, activeTask) + '/stop', 'POST', {});
      notice(zraT('正在停止当前任务…'));
      return;
    }
    const question = input.value.trim();
    if (!question) return;
    submitting = true;
    updateSend();
    notice('');
    const currentQuote = quote;
    const requestId = crypto.randomUUID();
    try {
      await request(path(id) + '/tasks', 'POST', {
        question,
        quote: currentQuote,
        model: model.value,
        request_id: requestId
      });
      if (cid !== id) {
        drafts.delete(id);
        return;
      }
      if (input.value.trim() === question) input.value = '';
      if (quote === currentQuote) quote = null;
      renderQuote();
      follow = true;
      await openConversation(id, false);
      await refreshHistory();
    } finally {
      submitting = false;
      updateSend();
    }
  }
  $('composer').addEventListener('submit', (event) => {
    event.preventDefault();
    handle(submit);
  });
  input.addEventListener('compositionstart', () => {
    composing = true;
  });
  input.addEventListener('compositionend', () => {
    composing = false;
  });
  input.addEventListener('input', () => {
    resizeInput();
    updateSend();
  });
  input.addEventListener('keydown', (event) => {
    if (
      event.key !== 'Enter' ||
      event.shiftKey ||
      event.isComposing ||
      event.keyCode === 229 ||
      composing
    )
      return;
    event.preventDefault();
    if (!activeTask && !event.repeat) handle(submit);
  });
  model.addEventListener('change', () => {
    prefs.model = model.value;
    persist();
  });
  scroll.addEventListener(
    'scroll',
    () => {
      follow =
        !selectionActive() &&
        scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 55;
      latest.hidden = follow;
    },
    { passive: true }
  );
  document.addEventListener('selectionchange', () => {
    if (!root.isConnected) return;
    const sel = document.getSelection();
    const text = sel?.toString().trim();
    const parent = (n) =>
      n?.nodeType === Node.TEXT_NODE ? n.parentElement : n;
    const a = parent(sel?.anchorNode)?.closest?.('.message-body');
    const b = parent(sel?.focusNode)?.closest?.('.message-body');
    selection = null;
    quoteButton.hidden = true;
    if (!text || !a || a !== b || !root.contains(a) || !sel.rangeCount) {
      schedulePaint();
      return;
    }
    follow = false;
    latest.hidden = false;
    if (text.length > 2000) return;
    selection = {
      conversation_id: cid,
      source_message_id: Number(
        a.closest('[data-message-id]').dataset.messageId
      ),
      text
    };
    const box = sel.getRangeAt(0).getBoundingClientRect();
    if (box.bottom < 0 || box.top > innerHeight) return;
    quoteButton.style.left = `${Math.max(8, Math.min(box.left, innerWidth - 105))}px`;
    quoteButton.style.top = `${Math.max(7, box.top - 34)}px`;
    quoteButton.hidden = false;
  });
  quoteButton.addEventListener('pointerdown', (event) =>
    event.preventDefault()
  );
  scroll.addEventListener(
    'scroll',
    () => {
      quoteButton.hidden = true;
    },
    { passive: true }
  );
  root.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const id = button.closest('[data-conversation]')?.dataset.conversation;
    handle(async () => {
      switch (button.dataset.action) {
        case 'toggle-sidebar':
          if (narrow()) root.classList.toggle('mobile-sidebar');
          else if (prefs.read) {
            prefs.read = false;
            prefs.closed = false;
          } else prefs.closed = !prefs.closed;
          layout();
          persist();
          break;
        case 'read-mode':
          prefs.read = !prefs.read;
          root.classList.remove('mobile-sidebar');
          layout();
          persist();
          break;
        case 'new': {
          const created = await request('/conversations', 'POST', {});
          await openConversation(created.id);
          await refreshHistory();
          input.focus();
          break;
        }
        case 'open':
          if (id !== cid) await openConversation(id);
          root.classList.remove('mobile-sidebar');
          break;
        case 'rename': {
          const initial = ZRAI18n.conversationTitle(
            browserList.find((x) => x.id === id)?.title
          );
          const title = prompt(zraT('会话名称'), initial)?.trim();
          if (title && title !== initial) {
            await request(path(id), 'PATCH', { title });
            if (id === cid) setChatTitle(title);
            await refreshHistory();
          }
          break;
        }
        case 'archive':
          if (confirm(zraT('从会话栏删除这段聊天？研究任务记录会保留。'))) {
            await request(path(id), 'DELETE');
            const data = await refreshHistory();
            if (id === cid)
              await openConversation(
                data.conversations[0]?.id ||
                  (await request('/conversations', 'POST', {})).id
              );
            await refreshHistory();
          }
          break;
        case 'latest':
          document.getSelection()?.removeAllRanges();
          followLatest();
          schedulePaint();
          break;
        case 'quote':
          if (selection?.conversation_id === cid) {
            quote = selection;
            renderQuote();
            document.getSelection()?.removeAllRanges();
            quoteButton.hidden = true;
            input.focus();
          }
          break;
        case 'unquote':
          quote = null;
          renderQuote();
          input.focus();
          break;
        case 'copy':
          await navigator.clipboard.writeText(
            button
              .closest('article')
              .querySelector('.message-body')
              .innerText.trim()
          );
          break;
        case 'library':
          setLibrary(true);
          break;
        case 'settings':
          $('settings').showModal();
          break;
        case 'close-dialog':
          button.closest('dialog').close();
          break;
        case 'reset-layout':
          Object.assign(prefs, {
            width: 278,
            closed: false,
            read: false,
            inputHeight: 54
          });
          layout();
          persist();
          break;
      }
    });
  });
  for (const grip of root.querySelectorAll('[data-resize]')) {
    const sidebar = grip.dataset.resize === 'sidebar';
    let startY, startHeight;
    const change = (value) => {
      if (sidebar) prefs.width = value;
      else prefs.inputHeight = Math.max(54, Math.min(320, value));
      layout();
      persist();
    };
    grip.addEventListener('pointerdown', (event) => {
      startY = event.clientY;
      startHeight = input.offsetHeight;
      grip.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    grip.addEventListener('pointermove', (event) => {
      if (grip.hasPointerCapture(event.pointerId))
        change(sidebar ? event.clientX : startHeight + startY - event.clientY);
    });
    grip.addEventListener('keydown', (event) => {
      if (
        !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)
      )
        return;
      event.preventDefault();
      change(
        (sidebar ? prefs.width || 278 : input.offsetHeight) +
          (['ArrowUp', 'ArrowRight'].includes(event.key) ? 15 : -15)
      );
    });
  }
  document.addEventListener('click', (event) => {
    if (!root.isConnected) return;
    if (event.target.id === 'close-library') setLibrary(false);
    if (event.target.id === 'open-library-assets')
      handle(async () => {
        const docs = await request('/library');
        const picker = $('asset-document');
        picker.replaceChildren(new Option(zraT('请选择文献'), ''));
        for (const doc of docs) picker.add(new Option(doc.name, doc.id));
        $('asset-choice').replaceChildren();
        $('asset-content').replaceChildren();
        $('assets').showModal();
      });
  });
  $('asset-document').addEventListener('change', () =>
    handle(async () => {
      const id = $('asset-document').value;
      const picker = $('asset-choice');
      picker.replaceChildren(new Option(zraT('请选择图表'), ''));
      $('asset-content').replaceChildren();
      if (!id) return;
      const data = await request(`/library/${encodeURIComponent(id)}/assets`);
      if (id !== $('asset-document').value) return;
      for (const kind of ['tables', 'images'])
        for (const row of data[kind]) {
          const asset = row.table_id || row.image_id;
          picker.add(
            new Option(
              zraT(
                '{0} · PDF 页 {1}',
                row.caption || asset,
                row.pages?.join('、') || zraT('未标注')
              ),
              `${kind}/${asset}`
            )
          );
        }
    })
  );
  $('asset-choice').addEventListener('change', () =>
    handle(async () => {
      const value = $('asset-choice').value,
        box = $('asset-content');
      box.replaceChildren();
      if (!value) return;
      const [kind, id] = value.split('/');
      const url = `/library/${kind}/${encodeURIComponent(id)}`;
      if (kind === 'tables') {
        const table = await request(url);
        if (value === $('asset-choice').value) box.innerHTML = table.html;
      } else {
        const img = node('img');
        img.alt = $('asset-choice').selectedOptions[0].textContent;
        img.addEventListener('error', () => {
          if (value === $('asset-choice').value)
            box.textContent = zraT('已提取的图片文件不可用。');
        });
        img.src = api + url;
        box.append(img);
      }
    })
  );
  layout();
  updateSend();
  handle(async () => {
    const data = await refreshHistory();
    const previous = localStorage.getItem('thesis-active-chat');
    const id =
      data.conversations.find((c) => c.id === previous)?.id ||
      data.conversations[0]?.id ||
      (await request('/conversations', 'POST', {})).id;
    await openConversation(id);
    await refreshHistory();
  });
}
