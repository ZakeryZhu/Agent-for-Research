'use strict';
const BUILD='20261127.2';
const statusEl=document.getElementById('status');
const connectButton=document.getElementById('connect');
const disconnectButton=document.getElementById('disconnect');
let busy=false,actionError='',refreshing=false,updating=false;
async function refresh(){
  if(refreshing||updating)return;
  refreshing=true;
  try{
    const state=await chrome.runtime.sendMessage({type:'status'});
    if(state.error&&!state.tabs)throw Error(state.error);
    // Unpacked updates replace files while the old worker remains alive.
    // Browser-level consent lives in storage.local and survives this reload.
    if(state.build!==BUILD){
      const saved=await chrome.storage.local.get('reloadAttempt');
      if(saved.reloadAttempt===BUILD)throw Error('连接组件更新尚未生效，请刷新扩展后重试');
      updating=true;statusEl.textContent='正在应用连接组件更新，请重新打开此小窗。';
      await chrome.storage.local.set({reloadAttempt:BUILD});
      chrome.runtime.reload();return;
    }
    const linked=state.enabled;
    const linkedReady=linked&&state.connected&&!state.error;
    connectButton.disabled=busy||linkedReady;
    disconnectButton.disabled=busy||!linked;
    connectButton.textContent=busy?'正在处理…':linkedReady?'浏览器已连接':linked?'立即重试连接':'授权并连接浏览器';
    statusEl.textContent=actionError||state.error||(linked?(state.connected?
      '浏览器已连接。回到 Zotero 开启 online search，直接说明要检索的网站，无需逐页连接。':'正在自动连接本机运行组件…'):'首次授权一次，即可在此浏览器中按任务检索和阅读。');
  }finally{refreshing=false;}
}
connectButton.onclick=async()=>{
  if(busy)return;
  busy=true;actionError='';connectButton.disabled=true;connectButton.textContent='正在连接…';
  try{
    if(!await chrome.permissions.request({origins:['https://*/*']}))throw Error('未授予浏览器访问权限，尚未连接');
    const result=await chrome.runtime.sendMessage({type:'connect'});
    if(result.error)throw Error(result.error);
  }catch(e){actionError=e.message;}
  finally{busy=false;await refresh().catch(e=>statusEl.textContent=e.message);}
};
disconnectButton.onclick=async()=>{
  if(busy)return;
  busy=true;actionError='';
  try{const result=await chrome.runtime.sendMessage({type:'disconnect'});if(result.error)throw Error(result.error);}
  catch(e){actionError=e.message;}
  finally{busy=false;await refresh().catch(e=>statusEl.textContent=e.message);}
};
refresh().catch(e=>statusEl.textContent=e.message);
setInterval(()=>refresh().catch(e=>statusEl.textContent=e.message),1000);
