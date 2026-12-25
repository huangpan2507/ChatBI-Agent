# 002: chatbi-superset-mcp-demo-agent

## Data Agent · 医保影像云

[架构决策](data_agent/ARCHITECTURE.md) · [Doris 迁移与运行说明](examples/data_agent/README.md) · [实跑讲解](examples/data_agent/index.html)

原路由保持默认行为。配置 `DATA_AGENT_RELEASE` 后，通过 `--evidence-view` 或请求字段 `evidence_view` 回放通过校验的教学快照。迁移、归纳和发布在离线进程执行。

## 医保影像云 · 本体探索（只读）

[对照实跑](examples/imaging_compare/index.html) · [普通表结构与 Semantica 的提示词、SQL 和结果](examples/imaging_compare/transcript.md) · [复验步骤](examples/imaging_compare/README.md)

[实跑讲解](examples/imaging_explore/index.html) · [每轮提示词、模型输出、SQL 和结果](examples/imaging_explore/transcript.md) · [控制器](chatbi_demo_agent/imaging_explore.py) · [实体与字段绑定](chatbi_demo_agent/imaging_bindings.json)

在网页勾选「本体探索（只读）」、CLI 加 `--explore` 或向 `/api/chat` 传 `{"request":"你的问题","explore":true}`。开启后跳过下方退费任务的分类和计划校验。Semantica 从第二讲 OWL 读取关系，ChatBI 补充允许访问的表列、连接键和工具。模型每轮选择查询、回答或澄清。ChatBI 检查 SQL，将结果或校验错误交给下一轮。最多 8 轮，每轮最多返回 100 行，结果截断时停止。工具权限只开放 `execute_sql`，不会发布报表。未开启时沿用原流程。

1. 按下方安装项目依赖，配置可用的模型和 Superset MCP。用 `python examples/imaging_explore/snapshot.py /tmp/explore.sqlite --source /path/to/imaging.sqlite` 从合成教学库复制 5 张表的 27 个字段。目标须是新文件。
2. 在 Superset 中将副本登记成独立的只读 SQLite 数据库，服务进程须能读取该路径。演示使用 `sqlite:///file:/tmp/chatbi-native/explore.sqlite?mode=ro&uri=true`，禁用 DML、CTAS、CVAS。将实际数据库 ID 赋给 `IMAGING_EXPLORE_DATABASE_ID`，设 `IMAGING_SCHEMA=main`。原有 `IMAGING_DATABASE_ID` 继续指向退费演示库。
3. 在项目根目录用以下命令重跑。第三条只在单独的实验进程中隐藏一条关系，最后一条独立扫描原库复算。模型服务会接收问题、映射和查询结果。记录含完整提示词与数据，请只在获授权的合成教学环境使用。

```bash
python -m chatbi_demo_agent --explore --json '有二审时间的报告所对应的检查中，哪种模态的影像对象合计占用字节最多？在排名第一的模态内，哪家医院平均每次检查占用字节最多？请列出各模态及第一名模态下各医院的检查数、对象数、总字节和每次平均字节（保留两位小数），并列第一都保留。'
python -m chatbi_demo_agent --explore --json '各模态分别有多少次检查、多少个序列？每次检查平均有几个序列，保留两位小数。'
python -m examples.imaging_explore.omit_relation seriesOf '各模态分别有多少次检查、多少个序列？每次检查平均有几个序列，保留两位小数。'
python examples/imaging_explore/verify.py --source /path/to/imaging.sqlite
python -m unittest test_imaging_explore test_imaging_guard test_imaging test_imaging_model test_routes
```

校验覆盖 SQL 结构、允许的列及本体连接键。去重粒度、业务统计方式和最终文字仍可能出错。这个模式只支持当前映射和受限 SQLite 语法，对未映射的数据需要补充接入信息。

## 医保影像云 · 四条主流程

[大模型实跑讲解](examples/imaging_llm/index.html) · [逐轮提示词和输出](examples/imaging_llm/transcript.md) · [上一版固定规则演示](examples/imaging_routes/index.html)

