"""医保影像云快照迁移。apply 仅新建数据库，verify 只读，plan 不连接 Doris。"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

DEFAULT_SOURCE = Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite"


def source(path=DEFAULT_SOURCE):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def database():
    return os.environ.get("DORIS_DATABASE", "imaging_cloud")


def connect(*, server_only=False):
    import pymysql
    return pymysql.connect(host=os.getenv("DORIS_HOST", "127.0.0.1"),
                           port=int(os.getenv("DORIS_PORT", "9030")), user=os.getenv("DORIS_USER", "root"),
                           password=os.getenv("DORIS_PASSWORD", ""), database=None if server_only else database(),
                           charset="utf8mb4", autocommit=True, read_timeout=180)


def q(name):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
        raise ValueError(f"不支持的标识符 {name!r}")
    return f"`{name}`"


def names(columns):
    return ", ".join(map(q, columns))


def inventory(db):
    objects = {}
    for kind, name, sql in db.execute("SELECT type,name,sql FROM sqlite_schema WHERE type IN ('table','view') "
                                      "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"):
        columns = db.execute(f"PRAGMA table_info({q(name)})").fetchall()
        pk = [r[1] for r in sorted(columns, key=lambda r: r[5]) if r[5]]
        unique = [[col[2] for col in db.execute(f"PRAGMA index_info({q(index)})")]
                  for _, index, _, origin, _ in db.execute(f"PRAGMA index_list({q(name)})") if origin == "u"]
        fks = {}
        for number, _, parent, child, target, *_ in db.execute(f"PRAGMA foreign_key_list({q(name)})"):
            fk = fks.setdefault(number, dict(columns=[], table=parent, references=[]))
            fk["columns"].append(child)
            fk["references"].append(target)
        objects[name] = dict(kind=kind, columns=[dict(name=c, type=t, nullable=not nn) for _, c, t, nn, *_ in columns],
                             primary_key=pk, unique=unique, foreign_keys=list(fks.values()), sqlite_ddl=sql)
    return objects


def doris_type(typ, is_key):
    return {"TEXT": "VARCHAR(512)" if is_key else "STRING", "TINYINT(4)": "TINYINT"}.get(typ, typ)


def table_sql(name, spec):
    pk = spec["primary_key"]
    if not pk:
        raise ValueError(f"{name} 缺少主键")
    fields = {}
    for col in spec["columns"]:
        key, typ = col["name"], col["type"]
        if not re.fullmatch(r"TEXT|DATE|DATETIME(\(3\))?|BIGINT|INT|TINYINT(\(4\))?|VARCHAR\(\d+\)|DECIMAL\(\d+,\d+\)", typ):
            raise ValueError(f"请确认 {name}.{key} 类型 {typ}")
        typ = doris_type(typ, key in pk)
        fields[key] = f"{q(key)} {typ}" + (" NULL" if col["nullable"] else " NOT NULL")
    order = pk + [k for k in fields if k not in pk]  # Doris 要求键列连续且排在前面
    columns = ",\n  ".join(fields[k] for k in order)
    return (f"CREATE TABLE {q(name)} (\n  {columns}\n) ENGINE=OLAP\nUNIQUE KEY ({names(pk)})\n"
            f"DISTRIBUTED BY HASH ({names(pk)}) BUCKETS 1\nPROPERTIES (\"replication_num\"=\"1\")")


def constraints(objects):
    # 外键引用的非空候选键另作 PRIMARY KEY 元数据声明。物理键仍然只有原始主键。
    refs = {(fk["table"], tuple(fk["references"])) for o in objects.values() for fk in o["foreign_keys"]}
    for name, spec in objects.items():
        if spec["kind"] == "view":
            continue
        yield name, "pk_main", f"PRIMARY KEY ({names(spec['primary_key'])})"
        for i, cols in enumerate(spec["unique"]):
            yield name, f"uq_{i}", f"UNIQUE ({names(cols)})"
            if (name, tuple(cols)) in refs:
                if any(c["nullable"] for c in spec["columns"] if c["name"] in cols):
                    raise ValueError(f"{name} 被引用的候选键可空")
                yield name, f"pk_ref_{i}", f"PRIMARY KEY ({names(cols)})"
    for name, spec in objects.items():
        for i, fk in enumerate(spec["foreign_keys"]):
            yield name, f"fk_{i}", (f"FOREIGN KEY ({names(fk['columns'])}) REFERENCES "
                                   f"{q(fk['table'])} ({names(fk['references'])})")


def ddl(objects):
    import sqlglot
    tables, views = {}, {}
    for name, spec in objects.items():
        if spec["kind"] == "table":
            tables[name] = table_sql(name, spec)
        else:
            sql = spec["sqlite_ddl"].replace("max(h.update_time, d.update_time)", "GREATEST(h.update_time, d.update_time)")
            views[name], = sqlglot.transpile(sql, read="sqlite", write="doris", identify=True)
    keys = [f"ALTER TABLE {q(t)} ADD CONSTRAINT {q(k)} {expr}" for t, k, expr in constraints(objects)]
    return tables, keys, views


def digest(rows, columns):
    """按列名选取原顺序。区分 NULL、空文本和数值，保留重复行与毫秒。"""
    def normalize(x, c):
        if isinstance(x, datetime):
            ms = c["type"] in ("DATETIME(3)", "")
            if x.microsecond % (1000 if ms else 1000000):
                raise ValueError(f"{c['name']} 的精度发生变化")
            return x.isoformat(" ", timespec="milliseconds" if ms else "seconds")
        if isinstance(x, date):
            return x.isoformat()
        if x is not None and c["type"].startswith("DECIMAL"):
            # Decimal.normalize() 默认只保留 28 位，源库使用了 DECIMAL(38,2)。
            number = format(Decimal(str(x)), "f")
            return {"decimal": number.rstrip("0").rstrip(".") if "." in number else number}
        return x
    lines = [json.dumps([normalize(x, c) for x, c in zip(row, columns, strict=True)],
                        ensure_ascii=False, separators=(",", ":"), allow_nan=False) for row in rows]
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def copy(db, cur, objects, plan):
    tables, keys, views = plan
    cur.execute(f"CREATE DATABASE {q(database())}")  # 已存在即中止，不覆盖或清空
    cur.execute(f"USE {q(database())}")
    cur.execute("SET enable_insert_strict=true")
    for name, statement in tables.items():
        print(f"导入 {name}", flush=True)
        cur.execute(statement)
        cols = [c["name"] for c in objects[name]["columns"]]
        query = f"SELECT {names(cols)} FROM {q(name)}"
        insert = f"INSERT INTO {q(name)} ({names(cols)}) VALUES ({','.join(['%s']*len(cols))})"
        read = db.execute(query)
        while batch := read.fetchmany(min(250, 8000 // len(cols))):
            cur.executemany(insert, [tuple(Decimal(str(x)) if isinstance(x, float) else x for x in row) for row in batch])
    for statement in [*keys, *views.values()]:
        print(statement.split(" AS SELECT")[0], flush=True)
        cur.execute(statement)


def query(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def verify(db, cur, objects):
    actual = dict(query(cur, "SELECT TABLE_NAME,TABLE_TYPE FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE()"))
    wanted = {k: "VIEW" if v["kind"] == "view" else "BASE TABLE" for k, v in objects.items()}
    if actual != wanted:
        raise ValueError(f"表或视图不一致 {set(wanted.items()) ^ set(actual.items())}")
    results, records, metadata = {}, {}, {}
    for name, spec in objects.items():
        cols = spec["columns"]
        labels = [c["name"] for c in cols]
        select = f"SELECT {names(labels)} FROM {q(name)}"
        rows = query(cur, select)
        if [x[0] for x in cur.description] != labels:
            raise ValueError(f"{name} 列名不一致")
        original = db.execute(select).fetchall()
        a, b = digest(original, cols), digest(rows, cols)
        if a != b or len(original) != len(rows):
            raise ValueError(f"{name} 全列逐行对账失败 {len(original)} vs {len(rows)}，{a} vs {b}")
        results[name] = dict(rows=len(rows), sqlite_sha256=a, doris_sha256=b)
        if spec["kind"] == "view":
            cur.execute(f"SELECT * FROM {q(name)} LIMIT 0")
            if [x[0] for x in cur.description] != labels:
                raise ValueError(f"{name} 视图列顺序不一致")
            continue
        records[name] = [dict(zip(labels, r)) for r in rows]
        desc = query(cur, f"DESCRIBE {q(name)}")
        types = {r[0]: r[1].upper().replace("TEXT", "STRING") for r in desc}
        for c in cols:
            if types[c["name"]] != doris_type(c["type"], c["name"] in spec["primary_key"]):
                raise ValueError(f"{name}.{c['name']} 类型不同 {c['type']} -> {types[c['name']]}")
        nulls = {r[0]: r[2].upper() == "YES" for r in desc}
        pk = [r[0] for r in desc if str(r[3]).lower() == "true"]
        create = query(cur, f"SHOW CREATE TABLE {q(name)}")[0][1]
        if ("UNIQUE KEY" not in create.upper() or pk != spec["primary_key"]
                or nulls != {c["name"]: c["nullable"] for c in cols}):
            raise ValueError(f"{name} 物理主键或列属性不一致 {pk}")
        results[name]["physical_columns"] = [[r[0], r[1]] for r in desc]
        for k, _, expr in query(cur, f"SHOW CONSTRAINTS FROM {q(name)}"):
            metadata[name, k] = expr
    for t, k, expr in constraints(objects):
        found = metadata.get((t, k), "").replace("`", "").replace(database() + ".", "")
        if found != expr.replace("`", ""):
            raise ValueError(f"{t}.{k} 约束不一致 {found!r} vs {expr}")
    # 不依赖优化器或外键强制执行。SQL 复合外键中任一列空时跳过。
    checks = []
    for t, rows in records.items():
        s = objects[t]
        for cols in [s["primary_key"], *s["unique"]]:
            keys = [tuple(r[x] for x in cols) for r in rows if all(r[x] is not None for x in cols)]
            if len(keys) != len(set(keys)):
                raise ValueError(f"{t} 唯一性检查失败 {cols}")
        for fk in s["foreign_keys"]:
            parent = {tuple(r[x] for x in fk["references"]) for r in records[fk["table"]]}
            children = [tuple(r[x] for x in fk["columns"]) for r in rows]
            valid = [v for v in children if None not in v]
            if set(valid) - parent:
                raise ValueError(f"{t} 孤立引用 {fk}")
            checks.append(dict(child=t, **fk, matched=len(valid), skipped_null=len(rows)-len(valid), orphans=0))
    # 将回读数据放进临时内存库，按原始 SQLite DDL 复验 CHECK，不改动源文件。
    with closing(sqlite3.connect(":memory:")) as mirror:
        for name, rows in records.items():
            spec = objects[name]
            mirror.execute(spec["sqlite_ddl"])
            marks = ",".join("?" for _ in spec["columns"])
            mirror.executemany(f"INSERT INTO {q(name)} VALUES ({marks})",
                [tuple(str(v) if isinstance(v, (Decimal, date)) else v for v in row.values()) for row in rows])
            results[name]["source_checks_replayed"] = spec["sqlite_ddl"].count("CHECK")
        if mirror.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Doris 回读数据未通过 SQLite 外键复验")
    return dict(database=database(), server=query(cur,"SELECT @@version_comment")[0][0],
                objects=results, foreign_keys=checks,
                constraints={f"{t}.{k}": v for (t, k), v in metadata.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "apply", "verify"])
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=Path("migration-output"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with closing(source(args.source)) as db:
        objects = inventory(db)
        if sum(o["kind"] == "table" for o in objects.values()) != 10 or len(objects) != 16:
            raise ValueError("要求修正版 10 张表和 6 张视图")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite 源库完整性检查未通过")
        tables, keys, views = ddl(objects)
        def write(file, data):
            (args.out / file).write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        write("manifest.json", dict(objects=objects, source_sha256=hashlib.sha256(args.source.read_bytes()).hexdigest()))
        (args.out / "schema.sql").write_text(";\n\n".join([*tables.values(), *keys, *views.values()])+";\n", encoding="utf-8")
        print(f"目标 {database()}，{len(tables)} 张表，{len(views)} 张视图，{len(keys)} 条约束声明", flush=True)
        if args.action == "plan":
            return
        with closing(connect(server_only=args.action == "apply")) as cnn, cnn.cursor() as cur:
            if args.action == "apply":
                copy(db, cur, objects, (tables, keys, views))
            result = verify(db, cur, objects)
            write("verification.json", result)
            print(f"{len(result['objects'])} 个对象全量一致，{len(result['foreign_keys'])} 条外键无孤立行")


if __name__ == "__main__":
    main()
