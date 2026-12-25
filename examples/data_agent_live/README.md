# 同一个 ChatBI 入口，四次真实提问

[打开可展开的执行轨迹](index.html) · [提问脚本](run.py) · [发布包](../data_agent/release/release.json) · [应用记录](run1)

这次用的是已迁移的合成教学数据。三个涉及取数的请求都经本机 Superset MCP 进入 Doris 的 `imaging_cloud`。业务定义问答只需要模型和发布目录。网页中的每一步可以展开，按顺序看到提示词、模型 JSON、两版 SQL、工具参数、返回行或推理依据。网页由留存的四份 JSON 离线生成，重新调用服务请运行文末命令。

## 如何确认调用发生在哪里

1. [run.py](run.py) 用 FastAPI TestClient 在进程内调用 [POST /api/chat](../../chatbi_demo_agent/server.py)。每次只传 `{"request":"自然语言问题"}`。字典键仅用于选择题目、保存文件和在返回后核验路线。没有给模型传路线名、案件号、预写 SQL 或参考答案。请求期间模型网络和 MCP 网络均为真实调用。
2. [DemoAgentWorkflow._route_request](../../chatbi_demo_agent/workflow.py) 在有 `DATA_AGENT_DATABASE` 时进入 [data_agent/live.py](../../data_agent/live.py)。实际运行没有传 `explore` 或 `evidence_view`。旧教学快照中的案件以 `0101` 结尾，这次模型从查询中选到的是另一家医院、另一笔以 `0401` 结尾的冲退。
3. [catalog](../../data_agent/live.py) 读取 [发布清单](../data_agent/release/release.json)，核对审核报告、迁移报告、TTL 和投影的摘要。校验的是发布时的 10 张表、6 张视图、21 组外键记录。在线请求没有重新做全库迁移对账，也没有从 `evidence.json` 取答案。Semantica 的 `ExtractionSchema.from_owl` 从 [demo-v1.0.ttl](../data_agent/release/demo-v1.0.ttl) 提取 11 类、13 条有方向的对象关系。RDFLib 读取名称、注释，ChatBI 用 [projections.json](../data_agent/release/projections.json) 绑定逻辑字段与物理表。
4. [Session.execute](../../data_agent/live.py) 将问题、可查字段、关系和输出约束发给模型，先收 `Plan`，再逐轮收一个 `Action`。每轮把此前操作与实际结果加入下一轮提示词，最多八轮。[模型调用代码](../../chatbi_demo_agent/workflow.py) 的 `_invoke_json_model` 添加 Pydantic JSON Schema，调用 `self._llm.ainvoke(message)`，记录模型名、回复和用量。运行记录中的 `output.steps[].input.prompt` 是发送给模型的完整应用提示词，`output.response` 是该步模型返回的文本。模型计划是可检查的操作说明。
5. [compile_sql](../../data_agent/live_guard.py) 用 SQLGlot 解析模型生成的逻辑查询，约束只读语法、表列、部分标识字段和返回行数，按需添加发布投影 CTE。比如 `Study.key` 来自 `dwd_dp_study_info.link_id`，而 `Study.modality` 来自 `chk_modality`。模型选择 JOIN、过滤、去重和分组。投影代码负责物理列映射。语法通过仍需检查业务口径。
6. [SupersetMcpAdapter](../../chatbi_demo_agent/mcp_adapter.py) 经 Streamable HTTP 访问本机 MCP。每个取数请求首先 `tools/list`，直接可见 `health_check`、`get_instance_info`、`search_tools` 和 `call_tool`。应用用 `search_tools` 发现具体工具，再用 `call_tool` 转发。下面是本次执行 SQL 时的调用结构。

```json
{"name":"execute_sql","arguments":{"request":{"database_id":2,"schema":"imaging_cloud","sql":"…","timeout":90,"force_refresh":true}}}
```

这里缩略了 SQL。完整参数在对应执行步骤中。`get_chart_type_schema` 使用扁平参数。轨迹保留工具发现返回的名称列表、业务工具的应用参数和规范化响应，Web 层会重写链接地址。它没有保存 HTTP 头或原始协议包。

## 提示词如何随返回结果变化

下表摘录 [Session.execute](../../data_agent/live.py) 的原始提示词。完整提示词包含目录、问题、已选计划、此前动作及返回、JSON Schema。轨迹页中展开每个 LLM 步骤即可查看。步骤号在四条路径中分别计数。

