"""Route task-selected websites through an authorized browser."""
import re
from urllib.parse import urlsplit

from thesis_research.tinyfish import OnlinePaperReader, search_domains, EXTRACTOR_VERSION
from .browser_reader import BrowserPaperReader
from .browser_bridge import safe_url


SITES = {'cnki.net': '知网', 'webofscience.com': 'Web of Science'}
PUBLIC_SITES = {'wikipedia.org': '维基百科'}
ENTRIES = {'cnki.net': 'https://kns.cnki.net/kns8s/search',
           'webofscience.com': 'https://www.webofscience.com/wos/woscc/basic-search'}


def host_matches(host, domain):
    return host == domain or host.endswith('.' + domain)


def site_domain(url):
    host = (urlsplit(url).hostname or '').lower()
    return next((domain for domain in (*SITES, *PUBLIC_SITES) if host_matches(host, domain)), host)


def requested_domains(question):
    found = []
    for pattern, domain in ((r'知网|\bCNKI\b', 'cnki.net'),
                            (r'\bWoS\b|Web\s+of\s+Science', 'webofscience.com'),
                            (r'维基百科|\bWikipedia\b', 'wikipedia.org')):
        for match in re.finditer(pattern, question, re.I):
            if re.search(r'(?:不要|不用|不在|无需)(?:在|去)?\s*$', question[max(0, match.start()-6):match.start()]):
                continue
            found.append(domain)
            break
    for url in re.findall(r'https://[^\s<>\]）)]+', question):
        domain = site_domain(url.rstrip('。，；,;'))
        if domain:
            found.append(domain)
    return list(dict.fromkeys(found))


class BrowserRoutes:
    """Freeze browser authorization per task; lease each site's tab when used."""
    def __init__(self, bridge, question):
        self.bridge = bridge
        self.requested = requested_domains(question)
        self.requested_urls = {url.rstrip('。，；,;').rstrip('/')
                               for url in re.findall(r'https://[^\s<>\]）)]+', question)}
        self.tabs = []
        self.bindings = {}
        self.sessions = bridge.public()['sessions']
        self.preferred = ('Edge' if re.search(r'\bEdge\b', question, re.I) else
                          'Chrome' if re.search(r'\bChrome\b', question, re.I) else '')
        self.refresh_tabs()

    def refresh_tabs(self):
        # New pages in the same authorized browser are usable. A new browser
        # connection cannot silently replace a task's disconnected session.
        authorized = {s['id'] for s in self.sessions}
        self.tabs = []
        for session in self.bridge.public()['sessions']:
            if session['id'] not in authorized:
                continue
            for tab in session['tabs']:
                self.tabs.append({'session': session['id'], 'browser': session['browser'], **tab})

    def matches(self, domain):
        return [tab for tab in self.tabs if host_matches(urlsplit(tab['url']).hostname or '', domain)
                or site_domain(tab['url']) == domain]

    @property
    def sites(self):
        return sorted({site_domain(tab['url']) for tab in self.tabs})

    def bind(self, domain, check=lambda: None, url=None):
        if domain in self.bindings:
            return self.bindings[domain]
        check()
        self.refresh_tabs()
        candidates = self.matches(domain)
        if self.preferred:
            candidates = [t for t in candidates if t['browser'] == self.preferred]
        # Honor an explicitly requested URL, then choose a search page before
        # an article: an awake article may have no usable search controls. Among
        # equally suitable pages, prefer those not suspended, then current
        # activity and recency before the session-ID fallback. These are tab
        # readiness hints, not a claim that the website is logged in.
        candidates.sort(key=lambda tab: (
            bool(self.preferred and tab['browser'] != self.preferred),
            tab['url'].rstrip('/') not in self.requested_urls,
            bool(re.search(r'/full-record/|/article/|/kcms', urlsplit(tab['url']).path, re.I)),
            bool(tab.get('suspended', False)),
            not tab.get('active', False),
            -tab.get('last_accessed', 0),
            tab['session'], tab['id']))
        error = None
        for tab in candidates:
            try:
                binding = self.bridge.bind(tab['session'], tab['id'])
                self.bindings[domain] = binding
                return binding
            except ValueError as exc:
                error = exc
        if error:
            raise ValueError(f'{SITES.get(domain, domain)}网页暂不可用：{error}')
        sessions = [s for s in self.sessions if not self.preferred or s['browser'] == self.preferred]
        if not sessions:
            raise ValueError(f'尚未连接{SITES.get(domain, domain)}可用的浏览器。请在扩展中一次性授权连接{self.preferred or "Chrome 或 Edge"}。')
        target = url or next((u for u in self.requested_urls if site_domain(u) == domain), None) or ENTRIES.get(domain) or 'https://' + domain + '/'
        target = safe_url(target)
        if site_domain(target) != domain:
            raise ValueError('目标网址与请求网站不匹配')
        for session in sessions:
            try:
                binding = self.bridge.open_tab(session['id'], target, check)
                self.bindings[domain] = binding
                self.refresh_tabs()
                return binding
            except ValueError as exc:
                error = exc
        raise ValueError(f'{SITES.get(domain, domain)}网页暂不可用：{error}')

    def close(self):
        for binding in self.bindings.values():
            binding.close()