网页和 CLI 共用 `DemoAgentWorkflow.run`。同时配置 `OPENAI_API_KEY` 和 `IMAGING_DATABASE_ID` 后，LangGraph 的 `route_request` 优先调用大模型。Semantica 从第二讲的 `imaging.ttl` 读取业务关系。模型看到问题、指标定义和允许的关系，返回结构化意图。通用 BI 问题仍走已有数据集或自定义 SQL 流程。未同时配置这两项时，已覆盖的医保问法保留固定规则路径。模型调用失败会报告错误，不会切换到旧分类器或 SQL 模板。

1. [imaging_model.py](chatbi_demo_agent/imaging_model.py) 定义意图、计划和 SQL 的提示词及输出契约。模型决定所需指标、医院范围、操作目标、关联和查询写法。应用规定可用操作、依赖关系、可见字段和可用图形，本体核验操作所引用的业务关系。口径问答和打开已有看板无需生成 SQL。
2. [imaging_guard.py](chatbi_demo_agent/imaging_guard.py) 用 SQLGlot 检查只读语法树、表列、结果别名和参数。模型生成带命名参数的 SQLite 语句。应用绑定医院名和上一轮缺口键。校验未通过会把错误交给模型修正。只读权限仍须由数据库和 Superset 强制执行。
3. [imaging_routes.py](chatbi_demo_agent/imaging_routes.py) 调用真实 MCP，核对分子、分母和百分比，按需查询源端明细。原始明细不需要送回模型。Python 核对原费用引用、项目、量价和金额，Semantica 推出检查位置和待核查结论。报表用 `query_dataset` 比较已登记数据集和模型查询的逐院结果，一致才申请预览链接。

| 任务 | 问题示例 | Superset MCP 业务工具 |
|---|---|---|
| 业务问答 | 本次冲退关联率怎么算？ | 无，直接读本体和口径 |
| 数据查询 | 各医院的原缴费关联率和本次冲退关联率分别是多少？ | `execute_sql` |
| 复杂推理 | 为什么常州明澜医院的本次冲退关联率只有 85.71%？是不是医院漏传？ | 先查汇总，有缺口再查缺口单，每笔再查一次来源证据，本例共三次 `execute_sql` |
| 报表展示 | 按医院展示原缴费关联率和本次冲退关联率对比图 | `execute_sql` → `get_dataset_info` → `query_dataset` → `get_chart_type_schema` → `generate_explore_link` |
| 报表展示 · 已有看板 | 打开医保影像云关联率看板 | `list_dashboards` → `get_dashboard_info` |

本次实测的 Superset 网关通过 `tools/list` 暴露入口。适配器执行两次 `search_tools`，按返回的 `inputSchema` 将业务参数直接放入 `call_tool.arguments` 或嵌入 `arguments.request`。详情见 `steps`，`tool_traces` 单独统计业务工具。知识问答不初始化 MCP。演示记录包含合成流水和 SQL，使用其他数据库时请控制这些输出的访问权限。

### 复现

在仓库根目录安装 `requirements.txt`。本次使用 Python 3.12 和课程指定的 Semantica 提交。前端“执行步骤”与 CLI 的 `--json` 返回实际应用提示词、JSON Schema、模型回复、服务上报的用量与校验结果。记录中可能包含输入原文和业务键，仅用于获授权的环境。本次保存的都是合成数据。

```bash
python -m chatbi_demo_agent '本次冲退关联率怎么算？' --json
python -m unittest test_imaging test_routes test_imaging_model test_imaging_guard
python -m examples.imaging_llm.verify /path/to/complete-imaging.sqlite
```

