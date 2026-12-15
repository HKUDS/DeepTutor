# 私人学伴

[开发者手册](../README.md) · [运行架构](ARCHITECTURE.md) · [测试环境](../TESTING.md)

用户约好每天晚上八点练一道线代题。关掉页面后，服务仍会在到点时生成题目。用户回来时，可以在原对话接着作答。

## 按问题查代码

| 问题 | 入口 |
| --- | --- |
| 谁在和学伴说话？ | [PartnerRunner](../../deeptutor/services/partners/runtime.py) 识别账户，[require_scope](../../deeptutor/capabilities/partner/scope.py) 复核本轮身份和工作区。 |
| 怎样调整回答方式？ | [PartnerLoopPipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共循环。[扩展](../../deeptutor/capabilities/partner/loop.py) 按触发方式加载对话或主动消息提示。 |
| 练习到点后为什么还没出现？ | 从 [TimerService](../../deeptutor/services/companion/timers.py) 找到本次到期事件，按 `event_id` 查执行状态，再按 `message_id` 查 [Web 发布](../../deeptutor/services/partners/companion_delivery.py)和 [IM 通知](../../deeptutor/services/partners/companion_outbox.py)。 |

## 本地验证

按[环境配置](../AGENT_SETUP.md)安装依赖后，在仓库根目录运行以下测试。用例使用隔离账户和模拟通道。

```bash
python -m pytest -q -rs tests/services/companion tests/services/partners tests/api/test_partners_router.py
```
