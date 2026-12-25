-- 先只给出本地单号，保留所有机构作对照。用机构和系统决定业务边界。
SELECT d.organ_code, d.data_source, d.setl_hos_id, d.feedetl_sn, d.hilist_name,
       d.cnt, d.pric, d.det_item_fee_sumamt, s.proj_name, r.rv2_dt
FROM ods_dp_settlement_detail_duplicate d
JOIN dwd_dp_apply_info a USING (organ_code, rpt_no)
JOIN dwd_dp_study_info s ON a.link_id = s.link_id
JOIN dwd_dp_report_info r ON a.link_id = r.link_id
WHERE d.setl_hos_id IN ('2026061061000100','2026061061000101')
ORDER BY d.organ_code, d.data_source, d.feedetl_sn
