# Connect Chrome or Edge for literature search

The browser extension searches the public web and lets the agent use a signed-in browser for Web of Science (WoS), CNKI and supported publisher pages. It works without a TinyFish key. Reading local PDFs only requires the Zotero plugin. TinyFish cloud search can also be used independently without a connected browser.

Turn off **Enable TinyFish** in **Settings → Web search** to route new questions directly through the connected browser. The key remains saved for later; saving or testing it does not turn the service back on.

中文：在「设置 → 联网检索」关闭 TinyFish 后，新问题直接使用已连接的浏览器，支持普通联网检索和指定网站检索。Key 仍会保留，保存或测试 Key 不会重新启用 TinyFish。

## Install the optional extension

**Store links / 商店直达：** [Chrome Web Store / Chrome 商店](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) · [Microsoft Edge Add-ons / Edge 商店](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg)

1. In Zotero, open **Settings → Agent for Research → Web search** and click **Chrome** or **Edge**, or use a direct store link above. Install in the matching browser.
2. When installing version 0.2.11, accept the browser's installation permissions. The extension connects automatically when Zotero's local component is available; HTTPS access and downloaded-PDF reading are included in that prompt. No extension-popup action or Zotero refresh is needed. The local component prepares its native bridge automatically at startup.

中文：扩展 0.2.11在安装时统一通过浏览器提示申请网站访问与 PDF 下载权限，安装后自动连接 Zotero 本地组件，无需再点击扩展里的授权按钮或刷新连接。本地组件启动时会自动准备连接。也可以通过商店直达链接安装。

When an update adds required permissions, Chrome or Edge may disable the extension until you accept the browser's update prompt; that browser confirmation cannot be skipped.

中文：旧版升级若新增必需权限，浏览器可能暂停扩展，直到用户确认更新权限；这项浏览器确认不能省略。

Set up each browser once. Store-installed extensions update through their respective stores; publishing changes to the repository or updating the Zotero plugin does not update the browser extension. New tabs and browser/backend restarts reuse existing authorization. A manual disconnect persists until you reconnect.

## Search and read

In an API chat, click the **globe** next to the screenshot button to allow web search for that conversation. New conversations start with web search off. If the globe is dimmed, click it to open **Web search** settings. After connecting a browser, return to the chat and check the globe's tooltip.

在 API 聊天中，点击截图按钮旁的**地球图标**即可允许当前会话按需联网。新会话默认关闭联网。图标变淡时，点击可直接打开「联网检索」设置。连接浏览器后，回到聊天框，把鼠标悬停在图标上即可查看开关状态。

Name a site in your question. For example, ask “Search Web of Science for rhetoric and summarize three abstracts,” or ask for CNKI publications on a specific topic. A task can search both sites, retaining separate page positions and a shared source list. You can also provide a known article URL. Leave the site unspecified to use public web search.

When public search is unavailable, the task can continue in a dedicated Bing tab in a browser that was already connected when the task started. No additional per-site switch is needed. A missing TinyFish key also uses this browser route. If search succeeds but TinyFish cannot fetch the source pages, the candidates are retained and selected sources are opened in the browser instead. Progress shows the transition in the selected interface language. A service that failed is skipped for the remainder of that task; a new task can try it again. Browser search results are web candidates, not proof of a scholarly paper or readable full text.

The agent reuses or opens the target site's search tab and a separate reading tab. Search, pagination and reading run without activating tabs or focusing the browser. Only a detected login, CAPTCHA or other required manual step brings its page forward, once per interruption. Completing a task never minimizes the browser. Temporary tabs created by that task are closed when unused; original tabs, tabs you selected, and pages awaiting your action stay open. A disconnected or unavailable target is reported in the task. An explicitly requested institutional site is not replaced with a public search when it fails. Waiting is bounded by the task's time limit.

中文：检索、翻页和阅读默认在后台执行，不主动切换标签页或抢占浏览器焦点。遇到登录、验证码等需要手动操作的步骤时才显示对应页面，同一次等待不反复弹出。任务结束不会最小化浏览器，只清理任务创建且未被你接手的临时标签页；你原有的网页和等待操作的页面会保留。

WoS Smart Search, Basic/Fielded Search and CNKI results support search and pagination. The extension waits for actual records and distinguishes search snippets, original abstracts and body passages. Existing institutional access can be used to read PDFs; the extension never purchases access. CAJ-only documents are not treated as readable PDFs.

The extension uses CNKI's actual PDF download control. Only the current task's download is matched; its temporary PDF is checked for size, format and title, read by the local runtime, then removed. No download-history scan is performed. Download permission is included in the browser's installation or update prompt.

中文：浏览器扩展通过知网页面上的原生 PDF 下载入口获取正文，只匹配本次任务的下载；本地组件校验文件大小、格式和题名后读取并清理临时文件，不扫描下载历史。下载权限合并到浏览器安装或更新提示中。

## Data and access

The bridge connects to the local service through native messaging. Its pairing token stays local. It carries out predefined search, next-page, open-record and read operations on the target site and retrieved source URLs. Webpage text is research material. The bridge does not execute scripts or selectors supplied by a model, read passwords or cookies, export browser storage, or send the browser's signed-in state to TinyFish.

The browser grants access to HTTPS sites. Internal services, browser settings pages and private windows are excluded. Unrequested page contents are not sent to the model. Relevant records, abstracts and requested text enter the task's context and are recorded as sources. WoS session parameters are removed from links when applicable. [Data and privacy](PRIVACY.md)

## Maintenance

Remove the extension to end browser access. Local Zotero research and TinyFish remain available. Developers can unregister the native host through `zotero_research.browser_install.uninstall()` using the installed runtime. For Windows builds, `scripts/build_browser.py` prepares the manifest and browser host. The native host accepts only the bundled development identity and the two verified store identities. The Chrome and Edge icons identify their respective browsers and belong to their respective owners.
