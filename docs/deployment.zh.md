# 部署

工作区以 AMP 的形式随附，运行在 Cloudera AI 上。
AMP 创建两个作业和两个应用。
作业构建 Python 环境和演示状态。一个应用提供工作区服务，另一个应用提供本文档站点。

!!! warning "未在真实工作区上测试"
    AMP 尚未在真实的 Cloudera AI 工作区上运行过。
    依赖锁文件记录的是经过测试的 macOS arm64 环境。Linux 安装未经测试。
    应用代理的公共主机设置在运行之前只是一个假设。

## AMP 创建什么

```mermaid
flowchart LR
  J1[作业 1<br/>setup_environment<br/>无提供方调用] --> J2[作业 2<br/>prepare_demo<br/>实际的 Mistral 调用]
  J2 --> APP[应用<br/>Semantic Workspace]
  DOCS[应用<br/>Semantic Workspace docs<br/>无依赖]
  J1 -.创建.-> V[(venv)]
  J1 -.创建.-> AC[(应用副本)]
  J2 -.构建.-> ST[(状态目录)]
  APP -.读取.-> ST
```

| 步骤 | 脚本 | 作用 | 资源 |
| --- | --- | --- | --- |
| 应用 `Semantic Workspace docs` | `cai/start_docs.py` | 在自己的小型 venv 中用 `mkdocs build` 构建本文档站点，并在 `CDSW_APP_PORT` 上提供服务。它不依赖任何作业，也不调用提供方 | 1 CPU、2 GB |
| 作业 `setup_environment` | `cai/setup_environment.py` | 把 `requirements-v2.lock` 和 `pgserver` 安装到 venv；把代码复制到应用文件夹；下载固定的 AdventureWorks 示例并构建它的表；检查 PostgreSQL 工具和导入 | 2 CPU、8 GB、45 分钟超时 |
| 作业 `prepare_demo` | `cai/prepare_demo.py` | 摄取两个数据集的已注册来源，并构建每个概念目录 | 2 CPU、8 GB、90 分钟超时 |
| 应用 `Semantic Workspace` | `cai/start_app.py` | 在 `CDSW_APP_PORT` 上提供工作区服务，使用演示状态的私有 PostgreSQL | 2 CPU、8 GB |

文档应用是第一个任务。它不等待任何作业，也不读取工作区状态。

运行时是带 Python 3.12 内核的 PBJ Workbench 编辑器，Standard 版本。

在启动页面上：

- 如果页面提示推荐的运行时不存在，请手动选择 PBJ Workbench、Python 3.12 和 Standard。
- 关闭 **Enable Spark**。工作区不使用 Spark；当 Spark 附加组件不可用时，第一步会失败。
- `MISTRAL_API_KEY` 不能为空，启动页面会拒绝空值。

设置脚本会为自己的命令关闭运行时默认的 pip“用户级安装”（`PIP_USER=0`），因为 pip 无法在 venv 中进行“用户级”安装。

`setup_environment` 不调用任何提供方。可以安全地重新运行。在 `git pull` 之后请重新运行它。
`prepare_demo` 可以续跑。它大约需要 15 分钟。
重新运行 `prepare_demo` 之前请停止应用，因为状态只有一把锁。

## 文件夹

所有文件夹都在 `/home/cdsw` 之下，它是作业和应用共享的唯一文件夹。

| 文件夹 | 内容 |
| --- | --- |
| `/home/cdsw` | AMP 检出目录 |
| `/home/cdsw/.venv-semantic-workspace` | venv |
| `/home/cdsw/.semantic-workspace-app` | 作业和应用运行所用的应用副本 |
| `/home/cdsw/.semantic-workspace-state` | 私有 PostgreSQL、证据索引、目录、连接 |

应用副本的存在只有一个原因。
服务器拒绝位于仓库内部的状态文件夹，而在 Cloudera AI 上仓库就是 `/home/cdsw` 本身。

### 状态目录

| 路径 | 内容 |
| --- | --- |
| `pgdata/` | 私有 PostgreSQL 数据目录 |
| `mapped-evidence/chunk-index/` | LanceDB 分块索引 |
| `mapped-evidence/embedding-cache/` | 缓存的嵌入 |
| `connections.json` | 写入目标设置，仅所有者可读 |

PostgreSQL 16 来自 `pgserver` wheel。它不需要 root，也不需要 Docker。
没有 PostgreSQL 工具时，服务器仍然启动，但是只读，没有审核、证据或回答。

## 环境变量

### 在 AMP 清单中声明