1. 用 `python examples/imaging_routes/snapshot.py /tmp/imaging-gap.sqlite --source /path/to/imaging.sqlite` 从合成教学库创建隔离副本。目标须为新文件。脚本只复制六张表的必要列，在副本的接收表中去掉明澜的一行。用另一个目标文件加 `--complete` 可生成未去行的对照批次。
2. 在隔离的 Superset 实例中把副本登记成只读数据源，保证 MCP 账号可以在该库执行查询。复制 `.env.example` 为 `.env`，填写 `SUPERSET_MCP_URL`、所需鉴权、`IMAGING_DATABASE_ID` 和 `IMAGING_SCHEMA`。SQLite 的 schema 为 `main`。ID 由实际 Superset 实例分配。
3. 填写 `OPENAI_API_KEY`、`OPENAI_MODEL`，按实际服务设置 `OPENAI_BASE_URL` 和 `OPENAI_USE_RESPONSES_API`。本次用已配置的兼容服务，返回模型名为 `gpt-5.6-sol`，关闭响应存储。用 `--require-model` 可在无密钥时直接停止。
4. 如需 Explore 链接，用下方第一条命令输出的 SQL 在同库登记参考数据集，填写 `IMAGING_DATASET_ID`。每家医院一行，院名唯一。单院筛选、未绑定数据集或 `DEMO_READ_ONLY=true` 时仅展示本地预览。医保分支不自动保存图表和看板。
5. 启动网页或运行演示。已有看板检索可选，传入 `--dashboard 医保影像云关联率` 前需有可访问的同名看板。预览和看板 URL 仅在相应 Superset 实例和权限下可用。

```bash
python -c 'from chatbi_demo_agent.imaging import ImagingOntology; print(ImagingOntology().rate_sql())'
python -m examples.imaging_routes.demo --require-model
python -m examples.imaging_routes.demo --require-model --dashboard 医保影像云关联率
python -m uvicorn chatbi_demo_agent.server:app --host 127.0.0.1 --port 8000
```

当前覆盖整批退费笔数、两种结算关联率及单院冲退缺口核查。第二讲的 `imaging.ttl` 约束关系，`imaging.py` 提供字段映射、统计口径、对账条件和 R1、R2。Semantica 在每笔缺口内维护证明。跨请求会重新取证，不持久化推理历史。多次 SQL 应使用同一稳定批次，汇总与缺口不一致时停止推断。缺少源端证据时保留“无法确认”的结论。

## 原有通用 BI 流程

## Question
Given a Superset MCP service exposed over HTTP, when we build a report-focused demo agent, then it should drive a single fixed workflow (instead of a free-running tool loop) whose write side — persisting charts/dashboards — is gated by a single `DEMO_READ_ONLY` switch.

## Brief
This spike turns the earlier architecture recommendation into a concrete skeleton. It intentionally favors a controlled workflow over a pure autonomous agent so we can validate a report-oriented Superset MCP demo before committing to a larger production build.

> **2026-07-15 更新**:在原骨架基础上补齐了三处能力(虚拟数据集 / 多指标 / SQL 纠错回路),并**真连 PRD(`Doris医保PRD`)端到端跑通**——从自然语言直达 chart + dashboard 落库。Verdict 由 `PARTIAL` 升级为 `VERIFIED`。中文复盘见仓库根目录 `chatbi-spike-002-改造复盘.md`。

## Approach
- Use `LangGraph` to encode a fixed workflow. 现有两条主路径:
  - **existing_dataset**(原路径):`parse_request -> discover_datasets -> choose_dataset -> resolve_filters -> preview_sql -> preview_chart -> publish_assets? -> finalize`
  - **custom_sql**(新增,面向未注册裸表):`parse_request -> build_virtual_dataset -> preview_chart -> publish_assets? -> finalize`
- Use `langchain-openai` only for structured decisions.
- Use `langchain-mcp-adapters` only as the transport layer to the remote Superset MCP server.
- Keep all MCP tool-shape assumptions in one file so the integration can be adjusted quickly if the real server differs from the current MVP draft.
- Single workflow with all tools available; `DEMO_READ_ONLY` controls only whether the write side runs:
  - `DEMO_READ_ONLY=false`(默认):完整出图/看板,调 `generate_chart` / `generate_dashboard` 落库。
  - `DEMO_READ_ONLY=true`:只读探查,止步于数据集 + SQL 预览 + 建议型图表方案,不调任何写入工具、不落库。

