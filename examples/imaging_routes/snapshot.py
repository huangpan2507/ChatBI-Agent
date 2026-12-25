"""从只读教学库制作隔离的查询样本。只在接收端副本模拟一笔缺口。"""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

SOURCE = Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite"
TABLES = {
    "dim_main_medical_organ_da": "organ_code, organ_name",
    "SETL_REFD_INFO": "organ_code, system_id, setl_hos_id, init_setl_hos_id",
    "SETL_INFO": "organ_code, system_id, setl_hos_id, feedetl_sn, rpt_no",
    "ods_dp_settlement_detail_duplicate": (
        "organ_code, data_source, setl_hos_id, feedetl_sn, init_feedetl_sn, rpt_no, "
        "hilist_code, hilist_name, cnt, pric, det_item_fee_sumamt"
    ),
    "dwd_dp_apply_info": "organ_code, rpt_no, link_id",
    "dwd_dp_study_info": "organ_code, link_id, proj_name",
}


def prepare(source: Path, target: Path, complete=False):
    if not source.is_file():
        raise FileNotFoundError(source)
    target.touch(exist_ok=False)
    with closing(sqlite3.connect(target, uri=True)) as db, db:
        db.execute("ATTACH DATABASE ? AS src", (source.resolve().as_uri() + "?mode=ro",))
        for table, fields in TABLES.items():
            db.execute(f"CREATE TABLE main.{table} AS SELECT {fields} FROM src.{table}")
        if not complete:
            removed = db.execute("""DELETE FROM main.SETL_INFO WHERE organ_code='12320411467389527W'
                AND system_id='HIS1' AND feedetl_sn='3204220260610150001012'""")
            if removed.rowcount != 1:
                raise ValueError("样本与课程库不一致")
        return {t: db.execute(f"SELECT count(*) FROM main.{t}").fetchone()[0] for t in TABLES}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--complete", action="store_true")
    args = parser.parse_args()
    print(prepare(args.source, args.target, args.complete))
