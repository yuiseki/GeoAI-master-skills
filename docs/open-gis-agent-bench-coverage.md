# open-gis-agent-bench と汎用スキルの対応 (開発者向け)

将来、エージェントの評価を担当する開発者のための資料。分析中のエージェントが読む SKILL.md と reference には、この表を置かない。ベンチマークの課題名や答えを、スキルとテストの中に持ち込まないためである。

- 参照したベンチマーク: [buschbrian/open-gis-agent-bench](https://github.com/buschbrian/open-gis-agent-bench) の `b9cf2278daec5564dbdca2fc930c0d9078b8ac3a` (2026-12-03 に取得)
- 読んだのは `tasks/*/PROMPT.md` (16 課題) だけ。`groundtruth/` と `results/` の答えは読んでおらず、期待値にも使っていない。テストは、独立した合成データと、別の地域 (日本) の実データで書く。
- このベンチマークは、足りない能力を見つける参考に使った。ベンチマークを流すこと、採点すること、ローカル LLM の能力を測ることは、この作業に含めない。スキルを足したことは、エージェントの点が上がったことを意味しない。

## 監査の結果と計画 (G-00、2026-12-03)

課題ごとに、要る汎用の能力と、監査の時点で既にあったもの、足すものを並べる。「既存」の欄は、その時点のスクリプトの機能。

| 課題 | 要る汎用の能力 | 既存 (監査の時点) | 足すもの |
|---|---|---|---|
| 00 区域ごとの点の数 | 点のポリゴンへの割り当て、0 件の区域を残す、境界上の点の規則 | `spatial-data-integration/scripts/assign_points.py` (経緯度だけ、最寄りへの寄せあり、区域ごとの集計なし) | G-01 点の割り当てと区域ごとの件数 (全区域、区域外の数、境界の規則) |
| 01 区域ごとの点と、どの区域にも入らない点 | 同上、外側の区域 (郡) の中で市区町村の外、郡の外を数えない | 同上 | G-01 (残りの区域の行、外の点の数) |
| 02 地元の住所点で位置を付ける | 住所の正規化、構成要素への分解、照合の規則、一致と曖昧の区別、指定 CRS の出力 | 無し | G-02 ローカルの住所照合 (住所体系ごとの規則ファイル) |
| 03 条件で選んだ点の区域ごとの数 | 属性の条件で選ぶ、点の割り当て、0 件の区域 | G-01 と同じ | G-01 (選ぶ条件の記録) |
| 04 区域の中の所有者ごとの面積 | Clip、Dissolve、属性ごとの面積、面積の単位 (エーカー) | 無し (面積の集計は raster だけ) | G-01 clip と属性ごとの面積 |
| 05 線から一定距離の中の区画 | 重心の内外判定、Geometry 間の最短距離、距離の単位 (フィート) | 無し | G-01 距離による抽出 |
| 06 区域のうち公園から半マイル以内の割合 | Buffer の和 (重なりを二重に数えない)、被覆の割合 | 無し | G-01 被覆の割合 |
| 07 区域ごとの急傾斜の割合 | 経緯度の DEM の再投影、傾斜角 (度) と傾斜率 (%) の区別、画素の中心の規則 | `raster-data-integration/scripts/aggregate_raster.py` (区域の集計、中心の規則) | G-03 傾斜と条件を満たす面積の割合 |
| 08 観測所の流域と面積 | 窪地を埋めた D8、流出点の寄せ (半径内の最大の集水面積)、流域のポリゴン | `terrain-hydrology/scripts/hydro.py` (寄せは下限以上の最寄りだけ、ポリゴンなし) | G-05 寄せ方の選択、流域のマスクとポリゴン |
| 09 山頂からの可視領域 | 観測点の近傍の最高セル、観測者の高さ、半径、曲率と屈折、可視のポリゴンと面積 | 無し | G-04 可視領域 |
| 10 平均最近隣距離 | ANN (観測と期待の平均、比、z)、範囲の面積、重なる点 | `point-pattern-analysis` (Ripley の K と基準の分布の比較だけ) | G-06 ANN |
| 11 区域の密度の Moran's I | Queen の隣接、行の標準化、正規性の仮定の z | `spatial-autocorrelation` (距離の k 近傍と置換の検定、隣接は `contiguity.py` で組だけ) | G-07 隣接の重みで解析的な検定 |
| 12 公園ごとの NDVI の平均 | 反射率、SCL のマスク、区域ごとの平均、有効画素の数の条件 | `remote-sensing-comparability` (反射率、マスク、指標) | G-09 有効画素の条件つきの区域の集計 |
| 13 森林から開発地への変化の面積 | 2 時点の分類の遷移、クラスのまとめ、面積 | 無し | G-08 土地被覆の遷移 |
| 21 焼損度の区分ごとの面積 | dNBR (符号、尺度、帯、時点)、明示した閾値の分類、区域の面積、使う撮影の選択と比較可能性 | `remote-sensing-comparability` (比較の判定と NBR) | G-09 指標の差、閾値の分類、区域ごとの面積 |
| 22 流域面積、標高帯の面積、最長流路 | 流域、標高帯の面積の分布、最長流路の長さと起点 | `hydro.py` (面積だけ) | G-05 標高帯の分布、最長流路 |
| 23 誤った傾斜の計算の診断 | 水平の単位と鉛直の単位の食い違い、解像度、再標本化の診断 | `terrain-hydrology/references/pitfalls.md` (CRS の検査は流域だけ) | G-03 診断の手順と `diagnose` |

監査の表は、実装の前の記録として残す。実装の後の対応は次の節。

## 実装の後の対応 (G-01〜G-10、2026-12-03)

どの課題も、汎用のスクリプトの組み合わせで答えを作れる形にした。課題の名前やデータを前提にした分岐は、スクリプトにもテストにも無い。テストの期待値は、合成の既知解と、日本の実データ (国土数値情報、位置参照情報、AW3D30、Sentinel-2、ESA WorldCover) だけから作った。

| 課題 | スキルとスクリプト | 決める引数 (既定なし) | 気をつけること |
|---|---|---|---|
| 00 区域ごとの点の数 | spatial-data-integration `vector_ops.py count-points` | `--predicate contains\|covers`、境界の点が複数の区域に入るなら `--multiple` | 0 件の区域も行になる。区域の ID が重複すると止まる (島の多い多角形は先に dissolve) |
| 01 区域と残り | 同 `count-points --region 郡 --remainder-label UNINCORPORATED` | 同上 | 郡の外の点は数えず、報告に outside_region |
| 02 住所の照合 | address-geocoding `geocode_addresses.py` と `assets/rules-us-street.json` | 規則の住所点の列と `points.crs`、`--out-crs EPSG:26912` | 規則は課題の文の規則 (方角、種別、郵便番号) と同じ形。米国の実データでは確かめていない |
| 03 条件で選んだ点の数 | `count-points --where "dateclosed is null and onlineschool <> 'Y'"` | 同上 | NULL を含む条件の書き方 (DuckDB の SQL) |
| 04 区域の中の所有者ごとの面積 | `vector_ops.py area-by --clip 郡 --by agency` | `--area-unit acre\|us_survey_acre`、`--area-method`、`--overlaps` | 「US acres」がどちらのエーカーかは読み方の問題。両方を出せる |
| 05 断層から 500 ft 以内の区画 | `vector_ops.py select --inside 市 --inside-by centroid --near 断層 --within-distance 500 --distance-unit ft` | 距離の単位 (ft と us_survey_ft) | 経緯度の断層は `--work-crs` で投影する |
| 06 公園から半マイル以内の割合 | `vector_ops.py coverage --buffer 0.5 --distance-unit mi` | `--area-method` | バッファの和をとる。区域の外の公園も数える |
| 07 区域の急傾斜の割合 | terrain-hydrology `terrain.py diagnose`、`prepare` (経緯度の DEM を UTM 10 m に bilinear)、`zonal --threshold 30 --threshold-unit degree --comparison gt` | 再投影の CRS、解像度、方法、比べ方 | 経緯度のまま流すと止まる。画素の中心の規則 |
| 08 観測所の流域 | `hydro.py --snap-rule max-upstream-within-radius --snap-m 100 --catchment-dir` | 寄せ方 (課題の規則は半径の中の最大) | 経緯度の観測所は `--points-crs`。edge_cells で範囲の不足を見る |
| 09 山頂からの可視領域 | `viewshed.py --snap highest --snap-radius-m 50 --observer-height-m 1.75 --target-height-m 0 --max-distance-m 10000 --curvature none` | エンジン (`gdal` か `los`) | gdal_viewshed 3.9.2 は箱根の実データで見える面積を約 3 分の 1 に出した。両方で流して一致を見る |
| 10 平均最近隣距離 | point-pattern-analysis `ann.py --area-polygon 郡 --keep-inside --coincident keep` | 面積、同じ位置の点、距離 | ArcGIS の式と同じ。面積の決め方で z が大きく変わる |
| 11 密度の Moran's I | spatial-data-integration `count-points` と `area-by` で密度を作り、spatial-autocorrelation `moran_global.py --contiguity queen --standardization row` | 島の扱い | 0 件の区域も含める。正規性の z |
| 12 公園の NDVI の平均 | remote-sensing-comparability の quality_mask (SCL 4、5、7 を残す方針)、to_reflectance、spectral_indices、`zonal_summary.py stats --min-valid-pixels 10` | 方針、分母の許容値、最小の画素数 | 反射率への換算 (処理基準のオフセット) を確かめる |
| 13 森林から開発地への面積 | raster-data-integration `land_cover_transition.py --group forest=41,42,43 --group developed=21,22,23,24 --from-group forest --to-group developed --zones 郡` | 分類体系の版、面積の単位 | 2001 と 2021 の NLCD の版の扱い (根拠か対応表) |
| 21 焼損度の面積 | remote-sensing-comparability の比較、spectral_indices (NBR、B8A の構成)、`index_change.py --difference before_minus_after --scale 1000`、`classify_raster.py --thresholds assets/thresholds-dnbr-key-benson.json`、`zonal_summary.py classes` | 後の撮影の選択、近赤外の帯、符号、尺度 | 位置合わせの証拠が無ければ比較が abstain になり、差も出ない。証拠を作って回避しない |
| 22 流域面積、標高帯、最長流路 | `hydro.py --catchment-dir --band-width 100` | 寄せ方 | 最長流路は D8 のセルの中心を結ぶ線 |
| 23 誤った傾斜の診断 | `terrain.py diagnose` と references/terrain.md の切り分けの表 | なし | 度をメートルとして使う、度と % の取り違え、再標本化、解像度 |

### 成否の判別 (どのスクリプトも同じ形)

| 終了コード | 意味 |
|---|---|
| 0 | 出力を書いた |
| 1 | 中断。報告の JSON (`status: failed`、`errors`) に原因と直し方 |
| 2 | 引数の誤り (argparse)。足りない必須の引数の名前を出す |
| 3 | 書いたが有効な画素が無い (光学衛星の段) |
| 4 | 比較が pass でなく、合成や差を出さない (abstain) |

### まだ無いこと、確かめていないこと

- 米国の住所の規則は、合成の住所と usaddress との照合だけ。米国の郡の実際の住所点では確かめていない。
- gdal_viewshed 3.9.2 と自前の視線と Whitebox の食い違いの原因 (GDAL 側) は分けていない。
- 焼損度の閾値の表は 2 次の引用から写した参考で、較正していない。後の撮影の選び方は分析者が決める。
- ローカル LLM でこれらのスキルを使ったときの正答率は測っていない。スキルを足したことは、エージェントの能力が上がったことを示さない。評価は、課題と解答を凍結した別の作業で行う。
