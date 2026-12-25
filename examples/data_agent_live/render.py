"""把四份已采集的 /api/chat 记录生成为离线轨迹页，不连接模型或数据库。"""
import json
import math
import sys
from datetime import datetime
from html import escape
from pathlib import Path

ROUTES = {"knowledge": "业务问答", "query": "数据查询", "reasoning": "复杂推理", "report": "报表展示"}


def text(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return escape(value)


def block(label, value):
    return f'<h4>{text(label)}</h4><pre>{text(value)}</pre>'


def table(rows):
    keys = list(rows[0])
    head = "".join(f"<th>{text(k)}</th>" for k in keys)
    body = "".join("<tr>" + "".join(f"<td>{text(row.get(k))}</td>" for k in keys) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def preview(out):
    rows = out.get("sql_preview", {}).get("rows") or []
    plan = out.get("chart_plan")
    if not plan:
        return f'<h3>查询结果 · {len(rows)} 行</h3>{table(rows)}' if rows else ""
    title = text(plan["title"])
    x = plan["group_by"][0]
    metrics = [m["name"] for m in plan["metrics"]]
    source = "execute_sql 的返回行"
    spec = ((out.get("chart_preview") or {}).get("previews") or {}).get("vega_lite", {}).get("specification")
    if spec and spec.get("mark") == "bar":
        x = spec["encoding"]["x"]["field"]
        metrics = [spec["encoding"]["y"]["field"]]
        rows = spec["data"]["values"]
        source = "Superset generate_chart 返回的 Vega-Lite 数据"
    if not rows:
        return ""
    bars = ""
    if plan["viz_type"] == "bar":
        for metric in metrics:
            values = [float(r[metric]) for r in rows]
            if all(math.isfinite(v) and v >= 0 for v in values):
                bars += f'<h4>{text(metric)}</h4><div class="plot">'
                for row, value in zip(rows, values):
                    height = value / (max(values) or 1) * 100
                    bars += (f'<div class="bar"><b style="height:{height:.4f}%"><strong>{value:,g}</strong></b>'
                             f'<span>{text(row[x])}</span></div>')
                bars += '</div>'
    return (f'<h3>{title}</h3><p class="hint">按 {source} 与图表配置离线绘制。Superset 的预览响应保留在下方工具步骤中。</p>'
            f'{bars}<details><summary>查看作图数据</summary>{table(rows)}</details>')


def step(index, record):
    label, inp, out = record["step"], record["input"], record["output"]
    title = text(label)
    kind = label.split(" · ")[0]
    if kind == "LLM":
        raw = out.get("response", "")
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = {}
        if isinstance(obj, dict):
            title += " → " + text(obj.get("tool") or obj.get("route") or "")
        content = block("完整提示词", inp["prompt"]) + block("模型原始回复", raw)
        content += block("模型与用量", {k: v for k, v in out.items() if k != "response"})
    elif "SQL" in label and isinstance(inp, str):
        content = block("模型生成的逻辑 SQL", inp) + block("展开投影后的 Doris SQL", out)
    else:
        if label == "MCP · search_tools":
            title += " · " + text(inp.get("query", ""))
        if label == "MCP · execute_sql":
            title += f' · ID {text(inp["database_id"])}'
            if out.get("row_count") is not None:
                title += f' · {text(out["row_count"])} 行'
        content = block("输入", inp)
        if kind == "Semantica" and out.get("facts"):
            content += block("有效事实", out["facts"]) + block("可引用的上下文", out["context"])
        content += block("输出", out)
    return (f'<details class="step"><summary><span class="num">{index:02d}</span>{title}</summary>'
            f'<div class="inset">{content}</div></details>')


def panel(key, log):
    out = log["output"]
    steps = out["steps"]
    llm = [s for s in steps if s["step"].startswith("LLM")]
    tools = [t["tool_name"] for t in out["tool_traces"]]
    gateway = any(s["step"] == "MCP · tools/list" and s["output"].get("mode") == "gateway" for s in steps)
    note = ("网关模式下，tools/list 列出入口，search_tools 发现工具，call_tool 转发业务请求。步骤中展示实际工具名和应用参数。"
            if gateway else "本次只使用发布的业务定义和模型，未调用 Superset MCP。" if not tools else "直接调用 Superset MCP 工具。")
    start = datetime.fromisoformat(log["start"])
    duration = (datetime.fromisoformat(log["end"]) - start).total_seconds()
    model = text(llm[0]["input"]["model"]) if llm else "无模型"
    status = text(out["outcome"])
    trace = "".join(step(i, s) for i, s in enumerate(steps, 1))
    request = block("请求", {k: v for k, v in log.items() if k != "output"})
    return f"""
    <section id="{key}" hidden>
      <div class="meta"><span>{start:%Y-%m-%d %H:%M:%S %z}</span> · {duration:.1f} 秒 · {model} · HTTP {log['http']:d} · {status}</div>
      <article>
        <h2>{text(log['input']['request'])}</h2>
        <div class="tags"><span>模型识别为 {text(out['route'])}</span><span>模型请求 {len(llm)} 次</span><span>MCP 业务工具 {len(tools)} 次</span></div>
{preview(out)}
        <h3>最终回答</h3><div class="answer">{text(out['final_message'])}</div>
      </article>
      <div class="line"><h3>执行轨迹 · {len(steps)} 步</h3><button type="button">展开全部步骤</button></div>
      <p class="hint">{note}</p>
      <div class="path">{text(' → '.join(tools))}</div>
      <article class="steps">{trace}</article>
      <details class="raw"><summary>完整 API 请求与返回</summary>{request}{block('返回', out)}</details>
    </section>"""


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>影像云 Data Agent · 实跑轨迹</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f6f9;color:#182539;font:15px/1.72 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{width:min(1040px,94%);margin:30px auto 80px}h1,h2,h3,h4,p{margin:0}h1{font-size:clamp(24px,4vw,33px);letter-spacing:-.02em}
h2{font-size:clamp(17px,3vw,21px);line-height:1.55}h3{font-size:17px;margin:24px 0 8px}h4{margin:12px 0 4px}
header small{font-weight:700;letter-spacing:.12em;color:#135da8}.hint,.meta{color:#516178;font-size:13px}.meta{margin:12px 0}
nav{display:flex;background:#e7ebf2;padding:5px;border-radius:14px;margin:20px 0 16px}
a{color:#364559;text-decoration:none;flex:1;text-align:center;font-size:clamp(13px,2vw,16px);padding:10px 0;border-radius:10px;font-weight:600}
a[aria-current=true]{color:#fff;background:#075fc0;box-shadow:0 2px 6px #16469333}
article,.raw{background:#fff;border:1px solid #dce3ec;border-radius:16px;padding:clamp(14px,3vw,28px)}
.tags{display:flex;flex-wrap:wrap;gap:7px;margin:14px 0}.tags span,.num{background:#eaf3ff;color:#134d98;font-size:13px;border-radius:7px;padding:3px 9px}
.num{margin-right:10px;font-variant-numeric:tabular-nums}.answer{white-space:pre-wrap}.path{margin:8px 0 14px;color:#094f91;font:14px/1.7 monospace}
.line{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
button{background:#fff;border:1px solid #c5d3ea;color:#0756aa;border-radius:8px;padding:7px 12px;cursor:pointer}
.steps{padding:0}summary{font-weight:600;cursor:pointer;padding:12px 0}.step + .step{border-top:1px solid #e3e7ec}
.step summary{padding:14px}.step[open] summary{background:#f0f6ff;color:#0956ab;border-radius:14px}.inset{padding:0 16px 12px}
.raw{margin-top:20px;padding:4px 16px}pre{font:13px/1.7 ui-monospace,Consolas,monospace;color:#eff6ff;background:#16273e;padding:14px;border-radius:10px;white-space:pre-wrap;overflow:auto;max-height:66vh;overflow-wrap:anywhere}
.scroll{overflow:auto;border:1px solid #e0e5ee;border-radius:10px}table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}
th,td{padding:8px 12px;text-align:left}th{background:#edf4fe;color:#094f91}tr:nth-child(even){background:#f7f9fc}
.plot{display:flex;align-items:end;gap:5%;height:212px;padding:0 5%;margin:50px 0 36px;
background:repeating-linear-gradient(to top,#e7eff8 0 1px,transparent 1px 25%);border-bottom:1px solid #b9cde1}
.bar{flex:1;height:100%;display:flex;align-items:end;justify-content:center;position:relative}
.bar b{position:relative;width:74%;max-width:96px;background:#2073c7;border-radius:4px 4px 0 0}
.bar:first-child b{background:#09478d}.bar span,.bar strong{position:absolute;white-space:nowrap}
.bar span{bottom:-30px}.bar strong{top:-28px;left:50%;transform:translateX(-50%);font-variant-numeric:tabular-nums}
</style>
<main><header><small>CHATBI　/　DORIS　/　SUPERSET MCP</small><h1>医保影像云 · Data Agent 实跑轨迹</h1>
<p class="hint">合成教学数据　·　四次独立请求　·　离线查看。选择路径，展开步骤检查完整提示词、生成的 SQL、证据与工具返回。</p></header>
<nav aria-label="选择路径">NAV_LINKS</nav>TRACE_PANELS</main>
<script>
const links = [...document.querySelectorAll('nav a')];
function show(){
  const selected = links.find(a=>a.hash===location.hash) || links[0];
  links.forEach(a=>{
    a.setAttribute('aria-current',String(a===selected));
    document.getElementById(a.hash.slice(1)).hidden = a!==selected;
  });
  window.scrollTo(0,0);
}
document.querySelectorAll('button').forEach(b=>{
  const items = [...b.closest('section').querySelectorAll('.step')];
  const update = ()=> b.textContent = items.every(d=>d.open) ? '收起全部步骤' : '展开全部步骤';
  items.forEach(d=>d.addEventListener('toggle',update));
  b.onclick=()=>{const open=items.some(d=>!d.open);items.forEach(d=>d.open=open)};
});
window.addEventListener('hashchange',show);show();
</script></html>"""


def render(directory):
    links = "".join(f'<a href="#{k}">{label}</a>' for k, label in ROUTES.items())
    panels = "".join(panel(k, json.loads((directory / f"{k}.json").read_text())) for k in ROUTES)
    return PAGE.replace("NAV_LINKS", links).replace("TRACE_PANELS", panels)


if __name__ == "__main__":
    Path(__file__).with_name("index.html").write_text(render(Path(sys.argv[1])), encoding="utf-8")
