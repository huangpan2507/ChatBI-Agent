# 普通表字典和 Semantica 对照实验

[讲解页](index.html) · [逐轮输入输出](transcript.md) · [固定 SQL 复验](audit.json) · [舍入复验](rounding.json)

实验只用医保影像云合成教学库。原题和组别见 [run.py](run.py)。应用侧使用同一个模型配置和相同的题目。每个组别、每个问题单独启动进程。

- **plain** 读 [dictionary.json](dictionary.json)。人工提供物理表名、业务键、中文字段注释和连接关系。为公平起见，中文含义和本体组对齐。`fk_*` 是连接规则的名字，不代表快照有数据库外键约束。此进程不加载 Semantica。
- **owl** 读 ChatBI 内置的第二讲 [imaging.ttl](../../chatbi_demo_agent/imaging.ttl)。Semantica 提供类和关系的起点、终点，RDFLib 取得中文标签和注释。实际列、主键和连接键依赖 [人工绑定](../../chatbi_demo_agent/imaging_bindings.json) 与 [KEYS](../../chatbi_demo_agent/imaging_explore.py#L16)。两边的字段类型均取自快照。
- [direct.py](direct.py) 只要求模型一次返回独立的 SQL 列表。检查单条只读查询后就地执行，未要求声明关系，也不把数据送回模型。只适用于本实验的隔离合成库。
- [run.py](run.py) 调用 ChatBI 的同一探索循环，每轮都可再查、作答或澄清。两组均使用相同的 SQL 校验器和真实 Superset MCP。目录只能由 Python 调用方传入，网页和 API 不接受用户提交目录。生产入口默认仍读 OWL。

## 复验步骤

在项目根目录使用已安装依赖的 Python 环境。先建立一个新的只读投影文件。下列命令的源文件请按本机位置设置。若复用已登记的快照，跳过创建步骤。

```bash
python examples/imaging_explore/snapshot.py /tmp/chatbi-compare.sqlite --source ~/github_repo/benti/imaging-cloud/imaging.sqlite
python examples/imaging_explore/verify.py --source ~/github_repo/benti/imaging-cloud/imaging.sqlite
python -m examples.imaging_compare.audit /tmp/chatbi-compare.sqlite
python -m examples.imaging_compare.rounding
```

`audit` 把两套目录还原到表列和连接键逐项比较，再回放 [被拦的原句](../imaging_explore/omitted.json) 以及人为构造的错误聚合。`rounding` 仅取本目录保存的两条医院查询，在内存中新建两家虚构医院，检查显示两位小数时排名的差异。二者不请求模型。

配置项目的 `OPENAI_API_KEY`、`OPENAI_BASE_URL` 和 `OPENAI_MODEL`。实跑服务回报 `gpt-5.6-sol`，使用 `temperature=0`、低推理强度，关闭存储与链路追踪。把同一份快照在 Superset 登记为只读 SQLite 连接，禁用 DML、CTAS、CVAS。根据实例设置 `SUPERSET_MCP_URL`、`IMAGING_EXPLORE_DATABASE_ID`、`IMAGING_SCHEMA`。本次为本机临时服务 `http://127.0.0.1:15008/mcp`、ID 1、`main`。直接生成组不需要 MCP。

```bash
export DEMO_READ_ONLY=true OPENAI_STORE=false OPENAI_REASONING_EFFORT=low
out=$(mktemp -d)
for mode in direct run; do
  for source in plain owl; do
    for task in storage series; do
      file="$out/$mode-$source-$task.json"
      python -m "examples.imaging_compare.$mode" "$source" "$task" /tmp/chatbi-compare.sqlite > "$file"
      python -m examples.imaging_compare.edge_cases "$file" /tmp/chatbi-compare.sqlite
    done
  done
done
python -m unittest test_imaging_explore test_imaging_guard test_imaging test_imaging_model test_routes
```

每次执行会产生新模型请求，可能产生费用。输出包含完整提示词和查询结果，只在已授权的合成数据环境运行。两个问题各跑一次不足以估计准确率。`edge_cases` 使用记录下来的 SQL，在内存中重复一份有二审的 CT 报告或新增一次零序列 CT。它检验已生成的语句，不模拟模型在不同结果下重新选路径。
