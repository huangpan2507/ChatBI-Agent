# 两笔 80 元与三方复核

在 ChatBI-Agent 根目录使用本项目虚拟环境。教学案例限定到常州明澜医院一次就诊、一个冲退事件、一条冲退明细。三个应用以本地消费函数输出表示，没有连接医院、质控或稽核生产服务。实验沿用第二讲的正式文件，未替换 ChatBI 其他路由内置的旧版词表。

- [逐步讲解和真实代码](index.html)
- [取数与比对](source.py)读取 `~/github_repo/benti/imaging-cloud/imaging.sqlite`，使用 `~/github_repo/benti/semantica-imaging/{mapping.sql,imaging.ttl}`。这三个文件的指纹在 [snapshot.json](snapshot.json)。
- [MCP 原始输入输出](mcp.json)保存 9 条 SELECT 和返回值。首次运行使用同 SHA-256 的完整只读副本。本地注册的数据库 ID 为 2，仅对该临时 Superset 实例有效。
- [普通关系字典](dictionary.json)和 [OWL 读取代码](business.py)使用同一份 SQL、同一套证据定义和消费函数。[两种引擎](engines.py)处理完全相同的事件。
- [完整推理记录](trace.json)保存四组一致性断言的结果和共用轨迹。每个步骤包含输入的证据、增加和消失的事实、证明及应用输出。
- [模型调用](explain.py)和 [最终一轮提示词、原文与用量](llm.json)仅解释默认口径。对照判分不使用模型。

## 本地复现

```bash
.venv/bin/python -B -m examples.imaging_shared.run
```

该命令只读原库，与已保存的 MCP 切片及文件指纹比对，运行 4 组 × 2 种口径 × 7 个状态和两个错误关联实验。它只重写 trace.json。请保留 Python 的断言。两种口径各建独立会话。比较逻辑在 [run.py](run.py)，包括每一步的解释和应用输出。只验证这个样例中的正向规则和事实变化，未做性能或生产可靠性测试。

如要更新取数和模型记录，先配置 ChatBI 的 SUPERSET_MCP_URL、IMAGING_DATABASE_ID、模型服务和凭证。确保 Superset 的数据库指向相同的合成只读库。第三条命令会把案例摘要和结论发送到配置的模型。

```bash
.venv/bin/python -B -m examples.imaging_shared.source
.venv/bin/python -B -m examples.imaging_shared.run
.venv/bin/python -B -m examples.imaging_shared.explain
```

## 从结论追溯原始记录

1. 在 trace.json 查 `timeline[0].proofs["review(R, S)"].via.A1`。这一步依赖 `rebilled(R, S)` 和 `supported(S)`。
2. 继续在同一步的 proofs 查前者的 F2、F1 或后者的 Q1、Q2。到叶子读取 sources，例如 E2。
3. 在 `evidence.supports.E2.keys` 找到原行、冲退行、申请和退费记录的完整键。在 snapshot.json 的 rows 下按 key 查值。再到 mcp.json 找到对应投影的 input.sql 和 output.rows。
4. 对比 `timeline[1]` 和 `strict_timeline[1]`。两者撤回同一张报告，财务不变，质控与稽核受到共享规则变更的影响。

E1 至 E6 是本次切片内的编号。原始行到证据编号的依赖由应用记录。模拟撤回仅使已有证据不可用，没有改动数据库，也没有模拟新行到达或重新匹配其他候选的过程。没有支持代表待补证。应用输出只供人工复核。
