# 从影像云到 Data Agent

[实跑讲解](index.html) · [技术架构与边界](../../data_agent/ARCHITECTURE.md) · [迁移代码](../../data_agent/migrate.py) · [构建入口](../../data_agent/build.py) · [五个时间切片的实际请求和返回](release-api.json)

## 先看哪份结果

| 要核查的问题 | 输入 | 输出 |
| --- | --- | --- |
| SQLite 与 Doris 是否逐项对得上 | [源结构与指纹](migration/manifest.json) 和 [目标 DDL](migration/schema.sql) | [每个对象的两个摘要、约束声明、外键空值与孤立行](migration/verification.json) |
| 没有样本时，哪些定义也会存在 | [扫描的元数据](release/schema.json) 和 [人工绑定](../../data_agent/ontology.py) | [结构草案](release/v0.1.json) 和 [V0.1 OWL](release/structure-v0.1.ttl) |
| 实例能说明什么 | [实际 Doris 投影与匹配行数](release/projections.json) | [样本候选](release/candidate.ttl) 和 [剖析、差异、演示取舍及验证](release/review.json) |
| 什么可以进入推理 | [沿用的课程基线](release/demo-v1.0.ttl) 和 [生成与补充的 SHACL](release/constraints.ttl) | [通过校验的实例图](release/validated.ttl) 与 [发布清单](release/release.json) |
| 证据更正如何影响回答 | [应用事实适配与 F1、I1 规则](../../data_agent/grounding.py) | [依据、依赖、撤回和历史快照](release/evidence.json) |

## 独立检验本体的作用

[实库回查](case.sql)按两个本地单号查得[三家医院的 12 条明细](case.json)。机构 12320411467389527W 和系统 HIS1 对应 4 行。原单包括颅脑 CT 平扫 190 元、CT 超层 0 元、右髋 DR 80 元。冲退只涉及 DR。

[模块对照脚本](check_owl.py)从本批 Doris 实例图选出 214 个三元组，保留原单、冲退单、CT、DR 及对应资料。按[第二讲 OWL 和部门扩展](../imaging_scope_owl/README.md)运行 owlrl，以[同一条 SPARQL](../imaging_scope_owl/items.rq)查询。普通组在指纹已核对的 SQLite 原库运行[共享 SQL](../imaging_scope_owl/dictionary.sql)和[存储分支](../imaging_scope_owl/storage.sql)，比较键与优先标记。两组基于同一份合成快照。这是结果和变更范围对照，不计运行速度。

[本次实跑输出](release-owl.json)中，只有核心本体时尚无复核概念，返回 0 项。加入财务、质控、稽核定义得到 1 份优先报告。存储部门补充资料子类及属性链后得到 3 项。单独拿掉链后只剩 1 项。若 SQL 误用原单，会多出未退费的 CT 报告。再模拟 CZ02DR01 设备免复核，增加互斥公理后出现 3 个冲突，和人工编写的交集检查完全一致。提案只用于诊断。

此处使用完整快照，DR 报告二审时间为 15:47:50。静态复核结果未送进 15:01:43 的问答。两次实验分别验证本体组合与证据时效，前者没有调用 Semantica 规则引擎、真值维护或模型。

## 迁移验收边界

本机使用镜像 `apache/doris:all-in-one-4.1.3`。服务端自报 `doris-4.1.3-rc02-7126cf65d96`。首次建库后 WSL 会话中断。恢复时先确认目标库为空，再继续建表和导入，最后独立执行 verify。原始 SQLite 文件指纹在 manifest.json 内。

