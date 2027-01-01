---
title: 知识空间
description: 创建、版本化、同步、检查并复用为聊天、伙伴、学习笔记本、书籍与音频概览等学习界面提供依据的知识库。
quadrant: how-to
---

知识空间是你构建与管理 **RAG** 背后文档库的地方；在 Web UI 中，这个入口显示为 **Knowledge Center / 知识中心**。一个知识库（KB）可以为聊天对话、学习笔记本、书籍生成、音频概览与伙伴对话提供依据。本页聚焦 KB 生命周期；引擎架构与选型归入 [RAG 集成](/zh-cn/docs/customize/rag/)。

## 它在哪里

从左侧栏的**资料 → 知识中心**（**资料**顶部标签页之一，或 `/knowledge-bases`）进入。两个视图将职责分开：**Knowledge bases** 管理已建或已连接的资料库生命周期，**Knowledge engines** 展示当前部署可用的全部检索集成。

![知识库](/screenshots/dev/knowledge.png)

## 选择 RAG 集成

每个 KB 都绑定一个检索集成。打开 **Knowledge engines**，目录会按 Local、Server、Cloud 与 External knowledge sources 分组；建库前即可看到 **Ready**、**Needs key**、**Needs setup** 或 **Not installed**。完整比较见 [RAG 集成](/zh-cn/docs/customize/rag/)，其中 PageIndex OSS 与 PageIndex Cloud 是两个不同 contract。

## 创建一个知识库

点击 **New knowledge base** 建索引库。先选择：

- **Create new**（新建）——上传文档并构建一个全新索引。
- **Link existing**（关联已有）——复用你在别处已建好的索引；DeepTutor 就地读取，不上传、不重建索引。

然后给 KB 命名、选择**索引引擎**（LightRAG 含角色模型、LlamaIndex、GraphRAG、PageIndex、腾讯 IMA、WeKnora 或 MCP）、检索模式与存储工作区（账号库或就绪的工作区），再添加文档——各 RAG 引擎均统一支持 **ZIP 压缩包上传**。PageIndex Cloud 上传到托管服务，PageIndex OSS 在本地构建。

### 外部零拷贝 MCP 库与自动同步来源

- **基于 MCP 的零拷贝知识库（Notion、GitHub、DeepWiki）**：在 **Knowledge engines** 中直接探测并连接 `streamableHttp` MCP 服务器，无需把文件拷贝或向量化到本地，即可实时检索 **Notion**、**GitHub** 或 **DeepWiki**。
- **Zotero PDF 合集同步**：配置 Zotero 凭据（按用户私有保存），按合集直接将 Zotero 中的 PDF 同步进知识库。
- **GitHub 与 Web 来源（后台同步）**：追踪 **GitHub 仓库**（仓库、分支、路径、glob，支持非 Markdown 代码与文档文件）或有界 **Web 来源**（URL、深度 1–5、页数），支持**后台同步、实时进度显示**与定时同步计划。移除来源只会停止后续同步，已导入的文件会留在 KB 中，需要时可在 **Files** 中删除。
- **Kiwix / ZIM**：从 **Knowledge engines → Kiwix / ZIM → Connect archive** 输入 `kiwix-serve` URL 与档案，文章保留在服务器端。

![创建知识库](/screenshots/dev/knowledge-create.png)

## 知识库内部

打开一个 KB 进行管理。面板把**文档查看器**与自适应导航配在一起：

| 标签页 | 作用 |
| --- | --- |
| **Files** | 源文档、抽取状态、预览与**来源视觉覆盖率**检查；即使 KB 处于 error 状态，也可删除单个文件而无需重建整个库。 |
| **Add documents** | 上传更多 PDF、Office、Markdown、文本、代码、数据或 **ZIP 压缩包**（跨 RAG 引擎统一解包入库）。 |
| **Linked folders** | 关联一个本地文件夹，按需同步以索引新增和改动的文件。 |
| **GitHub** | 管理仓库来源（含非 Markdown 文件），支持后台同步与实时进度。 |
| **Web** | 管理有界站点抓取，支持后台同步、实时进度以及按需或每 1–168 小时定时同步。 |
| **Zotero** | 使用用户私有凭据按合集同步 Zotero PDF。 |
| **Index versions** | 扁平 `version-N` 存储目录，带有各引擎的签名与构建元数据；适用时显示 embedding 和 LightRAG 索引模型信息。 |
| **Settings** | Embedding 模型、**单库分块与解析器覆写**、检索参数、引擎信息及默认库；符合条件时预览并移动自有 KB 到另一存储工作区。 |


MarginNote 显示 **Devices** 与 **Settings**，由 add-on 推送数据。Kiwix 显示 **Articles** 与 **Settings**；可搜索 ZIM 文章并在阅读器中打开。