## 三处改造(2026-07-15)

| # | 改造点 | 解决的问题 | 主要落点 |
|---|---|---|---|
| ① | **custom_sql 模式 + `create_virtual_dataset`** | Agent 只能用已注册数据集;PRD 里的目标表未注册 | `workflow._build_virtual_dataset`、`tool_contract`、`models` |
| ② | **多指标 `ChartPlan.metrics`** | 原模型 `metric` 单数,无法"检查单量+报告单量"双指标同图 | `models.ChartPlan` / `ChartMetric`、`tool_contract._build_xy_chart_config` |
| ③ | **SQL 纠错回路 `_author_sql_with_fixloop`** | 一次性生成 SQL 遇脏数据必翻车 | `workflow._author_sql_with_fixloop` |

custom_sql 分支内含完整探查链:
`list_databases -> 选库 -> SHOW TABLES -> 选表 -> DESCRIBE -> 授权 SQL(带纠错回路) -> create_virtual_dataset`。

## Assumptions
This skeleton assumes a single set of MCP tools, with `DEMO_READ_ONLY` gating only the write side.

### 只读开关(`DEMO_READ_ONLY`)

`DEMO_READ_ONLY=true` 时工作流止步于只读能力,只需:

1. `list_datasets`
2. `get_dataset` or `get_dataset_info`
3. `execute_sql_preview` or `execute_sql`

这足以完成数据集选择 + SQL 预览 + 建议型图表方案(不落库)。

### 完整工具假设(`DEMO_READ_ONLY=false`,默认)

The Superset MCP service is assumed to expose reporting-oriented tools close to the observed local instance:

1. `list_datasets`
2. `get_dataset_info`
3. `execute_sql`
4. `get_chart_type_schema`
5. `generate_explore_link` or `generate_chart`
6. `generate_chart`
7. `generate_dashboard` or `add_chart_to_existing_dashboard`
8. `list_databases`(custom_sql 模式:发现目标库)
9. `create_virtual_dataset`(custom_sql 模式:把自定义 SQL 存成虚拟数据集)

It also assumes:
- the remote endpoint is reachable as streamable HTTP MCP, for example `http://host:5008/mcp`
- the LangChain MCP adapter still supports `MultiServerMCPClient`
- each tool accepts JSON inputs close to the MVP draft or the local observed report-tool semantics

If the real MCP contract differs, update `chatbi_demo_agent/tool_contract.py` first.

## Files
- `chatbi_demo_agent/config.py`: environment-driven configuration(新增 `DEMO_READ_ONLY` / `DEMO_SQL_FIX_MAX_ATTEMPTS` / `DEMO_RESOLVE_FILTERS` / `DEMO_DISTINCT_SAMPLE_LIMIT`)
- `chatbi_demo_agent/models.py`: structured request, plan, and result models(新增 `ChartMetric`/`VirtualDatasetPlan`/`DatabaseSummary`/`FilterResolution` 等,`ChartPlan` 支持多指标;`UserIntent.mode`/`is_report_request`、`DemoAgentResult.outcome`)
- `chatbi_demo_agent/tool_contract.py`: centralized MCP tool names and payload builders(单一 `report` profile,`DEMO_READ_ONLY` 只切换 `report_focus`;新增 `list_databases`/`create_virtual_dataset`/`SHOW TABLES`/`DESCRIBE` 等 builder)
- `chatbi_demo_agent/mcp_adapter.py`: remote Superset MCP adapter
- `chatbi_demo_agent/workflow.py`: fixed LangGraph workflow(按 mode 分流 + custom_sql 分支 + SQL 纠错回路;非报表请求早退、空结果 no_data、单值直答、选不到合适数据集时降级现建虚拟数据集;复用路径新增 `resolve_filters` 过滤值归一/展开/回问;custom_sql 路径在 fix-loop 空分支补反应式采样自愈假阴性)
- `chatbi_demo_agent/cli.py`: simple CLI entrypoint(`--json` / `--read-only`)
- `chatbi_demo_agent/server.py`: FastAPI web shell(薄传输层,复用 `workflow.run`,把 Superset 内网链接改写成 `SUPERSET_PUBLIC_BASE_URL`)
- `chatbi_demo_agent/static/index.html`: 单页聊天界面(前后端不分离,同进程静态托管)
- `Dockerfile` / `docker-compose.yml`: 单容器打包 agent + UI(Superset MCP 单独跑)

