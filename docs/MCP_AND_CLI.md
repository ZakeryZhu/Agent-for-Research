# MCP clients and the command line

This integration lets an external agent use the literature already synchronized
and indexed by Agent for Research. Codex, Claude Code and Antigravity can start
the same local MCP server. The external agent manages the conversation, model
context and answer generation. Agent for Research supplies the literature tools.

This is the **external client → research tools** direction. It does not start
Codex, Claude Code or Antigravity from the Zotero chat window. That direction
requires a separate runtime adapter and session mapping. Existing Zotero chat
history is not automatically copied into an external client's conversation.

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

Native-client acceptance remains a separate check: connect each client,
list tools, search a fixture document and read a returned page before claiming
that a particular installed client version has been tested end to end.
