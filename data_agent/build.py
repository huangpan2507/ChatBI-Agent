"""离线生成一个不可覆盖的审核批次。默认只产候选，不向问答入口发布。"""
import argparse
import hashlib
import json
import re
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import sqlglot
from sqlalchemy import create_engine, inspect
from semantica.ingest import DBIngestor

from . import grounding, migrate, ontology


def scan(path):
    # SQLite 是物理契约的来源。DBIngestor 聚合外键时没有保留子表名，按表补全。
    engine = create_engine("sqlite://", creator=lambda: migrate.source(path))
    try:
        schema = DBIngestor(fail_fast=True).exporter.export_schema(engine)
        inspector = inspect(engine)
        schema["foreign_keys"] = [dict(fk, table=t["name"]) for t in schema["tables"]
                                  for fk in inspector.get_foreign_keys(t["name"])]
        return schema
    finally:
        engine.dispose()


def projections():
    mapping = (ontology.COURSE / "mapping.sql").read_text()
    sql = dict(re.findall(r"-- @(\w+)\n(.*?);", mapping, re.S))
    # 给时间证据增加采集时间，保留课程投影原有字段。
    for name in ["Settlement", "FeeLine", "Study", "Application", "Refund"]:
        prefix = "d." if name == "FeeLine" else ""
        extra = ", chk_dt AS performedAt" if name == "Study" else ""
        sql[name] = sql[name].replace("\nFROM ", f", {prefix}data_store_time AS storedAt{extra}\nFROM ")
    sql["Refund"] = sql["Refund"].replace(
        "FROM SETL_REFD_INFO", "FROM (SELECT *, data_source AS system_id FROM ods_dp_settlement_refund_duplicate) ref")
    return sql


def scalar(name, value):
    if name in {"storedAt", "performedAt"} and value is not None:
        return datetime.fromisoformat(str(value)).isoformat(" ", timespec="milliseconds")
    if isinstance(value, datetime):
        return value.isoformat(" ", timespec="milliseconds" if value.microsecond or name == "recordedAt" else "seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        if value != int(value):
            raise ValueError(f"{name} 不是整数，暂停并复核投影精度")
        return int(value)
    return value


def project(cur, *, doris, audit=None):
    tables = {}
    for name, query in projections().items():
        if doris:
            query, = sqlglot.transpile(query, read="sqlite", write="doris", identify=True)
        cur.execute(query)
        cols = [c[0] for c in cur.description]
        tables[name] = [{c: scalar(c, v) for c, v in zip(cols, row, strict=True)} for row in cur.fetchall()]
        tables[name].sort(key=lambda r: r["key"])
        if audit is not None:
            audit[name] = dict(sql=query, rows=len(tables[name]))
    return tables


def build(path, out, *, approve_demo=False, sqlite_only=False):
    out.mkdir(parents=True, exist_ok=False)

    def save(name, data):
        (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    schema = scan(path)
    save("schema.json", schema)
    save("v0.1.json", ontology.structure(schema))
    with closing(migrate.source(path)) as db:
        expected = project(db.cursor(), doris=False)
        if sqlite_only:
            tables = expected
        else:
            with closing(migrate.connect()) as target, target.cursor() as cur:
                verified = migrate.verify(db, cur, migrate.inventory(db))
                save("verification.json", verified)
                audit = {}
                tables = project(cur, doris=True, audit=audit)
            for kind, rows in expected.items():
                if tables[kind] != rows:
                    raise ValueError(f"{kind} Doris 与源投影不一致，拒绝建图")
                audit[kind]["matches_sqlite"] = True
            save("projections.json", audit)
    # 采集时间只用于证据，不进入业务本体归纳。
    semantic = {kind: [{k: v for k, v in row.items() if k not in ("storedAt", "performedAt")}
                       for row in rows] for kind, rows in tables.items()}
    review = ontology.run(semantic, schema, approve_demo=approve_demo, output_dir=out)
    save("review.json", review)
    print(review["review"], review["entities"], review["relationships"], "ready", review["ready"], flush=True)
    if not review["ready"]:
        if approve_demo:
            raise ValueError("校验未通过，本批次已隔离")
        return
    evidence = grounding.run(tables)
    save("evidence.json", evidence)
    inputs = [path, *[ontology.COURSE / n for n in ("mapping.sql", "imaging.ttl", "rules.ttl")]]
    files = inputs + sorted(out.glob("*"))
    save("release.json", dict(mode="demo", source="SQLite" if sqlite_only else "Doris",
         database=None if sqlite_only else migrate.database(), case=evidence["case"],
         sha256={f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=migrate.DEFAULT_SOURCE)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--approve-demo", action="store_true", help="模拟沿用原课程定义，限教学数据")
    p.add_argument("--sqlite-only", action="store_true", help="离线预演，不验证 Doris")
    args = p.parse_args()
    build(args.source, args.out, approve_demo=args.approve_demo, sqlite_only=args.sqlite_only)
