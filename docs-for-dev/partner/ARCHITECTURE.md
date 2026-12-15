# 私人学伴运行架构

[学伴手册](README.md) · [公共执行引擎](../ARCHITECTURE.md) · [工具与能力](../TOOLS_AND_CAPABILITIES.md)

**外层调度决定何时处理，内层 Agent Loop 完成一次 Turn。** 以每晚出题为例，定时器记录下一次安排，到点后收件箱保存这次事件。学伴拿到事件才开始生成，等待期间无需调用模型。

```mermaid
flowchart TB
    U[已验证的用户消息] --> I[(收件箱 events)]
    T[(定时器 timers)] -->|到期| I
    I --> Q[领取事件与租约]
    Q --> G[核对身份和执行条件]
    G --> A[PartnerCapability 与公共 Agent Loop]
    A --> R[检查执行权并保存结果]
    R -->|用户对话| H[(会话历史)]
    R -->|主动消息| O[(待投递记录 outbox)]
    O --> W[发布到 Web]
    W --> H
    W -->|已绑定并选定| F[飞书通知]
```

## 私聊怎样接续

主人在 Web 收到一道题，在飞书里回复，两个入口默认读写同一条 `companion:main` 历史。Web 选中其他会话时沿用原键，主会话的未读数保持不变。

主人登录 Web 扫码绑定微信或飞书后，学伴把扫码人的渠道账号与当前主人关联。微信收到第一条普通私聊后取得发送所需的 `context_token`。重新扫码换号或解绑渠道时，学伴撤销该渠道先前的扫码授权，保留独立的 `/link` 绑定。

每次收信都要核对私聊类型、绑定账户、学伴登记和工作区，通过后才回显到 Web 并同步一次未读。手填或自动捕获的收件地址只用于选择通知去向。旧配置只有地址时，主人可重新扫码或发送 `/link` 码完成绑定。

## 一次对话怎样执行

1. [PartnerRunner](../../deeptutor/services/partners/runtime.py) 核对当前用户、学伴归属和工作区，为私人会话构造 `PartnerScope`。普通 Chat、群聊和能力转交沿用各自的路由。
2. 内部能力 [PartnerCapability.run](../../deeptutor/capabilities/partner/capability.py) 通过 `require_scope` 验证执行上下文。学伴的 [Pipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共 Agent Loop，由扩展提供本轮提示和工具。
3. 用户提问时，Runner 接收流式输出，并按本轮能力名读取最终结果。主动触发时，`run_proactive` 把学习快照交给模型，由 [collect_candidate](../../deeptutor/services/partners/proactive.py) 收集候选结果。可选检查可以静默结束。

## 事件怎样进入执行队列

- **用户消息**　[submit_user](../../deeptutor/services/partners/companion_runtime.py) 先通过 `admit` 入队。在线请求可以领取自己的事件以保留实时输出，失联后由后台接手。
- **定时事件**　[TimerService.fire_due](../../deeptutor/services/companion/timers.py) 在同一事务写入本次事件并推进下一次时间。
- **领取与提交**　[EventQueue.claim_next](../../deeptutor/services/companion/queue.py) 在一次写事务内回收过期租约、检查容量并领取事件。同一通道串行执行。提交时校验租约，过期的执行者无法覆盖新结果。

扩展事件类型时，在 [CompanionRuntime](../../deeptutor/services/companion/runtime.py) 注册处理函数。调度器负责领取、续租和重试。处理函数根据当前授权判断是否执行，学习内容由学伴能力生成。

## 如何排查漏发和重复发送

[CompanionInbox.record_turn](../../deeptutor/services/companion/companion_inbox.py) 保存生成结果，对需要主动发布的消息同时登记 Outbox。[CompanionDeliveryService](../../deeptutor/services/partners/companion_delivery.py) 先发布到 Web，再向选定的飞书私聊发送通知。两个步骤分别记录状态。

| 查到的状态 | 应对方式 |
| --- | --- |
| `events` 中的执行租约已过期 | 由队列回收。检查工具是否已执行，以及结果是否已经保存。 |
| `effects_unknown` | 工具可能已经改变外部状态，先核实结果，避免重复操作。 |
| `turn_done` | 沿用已保存的内容，继续写入历史或投递。 |
| `outbox.web_at_ms` 已写入 | Web 已发布。单独查看 `im_status` 与 `im_receipt` 判断飞书是否收到。 |
| `im_status=unknown` | 消息可能已送达，先核对渠道回执。系统停止自动重发。 |
