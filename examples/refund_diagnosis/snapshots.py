"""只读教学库，在内存模拟影像云接收端。源端投影在第二阶段才开放。"""
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

DB = Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite"
HERE = Path(__file__).resolve().parent
HOSPITAL = "常州明澜医院"
QUESTION = "为什么常州明澜医院的本次冲退关联率只有85.71%？具体是哪一笔？对应哪项检查？是不是医院漏传了数据？"
CLOUD = {
    "dim_main_medical_organ_da": "organ_code, organ_name",
    "SETL_REFD_INFO": "organ_code, system_id, setl_hos_id, init_setl_hos_id",
    "SETL_INFO": "organ_code, system_id, setl_hos_id, feedetl_sn, rpt_no",
    "EMR_INSPECTION_DOCUMENT_RECORD": "organ_code, rpt_no, link_id, proj_name",
}
SOURCE = {
    "ods_dp_settlement_detail_duplicate": (
        "organ_code, data_source, setl_hos_id, feedetl_sn, init_feedetl_sn, "
        "rpt_no, hilist_name, cnt, pric, det_item_fee_sumamt"
    ),
    "dwd_dp_apply_info": "organ_code, rpt_no, link_id",
    "dwd_dp_study_info": "organ_code, link_id, proj_name",
}


@contextmanager
def snapshot(stage, with_source=False):
    if stage not in ("gap", "wrong_line", "restored"):
        raise ValueError(stage)
    tables = CLOUD | SOURCE if with_source else CLOUD
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as src:
            for table, fields in tables.items():
                rows = src.execute(f"SELECT {fields} FROM {table}")
                db.execute(f"CREATE TABLE {table} ({fields})")
                params = ", ".join("?" for _ in rows.description)
                db.executemany(f"INSERT INTO {table} VALUES ({params})", rows)
        if stage == "gap":
            # 只有造样本时知道要隐藏哪条明细。查询端必须自己从 7 笔中定位。
            removed = db.execute("""DELETE FROM SETL_INFO
                WHERE organ_code='12320411467389527W' AND system_id='HIS1'
                  AND feedetl_sn='3204220260610150001012'""")
            if removed.rowcount != 1:
                raise ValueError("测试快照与第二讲样本不一致")
        if stage == "wrong_line":
            # 反例：结算流水可见，但唯一的费用流水号不对。
            db.execute("""UPDATE SETL_INFO SET feedetl_sn='DEMO_WRONG_LINE'
                WHERE organ_code='12320411467389527W' AND system_id='HIS1'
                  AND feedetl_sn='3204220260610150001012'""")
        db.execute("PRAGMA query_only=ON")
        yield db


def rate(db):
    sql = (HERE.parent / "refund_rates/query.sql").read_text()
    row, = [r for r in db.execute(sql) if r["organ_name"] == HOSPITAL]
    return dict(row)


def find_gap(db):
    """本体组复用上一讲指标，按流水查找差集，再返回原单上的候选检查。"""
    stats = rate(db)
    org = stats["organ_code"]
    visible = set(map(tuple, db.execute(
        "SELECT system_id, setl_hos_id FROM SETL_INFO WHERE organ_code=?", (org,))))
    refunds = db.execute("SELECT * FROM SETL_REFD_INFO WHERE organ_code=?", (org,))
    missing, = [r for r in refunds if (r["system_id"], r["setl_hos_id"]) not in visible]
    system, original = missing["system_id"], missing["init_setl_hos_id"]
    rows = db.execute("""SELECT DISTINCT f.rpt_no, e.link_id, e.proj_name
        FROM SETL_INFO f JOIN EMR_INSPECTION_DOCUMENT_RECORD e USING (organ_code, rpt_no)
        WHERE f.organ_code=? AND f.system_id=? AND f.setl_hos_id=? ORDER BY f.rpt_no""",
        (org, system, original))
    return dict(organ_code=org, system_id=system, reversal_id=missing["setl_hos_id"],
                original_id=original, refund_count=stats["refund_count"],
                matched_count=stats["reversal_count"], pct=stats["reversal_pct"],
                candidates=[dict(r) for r in rows])
