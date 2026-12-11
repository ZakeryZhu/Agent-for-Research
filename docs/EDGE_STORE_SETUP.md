# Edge companion setup / Edge 配套扩展安装

## Browser 0.2.11 preview / 0.2.11 预览

The browser update connects automatically after the browser installation/update permission prompt. There is no separate extension connect or PDF-authorization step. For the complete current Windows search/PDF functionality, use the [tested Windows review companion](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/browser-v0.2.11-review) and its README-REVIEW.md. Extract it to a new folder, run 启动科研助手.exe, then install the included Zotero 0.3.47 XPI. The internal runtime version is 0.3.61 with the listed preview fixes; this preview is not the stable desktop update channel. Do not overwrite an existing installation or replace a newer development build. The publicly available 0.3.63 compatibility release below remains suitable for basic browser connection but predates the new CNKI download handoff and general browser-search routing. On that older component, prepare the native host once in Zotero settings; the new extension itself connects automatically after browser consent. A deliberate pause persists until Resume connection. macOS live validation was not performed for the Windows preview.

浏览器更新在接受浏览器安装／更新权限后自动连接，无需再点扩展内的连接或 PDF 授权按钮。完整新版 Windows 检索与 PDF 功能请使用[已实测审核组件](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/browser-v0.2.11-review)，按其中 README-REVIEW.md 完整解压到新目录，先运行“启动科研助手.exe”，再安装随包的 Zotero 0.3.47 XPI。内部运行版本仍为 0.3.61，包含所列预览修复；不替换稳定更新通道，不要覆盖已有安装或新版开发构建。下面的 0.3.63 兼容版保留基本连接功能，但早于本轮知网下载交接和浏览器公网检索分流；该旧组件需在 Zotero 设置准备一次本机连接，新扩展接受浏览器权限后会自动连接。手动暂停后需主动恢复。Windows 预览未进行 macOS 实测。


The extension connects Microsoft Edge to Agent for Research in Zotero. It requires the desktop component and does not include model credentials or journal subscriptions. Store availability depends on Microsoft review.

## English

1. Install Zotero Desktop: 64-bit Windows, or native Apple Silicon on macOS 15 or later.
2. Download `zotero-research-agent-0.3.49.xpi` from the [0.3.63 compatibility release](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.63). In Zotero select **Tools → Plugins → gear → Install Plugin From File…**. Leave Zotero open until the matching runtime finishes downloading and starts. Older native components may reject the Edge store identity.
3. In **Zotero Settings → Agent for Research → Online literature search**, use the button that prepares and opens the browser extension folder. This registers the native connection for Edge. Close the folder when using the store version; do not also load an unpacked copy.
4. Install the Edge Add-ons extension and accept its installation/update permissions. Version 0.2.11 automatically connects when the local host is available; no popup action or separate PDF authorization is needed. Connection status needs no model key.
5. For AI research, configure a chat model and its credentials in Zotero. Enable online search in chat. For a public test, open `https://arxiv.org/abs/1706.03762` in the connected Edge browser and ask: **Use the connected browser to read https://arxiv.org/abs/1706.03762. Give the paper title and summarize the abstract. State that this is an abstract, not the full paper.** This public page needs no academic login. Generated answers require a model; any provider charges are separate.
6. Disconnect from the popup to stop browser access. Disconnect persists until you reconnect. You can also revoke website access or uninstall the extension in Edge. Complete website login, CAPTCHA and access checks yourself.

If no native host is found, confirm runtime 0.3.63 is running and repeat step 3. Follow the runtime upgrade prompt if an older background service is still running. Keep your Zotero library, conversations and indexes. If you already use a development build containing additional client features, retain that installation instead of replacing it with this compatibility build.

## 简体中文

1. 安装 Zotero 桌面版：Windows 64 位，或 macOS 15 及以上的 Apple Silicon 原生版。
2. 在 [0.3.63 兼容发布](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.63)下载 `zotero-research-agent-0.3.49.xpi`，在 Zotero“工具 → 插件 → 齿轮 → 从文件安装插件”中安装。保持 Zotero 开启，等待配套运行组件下载并启动。旧组件可能不接受 Edge 商店版扩展的身份。
3. 在“Zotero 设置 → Agent for Research → 在线文献检索”中，点击准备并打开浏览器扩展文件夹的按钮，完成 Edge 本机连接注册。使用商店版时，关闭打开的文件夹即可，无需同时加载开发版。
4. 安装 Edge 商店扩展并接受浏览器安装／更新权限。0.2.11 在本机组件可用后自动连接，无需点扩展小窗或单独授权 PDF；检查连接不需要模型 Key。
5. 在 Zotero 中配置聊天模型和凭证，再启用联网检索。可测试公开页面 `https://arxiv.org/abs/1706.03762`：“通过已连接浏览器读取这个链接，给出论文标题并概括摘要，明确说明这是摘要而非全文。”公开页面无需学术账号，生成回答需要模型，模型费用另计。
6. 可在弹窗断开连接，或在 Edge 中撤销权限、卸载扩展。手动断开后，需再次手动连接。网站登录、验证码与访问检查由本人完成。

找不到本机组件时，确认运行组件为 0.3.63，再执行第 3 步。旧后台仍在运行时，按 Zotero 的升级提示操作。无需删除文献库、聊天或索引。已使用包含更多客户端功能的开发版时，请保留原安装，不用此兼容包覆盖。

[Data and privacy / 数据与隐私](BROWSER_PRIVACY.md) · [Support / 问题反馈](https://github.com/ZakeryZhu/Agent-for-Research/issues)
