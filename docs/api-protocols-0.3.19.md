# 模型接口兼容（后端 0.3.19 / 插件 0.3.8）

连接保存平台、Base URL 和一把 Key；聊天模型引用连接，可独立覆盖协议、输出参数和推理强度。平台专有参数不会发送到通用兼容服务。接口协议根据连接配置确定，不依模型名自动猜测。官方 OpenAI 地址的默认协议为 Responses，其他连接默认 Chat Completions。

| 配置 | 默认 | 可选 |
|---|---|---|
| `api_protocol` | 根据平台地址；模型继承连接 | `chat_completions`、`responses` |
| `output_token_parameter` | DeepSeek 使用 `max_tokens`，其他 Chat Completions 使用 `max_completion_tokens` | 两种字段均可显式指定；Responses 固定使用 `max_output_tokens` |
| `reasoning_effort` | 服务商默认；保留原有 DeepSeek、SiliconFlow 专有配置 | 仅在服务商支持时指定。`none` 不会作为失败后的自动重试参数 |
| `context_window` / `max_output_tokens` | 服务商发现接口的明确字段或用户配置 | 不根据模型名称、协议或其他模型猜测 |

“保存并测试”复用正式任务的连接和协议，测试真实函数工具调用，单次测试最多输出 1,024 Token。正式研究仍沿用 20,000 Token 输出预留及已配置模型能力。测试达到长度上限会提示测试预算不足，不将其误判为 Key 无效。HTTP 400/422 显示经过密钥遮蔽的参数错误；401、403、404、429 有对应的账户或协议提示。网络超时不能证明 Key 无效。

Responses 采用本地完整历史，`store=false`，不使用 `previous_response_id`。SDK 返回的工具调用、加密推理项和内容块保留在消息记录中；展示、扩词 JSON 解析和历史压缩只读取文本内容。结束状态转换为现有执行器的工具完成、正常结束、输出截断标记。缺少流式结束事件、无效工具参数不能进入工具执行。Token 和缓存统计使用服务商报告值，Responses 与 Chat Completions 分开校准估算。

任务开始时固定主模型协议快照，扩词、压缩随同该配置；修改设置只影响后续任务。已有未完成任务在没有协议字段时按旧 Chat Completions 恢复。更换协议不会清除同一服务地址的 Key，改服务地址仍须明确配置对应凭据。

升级为新增配置字段和消息协议适配，不清空历史、不改变文献索引。程序回滚应配套恢复插件与后端，保留用户数据库及后续聊天。旧版本忽略新增设置字段，但不能执行 Responses 专属模型。

兼容范围是上述两种 API 协议；模型仍须支持函数工具与流式文本。原生 Anthropic Messages、Gemini generateContent、厂商独有签名认证等接口需要独立适配器或兼容网关，不宣称任意 API 均可直接连接。

实现依据：[OpenAI Responses 迁移文档](https://developers.openai.com/api/docs/guides/migrate-to-responses)。实际使用现有固定版本的 SDK，无依赖升级。
