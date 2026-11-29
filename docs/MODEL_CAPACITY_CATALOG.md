# Built-in model capacities

Vendor references were checked on November 28, 2026, with a revision on November 29. Values apply to exact model IDs and documented aliases across hosting platforms. Existing manual or provider values take precedence. The runtime fills missing fields at request time and preserves saved settings.

Decimal K/M budgets are conservative when the vendor gives only an abbreviation. The output ceiling is distinct from the 20,000-token reservation used for individual requests. Special modes are recorded separately. An unconfirmed field stays empty. Protocol compatibility is configured separately.

| Vendor | Model ID | Context budget | Maximum output | Vendor notation | Sources |
|---|---|---:|---:|---|---|
| OpenAI | `gpt-6.2-astra` | 1,050,000 | 128,000 | 1050000 / 128000 | [Vendor source 1](https://developers.openai.com/api/docs/models/gpt-6.2-astra) |
| OpenAI | `gpt-6.2-sol` | 1,050,000 | 128,000 | 1050000 / 128000 | [Vendor source 1](https://developers.openai.com/api/docs/models/gpt-6.2-sol) |
| OpenAI | `gpt-6.1-terra` | 1,050,000 | 128,000 | 1050000 / 128000 | [Vendor source 1](https://developers.openai.com/api/docs/models/gpt-6.1-terra) |
| OpenAI | `gpt-6-luna` | 1,050,000 | 128,000 | 1050000 / 128000 | [Vendor source 1](https://developers.openai.com/api/docs/models/gpt-6-luna) |
| DeepSeek | `deepseek-flash` | 1,048,576 | 393,216 | 1048576 / 393216 | [Vendor source 1](https://api-docs.deepseek.com/api/list-models/), [Vendor source 2](https://api-docs.deepseek.com/quick_start/pricing/) |
| DeepSeek | `deepseek-v4-pro` | 1,048,576 | 393,216 | 1048576 / 393216 | [Vendor source 1](https://api-docs.deepseek.com/api/list-models/), [Vendor source 2](https://api-docs.deepseek.com/quick_start/pricing/) |
| DeepSeek | `deepseek-v4-flash` | 1,048,576 | 393,216 | 1048576 / 393216 | [Vendor source 1](https://api-docs.deepseek.com/quick_start/pricing/), [Vendor source 2](https://api-docs.deepseek.com/api/list-models/) |
| DeepSeek | `deepseek-v4-flash-vision-exp` | 1,048,576 | 393,216 | 1048576 / 393216 | [Vendor source 1](https://api-docs.deepseek.com/quick_start/pricing/), [Vendor source 2](https://api-docs.deepseek.com/api/list-models/) |
| Anthropic | `claude-fable-5-2` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-5-5` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-5-5` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-haiku-5-5` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-4-6` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-4-6` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-4-5` | 200,000 | 64,000 | 200K / 64K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-4-5` | 200,000 | 64,000 | 200K / 64K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-haiku-4-5` | 200,000 | 64,000 | 200K / 64K | [Vendor source 1](https://platform.claude.com/docs/en/models/overview) |
| Google | `gemini-4-neon` | 1,048,576 | 65,536 | 1048576 / 65,536 (standard synchronous), 1,048,576 (long decode) | [Vendor source 1](https://aistudio.google.com/docs/models/gemini-4-neon) |
| Google | `gemini-4-hydrogen` | 1,048,576 | 65,536 | 1048576 / 65,536 (standard synchronous), 1,048,576 (long decode) | [Vendor source 1](https://aistudio.google.com/docs/models/gemini-4-hydrogen) |
| Google | `gemini-4-argon` | 1,048,576 | 65,536 | 1048576 / 65,536 (standard synchronous), 1,048,576 (long decode) | [Vendor source 1](https://aistudio.google.com/docs/models/gemini-4-argon) |
| Google | `gemini-4-carbon` | 1,048,576 | 65,536 | 1048576 / 65,536 (standard synchronous), 1,048,576 (long decode) | [Vendor source 1](https://aistudio.google.com/docs/models/gemini-4-carbon) |
| Google | `gemini-3.8-flash` | 1,048,576 | 65,536 | input limit 1,048,576 / 65536 | [Vendor source 1](https://aistudio.google.com/docs/models/gemini-3.8-flash) |
| Z.ai | `glm-5.3` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://docs.z.ai/guides/llm/glm-5.3) |
| Z.ai | `glm-5.2` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://docs.z.ai/guides/llm/glm-5.2) |
| Z.ai | `glm-5.1` | 200,000 | 128,000 | 200K / 128K | [Vendor source 1](https://docs.z.ai/guides/llm/glm-5.1) |
| Z.ai | `glm-5.3-flash` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://docs.z.ai/guides/vlm/glm-5.3-flash) |
| Z.ai | `glm-5.3-flashx` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://docs.z.ai/guides/vlm/glm-5.3-flash) |
| Z.ai Coding Plan | `glm-5.4` | 1,000,000 | 128,000 | 1M / 128K | [Vendor source 1](https://docs.z.ai/guides/llm/glm-5.4) |
| Alibaba Cloud | `qwen3.8-flash` | 1,000,000 | 131,072 | 1000000 / 131072 | [Vendor source 1](https://help.aliyun.com/zh/model-studio/qwen3-8-flash) |
| Alibaba Cloud | `qwen3.8-max` | 1,000,000 | 131,072 | 1000000 / 131072 | [Vendor source 1](https://help.aliyun.com/zh/model-studio/qwen3-8-max) |
| Alibaba Cloud | `qwen3.7-plus` | 1,000,000 | 131,072 | 1000000 / 131072 | [Vendor source 1](https://help.aliyun.com/zh/model-studio/qwen3-7-plus) |
| Alibaba Cloud | `qwen4-max` | 1,000,000 | 131,072 | 1000000 / 131,072 (without thinking), 262,144 (thinking+output) | [Vendor source 1](https://help.aliyun.com/zh/model-studio/qwen4-max) |
| Kimi | `kimi-k3` | 1,000,000 | 1,048,576 | 1M / 1048576 | [Vendor source 1](https://platform.kimi.com/docs/api/models-overview), [Vendor source 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k3.1-pro` | 1,000,000 | 1,048,576 | 1M / 1048576 | [Vendor source 1](https://platform.kimi.com/docs/api/models-overview), [Vendor source 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k3.1-pro-highspeed` | 1,000,000 | 1,048,576 | 1M / 1048576 | [Vendor source 1](https://platform.kimi.com/docs/api/models-overview), [Vendor source 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k2.7-code` | 256,000 | Not confirmed | 256K / Unpublished | [Vendor source 1](https://platform.kimi.com/docs/api/models-overview) |
| Kimi | `kimi-k2.7-code-highspeed` | 256,000 | Not confirmed | 256K / Unpublished | [Vendor source 1](https://platform.kimi.com/docs/api/models-overview) |
| Kimi | `kimi-k2.6` | 262,144 | 262,144 (capability ceiling) | 256 × 1024 / 256 × 1024 − prompt_tokens | [Vendor notes](https://www.kimi.com/help/kimi-api/api-troubleshooting) |
| MiniMax | `MiniMax-M3.1-Flash` | 1,000,000 | 524,288 | 1000000 / 524288 | [Vendor source 1](https://platform.minimax.cn/docs/api-reference/text-openai-api), [Vendor source 2](https://platform.minimax.cn/docs/api-reference/text-chat-openai) |
| MiniMax | `MiniMax-M3` | 1,000,000 | 524,288 | 1000000 / 524288 | [Vendor source 1](https://platform.minimax.cn/docs/api-reference/text-openai-api), [Vendor source 2](https://platform.minimax.cn/docs/api-reference/text-chat-openai) |
| xAI | `grok-4.7` | 500,000 | Not confirmed | 500k / Unpublished | [Vendor source 1](https://docs.x.ai/developers/models/grok-4.7) |

## Notes on interpretation

- `deepseek-v4-flash`, `deepseek-v4-flash-vision-exp`. The legacy alias routes to DeepSeek-V4.1-Flash-1017. These capacities apply to the current route.
- `claude-fable-5-2`, `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-opus-4-6`, `claude-sonnet-4-6`, `claude-opus-4-5`, `claude-sonnet-4-5`, `claude-haiku-4-5`. The vendor publishes K/M shorthand. The catalog uses decimal budgets. Native Messages support is a separate protocol capability.
- `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-4-argon`, `gemini-4-carbon`. The table uses the ordinary synchronous mode. Long decode permits 1,048,576 tokens and requires separate API support.
- `gemini-3.8-flash`. The vendor specifies input and output separately. The input limit is the conservative combined request budget used here.
- `glm-5.3`, `glm-5.2`, `glm-5.1`, `glm-5.3-flash`, `glm-5.3-flashx`. The vendor uses K/M shorthand. The runtime uses a conservative decimal budget.
- `glm-5.4`. The listed 1M/128K applies to Coding Plan access on the verification date. Check the availability of the chosen endpoint.
- `qwen3.8-flash`, `qwen3.8-max`, `qwen3.7-plus`. The values come from the vendor’s Model Studio specifications. Input and reasoning have additional limits.
- `qwen4-max`. The table uses the output budget supported by both modes. With thinking enabled, the combined reasoning and answer limit is 262,144.
- `kimi-k3`, `kimi-k3.1-pro`, `kimi-k3.1-pro-highspeed`. The published context is 1M. The maximum configurable output is 1,048,576, constrained by the remaining context. The default is 131,072.
- `kimi-k2.7-code`, `kimi-k2.7-code-highspeed`, `grok-4.7`. The catalog rounds the context budget down using decimal units. The listed vendor source did not provide a confirmed output limit.
- `kimi-k2.6`. Input and output share 262,144 tokens. The effective output limit is the remaining window. The catalog recognizes Pro/moonshotai/Kimi-K2.6 and respects saved overrides.
- `MiniMax-M3.1-Flash`, `MiniMax-M3`. The maximum configurable completion is 524,288. The vendor recommends 131,072.
