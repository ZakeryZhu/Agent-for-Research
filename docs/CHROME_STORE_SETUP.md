# Chrome companion setup / Chrome 配套扩展安装

## Browser 0.2.11 preview / 0.2.11 预览

The browser update connects automatically after the browser installation/update permission prompt. There is no separate extension connect or PDF-authorization step. For the complete current Windows search/PDF functionality, use the [tested Windows review companion](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/browser-v0.2.11-review) and its README-REVIEW.md. Extract it to a new folder, run 启动科研助手.exe, then install the included Zotero 0.3.47 XPI. The internal runtime version is 0.3.61 with the listed preview fixes; this preview is not the stable desktop update channel. Do not overwrite an existing installation or replace a newer development build. The publicly available 0.3.63 compatibility release below remains suitable for basic browser connection but predates the new CNKI download handoff and general browser-search routing. On that older component, prepare the native host once in Zotero settings; the new extension itself connects automatically after browser consent. A deliberate pause persists until Resume connection. macOS live validation was not performed for the Windows preview.

浏览器更新在接受浏览器安装／更新权限后自动连接，无需再点扩展内的连接或 PDF 授权按钮。完整新版 Windows 检索与 PDF 功能请使用[已实测审核组件](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/browser-v0.2.11-review)，按其中 README-REVIEW.md 完整解压到新目录，先运行“启动科研助手.exe”，再安装随包的 Zotero 0.3.47 XPI。内部运行版本仍为 0.3.61，包含所列预览修复；不替换稳定更新通道，不要覆盖已有安装或新版开发构建。下面的 0.3.63 兼容版保留基本连接功能，但早于本轮知网下载交接和浏览器公网检索分流；该旧组件需在 Zotero 设置准备一次本机连接，新扩展接受浏览器权限后会自动连接。手动暂停后需主动恢复。Windows 预览未进行 macOS 实测。


The Chrome extension is a companion to Agent for Research in Zotero. It is not a standalone AI service and does not include a model subscription. Store availability depends on Chrome Web Store review.

浏览器扩展需要配合 Zotero 中的 Agent for Research 使用，并非独立 AI 服务，不附带模型套餐。商店是否可安装取决于 Chrome Web Store 审核状态。

## English

1. Install Zotero Desktop (64-bit Windows, or native Apple Silicon on macOS 15+).
2. Use the **Chrome-store-compatible [0.3.62 release](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.62)** and its `zotero-research-agent-0.3.48.xpi`. In Zotero, select **Tools → Plugins → gear → Install Plugin From File…**. Leave Zotero open while the matching local runtime downloads and starts. This version registers both the development and store extension identities; older native components may reject the store extension.
3. Open **Zotero Settings → Agent for Research → Online literature search**. Use the browser preparation button that registers the local browser host and opens the extension folder. For the store version, close this folder; **do not load the unpacked copy as well**. This registration step is still required.
4. Install the Chrome Web Store extension and accept its installation/update permissions. Version 0.2.11 automatically connects when the local host is available; no popup action or separate PDF authorization is needed.
5. To run AI research, configure a chat model and its credentials in Zotero. The extension itself requires no developer account, paid extension license or academic subscription. Model services and subscription websites have their own requirements and charges.
6. Enable online search in the Zotero chat. For a public-page example, open `https://arxiv.org/abs/1706.03762` in the connected browser and ask: **Use the connected browser to read https://arxiv.org/abs/1706.03762. Give the paper title and summarize its abstract. State explicitly that this is an abstract, not the full paper.** No arXiv login is required for this public abstract page. A model is required for the generated answer; connection status can be checked without a model key.
7. Disconnect using the popup when finished. Disconnect persists across restarts until you reconnect. Website access can also be revoked in Chrome's extension settings. Website logins and verification challenges must be completed by the user.

If the popup cannot find the native host, confirm that runtime 0.3.62 is running and repeat step 3. If an older service cannot exit automatically, finish active tasks and follow the Zotero runtime upgrade prompt. Do not delete your conversations, indexes or Zotero library to repair a browser connection. Do not install this compatibility build over a newer development build with additional features.

## 简体中文

1. 安装 Zotero 桌面版：Windows 64 位，或 macOS 15 及以上的 Apple Silicon 原生版。
2. 下载 **[支持商店版扩展的 0.3.62 安装包](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.62)** 中的 `zotero-research-agent-0.3.48.xpi`。在 Zotero 的“工具 → 插件 → 齿轮 → 从文件安装插件”中安装，保持 Zotero 开启，等待配套本地组件下载并启动。旧组件可能不接受商店版扩展的身份。
3. 在“Zotero 设置 → Agent for Research → 在线文献检索”中，点击准备并打开浏览器扩展文件夹的按钮。此步骤会注册本机连接组件。使用商店版时，关闭打开的文件夹即可，**无需再加载解压后的开发版扩展**。
4. 安装 Chrome 商店扩展并接受浏览器安装／更新权限。0.2.11 在本机组件可用后自动连接，无需点扩展小窗或单独授权 PDF。
5. 在 Zotero 中配置聊天模型和所需凭证，再开启聊天中的联网检索。扩展本身免费，无需开发者账号；模型服务与需要订阅的网站另有费用及使用条件。
6. 可用公开页面 `https://arxiv.org/abs/1706.03762` 测试：“请通过已连接的浏览器读取这个链接，给出论文标题并概括摘要，明确说明这是摘要而非全文。”生成回答需要模型；仅检查浏览器连接不需要模型 Key。
7. 可在弹窗中断开连接，或在 Chrome 扩展设置中撤销网站访问权限。断开后不会自行恢复，需再次手动连接。网站登录与验证码由用户本人完成。

找不到本机组件时，确认运行组件版本为 0.3.62，再执行第 3 步。若旧后台无法自动退出，先完成任务，再按 Zotero 的升级提示操作。无需删除聊天、索引或文献库。已有包含更多功能的新版开发构建时，不要用这个兼容发布包覆盖。

[Browser data and privacy / 浏览器数据与隐私](BROWSER_PRIVACY.md) · [Report a problem / 反馈问题](https://github.com/ZakeryZhu/Agent-for-Research/issues)
