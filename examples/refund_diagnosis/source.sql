SELECT
  r.setl_hos_id AS reversal_id,
  o.setl_hos_id AS original_id,
  r.feedetl_sn AS reversal_line,
  o.feedetl_sn AS original_line,
  r.det_item_fee_sumamt AS amount_yuan,
  r.rpt_no,
  a.link_id,
  s.proj_name,
  CASE WHEN o.setl_hos_id = '2026061061000100'
        AND o.rpt_no = r.rpt_no
        AND o.hilist_name = r.hilist_name
        AND o.pric = r.pric
        AND o.cnt = -r.cnt
       THEN 1 ELSE 0 END AS pair_ok,
  EXISTS (
    SELECT 1
    FROM SETL_INFO AS c
    WHERE c.organ_code = r.organ_code
      AND c.system_id = r.data_source
      AND c.setl_hos_id = r.setl_hos_id
      AND c.feedetl_sn = r.feedetl_sn
  ) AS cloud_received
FROM ods_dp_settlement_detail_duplicate AS r
LEFT JOIN ods_dp_settlement_detail_duplicate AS o
  ON o.organ_code = r.organ_code
 AND o.data_source = r.data_source
 AND o.feedetl_sn = r.init_feedetl_sn
LEFT JOIN dwd_dp_apply_info AS a
  ON a.organ_code = r.organ_code
 AND a.rpt_no = r.rpt_no
LEFT JOIN dwd_dp_study_info AS s
  ON s.organ_code = a.organ_code
 AND s.link_id = a.link_id
WHERE r.organ_code = '12320411467389527W'
  AND r.data_source = 'HIS1'
  AND r.setl_hos_id = '2026061061000101'
