"""用 Python 集合独立复算每家医院的分子、分母和百分比。"""
import sqlite3
from contextlib import closing


TABLES = {
    "dim_main_medical_organ_da": "organ_code, organ_name",
    "SETL_REFD_INFO": "organ_code, system_id, setl_hos_id, init_setl_hos_id",
    "SETL_INFO": "organ_code, system_id, setl_hos_id, feedetl_sn",
}
SAMPLE = {"org": "12320411467389527W", "original": "2026061061000100", "reversal": "2026061061000101"}
TARGET = "organ_code = :org AND system_id = 'HIS1'"
PAIR = TARGET + " AND setl_hos_id IN (:original, :reversal)"
CASES = {
    "complete": None,
    "missing_original": f"DELETE FROM SETL_INFO WHERE {TARGET} AND setl_hos_id = :original",
    "missing_reversal": f"DELETE FROM SETL_INFO WHERE {TARGET} AND setl_hos_id = :reversal",
    "partial_original": f"""DELETE FROM SETL_INFO WHERE rowid = (
        SELECT min(rowid) FROM SETL_INFO WHERE {TARGET} AND setl_hos_id = :original
    )""",
    "no_refunds": "DELETE FROM SETL_REFD_INFO WHERE organ_code = :org",
    # 另两家医院本来就有同号流水。这里只隐藏明澜的两笔结算。
    "other_hospital": f"DELETE FROM SETL_INFO WHERE {PAIR}",
    "other_system": f"UPDATE SETL_INFO SET system_id = 'HIS2' WHERE {PAIR}",
    # 两次退费指向同一张原单，分子仍应算两次。
    "shared_original": f"""UPDATE SETL_REFD_INFO SET init_setl_hos_id = :original WHERE rowid = (
        SELECT min(rowid) FROM SETL_REFD_INFO WHERE {TARGET} AND setl_hos_id <> :reversal
    )""",
}


def expected(db):
    keys = {tuple(row) for row in db.execute("SELECT organ_code, system_id, setl_hos_id FROM SETL_INFO")}
    refunds = db.execute("SELECT organ_code, system_id, setl_hos_id, init_setl_hos_id FROM SETL_REFD_INFO").fetchall()
    for code, name in db.execute("SELECT organ_code, organ_name FROM dim_main_medical_organ_da ORDER BY organ_code"):
        records = [row for row in refunds if row["organ_code"] == code]
        total = len(records)
        original = sum((code, r["system_id"], r["init_setl_hos_id"]) in keys for r in records)
        reversal = sum((code, r["system_id"], r["setl_hos_id"]) in keys for r in records)
        yield {
            "organ_code": code, "organ_name": name, "refund_count": total,
            "original_count": original, "reversal_count": reversal,
            "original_pct": round(100 * original / total, 2) if total else None,
            "reversal_pct": round(100 * reversal / total, 2) if total else None,
        }


def verify(db, sql):
    """每个场景从原库取一份独立投影，只在内存中模拟接口缺失。"""
    results = {}
    for case, change in CASES.items():
        with closing(sqlite3.connect(":memory:")) as copy:
            copy.row_factory = sqlite3.Row
            for table, columns in TABLES.items():
                rows = db.execute(f"SELECT {columns} FROM {table}")
                placeholders = ", ".join("?" for _ in rows.description)
                copy.execute(f"CREATE TABLE {table} ({columns})")
                copy.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
            if change:
                copy.execute(change, SAMPLE)
            copy.execute("PRAGMA query_only = ON")
            reference = list(expected(copy))
            actual = [dict(row) for row in copy.execute(sql)]
            actual.sort(key=lambda row: row["organ_code"])
            if actual != reference:
                raise ValueError(f"{case} 校验失败，期望 {reference}，实际 {actual}")
            results[case] = actual
    return results
