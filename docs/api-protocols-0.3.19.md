# Model API protocols introduced in 0.3.19

A connection stores a provider, base URL and key. Chat models refer to the connection and can override the protocol, output parameter and reasoning effort. The connection determines the protocol. The default for the official OpenAI endpoint is Responses. Other connections default to Chat Completions.

| Setting | Behavior |
| --- | --- |
| `api_protocol` | Choose `chat_completions` or `responses`. A model inherits the connection default |
| `output_token_parameter` | DeepSeek defaults to `max_tokens`. Other Chat Completions connections default to `max_completion_tokens`. Both can be specified explicitly. Responses uses `max_output_tokens` |
| `reasoning_effort` | Use the provider default or a supported explicit setting. The client does not automatically retry with `none` |
| `context_window`, `max_output_tokens` | At introduction, the client accepted discovered values or explicit configuration. Current versions also include a vendor capacity catalog |

The save-and-test action exercises real function calling using the configured connection and a 1,024-token output budget. Research requests retain their separate 20,000-token output reservation and model capacity settings. Truncated tests are reported as such. Parameter errors are redacted. Authentication, authorization, missing endpoints, rate limits and network timeouts have distinct diagnostics.

Responses uses local conversation history and sends `store=false`. The adapter retains ordered tool items, encrypted reasoning items and content blocks without using `previous_response_id`. Display, query expansion and compression consume text. An incomplete stream or invalid arguments do not enter tool execution. Token and cache accounting use provider reports and calibrate estimates for each protocol.

A task fixes its model protocol snapshot at the start. Query expansion and compression use that configuration. Legacy tasks without a protocol field resume using Chat Completions. Changing the model protocol does not remove the key for the same base URL. A different base URL requires its own credentials. Roll back the plugin and runtime together and retain the user databases.

Models must provide compatible streaming and function calling. Native Anthropic Messages, Gemini generateContent and vendor-specific authentication require an adapter or compatible gateway. [Responses migration guide](https://developers.openai.com/api/docs/guides/migrate-to-responses) · [Current model setup](MODEL_SETUP.md)