**版本模型。** 重新建索引写入新的 `version-N` 目录，并保留旧版本。LlamaIndex 只有在验证完成后才发布新索引；某一处理阶段结束，不代表整个索引已经可用。

## 文档解析

**Settings → Knowledge & documents → Document Parsing**（`/settings/knowledge`）在 **8 种文档解析引擎** 中选择全局默认解析器，并控制原图保留与可选的**图像描述模型**。单个知识库也可以在各自的 **Settings** 中单独覆写分块与解析器设置。保留的 PDF 还支持精确页面或区域检查。**本地模型下载默认关闭**，只有明确允许才会发生。

![文档解析设置](/screenshots/dev/settings-parsing.png)

| 引擎 | 权衡 |
| --- | --- |
| **Text-only**（内置） | 对 PDF/Office/文本做纯文本抽取。无需安装包、无下载、无版面结构。 |
| **MinerU** | 多模态解析（版面、表格、公式）。本地 CLI 下载模型，或用云 API；超大 PDF 自动拆分，重试复用已完成部分。支持 PDF；BMP、GIF、JP2、JPEG、JPG、PNG、TIFF、WebP 图片；DOCX、PPTX、XLSX。 |
| **Docling** | 结构化转换（版面/表格，含可选增强项）。首次运行下载本地模型，也可以 **remote** 模式连到 Docling Serve 服务器（无需本地安装与模型）。PDF/Office/HTML/图片。 |
| **PaddleOCR AI Studio** | 通过 API Token 将 PDF 与图片发送至 PaddleOCR AI Studio 进行版面感知 Markdown 抽取（无需本地安装与模型下载）。 |
| **Tika** | 仅远端：连接 Settings → Document Parsing 中配置的 Apache Tika 服务器，无需本地安装与模型。格式支持广 → 输出 Markdown。 |
| **markitdown** | 轻量、无下载、格式支持广 → 输出 Markdown。`pip install deeptutor[parse-markitdown]`。 |
| **PyMuPDF4LLM** | 轻量、无下载、无需 CUDA。转换 PDF、电子书、XPS、图片、文本与 Markdown，并可抽取图片。`pip install deeptutor[parse-pymupdf4llm]`。 |
| **LiteParse** | 轻量结构化解析，无需下载本地模型。`pip install deeptutor[parse-liteparse]`。 |

远程模式下，Docling 客户端通过 `POST /v1/convert/file` 提交文件，通过 `GET /health` 和 `GET /version` 检查服务。客户端为转换请求设置了 300 秒超时。可使用 Docling Serve 或提供这三个接口的兼容服务。

同样的操作在 CLI 里。见[命令参考](/zh-cn/docs/developers/reference/cli/)。

## 提示

- 在构建正式 KB 前，先到 **Settings → Embedding models** 配好 embedding 提供商。
- 若更换了 embedding 模型，请重建索引，而不要混用向量空间；原生 LightRAG 索引会记录 embedding，恢复或重建前拒绝查询。
- 中断后查看**索引恢复详情**：重试复用已验证的解析结果与兼容的 LlamaIndex 向量化检查点；未检查点化的工作重新执行。取消等待安全边界。
- 留一个小的测试 KB 用于伙伴/渠道冒烟测试。
- 用 Docker 时，持久化整个 `data/` 目录树，让 KB 版本能在容器重启后存活。

## 另见

- [RAG 集成](/zh-cn/docs/customize/rag/)——比较知识库背后的知识引擎
- [聊天](/zh-cn/docs/learning-workspace/chat/)——把 KB 挂到一轮里
- [沉浸式阅读](/zh-cn/docs/learning-workspace/reading/)——读一份文档，而不是给一整个语料库建索引
- [书籍](/zh-cn/docs/learning-workspace/books/)——从 KB 编译学习材料
- [伙伴](/zh-cn/docs/channels/)——把 KB 拷贝进伙伴工作区
- [设置](/zh-cn/docs/self-hosting/settings/)——embedding 提供商与解析引擎

## 在工作区中使用知识库

在目标工作区创建知识库并等索引就绪。未手动选择的聊天继承工作区已就绪的指定库或默认库；知识库选择器可覆盖继承。先用能对照原文核验的问题测试，例如：“第二章对平稳性作了哪些假设？请引用来源。”检查检索段落后再扩充材料。上传到一段对话的附件不会自动加入知识库。

资源分配决定工作区可使用哪些知识库；共享可用性与转移归属不同。知识库设置提供工作区迁移时，应先检查预览、资源分配与阻碍项再确认。知识库可为聊天、书籍等支持的活动提供来源依据；希望在导师旁直接查看原文时，则适合使用阅读。
