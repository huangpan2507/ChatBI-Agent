# 同一份影像资料，能否既优先复核又免复核？

这是独立的 ChatBI 实验入口。使用修正版合成教学库和第二讲正式文件，未改变原有服务路由。复核定义和免复核提案均为本次演示设定。

- [实跑讲解](index.html)包含本体片段、两组代码、入参和返回值。
- [数据投影](graph.py)按第二讲正式本体生成外键映射。[运行输出](mapping.json)含文件指纹和实体、关系数量。
- [字典组](baseline.py)将第二讲 SQL 投影注册为 SQLite 临时视图。[基础 SQL](dictionary.sql)与[新增的存储分支](storage.sql)集中维护。
- [本体组](infer.py)让同一条 [SPARQL](items.rq) 查询四次。[对照结果](comparison.json)附具体个案的源事实和推导路径。[完整清单](items.json)每行依次为检查键、资料类型及键、是否有优先复核的正向依据。
- [提案实验](conflict.py)独立运行，[冲突清单](conflict.json)包括 OWL RL 原始诊断和 SQL 加 Python 对照。矛盾图仅用于诊断，保持与正常清单隔离。
- [ChatBI 消费端](chatbi.py)拿清单中的检查键向本地 Superset MCP 查询医院，再把汇总送给模型解释。[MCP 记录](mcp.json)和[模型调用](llm.json)包含实际输入和输出。

## 复现

在 ChatBI-Agent 根目录运行。使用本项目的 Semantica 0.8.0、RDFLib 7.6.0 及课程锁定的 owlrl 7.6.2。下面把缺少的 owlrl 单独放进临时目录。保留 Python 断言。

```bash
uv pip install --python .venv/bin/python --no-deps --target /tmp/chatbi-owl-deps owlrl==7.6.2
export PYTHONPATH=/tmp/chatbi-owl-deps
.venv/bin/python -B -m examples.imaging_scope_owl.run
.venv/bin/python -B -m examples.imaging_scope_owl.conflict
```

默认数据在 `~/github_repo/benti/imaging-cloud/imaging.sqlite`，课程文件在 `~/github_repo/benti/semantica-imaging/` 的 imaging.ttl 与 mapping.sql。只读取原库，临时视图随连接关闭消失。上述命令会覆盖目录内的实验 JSON。全量闭包运行需要几分钟。

可选的联网步骤需要配置 ChatBI 的 SUPERSET_MCP_URL、IMAGING_DATABASE_ID 和模型服务。MCP 指向相同合成库的只读副本。本次临时实例数据库 ID 为 2。下面这条命令将汇总和提案冲突数发到已配置的模型。

```bash
.venv/bin/python -B -m examples.imaging_scope_owl.chatbi
```

## 实验边界

这次由人确定问题和业务口径。财务、质控、稽核、存储分别使用 finance.ttl、quality.ttl、audit.ttl、storage.ttl。policy.ttl 是互斥约束，proposal.ttl 是假设提案。第二讲原文件保留原样。仅用 Semantica 提取模式和映射实例，未调用其业务规则引擎或真值维护。OWL 公理由 owlrl 执行。互斥不等于优先级裁决。没有推导出某个类型只代表现有信息不足以证明该类型。

本例中一份资料只指向一次检查。没有计算图像内容、资料有效性或合规性。没有把真实患者信息交给模型。没有把临时提案用于实际业务。示例使用同一合成库，没有验证跨厂商迁移或大规模性能。