| 路径与步骤 | 发送给模型的提示词片段 | 当轮的输入与输出 |
|---|---|---|
| 四条路径第 2 步 | 自主选择一条路线并给出简短、可检查的执行计划。 | 问题和同一个本体目录进入模型。输出 route、goal、steps、relations |
| 四条路径第 3 步起 | 现在每轮仅选一个操作，根据前几轮结果更新路径。 | 输入多了模型上一轮的计划，首轮操作历史为空。问答直接选 answer，其余三条先选 query |
| 查询第 3、10 步 | 查询结果是下轮输入，按需继续或结束。 | 第 3 步返回 SQL，第 10 步读到 12 行再回答 |
| 推理第 3、10、14 步 | 单行部分冲退须用此工具取证才可确认 | 第 3 步有证据字段契约，尚无退费键。第 10 步首次收到退费键。第 14 步首次收到右髋检查名称和引用 |
| 报表第 3、14、19 步 | chart 操作选择一个已执行的 result_id | 第 3 步有图表约束。第 14 步首次读到 6,522 等实际数值，返回图表配置。第 19 步看到数据集编号和预览成功标记 |

可以对照下面几行实际代码理解动态规划的边界。循环条件和操作集合由应用限定，操作内容由模型逐轮返回。

```python
for i in range(1, 9):
    a = await self.invoke(Action, guide+"\n迄今操作与实际结果 "+dump(self.history), steps=self.steps, label=f"第{i}轮选择与执行计划")
    # 中间的校验、查询、出图或结束分支见 Session.execute
    self.history.append(dict(action=a.model_dump(exclude_none=True), result=output))
```

例如取证时，ChatBI 把完整 49 列记录留在应用内，下一轮只传案件键、时间、事实、规则和带引用的上下文。报表最后一轮也没有把整套 Vega-Lite 规格塞进提示词。

## 业务问答 · [3 步](run1/knowledge.json)

用户问核对一次冲退时为何不能把原缴费的所有检查都算进去。第 1 步发布目录中有 `original`、`reversal`、`billedOn` 和 `reversesLine`。第 2 步模型选择 `knowledge`，第 3 步选择 `answer`。没有 SQL 或 MCP 请求。

```text
Refund ─reversal→ 本次冲退 Settlement ←billedOn─ 冲退 FeeLine
       冲退 FeeLine ─reversesLine→ 原 FeeLine ─forApplication→ Application ─requestsStudy→ Study
```

一张原单可含多项检查，部分冲退只涉及特定行。模型指出院内单号需要机构语境，检查按 `Study.key` 去重。再看投影可以补充得更精确，结算键实际包含机构、收费系统、院内结算号三部分，不能只按单号关联。

## 数据查询 · [10 步](run1/query.json)

问题要求各院各模态的检查次数和有二审时间报告的检查次数。第 2 步模型选择 `query`。第 3 步它自行选择从检查经申请、挂号、患者到医院的路径，同时把报告先按检查聚合。第 4 步可以对照生成的两个 CTE 和展开后的 Doris SQL。下面截取模型写的报告标记。

```sql
SELECT `r`.`reportsStudy_key` AS `study_key`,
       MAX(CASE WHEN `r`.`secondReviewTime` IS NOT NULL THEN 1 ELSE 0 END) AS `has_second_review`
FROM `Report` AS `r` GROUP BY `r`.`reportsStudy_key`
```

第 5–9 步依次列出工具、搜索两次、`list_databases` 精确匹配 `Doris_Imaging_Cloud`、`execute_sql` 返回 12 行。第 10 步模型收到结果并回答。每格为检查次数 / 其中有二审时间的检查次数。

| 医院 | CT | DR | MR | US | 合计 |
|---|---:|---:|---:|---:|---:|
| 常州市江南瑞和医院 | 19 / 4 | 18 / 3 | 10 / 2 | 10 / 1 | 57 / 10 |
| 常州市澄湖医院 | 19 / 4 | 19 / 4 | 10 / 1 | 9 / 1 | 57 / 10 |
| 常州明澜医院 | 19 / 4 | 19 / 4 | 10 / 1 | 9 / 1 | 57 / 10 |

这里按存在二审时间统计，不据此判断审核结论。

## 复杂推理 · [14 步](run1/reasoning.json)

用户给出常州市江南瑞和医院和“单行部分冲退，取最近一笔”的选择条件。第 2 步模型识别 `reasoning`。第 3–9 步自行生成并执行带窗口函数的 SQL，返回一行，其中 `COUNT(*) OVER ()` 得到 4 笔，`ROW_NUMBER()` 按记账时间降序、退费键升序选中 `R12320412467489135P_2026071061000401`。记账时间为 2026-07-10 11:50:20。

