# MCP clients and the command line

This integration lets an external agent use the literature already synchronized
and indexed by Agent for Research. Codex, Claude Code, Antigravity and DeepSeek Harness can start
the same local MCP server. The external agent manages the conversation, model
context and answer generation. Agent for Research supplies the literature tools.

Both directions are available:

- **External client → research tools:** configure the MCP server in your client.
- **Zotero chat → official client → research tools:** choose the client in the
  Zotero chat model menu. The plugin starts its official local interface, streams
  the answer and supplies a task-scoped MCP server.

## Ask a client from Zotero

1. Open **Settings → Model services → Direct client connection** and expand a client.
   If the plugin cannot find the CLI on Apple Silicon macOS or x64 Windows, click
   **Install CLI**. Check the version and download size on the card first.
   The plugin downloads only the selected package, verifies its pinned digest,
   installs it under `client-tools/<client>` in the runtime data directory and
   checks the connection. The installation is shared by local profiles. It leaves
   PATH, existing installations, model choices and login settings unchanged.
   You can also install [Codex CLI](https://developers.openai.com/codex/cli/),
   [Claude Code](https://code.claude.com/docs/en/setup),
   [Antigravity CLI](https://antigravity.google/docs/cli/) or
   [DeepSeek Harness](https://www.deepseek.com/en/download/) yourself.
2. Click **Sign in** on the client card if needed. An existing CLI session is
   checked first. If needed, finish
   authorization in your browser. The plugin rechecks the connection automatically.
   You can cancel a pending sign-in. It expires after five minutes.
3. If detection fails, open **Advanced settings**, enter the absolute path and
   click **Save and check connection** before signing in. On Windows select the
   native `.exe`, without command-line arguments. On macOS GUI apps may not inherit
   your shell PATH; common user/Homebrew locations are also checked.
   Checking the connection does not send a model prompt.
   On macOS, after the existing locations, the plugin checks the Codex CLI
   bundled with ChatGPT or Codex, Claude Code in common npm and nvm locations,
   `~/bin/agy` and bundled `agy` or `dsh` launchers. An Antigravity desktop
   installation by itself may lack the `agy` command required for ACP.
   A manually specified path always takes precedence. Clear it to resume
   automatic detection.
4. Under **Model services → Direct client connection**, choose **Client default**
   or pick a model and reasoning effort in settings.
   Save the settings to change your defaults. In the chat model menu you can
   override them for the current conversation. Use **Save and check connection**
   to refresh a client's options. A custom model ID can still be entered in
   **Advanced settings**.

The composer previews the next request. Each new reply and its details show
the model and effort reported by the client for that turn, including a model
reroute when reported. Older replies without this information remain unlabelled.
Codex and Claude Code supply model-specific effort choices. Antigravity exposes
the options supported by its ACP session. If its models incorporate thinking
levels or it exposes no effort control, select the model directly.

DeepSeek Harness also connects through ACP. The official desktop installation is
detected on Windows and macOS. Its login button opens the desktop app, where you
sign in using the client's own account flow, then return to **Save and connect**.
Its model menu can include both account and API routes. Billing follows the
selected Harness provider. The integration does not copy credentials between apps.
The optional [standalone DeepSeek CLI](https://pypi.org/project/deepseek-harness-runtime-bin/)
is a prerelease that works without a system Node.js installation. It can report
models before you configure a provider. Use the desktop app for account sign-in.
An ACP connection alone does not confirm model access or billing eligibility.

Managed CLIs have the lowest discovery priority. To remove one, quit Zotero and
delete just its subdirectory under `client-tools`. If a download fails, retry
or use **Installation and sign-in instructions** on the same card.

The API platform and key editor, model discovery, and selected-model cards share
the **Model services → API connection** section.

Zotero retains its displayed chat history and evidence links. Context management
and compaction belong to the chosen client. A persistent mapping resumes the same
client session for the same Zotero conversation and literature scope. Switching
clients or changing the selected sources/versions starts a separate context;
existing API chats are not silently copied into it. Stopping a turn interrupts
the owned client process and revokes that task's research-tool access.

Direct clients save the last burst of text before a tool or approval wait and
while the client is silent. For Codex, the completed message can correct a
streamed draft. Progress text and browser activity markers stay out of the
final answer.

When a Codex turn uses the bundled local Computer Use tool, the plugin waits
for its end-of-turn response and resets that turn's dedicated tool session
before closing the connection. If it cannot confirm cleanup, the reply shows
a warning even after you reopen the conversation. The response confirms tool
cleanup only. Use the system screen sharing indicator to check for active capture.
The plugin leaves shared system services, open tabs and other sessions alone.
On interruption Claude Code receives an interrupt and Antigravity and DeepSeek
Harness receive a cancellation request. Clients advertising ACP session close
also receive it at the end of a turn. Session history remains available.

The adapters use Codex `app-server --stdio`, Claude Code's `--print` streaming
interface, and Antigravity `agy acp`. They do not read, copy or proxy subscription
credentials, and do not pass backend API-key environment variables to the clients.
The client's actual account, model availability, terms and usage limits apply;
choosing a client does not guarantee free or unlimited usage. Separately enabled
indexing/OCR/embedding still follows the backend's settings.

Direct-client sessions retain the client's native tools, web search, configured
MCP servers, and permission policies. The research MCP is added to that setup;
its six tools remain read-only and scoped to the selected literature. Native web
search needs no plugin online-search toggle. The plugin's separate browser/search
workflow and its toggle remain available for API-mode conversations.

### Tool permissions

Choose **Tool permissions** for each client, then **Save and connect**. The
choice stays on this computer across conversations and restarts. It governs
requests that Codex, Claude Code, Antigravity or DeepSeek Harness forward to
Zotero. The plugin cannot intercept actions that a client executes on its own.
The client's own restrictions and operating system prompts still apply.

| Setting | What Zotero can approve automatically |
| --- | --- |
| Ask for approval (default) | Nothing. Review each new request. |
| Approve for me | Validated reads of authorized literature, recognized native web search and page reading tools, and browser or Zotero process status checks. |
| Full access | The preceding actions plus recognized, narrowly defined commands to open search or article pages, check HTTPS headers and access a specific website. |

Search terms and URLs go to the relevant service. Keep private material out of
queries. Enabling Full access, re-enabling a client with that setting,
or changing its executable in this mode requires confirmation.

**Personal approval** applies to granting control of an application or desktop,
sign-in and verification, broader permissions, user questions, changes to
files, uploads, purchases, publishing, general scripts, requests marked for
human review, and operations with missing or conflicting details. For example,
access to one website does not grant control of the whole Chrome window.

**Codex Computer Use** can request control of Chrome or Edge. This covers the
entire browser, including signed-in tabs. If Codex identifies the application
and offers these options, you can choose how long access lasts.

- **Allow once** answers only this request. The next request may appear immediately.
- **Allow for this session** uses the session offered by Codex.
- **Always allow** remembers that browser for this client executable in the
  current Zotero profile. Each matching app request is checked locally. This
  leaves Codex's global settings alone. Under **Model services → Direct client
  connection → Codex**, choose **Revoke control** beside that browser to
  remove the grant. Disabling the client, changing its permission mode or
  changing its executable setting also clears remembered browser access.

The plugin still asks about requests marked for human review and requests
with missing, conflicting, or broader scope. Browser access can include
actions the client performs without sending a separate approval to Zotero.
Once you decline an operation, the plugin blocks retries of that operation
for the rest of the turn. Persistent retries after a denial can end the turn.
Questions that need your input are separate.

Changing a client's permissions, disabling it or switching its executable ends
its active turns. Start a new turn to continue. Past messages stay in Zotero.
A stopped task, expired request or disconnected client cannot use a late reply.
Older profiles can keep **Follow client** or **Task permissions**. Their
shortcuts are still subject to mandatory review and scope checks.

### 哪些操作需要本人确认

四个客户端分别设置「工具授权」，点「保存并连接」后生效。这里只管理客户端交给
Zotero 审批的请求。客户端自行执行的操作受它自己的设置约束，系统授权仍由系统处理。

| 设置 | 插件可自动批准的操作 |
| --- | --- |
| 请求批准（默认） | 每个新请求都由你决定。 |
| 帮我批准 | 在已授权的文献范围内查库、读取正文和引文，使用可核实的原生网页检索和阅读工具，以及查询浏览器或 Zotero 的运行状态。 |
| 完全访问 | 在上一档基础上，允许受限的检索命令、链接响应头查询和范围明确的单个网站访问。 |

检索词和网址会发送给相应服务，请避免在检索词中包含私人资料。开启高级档、
重新启用保留该档位的客户端，或在该档位更换程序路径，都要本人确认。

**以下请求需要你决定**

- 授予浏览器或桌面控制权、登录、验证、扩大权限、回答客户端问题。
- 修改或删除文件、上传资料、购买、发布、执行通用脚本。
- 客户端指定人工审批，或缺少操作对象、参数相互矛盾等无法核实范围的请求。

例如，允许访问知网某个站点，和允许客户端控制整个 Chrome 窗口是两项不同的权限。
Codex 的电脑操作工具申请控制 Chrome 或 Edge 时，权限覆盖整个浏览器，包括已登录的
页面。客户端明确提供相应选项且插件能核实应用身份时，你可以选择授权期限。

- **允许本次** 只回答这一次申请，下一步操作仍可能再次询问。
- **允许本会话** 由 Codex 管理会话有效期。
- **始终允许** 在当前 Zotero 配置里记住这个客户端程序对该浏览器的授权。
  插件会逐次核对请求，不改变 Codex 的全局设置。进入 **模型服务 → 客户端直连 →
  Codex**，点击对应浏览器的 **撤销控制权限** 即可取消。停用客户端、切换授权档位
  或修改程序路径，也会清除已记住的浏览器权限。

客户端标记为必须本人确认的请求、范围不明或扩大的请求仍需单独确认。
客户端在浏览器内执行的操作并不一定会逐项交给 Zotero 审批。

同一轮拒绝后，相同操作再次申请会被拦下，持续重试会结束本轮。选择「允许本次」
没有次数限制。需要填写信息的问题单独处理。

停用客户端、更改其授权档位或更换程序路径，会结束该客户端的在途任务。
聊天记录保留，重新提问后使用新权限。任务停止、请求过期或客户端断线后，旧回答
不能继续授权。旧配置的「跟随客户端」和「便捷模式」仍保留，须遵守人工审批和范围限制。

Client questions and remaining permission requests appear inside the Zotero composer.
Expand **View action details** to inspect an action before deciding.
Users can select an offered answer, type their own answer, accept or reject an
action, or cancel the question. Nothing is approved by the presence of a card:
the response must target the live conversation, task and request. Stopping a task
also cancels its pending interaction. Codex requestUserInput, Claude
AskUserQuestion, native action approvals, and ACP/MCP form elicitation are
supported when the client exposes those protocols. Resumed Codex sessions receive
an explicit host-instruction update through the official protocol, so an older
literature-only instruction cannot silently survive the upgrade. Native tool availability
still depends on the chosen client's version, configuration and account.

Each reverse-mode tool call rechecks the live authorization and the task's original
source versions. Newly added documents are not silently added to an ongoing task.
Read receipts preserve the delivered character spans for citation previews. A
resumed session can retain previously audited citations, subject to a fresh
scope/version/hash check; it does not count those sources as freshly read.

Windows and macOS share these adapters and have CI coverage. The packaged backend
currently targets Windows x64 and Apple Silicon with macOS 15+. Source installation
and a compatible Python 3.12 environment are separate from packaged platform support.

## Install and prepare

The previously published 0.3.60 runtime does not provide these endpoints. Both
the backend source and its dependencies must contain this change; updating only
an XPI or the CLI does not upgrade an older running backend.

For a source installation, use Python 3.12 in a virtual environment:

```sh
python -m pip install -e ./backend
agent-for-research --help
agent-for-research profiles
agent-for-research --profile YOUR_PROFILE_ID doctor
```

Open Zotero, enable the plugin and authorize the literature synchronization
range. Keep the backend running. `doctor` checks the active backend's protocol
and research-tool capability; it never prints the pairing token or API keys.
For a source-based backend, `agent-for-research serve` starts the service in the
foreground. Coordinate with Zotero's running service before starting a different
runtime; the single-service lock is intentionally retained.

Global options go **before** the subcommand. `--home /absolute/path` selects the
runtime data directory (the same setting as `ZRA_HOME`). `--profile ID` selects a
Zotero profile. If exactly one synchronized profile exists, it is selected
automatically. Multiple profiles require an explicit choice; their libraries
are never combined implicitly.

## Connect clients

Generate configuration with the Python installation that will run the MCP
bridge. The output contains an absolute interpreter path, the selected profile
and data directory. It contains no pairing token or model credentials and does
not modify any client's settings.

```sh
agent-for-research --profile YOUR_PROFILE_ID mcp config --client codex
agent-for-research --profile YOUR_PROFILE_ID mcp config --client claude
agent-for-research --profile YOUR_PROFILE_ID mcp config --client antigravity
```

| Client | Configuration |
| --- | --- |
| Codex | Merge the generated `mcp_servers.agent_for_research` TOML block into your Codex configuration. |
| Claude Code | Merge the generated `mcpServers.agent_for_research` entry into your MCP configuration, such as the project's `.mcp.json`. |
| Antigravity | Merge the generated `mcpServers.agent_for_research` entry into its MCP server configuration. |

Preserve existing server entries. After the client reloads its MCP configuration,
look for `agent_for_research` and call `library_status`, then `library_list`.
The generated command starts `python -m zotero_research.cli --profile … mcp serve`.
The MCP SDK owns stdin/stdout, version negotiation, cancellation and shutdown;
diagnostics go to stderr. It supports both handshake-era clients and the newer
protocol. The bridge accesses the local backend through authenticated loopback
HTTP, discovers its current port/token for each call, bypasses network proxies,
and does not follow redirects.

References: [Codex MCP](https://learn.chatgpt.com/docs/mcp),
[Claude Code MCP](https://code.claude.com/docs/en/mcp),
[Antigravity MCP](https://antigravity.google/docs/mcp/).

## Available tools

All six tools are read-only and use the profile's current authorized sources.
They do not invoke a chat model, an embedding provider, a reranker or OCR.

| Tool | Returns |
| --- | --- |
| `library_status` | Coverage counts and incomplete indexing stages. |
| `library_list` | Paginated document IDs, Zotero locators, metadata and text availability. |
| `library_search` | Local keyword matches, separating metadata candidates from indexed full-text evidence. |
| `document_read` | Paginated cached chunks, physical PDF page numbers and available coverage information. |
| `chunk_read` | Character slices of a cached evidence chunk, so long chunks can be read completely. |
| `citation_get` | Original Zotero metadata and source locators for one authorized `document_id` or `chunk_id`. Metadata has no independent verification. |

Follow `next_offset` until it is `null`. A chunk's character continuation is
read with `chunk_read`; a document's chunk continuation is read with
`document_read`. PDF pages are physical, one-based pages, not necessarily the
page numbers printed on the paper. Metadata hits and abstracts are not proof
that the full text supports a claim. Empty search results do not establish
absence in unprocessed PDFs. The tools return indexing gaps and do not silently
start parsing or cloud work to fill them. Existing background processing that
the user has already enabled retains its own settings and billing.

Externally selected document/chunk IDs are checked against the current profile
and authorization on each call. Excluded or superseded text is not exposed by
guessing its old ID. This interface provides no shell execution, arbitrary file
read, credential access, settings mutation or automatic agent invocation.

The external client receives the text it requests and may send it to its model
provider. Its own sign-in, plan limits and privacy settings apply. MCP itself
does not turn backend API requests into subscription usage.

## Unified CLI

```sh
agent-for-research --profile YOUR_PROFILE_ID library list --limit 20
agent-for-research --profile YOUR_PROFILE_ID library search "working memory"
agent-for-research --profile YOUR_PROFILE_ID library search "工作记忆" --mode fulltext
agent-for-research --profile YOUR_PROFILE_ID library read DOCUMENT_ID --limit 5
agent-for-research --profile YOUR_PROFILE_ID library chunk CHUNK_ID --offset 6000
agent-for-research --profile YOUR_PROFILE_ID library cite DOCUMENT_ID
agent-for-research tools list
agent-for-research --json --profile YOUR_PROFILE_ID tools call library_status
```

Results are UTF-8 JSON; `--json` produces compact JSON for scripts. Errors go to
stderr and return a nonzero exit code. CLI library commands and MCP calls use
the same contracts, authorization checks and backend implementations.

The existing standalone commands are also grouped under the new entry point:

| Unified command | Retained compatibility command |
| --- | --- |
| `agent-for-research rag …` | `phd-rag …` |
| `agent-for-research research …` | `phd-research …` |
| `agent-for-research chunk …` | `rag-chunk …` |
| `agent-for-research serve` | `zotero-research-agent` with no arguments |

These standalone commands retain their existing environment configuration and
data stores; `--profile` and `--home` are rejected for these commands so a Zotero
scope cannot be silently ignored. In particular,
`research ask/resume` still uses configured model APIs and `rag search/ingest`
can use configured embedding APIs. They are not exposed as MCP tools.

## Validation

The normal engineering CI includes real local-index tests, HTTP authentication
and scope tests, pagination tests, CLI compatibility checks and a subprocess
stdio exchange driven by the official MCP SDK. These checks do not spend model
credits. The release builder installs the pinned SDK and its missing dependencies
into both native runtimes, checks server imports, and runs the same MCP/CLI tests
with the packaged Python interpreter before accepting an archive.

Offline tests also exercise the real subprocess transport, Unicode, deadlines,
process-tree cancellation, Codex/Claude/ACP protocol transcripts, resumed-session
mapping, settings validation, task-scoped access and citation history. They run on
Windows, Linux and macOS without model credentials.

Native-client acceptance remains a separate check. Codex CLI
`0.171.0-alpha.13.2` was checked on Windows with a real signed-in account: a model
read a synthetic chunk through MCP, returned a verified page citation, and recalled
the prior turn after its session resumed. The installed Zotero interface also passed
a two-turn Codex conversation, remembered the first turn's test word, and showed a
successful connection check in Settings.

On 2026-12-09, Codex `0.171.0-alpha.13.2` and DeepSeek Harness `0.2.0-rc.2`
both used native web search and the research MCP in the same synthetic test,
returned public-source URLs and verified local citations, and recalled the
previous turn after resume. An additional Codex test created a session with the
old restricted adapter, then resumed it with the new adapter: native web search
worked and the earlier test word was retained. An isolated native Zotero profile
passed 15 interaction checks, including choices, free text, retry, cancellation,
approval/rejection, narrow-panel layout and hiding the API web toggle in client mode.

Claude Code `2.1.332` returned an unauthenticated state in the current environment,
and Antigravity `1.5.26` did not establish an authenticated session. Their protocol
and interaction paths passed offline checks; live completion remains unverified
until sign-in. Native macOS client/UI acceptance remains to be run.
