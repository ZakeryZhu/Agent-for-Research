/* This function runs in an isolated world. It never reads cookies, passwords,
   storage, hidden login fields, or arbitrary scripts supplied by an LLM. */
async function researchPage(action, payload = {}) {
  const current = () => {
    if (payload.__expiresAt && Date.now() >= payload.__expiresAt)
      throw Error('网页操作已过期，未继续提交检索');
  };
  current();
  const visible = (e) => {
    if (!e || !e.getClientRects().length) return false;
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (
        s.visibility === 'hidden' ||
        s.display === 'none' ||
        s.opacity === '0'
      )
        return false;
    }
    return true;
  };
  const onScreen = (e) => {
    if (!visible(e)) return false;
    const r = e.getBoundingClientRect();
    return (
      r.width > 0 &&
      r.height > 0 &&
      r.bottom > 0 &&
      r.right > 0 &&
      r.top < innerHeight &&
      r.left < innerWidth
    );
  };
  const all = (selector, root = document) =>
    Array.from(root.querySelectorAll(selector));
  const text = (e) => (e?.innerText || '').replace(/\s+/g, ' ').trim();
  const first = (selector) => all(selector).find(visible);
  const isNext = (e) =>
    e.getAttribute('rel')?.split(/\s+/).includes('next') ||
    [
      text(e),
      e.getAttribute('aria-label'),
      e.getAttribute('title'),
      ...all('img[alt],[aria-label],svg title', e).map(
        (n) => n.getAttribute('alt') || n.getAttribute('aria-label') || text(n)
      )
    ].some((label) =>
      /^(?:next(?: page)?|下一页)$/i.test(String(label || '').trim())
    );
  const meta = (name) =>
    (
      document.querySelector(
        'meta[name="' + name + '"],meta[property="' + name + '"]'
      ) ||
      all('meta[name],meta[property]').find(
        (e) =>
          (
            e.getAttribute('name') ||
            e.getAttribute('property') ||
            ''
          ).toLowerCase() === name.toLowerCase()
      )
    )?.content?.trim() || '';
  const year = (s) =>
    (String(s || '').match(/\b(?:18|19|20)\d{2}\b/) || [])[0] || null;
  const cnkiAuthor = (e) =>
    text(e)
      .replace(/\s*\d+(?:\s*[,，]\s*\d+)*\s*$/, '')
      .trim();
  const url = location.href,
    host = location.hostname;
  const publicLink = (value) => {
    try {
      if (typeof value !== 'string' || !value.trim()) return '';
      const u = new URL(value, url);
      // WoS gateway URLs can embed a session ID and HMAC. Expose the public
      // DOI/destination instead, without forwarding the browser's session URL.
      if (
        u.hostname.endsWith('webofscience.com') &&
        u.pathname === '/api/gateway'
      ) {
        if (u.searchParams.get('KeyAID'))
          return 'https://doi.org/' + u.searchParams.get('KeyAID');
        if (u.searchParams.get('DestURL'))
          return publicLink(u.searchParams.get('DestURL'));
        return '';
      }
      // Keep signed library resolver values inside the page. The stable record
      // ID is enough to re-find and click its current, freshly rendered link.
      if (
        u.hostname === 'lib.hust.edu.cn' &&
        u.pathname === '/down' &&
        /^\d+$/.test(u.searchParams.get('id') || '')
      )
        u.searchParams.delete('key');
      if (
        Array.from(u.searchParams.keys()).some((k) =>
          /^(?:token|access_token|session|sid|srcappsid|hmac|authorization)$/i.test(
            k
          )
        )
      )
        return '';
      u.searchParams.delete('captchaId');
      return u.protocol === 'https:' ? u.href : '';
    } catch (_) {
      return '';
    }
  };
  const recordDOI = () => {
    const declared =
      meta('citation_title') || meta('dc.Title')
        ? meta('citation_doi') ||
          meta('publication_doi') ||
          meta('dc.Identifier').replace(/^doi:/i, '')
        : '';
    const value =
      declared ||
      (/(^|\.)scopus\.com$/.test(host) &&
      first('[data-testid="publication-titles"]')
        ? text(first('[data-testid="publication-doi"]')).replace(
            /^DOI:\s*/i,
            ''
          )
        : '');
    return /^10\.\d{4,9}\/[^\s]+$/i.test(value) ? value : '';
  };
  const doiURL = () => (recordDOI() ? 'https://doi.org/' + recordDOI() : '');
  const libraryReading = (a) => {
    try {
      const u = new URL(a.href);
      return (
        host === 'lib.hust.edu.cn' &&
        /^\/asset\/detail\/\d+\/\d+$/.test(location.pathname) &&
        u.hostname === host &&
        u.pathname === '/down' &&
        u.searchParams.get('id') === location.pathname.split('/').at(-1)
      );
    } catch (_) {
      return false;
    }
  };
  const links = () =>
    [
      ...all('a[href]')
        .filter(visible)
        .map((a) => ({
          url: publicLink(a.href),
          text: (libraryReading(a) ? '电子馆藏：' : '') + text(a).slice(0, 160)
        })),
      ...(doiURL() ? [{ url: doiURL(), text: 'DOI' }] : []),
      ...(meta('citation_title') && meta('citation_pdf_url')
        ? [{ url: publicLink(meta('citation_pdf_url')), text: 'PDF' }]
        : [])
    ]
      .filter(
        (a) =>
          a.url.startsWith('https:') &&
          a.text &&
          !/注销|退出登录|退出登入|登出|删除|购物车|购买|支付|sign out|log ?out|purchase|checkout/i.test(
            a.text
          )
      )
      .filter((a, i, ar) => ar.findIndex((b) => b.url === a.url) === i)
      .slice(0, 300);
  // Hidden captcha widgets and an ordinary personal sign-in link are not blocks.
  const gate = all(
    'iframe[src*="captcha"],iframe[src*="recaptcha"],iframe[src*="hcaptcha"],.geetest_panel,.yidun_modal,.verifybox,#tCaptchaDyMainWrap,#tCaptchaDyContent,.tencent-captcha-dy__content,.frc-captcha,.frc-container,[role="dialog"]'
  ).find(
    (e) =>
      onScreen(e) &&
      (/captcha|recaptcha|hcaptcha/i.test(e.getAttribute('src') || '') ||
        /验证码|安全验证|拖动.*拼图|verify you are|checking your browser/i.test(
          text(e)
        ))
  );
  const challenge = first('main,[role="main"],body');
  const challengeText = text(challenge);
  const verificationRoute = /\/(?:verify|captcha|challenge)(?:\/|$)/i.test(
    location.pathname
  );
  const verificationPrompt =
    /安全验证|人机验证|verify (?:that )?you are (?:human|not a robot)|verifying (?:that )?you are human|checking your browser|complete (?:the |this )?(?:security )?(?:check|verification)|security verification/i;
  const friendly = all('.frc-captcha,.frc-container').some(onScreen);
  const challengeHeading =
    challengeText.length < 3000 &&
    all('h1,h2,[role="heading"]')
      .filter(visible)
      .some((e) => verificationPrompt.test(text(e))) &&
    /just a moment|请稍候|安全验证|security verification/i.test(document.title);
  if (
    gate ||
    friendly ||
    challengeHeading ||
    (verificationRoute &&
      verificationPrompt.test(document.title + ' ' + challengeText))
  )
    return {
      status: 'needs_user',
      access_state: 'verification_required',
      url,
      message: '请在原浏览器完成网页验证，完成后会继续。'
    };
  // CNKI's HTML reader uses a separate inline verification slider. A visible
  // trial excerpt must never be accepted as a complete paper while it is shown.
  if (first('#js-handler'))
    return {
      status: 'needs_user',
      message: '请在原浏览器完成正文阅读验证，完成后会继续。',
      url
    };
  const password = all('input[type="password"]').find(visible);
  if (
    password &&
    !first(
      '#main-content tr td.name,.summary-record,.wx-tit h1,app-full-record'
    )
  )
    return {
      status: 'needs_user',
      message: '请在原浏览器完成登录，Agent 不读取账号或密码。',
      url
    };
  const cnki = host === 'cnki.net' || host.endsWith('.cnki.net');
  const pdfReader =
    cnki && location.pathname === '/reader/flowpdf'
      ? first('#read_scollbox')
      : null;
  const pdfPages = () =>
    pdfReader
      ? all('[id^="load-box"]', pdfReader).filter(
          (e) => /^load-box[1-9]\d*$/.test(e.id) && visible(e)
        )
      : [];
  const wos = host === 'webofscience.com' || host.endsWith('.webofscience.com');
  const hust = host === 'lib.hust.edu.cn';
  const arxiv = host === 'arxiv.org' || host.endsWith('.arxiv.org');
  const searchLabel = /search|find|query|关键词|检\s*索|搜\s*索/i;
  const controlLabel = (e) =>
    [
      text(e),
      e.getAttribute('aria-label'),
      e.getAttribute('title'),
      e.tagName === 'INPUT' ? e.value : ''
    ]
      .filter(Boolean)
      .join(' ')
      .trim();
  const searchButton = (e) =>
    visible(e) &&
    searchLabel.test(controlLabel(e)) &&
    !/advanced|reset|clear|cancel|subscribe|voice|visual|image|camera|microphone|高级|清空|取消|订阅|语音|图片|图像|拍照/i.test(
      controlLabel(e)
    );
  const queryInput = (e) =>
    visible(e) &&
    !e.disabled &&
    !e.readOnly &&
    ['text', 'search', 'txt'].includes(e.type || 'text');
  const labelledQuery = (e) =>
    e.type === 'search' ||
    e.getAttribute('role') === 'searchbox' ||
    /^(?:q|query|keyword|search|searchTerm)$/i.test(e.name || '') ||
    searchLabel.test(
      [
        e.getAttribute('placeholder'),
        e.getAttribute('aria-label'),
        ...Array.from(e.labels || []).map(text)
      ]
        .filter(Boolean)
        .join(' ')
    );
  const searchButtons = (root) =>
    all(
      'button,input[type="submit"],input[type="button"],[role="button"]',
      root
    ).filter(searchButton);
  // Submit through the site's own control, including JS-intercepted forms and
  // bounded, labelled input/button groups. Multiple plausible controls are ambiguous.
  const genericSearch = () => {
    if (hust) {
      const input = first('.js-search-input input') || first('#txtKey');
      const button =
        input?.closest('.js-search-input')?.querySelector('button') ||
        first('#searchBtn');
      if (input && queryInput(input) && button && searchButton(button))
        return { input, button };
    }
    const forms = all('form')
      .filter(visible)
      .filter(
        (f) =>
          !f.querySelector(
            'input[type="password"],input[type="email"],input[autocomplete^="cc-"]'
          )
      );
    forms.sort(
      (a, b) =>
        Number(!!b.closest('main,[role="main"]')) -
        Number(!!a.closest('main,[role="main"]'))
    );
    for (const form of forms) {
      const inputs = all('input', form).filter(queryInput);
      const labelled = inputs.filter(labelledQuery);
      const input =
        labelled.length === 1
          ? labelled[0]
          : inputs.length === 1 &&
              (form.getAttribute('role') === 'search' ||
                /search/i.test(form.getAttribute('action') || ''))
            ? inputs[0]
            : null;
      const buttons = searchButtons(form);
      if (input && buttons.length === 1) return { input, button: buttons[0] };
      // Some search overlays submit on Enter and have no button. Use their
      // observed GET form, keeping native validation and submit handlers.
      const actionURL = publicLink(form.getAttribute('action') || url);
      if (
        input &&
        inputs.length === 1 &&
        !all('button,input[type="submit"],input[type="button"]', form).length &&
        (form.getAttribute('method') || 'get').toLowerCase() === 'get' &&
        actionURL &&
        new URL(actionURL).origin === location.origin &&
        /search/i.test(new URL(actionURL).pathname) &&
        typeof form.requestSubmit === 'function'
      )
        return { input, form };
    }
    const groups = [];
    for (const input of all('input').filter(
      (e) => queryInput(e) && labelledQuery(e) && !e.closest('form')
    )) {
      let root = input.parentElement;
      for (
        let depth = 0;
        root && root !== document.body && depth < 4;
        depth++, root = root.parentElement
      ) {
        if (
          root.querySelector(
            'input[type="password"],input[type="email"],textarea,input[autocomplete^="cc-"]'
          )
        )
          break;
        if (all('input', root).filter(queryInput).length !== 1) break;
        const buttons = searchButtons(root);
        if (buttons.length > 1) break;
        if (buttons.length === 1) {
          groups.push({ input, button: buttons[0] });
          break;
        }
      }
    }
    return groups.length === 1 ? groups[0] : null;
  };
  const generic = !cnki && !wos ? genericSearch() : null;
  // arXiv separates the paper title from its identifier link. Treat that
  // observed record structure as a result, without turning author/PDF links
  // or arbitrary navigation links into separate papers.
  const resultLink =
    'h2 a[href],h3 a[href],h4 a[href],[role="heading"] a[href]' +
    (hust ? ',dt a.title[href*="/asset/detail/"]' : '') +
    (arxiv ? ',.list-title > a[href*="/abs/"]' : '');
  const resultRows = () =>
    all(
      'article,[role="article"],li,[role="listitem"]' +
        (hust ? ',.search-result-list dl' : '')
    )
      .filter(
        (row) =>
          visible(row) &&
          !row.closest(
            'nav,header,footer,aside,[role="navigation"],[role="banner"],[role="contentinfo"]'
          ) &&
          all(resultLink, row).filter(visible).length === 1
      )
      .filter(
        (row, index, rows) =>
          !rows.some((other) => other !== row && row.contains(other))
      );
  const appliedGeneric = generic?.input.name
    ? new URL(url).searchParams.get(generic.input.name)
    : null;
  if (
    host === 'access.clarivate.com' &&
    /登录|登入|sign in|log in/i.test(text(first('body')))
  )
    return {
      status: 'needs_user',
      message: 'Web of Science 已跳转到登录页，请在原浏览器恢复机构登录后继续。'
    };
  // Online document viewers often put their real PDF link in a collapsed menu.
  // Expand only the visible download menu, never purchase or login controls.
  const readerMenu = all('button[aria-haspopup]').find(
    (e) =>
      visible(e) &&
      /^(?:download|下载)$/i.test(
        e.getAttribute('aria-label') || e.getAttribute('title') || text(e)
      )
  );
  if (action === 'fetch_pdf') {
    // Same-origin download in the authorized document, using the browser's
    // normal session. Only a currently observed PDF link is eligible.
    let target;
    try {
      target = new URL(payload.url);
    } catch (_) {
      return { error: 'PDF 地址无效' };
    }
    const declared =
      meta('citation_title') &&
      publicLink(meta('citation_pdf_url')) === target.href;
    const observed = all('a[href]').some(
      (a) =>
        visible(a) &&
        publicLink(a.href) === target.href &&
        /^(?:PDF(?:\s*[•·]\s*\d[\d.,]*\s*[KMGT]?B)?|download\s*(?:the\s*)?PDF|view\s*PDF|PDF\s*(?:下载|阅读))$/i.test(
          text(a)
        )
    );
    if (
      target.protocol !== 'https:' ||
      target.origin !== location.origin ||
      target.username ||
      target.password ||
      (!declared && !observed)
    )
      return { error: '未找到同源且已核实的 PDF 下载入口' };
    const abort = new AbortController();
    const timeout = setTimeout(
      () => abort.abort(),
      Math.min(
        20000,
        Math.max(1, (payload.__expiresAt || Date.now() + 20000) - Date.now())
      )
    );
    try {
      current();
      const response = await fetch(target.href, {
        credentials: 'include',
        redirect: 'error',
        signal: abort.signal
      });
      if (!response.ok)
        return { error: '网页内 PDF 下载返回 HTTP ' + response.status };
      const max = 32 * 1024 * 1024;
      if (Number(response.headers.get('content-length')) > max)
        return { error: 'PDF 超过本次读取大小限制' };
      const reader = response.body.getReader();
      let size = 0;
      const chunks = [];
      while (true) {
        current();
        const { done, value } = await reader.read();
        if (done) break;
        size += value.length;
        if (size > max) {
          await reader.cancel();
          return { error: 'PDF 超过本次读取大小限制' };
        }
        chunks.push(value);
      }
      const bytes = new Uint8Array(size);
      let offset = 0;
      for (const chunk of chunks) {
        bytes.set(chunk, offset);
        offset += chunk.length;
      }
      if (String.fromCharCode(...bytes.subarray(0, 5)) !== '%PDF-')
        return { error: '网页内下载返回了非 PDF 内容' };
      let binary = '';
      for (let i = 0; i < bytes.length; i += 8192)
        binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      return { pdf_base64: btoa(binary), size };
    } catch (e) {
      return { error: '网页内 PDF 下载未完成：' + e.message };
    } finally {
      clearTimeout(timeout);
    }
  }
  if (action === 'reveal_reading_links') {
    if (!readerMenu) return { error: '当前页面没有可识别的下载菜单', url };
    if (readerMenu.getAttribute('aria-expanded') !== 'true') {
      current();
      readerMenu.click();
    }
    return { acted: true, url };
  }
  if (action === 'materialize_pdf_page') {
    // CNKI renders each authorized PDF page lazily into its visible text layer.
    // Scroll the actual page container; never call private reader/download APIs.
    const page = Number.isInteger(payload.page)
      ? pdfPages().find((e) => e.id === 'load-box' + payload.page)
      : null;
    if (!page) return { error: '未找到此阅读器页码', url };
    current();
    page.scrollIntoView({ block: 'start', behavior: 'instant' });
    return { acted: true, url };
  }
  if (action === 'follow_link') {
    const link = all('a[href]').find(
      (a) =>
        visible(a) &&
        publicLink(a.href) === payload.url &&
        !/注销|退出登录|登出|删除|购物车|购买|支付|sign out|log ?out|purchase|checkout/i.test(
          text(a)
        )
    );
    if (!link) {
      // Scholarly metadata can declare a PDF without a visible anchor. Recheck
      // this exact current-page declaration; never navigate a guessed URL.
      if (
        (meta('citation_title') &&
          publicLink(meta('citation_pdf_url')) === payload.url) ||
        (doiURL() && doiURL() === payload.url)
      )
        return { navigate: payload.url, url };
      return {
        error: '当前页面未找到此前记录的全文入口；请刷新来源链接后继续。',
        url
      };
    }
    // Run the actual link (and its site's click handlers/referrer) inside our
    // reading companion. Chromium _blank links can intentionally omit openerTabId,
    // so trying to discover that new tab afterward can leave us on the abstract.
    const target = link.getAttribute('target');
    current();
    link.setAttribute('target', '_self');
    try {
      link.click();
    } finally {
      if (target === null) link.removeAttribute('target');
      else link.setAttribute('target', target);
    }
    return { acted: true, url };
  }
  // Use the applied result breadcrumb, never the editable search box. WoS
  // labels later searches "Refine results for" and keeps the older trail.
  const breadcrumbText = (e) => {
    const copy = e.cloneNode(true);
    all(
      'mat-icon,.mat-icon,.material-icons,[aria-hidden="true"],[hidden]',
      copy
    ).forEach((n) => n.remove());
    return (copy.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const breadcrumbQuery = wos
    ? all('.cdx-breadcrumb__list-item')
        .filter(visible)
        .map(breadcrumbText)
        .filter((t) => /^(?:Refine\s+)?Results for\s+/i.test(t))
        .at(-1)
        ?.replace(/^(?:Refine\s+)?Results for\s+/i, '')
        .trim()
    : null;
  // New WoS results omit that breadcrumb. Their document title still records
  // the committed query and result count, independently of the editable box.
  const titleQuery =
    wos && /\/wos\/[^/]+\/summary\//i.test(location.pathname)
      ? document.title
          .match(
            /^(.+?)\s+[–—-]\s+[\d,.\s]+\s+[–—-]\s+Web of Science(?:\s.*)?$/i
          )?.[1]
          ?.trim()
      : null;
  // Rendered headings are committed state. An editable input can still contain
  // a query whose asynchronous results have not arrived.
  const renderedQuery = all('h1,h2,[role="status"],.search-query,.search-term')
    .filter(visible)
    .map(
      (e) =>
        text(e).match(/^(?:search )?results for\s+["“]?(.+?)["”]?\s*$/i)?.[1]
    )
    .find(Boolean);
  const libraryQuery = hust
    ? text(first('.search-term b')).match(/^["“]?任意字段=(.+?)["”]?$/)?.[1]
    : null;
  const currentQuery =
    breadcrumbQuery ||
    titleQuery ||
    libraryQuery ||
    renderedQuery ||
    appliedGeneric ||
    null;
  const normalizeQuery = (q) =>
    String(q || '')
      .normalize('NFC')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  const matchesQuery = (actual, requested) => {
    const shown = normalizeQuery(actual),
      wanted = normalizeQuery(requested);
    if (shown === wanted) return true;
    // Basic/Fielded Search appends its field label to the result breadcrumb.
    // Keep the raw breadcrumb for identity; ignore only a known UI field suffix
    // when checking this exact submitted query, never arbitrary parentheses.
    const field = shown.match(
      /^(.*)\s+\((topic|title|author|all fields|abstract|author keywords|keywords plus|group author|author identifiers?|publication name|publication titles|doi|year published|publication year|address|affiliation|organizations?-enhanced|conference|language|document type|issn|funding agency|funding text|grant number|accession number|pubmed ?id)\)$/
    );
    return !!field && normalizeQuery(field[1]) === wanted;
  };
  const currentPage = wos
    ? Number(document.querySelector('#snNextPageTop')?.value) || null
    : null;
  if (action === 'search_entry') {
    if (!cnki && !wos) {
      if (generic) return { ready: true, url };
      // Many publishers expose Search as an accessible disclosure before its
      // form appears. Expand only its declared search panel, never arbitrary UI.
      const toggle = all(
        'button[aria-controls][aria-expanded],a[aria-controls][aria-expanded]'
      ).find(
        (e) =>
          visible(e) &&
          /^(?:search|搜索|检索)$/i.test(
            text(e) || e.getAttribute('aria-label') || ''
          ) &&
          document
            .getElementById(e.getAttribute('aria-controls'))
            ?.querySelector(
              'form input[type="search"],form input[name="query"],form input[name="q"]'
            )
      );
      if (toggle) {
        if (toggle.getAttribute('aria-expanded') === 'false') {
          current();
          toggle.click();
        }
        return { wait: true, url };
      }
      const entry = all('a[href]').find(
        (a) =>
          visible(a) &&
          publicLink(a.getAttribute('href')) &&
          new URL(publicLink(a.getAttribute('href'))).origin ===
            location.origin &&
          /^(?:advanced )?search$|^(?:高级)?检索$|^搜索$/i.test(text(a))
      );
      return entry
        ? { navigate: publicLink(entry.getAttribute('href')), url }
        : {
            error:
              '当前网站没有可识别的站内检索表单；尚未执行检索，不能据此声称没有可读文献。',
            url
          };
    }
    if (wos && currentPage > 1) {
      const home = first('a[href="/wos/woscc/smart-search"]');
      if (home) return { navigate: publicLink(home.href), url };
    }
    if (
      (cnki && first('#txt_search')) ||
      (wos &&
        first('#composeQuerySmartSearch,[data-ta="search-criteria-input"]'))
    )
      return { ready: true, url };
    const entry = cnki
      ? first('a[href*="/kns8s/search"]') || first('#highSearch')
      : wos
        ? first('a[href="/wos/woscc/smart-search"]')
        : null;
    return entry
      ? { navigate: publicLink(entry.href), url }
      : cnki && /^\/reader\//.test(location.pathname)
        ? { navigate: 'https://kns.cnki.net/kns8s/search', url }
        : { ready: true, url };
  }
  if (action === 'materialize_results') {
    // WoS initially renders only nearby records. Visit this page's placeholder
    // rows in order so that later records are not silently skipped by next-page.
    // The offset is supplied by our fixed transport, never by model code.
    const rows = wos ? all('ul.records-list > li') : [];
    const offset = payload.offset;
    if (!Number.isInteger(offset) || offset < 0 || offset >= 100)
      return { error: '无效的结果位置' };
    if (offset >= rows.length) return { done: true };
    const row = rows[offset];
    current();
    row.scrollIntoView({ block: 'center', behavior: 'instant' });
    return {
      ready: !!row.querySelector('a[data-ta="summary-record-title-link"]'),
      count: rows.length
    };
  }
  async function submit(input, button, waitForReady = false, form = null) {
    if (!input || (!button && !form))
      return {
        error: '当前网页没有可用的检索框。请先打开该网站的文献检索页面。',
        url
      };
    current();
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      'value'
    ).set;
    setter.call(input, payload.query);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    if (!button && form) {
      current();
      form.requestSubmit();
      return { acted: true, url };
    }
    // CNKI does not need WoS's asynchronous button validation. Timers inside
    // hidden tabs can be throttled to a minute, so do not add one for CNKI.
    if (waitForReady) await new Promise((resolve) => setTimeout(resolve, 150));
    // Setting the input starts the site's own asynchronous validation. Do not
    // retype the query while waiting, which would restart its debounce timer.
    if (waitForReady)
      for (
        let n = 0;
        n < 30 &&
        (button.disabled || button.getAttribute('aria-disabled') === 'true');
        n++
      )
        await new Promise((resolve) => setTimeout(resolve, 150));
    current();
    if (button.disabled || button.getAttribute('aria-disabled') === 'true')
      return {
        error:
          '网页检索按钮尚未就绪，不能据此判定登录失效；请等待当前页面完成加载后重试。',
        url
      };
    current();
    button.click();
    return { acted: true, url };
  }
  if (action === 'search') {
    if (cnki)
      return submit(
        first('#txt_search'),
        first('input.search-btn[type="button"]')
      );
    if (wos) {
      const input = first(
        '#composeQuerySmartSearch,[data-ta="search-criteria-input"]'
      );
      if (
        currentQuery &&
        matchesQuery(currentQuery, payload.query) &&
        first('.summary-record')
      )
        return { reuse_results: true, url };
      // A submitted query may be visible before its lazy result rows appear.
      // WoS disables Search for that same query; wait instead of resubmitting.
      if (
        currentQuery &&
        matchesQuery(currentQuery, payload.query) &&
        /\/wos\/[^/]+\/summary\//i.test(location.pathname)
      )
        return { await_results: true, url };
      const button =
        first('button[data-ta="run-search"]') ||
        first('button[aria-label="Submit your question"]') ||
        all('button', input?.closest('form') || document).find(
          (e) => visible(e) && text(e) === 'Search'
        );
      return submit(input, button, true);
    }
    if (generic) {
      const params = new URL(url).searchParams;
      const firstPage =
        Number(params.get('startPage') || 0) === 0 &&
        Number(params.get('page') || 1) <= 1 &&
        (!arxiv || Number(params.get('start') || 0) === 0);
      if (
        firstPage &&
        currentQuery &&
        matchesQuery(currentQuery, payload.query) &&
        resultRows().length
      )
        return { reuse_results: true, url };
      return submit(generic.input, generic.button, true, generic.form);
    }
    return {
      error:
        '当前网页没有可识别的站内检索框；尚未执行检索，不能据此判定没有可读全文。',
      url
    };
  }
  if (action === 'next') {
    const button = cnki
      ? first('#PageNext')
      : wos
        ? first('button[aria-label="Top Next Page"]')
        : all('a[href],button').find((e) => visible(e) && isNext(e));
    if (
      !button ||
      button.disabled ||
      button.getAttribute('aria-disabled') === 'true'
    )
      return { error: '当前没有可用的下一页。', url };
    current();
    button.click();
    return { acted: true, url };
  }
  let candidates = [],
    has_next = false,
    kind = 'navigation';
  if (!cnki && !wos && generic && currentQuery) {
    for (const row of resultRows()) {
      if (!visible(row)) continue;
      const a = all(resultLink, row).find(visible);
      const resultTitle = arxiv ? text(row.querySelector('p.title')) : text(a);
      if (!a || !publicLink(a.href) || resultTitle.length < 8) continue;
      const authorRow = hust
        ? all('dd', row).find((e) => visible(e) && /^作者[：:]/.test(text(e)))
        : null;
      const authors = all(
        '[rel="author"],[itemprop="author"],.author a,.authors a',
        row
      )
        .filter(visible)
        .map(text)
        .filter(Boolean);
      if (authorRow)
        authors.push(
          ...all('span:first-of-type a', authorRow).filter(visible).map(text)
        );
      const access = all('[role="img"],img[alt]', row)
        .filter(visible)
        .map((e) => e.getAttribute('aria-label') || e.getAttribute('alt') || '')
        .filter((t) => /access|开放|授权/i.test(t))
        .join(' ');
      candidates.push({
        title: resultTitle,
        url: publicLink(a.href),
        authors,
        doi: row.getAttribute('data-doi') || '',
        year: year(
          text(
            row.querySelector(
              'time,.publication-year,[itemprop="datePublished"]' +
                (hust ? ',dd.from' : '') +
                (arxiv ? ',p.is-size-7' : '')
            )
          )
        ),
        venue: hust ? text(row.querySelector('dd.from a')) : '',
        snippet: (access + ' ' + text(row)).trim().slice(0, 1000)
      });
    }
    has_next = all('a[href],button').some(
      (e) =>
        visible(e) &&
        !e.disabled &&
        e.getAttribute('aria-disabled') !== 'true' &&
        isNext(e)
    );
  }
  if (cnki) {
    for (const row of all('#main-content tr')) {
      const a = row.querySelector('td.name a');
      if (!a || !visible(a)) continue;
      candidates.push({
        title: text(a),
        url: a.href,
        authors: all('td.author a', row).map(text),
        year: year(text(row.querySelector('td.date'))),
        venue: text(row.querySelector('td.source'))
      });
    }
    has_next = !!first('#PageNext');
    const h = first('.wx-tit h1');
    if (h) {
      const bibliolink = all('a[href*="navi.cnki.net/knavi/detail"]').find(
        (a) => visible(a) && /^(?:19|20)\d{2}/.test(text(a))
      );
      const journal = bibliolink?.parentElement?.querySelector('a');
      candidates = [
        {
          title: text(h),
          url,
          authors: all('#authorpart a').filter(visible).map(cnkiAuthor),
          year: year(text(bibliolink)),
          venue: text(journal).replace(/\s*\.\s*$/, ''),
          abstract: text(first('#ChDivSummary'))
        }
      ];
      kind = 'article';
    }
  }
  if (wos) {
    for (const row of all('.summary-record')) {
      const a = row.querySelector('a[data-ta="summary-record-title-link"]');
      if (!a || !visible(a)) continue;
      const dates = all('[data-ta*="date"],.publication-date,.pub-date', row)
        .map(text)
        .join(' ');
      const rowText = text(row);
      candidates.push({
        title: text(a),
        url: a.href,
        authors: all('a[href*="/author/record/"]', row).map(text),
        year: year(dates),
        venue: text(row.querySelector('[data-ta="jcr-link-menu"]')).replace(
          /arrow_drop_down/g,
          ''
        ),
        snippet: rowText.slice(0, 1000)
      });
    }
    const next = first('button[aria-label="Top Next Page"]');
    has_next =
      !!next && !next.disabled && next.getAttribute('aria-disabled') !== 'true';
    const title =
      first('[data-ta="FullRTa-fullRecordtitle-0"]') ||
      first('[data-ta="FullRHomeTa-fullRecordtitle-0"]');
    if (title) {
      const source = first('[data-ta="FullRTa-sourceLabel"]')?.parentElement;
      const journal = first('.full-record-title-card__journal');
      const journalText = text(journal);
      candidates = [
        {
          title: text(title),
          url,
          authors: all('[data-ta^="SumAuthTa-FrAuthStandard-author-"]').map(
            (e) => text(e).replace(/^\(|\)$/g, '')
          ),
          year: year(text(first('[data-ta="FullRTa-pubdate"]')) || journalText),
          venue: (
            text(source?.querySelector('.source-title-display a')) ||
            text(journal?.querySelector('.source-title-link'))
          )
            .replace(/arrow_drop_down/g, '')
            .trim(),
          doi: (journalText.match(/\b10\.\d{4,9}\/[^\s]+/i) || [])[0] || '',
          abstract: text(first('[data-ta="FullRTa-abstract-basic"]'))
        }
      ];
      kind = 'article';
      has_next = false;
    }
  }
  if (hust && /^\/asset\/detail\/\d+\/\d+$/.test(location.pathname)) {
    const h = first('.article-summary h1');
    if (h) {
      const info = first('.article-detail');
      candidates = [
        {
          title: text(h),
          url,
          authors: all('.author a', info || document)
            .filter(visible)
            .map(text),
          alternate_titles: [text(first('.article-summary em'))].filter(
            Boolean
          ),
          year: year(text(first('.article-detail .from'))),
          venue: text(
            first('.article-detail a[href*="/asset/journal/"]')
          ).replace(/^[《〈]|[》〉]$/g, ''),
          abstract: text(first('.article-detail .abstrack')).replace(
            /^摘要\s*[:：]\s*/,
            ''
          )
        }
      ];
      kind = 'article';
      has_next = false;
    }
  }
  if (
    /(^|\.)scopus\.com$/.test(host) &&
    /^\/pages\/publications\/\d+/.test(location.pathname)
  ) {
    const titles = all('[data-testid="publication-titles"]')
      .filter(visible)
      .map(text);
    if (titles.length) {
      candidates = [
        {
          title: titles[0],
          url,
          alternate_titles: titles
            .slice(1)
            .map((t) => t.replace(/^\[|\]$/g, '')),
          year: year(text(first('[data-testid="publication-year"]'))),
          doi: recordDOI()
        }
      ];
      kind = 'article';
      has_next = false;
    }
  }
  let pagedReader = null;
  if (pdfReader) {
    const h = first('h1 .study-name'),
      pages = pdfPages();
    if (h && pages.length) {
      let remaining = 500000;
      const sections = [];
      for (const page of pages) {
        const layer = all('.textLayer', page).find(visible);
        if (!layer) continue;
        // innerText adds a line break between every absolutely positioned span.
        // Preserve the reader's real line breaks and the text of its spans.
        const value = Array.from(layer.childNodes)
          .map((n) => (n.nodeName === 'BR' ? '\n' : n.textContent || ''))
          .join('')
          .replace(/[ \t]+/g, ' ')
          .replace(/ *\n */g, '\n')
          .trim();
        if (!value || remaining <= 0) continue;
        sections.push({
          title: 'PDF file page ' + page.id.slice(8),
          text: value.slice(0, remaining)
        });
        remaining -= value.length;
      }
      const record = new URL(url);
      pagedReader = {
        id: [
          host,
          record.searchParams.get('filename'),
          record.searchParams.get('tablename'),
          text(h)
        ].join('|'),
        pages: pages.map((e) => Number(e.id.slice(8))),
        loaded: sections.map((s) => Number(s.title.slice(14))),
        text_truncated: remaining < 0
      };
      candidates = [
        {
          title: text(h),
          url,
          authors: [],
          abstract: '',
          venue: text(first('h1 .pdfhref')),
          sections,
          body_truncated: sections.length !== pages.length || remaining < 0
        }
      ];
      kind = 'article';
      has_next = false;
    }
  }
  const xml = cnki ? first('#XMLContent') : null;
  if (xml) {
    const h = all('h1', xml).find(visible);
    if (h) {
      candidates = [
        {
          title: text(h),
          url,
          authors: all('a[href*="/author/detail"]', xml)
            .filter(visible)
            .map(cnkiAuthor),
          year: year(text(first('#paperRead .source-info'))),
          venue: text(first('#paperRead .source-info a')),
          abstract:
            all('.para', xml)
              .filter(visible)
              .map(text)
              .find((t) => /^摘要\s*[:：]/.test(t))
              ?.replace(/^摘要\s*[:：]\s*/, '') || ''
        }
      ];
      kind = 'article';
    }
  }
  // Publisher semantic metadata is used only on article pages, never to promote
  // a result-list excerpt into an original abstract or full text.
  if (!candidates.length) {
    const title = meta('citation_title') || meta('dc.Title');
    if (title) {
      const authors = all(
        'meta[name="citation_author"],meta[name="dc.Creator"],meta[name="dc.creator"],meta[name="DC.creator"]'
      )
        .map((e) => e.content.replace(/\s+/g, ' ').trim())
        .filter(Boolean);
      const abstract =
        meta('citation_abstract') ||
        text(
          first(
            '[data-test="abstract"],section.abstract,.article-abstract,[role="doc-abstract"]'
          )
        );
      candidates = [
        {
          title,
          url,
          authors: [...new Set(authors)],
          year: year(
            meta('citation_publication_date') ||
              meta('citation_date') ||
              meta('citation_online_date') ||
              meta('dc.Date') ||
              meta('prism.publicationDate')
          ),
          venue: meta('citation_journal_title'),
          doi:
            meta('citation_doi') ||
            meta('publication_doi') ||
            meta('dc.Identifier').replace(/^doi:/i, '') ||
            '',
          abstract
        }
      ];
      kind = 'article';
    }
  }
  // Public reference and documentation pages may have no scholarly metadata.
  // Accept a single identified article body, never the whole page or a search
  // listing. Keep the same visible-text and access checks as scholarly pages.
  let webBody = null;
  if (!candidates.length && !currentQuery) {
    const headings = all('h1').filter(visible);
    const normalizedTitle = (s) =>
      s.toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
    const declaredTitle = meta('og:type') === 'article' ? meta('og:title') : '';
    // Blogs may use H2 for the article title and H1 for every chapter. Match
    // declared article identity to a visible heading before accepting them.
    const titleHeading =
      (declaredTitle &&
        all('h1,h2')
          .filter(visible)
          .find(
            (h) => normalizedTitle(text(h)) === normalizedTitle(declaredTitle)
          )) ||
      (headings.length === 1 ? headings[0] : null);
    if (titleHeading && text(titleHeading)) {
      const roots = all(
        'article,article .article-content,main .vp-doc,[itemprop="articleBody"],[role="doc-body"],.article-body,.article__body,.article-body-content,.c-article-body' +
          (/(^|\.)wikipedia\.org$/.test(host) ? ',.mw-parser-output' : '') +
          (/(^|\.)geeksforgeeks\.org$/.test(host) &&
          meta('og:type') === 'article'
            ? ',.text:has(.html-chunk)'
            : '')
      ).filter(visible);
      const bodies = roots
        .filter((e) => {
          const ownTitles = all('h1', e).filter(visible);
          const article = e.closest('article') || e;
          if (
            !article.contains(titleHeading) &&
            ownTitles.length &&
            !ownTitles.includes(titleHeading)
          )
            return false;
          return (
            all('p', e)
              .filter(visible)
              .filter(
                (p) =>
                  !p.closest(
                    'nav,aside,header,footer,.abstract,[role="doc-abstract"],.infobox,.navbox'
                  )
              )
              .reduce((n, p) => n + text(p).length, 0) >= 400
          );
        })
        .filter(
          (e, _, list) =>
            !list.some((other) => other !== e && e.contains(other))
        );
      if (bodies.length === 1) {
        webBody = bodies[0];
        candidates = [
          { title: text(titleHeading), url, authors: [], abstract: '' }
        ];
        kind = 'article';
      }
    }
  }
  if (kind === 'article' && candidates.length === 1) {
    let body =
      xml ||
      webBody ||
      first(
        '[itemprop="articleBody"],[role="doc-body"],.article-body,.article__body,.article-body-content,.c-article-body'
      );
    // Humanities papers need not have IMRaD headings, and their title is often
    // outside <article>. Require matching article identity and substantive
    // structural paragraphs, while rejecting result cards and related papers.
    if (!body) {
      const normalized = (s) =>
        s.toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
      const pageTitle = all('h1')
        .filter(visible)
        .some((h) => normalized(text(h)) === normalized(candidates[0].title));
      body = all('article')
        .filter(visible)
        .find((e) => {
          const headings = all('h1,h2,h3', e).filter(visible);
          const ownTitles = headings.filter((h) => h.tagName === 'H1');
          const matches = ownTitles.length
            ? ownTitles.some(
                (h) => normalized(text(h)) === normalized(candidates[0].title)
              )
            : pageTitle;
          return (
            matches &&
            headings.length > 0 &&
            all('p', e)
              .filter(visible)
              .filter(
                (p) =>
                  !p.closest(
                    '.abstract,.hlFld-Abstract,[role="doc-abstract"],nav,aside'
                  )
              )
              .reduce((n, p) => n + text(p).length, 0) >= 800
          );
        });
    }
    if (body) {
      let sections = [],
        heading = '正文',
        parts = [],
        inAbstract = false;
      const flush = () => {
        if (parts.length)
          sections.push({ title: heading, text: parts.join('\n\n') });
        parts = [];
      };
      // Structural paragraphs only; never scrape a result list, abstract panel,
      // bibliography, sidebar or hidden trial text as the paper's body.
      for (const e of all(
        'h1,h2,h3,h4,p,table' + (webBody ? ',li' : ''),
        body
      ).filter(visible)) {
        if (
          e.closest(
            '.references-box,.source-info,.para,.abstract,.hlFld-Abstract,[role="doc-abstract"],section[aria-label="Abstract"],section[aria-label="Similar content being viewed by others"],section[aria-label="Explore related subjects"],#Abs1-section,[data-test="inline-recommendations"],.infobox,.navbox,nav,aside,header,footer'
          )
        )
          continue;
        if (webBody && e.parentElement?.closest('li')) continue;
        if (e.closest('table') && e.tagName !== 'TABLE') continue;
        const value = text(e);
        if (/^H/.test(e.tagName)) {
          if (value === candidates[0].title) continue;
          flush();
          heading = value || '正文';
          inAbstract = /^(?:abstract|summary|摘要)$/i.test(heading);
          if (
            /^(?:references|bibliography|works cited|literature cited|notes|footnotes|参考文献|注释)$/i.test(
              heading
            )
          )
            break;
        } else if (
          value &&
          !inAbstract &&
          !/^(?:key\s*words?|关键词)\s*[:：]?$/i.test(value)
        )
          parts.push(e.tagName === 'TABLE' ? e.innerText.trim() : value);
      }
      flush();
      let remaining = 500000;
      for (const s of sections) {
        s.text = s.text.slice(0, Math.max(0, remaining));
        remaining -= s.text.length;
      }
      candidates[0].sections = sections.filter((s) => s.text);
      candidates[0].body_truncated = remaining === 0;
    }
  }
  if (candidates.length && kind !== 'article') kind = 'results';
  // Ordinary site login links are not proof of a paywall. Require an explicit
  // article restriction plus a current authentication/subscription statement.
  const restriction = all('img[alt],[aria-label],h1,h2,[role="alert"]')
    .filter(visible)
    .find((e) =>
      /content unavailable|restricted access|access (?:is )?(?:denied|restricted)|full[ -]?text access (?:is )?restricted|全文访问受限|无全文访问权限/i.test(
        [e.getAttribute('alt'), e.getAttribute('aria-label'), text(e)].join(' ')
      )
    );
  const needsSubscription =
    /this content is not available within|you (?:are not currently authenticated|do not have access)|access (?:to (?:this|the) (?:article|content) )?requires (?:a )?subscription|institution (?:does not have|has no) access|您的机构.*(?:未订阅|无权限)|请登录.*阅读全文/i.test(
      challengeText
    );
  // Access panels identify a restriction more reliably than a normal login
  // link. This is structural, not tied to a publisher hostname.
  const accessPanel = all(
    '[id*="accessDenial"],[class*="access-denial"],[class*="access-denied"]'
  )
    .filter(visible)
    .some(
      (e) =>
        /log in|access through your institution|登录|机构访问/i.test(text(e)) &&
        /purchase options|subscribe|购买|订阅/i.test(text(e))
    );
  const preview = all('p,[role="alert"]')
    .filter(visible)
    .some((e) =>
      /^this is a preview of subscription content[,.;]?\s*log in via an institution\s*to check access[.!]?$/i.test(
        text(e)
      )
    );
  const denied =
    kind !== 'results' &&
    ((restriction && needsSubscription) ||
      accessPanel ||
      (cnki && /机构账户没有订购此产品/.test(challengeText)));
  if (denied || preview) {
    for (const row of candidates) {
      delete row.sections;
      row.body_truncated = true;
    }
    return {
      url,
      kind,
      candidates,
      links: preview ? links() : [],
      status: preview ? 'preview_only' : 'access_denied',
      access_state: 'subscription_required',
      message: preview
        ? '网页仅提供订阅内容预览，尚未取得主体正文；可继续核验该页实际提供的 PDF 入口。'
        : '出版社页面明确显示全文访问受限，当前浏览器尚未获得该文献的全文授权。已取得题录或摘要，未取得正文；可寻找其他合法全文版本或选择可读文献。'
    };
  }
  const loading = !!first('[aria-busy="true"],.loading-mask,mat-progress-bar');
  // CNKI's completed failure response is neither a loading shell nor proof of
  // zero matches. Report the actual visible notice so the caller can adjust
  // an over-specific query instead of repeatedly submitting it unchanged.
  const searchFailure = cnki && first('#briefBox .no-content');
  if (
    !loading &&
    !candidates.length &&
    searchFailure &&
    /^抱歉，暂无数据，请稍后重试[。.]?$/.test(text(searchFailure))
  )
    return {
      url,
      kind: 'navigation',
      candidates: [],
      error:
        '知网提示“暂无数据，请稍后重试”。未取得检索结果，不能据此断言没有文献。可简化检索词，例如先只搜题名，不要立即重复提交相同组合。'
    };
  // An empty shell is not a zero-hit search. Require an explicit visible notice.
  const libraryEmpty =
    hust && !!libraryQuery && /^共\s*0\s*条/.test(text(first('#search-count')));
  const noResults =
    !loading &&
    !candidates.length &&
    kind !== 'article' &&
    (libraryEmpty ||
      !!all('main,[role="main"],.no-results,.no-records')
        .filter(visible)
        .find((e) =>
          /(?:^|[\n.!?])\s*(?:No (?:results|records)(?: (?:were )?found)?|Your search (?:did not return|returned no|did not match) (?:any )?(?:results|records|articles))\s*[.!?]?(?:\s|$)|未检索到相关(?:文献|结果)|没有找到相关结果/i.test(
            e.innerText || ''
          )
        ));
  if (noResults) kind = 'results';
  return {
    url,
    kind,
    query: currentQuery,
    query_matches:
      payload.query && currentQuery
        ? matchesQuery(currentQuery, payload.query)
        : null,
    page: currentPage,
    search_ready:
      !!generic ||
      !!first(
        '#txt_search,#composeQuerySmartSearch,[data-ta="search-criteria-input"]'
      ),
    candidates: candidates.slice(0, 100),
    has_next,
    links: links(),
    reader_menu: !!readerMenu,
    paged_reader: pagedReader,
    loading,
    no_results: noResults,
    message: noResults
      ? '网站明确返回无匹配结果。'
      : kind === 'navigation'
        ? '页面已打开，但未识别为文献详情；可沿页面链接继续打开具体记录。'
        : undefined
  };
}
if (typeof module !== 'undefined') module.exports = { researchPage };
