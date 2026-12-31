# 私人学伴

[开发者手册](../README.md) · [运行架构](ARCHITECTURE.md) · [测试环境](../TESTING.md)

用户在「线代」频道约好每晚八点做一道题。关掉网页后，学伴按时把题目发到已绑定的飞书私聊。随后「毕设」频道也发来一条消息。用户在飞书引用第一题作答，学伴仍会回到「线代」频道接着讲。

在 Web 进入「伙伴 → 我的学伴」。[学伴界面](../../web/components/partners/StudyCompanion.tsx) 通过 [companionApi](../../web/lib/companion-api.ts) 访问 `/api/partners/companion`。`GET /state` 查询当前状态，`POST /open` 创建或加载本人的学伴。

## 按问题查代码

| 问题 | 入口 |
| --- | --- |
| 谁在和学伴说话？ | [PartnerRunner](../../deeptutor/services/partners/runtime.py) 识别账户，[require_scope](../../deeptutor/capabilities/partner/scope.py) 复核本轮身份和工作区。 |
| 怎样调整回答方式？ | [PartnerLoopPipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共循环。[扩展](../../deeptutor/capabilities/partner/loop.py) 按触发方式加载对话或主动消息提示。 |
| 练习到点后为什么还没出现？ | 从 [TimerService](../../deeptutor/services/companion/timers.py) 找到本次到期事件，按 `event_id` 查执行状态，再按 `message_id` 查 [Web 发布](../../deeptutor/services/partners/companion_delivery.py) 和 [IM 通知](../../deeptutor/services/partners/companion_outbox.py)。 |
| 在哪里修改约定？ | [对话工具](../../deeptutor/capabilities/partner/agreements.py) 和 [HTTP 接口](../../deeptutor/api/routers/companion.py) 共用 [manage_agreement](../../deeptutor/services/companion/management.py)。 |
| 引用的消息属于哪个频道？ | [飞书适配器](../../deeptutor/partners/channels/feishu.py) 保留 `parent_id`，由 [CompanionInbox.quoted_message](../../deeptutor/services/companion/companion_inbox.py) 核对分段回执，定位原题和频道。 |
| 学伴能查哪些历史？ | [partner_search](../../deeptutor/tools/partner_memory.py) 根据当前账户、来源、频道和历史检索开关选择可读内容。 |
| 单次跟进和持续关注有什么区别？ | [单次跟进](../../deeptutor/services/companion/follow_ups.py) 绑定一次交付。[持续关注](../../deeptutor/services/companion/attention.py) 按目的和截止时间授权。 |
| 怎样追加或取消后台工作？ | [任务工具](../../deeptutor/capabilities/partner/tasks.py) 根据任务编号调用 [TaskService](../../deeptutor/services/companion/tasks.py)，完成后由原频道回信。 |

## 本地验证

按[环境配置](../AGENT_SETUP.md)安装依赖后，在仓库根目录运行以下测试。用例使用隔离账户和模拟通道。

```bash
python -m pytest -q -rs tests/services/companion tests/services/partners tests/api/test_partners_router.py
(cd web && npx vitest run tests/partner-companion.spec.tsx tests/partner-chat-continuity.spec.tsx)
```

[进程恢复用例](../../tests/services/companion/test_process_recovery.py) 验证中断后如何接续。[跨端用例](../../tests/services/partners/test_companion_integration.py) 验证一条回复应进入哪段历史。真实渠道联调时还要核对发送回执、引用 ID 和重开 Web 后的消息条数。

用 `python -m pytest -q -s tests/services/companion/benchmark_delivery.py` 对比错峰和同时到期。每组包含 24 次约定和 6 次后台任务回报。模型耗时固定，飞书 SDK 返回模拟回执。重点看是否漏发、重复以及从到期到 Web 发布的耗时。
