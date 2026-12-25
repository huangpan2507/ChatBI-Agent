"""用独立的 Doris 物理表查询复核本次 /api/chat 留存的结构化输出。"""
import argparse
import json
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from data_agent import migrate


def compare(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label} 不一致，实跑 {actual!r}，独立复核 {expected!r}")


def check_refund(out, rows):
    summary, = out["sql_preview"]["rows"]
    detail, = [row for s in out["steps"] if s["step"] == "MCP · execute_sql"
               for row in s["output"]["rows"] if "r_key" in row]
    refund, original, paid, reversed_amt, neg, pos, quantity, price, fee, app, exam, recorded = rows[0]
    paid, reversed_amt, price, fee = (Decimal(str(x)) * 100 for x in (paid, reversed_amt, price, fee))
    compare("部分冲退数", summary["partial_refund_count"], len(rows))
    compare("最新冲退", (summary["reversal_local_number"], summary["original_local_number"],
                       datetime.fromisoformat(summary["reversal_recorded_at"])),
            (refund, original, datetime.fromisoformat(str(recorded))))
    compare("表头金额（分）", (summary["original_total_fen"], summary["reversal_total_fen"]), (paid, reversed_amt))
    compare("证据单号", (detail["r_key"], detail["v_localNumber"], detail["o_localNumber"]),
            (summary["refund_key"], refund, original))
    compare("冲销明细", (detail["n_feeSerial"], detail["p_feeSerial"], detail["n_quantity"], detail["n_priceFen"]),
            (neg, pos, quantity, price))
    compare("行金额与冲退单配平（分）", (detail["p_lineFen"], detail["n_lineFen"], quantity * price, -fee),
            (fee, reversed_amt, reversed_amt, reversed_amt))
    compare("申请及检查", (detail["a_requestNumber"], detail["s_examName"]), (app, exam))
    return dict(count=len(rows), latest=refund, original=original, paid_fen=paid, reversal_fen=reversed_amt,
                original_line_fen=fee, application=app, exam=exam)


def verify(cur, directory):
    checks = Path(__file__).with_name("checks.sql").read_text().split("-- @")[1:]
    results = {}
    for section in checks:
        route, sql = section.split("\n", 1)
        path = directory / f"{route}.json"
        if route == "report" and not path.exists():
            results[route] = "尚无 report.json，未核对报表"
            continue
        out = json.loads(path.read_text())["output"]
        compare(route, (out["route"], out["outcome"]), (route, "success"))
        if not sql.startswith("SELECT ") or ";" in sql.strip().removesuffix(";"):
            raise ValueError("复核只允许单条 SELECT")
        rows = migrate.query(cur, sql)
        if route == "reasoning":
            results[route] = check_refund(out, rows)
            continue
        if route == "report":
            plan = out["chart_plan"]
            dimension, = plan["group_by"]
            measure, = plan["metrics"]
            columns = (dimension, measure["name"])
        else:
            columns = ("hospital_name", "modality", "study_count", "second_reviewed_study_count")
        actual = [tuple(row[c] for c in columns) for row in out["sql_preview"]["rows"]]
        compare(route, sorted(actual), sorted(rows))
        if route == "report":
            chart = out["chart_preview"]["previews"]["vega_lite"]["specification"]
            x, y = (chart["encoding"][axis]["field"] for axis in ("x", "y"))
            compare("图表配置", (chart["mark"], x, y), ("bar", dimension, f'MAX({measure["name"]})'))
            compare("图表数据", sorted((r[x], r[y]) for r in chart["data"]["values"]), sorted(rows))
            readback, = [s["output"]["data"] for s in out["steps"] if s["step"] == "MCP · get_chart_data"]
            points = [(r[x].removeprefix("<UNTRUSTED-CONTENT>\n").removesuffix("\n</UNTRUSTED-CONTENT>"),
                       r[y]) for r in readback]
            compare("MCP 回读", sorted(points), sorted(rows))
            results["chart"] = {"dataset_id": out["tool_traces"][-2]["payload"]["dataset_id"],
                                "vega_lite": "matched", "get_chart_data": "matched"}
        results[route] = rows
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    with closing(migrate.connect()) as db, db.cursor() as cursor:
        print(json.dumps(verify(cursor, args.directory), ensure_ascii=False, indent=2, default=str))
