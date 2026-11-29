/* This function runs in an isolated world. It never reads cookies, passwords,
   storage, hidden login fields, or arbitrary scripts supplied by an LLM. */
async function researchPage(action, payload={}) {
  const current=()=>{
    if(payload.__expiresAt&&Date.now()>=payload.__expiresAt)throw Error('网页操作已过期，未继续提交检索');
  };
  current();
  const visible=e=>{
    if(!e||!e.getClientRects().length)return false;
    for(let n=e;n&&n.nodeType===1;n=n.parentElement){
      const s=getComputedStyle(n);
      if(s.visibility==='hidden'||s.display==='none'||s.opacity==='0')return false;
    }
    return true;
  };
  const onScreen=e=>{if(!visible(e))return false;const r=e.getBoundingClientRect();
    return r.width>0&&r.height>0&&r.bottom>0&&r.right>0&&r.top<innerHeight&&r.left<innerWidth;};
  const all=(selector,root=document)=>Array.from(root.querySelectorAll(selector));
  const text=e=>(e?.innerText||'').replace(/\s+/g,' ').trim();
  const first=selector=>all(selector).find(visible);
  const meta=name=>document.querySelector('meta[name="'+name+'"],meta[property="'+name+'"]')?.content?.trim()||'';
  const year=s=>(String(s||'').match(/\b(?:18|19|20)\d{2}\b/)||[])[0]||null;
  const url=location.href, host=location.hostname;
  const publicLink=value=>{
    try{
      const u=new URL(value);
      // WoS gateway URLs can embed a session ID and HMAC. Expose the public
      // DOI/destination instead, without forwarding the browser's session URL.
      if(u.hostname.endsWith('webofscience.com')&&u.pathname==='/api/gateway'){
        if(u.searchParams.get('KeyAID'))return 'https://doi.org/'+u.searchParams.get('KeyAID');
        if(u.searchParams.get('DestURL'))return publicLink(u.searchParams.get('DestURL'));
        return '';
      }
      if(Array.from(u.searchParams.keys()).some(k=>/^(?:token|access_token|session|sid|srcappsid|hmac|authorization)$/i.test(k)))return '';
      u.searchParams.delete('captchaId');return u.protocol==='https:'?u.href:'';
    }catch(_){return '';}
  };
  const links=()=>all('a[href]').filter(visible).map(a=>({url:publicLink(a.href),text:text(a).slice(0,180)}))
    .filter(a=>a.url.startsWith('https:')&&a.text&&!/注销|退出登录|退出登入|登出|删除|购物车|购买|支付|sign out|log ?out|purchase|checkout/i.test(a.text))
    .filter((a,i,ar)=>ar.findIndex(b=>b.url===a.url)===i).slice(0,300);
  // Hidden captcha widgets and an ordinary personal sign-in link are not blocks.
  const gate=all('iframe[src*="captcha"],iframe[src*="recaptcha"],iframe[src*="hcaptcha"],.geetest_panel,.yidun_modal,.verifybox,#tCaptchaDyMainWrap,[role="dialog"]')
    .find(e=>onScreen(e)&&(/captcha|recaptcha|hcaptcha/i.test(e.getAttribute('src')||'')||/验证码|安全验证|拖动.*拼图|verify you are|checking your browser/i.test(text(e))));
  if(gate||(/\/verify\//.test(location.pathname)&&/安全验证/.test(document.title)))return {status:'needs_user',message:'请在原浏览器完成网页验证，完成后会继续。'};
  const password=all('input[type="password"]').find(visible);
  if(password && !first('#main-content tr td.name,.summary-record,.wx-tit h1,app-full-record'))
    return {status:'needs_user',message:'请在原浏览器完成登录，Agent 不读取账号或密码。',url};
  const cnki=host==='cnki.net'||host.endsWith('.cnki.net');
  const wos=host==='webofscience.com'||host.endsWith('.webofscience.com');
  if(host==='access.clarivate.com'&&/登录|登入|sign in|log in/i.test(text(first('body'))))
    return {status:'needs_user',message:'Web of Science 已跳转到登录页，请在原浏览器恢复机构登录后继续。'};
  // Use the applied result breadcrumb, never the editable search box. WoS
  // labels later searches "Refine results for" and keeps the older trail.
  const breadcrumbText=e=>{
    const copy=e.cloneNode(true);
    all('mat-icon,.mat-icon,.material-icons,[aria-hidden="true"],[hidden]',copy).forEach(n=>n.remove());
    return (copy.textContent||'').replace(/\s+/g,' ').trim();
  };
  const currentQuery=wos?all('.cdx-breadcrumb__list-item').filter(visible).map(breadcrumbText)
    .filter(t=>/^(?:Refine\s+)?Results for\s+/i.test(t)).at(-1)?.replace(/^(?:Refine\s+)?Results for\s+/i,'').trim():null;
  const normalizeQuery=q=>String(q||'').normalize('NFC').replace(/\s+/g,' ').trim().toLowerCase();
  const matchesQuery=(actual,requested)=>{
    const shown=normalizeQuery(actual),wanted=normalizeQuery(requested);
    if(shown===wanted)return true;
    // Basic/Fielded Search appends its field label to the result breadcrumb.
    // Keep the raw breadcrumb for identity; ignore only a known UI field suffix
    // when checking this exact submitted query, never arbitrary parentheses.
    const field=shown.match(/^(.*)\s+\((topic|title|author|all fields|abstract|author keywords|keywords plus|group author|author identifiers?|publication name|publication titles|doi|year published|publication year|address|affiliation|organizations?-enhanced|conference|language|document type|issn|funding agency|funding text|grant number|accession number|pubmed ?id)\)$/);
    return !!field&&normalizeQuery(field[1])===wanted;
  };
  const currentPage=wos?Number(document.querySelector('#snNextPageTop')?.value)||null:null;
  if(action==='search_entry'){
    if(wos&&currentPage>1){
      const home=first('a[href="/wos/woscc/smart-search"]');
      if(home)return {navigate:publicLink(home.href),url};
    }
    if((cnki&&first('#txt_search'))||(wos&&first('#composeQuerySmartSearch,[data-ta="search-criteria-input"]')))return {ready:true,url};
    const entry=cnki?(first('a[href*="/kns8s/search"]')||first('#highSearch')):
      wos?first('a[href="/wos/woscc/smart-search"]'):null;
    return entry?{navigate:publicLink(entry.href),url}:{ready:true,url};
  }
  if(action==='materialize_results'){
    // WoS initially renders only nearby records. Visit this page's placeholder
    // rows in order so that later records are not silently skipped by next-page.
    // The offset is supplied by our fixed transport, never by model code.
    const rows=wos?all('ul.records-list > li'):[];
    const offset=payload.offset;
    if(!Number.isInteger(offset)||offset<0||offset>=100)return {error:'无效的结果位置'};
    if(offset>=rows.length)return {done:true};
    const row=rows[offset];
    current();row.scrollIntoView({block:'center',behavior:'instant'});
    return {ready:!!row.querySelector('a[data-ta="summary-record-title-link"]'),count:rows.length};
  }
  async function submit(input,button,waitForReady=false){
    if(!input||!button)return {error:'当前网页没有可用的检索框。请先打开该网站的文献检索页面。',url};
    current();input.focus();const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
    setter.call(input,payload.query);input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
    // CNKI does not need WoS's asynchronous button validation. Timers inside
    // hidden tabs can be throttled to a minute, so do not add one for CNKI.
    if(waitForReady)await new Promise(resolve=>setTimeout(resolve,150));
    // Setting the input starts the site's own asynchronous validation. Do not
    // retype the query while waiting, which would restart its debounce timer.
    if(waitForReady)for(let n=0;n<30&&(button.disabled||button.getAttribute('aria-disabled')==='true');n++)
      await new Promise(resolve=>setTimeout(resolve,150));
    current();
    if(button.disabled||button.getAttribute('aria-disabled')==='true')return {error:'网页检索按钮尚未就绪，不能据此判定登录失效；请等待当前页面完成加载后重试。',url};
    current();button.click();return {acted:true,url};
  }
  if(action==='search'){
    if(cnki)return submit(first('#txt_search'),first('input.search-btn[type="button"]'));
    if(wos){const input=first('#composeQuerySmartSearch,[data-ta="search-criteria-input"]');
      if(currentQuery&&matchesQuery(currentQuery,payload.query)&&first('.summary-record'))return {reuse_results:true,url};
      // A submitted query may be visible before its lazy result rows appear.
      // WoS disables Search for that same query; wait instead of resubmitting.
      if(currentQuery&&matchesQuery(currentQuery,payload.query)&&/\/wos\/[^/]+\/summary\//i.test(location.pathname))return {await_results:true,url};
      const button=first('button[data-ta="run-search"]')||first('button[aria-label="Submit your question"]')||all('button',input?.closest('form')||document).find(e=>visible(e)&&text(e)==='Search');
      return submit(input,button,true);}
    return {error:'当前版本的站内检索适配 Web of Science 和知网。此站可读取已打开文献；请先在浏览器手动检索。',url};
  }
  if(action==='next'){
    const button=cnki?first('#PageNext'):wos?first('button[aria-label="Top Next Page"]'):null;
    if(!button||button.disabled||button.getAttribute('aria-disabled')==='true')return {error:'当前没有可用的下一页。',url};
    current();button.click();return {acted:true,url};
  }
  let candidates=[],has_next=false,kind='navigation';
  if(cnki){
    for(const row of all('#main-content tr')){
      const a=row.querySelector('td.name a');if(!a||!visible(a))continue;
      candidates.push({title:text(a),url:a.href,authors:all('td.author a',row).map(text),year:year(text(row.querySelector('td.date'))),venue:text(row.querySelector('td.source'))});
    }
    has_next=!!first('#PageNext');
    const h=first('.wx-tit h1');
    if(h){
      const bibliolink=all('a[href*="navi.cnki.net/knavi/detail"]').find(a=>visible(a)&&/^(?:19|20)\d{2}/.test(text(a)));
      const journal=bibliolink?.parentElement?.querySelector('a');
      candidates=[{title:text(h),url,authors:all('#authorpart a').filter(visible).map(text),year:year(text(bibliolink)),venue:text(journal).replace(/\s*\.\s*$/,''),abstract:text(first('#ChDivSummary'))}];kind='article';
    }
  }
  if(wos){
    for(const row of all('.summary-record')){
      const a=row.querySelector('a[data-ta="summary-record-title-link"]');if(!a||!visible(a))continue;
      const dates=all('[data-ta*="date"],.publication-date,.pub-date',row).map(text).join(' ');
      const rowText=text(row);
      candidates.push({title:text(a),url:a.href,authors:all('a[href*="/author/record/"]',row).map(text),year:year(dates),venue:text(row.querySelector('[data-ta="jcr-link-menu"]')).replace(/arrow_drop_down/g,''),snippet:rowText.slice(0,1000)});
    }
    const next=first('button[aria-label="Top Next Page"]');has_next=!!next&&!next.disabled&&next.getAttribute('aria-disabled')!=='true';
    const title=first('[data-ta="FullRTa-fullRecordtitle-0"]');
    if(title){
      const source=first('[data-ta="FullRTa-sourceLabel"]')?.parentElement;
      candidates=[{title:text(title),url,authors:all('[data-ta^="SumAuthTa-FrAuthStandard-author-"]').map(e=>text(e).replace(/^\(|\)$/g,'')),
        year:year(text(first('[data-ta="FullRTa-pubdate"]'))),venue:text(source?.querySelector('.source-title-display a')),
        abstract:text(first('[data-ta="FullRTa-abstract-basic"]'))}];
      kind='article';has_next=false;
    }
  }
  // Publisher semantic metadata is used only on article pages, never to promote
  // a result-list excerpt into an original abstract or full text.
  if(!candidates.length){
    const title=meta('citation_title')||meta('dc.Title');
    if(title){
      const authors=all('meta[name="citation_author"]').map(e=>e.content.trim()).filter(Boolean);
      const abstract=meta('citation_abstract')||text(first('[data-test="abstract"],section.abstract,.article-abstract,[role="doc-abstract"]'));
      candidates=[{title,url,authors,year:year(meta('citation_publication_date')||meta('citation_date')||meta('dc.Date')),venue:meta('citation_journal_title'),abstract}];kind='article';
      const body=first('[itemprop="articleBody"],[role="doc-body"]');
      if(body){
        let sections=[],heading='正文',parts=[];
        const flush=()=>{if(parts.length)sections.push({title:heading,text:parts.join('\n\n')});parts=[];};
        for(const e of all('h2,h3,p',body).filter(visible)){
          if(/^H/.test(e.tagName)){flush();heading=text(e);if(/references|bibliography|参考文献/i.test(heading))break;}
          else if(text(e))parts.push(text(e));
        }flush();
        let remaining=500000;for(const s of sections){s.text=s.text.slice(0,remaining);remaining-=s.text.length;}
        candidates[0].sections=sections.filter(s=>s.text);candidates[0].body_truncated=remaining===0;
      }
    }
  }
  if(candidates.length&&kind!=='article')kind='results';
  const loading=!!first('[aria-busy="true"],.loading-mask,mat-progress-bar');
  // An empty shell is not a zero-hit search. Require an explicit visible notice.
  const noResults=!loading&&!candidates.length&&kind!=='article'&&!!all('main,[role="main"],.no-results,.no-records').filter(visible)
    .find(e=>/(?:^|[\n.!?])\s*(?:No (?:results|records)(?: (?:were )?found)?|Your search (?:did not return|returned no) (?:any )?(?:results|records))\s*[.!?]?(?:\s|$)|未检索到相关(?:文献|结果)|没有找到相关结果/i.test(e.innerText||''));
  if(noResults)kind='results';
  return {url,kind,query:currentQuery,query_matches:payload.query&&currentQuery?matchesQuery(currentQuery,payload.query):null,page:currentPage,search_ready:!!first('#txt_search,#composeQuerySmartSearch,[data-ta="search-criteria-input"]'),candidates:candidates.slice(0,100),has_next,links:links(),loading,no_results:noResults,
    message:noResults?'网站明确返回无匹配结果。':kind==='navigation'?'页面已打开，但未识别为文献详情；可沿页面链接继续打开具体记录。':undefined};
}
if(typeof module!=='undefined')module.exports={researchPage};
