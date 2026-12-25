"""只把用户选择的历史切片传给 ChatBI，避免把当前答案带入历史。"""
import hashlib
import json
import re
from pathlib import Path
from typing import Literal, get_args

View = Literal["current", "before_exam", "before_ingest", "as_known_then", "correction"]
VIEWS = get_args(View)
CASE_PATTERN = re.compile(r"(?<![A-Za-z0-9_])R[A-Za-z0-9]+_[0-9]+(?![A-Za-z0-9_])")


def read_slice(directory: str, view: View):
    root = Path(directory)
    release = json.loads((root / "release.json").read_text())

    def checked(filename):
        data = (root / filename).read_bytes()
        if hashlib.sha256(data).hexdigest() != release["sha256"][filename]:
            raise ValueError("发布包文件发生变化")
        return json.loads(data)

    review = checked("review.json")
    if (release["mode"] != "demo" or release["source"] not in {"SQLite", "Doris"}
            or not review["ready"] or not review["validation"]["conforms"]
            or review["review"] != "demo_only_keep_course_1.1.0"):
        raise ValueError("发布包没有通过教学审核和校验")
    if release["source"] == "Doris":
        report = checked("verification.json")
        if (report["database"] != release["database"] or len(report["objects"]) != 16
                or len(report["foreign_keys"]) != 21 or any(f["orphans"] for f in report["foreign_keys"])
                or any(r["sqlite_sha256"] != r["doris_sha256"] for r in report["objects"].values())):
            raise ValueError("Doris 对账未通过")
    evidence = checked("evidence.json")
    if release["case"] != evidence["case"] or view not in VIEWS:
        raise ValueError("证据切片不匹配")
    if view == "correction":
        state = evidence["events"][-1]
        if state["retracted"] != "line" or state["context"] or state["citations"]:
            raise ValueError("更正后的证据依赖不一致")
    elif view == "current":
        state = evidence
    else:
        state = evidence["history"][view]
    return dict(source=release["source"], case=release["case"], view=view,
                **{k: state[k] for k in ("valid_at", "known_at", "facts", "context", "citations")})


def answer(question, directory, view):
    try:
        if not directory:
            raise ValueError
        data = read_slice(directory, view)
    except (OSError, KeyError, ValueError, TypeError, IndexError):
        return dict(route="reasoning", outcome="error", final_message="证据包缺失、版本不符或未通过校验，已停止回答。")
    if set(CASE_PATTERN.findall(question)) != {data["case"]}:
        return dict(route="reasoning", outcome="needs_clarification",
                    final_message="请在问题中包含当前演示包对应的完整退费键。")
    steps = [dict(step="教学证据回放", input={"view": view}, output=data)]
    prefix = (f"教学回放 · {data['source']} 固定快照 · {view}\n业务有效时间 {data['valid_at']}，"
              f"当时已知截至 {data['known_at']}。\n")
    message = data["context"]
    if not message:
        message = "模拟撤回后没有满足依赖的有效摘要，不能继续确认配平或对应检查。"
    return dict(route="reasoning", steps=steps, outcome="success" if data["context"] else "no_data",
                final_message=prefix + message)
