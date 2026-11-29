const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict'),path=require('path');
const source=fs.readFileSync(path.join(__dirname,'../browser-extension/background.js'),'utf8');
const build=source.match(/const BUILD='([^']+)'/)[1];
function event(){return {handlers:[],addListener(f){this.handlers.push(f);}};}
const messages=[],scripts=[],navigations=[],created=[],approvedSites=new Set(['https://*/*']),map=new Map([[21,{id:21,url:'https://kns.cnki.net/search',title:'CNKI',status:'complete'}]]);
const port={onDisconnect:event(),onMessage:event(),postMessage(m){messages.push(m)},disconnect(){}};
let searchDone=false,wosSearch=false,wosLoaded=3,articleShells=0,entrySnapshots=0;
const chrome={storage:{local:{get:async()=>({}),set:async()=>{},remove:async()=>{}},session:{get:async()=>({}),set:async()=>{},remove:async()=>{}}},runtime:{id:'test-extension',onMessage:event(),onStartup:event(),connectNative:()=>port},action:{setBadgeText:()=>{}},alarms:{create:async()=>{},clear:async()=>{},onAlarm:event()},permissions:{onRemoved:event(),contains:async({origins})=>origins.every(x=>approvedSites.has(x)||approvedSites.has('https://*/*'))},tabs:{
 query:async()=>Array.from(map.values()),get:async id=>{if(!map.has(id))throw Error('closed');return map.get(id)},update:async(id,args)=>{navigations.push({id,...args});Object.assign(map.get(id),args);return map.get(id)},
 create:async args=>{const t={id:99,windowId:7,status:'complete',title:'Paper',...args};map.set(99,t);created.push(t);return t;},onCreated:event(),onRemoved:event(),onUpdated:event()},
 windows:{get:async()=>({state:'normal'}),update:async()=>({})},
 scripting:{executeScript:async({target,args})=>{scripts.push({tab:target.tabId,action:args[0]});
 if(target.tabId===99&&map.get(99).url.includes('/full-record/')){
   articleShells++;
   return [{result:{kind:articleShells<=5?'navigation':'article',loading:false,url:map.get(99).url,
    candidates:articleShells<=5?[]:[{title:'Rhetoric 1',url:map.get(99).url,abstract:'Actual abstract'}]}}];
 }
 if(target.tabId===33){
   if(args[0]==='search_entry')return [{result:map.get(33).url.includes('/record/')?{navigate:'https://www.webofscience.com/wos/woscc/smart-search'}:{ready:true}}];
   if(args[0]==='search'){if(wosSearch)return [{result:{reuse_results:true}}];wosSearch=true;return [{result:{acted:true}}]}
   if(args[0]==='materialize_results'){
     const offset=args[1].offset;if(offset>=10)return [{result:{done:true}}];
     wosLoaded=Math.max(wosLoaded,offset+1);return [{result:{ready:true,count:10}}];
   }
   if(!wosSearch){entrySnapshots++;return [{result:{kind:entrySnapshots<=5?'results':'navigation',search_ready:entrySnapshots>5,loading:false,url:map.get(33).url,
     candidates:entrySnapshots<=5?[{title:'Old result',url:'https://www.webofscience.com/record/old'}]:[]}}];}
   return [{result:{kind:'results',loading:true,url:map.get(33).url,candidates:Array.from({length:wosSearch?wosLoaded:0},(_,n)=>({title:'Rhetoric '+n,url:'https://www.webofscience.com/record/'+n}))}}];
 }
 if(args[0]==='search'||args[0]==='next'){searchDone=true;return [{result:{acted:true}}];}
 return [{result:{kind:target.tabId===99?'article':'results',url:map.get(target.tabId).url,candidates:searchDone?[{title:'New',url:'https://kns.cnki.net/record'}]:[]}}];}}};
