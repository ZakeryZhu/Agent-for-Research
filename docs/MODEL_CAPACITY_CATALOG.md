# 模型容量内置资料

核对日期：2026-11-28；修订：2026-11-29.1。

按模型厂商官网统一匹配，不区分托管平台。仅精确模型 ID 与明确列出的别名可匹配，不从相近名字猜测容量。手动填写或已保存的平台数值优先；未填写的字段才使用内置资料。内置值在请求时解析，不写回用户设置。

官网只给 K / M 简写时，使用十进制保守预算并保留原标注。最大输出是模型允许的上限，不等于每次请求输出额度；现有每次请求 20,000 Token 预留及历史压缩规则不变。特殊推理或长输出模式另行记录，不擅自启用。未公布字段保留为空，不能据此宣称完整自动配置或接口协议已受支持。

| 厂商 | 模型 ID | 上下文预算 | 最大输出 | 官网原标注 | 来源 |
|---|---|---:|---:|---|---|
| OpenAI | `gpt-6.2-astra` | 1,050,000 | 128,000 | 1050000 / 128000 | [官方资料 1](https://developers.openai.com/api/docs/models/gpt-6.2-astra) |
| OpenAI | `gpt-6.2-sol` | 1,050,000 | 128,000 | 1050000 / 128000 | [官方资料 1](https://developers.openai.com/api/docs/models/gpt-6.2-sol) |
| OpenAI | `gpt-6.1-terra` | 1,050,000 | 128,000 | 1050000 / 128000 | [官方资料 1](https://developers.openai.com/api/docs/models/gpt-6.1-terra) |
| OpenAI | `gpt-6-luna` | 1,050,000 | 128,000 | 1050000 / 128000 | [官方资料 1](https://developers.openai.com/api/docs/models/gpt-6-luna) |
| DeepSeek | `deepseek-flash` | 1,048,576 | 393,216 | 1048576 / 393216 | [官方资料 1](https://api-docs.deepseek.com/api/list-models/)、[官方资料 2](https://api-docs.deepseek.com/quick_start/pricing/) |
| DeepSeek | `deepseek-v4-pro` | 1,048,576 | 393,216 | 1048576 / 393216 | [官方资料 1](https://api-docs.deepseek.com/api/list-models/)、[官方资料 2](https://api-docs.deepseek.com/quick_start/pricing/) |
| DeepSeek | `deepseek-v4-flash` | 1,048,576 | 393,216 | 1048576 / 393216 | [官方资料 1](https://api-docs.deepseek.com/quick_start/pricing/)、[官方资料 2](https://api-docs.deepseek.com/api/list-models/) |
| DeepSeek | `deepseek-v4-flash-vision-exp` | 1,048,576 | 393,216 | 1048576 / 393216 | [官方资料 1](https://api-docs.deepseek.com/quick_start/pricing/)、[官方资料 2](https://api-docs.deepseek.com/api/list-models/) |
| Anthropic | `claude-fable-5-2` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-5-5` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-5-5` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-haiku-5-5` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-4-6` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-4-6` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-opus-4-5` | 200,000 | 64,000 | 200K / 64K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-sonnet-4-5` | 200,000 | 64,000 | 200K / 64K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Anthropic | `claude-haiku-4-5` | 200,000 | 64,000 | 200K / 64K | [官方资料 1](https://platform.claude.com/docs/en/models/overview) |
| Google | `gemini-4-neon` | 1,048,576 | 65,536 | 1048576 / 65,536（普通同步）；1,048,576（long decode） | [官方资料 1](https://aistudio.google.com/docs/models/gemini-4-neon) |
| Google | `gemini-4-hydrogen` | 1,048,576 | 65,536 | 1048576 / 65,536（普通同步）；1,048,576（long decode） | [官方资料 1](https://aistudio.google.com/docs/models/gemini-4-hydrogen) |
| Google | `gemini-4-argon` | 1,048,576 | 65,536 | 1048576 / 65,536（普通同步）；1,048,576（long decode） | [官方资料 1](https://aistudio.google.com/docs/models/gemini-4-argon) |
| Google | `gemini-4-carbon` | 1,048,576 | 65,536 | 1048576 / 65,536（普通同步）；1,048,576（long decode） | [官方资料 1](https://aistudio.google.com/docs/models/gemini-4-carbon) |
| Google | `gemini-3.8-flash` | 1,048,576 | 65,536 | 输入上限 1,048,576 / 65536 | [官方资料 1](https://aistudio.google.com/docs/models/gemini-3.8-flash) |
| Z.ai | `glm-5.3` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://docs.z.ai/guides/llm/glm-5.3) |
| Z.ai | `glm-5.2` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://docs.z.ai/guides/llm/glm-5.2) |
| Z.ai | `glm-5.1` | 200,000 | 128,000 | 200K / 128K | [官方资料 1](https://docs.z.ai/guides/llm/glm-5.1) |
| Z.ai | `glm-5.3-flash` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://docs.z.ai/guides/vlm/glm-5.3-flash) |
| Z.ai | `glm-5.3-flashx` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://docs.z.ai/guides/vlm/glm-5.3-flash) |
| Z.ai Coding Plan | `glm-5.4` | 1,000,000 | 128,000 | 1M / 128K | [官方资料 1](https://docs.z.ai/guides/llm/glm-5.4) |
| Alibaba Cloud | `qwen3.8-flash` | 1,000,000 | 131,072 | 1000000 / 131072 | [官方资料 1](https://help.aliyun.com/zh/model-studio/qwen3-8-flash) |
| Alibaba Cloud | `qwen3.8-max` | 1,000,000 | 131,072 | 1000000 / 131072 | [官方资料 1](https://help.aliyun.com/zh/model-studio/qwen3-8-max) |
| Alibaba Cloud | `qwen3.7-plus` | 1,000,000 | 131,072 | 1000000 / 131072 | [官方资料 1](https://help.aliyun.com/zh/model-studio/qwen3-7-plus) |
| Alibaba Cloud | `qwen4-max` | 1,000,000 | 131,072 | 1000000 / 131,072（非思考）；262,144（思考+输出） | [官方资料 1](https://help.aliyun.com/zh/model-studio/qwen4-max) |
| Kimi | `kimi-k3` | 1,000,000 | 1,048,576 | 1M / 1048576 | [官方资料 1](https://platform.kimi.com/docs/api/models-overview)、[官方资料 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k3.1-pro` | 1,000,000 | 1,048,576 | 1M / 1048576 | [官方资料 1](https://platform.kimi.com/docs/api/models-overview)、[官方资料 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k3.1-pro-highspeed` | 1,000,000 | 1,048,576 | 1M / 1048576 | [官方资料 1](https://platform.kimi.com/docs/api/models-overview)、[官方资料 2](https://platform.kimi.com/docs/api/chat) |
| Kimi | `kimi-k2.7-code` | 256,000 | 未公开/未确认 | 256K / 未公开 | [官方资料 1](https://platform.kimi.com/docs/api/models-overview) |
| Kimi | `kimi-k2.7-code-highspeed` | 256,000 | 未公开/未确认 | 256K / 未公开 | [官方资料 1](https://platform.kimi.com/docs/api/models-overview) |
| Kimi | `kimi-k2.6` | 262,144 | 262,144（能力上界） | 256 × 1024 / 256 × 1024 − prompt_tokens | [官方说明](https://www.kimi.com/help/kimi-api/api-troubleshooting) |
| MiniMax | `MiniMax-M3.1-Flash` | 1,000,000 | 524,288 | 1000000 / 524288 | [官方资料 1](https://platform.minimax.cn/docs/api-reference/text-openai-api)、[官方资料 2](https://platform.minimax.cn/docs/api-reference/text-chat-openai) |
| MiniMax | `MiniMax-M3` | 1,000,000 | 524,288 | 1000000 / 524288 | [官方资料 1](https://platform.minimax.cn/docs/api-reference/text-openai-api)、[官方资料 2](https://platform.minimax.cn/docs/api-reference/text-chat-openai) |
| xAI | `grok-4.7` | 500,000 | 未公开/未确认 | 500k / 未公开 | [官方资料 1](https://docs.x.ai/developers/models/grok-4.7) |

## 适用说明

- **deepseek-v4-flash**：兼容旧名称，官方现路由到 DeepSeek-V4.1-Flash-1017；不是旧模型本身的规格。
- **deepseek-v4-flash-vision-exp**：兼容旧名称，官方现路由到 DeepSeek-V4.1-Flash-1017；不是旧模型本身的规格。
- **claude-fable-5-2**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-opus-5-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-sonnet-5-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-haiku-5-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-opus-4-6**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-sonnet-4-6**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-opus-4-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-sonnet-4-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **claude-haiku-4-5**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。 容量资料可用于同型号的兼容接口；原生 Messages 协议支持是另一项功能。
- **gemini-4-neon**：采用普通同步接口上限；long decode 需要额外接口能力，未自动启用。
  特殊模式：[{"condition": "long decode", "tokens": 1048576}]
- **gemini-4-hydrogen**：采用普通同步接口上限；long decode 需要额外接口能力，未自动启用。
  特殊模式：[{"condition": "long decode", "tokens": 1048576}]
- **gemini-4-argon**：采用普通同步接口上限；long decode 需要额外接口能力，未自动启用。
  特殊模式：[{"condition": "long decode", "tokens": 1048576}]
- **gemini-4-carbon**：采用普通同步接口上限；long decode 需要额外接口能力，未自动启用。
  特殊模式：[{"condition": "long decode", "tokens": 1048576}]
- **gemini-3.8-flash**：来源分别公布输入与输出上限；采用输入上限作为较保守的合计预算，不相加冒充统一窗口。
- **glm-5.3**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。
- **glm-5.2**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。
- **glm-5.1**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。
- **glm-5.3-flash**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。
- **glm-5.3-flashx**：官方仅以 K/M 标注；内置运行预算按十进制取整作为保守下界，并非宣称精确的二进制上限。
- **glm-5.4**：官网标注 1M / 128K，按十进制保守预算；当前仅 Coding Plan 可用，普通 Model API 尚待开放。容量收录不代表接口已可调用。
- **qwen3.8-flash**：依据千问厂商百炼官方规格；最大输入与思维链另有限制。
- **qwen3.8-max**：依据千问厂商百炼官方规格；最大输入与思维链另有限制。
- **qwen3.7-plus**：依据千问厂商百炼官方规格；最大输入与思维链另有限制。
- **qwen4-max**：采用两种模式均不超出的输出能力下界；思考模式更高上限仅记录，不修改现有推理设置。
  特殊模式：[{"condition": "thinking enabled, reasoning + answer", "tokens": 262144}]
- **kimi-k3**：官方上下文仅写 1M，运行预算取 1,000,000；输出字段最高可设 1,048,576，服务端会按剩余窗口缩减本次生成长度；默认生成上限 131,072。
- **kimi-k3.1-pro**：官方上下文仅写 1M，运行预算取 1,000,000；输出字段最高可设 1,048,576，服务端会按剩余窗口缩减本次生成长度；默认生成上限 131,072。
- **kimi-k3.1-pro-highspeed**：官方上下文仅写 1M，运行预算取 1,000,000；输出字段最高可设 1,048,576，服务端会按剩余窗口缩减本次生成长度；默认生成上限 131,072。
- **kimi-k2.7-code**：上下文预算按十进制保守取整；此来源未给出这些型号的输出上限，留空。
- **kimi-k2.7-code-highspeed**：上下文预算按十进制保守取整；此来源未给出这些型号的输出上限，留空。
- **kimi-k2.6**：2026-11-29 补核官网故障排查页。输入与输出共用 262,144 Token，实际输出上限为 262,144 减去输入 Token 数。匹配 `Pro/moonshotai/Kimi-K2.6`，不修改已有手填覆盖。
- **MiniMax-M3.1-Flash**：max_completion_tokens 的平台上限是 524,288，推荐值 131,072；不是把推荐值当成最大值。
- **MiniMax-M3**：max_completion_tokens 的平台上限是 524,288，推荐值 131,072；不是把推荐值当成最大值。
- **grok-4.7**：上下文预算按十进制取整；当前官方型号页面未列输出上限，留空。
