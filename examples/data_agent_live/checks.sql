-- 这些独立复核语句仅由验收脚本读取。在线 Agent 无权查看验收问题或答案。
-- @query
SELECT h.organ_name, s.chk_modality, COUNT(DISTINCT s.link_id),
       COUNT(DISTINCT CASE WHEN r.rv2_dt IS NOT NULL THEN s.link_id END)
FROM dwd_dp_study_info s
JOIN (SELECT DISTINCT organ_code, organ_name FROM REGISTRATION_INFO) h ON s.organ_code=h.organ_code
LEFT JOIN dwd_dp_report_info r ON r.link_id=s.link_id
GROUP BY h.organ_name, s.chk_modality ORDER BY 1,2;

-- @reasoning
SELECT v.setl_hos_id, p.setl_hos_id, p.medfee_sumamt, v.medfee_sumamt,
       n.feedetl_sn, l.feedetl_sn, n.cnt, n.pric, l.det_item_fee_sumamt, a.rpt_no, s.proj_name, v.rcd_dt
FROM ods_dp_settlement_refund_duplicate r
JOIN ods_dp_settlement_info_duplicate v ON (v.organ_code=r.organ_code AND v.data_source=r.data_source AND v.setl_hos_id=r.setl_hos_id)
JOIN ods_dp_settlement_info_duplicate p ON (p.organ_code=v.organ_code AND p.data_source=v.data_source AND p.setl_hos_id=v.init_setl_hos_id)
JOIN ods_dp_settlement_detail_duplicate n ON (n.organ_code=v.organ_code AND n.data_source=v.data_source AND n.setl_hos_id=v.setl_hos_id)
JOIN ods_dp_settlement_detail_duplicate l ON (l.organ_code=p.organ_code AND l.data_source=p.data_source AND l.setl_hos_id=p.setl_hos_id AND l.feedetl_sn=n.init_feedetl_sn)
JOIN dwd_dp_apply_info a ON a.organ_code=n.organ_code AND a.rpt_no=n.rpt_no
JOIN dwd_dp_study_info s ON s.link_id=a.link_id
WHERE v.organ_code IN (SELECT organ_code FROM REGISTRATION_INFO WHERE organ_name='常州市江南瑞和医院')
  AND v.detail_num=1 AND v.medfee_sumamt<0 AND p.medfee_sumamt > -v.medfee_sumamt
ORDER BY v.rcd_dt DESC, v.setl_hos_id ASC;

-- @report
SELECT s.chk_modality, COUNT(*) FROM dwd_dp_oss_image_info i
JOIN dwd_dp_series_info t ON t.primary_key=i.series_key
JOIN dwd_dp_study_info s ON t.link_id=s.link_id
GROUP BY s.chk_modality ORDER BY 1;