const context={chrome,URL,Map,Set,Promise,navigator:{userAgent:process.argv[2]==='Edge'?'Edg/143':'Chrome/143'},clearTimeout,setTimeout:(fn,ms)=>setTimeout(fn,ms>=350?2:ms),importScripts(){},researchPage(){}};
vm.createContext(context);vm.runInContext(source,context);
const request=m=>new Promise(resolve=>chrome.runtime.onMessage.handlers[0](m,{id:'test-extension'},resolve));
const command=c=>port.onMessage.handlers[0]({command:c});
async function wait(fn){for(let i=0;i<300;i++){if(fn())return;await new Promise(r=>setTimeout(r,2));}throw Error('timeout');}
(async()=>{
 await request({type:'connect',tab:21});await wait(()=>messages.some(m=>m.type==='hello'));
 assert.equal(messages.find(m=>m.type==='hello').browser,process.argv[2]||'Chrome');
 command({id:'s',tab_id:21,action:'search',query:'阎连科'});await wait(()=>messages.some(m=>m.id==='s'));
 assert.equal(messages.find(m=>m.id==='s').result.kind,'results');
 command({id:'open',tab_id:21,action:'open',url:'https://kns.cnki.net/record'});await wait(()=>messages.some(m=>m.id==='open'));
 assert.equal(created.length,1);assert.equal(map.get(21).url,'https://kns.cnki.net/search');assert.equal(messages.find(m=>m.id==='open').result.kind,'article');
 command({id:'page2',tab_id:21,action:'next'});await wait(()=>messages.some(m=>m.id==='page2'));
 assert.ok(scripts.some(m=>m.tab===21&&m.action==='next'));assert.equal(created.length,1);
 command({id:'unapproved',tab_id:21,action:'open',url:'https://127.0.0.1/paper'});await wait(()=>messages.some(m=>m.id==='unapproved'));
 assert.ok(messages.find(m=>m.id==='unapproved').result.error.includes('HTTPS'));assert.equal(created.length,1);
 command({id:'cancelled',tab_id:21,action:'open',url:'https://kns.cnki.net/other'});command({action:'cancel',target:'cancelled',tab_id:21});
 await new Promise(r=>setTimeout(r,60));assert.ok(messages.some(m=>m.id==='cancelled'&&m.result.status==='cancelled'));assert.ok(!messages.some(m=>m.id==='cancelled'&&m.result.kind));
 command({id:'wrong-tab',tab_id:22,action:'snapshot'});await wait(()=>messages.some(m=>m.id==='wrong-tab'));
 assert.ok(messages.find(m=>m.id==='wrong-tab').result.error);assert.ok(!scripts.some(m=>m.tab===22));
 map.set(33,{id:33,windowId:7,url:'https://www.webofscience.com/record/123',title:'WoS',status:'complete'});
 // A newly opened WoS page works under the original browser authorization.
 command({id:'wos',tab_id:33,action:'search',query:'rhetoric'});await wait(()=>messages.some(m=>m.id==='wos'));
 assert.equal(messages.find(m=>m.id==='wos').result.candidates.length,10);
 assert.equal(map.get(33).url,'https://www.webofscience.com/wos/woscc/smart-search');assert.ok(entrySnapshots>5);
 assert.equal((await request({type:'status'})).build,build);
 command({id:'wos-open',tab_id:33,action:'open',url:'https://www.webofscience.com/wos/woscc/full-record/WOS:123'});await wait(()=>messages.some(m=>m.id==='wos-open'));
 assert.ok(articleShells>5);assert.equal(messages.find(m=>m.id==='wos-open').result.kind,'article');
 assert.equal(messages.find(m=>m.id==='wos-open').result.candidates[0].abstract,'Actual abstract');
 command({id:'wos-retry',tab_id:33,action:'search',query:'rhetoric'});await wait(()=>messages.some(m=>m.id==='wos-retry'));
 assert.equal(messages.find(m=>m.id==='wos-retry').result.candidates.length,10);
 assert.ok(scripts.some(m=>m.tab===33&&m.action==='materialize_results'));
 await request({type:'disconnect',tab:33});
 await request({type:'disconnect',tab:21});assert.equal((await request({type:'status'})).tabs.length,0);
 console.log('PASS: native handshake, browser-authorized search, separate reading tab, pagination preserved, private URL rejected, cancel/late result, closed tab, WoS lazy rows, disconnect');
})().catch(e=>{console.error(e);process.exitCode=1});
