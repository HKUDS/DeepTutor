# 私人学伴

[开发者手册](../README.md) · [运行架构](ARCHITECTURE.md) · [测试环境](../TESTING.md)

用户在私人对话中问“怎么求矩阵的秩？”，学伴可以直接回答。若学伴受约定触发去出题，执行引擎先返回候选题，由调用方检查这次约定是否仍有效。

## 按问题查代码

| 问题 | 入口 |
| --- | --- |
| 谁在和学伴说话？ | [PartnerRunner](../../deeptutor/services/partners/runtime.py) 识别账户，[require_scope](../../deeptutor/capabilities/partner/scope.py) 复核本轮身份和工作区。 |
| 怎样调整回答方式？ | [PartnerLoopPipeline](../../deeptutor/capabilities/partner/pipeline.py) 复用公共循环。[扩展](../../deeptutor/capabilities/partner/loop.py) 按触发方式加载对话或主动消息提示。 |

## 本地验证

按[环境配置](../AGENT_SETUP.md)安装依赖后，在仓库根目录运行以下测试。用例使用隔离账户和模拟通道。

```bash
python -m pytest -q tests/services/partners/test_companion_turns.py
```
