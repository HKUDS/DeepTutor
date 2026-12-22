# 旧 cron 兼容与迁移

[私人学伴](README.md) · [运行架构](ARCHITECTURE.md)

旧数据中的 `owner.kind="companion"` 任务由 cron executor 交给学伴运行时。每次触发按原任务 ID 和原定时间创建一条有独立来源的单次约定，再经过现有事件队列、暂停、静默时段、每日上限和投递检查。重复执行同一次触发会复用原约定。普通 chat 和 partner cron 继续使用原来的执行入口。

兼容入口要求任务保留有效的 `state.next_run_at_ms`，并且目标仍是有实际归属账户的学伴。显式保存的 `owner.user_id` 必须与学伴账户一致。没有归属账户的旧管理员任务需要人工确认目标。

## 执行迁移

在安装了 partners 模块的环境中，从项目根目录运行预览。使用与服务相同的 `DEEPTUTOR_HOME` 和运行账户。

```bash
python -m deeptutor.services.companion.cron_bridge --timezone Asia/Shanghai
```

检查输出中的任务 ID。`migrated` 表示可转换，`already` 表示已找到对应来源，`manual` 按任务 ID 给出无法自动转换的原因。默认预览保留旧任务，不创建约定。停用的任务保持原样。

确认预览后，先停止使用此数据目录的所有 DeepTutor 服务进程，再执行迁移。cron 和学伴后台调度器必须保持停止，直到命令结束。已经开始投递的 cron 执行无法通过数据库交接撤回。

```bash
python -m deeptutor.services.companion.cron_bridge --apply --timezone Asia/Shanghai
```

命令逐项保存约定，再删除对应 cron 记录。交接在 cron 写锁内复核原记录，遇到同时编辑或删除时保留变更并报告。两个数据库之间中断时，旧 cron 记录会保留，重试复用 `cron:<job_id>` 来源，不覆盖用户对已迁移约定的编辑。已保存的单次约定即使已过触发时间，也可以重试完成交接。用户已删除的迁移约定也不会被重建。完成后可以重启服务。

`--timezone` 为没有显式时区的任务指定服务器原有 IANA 时区。已保存的 `schedule.tz` 优先。无法可靠识别本地时区时命令报告需要明确指定时区，避免将本地时间按 UTC 迁移。

## 自动转换范围

- 未来的 `at` 任务转换为单次约定。
- 五字段 cron 中，分钟和小时各为单个数值、日期和月份均为 `*` 的任务可转换为每日或每周约定。
- 星期支持 `*`、数字、英文缩写、列表和升序范围。`0` 和 `7` 都表示周日。
- 间隔任务、步进、多时刻、按日期或月份筛选、过期单次任务，以及运行一次即删除的循环任务留在 `manual` 中，原记录保留。

迁移保留已有循环任务的待执行时间。已错过的触发继续采用现有约定运行时的宽限与过期规则。每个原任务保留独立来源，即使内容和时间相同，也不会合并两个不同任务。普通对话创建约定继续使用内容与时间去重。

## 管理接口与验证

已落地的管理接口位于 `deeptutor/api/routers/companion.py`，由 `manage_agreement` 处理约定操作。`/api/partners/companion` 下提供 `GET /state`、`POST /open`、`POST /read`、`POST /agreements` 和 `PATCH /settings`，继续使用当前登录账户的学伴身份。

```bash
python -m pytest -q tests/services/companion/test_cron_bridge.py tests/services/cron
```
