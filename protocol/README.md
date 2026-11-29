# Local protocol v1

The service ID is `zotero-research-agent`. Local endpoints require a pairing token. A data namespace consists of 8–80 letters, digits or hyphens. Keep the token out of URLs and logs.

| Endpoint | Purpose |
| --- | --- |
| `GET /v1/health` | Service, version and protocol handshake |
| `GET/PUT /v1/{ns}/settings` | Read or update connections and roles. GET omits keys |
| `POST /v1/{ns}/settings/test/{role}` | User-initiated role test |
| `GET/PUT /v1/{ns}/authorization` | Read or update scope. An empty scope removes sources from new research |
| `POST /v1/{ns}/sources/reconcile` | Reconcile a full scope snapshot with explicit `complete_snapshot=true` |
| `GET /v1/{ns}/sources` | Attachment and index status |
| `POST /v1/{ns}/sources/retry` | Retry eligible failed attachments |
| `GET/POST /v1/{ns}/conversations` | List or create conversations |
| `GET/PATCH /v1/{ns}/conversations/{cid}` | Restore messages or rename a conversation |
| `POST /v1/{ns}/conversations/{cid}/tasks` | Submit a question, scope, quote and model using an idempotent request ID |
| `GET .../tasks/{tid}/events` | Server-sent progress, answer deltas and terminal state |
| `GET .../tasks/{tid}` | Usage, sources and task trace |
| `POST .../tasks/{tid}/stop` | Stop further task execution |
| `GET .../tasks/{tid}/source/{chunk_id}` | Resolve a task-verified reference to an attachment page |

Conversation IDs identify chats, task IDs identify research runs, and message IDs identify individual messages. A new task fixes its scope and model snapshot when submitted. Reconnecting to an event stream neither resubmits the task nor bills it again.

Scopes cover the library, selected source IDs or a collection with an explicit choice about descendants. Retrieval and subsequent reading enforce the scope. Backend physical pages start at 1 and the Zotero reader's page index starts at 0. A PDF selection carries a library/attachment identity and page. A quotation from a chat message retains its original message ID.
