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

Each client card has its own **Tool permissions** setting. Choose **Save and
connect** to apply it to new tasks. It controls only requests the client forwards
to Zotero. The plugin does not change the client's global approval policy.

- **Follow client** keeps existing behavior. Claude Code and ACP clients
  (Antigravity and DeepSeek Harness) keep their one-time handling of recognized
  read-only literature tools. Other requests are presented for review.
- **Ask each time** prompts for every forwarded action, including literature reads.
  Only the shortest available grant is offered. Permissions already granted in
  the client or operating system are outside this setting.
- **Task permissions** lets the user authorize all six read-only literature tools
  for one task after reviewing a qualified request. Each use must match the
  research server, tool and argument contract and the original literature scope.
  The grant expires with the task, even if the next prompt resumes the same chat.
  Browser control, shell commands, file edits and third-party tools never inherit it.

In **Task permissions**, **Allow similar actions for this task** is a separate
opt-in for a recognized operation. The card shows the scope before you agree.
For example, a search page can accept new keywords on the same HTTPS host and
path with the same filters. A link-header check has its own grant for a single
host. Reading a supported article collection, visiting a browser origin and
submitting queries to a built-in search tool each require a separate decision.
The same rules apply to all sites and all four adapters. Availability depends on
the structured information and one-time choices the client supplies.

The adapter validates each new request and sends only its one-time response.
It never groups commands by executable name or trusts a tool's display text.
Arbitrary scripts, mixed destinations, file writes, unrecognized operations
and sensitive approvals remain separate. Choosing **Allow once**, refusing
or cancelling creates no grant. Resuming a chat starts with no task grants.

Codex can offer **Allow for this session** on supported prompts. The client
controls its lifetime and can reuse it with different arguments or sites.
Check the displayed action and details before granting it. If a client requires
separate approvals, the plugin cannot combine them. A native always-allow rule
can affect later tasks and is never used as a temporary approval.

在每个客户端的“工具授权”中选择偏好，点击“保存并连接”后对新任务生效。
“跟随客户端”保留现有行为，包括 Antigravity 对已识别的只读文献工具的单次放行。
“谨慎模式”逐次确认客户端交给插件的请求。“便捷模式”可在确认时选择本轮允许
六个只读文献工具。每次读取仍校验服务、工具、参数和已授权文献范围，任务结束即失效。
文献权限不会扩展到浏览器和系统命令。另选“本轮允许同类操作”时，插件会根据
弹窗列出的范围逐次核对操作。例如，同一网站的同一检索入口可更换检索词，
查询链接响应头则需单独授权。混合多个网站、执行任意脚本、写入文件以及无法
确认范围的操作仍需单独确认。下次提问时本轮授权自动失效。
客户端提供“允许本会话”时，
请留意同一工具的后续调用可能更换参数或网站。插件不改变客户端的全局授权策略。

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
| `citation_get` | Original Zotero citation metadata and source locators, explicitly marked as not independently verified. |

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