| 变量 | 是否必需 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `MISTRAL_API_KEY` | 是 | — | Mistral API 密钥。是机密。从不打印。 |
| `MISTRAL_OCR_MODEL` | 否 | `mistral-ocr-4-1` | OCR 模型 |
| `MISTRAL_AUDIO_MODEL` | 否 | `voxtral-mini-transcribe-3` | 音频上传的转写模型。未设置时，代码默认值是 `voxtral-mini-2602`。 |
| `DEMO_HOLD_OUT` | 否 | `MFG-114` | 以逗号分隔的来源键，`prepare_demo` 会让它们保持未处理，留待实际摄取。为空则准备每个来源。 |
| `V2_ICEBERG_ROUTE` | 否 | 空 | `trino` 通过 Cloudera Lakehouse Engine (Trino) 把已确认的行写入 Iceberg |
| `V2_TRINO_URL` | 否 | 空 | Trino 端点的 HTTPS URL |
| `V2_TRINO_CA` | 否 | 空 | Trino 端点的 CA 包，位于项目内 |
| `CDE_TOKEN` | 否 | 空 | Trino 路径的工作负载令牌（JWT）。是机密。从不打印。 |
| `V2_PROVIDER_BASE_URL` | 否 | 空 | 所有模型调用（对话、OCR、转写、嵌入）的基础地址，例如 `http://host:8000/v1`。地址必须以 `/v1` 结尾。地址有误时服务在启动时即停止。为空则继续使用 Mistral。 |
| `V2_CHAT_BASE_URL` | 否 | 空 | 仅用于对话调用的基础地址。优先于 `V2_PROVIDER_BASE_URL`。 |
| `V2_OCR_BASE_URL` | 否 | 空 | 仅用于 OCR 的基础地址。优先于 `V2_PROVIDER_BASE_URL`。 |
| `V2_TRANSCRIBE_BASE_URL` | 否 | 空 | 仅用于转写的基础地址。优先于 `V2_PROVIDER_BASE_URL`。 |
| `V2_EMBED_BASE_URL` | 否 | 空 | 仅用于嵌入的基础地址。优先于 `V2_PROVIDER_BASE_URL`。更改嵌入空间需要新建索引。 |
| `V2_EMBED_MODEL` | 否 | 空 | 嵌入模型名称；默认 `mistral-embed`。更改嵌入空间需要新建索引。 |
| `V2_EMBED_DIMENSION` | 否 | 空 | 嵌入维度；默认 `1024`。更改嵌入空间需要新建索引。 |

OCR 和转写保持 Mistral 形式的请求，因此其地址必须支持该请求形式。API 密钥设置保留原名称；对于无需认证的服务器，可设置任意值。

### 由 Cloudera AI 注入

| 变量 | 用途 |
| --- | --- |
| `CDSW_APP_PORT` | 应用端口。服务器在其上绑定回环地址。本地默认值：8137。 |
| `CDSW_DOMAIN` | 与子域 `semantic-workspace` 一起给出公共主机 |

### 由启动脚本设置

| 变量 | 用途 |
| --- | --- |
| `V2_PG_BIN` | 来自 `pgserver` 的 PostgreSQL 工具所在文件夹 |
| `V2_ALLOWED_HOSTS` | 服务器在 `Host` 头中接受的公共主机名 |

### 可选调优，由代码读取

| 变量 | 默认值 | 含义 |
| --- | --- | --- |
| `V2_ANSWER_MODEL` | `mistral-small-2603` | 回答计划和读取模型 |
| `V2_INTERPRETER_MODEL` | `mistral-small-2603` | 管线 A 决策模型 |
| `V2_INTERPRET_PROMPT` | `interp-v3` | 管线 A 决策提示词 |
| `V2_CANDIDATE_VARIANT` | `two_step` | 候选方法 |
| `V2_SHORTLIST_POOL` | 60 | 第一步列表大小 |
| `V2_WHOLE_CATALOG_MAX` | 150 | 目录大小不超过此值时，提供整个目录 |
| `V2_SHORTLIST_EXTRA` | 0 | 加入候选清单的额外候选 |
| `V2_INTERPRET_WORKERS` | 4 | 并行决策调用 |
| `V2_MAX_LINKED_CHUNKS` | 256 | 每个来源解读的分块数 |
| `V2_FIELD_PASSAGES` | 开启 | `0` 关闭字段段落 |
| `V2_ASK_CATALOG` | `published` | 任何其他值都会使回答不再读取已发布的目录 |
| `V2_LINK_FIXES` | 关闭 | `1` 为链接开启较新的段落切分和记录键规则。版本配置把它设为 `1` |
| `V2_LINK_P2` | 关闭 | 未设置即关闭。`1` 开启第二轮链接改进：对叙述性文字逐值追问、含 3 个以上值的段落最多 8 条链接、行项目的记录键，以及对每条链接的检查给出更宽松的“否”。用逗号分隔的 `prose`、`cap`、`linekeys`、`verify` 列表只开启列出的各项。版本配置把它设为 `1` |

