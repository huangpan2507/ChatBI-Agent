"""从只读合成教学库复制五张表的指定字段，保留原始值和 SQLite 声明类型。"""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

SOURCE = Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite"
BINDINGS = Path(__file__).resolve().parents[2] / "chatbi_demo_agent/imaging_bindings.json"
TABLES = {b["table"]: list(b["fields"]) for b in json.loads(BINDINGS.read_text()).values()}


def prepare(source: Path, target: Path) -> dict[str, int]:
    if not source.is_file():
        raise FileNotFoundError(source)
    target.touch(mode=0o600, exist_ok=False)
    counts = {}
    try:
        with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("ATTACH DATABASE ? AS src", (source.resolve().as_uri() + "?mode=ro",))
            for table, columns in TABLES.items():
                # CREATE TABLE AS 会将 VARCHAR、DATETIME 等声明改为 SQLite 的亲和类型。
                types = dict(db.execute(
                    "SELECT name, quote(type) FROM pragma_table_info(?, 'src')", (table,)
                ))
                fields = ", ".join(f"{name} {types[name]}" for name in columns)
                db.execute(f"CREATE TABLE main.{table} ({fields})")
                counts[table] = db.execute(
                    f"INSERT INTO main.{table} SELECT {', '.join(columns)} FROM src.{table}"
                ).rowcount
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    print(prepare(args.source, args.target))
