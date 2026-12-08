var zraT =
  typeof ZRAI18n !== 'undefined'
    ? (...args) => ZRAI18n.t(...args)
    : (s, ...values) =>
        s.replace(/\{(\d+)\}/g, (m, n) =>
          values[n] == null ? m : String(values[n])
        );
('use strict');
const BUILD = '20261206.fulltext1';
const statusEl = document.getElementById('status');
const connectButton = document.getElementById('connect');
const disconnectButton = document.getElementById('disconnect');
let busy = false,
  actionError = '',
  refreshing = false,
  updating = false;
async function refresh() {
  if (refreshing || updating) return;
  refreshing = true;
  try {
    const state = await chrome.runtime.sendMessage({ type: 'status' });
    if (state.error && !state.tabs) throw Error(state.error);
    // Unpacked updates replace files while the old worker remains alive.
    // Browser-level consent lives in storage.local and survives this reload.
    if (state.build !== BUILD) {
      const saved = await chrome.storage.local.get('reloadAttempt');
      if (saved.reloadAttempt === BUILD)
        throw Error(zraT('连接组件更新尚未生效，请刷新扩展后重试'));
      updating = true;
      statusEl.textContent = zraT('正在应用连接组件更新，请重新打开此小窗。');
      await chrome.storage.local.set({ reloadAttempt: BUILD });
      chrome.runtime.reload();
      return;
    }
    const linked = state.enabled;
    const linkedReady = linked && state.connected && !state.error;
    connectButton.disabled = busy || linkedReady;
    disconnectButton.disabled = busy || !linked;
    connectButton.textContent = busy
      ? zraT('正在处理…')
      : linkedReady
        ? zraT('浏览器已连接')
        : linked
          ? zraT('立即重试连接')
          : zraT('授权并连接浏览器');
    statusEl.textContent =
      zraT(actionError || state.error) ||
      (linked
        ? state.connected
          ? zraT(
              '浏览器已连接。回到 Zotero 开启 online search，直接说明要检索的网站，无需逐页连接。'
            )
          : zraT('正在自动连接本机运行组件…')
        : zraT('首次授权一次，即可在此浏览器中按任务检索和阅读。'));
  } finally {
    refreshing = false;
  }
}
connectButton.onclick = async () => {
  if (busy) return;
  busy = true;
  actionError = '';
  connectButton.disabled = true;
  connectButton.textContent = zraT('正在连接…');
  try {
    if (!(await chrome.permissions.request({ origins: ['https://*/*'] })))
      throw Error(zraT('未授予浏览器访问权限，尚未连接'));
    const result = await chrome.runtime.sendMessage({ type: 'connect' });
    if (result.error) throw Error(result.error);
  } catch (e) {
    actionError = e.message;
  } finally {
    busy = false;
    await refresh().catch((e) => (statusEl.textContent = zraT(e.message)));
  }
};
disconnectButton.onclick = async () => {
  if (busy) return;
  busy = true;
  actionError = '';
  try {
    const result = await chrome.runtime.sendMessage({ type: 'disconnect' });
    if (result.error) throw Error(result.error);
  } catch (e) {
    actionError = e.message;
  } finally {
    busy = false;
    await refresh().catch((e) => (statusEl.textContent = zraT(e.message)));
  }
};
async function startPopup() {
  const saved = await chrome.storage.local.get('uiLocale');
  if (typeof ZRAI18n !== 'undefined') {
    ZRAI18n.init(
      saved.uiLocale || 'auto',
      chrome.i18n?.getUILanguage?.() || navigator.language
    );
    document.documentElement.lang = ZRAI18n.locale;
    document.title = zraT('连接浏览器');
    ZRAI18n.staticDOM(document.body);
  }
  await refresh().catch((e) => (statusEl.textContent = zraT(e.message)));
  setInterval(
    () => refresh().catch((e) => (statusEl.textContent = zraT(e.message))),
    1000
  );
}
startPopup().catch((e) => (statusEl.textContent = zraT(e.message)));