## Run
Install dependencies in an isolated environment, then run:

```bash
cd ChatBI-Agent
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m chatbi_demo_agent "请帮我生成一个华东区域月销售额趋势图的预览"
```

Required for the general LLM workflow:
- `OPENAI_API_KEY`
- `OPENAI_MODEL`
- `SUPERSET_MCP_URL`

Optional:
- `OPENAI_BASE_URL`
- `SUPERSET_MCP_HEADERS_JSON`
- `DEMO_READ_ONLY`(true=只读探查,不落库;false=完整出图/看板,默认 false)
- `DEMO_AUTO_PUBLISH`
- `DEMO_SQL_FIX_MAX_ATTEMPTS`(SQL 纠错回路最大重试次数,代码默认 3;`.env.example` 里给到 4)
- `SUPERSET_PUBLIC_BASE_URL`(Web UI 用:把 Superset 返回的容器内网链接 `http://0.0.0.0:8080` 替换成浏览器可达地址,如 `https://superset.example.com`)

## Web UI

CLI 之外还提供一个 FastAPI + 单页聊天界面(前后端不分离,单进程同时服务 API 与静态页)。
工作流逻辑零改动,web 层(`server.py` + `static/index.html`)只是把请求转成 HTTP、把
`DemoAgentResult` 转成 JSON,并把 Superset 内网链接改写成 `SUPERSET_PUBLIC_BASE_URL`。

本地起服务:

```bash
pip install -r requirements.txt   # 已加入 fastapi + uvicorn
cp .env.example .env              # 填 OPENAI_API_KEY / SUPERSET_MCP_URL / SUPERSET_PUBLIC_BASE_URL
uvicorn chatbi_demo_agent.server:app --host 0.0.0.0 --port 8000
# 浏览器打开 http://localhost:8000
```

Docker 部署(Superset MCP 单独跑,这里只打包 agent + UI,单容器):

```bash
cp .env.example .env
docker compose up --build
# 浏览器打开 http://localhost:8000
```

接口:
- `GET /api/health` — 健康检查,回显 `SUPERSET_PUBLIC_BASE_URL`
- `POST /api/chat` — body `{"request": "...", "read_only": false}`,返回完整 `DemoAgentResult`(链接已改写)

> 注意:custom_sql 全链路耗时数十秒,当前为同步请求,前端显示近似进度条。真实的
> 逐节点进度(LangGraph `astream_events` + SSE)是后续增强项,不影响现在的闭环。

只读 vs 落库示例(单一工作流,`DEMO_READ_ONLY` 控制是否写入 Superset):

```bash
# 默认:完整出图,落库 chart/dashboard
python -m chatbi_demo_agent "帮我做一个销售趋势 dashboard 并返回报表链接"
# 只读探查:数据集发现 + SQL 预览 + 图表方案建议,不写入任何 Superset 对象
DEMO_READ_ONLY=true python -m chatbi_demo_agent "帮我做一个销售趋势报表预览"
# 也可用 CLI flag 单次覆盖:
python -m chatbi_demo_agent "帮我做一个销售趋势报表预览" --read-only
```

custom_sql 端到端示例(真连 PRD,需 `DEMO_AUTO_PUBLISH=true` 才会落库 chart/dashboard):

