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

1. Open **Settings → Model services → Local clients** and expand a client.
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
   click **Save** before signing in. On Windows select the
   native `.exe`, without command-line arguments. On macOS GUI apps may not inherit
   your shell PATH; common user/Homebrew locations are also checked.
   Checking the connection does not send a model prompt.
   On macOS, after the existing locations, the plugin checks the Codex CLI
   bundled with ChatGPT or Codex, Claude Code in common npm and nvm locations,
   `~/bin/agy` and bundled `agy` or `dsh` launchers. An Antigravity desktop
   installation by itself may lack the `agy` command required for ACP.
   A manually specified path always takes precedence. Clear it to resume
   automatic detection.
4. Under **Model services → Local clients**, choose **Client default**
   or pick a model and reasoning effort in settings.
   Save the settings to change your defaults. In the chat model menu you can
   override them for the current conversation. Use **Save**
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
sign in using the client's own account flow, then return to **Save**.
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

Open **Model services → Local clients**, choose the client's permission mode and click **Save**. Available modes depend on the installed client. Follow the client default unless you want to change access for your work. Full access can allow file and command operations outside the library.

Codex uses the desktop app. WorkBuddy uses the locally installed client. Browser access, operating system prompts, sign-in and site verification remain subject to their own permissions. Zotero shows requests that a client forwards. Actions a client performs independently may have no corresponding Zotero prompt.

### 哪些操作需要本人确认

在「模型服务 → 本地客户端」里展开对应客户端，选择工具授权档位并点「保存」。选项随客户端而异。完全访问可能允许操作文库以外的文件和命令，请按需选择。

Codex 通过桌面端连接。客户端转交的审批和追问可在 Zotero 中处理。客户端自行执行的操作可能不会逐项提示。登录、操作系统授权及网站人机验证仍需按对应提示处理。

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
