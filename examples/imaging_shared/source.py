"""教学库只读切片。沿用第二讲的物理映射，按就诊逐层取数。"""
import asyncio
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "github_repo/benti"
DB = ROOT / "imaging-cloud/imaging.sqlite"
LESSON = ROOT / "semantica-imaging"
ORG, VISIT = "12320411467389527W", "20260610100278"


def save(name, data):
    (HERE / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def keys(rows, field="key"):
    values = sorted({str(r[field]) for r in rows})
    if not values or not all(re.fullmatch(r"[A-Za-z0-9_]+", v) for v in values):
        raise ValueError(field)
    return "(" + ",".join(f"'{v}'" for v in values) + ")"


async def extract(mcp=False):
    mapping = (LESSON / "mapping.sql").read_text()
    sql = dict(re.findall(r"-- @(\w+)\n(.*?);", mapping, re.S))
    rows, calls = {}, {}
    if mcp:
        from chatbi_demo_agent import tool_contract as tools
        from chatbi_demo_agent.config import DemoAgentConfig
        from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter
        config = DemoAgentConfig.from_env()
        adapter = await SupersetMcpAdapter.create(config)
        calls["discovery"] = adapter.discovery
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        inventory = {kind: {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                            for name, in db.execute("SELECT name FROM sqlite_schema WHERE type=? "
                                                    "AND name NOT LIKE 'sqlite_%' ORDER BY name", (kind,))}
                     for kind in ("table", "view")}
        assert list(map(len, inventory.values())) == [10, 6]

        async def fetch(entity, where, columns="*"):
            query = f"SELECT {columns} FROM (\n{sql[entity]}\n) AS mapped WHERE {where} ORDER BY key"
            local = [dict(r) for r in db.execute(query)]
            if not mcp:
                rows[entity] = local
                return
            payload = tools.build_execute_sql_input(config.imaging_database_id, query, limit=101, schema_name="main")
            out, trace = await adapter.invoke_first_available((tools.EXECUTE_SQL,), payload)
            if not out.get("success") or out.get("truncated") or out.get("rows") != local:
                raise ValueError((entity, out.get("error"), str(out)[:500], local[:1]))
            calls[entity] = dict(input=payload, output=out, tool=trace.model_dump()["tool_name"])
            rows[entity] = out["rows"]

        visit = f"'{ORG}_{VISIT}'"
        await fetch("Visit", f"key={visit}", "key, visitNumber")
        await fetch("Settlement", f"settlesVisit_key={visit}")
        bills = keys(rows["Settlement"])
        await fetch("Refund", f"reversal_key IN {bills}")
        await fetch("FeeLine", f"billedOn_key IN {bills}")
        await fetch("Application", f"inVisit_key={visit}",
                    "key, inVisit_key, requestsStudy_key, requestNumber, applicationId")
        studies = keys(rows["Application"], "requestsStudy_key")
        await fetch("Study", f"key IN {studies}")
        await fetch("Report", f"reportsStudy_key IN {studies}", "key, reportsStudy_key, resultId, reportStatus")
        await fetch("Series", f"seriesOf_key IN {studies}")
        await fetch("StoredImage", f"storedIn_key IN {keys(rows['Series'])}")
        if mcp:
            save("mcp.json", calls)
        return dict(inventory=inventory, sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in [DB, LESSON / "mapping.sql", LESSON / "imaging.ttl"]}, rows=rows)


if __name__ == "__main__":
    save("snapshot.json", asyncio.run(extract(mcp=True)))