```bash
SUPERSET_MCP_URL=https://superset.example.com/mcp \
DEMO_AUTO_PUBLISH=true \
python -m chatbi_demo_agent \
  "连上PRD数据库，统计近七天不同检查模态下的检查单数量和报告单数量，用折线图进行展示" \
  --json
```

> 注意:返回 URL 里的 `0.0.0.0:8080` 是 Superset 容器内网地址,浏览器打开需替换为对外可达的域名/IP,再拼上 `slice_id` / `dashboard/<id>`。

## Evidence
- The code is structured so the domain workflow does not depend on MCP transport details.
- The MCP contract is isolated behind one adapter boundary.
- A single report-capable tool profile is used; `DEMO_READ_ONLY` gates only whether the write side (chart/dashboard publishing) runs.
- The spike compiles locally with `python3 -m py_compile`.
- **端到端已验证**(2026-07-15,真连 `Doris医保PRD`):完整工具序列
  `list_databases → SHOW TABLES → DESCRIBE×2 → execute_sql → create_virtual_dataset → get_chart_type_schema → generate_chart → generate_dashboard`,
  产出 `Chart ID=15`、`Dashboard ID=1`,双指标(检查单量/报告单量)按 `chk_modality` 分组的折线图。

## Verdict: VERIFIED

### What worked
- The workflow-first architecture is now concrete and inspectable.
- The code isolates likely change points: MCP tool payloads, LLM prompts, and publish policy.
- custom_sql 分支让 Agent 能处理**未注册的裸表**,并通过 fix-loop 在脏数据上纠错自愈。
- 真连 PRD 端到端跑通,自然语言直达 chart + dashboard 落库。

### 验证中发现并修复的 5 个真实 bug
1. **`SHOW TABLES`/`DESCRIBE` 被强加 `LIMIT`** → Doris 语法报错。元数据语句不再传 limit。
2. **中文列别名撞 Superset `ColumnRef` 的 ASCII 正则** → `validation_system_error`。prompt 强制 ASCII snake_case 别名。
3. **`group_by` 分组维度丢失** + **chart_id/dashboard_id 嵌套字段取错**(实际在 `chart.id`,原代码取顶层 `id`)。两个确定性 bug 均已修。
4. **`time_range` 被塞入中文短语** → custom_sql 模式清空(时间窗已由 SQL 负责)。
5. **时间轴日期格式"一会对一会错"** → 图表 config 层无格式旋钮(实测 `x_axis_time_format` 等字段均不透传),唯一变量是 SQL 列类型:真 `DATE` 列被 Superset 当 temporal 套 `smart_date`(`Fri 10`/`Jul 12` 错乱),字符串列则原样渲染 `2026-07-09`(正确)。双层根治:prompt 强制日期列用 `DATE_FORMAT(...,'%Y-%m-%d')` 输出 ISO 字符串 + 确定性守卫 `_date_column_is_formatted` 静态扫描 SQL、未格式化即回喂 fix-loop 重写(格式错乱不报错,故必须有守卫拦截,否则会复发)。

详见仓库根目录 `chatbi-spike-002-改造复盘.md`。

### What didn't / 已知限制
- `generate_chart` 偶发服务端 `validation_system_error`(同 payload 换时刻即成),已加轻量重试兜底。
- LLM(经 codeproxy)偶发空响应,`_invoke_json_model` 已有 3 次重试;极端情况下仍可能整轮失败。
- 数据集重名会失败,已用时间戳后缀规避,但非全局唯一保证。

### Recommendation for the real build
- existing_dataset 路径先验证:`list_datasets -> get_dataset/get_dataset_info -> execute_sql`。
- custom_sql / 本地报表路径验证:`list_databases -> SHOW TABLES/DESCRIBE -> execute_sql(fix-loop) -> create_virtual_dataset -> generate_chart -> generate_dashboard`。
- Keep this workflow-first structure unless real user scenarios prove that free-form agent autonomy is necessary.
