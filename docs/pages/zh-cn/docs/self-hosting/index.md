---
title: 运行目录与配置文件
description: 自部署 DeepTutor 将设置、工作区与账户数据存放在哪里，以及实际读取的设置 JSON 与 setup 可写配置项。
quadrant: reference
---

每条安装路径最终都落到同一套**运行目录（runtime home）**结构。设置保存在启动目录下的 `data/user/settings/`，或由 `DEEPTUTOR_HOME` / `deeptutor start --home` 显式指定。知识库、记忆、伙伴运行状态、多用户账户和审计日志都在同一棵 `data/` 目录树中——部署时请将它与单独配置的内容工作区目录一并持久化。

运行目录是部署的底层存储根，与应用内按学科切换的工作区不是一回事：**聊天、学习、资料**以及工作区**任务看板**跟随当前工作区切换；**伙伴、日历、个性化**与**应用与扩展**则属于账户级资源。

## 选择自部署路径

| 路径 | 适用场景 | 指南 |
| --- | --- | --- |
| **Docker** | 单容器运行完整 Web 应用，配持久化卷与反向代理 | [Docker 部署与运维](/zh-cn/docs/self-hosting/docker/) |
| **PyPI** | 已发布的 1.7+ 模块化安装包（`deeptutor[full]`） | [从 PyPI 安装](/zh-cn/docs/self-hosting/pypi/) |
| **源码** | 运行当前 `dev` 分支、二次开发与前端热重载 | [从源码运行](/zh-cn/docs/self-hosting/source/) |
| **纯 CLI** | 无头服务器或供外部 Agent 调度，不启动 Web 前端 | [纯 CLI 安装](/zh-cn/docs/self-hosting/cli-only/) |
| **多用户部署** | 面向团队或课堂，启用账号认证、角色与策略 | [多用户部署](/zh-cn/docs/self-hosting/multi-user/) |
| **桌面端** | 个人电脑双击即用，自带 Python 与 Node 运行时 | [桌面端快速入门](/zh-cn/docs/get-started/desktop/) |

## 应用读取的设置 JSON 文件

DeepTutor 从运行目录内的 `data/user/settings/*.json` 读取配置（项目根目录的 `.env` 不会被加载；进程环境变量仅覆盖端口等少量启动参数，`.env.example` 仅用于 Podman 宿主机端口映射）。可视化界面说明见[设置](/zh-cn/docs/self-hosting/settings/)。

| 文件 | 内容 |
| --- | --- |
| `interface.json` | 个人界面偏好，包括界面语言、回复语言和主题。 |
| `system.json` | 服务端口及服务端 API 基址。`next_public_api_base` 是前端服务器访问后端的内网地址；开启认证后 `cors_origins` 列出允许调用 API 的页面来源。 |
| `document_parsing.json` | 文档解析引擎选择。 |
| `model_catalog.json` | 模型提供方配置与已选模型。 |
| `auth.json` | 多用户认证（`enabled`、`token_expire_hours`、`cookie_secure`，详见[多用户部署](/zh-cn/docs/self-hosting/multi-user/)）。 |

## `setup` 能力允许写入的配置键

以下配置项来自 `deeptutor/services/config/settings_spec.py`，定义了对话式 `setup` 能力允许修改的范围（API 密钥不在此列，凭据始终通过专用设置表单直接提交）：

| 键 | 区域 | 范围 | 生效方式 |
| --- | --- | --- | --- |
| `interface.language` | interface | personal | 立即生效 |
| `interface.response_language` | interface | personal | 立即生效 |
| `interface.theme` | interface | personal | 立即生效 |
| `document_parsing.engine` | parsing | global | 立即生效；已解析文档保留原文直到重新上传 |
| `catalog.llm` | models | global | 连通性探测通过后立即生效 |
| `catalog.embedding` | models | global | 连通性探测通过后需重建索引 |
| `catalog.search` | models | global | 立即生效 |
| `web_fetch.backend` | models | global | 立即生效 |

`personal` 项写入调用者自己的 `interface.json`；`global` 项写入部署共享设置，仅管理员可修改。
