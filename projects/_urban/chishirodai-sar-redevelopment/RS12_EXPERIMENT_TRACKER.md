# 記録: RS-12 千城台東の解体の光学の再分析

計画は [RS12_EXPERIMENT_PLAN.md](RS12_EXPERIMENT_PLAN.md)、機械で読む仕様は [rs12_analysis_spec.json](rs12_analysis_spec.json)。RS-12a では計画を固定しただけで、実行した run は無い。下の planned の行は RS-12b で実行し、status と結果を埋める。計画から外れたら deviation に書き、計画の「計画の変更」にも足す。

| run_id | block_id | question | mode | variant | data_version | status | result_path | deviation | notes |
|---|---|---|---|---|---|---|---|---|---|
| R12-000 | 計画 | Q1〜Q6 | - | 事前登録 | 既存の研究の公開済みの出力だけ | done | RS12_EXPERIMENT_PLAN.md、rs12_analysis_spec.json | - | 2026-12-04。新しい画素値、STAC の検索、メタデータは読んでいない |
| R12-000a | 計画の調整 | Q2、Q3、Q5、Q6 | - | RS-12a-fix (判断の規則の明確化) | 計画のレビューだけ | done | RS12_EXPERIMENT_PLAN.md の「計画の変更」、rs12_analysis_spec.json の change_log | - | 2026-12-04。新しい観測の結果を読む前。期間、閾値、許容、比較の条件、最大 10 組は変えていない |
| R12-001 | 選択 | Q3 | confirmatory | 処理基準のそろった製品の調査 (メタデータ) | PC sentinel-2-l2a、ES sentinel-2-c1-l2a、54SVE | planned | outputs/rs12/items.csv | - | 画素値は読まない |
| R12-002 | 監査 | Q1 | confirmatory | AUD-01、AUD-02 (係数とアセットの状態) | 既存の 436 日の item の MTD_MSIL2A.xml | planned | outputs/rs12/ | - | |
| R12-003 | 監査 | Q2、Q5 | confirmatory | AUD-03〜AUD-11 | 既存の raw (MANIFEST_s2.json で照合、輪郭 + 300 m の範囲だけ) | planned | outputs/rs12/ | - | 生のファイルが無ければ再現不能。CTRL は箱に入る画素だけの部分的な監査 (無ければ検証不能)。新しいデータで代えない |
| R12-004 | S-REPRO | Q5 | exploratory | 既存の系列の再計算 | 既存の raw | planned | outputs/rs12/series.csv | - | outputs/s2_series.csv と照合 |
| R12-005 | M | Q3、Q4 | confirmatory | 主分析 (2019 年度と 2024 年度の冬、B04 と B08、閾値 0.10) | R12-001 の組 | planned | outputs/rs12/site_ctrl.json | - | 適格性は 5 段 (段 5 は最終的な差の有効割合 SITE 90 %、CTRL 80 %、マスクの画素の数だけ)。不合格なら次の候補 (最大 10 組)。dNDVI は組が決まった後だけ読む。適格な組が無ければ分析不能 |
| R12-006 | M の感度 | Q4 | confirmatory | 閾値 0.05、0.15、0.20 | R12-005 と同じ | planned | outputs/rs12/threshold_sensitivity.csv | - | |
| R12-007 | S-PB | Q3、Q4 | confirmatory | 2022〜23 年と 2023〜24 年の冬 (同じ処理基準) | R12-001 の組 | planned | outputs/rs12/ | - | 主分析の代わりにしない |
| R12-008 | S-RAD、S-MASK、S-COMMON、S-SEASON | Q1、Q2 | exploratory | 1 つの要因だけを変えた系列 | 既存の raw、M の組 | planned | outputs/rs12/series.csv | - | |
| R12-009 | S-NBR | Q3 | exploratory | 20 m の B8A と B12 | M の組 | planned | outputs/rs12/ | - | 画素は 20 m で数える |
| R12-010 | S-CP | Q5 | exploratory | V0〜V10 | 既存の raw | planned | outputs/rs12/ | - | 既存の推定値に対する頑健性だけ。計算できない版は理由と判断できる範囲を書く |
| R12-011 | REP | Q6 | confirmatory | 候補と採否、来歴、ラスタの再現性 | R12-001〜R12-007 の出力 | planned | outputs/rs12/sha256.csv | - | 主分析が分析不能でも候補と来歴は評価。ラスタが無ければ未検証。S-PB は独立に評価し主分析の成功にしない |
| R12-012 | 報告 | Q1〜Q6 | - | 結論と未検証のこと | R12-001〜R12-011 | planned | RS12_report.md | - | 既存の report.md は変えない |