- 10 张表的 768 列和 10,368 行、6 张视图的 955 行均通过全量对账。按源列名取回整行，规范化日期、毫秒和十进制表示，保留 NULL、重复记录，再排序计算 SHA-256。视图还单独检查返回列序。
- 每张表的原主键列及顺序用于物理 UNIQUE KEY。8 张表因键列前置而改变物理列序，应用须显式选列。TEXT 映射成 STRING，作为主键的 object_key 映射成 VARCHAR(512)。TINYINT(4) 映射成 TINYINT。双参数时间最大值改用 GREATEST。表的类型和可空性逐列回读核对。
- 51 条声明包括 10 个 pk_main、13 个唯一键、21 个外键以及 7 个 pk_ref_*。后者给被引用的非空候选键补充主键元数据，仅用于描述引用关系。源主键以 manifest.json 和物理 UNIQUE KEY 为准。基础表和视图都没有增加业务字段。
- 21 组外键共 11,860 次匹配，690 次因引用列含 NULL 跳过，0 个孤立引用。Doris 回读数据还在独立的 SQLite 内存库按源 DDL 复验了 9 个 CHECK 和全部外键。
- 这些结果证明本批快照等价。以后写入时，逻辑外键、候选唯一键和原 CHECK 仍须由应用检查。[Doris Unique Key](https://doris.apache.org/docs/4.x/table-design/data-model/unique/) 对重复主键执行合并写入。将来应在独立暂存区先检重复和引用，避免直接写入造成覆盖。

## 本地复验

在 ChatBI-Agent 根目录，使用 Python 3.12、项目 requirements.txt 和 Docker Compose。默认源文件为 `~/github_repo/benti/imaging-cloud/imaging.sqlite`，课程目录为 `~/github_repo/benti/semantica-imaging`，读取其中的 `mapping.sql`、`imaging.ttl` 和 `rules.ttl`。全程只读打开 SQLite。

```bash
source .venv/bin/activate
docker compose -f compose.doris.yml up -d --wait --wait-timeout 600
python -m data_agent.migrate verify --out /tmp/imaging-verification
```

单节点 Doris 4.1.3，MySQL 协议，仅映射本机 `127.0.0.1:9030`，数据库 `imaging_cloud`。教学容器默认 root 空密码，仅适用于隔离的本地合成数据。FE 元数据和 BE 存储分别在两个命名卷，停止容器时保留卷。迁移和离线验证用进程环境变量 `DORIS_HOST`、`DORIS_PORT`、`DORIS_USER`、`DORIS_PASSWORD`、`DORIS_DATABASE`。线上回放只读取发布目录。

**全新环境**才运行下面的建库命令。已有同名库会中止。DDL 和分批写入不会整库原子回滚，失败后保留现场，未通过核验的库不能发布。需要重演可给新库单独指定名称。

```bash
python -m data_agent.migrate plan --out /tmp/imaging-plan
python -m data_agent.migrate apply --out /tmp/imaging-import
```

**离线构建**默认生成待审材料。演示开关沿用第二讲 1.1.0 核心本体作为本项目 1.0-demo 的基线，不代表业务专家签字。每次使用新目录，校验失败的批次不产生可服务的 release.json。

```bash
batch=$(mktemp -d)
python -m data_agent.build --out "$batch/pending"
python -m data_agent.build --approve-demo --out "$batch/release"
export DATA_AGENT_RELEASE="$batch/release"
python -m examples.data_agent.check_owl
python -m examples.data_agent.check_api
```

**直接使用已生成的教学快照**只需要下面两条命令。要复验历史切片可将 current 换成 before_exam、before_ingest、as_known_then 或 correction。当前仅有一笔演示案件。API 在服务进程启动前设置同一个环境变量，通过 POST /api/chat 传入下方 JSON。该分支没有调用外部大模型或 Superset MCP，也没有改动旧报表绑定。

```bash
export DATA_AGENT_RELEASE="$PWD/examples/data_agent/release"
python -m chatbi_demo_agent --evidence-view current 'R12320411467389527W_2026061061000101 对应哪项检查？'
```

```json
{"request":"R12320411467389527W_2026061061000101 对应哪项检查？","evidence_view":"before_ingest"}
```

## 回归检查

```bash
python -m unittest data_agent.evidence_test data_agent.migration_test data_agent.grounding_test data_agent.ontology_test test_imaging_guard test_imaging test_imaging_model test_routes test_imaging_explore
```

这些测试覆盖迁移防覆盖、样本稀疏、失败隔离、证据撤回以及旧路由。真实 Doris 的核验由上面的 verify 和 build 另行执行。API 验收脚本使用 FastAPI TestClient，不需要开放 HTTP 端口。请保留 Python 断言。