追踪和安全规则默认关闭，设置后才开启。

| 变量 | 默认值 | 含义 |
| --- | --- | --- |
| `V2_TRACE_DIR` | 未设置 | 追踪文件所在的文件夹，每个 span 一行 JSON。未设置即不追踪 |
| `PHOENIX_COLLECTOR_ENDPOINT` | 未设置 | Phoenix 收集器的地址。追踪也会发送到那里 |
| `PHOENIX_API_KEY` | 未设置 | 登录已开启时，Phoenix 收集器的密钥。绝不打印 |
| `V2_TRACE_CONTENT` | 未设置 | `full` 记录问题、段落和回答的文本。默认只记录标识符、计数、模型名和耗时 |
| `V2_TRACE_UI_URL` | 未设置 | 追踪界面的地址（http 或 https）。管理页和 Ask 回答会链接到它。地址有误时服务在启动时即停止 |
| `V2_GUARD_MODEL` | 未设置 | 提问使用的检查模型。它在回答运行前检查问题，在回答发出前检查回答。未设置即安全规则不生效 |
| `V2_GUARD_CARDS_OFF` | 未设置 | 默认值：要关闭的规则卡编号，以逗号分隔。管理员可在“安全规则”管理页逐张开启或关闭规则卡，该保存的选择优先于此设置。列表，例如 `off_topic,personal_data`。关闭的规则卡不会发给检查模型，也不会被报告。未知编号会被忽略，并显示在“安全规则”页。某一阶段的规则卡全部关闭时，该阶段不调用检查模型，状态为 `inactive`。填入 `secret_leak` 只移除模型规则卡：对回答中已配置密钥的代码检查仍然有效 |

Phoenix 收集器默认开启登录；没有密钥时它会拒绝追踪，追踪页会显示收集器拒绝接收追踪。

追踪需要软件包的 `trace` 附加依赖（锁文件已包含）。
追踪中从不包含机密、异常消息或堆栈。
违反安全规则时，回答会被一条提示替换。超出范围规则只做标记：回答照常返回，状态为 `flagged`。
检查模型失败或超时时，回答照常返回，状态为 `not_checked`。
安全规则覆盖 `/api/ask` 和 `/api/answer`，不覆盖写入预览与确认的路由，也不覆盖摄取时的文档文本。

## 版本配置

应用和 `prepare_demo` 作业以这些开关启动，与演示一致。项目设置中的同名变量会覆盖它们。不含 Iceberg 或 Trino 设置。空的项目设置视为未设置；要关闭某个开关，请把它设为 `0`。

| 开关 | 值 | 开启的内容 |
| --- | --- | --- |
| `V2_AMENDMENTS` | `1` | 把带编号的条款切成独立段落，并把修订某条款或更改某个值的段落链接到它所更改的定义；旧值保留，角色为“earlier”，该链接会被标记待审核。不写入任何文件 |
| `V2_ASK_AGENT` | `1` | Ask 代理循环 |
| `V2_ASK_ONTOLOGY` | `1` | 让 Ask 代理循环按键查找一条记录，并沿既定本体的链接从它继续查找 |
| `V2_ASK_VERIFY` | `1` | 检查每个 Ask 答案：问题陈述的条件是否与计划一致，以及引用的段落是否回答了问题；无法读取的检查绝不算通过 |
| `V2_CONCEPT_GATES` | `1` | 新概念先作为候选等待，只有在文档中反复出现、附着于已知实体并通过投票后才进入审核；只使用已批准的概念 |
| `V2_DOC_CONCEPTS` | `1` | 没有定义的已批准新概念成为链接目标，链接到语义层 |
| `V2_FORM_FIELDS` | `1` | 把任何语言的任何表单切分为“标签加值”的段落 |
| `V2_FOUNDATION` | `1` | 读取既定本体及其模型映射，使链接采用它们声明的记录标识和关系；缺少这两个文件时，流水线照常运行 |
| `V2_LINK_VERIFY` | `flag` | 对模型未链接的带标签字段再问一次；这样找到的链接会被标记待审核。已有链接不会重新检查 |
| `V2_ONTOLOGY` | `1` | 针对每个目录版本，在新的 Ossie 文件中构建新实体和链接，与既定本体并存，并随目录一起发布 |
| `V2_PROSE_PASS` | `1` | 对散文中未链接的值再问一次，并忽略仅是条款引用或属于更长数字一部分的数字 |
| `V2_RECORD_KEYS` | `1` | 把段落中写出的订单、采购订单和账户编号匹配到持有它们的表行 |
| `V2_TURN_PASSAGES` | `1` | 按发言轮次切分段落 |
| `V2_ZH_LINKING` | `1` | 支持中文的链接：规范化的日期和数字、用于检索的英文释义，以及中文实体词 |
| `V2_ZH_SOURCES` | `1` | 把中文制造合同加入来源 |
| `V2_DECISION_MODEL` | `mistral-medium-2604` | 决定链接的模型 |
| `V2_LINK_FIXES` | `1` | 第一轮链接改进：较新的段落切分和记录键规则 |
| `V2_LINK_P2` | `1` | 第二轮链接改进：对叙述性文字逐值追问、含 3 个以上值的段落最多 8 条链接、行项目的记录键，以及对每条链接的检查给出更宽松的“否” |
| `V2_SHORTLIST_MODEL` | `mistral-medium-2604` | 为候选项做短名单的模型 |
| `V2_ASK_ROUTE` | `one` | 问答先做一次路由调用，选择直接路径、汇总路径或智能体循环。`0` 使用此前的单计划链路 |
| `V2_GATE3_EXAMPLE_UNIT` | `1` | 概念检查按示例的单位判定新概念的类型 |

