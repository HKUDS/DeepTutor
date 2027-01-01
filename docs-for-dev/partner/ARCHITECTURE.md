# 私人学伴运行架构

[学伴手册](README.md) · [公共执行引擎](../ARCHITECTURE.md) · [工具与能力](../TOOLS_AND_CAPABILITIES.md)

**外层调度决定何时处理，内层 Agent Loop 完成一次 Turn。** 以每晚出题为例，定时器记录下一次安排，到点后收件箱保存这次事件。学伴拿到事件才开始生成，等待期间无需调用模型。

```mermaid
flowchart TB
    U[已验证的主人消息] --> I[(Inbox)]
    T[(Timer)] -->|约定或跟进到期| I
    I --> S[按频道领取，用户优先]
    S -->|主人输入| C[对话 Turn]
    S -->|约定有效且额度充足| A[run_proactive]
    A -->|静默| E[结束]
    A -->|有候选| D[保存草稿和待发布记录]
    D --> G{租约、输入版本、约定仍有效？}
    G -->|用户已插话| I
    G -->|有效| P[发布到 Web，登记未读与额度]
    C --> H[(频道历史)]
    C -->|委托任务| B[独立任务通道]
    B -->|结果回到原频道| I
    S -->|任务完成| R[原频道生成答复]
    R --> D
    P --> H
    P -->|已授权的单次跟进| T
    P -->|确认事件，释放频道| O[(Outbox)]
    O -->|复核后单次发送| F[微信或飞书]
    F -->|分段回执或失败状态| O
```

## 私聊怎样接续

主人在 Web 收到一道题，在飞书里回复，两个入口默认读写同一条 `companion:main` 历史。Web 选中其他频道时沿用原键，主频道的未读数保持不变。

主人登录 Web 扫码绑定微信或飞书后，学伴把扫码人的渠道账号与当前主人关联。微信收到第一条普通私聊后取得发送所需的 `context_token`。重新扫码换号或解绑渠道时，学伴撤销该渠道先前的扫码授权，保留独立的 `/link` 绑定。

每次收信都要核对私聊类型、绑定账户、学伴登记和工作区，通过后才回显到 Web 并同步对应频道的未读。手填或自动捕获的收件地址只用于选择通知去向。旧配置只有地址时，主人可重新扫码或发送 `/link` 码完成绑定。

## 一次对话怎样执行

