# 記録: RS-12 千城台東の解体の光学の再分析

計画は [RS12_EXPERIMENT_PLAN.md](RS12_EXPERIMENT_PLAN.md)、機械で読む仕様は [rs12_analysis_spec.json](rs12_analysis_spec.json)。RS-12a では計画を固定しただけで、実行した run は無い。下の planned の行は RS-12b で実行し、status と結果を埋める。計画から外れたら deviation に書き、計画の「計画の変更」にも足す。

RS-12b (2026-12-04) で全ての run を実行し、結果か実行不能の理由を埋めた。報告は [RS12_report.md](RS12_report.md)。

| run_id | block_id | question | mode | variant | data_version | status | result_path | deviation | notes |
|---|---|---|---|---|---|---|---|---|---|
| R12-000 | 計画 | Q1〜Q6 | - | 事前登録 | 既存の研究の公開済みの出力だけ | done | RS12_EXPERIMENT_PLAN.md、rs12_analysis_spec.json | - | 2026-12-04。新しい画素値、STAC の検索、メタデータは読んでいない |
| R12-000a | 計画の調整 | Q2、Q3、Q5、Q6 | - | RS-12a-fix (判断の規則の明確化) | 計画のレビューだけ | done | RS12_EXPERIMENT_PLAN.md の「計画の変更」、rs12_analysis_spec.json の change_log | - | 2026-12-04。新しい観測の結果を読む前。期間、閾値、許容、比較の条件、最大 10 組は変えていない |
| R12-001 | 選択 | Q3 | confirmatory | 処理基準のそろった製品の調査 (メタデータ) | PC sentinel-2-l2a、ES sentinel-2-c1-l2a、54SVE (2026-12-04 検索、8 本とも成功) | done | outputs/rs12/items.csv、pairs.csv、r12_001.json | - | 652 item。2019 年度は PC 02.12、ES 05.00、2024 年度は 05.10、05.11 (ES は 05.12 も)。共通の処理基準なし: 主分析は分析不能。S-PB の候補 24 組 |
| R12-002 | 監査 | Q1 | confirmatory | AUD-01、AUD-02 (係数とアセットの状態) | 再取得の 436 製品の MTD_MSIL2A.xml と帯の見出し | done | outputs/rs12/audit.json | 旧研究の原データは消えていた (計画の変更)。XML と見出しは新しく取得 | 435 / 436 一致。2021-10-24 (PB 04.00) は XML にオフセット無し: 条件つき。D_opt を挟む 2 製品は ES C1 に同じ原製品が無く、DN の直接照合は未検証 |
| R12-003 | 監査 | Q2、Q5 | confirmatory | AUD-03〜AUD-11 | 再取得のデータ (旧研究の規則と範囲) | done | outputs/rs12/audit.json | 旧研究の原データの代わりに再取得のデータ (依頼者の指示、計画の変更)。MANIFEST との照合は再現不能 | CTRL は旧研究の範囲の 2,670 画素 (13.6 %) だけの部分的な監査。旧研究の窓は 20 m の格子に 0.5 画素ずれていた |
| R12-004 | S-REPRO | Q5 | exploratory | 既存の系列の再計算 | 再取得の 718 item | done | outputs/rs12/s_repro.json | 再取得のデータ | 436 日、同じ item、D_opt 2023-10-16 (直前 2023-08-25) が一致。2026-10-28 だけ反射率が最大 0.198 違う (旧研究の値は約 −0.09) |
| R12-005 | M | Q3、Q4 | confirmatory | 主分析 (2019 年度と 2024 年度の冬、B04 と B08、閾値 0.10) | R12-001 | not_analysable | outputs/rs12/eligibility_M.json、analysis_M.json | - | 候補の組 0 (処理基準をそろえられない)。差を計算していない |
| R12-006 | M の感度 | Q4 | confirmatory | 閾値 0.05、0.15、0.20 | R12-005 | not_executable | - | - | 主分析が分析不能 (依存) |
| R12-007 | S-PB | Q3、Q4 | confirmatory | 2022〜23 年と 2023〜24 年の冬 (PB 05.10) | R12-001 の 24 組 | not_analysable | outputs/rs12/eligibility_S-PB.json、eligibility_table.csv | - | 上位 10 組を調べ全て不合格: 位置のずれ 7 組 (S2A の 4 組は dy +0.65〜+0.71 画素)、品質マスク (CTRL < 0.80) 3 組 |
| R12-008 | S-RAD、S-MASK、S-COMMON、S-SEASON | Q1、Q2 | exploratory | 1 つの要因だけを変えた系列 | 再取得のデータ | done (一部は実行不能) | outputs/rs12/series.csv、mask_policy_q2.json、scp.json | S-MASK の主分析の組での比較 (Q2 の (iii)) は、主分析が分析不能なので実行不能 (S-PB で置き換えていない) | 既存と主の方針で NDVI の差 ≥ 0.02 の日 0 %、有効割合の差 ≥ 0.05 の日 13.3 % |
| R12-009 | S-NBR | Q3 | exploratory | 20 m の B8A と B12 | M の組 | not_executable | - | - | 主分析の組が無い (依存) |
| R12-010 | S-CP | Q5 | exploratory | V0〜V10 | 再取得のデータ | done | outputs/rs12/scp.json | 再取得のデータ | 11 版とも計算できた。0 日 7 版、+28 日 3 版 (挟む観測の処理基準が 05.09 → 05.10)、−282 日 1 版 (V8): 既存の推定値に対して頑健でない |
| R12-011 | REP | Q6 | confirmatory | 候補と採否、来歴、ラスタの再現性 | 保存した入力 (ネットワークなし) | done | outputs/rs12/reproducibility.json、sha256.csv | 最初の実行 (repro_run1) は研究用コードの経路の漏れで止まった。repro_run2 で照合後、CSV の行末を LF に直して出力を作り直し、repro_run3 で照合し直した (同じ結果) | 候補、採否、来歴 (11 製品)、ラスタ 33 個、旧研究の規則の系列が一致。差と分類のラスタは未検証 (作れなかった) |
| R12-012 | 報告 | Q1〜Q6 | - | 結論と未検証のこと | R12-001〜R12-011 | done | RS12_report.md | - | 既存の report.md は変えていない |