## 代理主机设置

服务器只接受同源请求。
在 Cloudera AI 应用代理之后，浏览器使用应用的公共主机。
服务器必须知道该主机。

`cai/start_app.py` 用已列出的任何主机加上 `semantic-workspace.<CDSW_DOMAIN>` 构建 `V2_ALLOWED_HOSTS`。
它在启动时打印结果。
如果公共主机不同，请在项目设置中把 `V2_ALLOWED_HOSTS` 设置为正确的名称。
`SEMANTIC_WORKSPACE_SUBDOMAIN` 更改子域部分。

## 提供方流量

Mistral 会收到每个已处理文件的内容。
`prepare_demo` 发送两个数据集的已注册来源。
应用发送上传的文件、用于链接的段落和用于回答的问题。

## 访问

演示账户是模拟的。它们没有密码。
请让应用只对项目私有。
见[访问与掩码](access-and-masking.md)。

## 可选的 Iceberg 写入

设置了 `V2_ICEBERG_ROUTE=trino`、`V2_TRINO_URL` 和 `CDE_TOKEN` 后，已确认的写入也会通过 Trino 写入 Iceberg。
此时生成的 Spark 作业只供下载。
见[表行](output-c.md)。

Cloudera Data Engineering 的连接也可以在工作区中设置，位于 `connections.json`。
通过访问密钥登录，会用 `cdp` CLI 把密钥对换成工作负载令牌。
该交换尚未对实际服务运行过。

## 管理页面

管理员账户在左侧菜单中可以看到“管理”分组。三个页面均为只读。修改需通过上文的设置完成，并需重启。

| 页面 | 显示内容 |
| --- | --- |
| 追踪与监控 | 追踪是否开启及其去向、追踪界面的链接，以及最近 24 小时的运行记录（状态、耗时、模型调用次数和安全规则结果） |
| 安全规则 | 检查模型，以及针对提问和回答的预置规则卡片。每张卡片显示检查内容，以及是拦截还是仅标记 |
| 模型 | 每类调用（对话、OCR、转写、嵌入）的地址、模型名称和密钥状态，并带有测试按钮 |

页面从不显示密钥、请求头或完整地址。测试按钮只向提供方请求模型列表，不调用模型。
在提问页面，当安全规则拦截、标记或未能检查某个回答时，该回答会显示一个标签。

## 未经测试的内容

| 项目 | 状态 |
| --- | --- |
| 真实 Cloudera AI 工作区上的 AMP | 尚未运行 |
| 使用真实检查模型的安全规则卡片 | 尚未运行 |
| 与 Docker 容器并行的 Phoenix 采集器 | 尚未运行 |
| Mistral 以外的提供方地址 | 尚未运行 |
| 锁文件的 Linux 安装 | 未测试 |
| 来自 `CDSW_DOMAIN` 的公共主机 | 假设 |
| 通过访问密钥登录 | 未对实际服务运行 |
| 通过 Spark 作业写入 Iceberg | 在一个环境中提交两次；被目录拒绝 |
| 通过 Trino 写入 Iceberg | 在一个环境中实际运行 |
