# ChatBI-Agent

ChatBI 把自然语言问题转成业务解释、数据查询、带证据的核对结果或 Superset 图表。可以在网页提问，也可以通过命令行和 HTTP API 调用同一套工作流。

项目提供两种在线用法。**通用 BI** 面向已有的 Superset 数据集和数据库。**医保影像云** 演示如何让大模型利用 Semantica 读取的业务本体规划查询，经 Superset MCP 在 Apache Doris 上取数，再按业务规则核对证据。仓库中的医院、单据和检查记录均为合成教学数据。

[快速开始](#快速开始) · [运行架构](#运行架构) · [在线配置](#在线配置) · [部署与调用](#部署与调用) · [测试与排查](#测试与排查) · [四条路径逐步讲解](examples/data_agent_live/README.md)

## 功能与实跑结果

下表来自同一批医保影像云数据的四次独立请求。点击路径可查看该次请求的完整提示词、模型回复、SQL、工具参数和返回值。

| 路径 | 用户问题 | 实跑结果 | Superset MCP 业务工具 |
| --- | --- | --- | --- |
| [业务问答](examples/data_agent_live/run1/knowledge.json) | 核对冲退时，为什么不能拿原单的所有检查？ | 解释如何从冲退行追到被冲销的原费用行，再找到申请和检查 | 无需查库 |
| [数据查询](examples/data_agent_live/run1/query.json) | 各院各模态检查多少次？其中多少次有二审时间？ | 3 家医院、12 组，共 171 次检查，其中 30 次有二审时间 | `list_databases`、`execute_sql` |
| [复杂推理](examples/data_agent_live/run1/reasoning.json) | 江南瑞和医院最近一笔单行部分冲退是否配平？对应哪项检查？ | 从 4 笔中选出最近一笔，核实原费用行 80 元与冲退行 −80 元配平，定位到右髋 DR | `list_databases`、两次 `execute_sql` |
| [报表展示](examples/data_agent_live/run1/report.json) | 用柱状图展示各模态实际归档的影像对象数量 | 共 8,669 个对象，CT 最多，共 6,522 个。预览与回读结果一致 | 查库取数后调用 `get_chart_type_schema`、`create_virtual_dataset`、`generate_chart`、`get_chart_data` |

这一批记录包含 13 次模型调用、11 次 MCP 业务工具调用。工具发现单独计数。可对照 [Superset 查询历史](examples/data_agent_live/superset-history.json) 和 [独立 SQL 复核结果](examples/data_agent_live/verified.json)。新提问的计划、SQL 和调用次数可能不同。

## 快速开始

### 只看演示

下载或克隆仓库后，用浏览器直接打开 [examples/data_agent_live/index.html](examples/data_agent_live/index.html)。选择任一路径，展开每一步即可查看输入和输出。这个页面可以离线查看，GitHub 文件页只展示 HTML 源码。

### 安装并回放一笔冲退

下面以 Bash 和 Python 3.12 为例。首次安装需联网下载依赖，包括 [requirements.txt](requirements.txt) 中固定到指定提交的 Semantica。

```bash
git clone https://github.com/huangpan2507/ChatBI-Agent.git
cd ChatBI-Agent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

export DATA_AGENT_RELEASE="$PWD/examples/data_agent/release"
python -m chatbi_demo_agent --evidence-view current \
  'R12320411467389527W_2026061061000101 对应哪项检查？'
```

成功时输出以「教学回放」开头，并列出检查及单据引用。将 `current` 换成 `before_ingest` 可查看证据入库前的结论，换成 `correction` 可查看撤回证据后的变化。回放读取仓库附带的[教学发布包](examples/data_agent/release)，无需模型密钥、MCP 或运行中的数据库。此处的固定退费键与上表实时查询选中的退费键不同。

## 运行架构

网页和 HTTP 请求进入 [FastAPI](chatbi_demo_agent/server.py)，[CLI](chatbi_demo_agent/cli.py) 直接调用 [DemoAgentWorkflow.run](chatbi_demo_agent/workflow.py)。LangGraph 从 `_route_request` 开始，根据显式选项和服务端配置选择执行路径。

```mermaid
flowchart TD
    Web["网页或 HTTP API"] --> API["FastAPI /api/chat"]
    API --> Entry["LangGraph · route_request"]
    CLI["命令行"] --> Entry
    Entry -->|evidence_view| Snapshot["读取已校验的历史证据"]
    Entry -->|explore| Explore["SQLite 只读本体探索"]
    Entry -->|配置 DATA_AGENT_DATABASE| Live["医保影像云实时流程"]
    Entry -->|其余请求| Other["既有医保路由或通用 BI"]
    Release["发布包 · OWL 与字段映射"] --> Catalog["Semantica 提取概念和关系"]
    Catalog --> Live
    Live --> Plan["大模型选择路线和下一步操作"]
    Plan -->|定义或回答| Answer["返回回答、证据或图表"]
    Plan -->|查询或取证| Guard["校验逻辑 SQL 并展开物理投影"]
    Guard --> MCP["Superset MCP Server"]
    Plan -->|图表预览| MCP
    Other -->|按需| MCP
    Explore --> MCP
    MCP --> Superset["Superset 数据源与图表服务"]
    Superset --> DB[("Doris 或其他已登记的数据源")]
    MCP -->|实时路径的查询或预览结果| Plan
    MCP -->|单笔冲退明细| Proof["Python 核对证据与 Semantica 规则推理"]
    Proof -->|事实与引用| Plan
    Snapshot --> Answer
```

### 医保影像云如何处理一次请求

1. **读取业务定义。** [实时入口](data_agent/live.py) 校验发布文件和审核记录，调用 Semantica 的 `ExtractionSchema.from_owl` 提取 11 个业务类和 13 条关系，用[投影映射](examples/data_agent/release/projections.json) 绑定 Doris 字段。在线查询不读取回放案件的答案。
2. **规划和生成 SQL。** 模型先返回意图、计划和关系，再根据前一轮结果选择查询、冲退取证、制图、回答或澄清，最多执行 8 轮操作。[SQL 校验器](data_agent/live_guard.py) 检查只读语法、表列和行数，将模型使用的业务类展开为 Doris 查询。
3. **调用工具。** [MCP 适配器](chatbi_demo_agent/mcp_adapter.py) 支持直接调用工具，也支持网关模式。网关通过 `tools/list` 和 `search_tools` 发现工具，经 `call_tool` 转发。ChatBI 按[工具契约](chatbi_demo_agent/tool_contract.py) 组织参数，Superset 执行查询或生成预览。
4. **按需核对证据。** [取证代码](data_agent/live_truth.py) 校验原始字段，[业务规则](data_agent/grounding.py) 检查单据、量价和关联。Semantica 管理时间快照、推导依赖和引用。当前核验覆盖单行部分冲退，已配平也不足以断定医院是否漏传数据。

业务定义、物理映射、允许的操作和核对规则由人维护。模型选择查询路径、粒度、连接与过滤条件。SQL 能执行仍可能存在口径偏差，具体例子见[实跑讲解](examples/data_agent_live/README.md)。

### 通用 BI 如何出报表

- **已有数据集** `existing_dataset` 搜索并选择 Superset 数据集，按需查询实际过滤值，预览 SQL 和图表。缺少合适的数据集时可转入自定义 SQL。
- **自定义 SQL** `custom_sql` 选择数据库，查看表和字段，生成并试跑 SQL，按错误反馈修正。允许写入时，先把查询登记为虚拟数据集再制图。

显式指定的证据回放与只读探索互斥，优先于环境配置。设置 `DATA_AGENT_DATABASE` 后，普通请求都进入 Doris 实时流程。留空时，既有医保路由会先处理支持的问题，其余请求进入通用 BI。

## 在线配置

在仓库根目录复制模板并编辑 `.env`。已有配置时保留原文件。[配置加载器](chatbi_demo_agent/config.py) 优先使用进程环境变量。修改后重启服务。

```bash
test -f .env || cp .env.example .env
```

| 变量 | 填写说明 |
| --- | --- |
| `OPENAI_API_KEY`、`OPENAI_MODEL` | 填写模型服务密钥和可用模型名。兼容服务按需设置 `OPENAI_BASE_URL` 和 `OPENAI_USE_RESPONSES_API` |
| `SUPERSET_MCP_URL` | ChatBI 服务端可访问的 Streamable HTTP 端点，例如 `http://127.0.0.1:5008/mcp` |
| `SUPERSET_MCP_HEADERS_JSON` | MCP 需要认证时填写 JSON 请求头。无需额外请求头时使用 `{}` |
| `SUPERSET_PUBLIC_BASE_URL` | 用户浏览器可以打开的 Superset 地址，含实际部署前缀。这个地址用于报表链接 |
| `DEMO_READ_ONLY` | 初次接入建议设为 `true`，禁止创建虚拟数据集和发布图表、看板 |
| `DEMO_AUTO_PUBLISH` | 建议保留 `false`。通用 BI 在允许写入且模型识别到明确发布请求时，仍可发布 |
| `DEMO_PREVIEW_LIMIT` | 预览行数，模板值为 100。Doris 实时流程每轮最多返回 100 行 |

### 接入已有 Superset

单独部署 Superset 和 MCP Server，确保 MCP 身份可以访问目标数据源和所需工具。按上表填写模型和 MCP 配置，保留 `DATA_AGENT_DATABASE`、`IMAGING_DATABASE_ID` 为空即可试用通用 BI。将例子中的数据集和字段替换为自己的名称。

```bash
python -m chatbi_demo_agent --read-only --json '按销售数据集中的地区汇总销售额，按金额降序排列'
```

### 接入 Doris 医保影像云

先在 Superset 登记与发布包一致的 Doris 库 `imaging_cloud`，建议使用仅具备查询权限的数据库账户。确认 Web 和 MCP 容器都能连接 Doris，MCP 可调用 `list_databases` 和 `execute_sql`。在通用配置基础上添加以下两项。

```dotenv
DATA_AGENT_DATABASE=Doris_Imaging_Cloud
DATA_AGENT_RELEASE=examples/data_agent/release
```

`DATA_AGENT_DATABASE` 填写 **Superset 数据库连接的显示名**。ChatBI 按名称匹配唯一连接，运行时获取 ID。示例中的数据库 ID 和数据集 ID 无需照抄。

```bash
python -m chatbi_demo_agent --read-only --json '各医院不同检查模态分别做了多少次检查？'
```

**图表预览会写入 Superset 元数据库。** 如需完整复跑四条路径，将 `DEMO_READ_ONLY` 设为 `false`，允许创建虚拟数据集，并授予表中列出的报表工具权限。Doris 实时路径使用 `save_chart=false`，保留虚拟数据集，不保存图表或发布看板。

```bash
python -m examples.data_agent_live.run --out /tmp/chatbi-live
```

[运行脚本](examples/data_agent_live/run.py) 通过 FastAPI 测试客户端调用应用，实际请求模型和 MCP，按问题保存 JSON。只需复跑查询时可在命令末尾添加 `query`。

<details>
<summary>首次准备 Doris 或复现早期 SQLite 演示</summary>

仓库提供教学发布包和迁移工具，原始 `imaging.sqlite` 及课程源文件需另外准备。已有已迁移数据库时可跳过建库。

- [compose.doris.yml](compose.doris.yml) 只启动单节点 Doris，MySQL 协议端口为本机 9030。首次使用修正版 SQLite 源库，按[迁移与验收说明](examples/data_agent/README.md) 依次运行 `plan`、`apply` 和 `verify`。目标为 10 张物理表和 6 张视图。已有同名库时跳过 `apply`。重新构建本体还需课程的映射和 TTL 文件。
- [本机注册脚本](examples/data_agent_live/register.py) 依赖特定容器名、Docker 网络及首次创建的账户。其他部署可直接在 Superset 中登记连接，详见[接入说明](examples/data_agent_live/README.md)。
- 早期退费演示使用 [SQLite 副本脚本](examples/imaging_routes/snapshot.py)，清空 `DATA_AGENT_DATABASE`，配置 `IMAGING_DATABASE_ID`、`IMAGING_SCHEMA=main` 和可选的 `IMAGING_DATASET_ID`。参见[模型运行记录](examples/imaging_llm/transcript.md)。
- 显式 `--explore` 使用[独立只读副本](examples/imaging_explore/snapshot.py)，设置 `IMAGING_EXPLORE_DATABASE_ID` 和 `IMAGING_SCHEMA=main`，只开放 SQL 查询。参见[本体与数据字典对照](examples/imaging_compare/README.md)。

</details>

## 部署与调用

### 本地 Web 服务

激活虚拟环境并完成上述配置，在仓库根目录运行以下命令。

```bash
python -m uvicorn chatbi_demo_agent.server:app --host 127.0.0.1 --port 8000
```

打开 [ChatBI 网页](http://127.0.0.1:8000) 输入问题，或在另一个终端调用 API。网页的执行步骤可展开查看 SQL 和工具返回。

```bash
curl -fsS http://127.0.0.1:8000/api/health

curl -sS http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"request":"各医院不同检查模态分别做了多少次检查？","read_only":true}'
```

第二条命令以 Doris 实时模式为例。仅配置了教学包时，可把请求体换成下方内容。

```json
{
  "request": "R12320411467389527W_2026061061000101 对应哪项检查？",
  "evidence_view": "current"
}
```

先查看响应中的 `outcome` 和 `final_message`。需要复核过程时，查看 `route`、`steps`、`tool_traces`、`sql_preview` 和 `chart_preview`。HTTP 200 仍可能对应 `needs_clarification`、`no_data` 或 `error`。健康检查只反映应用状态及配置，端到端连通性需用一次实际查询验证。

### Docker Compose

[Dockerfile](Dockerfile) 和 [docker-compose.yml](docker-compose.yml) 打包 ChatBI 后端及网页。模型服务、Superset、MCP Server 和业务数据库单独运行。容器内的 `127.0.0.1` 指向容器自身。若 MCP 在宿主机运行，请使用容器可达的宿主机地址或同一 Docker 网络内的服务名。

以下命令使用已有 `.env`，只向本机开放 8000 端口，并将镜像未包含的教学发布包只读挂载到容器。容器内的 `DATA_AGENT_RELEASE` 使用 `/app/examples/data_agent/release`。如果刚在宿主机执行了快速开始里的 `export`，可直接用下方 `-e` 覆盖该路径。

```bash
docker compose run --rm --build -p 127.0.0.1:8000:8000 \
  -v "$PWD/examples/data_agent/release:/app/examples/data_agent/release:ro" \
  -e DATA_AGENT_RELEASE=/app/examples/data_agent/release \
  chatbi-agent
```

仅运行通用 BI 时也可用 `docker compose up --build -d`，通过 `docker compose logs -f chatbi-agent` 查看日志，用 `docker compose down` 停止。默认 Compose 将 8000 映射到所有主机接口。**Web 服务未内置用户鉴权**，共享部署前应限制网络访问、配置认证，并分别控制 MCP 和数据库权限。模型可能接收问题、业务定义和查询结果，运行记录也可能包含业务标识。请勿提交 `.env` 或未经脱敏的真实数据。

## 测试与排查

在仓库根目录的虚拟环境中运行回归测试。缺少外部教学库或课程映射时，部分迁移和本体测试会跳过。

```bash
python -m unittest \
  data_agent.live_test data_agent.live_guard_test data_agent.live_truth_test \
  data_agent.evidence_test data_agent.migration_test data_agent.grounding_test \
  data_agent.ontology_test test_imaging_guard test_imaging test_imaging_model \
  test_routes test_imaging_explore
```

若已准备相同批次的 Doris 数据，执行 `python -m examples.data_agent_live.verify examples/data_agent_live/run1` 可使用[独立物理表 SQL](examples/data_agent_live/checks.sql) 复核仓库中的查询、推理和图表记录。该脚本直接连接 Doris，从进程环境读取 `DORIS_HOST`、`DORIS_PORT`、`DORIS_USER`、`DORIS_PASSWORD` 和 `DORIS_DATABASE`。

| 现象 | 优先检查 |
| --- | --- |
| 问普通 BI 问题却进入医保流程 | 清空 `DATA_AGENT_DATABASE`，检查进程环境是否覆盖 `.env`，重启进程 |
| 发布包校验失败 | 确认目录中有 `release.json`，审核记录、投影与本体来自同一批次，容器路径已挂载 |
| 找不到数据源或调用工具失败 | 从 ChatBI 所在网络检查 MCP 地址、请求头、工具列表、数据库显示名及账号权限 |
| 查数成功但报表失败 | 查看 `DEMO_READ_ONLY`、虚拟数据集创建权限、图表工具及 `steps` 中的错误 |
| Explore 链接打不开 | 检查浏览器可达的 `SUPERSET_PUBLIC_BASE_URL`、登录状态和临时表单键是否过期。仓库记录中的临时键已脱敏 |

更多实现细节见 [Data Agent 架构决策](data_agent/ARCHITECTURE.md)、[业务本体与跨部门复核](examples/imaging_scope_owl/README.md) 和 [四条路径的逐步输入输出](examples/data_agent_live/README.md)。
