"""医保影像云。OWL 限定关系，接口字段、指标口径和对账规则由项目明确给出。"""
from __future__ import annotations

import re
from pathlib import Path

from semantica.reasoning import FactSupport, Rule, TruthMaintenanceSession
from semantica.semantic_extract import ExtractionSchema


OWL = Path(__file__).with_name("imaging.ttl")
ROLES = {"original": ("原缴费", "init_setl_hos_id"), "reversal": ("本次冲退", "setl_hos_id")}
CASE_KEYS = ("organ_code", "system_id", "original_id", "reversal_id")
EVIDENCE_EDGES = (("FeeLine", "billedOn", "Settlement"), ("FeeLine", "reversesLine", "FeeLine"),
                  ("FeeLine", "forApplication", "Application"), ("Application", "requestsStudy", "Study"))


def _literal(value: str) -> str:
    # execute_sql 接口只收完整 SQL。名称和业务键限制为本项目字符集，不接收表达式。
    if not isinstance(value, str) or not re.fullmatch(r"[\w·（）(). -]{1,128}", value):
        raise ValueError("机构名称或业务键格式不合法")
    return f"'{value}'"


def _proof(session: TruthMaintenanceSession, fact: str) -> dict:
    info = session.explain(fact)
    return {"fact": fact, "sources": list(info.explicit_support_ids),
            "rules": [{"rule": d.rule_id, "premises": [_proof(session, p) for p in d.premises]}
                      for d in info.derivations]}