class AutoOnlinePaperReader(BrowserPaperReader):
    """One source catalogue and reading ledger across public and local websites."""
    def __init__(self, key, routes, check, tokenizer, notify=None, on_route=None):
        OnlinePaperReader.__init__(self, key, [], check, tokenizer)
        self.routes = routes
        self.notify = notify or (lambda text: None)
        self.on_route = on_route or (lambda route: None)
        self.binding = None
        self.search_query, self.search_page = None, 0
        self.site_pages = {}
        names = [SITES.get(site, site) + '（' + site + '）' for site in routes.sites if site in SITES or site in routes.requested]
        self.mode_note = (
            '联网入口由程序按网站自动匹配。当前已连接网站：' + ('、'.join(names) or '无') + '。'
            '用户指定网站时，search_online_papers 的 domains 必须填写该网站域名；多个网站分别调用。'
            '本轮用户明确给出检索词时，先按该词原样执行指定网站检索，不得擅自加入旧对话的主题或收窄条件。'
            '只有用户要求扩展，或实际结果不足以满足本轮要求时，才说明缺口并调整检索词；旧网页标题不是本轮检索要求。'
            '知网域名 cnki.net，Web of Science/WoS 域名 webofscience.com。'
            '维基百科/Wikipedia 域名 wikipedia.org，使用 domain_type=web 在该域名下搜索真实词条网址。'
            '通用网页、百科、官网说明使用 domain_type=web；学术论文使用 research_paper。'
            '用户只说网站名称而未给网址时，自行按主题和域名搜索，不要求用户提供网址，不猜造文章网址。'
            '指定知网、WoS时使用已授权本机浏览器，必要时自动打开网页；其他网站通过公网检索发现页面。'
            '未指定网站时可用公网检索。仅在工具返回 next_page 时继续翻页。'
            '登录或验证需要用户在原网页完成；不得把未连接的登录网站替换为公网搜索。')
        self.allowed_urls.update(routes.requested_urls)
        self.allowed_urls.update(tab['url'] for tab in routes.tabs if site_domain(tab['url']) in set(SITES) | set(routes.requested))

    def _browser(self, domain, url=None):
        binding = self.routes.bind(domain, self.check, url)
        self.binding = binding
        self.search_query, self.search_page = self.site_pages.get(domain, (None, 0))
        self.on_route({'transport': 'local_browser', 'site': domain, **binding.describe()})
        return binding

    def _cloud(self, domains, domain_type=None):
        if not self.key:
            raise ValueError('公网检索尚未配置。可指定已连接的网站检索，或在设置中填写 TinyFish Key。')
        self.on_route({'transport': 'public_search', 'domains': list(domains),
                       **({'domain_type': domain_type} if domain_type else {})})

    def search(self, query, domains=(), page=1, domain_type=''):
        self.check()
        if domain_type not in ('', 'web', 'research_paper'):
            raise ValueError('domain_type 只能为 web 或 research_paper。')
        domains = list(dict.fromkeys(site_domain('https://' + d) for d in search_domains(domains))) or self.routes.requested
        if len(domains) > 1 and any(d in SITES for d in domains):
            raise ValueError('请对指定网站分别调用检索，每次 domains 传一个网站；各站返回独立的 next_page。')
        domain = domains[0] if len(domains) == 1 else None
        # The browser has dedicated search adapters only for these sites. An
        # ordinary connected tab must not divert web discovery into an unsupported
        # site search, nor require the user to supply the article URL manually.
        if domain in SITES:
            self._browser(domain)
            try:
                return BrowserPaperReader.search(self, query, domains, page)
            finally:
                self.site_pages[domain] = (self.search_query, self.search_page)
        if page != 1:
            raise ValueError('当前公网检索没有下一页，请调整关键词继续检索。')
        domain_type = 'web' if any(d in PUBLIC_SITES for d in domains) else domain_type or 'research_paper'
        self._cloud(domains, domain_type)
        return OnlinePaperReader.search(self, query, domains, domain_type=domain_type)

    def open_source(self, url, source='', location=0, link_page=1):
        # Validate before opening a new browser tab, not after that side effect.
        from thesis_research.tinyfish import _canonical_url
        url = safe_url(url)
        known = self.known_urls()
        if _canonical_url(url) not in {_canonical_url(x) for x in known}:
            raise ValueError('只能打开用户指定、实际检索结果或已读页面中出现的链接')
        if source and source not in self.exposed:
            raise ValueError('请使用已提供的来源编号')
        domain = site_domain(url)
        paper = self.papers.get(source) or next((p for p in self.papers.values()
                                               if _canonical_url(p.get('url', '')) == _canonical_url(url)), {})
        if paper.get('source_kind') == 'webpage' or domain in PUBLIC_SITES:
            self._cloud([domain])
            return OnlinePaperReader.open_source(self, url, source, location, link_page)
        if self.routes.matches(domain) or domain in SITES or domain in self.routes.requested and self.routes.sessions:
            self._browser(domain, url)
            return BrowserPaperReader.open_source(self, url, source, location, link_page)
        if source and self.papers.get(source, {}).get('transport') == 'local_browser':
            # Keep linked publisher pages in the authorized browser as well.
            self._browser(domain, url)
            return BrowserPaperReader.open_source(self, url, source, location, link_page)
        self._cloud([domain])
        return OnlinePaperReader.open_source(self, url, source, location, link_page)

    def _load(self, source):
        paper = self.papers.get(source)
        if paper and (paper.get('transport') == 'local_browser' or site_domain(paper.get('url', '')) in SITES):
            if not paper.get('fetch_checked') or (paper.get('extractor_version', 0) < EXTRACTOR_VERSION and paper.get('fetch_diagnostics')):
                self.open_source(paper['url'], source)
                paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
            return OnlinePaperReader._load(self, source)
        if paper and not paper.get('fetch_checked'):
            self._cloud([site_domain(paper.get('url', ''))])
        return OnlinePaperReader._load(self, source)