1. [PartnerRunner](../../deeptutor/services/partners/runtime.py) 核对当前用户、学伴归属和工作区，为私人会话构造 `PartnerScope`。普通 Chat、群聊和能力转交沿用各自的路由。
2. 内部能力 [PartnerCapability.run](../../deeptutor/capabilities/partner/capability.py) 通过 `require_scope` 验证执行上下文。学伴的 [Pipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共 Agent Loop，由扩展提供本轮提示和工具。
3. 用户提问时，Runner 接收流式输出，并按本轮能力名读取最终结果。主动触发时，`run_proactive` 把学习快照交给模型，由 [collect_candidate](../../deeptutor/services/partners/proactive.py) 收集候选结果。可选检查可以静默结束。

## 事件怎样进入执行队列

- **用户消息**　[submit_user](../../deeptutor/services/partners/companion_runtime.py) 先通过 `admit` 入队。在线请求可以领取自己的事件以保留实时输出，失联后由后台接手。
- **定时事件**　[TimerService.fire_due](../../deeptutor/services/companion/timers.py) 在同一事务写入本次事件并推进下一次时间。[Scheduler](../../deeptutor/services/companion/scheduler.py) 分开运行 `run_scanner` 和 `run_worker`，生成上一题时仍能处理下一次到期。
- **领取与提交**　[EventQueue.claim_next](../../deeptutor/services/companion/queue.py) 在一次写事务内回收过期租约、检查容量并领取事件。同一通道串行执行。提交时校验租约，过期的执行者无法覆盖新结果。

扩展事件类型时，在 [CompanionRuntime](../../deeptutor/services/companion/runtime.py) 注册处理函数。调度器负责领取、续租和重试。处理函数根据当前授权判断是否执行，学习内容由学伴能力生成。

## 用户在出题时插话

假设用户在晚上八点说「今天换成概率题」。收件时，当前频道的输入版本加一。旧稿即使已经生成，也要在 [发布事务](../../deeptutor/services/companion/providers.py) 里重新核对租约、约定版本和输入版本。用户先入队时，学伴先处理这句话，再带上本次插话重新生成。正常履约时按约定所在时区读取当天的频道记录。第二天仍按原约定出题。「今晚算了」只跳过本次，指代不清时请用户确认。

发布先拿到写锁时，消息写入约定所在的频道。之后的「今晚算了」会取消这次尚未领取的通知。已交给渠道的请求可能仍会送达。

## 发布和通知如何恢复

[调度循环](../../deeptutor/services/companion/scheduler.py) 收到唤醒就检查，空闲时每 5 秒扫描。共享数据库最多同时执行 8 个事件，每个租约 60 秒，每 20 秒续期。每个进程同时运行一个 [Outbox.flush](../../deeptutor/services/partners/companion_outbox.py)，一批最多 32 条。慢渠道会延迟同批后续通知，频道可以继续聊天。

## 约定与授权

对话和 Web API 共用 `AgreementRequest`。创建或修改约定会更新对应的定时器。只跳过一次时，用 `agreement_id`、`revision` 和 `scheduled_at` 定位目标，保留之后的周期安排。

用户可以只授权学伴跟进下一次练习。学伴提出跟进并发布原消息后，[FollowUpService.schedule](../../deeptutor/services/companion/follow_ups.py) 才安排 `follow_up_due`。到期时重新核对原消息和授权，用户已完成练习时可以保持安静。

持续关注由 [AttentionService](../../deeptutor/services/companion/attention.py) 保存目的、频道和期限。`heartbeat_due` 触发检查，调用模型前核对授权和预算。学伴可以通知用户、静默结束或提出稍后复查。生成、发布和通知重试都会核对授权。撤销或过期后，已发布的 Web 消息仍可查看，尚未发送的通知和复查停止执行。

## 频道、引用与上下文

[主频道和主题频道](../../deeptutor/services/companion/channels.py) 平级。一个频道对应一段连续对话，直接包含多次 Turn。主频道沿用 `companion:main`。Web 和飞书是访问这段对话的渠道。

飞书私聊先验证发送人和已绑定的接收账号。引用回复用 `parent_id` 匹配 outbox_parts.im_receipt。任一已送达分段都可以定位原题。学伴核对主人、工作区、收件人和绑定时间后，取得原频道和原消息 ID，再从 [conversation_history](../../deeptutor/services/partners/sessions.py) 读取原题起的上下文。这样，即使另一频道刚发来新题，回答也能接回原题。未读和回复记录按频道清除。解绑再绑定后，旧回执只触发澄清。

学伴可以读取已授权的账户记忆。学伴偏好在各频道共享，普通 Chat 不读取这份私有记忆。频道笔记记录本主题的进展。[历史检索](../../deeptutor/tools/partner_memory.py) 默认关闭，升级旧设置时也不会自动开启。用户开启后，学伴可在对话和定时任务中检索本人 Chat 及其他频道的消息和笔记。关闭后仅可检索当前频道，已授权的引用仍可使用。

## 后台任务怎样交回结果

[delegate_task](../../deeptutor/capabilities/partner/tasks.py) 需要完整目标、必要上下文或明确引用，也可以携带已完成的步骤。[TaskService.delegate](../../deeptutor/services/companion/tasks.py) 在同一事务创建任务并写入 `task_start`，随即返回任务 ID。

后台任务通过 `task:<id>` 单独排队，复用收件箱和租约。全局 8 个执行名额中后台任务最多使用 6 个，每个用户最多同时运行 2 个后台任务。追加要求写入任务通道，执行者在边界读取更新并检查取消状态。完成时，`task_completed` 回到原频道的收件箱，由频道决定如何答复。任务回报和文件随同一条 Web 消息发布，不占用每日主动消息额度。

## 如何排查漏发和重复发送

[Delivery](../../deeptutor/services/partners/companion_delivery.py) 负责发布、未读、每日额度和单次渠道调用。嵌套写锁按 SQLite、状态文件、会话历史的顺序获取。进程中断时，按消息 ID 核对历史，已写入就补回首次发布时间与目标，只有预留就退回额度和未读。实时推送和网络请求在提交后执行。

| 观察到的状态 | 下一步 |
| --- | --- |
| 执行租约已过期 | 队列核对工具执行记录、草稿和已发布的消息，再决定继续执行或补齐状态。 |
| `effects_unknown` | 工具可能已产生外部影响，先核实结果。 |
| `turn_done` | 沿用有效的草稿。用户已经插话时，先对账再撤下旧稿。 |
| `events.status=delivered` 且 `outbox.web_at_ms` 有值 | Web 已发布。通知结果看 `outbox.im_status`，飞书每段回执在 `outbox_parts.im_receipt`。 |
| `retry` | 明确的临时失败，分别等 1、5 分钟，最多共 3 次。重试前复核暂停、改期、免打扰、发布日和原绑定。 |
| `unknown` | 微信停止重发。飞书仅在同一分段首次请求起 1 小时内，且目标、请求 UUID 和内容都相同时按剩余次数重试。 |