class ImagingOntology:
    def __init__(self):
        self.schema = ExtractionSchema.from_owl(str(OWL))
        self.fields = {
            relation.name: ROLES[relation.name][1]
            for relation in self.schema.predicates.values()
            if relation.name in ROLES and relation.domain == {"Refund"} and relation.range == {"Settlement"}
        }
        if self.fields.keys() != ROLES.keys():
            raise ValueError("本体应同时定义 Refund 到 Settlement 的 original 和 reversal 关系")

    def definition(self, metric: str) -> str:
        if metric == "count":
            return "退费笔数按 SETL_REFD_INFO 的退费关联记录计数，每条计一笔。"
        label, _ = ROLES[metric]
        return (f"{label}关联率 = 匹配到{label}结算的退费笔数 ÷ 全部退费笔数 × 100%。"
                f"在同一机构、同一系统内，用 SETL_REFD_INFO.{self.fields[metric]} "
                "匹配 SETL_INFO.setl_hos_id。匹配到至少一条明细即计一笔。"
                "无退费时该指标为空，关联成功不代表所有明细齐全。")

    def describe(self, metric: str) -> dict:
        path = ["Refund"] if metric == "count" else ["Refund", metric, "Settlement"]
        return {"ontology": OWL.name, "metric": metric, "path": path,
                "refund_field": self.fields.get(metric), "definition": self.definition(metric)}

    def _observations(self, hospital: str | None) -> str:
        where = ""
        if hospital is not None:
            name = _literal(hospital)
            where = f"WHERE organ_name = {name}" if hospital.endswith("医院") else f"WHERE INSTR(organ_name, {name}) > 0"
        # SETL_INFO 按明细存储，先得到唯一结算键，避免一笔多行放大分母。
        return f"""WITH hospitals AS (
    SELECT organ_code, MIN(organ_name) AS organ_name
    FROM dim_main_medical_organ_da {where}
    GROUP BY organ_code
), visible AS (
    SELECT DISTINCT organ_code, system_id, setl_hos_id FROM SETL_INFO
), refunds AS (
    SELECT organ_code, system_id, {self.fields['original']} AS original_id,
           {self.fields['reversal']} AS reversal_id FROM SETL_REFD_INFO
), observations AS (
    SELECT h.organ_code, h.organ_name, r.organ_code AS refund_org, r.system_id,
           r.original_id, r.reversal_id, a.setl_hos_id AS orig_seen, b.setl_hos_id AS rev_seen
    FROM hospitals h LEFT JOIN refunds r ON r.organ_code = h.organ_code
    LEFT JOIN visible a ON a.organ_code = r.organ_code AND a.system_id = r.system_id
                       AND a.setl_hos_id = r.original_id
    LEFT JOIN visible b ON b.organ_code = r.organ_code AND b.system_id = r.system_id
                       AND b.setl_hos_id = r.reversal_id
)"""

    def rate_sql(self, hospital: str | None = None) -> str:
        return self._observations(hospital) + """
SELECT organ_code, organ_name, COUNT(refund_org) AS refund_count,
       COUNT(orig_seen) AS original_matched, COUNT(rev_seen) AS reversal_matched,
       ROUND(100.0 * COUNT(orig_seen) / NULLIF(COUNT(refund_org), 0), 2) AS original_pct,
       ROUND(100.0 * COUNT(rev_seen) / NULLIF(COUNT(refund_org), 0), 2) AS reversal_pct
FROM observations GROUP BY organ_code, organ_name ORDER BY organ_code"""

    def gap_sql(self, hospital: str) -> str:
        return self._observations(hospital) + """
SELECT organ_code, organ_name, system_id, original_id, reversal_id
FROM observations WHERE refund_org IS NOT NULL AND rev_seen IS NULL
ORDER BY organ_code, system_id, reversal_id"""

    def evidence_sql(self, gap: dict) -> str:
        for edge in EVIDENCE_EDGES:
            if not self.schema.allows_relation(*edge):
                raise ValueError(f"本体不支持取证关系 {edge}")
        org, system, original, reversal = (_literal(gap[k]) for k in CASE_KEYS)
        return f"""SELECT r.organ_code, r.data_source AS system_id,
       o.setl_hos_id AS original_id, r.setl_hos_id AS reversal_id,
       r.feedetl_sn AS reversal_line, o.feedetl_sn AS original_line,
       r.det_item_fee_sumamt AS amount_yuan, r.rpt_no, s.link_id, s.proj_name,
       COUNT(*) OVER () AS row_count,
       CASE WHEN o.rpt_no = r.rpt_no AND o.hilist_name = r.hilist_name
             AND o.pric = r.pric AND r.pric >= 0 AND o.cnt = -r.cnt AND r.cnt < 0
             AND ROUND(r.det_item_fee_sumamt*100) = ROUND(r.pric*r.cnt*100)
             AND ROUND(o.det_item_fee_sumamt*100) = -ROUND(r.det_item_fee_sumamt*100)
            THEN 1 ELSE 0 END AS pair_ok
FROM ods_dp_settlement_detail_duplicate r
LEFT JOIN ods_dp_settlement_detail_duplicate o
  ON o.organ_code = r.organ_code AND o.data_source = r.data_source
 AND o.feedetl_sn = r.init_feedetl_sn AND o.setl_hos_id = {original}
LEFT JOIN dwd_dp_apply_info a ON a.organ_code = r.organ_code AND a.rpt_no = r.rpt_no
LEFT JOIN dwd_dp_study_info s ON s.organ_code = a.organ_code AND s.link_id = a.link_id
WHERE r.organ_code = {org} AND r.data_source = {system} AND r.setl_hos_id = {reversal}
ORDER BY r.feedetl_sn"""

    def diagnose(self, gap: dict, rows: list[dict]) -> dict:
        prefix = f"接收端未匹配冲退单 {gap['reversal_id']}（原单 {gap['original_id']}）。"
        limit = "无法认定医院漏传，需核对发送、传输和接收日志。"
        unable = {"message": prefix + "源端证据不足或关联不唯一，无法确认对应检查。" + limit, "proof": []}
        lines = {r.get("reversal_line") for r in rows}
        if (not rows or len(lines) != len(rows) or not all(lines)
                or any(str(r.get("row_count")) != str(len(rows)) for r in rows)):
            return unable

        # 一个会话只处理一笔退费。短名对应的机构、系统、流水和检查键保存在来源 ID 中。
        session = TruthMaintenanceSession(rules=[
            Rule("R1", "沿已核对的费用行定位检查",
                 ["paired(R, ?f)", "lineStudy(?f, ?s)"], "located(R, ?f, ?s)"),
            Rule("R2", "源端可定位但接收端未匹配，提议核查",
                 ["missing(R)", "located(R, ?f, ?s)"], "review(R, ?f, ?s)"),
        ])
        key = "/".join(gap[k] for k in ("organ_code", "system_id", "reversal_id"))
        supports = [FactSupport(f"SETL_INFO/missing/{key}", "missing(R)")]
        for i, row in enumerate(rows):
            line = row["reversal_line"]
            if (str(row.get("pair_ok")) == "1" and all(row.get(k) == gap[k] for k in CASE_KEYS)
                    and row.get("original_line") and row.get("amount_yuan") is not None):
                supports.append(FactSupport(f"ODS/{key}/{line}/{row['original_line']}", f"paired(R, F{i})"))
            if row.get("rpt_no") and row.get("link_id") and row.get("proj_name"):
                supports.append(FactSupport(f"DWD/{key}/{line}/{row['rpt_no']}/{row['link_id']}",
                                            f"lineStudy(F{i}, S{i})"))
        session.apply(assertions=supports)
        conclusions = [f"review(R, F{i}, S{i})" for i in range(len(rows))]
        if not all(session.explain(fact).active for fact in conclusions):
            return unable
        proofs = [_proof(session, fact) for fact in conclusions]
        details = [f"冲退行 {r['reversal_line']} 对应原行 {r['original_line']}，"
                   f"申请 {r['rpt_no']}，{r['proj_name']}，金额 {r['amount_yuan']} 元。"
                   for r in rows]
        return {"message": prefix + "".join(details) + "建议核查。" + limit, "proof": proofs}