第 10 步的提示词末尾可以找到上轮返回的真实键。模型选择 `verify_refund`，在第二条 SQL 的 WHERE 中填入该键，用 `n.reversesLine_key = p.key` 以及 `p.billedOn_key = o.key` 找到原费用行。第 11–12 步校验并执行，取回 1 行 49 列。两个查询共用同一个请求里选中的数据库 ID。

第 13 步可以展开 [live_truth.reason](../../data_agent/live_truth.py) 的输入来源和完整推导。7 种角色、49 个证据字段及别名由程序要求。[grounding._evidence](../../data_agent/grounding.py) 检查单据、时序、同一系统、同一就诊、正负方向、量价及申请关联，把通过检查的三组证据转成事实。这里列出的时间为北京时间。

| 证据 | 实际内容 | 输入事实 |
|---|---|---|
| c1 表头 | 原单 2026071061000400 为 270 元，冲退单 2026071061000401 为 −80 元 | `partial(R)` |
| c2 明细 | 3204320260710150004012 冲销 3204320260710150004002，−2 × 40 元 = −80 元，原行 80 元 | `offset(R)` |
| c3 检查 | 申请 jz26071000402，检查 226b9e87be4c625cb937f25c96b867fa，DR右髋关节正侧位 | `study(R)` |

```text
F1   partial(R) + offset(R)  → balanced(R)
I1   balanced(R) + study(R)  → traced(R)
```

Semantica 的 `Rule`、`TemporalTruthMaintenanceAdapter.sync/snapshot` 在业务有效时间 13:13:20、已知时间 13:24:13 推导出两项结论。用户没有给历史截点，程序选择证据中的最晚有效时间和最晚入库时间。两者均晚于冲退记账时间。`TruthSnapshotProvider`、`ContextArtifactIndex`、`ContextRetriever` 和 `GroundedContextAssembler` 依据有效支持组织 b1、b2 和 c1–c3。第 14 步模型读取事实、规则与可引用上下文，回答原行和冲退行配平，定位到右髋 DR。判断漏传还需要应传清单、传输截止时间和接收证据。

**口径风险**　首条 SQL 用实际与申报各一行、两单合计非零筛选。它在异常数据上可能把超额冲退也算进去。独立核对使用 `0 < -冲退额 < 原单额`，本批结果仍是 4 笔。F1、I1 只对选中的最近一笔取证。这个例子不能证明其它三笔也都配平。

## 报表展示 · [19 步](run1/report.json)

第 2 步，模型收到“按实际归档的影像对象计数，预览模态柱状图”的问题，选择 `report` 和 `storedIn`、`seriesOf`。第 3 步模型自己写出以下 SQL。这样统计的是对象键，避免拿检查表的汇总张数代替归档对象。

```sql
SELECT `st`.`modality` AS `modality`, COUNT(DISTINCT `si`.`key`) AS `archived_object_count`
FROM `StoredImage` AS `si`
INNER JOIN `Series` AS `se` ON `si`.`storedIn_key` = `se`.`key`
INNER JOIN `Study` AS `st` ON `se`.`seriesOf_key` = `st`.`key`
GROUP BY `st`.`modality`
ORDER BY `archived_object_count` DESC
LIMIT 100
```

| 步骤 | 调用和输入 | 实际返回 |
|---|---|---|
| 4 | 编译三类投影 | 物理表为 dwd_dp_oss_image_info、dwd_dp_series_info、dwd_dp_study_info |
| 5–12 | `tools/list`、六次 `search_tools`、`list_databases` | 选中数据库 ID 2 |
| 13 | `execute_sql` | CT 6,522，MR 1,831，US 218，DR 98 |
| 14 | 模型读到四行，选择 `chart` | result_id=1，bar，横轴 modality，度量 archived_object_count |
| 15 | `get_chart_type_schema`，类型 xy | 查询 Superset 的图表参数定义 |
| 16 | `create_virtual_dataset`，以已执行的 SQL 创建 | 数据集 22，影像云_cdf70e4d1d |
| 17 | `generate_chart`，kind=bar，save_chart=false | 返回表格、Vega-Lite 规格、临时 Explore 链接及表单键 |
| 18 | `get_chart_data`，传上一步的 form_data_key | 回读四行，和第 13 步一致 |
| 19 | 模型得到之前的查询结果和预览成功信息 | CT 最多。四行另行加总为 8,669 个对象 |

