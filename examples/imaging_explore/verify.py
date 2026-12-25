"""只读扫描合成库，用 Python 独立复算二审影像存储量和全库每次检查的平均序列数。"""
import argparse
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path


def average(total, count):
    return (Decimal(total) / count).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def verify(db):
    studies = {(org, link): (modality, name) for link, org, name, modality in db.execute(
        "SELECT link_id, organ_code, organ_name, chk_modality FROM dwd_dp_study_info")}
    reviewed = {(org, link) for link, org, date in db.execute(
        "SELECT link_id, organ_code, rv2_dt FROM dwd_dp_report_info") if date and date.strip()}
    series = {key: (org, link) for key, link, org in db.execute(
        "SELECT primary_key, link_id, organ_code FROM dwd_dp_series_info")}
    objects, sizes = Counter(), Counter()
    for key, size in db.execute("SELECT series_key, object_size FROM dwd_dp_oss_image_info"):
        study = series[key]
        objects[study] += 1
        sizes[study] += size

    by_mode, by_hospital = defaultdict(set), defaultdict(set)
    for study in reviewed:
        mode, name = studies[study]
        by_mode[mode].add(study)
        by_hospital[mode, study[0], name].add(study)

    def storage(keys):
        return len(keys), sum(objects[k] for k in keys), sum(sizes[k] for k in keys)

    print("有二审时间的检查 | 检查数 | 对象数 | 总字节 | 每次检查平均字节")
    totals = {mode: storage(keys) for mode, keys in by_mode.items()}
    peak = max(total for _, _, total in totals.values())
    for mode, (n, count, total) in sorted(totals.items()):
        print(mode, n, count, total, average(total, n), "总量第一" if total == peak else "")
    for mode, (_, _, total) in sorted(totals.items()):
        if total != peak:
            continue
        rows = [(name, *storage(keys)) for (m, _, name), keys in by_hospital.items() if m == mode]
        best = max(Fraction(size, n) for _, n, _, size in rows)
        for name, n, count, size in sorted(rows):
            print(mode, name, n, count, size, average(size, n), "均值第一" if Fraction(size, n) == best else "")

    print("全部检查 | 检查数 | 序列数 | 每次检查平均序列数")
    all_studies = Counter(mode for mode, _ in studies.values())
    all_series = Counter(studies[study][0] for study in series.values())
    for mode, n in sorted(all_studies.items()):
        print(mode, n, all_series[mode], average(all_series[mode], n))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.home() / "github_repo/benti/imaging-cloud/imaging.sqlite")
    with closing(sqlite3.connect(parser.parse_args().source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        verify(db)
