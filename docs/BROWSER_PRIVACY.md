Zotero Research Agent Browser — Privacy and data use
Last updated: 11 December 2026
Contact: kqmwutdy9073@gmail.com
Project: https://github.com/ZakeryZhu/Agent-for-Research

Purpose and components
This Chrome and Microsoft Edge extension connects your browser to the local Agent for Research component used by the Zotero plugin. Its purpose is to search and read scholarly material for research tasks you initiate. The desktop project's separate data policy covers library indexing, OCR and other desktop features.

Data handled
After you accept the browser's installation or update permissions, the extension connects automatically when the local component is available, unless you have paused it. While connected, the extension provides the local component with an inventory of supported open tabs: titles, URLs, tab identifiers, active/suspended state and last-accessed time. This enables the component to locate or reuse relevant research tabs. This is not a full browsing-history export, but it can include titles and URLs of currently open pages unrelated to a particular research task.

When a research task requests a page, the extension handles search queries, available bibliographic metadata, links, abstracts, article text and accessible PDF data. Such content may contain personal information present on the source page. It also handles connection state, UI language and research-operation status. It does not request the Chrome cookies or history API permissions, export stored browser passwords, or copy browser storage to the local research service. Website requests can still use browser-managed cookies to access material you are permitted to read.

Destinations and use
Tab metadata and requested research material travel through browser Native Messaging to the component on your computer. The extension does not send this information to a developer-operated collection server. Research queries go to the websites being searched. Requested research results and excerpts can then be sent by Agent for Research to the model service or agent client you configure, as part of your task's context. The actual recipient and its retention terms depend on your configuration; check that provider's privacy policy before using private material. The websites you visit also receive ordinary connection information, such as your IP address, under their own policies.

Retention and control
The extension keeps connection preferences and language settings in local extension storage in the browser. Tab inventories and operation state are maintained for the active connection. For a CNKI paper requested by a task, the extension uses the observed PDF download control and matches only that task's URL and download ID. The local component validates a fresh temporary file with a random task-specific name under Agent-for-Research in the browser download location, extracts the text and removes that copy. It does not scan download history or unrelated files, export cookies, accept download-security warnings or purchase access. Temporary PDF transfer buffers are released after use or expire; the desktop component may keep task results and excerpts as local research records. Disconnecting stops the extension connection but does not delete existing desktop records or data already received by your chosen provider. Manage local research history in Agent for Research and contact your selected provider about provider-side retention. You may disconnect using the popup, revoke site access in the browser, or uninstall the extension. Removing the extension does not uninstall the desktop component.

Limited Use
The use of information received from browser APIs adheres to the Chrome Web Store User Data Policy and Microsoft Edge Add-ons requirements, including its Limited Use requirements. Extension-derived user data is used for the disclosed research functionality and related operation. It is not sold, used for personalized advertising, provided to data brokers, or used for creditworthiness or lending decisions. Transfers to user-configured model services are for providing the requested research functionality. The extension does not provide the developer with access to read your local research records. If you request support, share only the diagnostic information you choose to disclose, after removing credentials and private research content.

Permissions and boundaries
Required HTTPS website access and downloads permission are disclosed in the browser's installation or update prompt; the extension has no separate connection or PDF-authorization step. The browser may require approval when an older version gains these permissions. Broad HTTPS access supports tasks that move between academic search sites and publisher domains that cannot be known in advance. Native Messaging connects the local desktop component; scripting runs packaged search/reading functions; storage remembers local preferences; alarms reconnect an authorized browser after interruptions. Research commands are predefined, rather than arbitrary model-generated scripts. Private/incognito tabs and unsupported internal/local URLs are excluded by the extension. Login, verification challenges and restricted content require your own access; the extension does not bypass access controls.

Updates and contact
Material changes to data practices will be reflected in this policy and disclosed in the product where required. Contact kqmwutdy9073@gmail.com with privacy questions. Do not post private research material or credentials in public GitHub issues.

Zotero Research Agent Browser — 隐私与数据使用
最后更新：2026 年 12 月 11 日
联系邮箱：kqmwutdy9073@gmail.com