应用校验每种模态只有一行后，把聚合设为 MAX，避免再次对这些行计数。新建的虚拟数据集保留在本机 Superset 中。未创建持久图表或看板。MCP 返回的临时地址使用容器配置的 localhost:8888，原有 Web 容器的 8088 端口超时。保留了原服务，另用同镜像、同元数据库启动仅限本机的预览入口 18088。当前 Web 代码按配置改写链接。已验证健康接口和登录跳转，未代用户登录。公开记录在所有响应、回读参数与链接中统一用 `REDACTED_FORM_DATA_KEY` 替换临时表单键，重新实跑会得到新的预览地址。建议打开[离线轨迹页](index.html)查看按第 17 步 Vega-Lite 规格中的实际数据绘制的柱状图。

## 复核与职责边界

[独立验收脚本](verify.py)直接在本机 Doris 执行[三条物理表 SQL](checks.sql)，在线主流程不读取这些语句。[复核输出](verified.json)逐组匹配 12 组计数，核实 4 笔中的最新单据、金额、明细和检查，同时匹配报表 SQL、Vega-Lite 和图表回读结果。复核脚本使用本次留存的列别名。重新提问后若模型更换列别名，需按新返回调整复核字段。[Superset 元数据库保存的 SQL](superset-history.json) 来自 query 表。记录 7、8、9、10 均在数据库 2 和 schema imaging_cloud 上成功，分别返回 12、1、1、4 行。忽略空白和兼容方言的 CAST AS INT 转 CAST AS SIGNED 后，四条语句与应用发送的 SQL 一致。

- 人定义本体关系、物理投影、权限、证据字段、F1/I1 和可用操作。发布包是教学版本。
- 模型判意图、给计划、选关系与粒度、生成逻辑 SQL、根据返回键选择下一步，并撰写答案。本次实际模型名为 `gpt-5.6-sol`，四条路径依次调用 2、3、4、4 次。
- ChatBI 选择并调用实际的 MCP 工具，规定图表工具的调用顺序和校验，负责输入输出转换。模型选择的是应用提供的操作。没有给模型任意 MCP 权限。
- Semantica 在所有路径提供 OWL 提取，在本次复杂推理中还完成基于规则的推导、时间快照和引用组装。这里没有运行完整 OWL 闭包推理，也没有让规则引擎生成 SQL。若用数据字典手工提供相同字段和关系，单看一次 SQL 成功无法证明本体更优。
- Superset 在指定的 Doris 连接上执行查询，管理虚拟数据集、图表配置和预览。业务问答 0 次，查询 2 次，推理 3 次，报表 6 次业务工具调用。工具发现单独统计。

## 本机复跑

从 ChatBI-Agent 根目录执行。沿用 [Doris 迁移说明](../data_agent/README.md) 中的数据库和已发布文件。现有连接已经注册，直接复用即可。仅在同名本地教学环境首次安装时，才需将 Superset 的 Web 和 MCP 容器接入 `imaging-data-agent_default` 网络，再运行 `.venv/bin/python -m examples.data_agent_live.register`。[注册代码](register.py) 给专用用户 imaging_reader 授予 imaging_cloud 的 SELECT 权限，经 MySQL 兼容协议接入 Doris，禁用 DML、CTAS、CVAS。它不会修改原 examples 连接。

```dotenv
DATA_AGENT_RELEASE=examples/data_agent/release
DATA_AGENT_DATABASE=Doris_Imaging_Cloud
SUPERSET_MCP_URL=http://127.0.0.1:5008/mcp
SUPERSET_MCP_TRUST_ENV=false
SUPERSET_PUBLIC_BASE_URL=http://127.0.0.1:18088
DEMO_AUTO_PUBLISH=false
```

按 [.env.example](../../.env.example) 另配可用模型和凭据。本次使用本机开发 MCP 与合成数据。开发服务有管理权限，完整执行记录包含合成业务标识，限受控教学环境。报表每次实跑会新增虚拟数据集，单独复核不会写入。

```bash
.venv/bin/python -B -m examples.data_agent_live.verify examples/data_agent_live/run1
.venv/bin/python -B -m examples.data_agent_live.run --out /tmp/imaging-live-new
python3 examples/data_agent_live/render.py examples/data_agent_live/run1
```

第二条命令会重新请求模型和 MCP，可在命令末尾加一个题目键，例如 `query`。第三条命令以指定目录的四份记录重新生成本目录的 index.html。要体验自由提问，可运行 `.venv/bin/python -m uvicorn chatbi_demo_agent.server:app --host 127.0.0.1 --port 8000`，在浏览器中访问本机 8000 端口，不勾选旧的探索模式。
