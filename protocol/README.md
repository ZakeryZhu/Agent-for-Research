# 本地通信协议 v1

服务标识 `zotero-research-agent`。所有接口需本机配对 token；数据命名空间格式为 8—80 个字母、数字或连字符。配对密钥不得放入 URL 或日志。

| 接口 | 用途 |
|---|---|
| `GET /v1/health` | 服务、版本和协议握手 |
| `GET/PUT /v1/{ns}/settings` | 连接和用途设置；GET 不返回 Key |
| `POST /v1/{ns}/settings/test/{role}` | 用户主动执行角色测试 |
| `GET/PUT /v1/{ns}/authorization` | 授权范围；空范围撤销新研究使用 |
| `POST /v1/{ns}/sources/reconcile` | 完整授权快照；必须显式 `complete_snapshot=true` |
| `GET /v1/{ns}/sources` | 附件索引状态 |
| `POST /v1/{ns}/sources/retry` | 重试失败附件 |
| `GET/POST /v1/{ns}/conversations` | 会话列表和新建 |
| `GET/PATCH /v1/{ns}/conversations/{cid}` | 消息恢复和重命名 |
| `POST /v1/{ns}/conversations/{cid}/tasks` | 新问题、范围、引用、主模型；含幂等 request_id |
| `GET .../tasks/{tid}/events` | SSE：真实进度、答案增量、最终状态 |
| `GET .../tasks/{tid}` | 用量、来源、过程等任务详情 |
| `POST .../tasks/{tid}/stop` | 取消后续执行 |
| `GET .../tasks/{tid}/source/{chunk_id}` | 经过任务来源校验的附件页码映射 |

`conversation_id` 标识聊天，`task_id` 标识一次研究，消息 ID 标识具体问答。范围和模型快照在新任务创建时固定；重连事件流不重发模型任务，也不重复登记用量。

研究范围支持已授权全库、具体来源 ID、收藏（显式是否包含子收藏）。过滤实际作用于三路召回和后续读取，不仅是 Prompt 提醒。

物理页在后端为 1 起始；Zotero 阅读器 `pageIndex` 为 0 起始，由插件转换。助手选区携带真实消息 ID；PDF 选区携带 library/item/attachment key 和页码，无对应 Chunk 时不虚构 Chunk ID。
