# 私人学伴运行架构

[学伴手册](README.md) · [公共执行引擎](../ARCHITECTURE.md) · [工具与能力](../TOOLS_AND_CAPABILITIES.md)

一次 Turn 只处理当前输入。用户提问时，前端可以边生成边显示答案。学伴主动联系时，模型先给出候选结果，调用方再决定是否发布。

```mermaid
flowchart LR
    U[私人消息] --> R[核对账户与工作区]
    P[已授权的触发] --> R
    R --> C[PartnerCapability] --> L[公共 Agent Loop]
    L -->|用户提问| A[流式回答]
    L -->|主动联系| B[候选消息或静默]
```

## 私聊怎样接续

主人在 Web 收到一道题，在飞书里回复，两个入口默认读写同一条 `companion:main` 历史。Web 选中其他会话时沿用原键，主会话的未读数保持不变。

IM 用户先用主人签发的 `/link` 码绑定私聊。每次收信都要核对私聊类型、绑定账户、学伴登记和工作区，通过后才回显到 Web 并同步一次未读。通知设置里的地址只指定收件人。旧配置仅填了地址时，消息仍保留在 Web，完成绑定后可接收新的 IM 通知。

## 一次对话怎样执行

1. [PartnerRunner](../../deeptutor/services/partners/runtime.py) 核对当前用户、学伴归属和工作区，为私人会话构造 `PartnerScope`。普通 Chat、群聊和能力转交沿用各自的路由。
2. 内部能力 [PartnerCapability.run](../../deeptutor/capabilities/partner/capability.py) 通过 `require_scope` 验证执行上下文。学伴的 [Pipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共 Agent Loop，由扩展提供本轮提示和工具。
3. 用户提问时，Runner 接收流式输出，并按本轮能力名读取最终结果。主动触发时，`run_proactive` 把学习快照交给模型，由 [collect_candidate](../../deeptutor/services/partners/proactive.py) 收集候选结果。可选检查可以静默结束。
