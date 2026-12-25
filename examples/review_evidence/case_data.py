"""两种工具共用的只读输入。短名只在这笔冲退的会话内有效。"""
import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite"
KEY = ("12320411467389527W", "HIS1", "2026061061000101")

PAIR = """
SELECT r.organ_code, d.organ_name, r.system_id, r.setl_hos_id, r.init_setl_hos_id,
       d.feedetl_sn AS refund, o.feedetl_sn AS original,
       d.rpt_no AS refund_apply, o.rpt_no AS original_apply,
       d.hilist_name, d.cnt, o.cnt AS old_cnt, d.pric,
       d.det_item_fee_sumamt AS amount, o.det_item_fee_sumamt AS old_amount,
       (d.hilist_code=o.hilist_code AND d.pric=o.pric AND d.pric>0
        AND d.cnt=-o.cnt AND d.cnt<0
        AND round(d.det_item_fee_sumamt*100)=round(d.cnt*d.pric*100)
        AND round(o.det_item_fee_sumamt*100)=-round(d.det_item_fee_sumamt*100)) AS matched
FROM SETL_REFD_INFO r
JOIN ods_dp_settlement_detail_duplicate d
  ON d.organ_code=r.organ_code AND d.data_source=r.system_id AND d.setl_hos_id=r.setl_hos_id
JOIN ods_dp_settlement_detail_duplicate o
  ON o.organ_code=d.organ_code AND o.data_source=d.data_source
 AND o.setl_hos_id=r.init_setl_hos_id AND o.feedetl_sn=d.init_feedetl_sn
WHERE r.organ_code=? AND r.system_id=? AND r.setl_hos_id=?
"""

STUDY = """
SELECT a.rpt_no, a.link_id, s.proj_name, s.system_id, s.ris_study_id, s.img_count
FROM dwd_dp_apply_info a JOIN dwd_dp_study_info s
  ON s.organ_code=a.organ_code AND s.link_id=a.link_id
WHERE a.organ_code=? AND a.rpt_no=?
"""
REPORTS = """
SELECT 'emr' AS source, result_id FROM EMR_INSPECTION_SAMPLING_RECORD
 WHERE organ_code=:org AND system_id=:pacs AND ris_study_id=:study
UNION ALL
SELECT 'yb', result_id FROM RPT_INFO
 WHERE organ_code=:org AND system_id=:pacs AND ris_study_id=:study
"""
IMAGES = """
SELECT s.pacs_series_id, s.series_description, s.image_count, o.object_key, o.object_size
FROM dwd_dp_series_info s LEFT JOIN dwd_dp_oss_image_info o ON o.series_key=s.primary_key
WHERE s.organ_code=? AND s.link_id=? ORDER BY s.pacs_series_id
"""


def load():
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        pair, = db.execute(PAIR, KEY)
        org = pair["organ_code"]
        direct, = db.execute(STUDY, (org, pair["refund_apply"]))
        via_old, = db.execute(STUDY, (org, pair["original_apply"]))
        if direct["link_id"] != via_old["link_id"]:
            raise ValueError("两条路径指向不同检查，须先核实冲突")
        keys = dict(org=org, pacs=direct["system_id"], study=direct["ris_study_id"])
        reports = [dict(row) for row in db.execute(REPORTS, keys)]
        images = [dict(row) for row in db.execute(IMAGES, (org, direct["link_id"]))]

    # 验证本讲需要的初始样本。后续事件只撤销某份凭据的采用资格。
    if not (pair["matched"] and pair["refund"].endswith("1012") and pair["original"].endswith("1002")):
        raise ValueError("未命中本讲已核对的费用对")
    if (sorted(r["source"] for r in reports) != ["emr", "yb"]
            or {r["result_id"] for r in reports} != {"BG202606101002782"}):
        raise ValueError("初始样本应有两份指向同一报告号的记录")
    if (int(direct["img_count"]) != 2 or [r["series_description"] for r in images] != ["HIP AP", "HIP LAT"]
            or not all(int(r["image_count"]) == 1 and r["object_key"] and r["object_size"] > 0 for r in images)
            or images[0]["object_key"] == images[1]["object_key"]):
        raise ValueError("本讲限定为正侧位各一个对象的样本")

    rows = dict(pair=dict(pair), direct=dict(direct), via_old=dict(via_old), reports=reports, images=images)
    supports = {
        "pair": "matched(F1012, F1002)", "org": "refundAt(F1012, ML)",
        "direct": "lineStudy(F1012, DR)", "via_old": "lineStudy(F1002, DR)",
        "views": "requiredViews(DR, AP, LAT)", "ap": "listed(AP)", "lat": "listed(LAT)",
    }
    for row in reports:
        supports[row["source"]] = f"reportIndex(DR, {row['result_id']})"
    return rows, supports


def events(initial):
    yield "T0", initial, []
    yield "T1", {}, ["yb"]
    yield "T2", {}, ["direct"]
    yield "T3", {}, ["emr"]
    yield "T4", {}, ["lat"]
    yield "T5", {"yb.v2": initial["yb"]}, []
    yield "T6", {"lat.v2": initial["lat"]}, []
    yield "T7", {}, ["via_old"]
    yield "T8", {"direct.v2": initial["direct"]}, []