用途与组件
本扩展支持 Chrome 与 Microsoft Edge，将浏览器连接到 Zotero 插件使用的本机 Agent for Research 组件，用于完成你发起的学术文献检索和阅读任务。文献库索引、OCR 等桌面功能另见桌面项目的数据说明。

处理的数据
在你接受浏览器安装或更新时的权限提示后，扩展会在本机组件可用时自动连接；主动暂停的连接会保持暂停。连接期间，扩展向本机组件提供支持的已打开标签页目录，包括标题、网址、标签页编号、活动或挂起状态及最近访问时间，用于寻找和复用科研页面。这不是完整浏览历史导出，但可能包含与当前任务无关的已打开页面的标题和网址。

科研任务请求页面时，扩展处理检索词、可见文献元数据、链接、摘要、正文和可访问的 PDF 数据。原始页面内容可能包含个人信息。扩展还处理连接状态、界面语言和操作状态。扩展不申请 Chrome 的 cookies 或 history API 权限，不向科研服务导出浏览器保存的密码或浏览器存储。访问网站时，浏览器仍可能使用已有 Cookie 来取得你有权访问的内容。

数据去向与用途
标签页元数据及所请求的研究材料通过浏览器 Native Messaging 传给本机组件，扩展不向开发者运营的采集服务器发送这些数据。检索词发送到你检索的网站。Agent for Research 可将任务需要的结果和摘录作为上下文交给你配置的模型服务或 Agent 客户端。实际接收方及其保留规则取决于你的配置；处理私人材料前，请阅读对应服务的隐私政策。访问的网站还会依其政策接收 IP 地址等普通网络连接信息。

保留与控制
扩展在 浏览器本地扩展存储中保存连接偏好和语言设置。标签页目录和操作状态用于当前连接。任务请求知网文献时，扩展使用页面上实际存在的 PDF 下载按钮，只匹配该任务的网址与下载编号。本机组件校验浏览器下载目录中 Agent-for-Research 子目录下使用随机任务文件名的临时副本，提取正文后删除该副本。不扫描下载历史或其他文件，不导出 Cookie，不确认下载安全警告，也不购买访问权限。PDF 传输临时缓存使用后释放或过期；桌面组件可能将结果和摘录保存在本机研究记录中。断开连接不会删除已有桌面记录，也不会撤回模型服务已经接收的数据。请在 Agent for Research 中管理本地研究记录，并向所选服务了解服务端保留规则。你可在扩展小窗断开连接、在浏览器中撤销网站权限，或卸载扩展；卸载扩展不会卸载桌面组件。

有限使用
从浏览器 API 获得的信息遵守 Chrome Web Store User Data Policy 与 Microsoft Edge Add-ons 要求，包括 Limited Use 要求。扩展取得的用户数据仅用于已说明的科研功能及相关运行需要，不出售、不用于个性化广告、不提供给数据经纪商，也不用于信用评估或贷款决策。向用户配置的模型服务传输数据是为了完成用户请求的科研功能。扩展不会向开发者提供读取本机研究记录的访问通道。申请支持时，仅分享你主动选择提供的诊断信息，并移除凭证和私人研究内容。

权限与边界
必需的 HTTPS 网站访问和 downloads 下载权限在浏览器安装或更新提示中披露，无需再点击扩展内的连接或 PDF 授权按钮。旧版升级新增这些权限时，浏览器可能要求确认。跨站科研任务可能涉及事先无法确定的学术网站和出版社域名，因此提供一次授权的方式。Native Messaging 连接本机组件，scripting 运行随包提供的搜索与读取函数，storage 保存本地偏好，alarms 在中断后重连已经授权的浏览器。科研指令是预定义操作，不执行模型提供的任意脚本。扩展排除隐身标签页和不支持的内部或本地网址。登录、验证码和受限内容依赖你自己的权限，扩展不会绕过访问控制。

更新与联系
数据处理方式有重要变化时，将更新本说明并按要求在产品中告知。隐私问题请联系 kqmwutdy9073@gmail.com。请勿在公开 GitHub Issue 中发布私人研究材料或凭证。
