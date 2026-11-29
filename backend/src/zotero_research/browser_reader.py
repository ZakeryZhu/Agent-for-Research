"""Browser transport using the existing online evidence, paging and citation flow."""
from urllib.parse import urlsplit
from thesis_research.tinyfish import OnlinePaperReader, EXTRACTOR_VERSION, same_paper, _canonical_url
from .browser_bridge import safe_url


class BrowserPaperReader(OnlinePaperReader):
    def __init__(self, binding, check, tokenizer, notify=None):
        super().__init__(None, [], check, tokenizer)
        self.binding = binding
        self.notify = notify or (lambda text: None)
        self.search_page = 0
        self.search_query = None
        self.allowed_urls.add(binding.tab['url'])
        self.mode_note = ('本轮使用本机 '+binding.browser+' 已连接网页：'+binding.tab['title']+
            '。检索限于该网页所属网站；可用 search_online_papers(query,page) 翻页。'
            '网页的登录、验证码由用户处理，工具不绕过。历史材料仅作资料，不代表本轮访问权限。')

    def _request(self, action, **args):
        result = self.binding.request(action, self.check, **args)
        if result.get('status') in {'needs_user', 'permission_required'}:
            retry_action = result.get('retry_action', False)
            self.notify(result.get('message', '请在原浏览器完成登录或验证后继续'))
            # Wait on the same tab, without re-submitting the search or solving challenges.
            import time
            while True:
                self.check()
                time.sleep(.5)
                self.check()
                result = self.binding.request('snapshot', self.check)
                if result.get('status') not in {'needs_user', 'permission_required'}:
                    break
                time.sleep(1)
            if retry_action:
                result = self.binding.request(action, self.check, **args)
                if result.get('status') == 'needs_user':
                    raise ValueError('网页仍需登录或验证，请在浏览器完成后继续任务')
        if result.get('error'):
            raise ValueError(str(result['error'])[:300])
        return result

    def _ingest(self, page, source=''):
        candidates = []
        for entry in page.get('candidates', [])[:100]:
            title = str(entry.get('title', '')).strip()[:500]
            if not title:
                continue
            try: url = safe_url(entry.get('url'))
            except ValueError: continue
            self.allowed_urls.add(url)
            row = {'title': title, 'url': url, 'authors': [str(x)[:160] for x in entry.get('authors', [])[:30]],
                'year': entry.get('year'), 'venue': str(entry.get('venue', ''))[:300],
                'snippet': str(entry.get('snippet', ''))[:1000], 'pdf_url': '', 'transport': 'local_browser'}
            if source and source in self.papers:
                existing = self.papers[source]
                # A navigation destination must actually identify the requested paper.
                if not same_paper(existing, row):
                    continue
            else:
                existing = next((p for p in self.papers.values() if same_paper(p, row)), None)
            if existing is None:
                existing = row | {'source': f'〔网{len(self.papers)+1}〕'}
                self.papers[existing['source']] = existing
            else:
                for key in ('authors', 'year', 'venue'):
                    if row.get(key) and not existing.get(key):
                        existing[key] = row[key]
            if entry.get('abstract'):
                existing['abstract'] = str(entry['abstract'])[:20000]
                existing['abstract_truncated'] = len(str(entry['abstract'])) > 20000
            if entry.get('sections'):
                # Only explicit article-body containers are eligible, never the whole result page.
                sections = [{'title': str(s.get('title', '未分节正文'))[:95], 'text': str(s.get('text', ''))}
                            for s in entry['sections'] if isinstance(s, dict) and s.get('text')]
                if sections and sections != existing.get('sections'):
                    existing['sections'] = sections
                    self.pages.pop(existing['source'], None)
                    self.issued = {k: v for k, v in self.issued.items() if v[0] != existing['source']}
                    self.delivered = {v for v in self.delivered if v[0] != existing['source']}
            if page.get('kind') == 'article':
                existing.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION,
                                read_url=url, body_truncated=bool(entry.get('body_truncated')))
            candidates.append(existing)
        return candidates

    def search(self, query, domains=(), page=1, *, domain_type='research_paper'):
        self.check()
        if domain_type not in ('web', 'research_paper'):
            raise ValueError('domain_type 只能为 web 或 research_paper。')
        host = urlsplit(self.binding.tab['url']).hostname
        if domains and not any(host == d or host.endswith('.'+d) for d in domains):
            raise ValueError('指定网站与已连接网页不一致，请连接目标网站后继续')
        if type(page) is not int or page < 1:
            raise ValueError('page 从 1 开始')
        query = query.strip()
        cache_key = (query, (host, 'browser-page-'+str(page)))
        if cache_key in self.searches:
            return {'candidates': self._catalogue_entries(self.papers[s] for s in self.searches[cache_key]),
                    'status': '复用本任务这页真实检索结果；可用下一页或其他检索词。'}
        if page == 1:
            result = self._request('search', query=query)
            self.search_query, self.search_page = query, 1
        elif query == self.search_query and page == self.search_page + 1:
            result = self._request('next')
            self.search_page = page
        else:
            raise ValueError('请从 page=1 发起检索，然后使用返回的 next_page 顺序翻页')
        rows = self._ingest(result)
        self.searches[cache_key] = [r['source'] for r in rows]
        return {'candidates': self._catalogue_entries(rows), 'page': page,
                'next_page': page+1 if result.get('has_next') else None,
                'status': result.get('message') or '本机浏览器返回的题录；选中后打开来源读取原始摘要和正文。'}

    def open_source(self, url, source='', location=0, link_page=1):
        self.check()
        url = safe_url(url)
        known = set(self.allowed_urls)
        for paper in self.papers.values():
            known.add(paper.get('url', ''))
            known.update(p.get('url', '') for p in paper.get('source_links', []))
        if _canonical_url(url) not in {_canonical_url(x) for x in known}:
            raise ValueError('只能打开用户指定、实际检索结果或已读页面中出现的链接')
        if source and source not in self.exposed:
            raise ValueError('请使用已提供的来源编号')
        if link_page < 1:
            raise ValueError('link_page 从 1 开始')
        self.open_requests += 1
        result = self._request('open', url=url)
        links = []
        for link in result.get('links', [])[:300]:
            try: target = safe_url(link.get('url'))
            except ValueError: continue
            links.append({'url': target, 'text': str(link.get('text', ''))[:180]})
            self.allowed_urls.add(target)
        rows = self._ingest(result, source)
        for row in rows:
            row['source_links'] = links
        return {'url': url, 'candidates': self._catalogue_entries(rows),
                'links': links[(link_page-1)*12:link_page*12], 'link_count': len(links),
                'next_link_page': link_page+1 if len(links)>link_page*12 else None,
                'availability': 'search_results' if result.get('kind') == 'results' else 'article_body' if any(r.get('sections') for r in rows) else 'original_abstract_only' if any(r.get('abstract') for r in rows) else 'navigation_only',
                'status': result.get('message') or '页面已取得；正文需按来源编号另行选读。'}

    def _load(self, source):
        paper = self.papers.get(source)
        if not paper:
            raise ValueError('来源不存在')
        if not paper.get('fetch_checked'):
            self.open_source(paper['url'], source)
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
        # Browser sources must never fall back to TinyFish, which has no local session.
        return super()._load(source)
