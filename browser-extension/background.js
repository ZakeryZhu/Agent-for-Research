'use strict';
importScripts('adapter.js');
const HOST='org.zoteroresearchagent.browser';
const BUILD='20261203.i18n1';
const ACCESS={origins:['https://*/*']},RECONNECT='browser-reconnect';
let port=null,connected=false,error='',enabled=false,epoch=0,retryTimer=null,retryDelay=1000,stateTimer=null;
let busy=new Set(),cancelled=new Set(),readingTabs=new Map(),lastTab=new Map(),openingTabs=new Map();
const ready=(async()=>{
  const saved=await chrome.storage.local.get('browserEnabled');
  enabled=saved.browserEnabled===true;
  // Old per-page permission is never silently expanded during an update.
  await chrome.storage.session.remove('approved');
  await chrome.storage.local.remove('pendingUpdate');
  if(enabled&&await chrome.permissions.contains(ACCESS)){await armReconnect();await connect();}
  else if(enabled)await disable();
})();
function validURL(value){
  const u=new URL(value),h=u.hostname;
  if(u.protocol!=='https:'||u.username||u.password||u.port&&u.port!=='443'||value.length>8192||
    !h.includes('.')||h.endsWith('.localhost')||h.endsWith('.local')||h.includes(':')||
    /^(?:0|10|127)\.|^169\.254\.|^192\.168\.|^172\.(?:1[6-9]|2\d|3[01])\.|^100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(h))throw Error('只允许公开 HTTPS 文献网址');
  return u;
}
async function permitted(url){const u=validURL(url);return chrome.permissions.contains({origins:[u.origin+'/*']});}
async function tabs(){
  if(!enabled)return [];
  const output=[],companions=new Set(readingTabs.values());let size=0;
  for(const t of await chrome.tabs.query({}))try{
    if(t.incognito||companions.has(t.id))continue;
    const url=validURL(t.url).href,title=(t.title||'').slice(0,200);
    size+=url.length*3+title.length*3+100;
    if(size>700000||output.length>=500)break;
    output.push({id:t.id,title,url,active:t.active===true,suspended:t.discarded===true||t.frozen===true,
      last_accessed:Number.isFinite(t.lastAccessed)?t.lastAccessed:0});
  }catch(_){}
  return output;
}
async function state(){const target=port,list=await tabs();if(target&&target===port&&enabled)target.postMessage({type:'state',tabs:list});}
function changed(){clearTimeout(stateTimer);stateTimer=setTimeout(()=>state().catch(()=>{}),150);}
async function armReconnect(){await chrome.alarms.create(RECONNECT,{periodInMinutes:1});}
function retry(){
  if(!enabled||retryTimer)return;
  retryTimer=setTimeout(()=>{retryTimer=null;connect().catch(()=>retry());},retryDelay);
  retryDelay=Math.min(retryDelay*2,30000);
}
async function disable(){
  enabled=false;epoch++;connected=false;error='';clearTimeout(retryTimer);retryTimer=null;
  await chrome.storage.local.set({browserEnabled:false});await chrome.alarms.clear(RECONNECT);
  const old=port;port=null;old?.disconnect();chrome.action.setBadgeText({text:''});
}
async function connect(){
  if(port||!enabled)return;
  if(!await chrome.permissions.contains(ACCESS)){await disable();error='浏览器授权已撤销，请重新授权连接浏览器';return;}
  if(port||!enabled)return;
  let target;
  try{target=chrome.runtime.connectNative(HOST);}catch(e){error=e.message;retry();return;}
  port=target;error='';const generation=++epoch;
  target.onDisconnect.addListener(()=>{
    if(port!==target)return;
    error=chrome.runtime.lastError?.message||'本机组件连接中断，正在自动重连';connected=false;port=null;epoch++;
    chrome.action.setBadgeText({text:'!'});retry();
  });
  target.onMessage.addListener(m=>{
    if(port!==target||!enabled)return;
    if(['en-US','zh-CN'].includes(m.ui_locale))chrome.storage.local.set({uiLocale:m.ui_locale});
    if(m.connected){connected=true;error='';retryDelay=1000;clearTimeout(retryTimer);retryTimer=null;chrome.action.setBadgeText({text:''});}
    if(m.error){error=m.error;connected=false;}
    if(m.command)run({...m.command,generation});
  });
  const list=await tabs();
  if(target===port&&enabled)target.postMessage({type:'hello',browser:/Edg\//.test(navigator.userAgent)?'Edge':'Chrome',tabs:list});
}
function active(c){return enabled&&c.generation===epoch&&!cancelled.has(c.id);}
function checkCommand(c){
  if(c&&!active(c))throw Error('浏览器操作已取消');
  if(c?.deadline&&Date.now()>=c.deadline)throw Error('网页操作等待超时，请稍后重试');
}
async function page(tab,action,payload,c){
  checkCommand(c);
  // Do not wait for document_idle: a loading background tab may never reach it.
  // A late injected action also checks this deadline before touching the page.
  const expiresAt=Math.min(Date.now()+12000,c?.deadline||Infinity);
  let timer;
  try{
    const inject=async()=>{
      for(let attempt=0;attempt<3;attempt++){
        checkCommand(c);
        const results=await chrome.scripting.executeScript({target:{tabId:tab},injectImmediately:true,func:researchPage,
          args:[action,{...payload,__expiresAt:expiresAt}]});
        if(results[0]?.result||!['snapshot','search_entry'].includes(action)||attempt===2)return results;
        // A document swap can finish injection without returning a value. Only
        // retry reads; a search/next click is never submitted twice here.
        await pause(250);
      }
    };
    const results=await Promise.race([
      inject(),
      new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('网页响应超时，未继续提交过期操作，请稍后重试')),Math.max(1,expiresAt-Date.now()));})
    ]);
    checkCommand(c);
    if(!results[0]?.result)throw Error('无法读取此页面，请确认当前网站访问权限');
    return results[0].result;
  }finally{clearTimeout(timer);}
}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function revealResearchTab(tabId,url,c){
  if(!/(^|\.)(?:webofscience\.com|cnki\.net)$/.test(new URL(url).hostname))return;
  // Both sites can be asleep in Chrome/Edge. Wake the task's own tab before
  // injecting; sleeping pages cannot reliably submit or render search results.
  checkCommand(c);
  const tab=await chrome.tabs.update(tabId,{active:true});
  checkCommand(c);
  const window=await chrome.windows.get(tab.windowId);
  checkCommand(c);
  await chrome.windows.update(tab.windowId,{focused:true,...(window.state==='minimized'?{state:'normal'}:{})});
}
function pageIdentity(p){return [p.url,p.query,p.page].join('|');}
function signature(p){return pageIdentity(p)+'|'+p.kind+'|'+!!p.no_results+'|'+p.candidates?.map(x=>x.url+'|'+x.title).join('\n');}
const normalizeQuery=q=>String(q||'').normalize('NFC').replace(/\s+/g,' ').trim().toLowerCase();
async function settle(c,before='',changed=false,target=c.tab_id){
  let last=null,stable=0;
  const expectedArticle=c.action==='open'&&/\/wos\/[^/]+\/full-record\/|\/kcms2?\//i.test(new URL(c.url).pathname);
  const searchHome=/\/wos\/[^/]+\/(?:smart|basic)-search\/?$|\/kns8s\/search\/?$/i;
  const expectedSearchHome=['entry','open'].includes(c.action)&&searchHome.test(new URL(c.url).pathname);
  const expectedResults=c.action==='search'||c.action==='next'||
    (c.action==='open'&&/\/wos\/[^/]+\/summary\//i.test(new URL(c.url).pathname));
  for(let n=0;n<100;n++){
    checkCommand(c);
    await pause(350);
    // A background request/ancillary resource may keep the browser's tab busy
    // after the site's result records are ready. Inspect the actual document.
    try{
      const result=await page(target,'snapshot',c.action==='search'?{query:c.query}:{},c);
      if(result.status==='needs_user')return result;
      const sig=signature(result);stable=last&&signature(last)===sig?stable+1:0;last=result;
      const contentReady=['results','article'].includes(result.kind)&&result.candidates?.length>0;
      const queryMatches=!result.query||c.action!=='search'||result.query_matches===true||normalizeQuery(result.query)===normalizeQuery(c.query);
      const homeReady=!expectedSearchHome||(result.search_ready&&result.url&&
        new URL(result.url).origin===new URL(c.url).origin&&searchHome.test(new URL(result.url).pathname));
      const resultsReady=!expectedResults||(result.kind==='results'&&(contentReady||result.no_results===true));
      // A reused companion tab may still expose the preceding document while
      // navigating. Only accept the requested route, with real loaded content.
      const checkTarget=c.action==='open'&&(expectedResults||expectedArticle)&&/(^|\.)webofscience\.com$/.test(new URL(c.url).hostname);
      const targetReady=!checkTarget||(result.url&&new URL(result.url).origin===new URL(c.url).origin&&
        new URL(result.url).pathname.replace(/\/$/,'')===new URL(c.url).pathname.replace(/\/$/,''));
      if((!result.loading||contentReady)&&queryMatches&&homeReady&&resultsReady&&targetReady&&(!expectedArticle||result.kind==='article')&&(!changed||sig!==before)&&stable>=2)return result;
    }catch(e){if(n>95)throw e;}
  }
  if(expectedResults||changed)throw Error('检索结果尚未载入完成或仍显示旧检索；未将页面外壳当作空结果，请稍后重试');
  if(expectedArticle)throw Error('文献详情尚未载入完成，请稍后重试；未把页面外壳计为已读文献');
  if(expectedSearchHome)throw Error('检索首页尚未载入完成，请稍后重试');
  return last||{error:'网页载入超时'};
}
async function collectResults(c,result,target=c.tab_id){
  if(result.kind!=='results'||!/(^|\.)webofscience\.com$/.test(new URL(result.url).hostname))return result;
  if(result.no_results)return result;
  const identity=pageIdentity(result);
  const found=new Map((result.candidates||[]).map(r=>[r.url,r]));
  const deadline=Date.now()+35000;
  for(let offset=0;offset<100;offset++){
    checkCommand(c);
    let step=await page(target,'materialize_results',{offset},c);
    if(step.status==='needs_user')return step;
    if(step.done)return {...result,candidates:Array.from(found.values())};
    for(let retry=0;!step.ready&&retry<50&&Date.now()<deadline;retry++){
      await pause(150);
      checkCommand(c);
      step=await page(target,'materialize_results',{offset},c);
      if(step.status==='needs_user')return step;
    }
    const current=await page(target,'snapshot',{},c);
    if(current.status==='needs_user')return current;
    if(pageIdentity(current)!==identity)throw Error('检索页在读取期间发生变化，请重新检索；未混入其他结果');
    for(const row of current.candidates||[])found.set(row.url,row);
    result=current;
    if(!step.ready||Date.now()>=deadline)return {...result,candidates:Array.from(found.values()),
      message:'当前页部分记录尚未载入；以下仅为实际取得的题录，不能视为本页全部结果。'};
  }
  return {...result,candidates:Array.from(found.values())};
}
async function prepareSearch(c){
  for(let n=0;n<3;n++){
    checkCommand(c);
    const entry=await page(c.tab_id,'search_entry',{},c);
    if(entry.status==='needs_user')return {...entry,retry_action:true};
    if(!entry.navigate)return null;
    const old=validURL((await chrome.tabs.get(c.tab_id)).url),dest=validURL(entry.navigate);
    const family=u=>['cnki.net','webofscience.com'].find(h=>u.hostname===h||u.hostname.endsWith('.'+h));
    if(!family(old)||family(old)!==family(dest)||!await permitted(dest.href))throw Error('检索入口不可用，请检查浏览器连接授权');
    checkCommand(c);await chrome.tabs.update(c.tab_id,{url:dest.href});
    const result=await settle({...c,action:'entry',url:dest.href});
    if(result.status==='needs_user')return {...result,retry_action:true};
  }
  throw Error('尚未到达可用的检索页，请先在网站中打开检索页面');
}
async function run(c){
  if(c.action==='cancel'){cancelled.add(c.target);return;}
  if(!active(c))return;
  c.deadline=Date.now()+80000;
  const targetPort=port;
  if(c.action==='create_tab'){
    let terminal;
    try{
      const url=validURL(c.url).href;
      if(!await permitted(url))throw Error('浏览器尚未授权连接');
      if(!active(c))return;
      const t=await chrome.tabs.create({url,active:false});
      openingTabs.set(t.id,url);
      terminal={tab:{id:t.id,url,title:t.title||''}};
    }catch(e){terminal={error:e.message};}
    finally{
      const wasCancelled=!active(c);cancelled.delete(c.id);
      if(enabled&&targetPort===port&&c.generation===epoch)
        targetPort?.postMessage({type:'result',id:c.id,result:wasCancelled?{status:'cancelled'}:terminal});
      state().catch(()=>{});
    }
    return;
  }
  if(busy.has(c.tab_id)){port?.postMessage({type:'result',id:c.id,result:{error:'此网页仍在完成上一次操作，请稍后重试'}});return;}
  busy.add(c.tab_id);let terminal;
  try{
    let t=await chrome.tabs.get(c.tab_id),result;
    if(t.incognito||!await permitted(t.url))throw Error('此网页不在已授权浏览器中');
    if(c.action==='open'){
      const target=validURL(c.url).href;
      if(!await permitted(target)){
        result={error:'浏览器的网站访问授权已被撤销，请重新授权连接浏览器。'};
      }else{
        // Keep the result list, query and pagination intact in the chosen tab.
        // Reading uses one reusable companion tab in the same browser profile.
        let read=readingTabs.get(c.tab_id);
        if(read)try{await chrome.tabs.get(read);}catch(_){read=null;}
        checkCommand(c);
        if(!read){read=(await chrome.tabs.create({url:target,active:false})).id;readingTabs.set(c.tab_id,read);}
        else if((await chrome.tabs.get(read)).url!==target){checkCommand(c);await chrome.tabs.update(read,{url:target});}
        await revealResearchTab(read,target,c);
        lastTab.set(c.tab_id,read);result=await collectResults(c,await settle(c,'',false,read),read);
      }
    }else if(c.action==='search'||c.action==='next'){
      lastTab.set(c.tab_id,c.tab_id);
      await revealResearchTab(c.tab_id,t.url,c);
      let opening=null;
      if(openingTabs.has(c.tab_id)){
        opening=await settle({...c,action:'entry',url:openingTabs.get(c.tab_id)});
        if(opening.status!=='needs_user')openingTabs.delete(c.tab_id);
      }
      const before=(opening?.status==='needs_user'?opening:null)||(c.action==='search'?await prepareSearch(c):null)||await page(c.tab_id,'snapshot',{},c);
      if(before.status==='needs_user')result={...before,retry_action:true};
      else{
        const acted=await page(c.tab_id,c.action,{query:c.query},c);
        result=(acted.reuse_results||acted.await_results)?await collectResults(c,await settle(c)):
          acted.acted?await collectResults(c,await settle(c,signature(before),true)):acted;
      }
    }else if(c.action==='snapshot'){
      const target=lastTab.get(c.tab_id)||c.tab_id;
      await revealResearchTab(target,(await chrome.tabs.get(target)).url,c);
      result=await page(target,'snapshot',{},c);
      if(result.kind==='results')result=await collectResults(c,result,target);
    }
    else throw Error('不支持的浏览器操作');
    terminal=result;
  }catch(e){terminal={error:e.message};}
  finally{
    const wasCancelled=!active(c);
    busy.delete(c.tab_id);cancelled.delete(c.id);
    // Terminal replies release the backend queue. Publish only after the old
    // runner is finished, including cancellation; never send results to a new host.
    if(enabled&&targetPort===port&&c.generation===epoch)
      targetPort?.postMessage({type:'result',id:c.id,result:wasCancelled?{status:'cancelled'}:terminal});
    state().catch(()=>{});
  }
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(s.id!==chrome.runtime.id)return;
  (async()=>{
    await ready;
    if(m.type==='status')return {build:BUILD,enabled,connected,error,tabs:await tabs()};
    if(m.type==='connect'){
      if(!await chrome.permissions.contains(ACCESS))throw Error('请先一次性授予浏览器的网站访问权限');
      enabled=true;await chrome.storage.local.set({browserEnabled:true});await armReconnect();
      clearTimeout(retryTimer);retryTimer=null;retryDelay=1000;
      if(port)await state();else await connect();return {ok:true};
    }
    if(m.type==='disconnect'){await disable();return {ok:true};}
    return {error:'未知请求'};
  })().then(reply,e=>reply({error:e.message}));return true;
});
chrome.tabs.onRemoved.addListener(id=>{
  readingTabs.delete(id);lastTab.delete(id);openingTabs.delete(id);
  for(const [base,read] of readingTabs)if(read===id){readingTabs.delete(base);lastTab.delete(base);}
  changed();
});
chrome.tabs.onCreated.addListener(changed);
chrome.tabs.onActivated?.addListener(changed);
chrome.tabs.onUpdated.addListener((id,info)=>{if(info.url||info.status==='complete'||info.title||'discarded' in info||'frozen' in info)changed();});
chrome.alarms.onAlarm.addListener(alarm=>{if(alarm.name===RECONNECT)ready.then(()=>connect()).catch(()=>{});});
chrome.runtime.onStartup.addListener(()=>ready.then(()=>connect()).catch(()=>{}));
chrome.permissions.onRemoved.addListener(()=>ready.then(async()=>{
  if(enabled&&!await chrome.permissions.contains(ACCESS))await disable();
}).catch(()=>{}));
