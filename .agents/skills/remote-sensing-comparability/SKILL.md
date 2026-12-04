---
name: remote-sensing-comparability
description: 光学衛星画像 (Sentinel-2 L2A、Landsat 4〜9 Collection 2 Level-2 の地表面反射率の帯) の保存値を、地表面反射率として正しく読めるかを判断し、根拠を確かめた変換仕様で反射率に変換して、来歴を出力する。配信アセットごとの補正の状態 (原製品の DN、オフセットを引いた DN、反射率) と、値の保存の状態 (失われていないか) を分けて記録し、決められないときと値が失われているときは変換しない。Sentinel-2 の SCL と Landsat の QA_PIXEL、QA_RADSAT を解読して、雲、雲の影、飽和、欠けを理由ごとに数えた有効画素のマスクを作り、変換に接続する。変換とマスクを済ませた 2 つの観測 (同じ原製品の別の配信元、同じ撮影の原版と再処理版、日時の違う撮影) を比べてよいかを、来歴、放射量、センサー、処理基準、格子、位置合わせの証拠、時間と太陽の角度、マスクの規則で pass、fail、abstain に判定し、共通の有効画素を数えたマスクを出す。変換とマスクを済ませた 1 つの観測の帯から、正規化差の分光指標 (NDVI、McFeeters の NDWI、MNDWI、NDBI、NDMI、NBR) を、帯の役割、同じ原製品、マスクの規則、格子 (10 m の帯は 20 m へ面積平均)、分析者が根拠を書いた分母の許容値を確かめて計算し、画素の会計と値域の診断を来歴に出す。同じ衛星、センサー、処理系の 3 つ以上の観測を、撮影の重複と期間と全ての組の時間の比較 (pass のときだけ) を確かめて、画素ごとの時間方向の中央値に合成し、画素ごとの有効な観測の数、最初と最後の観測、時間差、来歴を出す。同じ格子の 2 つの観測の地物の相対的な位置のずれ (平行移動) を、空間的に散らばった測定窓のマスクつきの正規化相互相関で測り、窓ごとの採用と除外、大域の変位と散らばり、検証した精度で pass、fail、abstain を出し、比較の位置合わせの証拠として SHA-256 と役割で結び付ける (画像は補正しない)。2 つの観測の比較が pass (位置合わせは帯ごとの実測か宣言かを区別して記録) のときだけ、manifest、共通有効マスク、AOI、帯の役割と番号を照合して指標の差 (dNDVI、dNBR) を符号と尺度を明示して出し、AOI の外、比べられない画素、分母で除いた画素を分けて数える。差は SHA-256 で来歴に結び付けて出典つきの閾値の表 (Key と Benson の dNBR など) で分類し、投影平面の画素の面積を、AOI、比べられる画素、変化、変化なし、未分類、観測不能に分けて出す。区域ごとのクラスの面積と有効画素の数を条件にした指標の統計を、区域の重なりを報告して出す。変化の検出 (差を地表の変化と判定すること) と面積の推定はしない。
---

# remote-sensing-comparability

このスキルが答える問いは「光学衛星画像の値を正しく読めるか、2 つの観測画像を比べてよいか」。保存値を地表面反射率として正しく読めるか、どの画素を観測として使えるか、2 つの観測のどの画素を、どの目的でなら比べてよいか、1 つの観測から分光指標を再現できる形で計算できるか、3 つ以上の観測から画素ごとの中央値をどの観測に基づくか分かる形で合成できるか、まで。差を測って地表の変化と読むことは扱わない。

同じ製品の同じ帯でも、配信元とアセットによって、保存値の意味が違う。原製品の DN のまま、配信元がオフセットを引いた DN、反射率に直した値がある。オフセットを引いたときに、暗い画素の値を切り詰めたアセットもある。撮影日、処理基準、コレクションの名前、STAC の `raster:bands`、配信元のフラグは、どれも単独では状態を決めない。

## すぐ使う

- 使う依頼: 光学衛星画像 (Sentinel-2 L2A、Landsat C2 L2) の値を反射率に直す、雲などの品質マスク、2 つの観測を比べてよいかの判定、1 つの観測の分光指標 (NDVI など)、3 つ以上の観測の中央値の合成、2 時点の指標の差 (dNBR、dNDVI)、閾値の分類と面積の会計 (未分類と観測不能を分ける)、閾値の感度、区域ごとの面積、区域ごとの指標の平均 (有効画素の数の条件つき)。同じ格子なのに地物がずれていないかの測定 (変化を見る前の位置合わせの検証、サブピクセルの精度の要求)。
- 使わない依頼: SAR、大気補正そのもの、雲の自前の検出、土地被覆の分類、変化の判定、画像の位置の補正 (再標本化)、回転や変形の位置合わせ、センサーの間の位置合わせ。
- 入力: 1 つの帯の GeoTIFF と、製品のメタデータ (MTD_MSIL2A.xml、MTD_TL.xml、MTL)、品質の帯 (SCL、QA_PIXEL)、各段の仕様の JSON。後の段は前の段の来歴の JSON を入力にする。
- 実行の順: quality_mask.py、to_reflectance.py、measure_registration.py (時間の比較の前)、compare_scenes.py、spectral_indices.py、index_change.py、classify_raster.py、zonal_summary.py (下の手順とスクリプトの表)。
- 必ず決める引数: 各段の仕様 (状態、方針、目的、許容、分母の許容値)。差なら符号と尺度 (`--difference`、`--scale`)、分類なら表と尺度 (`--thresholds`、`--value-scale`)、区域なら面積の単位か最小の有効画素の数。
- 出力: GeoTIFF (反射率と指標は float32、NoData は NaN) と、全ての入出力の SHA-256 を持つ来歴の JSON。
- 成否: 終了コード 0 で出力あり。3 は書いたが有効な画素が無い。4 は比較が pass でなく差を出さない (abstain)。1 は中断で、来歴の errors に理由。abstain を回避するために位置合わせの証拠を作らない。

## 扱う範囲

扱うのは、Sentinel-2 L2A と、Landsat 4、5、7、8、9 の Collection 2 Level-2 の地表面反射率の帯の、1 つの帯の GeoTIFF を反射率に変換すること。メタデータを読み、状態を記録して確かめ、fill と NoData を除き、値を変換し、画素を数え、来歴を書く。その前に、同じ原製品の品質の帯を解読し、1 つの撮影の有効画素のマスクを作る。その後に、2 つの観測の比較可能性を検査し、共通の有効画素のマスクを作る。1 つの観測の反射率の帯から、6 つの正規化差の分光指標を計算する。同じ衛星の 3 つ以上の観測から、画素ごとの時間方向の中央値を合成する。

扱わないもの: Sentinel-2 L1C、Landsat Level-1、地表面温度、SAR、大気補正そのもの、雲や影を自分で検出すること (製品の分類を読むだけ)、再投影と任意の再標本化、位置のずれの補正 (測定は平行移動だけ扱う)、BRDF の補正、センサーの間の調和、撮影の検索と選択、6 つ以外の指標 (EVI、SAVI など)、解像度の違う帯を集約した指標の時点間の差、中央値以外の合成 (medoid、最大の NDVI など) と指標の合成、時系列の平滑化と補間、変化の検出、面積の推定 (地図の画素の面積は出すが、分類の誤りを調整した面積は出さない)、等積の投影への再投影。データセットの事実 (配信元ごとの状態、帯の対応、QA のビット) は `dataset-discovery/references/` の `sentinel-2-l2a.md`、`landsat-c2-l2.md` と、配信元ごとのカード (`planetary-computer/`、`earth-search/`) にある。

変換の成功は、反射率への換算が正しいことだけを意味する。マスクの成功は、製品の品質の帯を正しく解読したことだけを意味し、雲や水を正しく分類したことは意味しない。比較の pass は、記録された証拠と分析者が書いた許容の範囲で、2 つの観測を画素ごとに比べてよいことだけを意味し、差が地表の変化であることは意味しない。指標の計算の成功は、確かめた入力から定義どおりに計算したことだけを意味し、NDVI が植生の量であることや、NDBI が市街地の分類であることは意味しない。合成の成功は、確かめた観測から定義どおりに中央値を計算したことだけを意味し、合成が特定の日時の観測であることや、期間の地表を代表することは意味しない。大気補正の品質、センサーの間の比較可能性、地表の真の反射率との一致、分光指標の安定、変化の検出の精度は保証しない。

| reference | 読むとき | 中身 |
|---|---|---|
| [reflectance](references/reflectance.md) | 変換仕様を書くとき、いつも (手順 3 の前) | 変換の式と前提、補正の状態と保存の状態の決め方、既知解、外部の実装との照合、実データの結果、適用できない条件 |
| [quality-masks](references/quality-masks.md) | 品質マスクを作るとき、いつも (手順 6 の前) | 旗の区分と方針、SCL と QA_PIXEL と QA_RADSAT の扱い、格子と再標本化、同じ原製品の確かめ、画素の会計、変換との接続、既知解、照合、実データの結果 |
| [comparability](references/comparability.md) | 2 つの観測を比べるとき、共通の有効画素を求めるとき、いつも (手順 11 の前) | 比較の目的、仕様と manifest、検査ごとの pass、fail、abstain の条件、共通の有効画素の会計、出力の結び付け、既知解、照合、実データの判定 |
| [spectral-indices](references/spectral-indices.md) | 分光指標を計算するとき、いつも (手順 13 の前) | 6 つの指標の定義と帯、入力の検査、格子と面積平均、分母の許容値の決め方、画素の会計と値域の診断、解釈の限界、既知解、DEA Tools と GDAL との照合、実データ (水面の分母の感度) |
| [temporal-compositing](references/temporal-compositing.md) | 3 つ以上の観測を合成するとき、画素ごとの観測の数を求めるとき、いつも (手順 14 の前) | 仕様、観測の採用条件 (撮影の日時、期間、重複、組ごとの比較の結び付け)、中央値の定義、最低回数、出力、画素の会計、合成の限界 (観測されていないスペクトル、指標との非可換)、メモリとブロック、既知解、xarray との照合、実データ (位置合わせの証拠が無く止まる) |
| [image-registration](references/image-registration.md) | 2 つの観測の位置のずれを測るとき、比較の位置合わせの証拠を作るとき、いつも (手順 10 の前) | 座標と符号の規約、測り方、窓を除く理由、主張する精度と検証の条件、判定の規則、測定窓に向かない所、比較への結び付け、既知解、合成での精度の検証、scikit-image との照合、実データ (原版と再処理版は 0.37 画素で fail、2025-01-31 と 02-10 は pass) |
| [index-change](references/index-change.md) | 2 時点の指標の差、閾値の分類、面積、区域の集計をするとき、いつも (手順 15〜17 の前) | 分析の流れと来歴の形、各段の検査と検査していないこと、差の検査 (manifest、共通有効マスク、AOI、帯の役割と番号、位置合わせの証拠の版)、画素の会計、符号と尺度、閾値の表の出典と限界 (Key と Benson)、SHA-256 の照合、面積の種類 (投影平面、地表、調整した面積)、区域の重なり、閾値の感度、通しの既知解、numpy と shapely との照合、変異のテスト、実データ (東京の dNDVI、大田区) |

## 手順

1. 何を観測した製品かを確かめる。衛星、センサー、処理の段 (L2A、L2SP)、処理基準、原製品の ID (`s2:product_uri`、Landsat の製品 ID)。L1C、Level-1、地表面温度なら、このスキルでは変換しない。
2. 配信アセットを識別する。配信元、API の版、コレクション、item、アセット (同じ item の COG と JP2 は別のアセット)。状態はアセットごとに決める。
3. 保存値の単位と補正の状態を決める ([reflectance](references/reflectance.md))。製品のメタデータ (Sentinel-2 の MTD_MSIL2A.xml、Landsat の MTL) の係数、配信元のカードの実測、同じ原製品の状態の分かっているアセットとの画素の比較を突き合わせる。決まらなければ `unknown`、証拠が食い違えば `conflict` と書き、変換しない。
4. 値が失われていないかを決める。切り詰めの知られたアセット (配信元のカードに書いてある) は `clipped` で、変換しない。原製品の値を保つ別のアセットを使う。分からなければ `unknown` で、変換しない。
5. 変換仕様 (JSON) を書く。係数とその出どころ、状態の証拠、メタデータの食い違いと、それをどう解決したか ([assets/spec-example-sentinel2.json](assets/spec-example-sentinel2.json)、[assets/spec-example-landsat.json](assets/spec-example-landsat.json))。解決していない食い違いを残したまま書かない。
6. 品質マスクを作る ([quality-masks](references/quality-masks.md))。対象の帯と同じ原製品の品質の帯 (Sentinel-2 は SCL、Landsat は QA_PIXEL と QA_RADSAT) を、製品 ID と根拠を書いた仕様で `scripts/quality_mask.py` に渡す ([assets/mask-spec-example-sentinel2.json](assets/mask-spec-example-sentinel2.json)、[assets/mask-spec-example-landsat.json](assets/mask-spec-example-landsat.json))。方針には、水、雪、暗い地表と未分類、雲、雲の影、巻雲、使う帯の飽和を、除くか残すかを問いに合わせて全て書く。欠けと飽和・欠陥は必ず除く。clear のビットだけで有効を決めない。大気補正の QA は記録だけで当てない。

   ```sh
   uvx --with numpy --with rasterio python scripts/quality_mask.py --spec tmp/mask_spec.json --qa scl=tmp/SCL.tif \
     --target tmp/B04.tif --metadata tmp/MTD_MSIL2A.xml --out tmp/B04_mask.tif --provenance tmp/B04_mask.json
   ```

   来歴の画素の会計を読む。全画素 = AOI の外 + AOI の中、AOI の中 = 有効 + 無効。理由ごとの数は重なりを含む。有効が 0 なら、その撮影はその範囲で分析できない。有効な割合のしきい値を一律に決めない。
7. `scripts/to_reflectance.py` で変換する。仕様の整合 (係数が量子化の値とオフセット、MTL の係数から導けるか、帯の番号、処理基準、ファイルの型とタグ、格子) を確かめ、fill、NoData、有限でない値、GeoTIFF の中のマスクの帯の外、外部のマスクの外を除いてから変換する。DN の仕様の `fill_values` には製品の fill の 0 が要り、反射率の仕様には 0 を書かない (0 は有効な反射率)。外部のマスクは 1 つの帯で 0 と 1 だけ、欠けが無く、同じ格子のもの。

   ```sh
   uvx --with numpy --with rasterio python scripts/to_reflectance.py tmp/B04.tif --spec tmp/spec.json \
     --metadata tmp/MTD_MSIL2A.xml --mask tmp/B04_mask.tif --mask-provenance tmp/B04_mask.json \
     --out tmp/B04_reflectance.tif --provenance tmp/B04_reflectance.json
   ```

   マスクの SHA-256、製品、格子、帯、根拠が来歴と合えば `quality_mask_applied: true`。合わなければ止まる。`--mask` だけのマスクは品質マスクとして扱わない。
8. 来歴の JSON の画素の会計を読む。QA で有効な数 (`quality_mask.valid_by_qa`) と、fill などを除いた後の有効な数は違いうる。全画素 = 有効 + 無効。理由ごとの数は重なりを含む。負の反射率、0、1 を超える反射率の数。負の値と 1 を超える値は捨てず、問いに合わせて扱いを決める。
9. 来歴を成果物の隣に残す (マスク、反射率のそれぞれ)。マスクは 1 つの撮影のもので、複数の撮影の共通の有効画素ではない。
10. 日時の違う 2 つの観測を画素ごとに比べるなら、先に位置のずれを測る ([image-registration](references/image-registration.md))。仕様 (JSON) に、目的、帯、基準 (before) と移動側 (after) の反射率と来歴と品質マスクの来歴、AOI、測定窓の大きさと間隔と選び方と安定した地物とみなす根拠 (測る前に決める)、方法 (サブピクセルの有無、探索半径)、採用の条件 (有効割合、テクスチャ、ピーク、曖昧さ、窓の数、象限、散らばり、許容を超える窓の割合) と許容を、根拠つきで書く ([assets/registration-spec-example.json](assets/registration-spec-example.json))。既定値は無い。

   ```sh
   uvx --with numpy --with rasterio python scripts/measure_registration.py --spec tmp/registration.json --out-dir tmp/reg
   ```

   変位は移動側 − 基準 (x は列で右が正、y は行で下が正)、補正量はその符号の反転。格子が同じことは、ずれが無い証拠ではない。変位の大きさも誤差の余裕もユークリッド距離で測る。pass には、中央値に余裕を足した大きさと、全ての採用した窓の大きさに窓の余裕 P を足したものが、許容に収まることが要る (中央値が 0 でも許容の外の窓があれば pass にしない)。P は合成での経験的な余裕 (放物線 0.2 画素、整数 0.9 画素) で、実画像の上限ではない。検証した条件 (窓 48 以上、有効割合 0.8 以上) の外と、許容が P より細かいときは abstain。窓が足りなければ abstain で、pass を出すために窓を選び直さない。比べる帯ごとに報告を作り、比較の仕様の `alignment.registration_reports` に path と SHA-256 で並べる。測っていない帯は `other_bands_rationale` (分析者の宣言) でしか通らず、測ったとは記録しない (`coverage`)。
11. 2 つの観測を比べるなら、比べてよいかを検査する ([comparability](references/comparability.md))。比較の仕様 (JSON) に、目的 (同じ原製品の配信元の違い、同じ撮影の処理の版の違い、日時の違う観測)、帯、AOI、観測ごとの反射率と来歴と品質マスクの来歴とメタデータ、許容とその根拠、位置合わせの証拠を書く ([assets/comparison-spec-example.json](assets/comparison-spec-example.json))。目的と AOI が無ければ止まる。許容の既定は無く、書かなければその検査は abstain。

   ```sh
   uvx --with numpy --with rasterio python scripts/compare_scenes.py compare --spec tmp/comparison.json --out-dir tmp/compare
   ```

   総合の判定は、目的が求める検査が全て pass のときだけ pass。fail と abstain を平均しない。scale と offset の違いだけで拒まず、同じことだけで認めない。センサー系列が違えば fail (調和していない)。処理基準や SR のアルゴリズムが違えば、時間の比較では fail。同じ格子でも、位置合わせの証拠が無ければ abstain。証拠は位置のずれの測定の報告 (帯ごと、`measured_registration_report`) か、分析者が書いたずれ (`declared_by_analyst`、測っていないと記録する)。`values.coverage` は全ての帯を実測 (`measured_all_bands`)、一部の帯が宣言 (`measured_with_declared_bands`)、宣言だけ (`declared_by_analyst`) を分ける。報告が別の画像、入れ替えた before と after、別の帯の番号、別の来歴、別の格子、同じ帯に 2 つなら止まり、報告が fail か abstain、未知の方法の版、別の AOI、緩い許容なら alignment も pass にならない。共通の有効画素は、各観測の全ての帯の変換の後の有効画素から求め、AOI の中を両方で有効、前だけ、後だけ、両方で無効に分けて数える。有効割合が同じでも、位置は重なるとは限らない。
12. 分析に使うのは、判定が pass のときの `common_valid_mask.tif` だけ。それ以外は `*.diagnostic.tif` で、分析に使わない。後の段の前に `compare_scenes.py verify` で、マスクと検査の結果が、使う反射率のファイルのものかを確かめる。
13. 1 つの観測から分光指標を計算するなら ([spectral-indices](references/spectral-indices.md))、指標の仕様 (JSON) に、指標 (NDVI、NDWI、MNDWI、NDBI、NDMI、NBR)、構成 (Sentinel-2 の近赤外を B8A にするなら別の構成)、帯の役割 (green、red、nir、swir1、swir2) ごとの反射率と来歴と品質マスクの来歴、AOI、分母の許容値とその根拠、解像度が違うときの集約の規則を書く ([assets/index-spec-example.json](assets/index-spec-example.json))。NDWI は McFeeters (緑と近赤外) の定義。NDMI は USGS の Landsat の定義 (近赤外と約 1.6 µm の SWIR1) で、Gao (1996) の NDWI (0.86 µm と 1.24 µm) とは厳密には同じではない。

   ```sh
   uvx --with numpy --with rasterio python scripts/spectral_indices.py --spec tmp/index.json --out-dir tmp/ndmi
   ```

   入力の検査 (変換の成功、SHA-256、同じ原製品、帯の名前と番号と役割、地表面反射率、lossless、変換済みの float32、品質マスクの適用と来歴、帯の間のマスクの規則) のどれかが通らなければ止まる。DN、別の撮影の帯、地表面温度、意味の分からない帯では止まり、反射率に尺度やオフセットをもう一度当てない。同じ格子の帯は再標本化しない。格子の CRS がメートルの投影座標系でなければ (経緯度、フィート、単位が分からない) 止まる。ネイティブの解像度が違えば、最も粗い解像度を出力の格子にし、細かい帯を入れ子の格子で面積平均してから指標を計算する (細かい画素が 1 つでも無効なら、その画素は無効)。暗黙の再標本化、再投影、半画素のずれの補正はしない。計算は float64 で、|A + B| が許容値以下の画素は無効にする。許容値の既定は無い。負の反射率を 0 にせず、指標を −1〜1 に切り詰めない。来歴の会計 (全画素 = AOI の外 + 中、中 = 有効 + 無効、無効 = 入力の欠け + 分母) と診断 (分母 0、許容値以下、負の分母、負の反射率、範囲の外の指標) を読む。有効が 0 なら analysable false。2 つの日付の指標を計算できたことは、比べてよい証拠にならない。比べるなら手順 10 の判定と、指標の定義、格子、集約、許容値、有効画素をそろえる。
14. 3 つ以上の観測を合成するなら ([temporal-compositing](references/temporal-compositing.md))、観測の一覧と期間 (UTC、開始を含み終了を含まない)、AOI、衛星とセンサー、帯、目的、最低有効観測回数とその根拠、メモリの予算を、合成の結果を見る前に仕様 (JSON) に書く ([assets/composite-spec-example.json](assets/composite-spec-example.json))。全ての組 (前と後) を手順 10 の時間の比較 (`temporal_surface_reflectance`) にかけ、結果を仕様に並べる。

   ```sh
   uvx --with numpy --with rasterio python scripts/temporal_composite.py --spec tmp/composite.json --out-dir tmp/composite_jan
   ```

   止まる条件: 観測が 3 つ未満、撮影の日時が製品のメタデータから読めない (STAC の datetime は使わない)、期間の外、同じ撮影の重複 (別の配信元の同じ製品、原版と再処理版。片方を黙って選ばない)、別の衛星、センサー、処理系、ネイティブの解像度の違う帯 (Sentinel-2 の 10 m と 20 m を混ぜない)、組ごとの再検査 (来歴、SHA-256、格子、マスクの規則) の不合格、比較の結果の目的、役割ごとのファイル、撮影の日時、帯、AOI の不一致 (SHA-256 の集合が同じでも役割が違えば止まる)。どれかの組の比較が fail か abstain (位置合わせの証拠が無いなど) なら合成しない。全ての組を求めるのは、この版の保守的な規則。各撮影で全ての帯が有効な画素だけをその撮影の有効画素とし、画素ごとに有効な観測を集めて帯ごとの中央値 (偶数なら真ん中の 2 つの平均) をとる。全ての撮影で有効な画素の共通集合に限らない。負の値と 1 を超える値は残し、無効を 0 にしない。最低回数に満たない画素は NaN。来歴の会計 (全画素 = AOI の外 + 中、中 = 0 回 + 最低回数未満 + 最低回数以上) と、観測の数、最初と最後の観測、時間差を読む。帯ごとの中央値は観測されていないスペクトルになりうるので、合成を特定の日時の観測とみなさない。合成から分光指標を計算すると、撮影ごとの指標の中央値とは一般に違う。合成の画像を手順 12 に渡さない。

15. 2 つの日付の指標の差を出すなら ([index-change](references/index-change.md))、同じ反射率の時間の比較が pass であることが前提。`index_change.py` に 2 つの指標の来歴と比較の結果、符号 (`--difference`) と尺度 (`--scale`) を渡す。来歴の種類と版、指標の定義と構成、実際のラスタの格子と型、manifest (無い、SHA-256 が違えば止まり、日時の無いまま進まない)、帯の役割ごとの反射率と来歴と品質マスクの来歴と帯の番号、原製品、撮影日時の順、AOI、共通有効マスク (分析用で、この比較の SHA-256 と格子と AOI のもの。診断用は使わない) を照合する。比較が pass でない、位置合わせの証拠が旧い検査か旧い方法の版なら abstain (終了コード 4) で差を出さない。差は AOI の中、共通有効マスクの中、両日で指標が有効な画素だけ。解像度の違う帯を集約した指標の差は扱わない。
16. 閾値で分類するなら、出典、適用する量 (指標、符号、尺度)、限界、クラスを書いた表を、閾値を見る前に決め、`classify_raster.py` に差の来歴と一緒に渡す。ラスタは来歴の SHA-256 と照合する (同じパスでも中身が変われば止まり、移しただけなら記録して通す)。閾値は有限で量の範囲の中、クラスは重ならず名前が一意。NoData (NaN、NoData の値、内部のマスク) は 255、表の隙間は未分類 0 で、別に数える。面積の会計は投影平面の画素の面積で、AOI、比べられる画素、変化、変化なし、未分類、観測不能を分ける。観測不能を変化なしとみなさない。地表の面積や分類の誤りを調整した面積の推定には、等積の確かめと確率標本の参照ラベルが要る (分類のラスタは NoData 255 をメタデータに持ち、そのまま面積の推定に渡せる)。Key と Benson の dNBR の表は NBR の前 − 後の焼損度の参考で、一般の地表の変化の分類に使わない。閾値の選び方の感度は、事前に決めた複数の表で同じ差を分類して面積の幅を記録する。幅は信頼区間ではなく、正解が無ければ最適な閾値を選んだとは言わない。
17. 区域ごとの面積や指標の平均は `zonal_summary.py` で出す。来歴 (classes なら classes.json と凡例の SHA-256 と NoData の値、stats なら指標か差の来歴) を渡し、最小の有効画素の数 (既定なし) を決める。区域は CRS、一意の ID、妥当な Polygon と MultiPolygon であること。画素は中心で区域に属する。区域が重なれば報告し、区域の面積を足して全体の面積にしない。セルの面積は affine の行列式。

## スクリプト

| スクリプト | 入力 | 出力 |
|---|---|---|
| `quality_mask.py` | マスク生成仕様の JSON、品質の帯の GeoTIFF、任意で対象の帯、製品のメタデータ、AOI (GeoJSON) | 有効画素のマスク (uint8、1 採用、0 除外、NoData なし、対象の格子) と来歴の JSON |
| `to_reflectance.py` | 1 つの帯の GeoTIFF、変換仕様の JSON、任意で製品のメタデータ、有効画素のマスク (同じ格子、0 と 1) とその来歴 | 反射率の GeoTIFF (float32、NoData は NaN、入力と同じ格子、尺度とオフセットのタグなし) と来歴の JSON |
| `compare_scenes.py` | 比較の仕様の JSON (2 つの観測の反射率、来歴、品質マスクの来歴、メタデータ、STAC の item、許容と証拠) | 観測ごとの manifest、検査の結果 (`comparability.json`)、共通の有効画素のマスク (uint8、1 両方で有効、0 除外、NoData なし) とその来歴。全ての入力と出力の SHA-256 |
| `spectral_indices.py` | 指標の仕様の JSON (指標、構成、帯の役割ごとの反射率と来歴と品質マスクの来歴、AOI、分母の許容値と根拠、集約の規則) | 指標 (float32、NoData は NaN、最も粗いネイティブの解像度の格子)、最終の有効画素のマスク (uint8、1 有効、0 除外、NoData なし)、来歴の JSON (定義と版、帯、原製品、入出力の SHA-256、マスクの方針、格子、集約、許容値、会計、値域の診断、版) |
| `temporal_composite.py` | 合成の仕様の JSON (目的、期間、AOI、衛星とセンサー、帯、観測ごとの反射率と来歴と品質マスクの来歴とメタデータ、全ての組の比較の結果、最低有効観測回数と根拠、方法、メモリの予算) | 帯ごとの中央値 (float32、NoData は NaN)、有効な観測の数、最初と最後の観測の番号 (uint16、0 は無し、65535 は AOI の外)、時間差の日数 (float32)、最低回数以上の画素のマスク (uint8)、来歴の JSON (観測の表、重複の検査、組ごとの判定、会計、観測の数と時間差の診断、メモリ、全ての入出力の SHA-256、版)。出力のディレクトリは新しく作り、既にあれば止まる |
| `measure_registration.py` | 位置のずれの仕様の JSON (2 つの観測の 1 つの帯の反射率と来歴、AOI、測定窓、方法、採用の条件、許容) | `registration_report.json` (入力の SHA-256 と原製品、規約、全ての窓、大域の変位と散らばり、精度とその根拠、判定と理由、未検証) と `windows.csv`。画像は書かない。出力のディレクトリは新しく作る |
| `index_change.py` | 2 つの指標の来歴 (spectral_index.json)、時間の比較の結果 (manifest と共通有効マスクを含む)、符号、尺度 | 指標の差 (float32、NaN) と来歴の JSON (定義、役割と帯ごとの SHA-256、日付と原製品、比較、manifest、位置合わせの証拠、共通有効マスク、AOI、格子、会計)。比較が pass でなければ書かない |
| `classify_raster.py` | 連続値のラスタ、閾値の表 (JSON)、値の尺度、ラスタの来歴 (差か指標) | クラスのラスタ (uint8、0 未分類、255 NoData をメタデータにも)、凡例の CSV、classes.json (表とその SHA-256、規則、数、入力と来歴と出力の SHA-256、格子、面積の会計) |
| `zonal_summary.py` | ラスタとその来歴、区域、最小の有効画素の数、凡例と面積の単位 (classes) | 区域ごとのクラスの投影平面の面積と有効割合か、指標の統計の CSV と報告の JSON (入力の SHA-256、区域の重なり) |

`quality_mask.py` と `to_reflectance.py` の出力と来歴のパスは、入力、仕様、メタデータ、マスクと同じファイル (リンクを含む) であってはならない。出力と来歴は一時ファイルに書き、来歴、出力の順に名前を変えるので、来歴の無い出力は残らない。失敗したときは前の出力と来歴の組を変えず、来歴に status failed と理由を書く (組が既にあれば隣の `*.failed.json` に書く)。

テストは次のとおり (scripts の中で流す)。

```sh
uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance.py
uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance_crosscheck.py
uvx --with numpy --with rasterio --with pytest pytest -q test_quality_mask.py
uvx --with numpy --with rasterio --with pytest pytest -q test_quality_mask_crosscheck.py
uvx --with numpy --with rasterio --with pytest pytest -q test_compare_scenes.py
uvx --with numpy --with rasterio --with shapely --with pytest pytest -q test_compare_scenes_crosscheck.py
uvx --with numpy --with rasterio --with pytest pytest -q test_spectral_indices.py
uvx --with numpy --with rasterio --with xarray --with dea-tools --with pytest pytest -q test_spectral_indices_crosscheck.py
uvx --with numpy --with rasterio --with pytest pytest -q test_temporal_composite.py
uvx --with numpy --with rasterio --with xarray --with pytest pytest -q test_temporal_composite_crosscheck.py
uvx --with numpy --with scipy --with rasterio --with pytest pytest -q test_measure_registration.py
uvx --with numpy --with scipy --with scikit-image --with rasterio --with pytest pytest -q -s test_measure_registration_crosscheck.py
uvx --with numpy --with rasterio --with pytest pytest -q test_index_change.py
uvx --with numpy --with rasterio --with pandas --with pyproj --with pytest pytest -q test_classify_raster.py
uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_zonal_summary.py
uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q -s test_index_change_crosscheck.py
uvx --with numpy --with scipy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_change_pipeline.py
uvx --with numpy --with scipy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q -s test_change_pipeline_crosscheck.py
```

`GEOAI_REALDATA=1` のときだけ、固定した実際の item (Planetary Computer と Earth Search v1) を読むテストが流れる。

## 適用できない条件

- 状態の判定を自動ではしない。分析者が証拠を確かめて仕様に書き、スクリプトは整合を確かめるだけ。
- 切り詰めたアセットから近似の反射率は作らない。
- 1 つの帯ずつ。複数の帯の GeoTIFF は扱わない。
- 浮動小数の反射率のアセットは、単位と尺度を確かめた (`reflectance_units_verified`) 場合だけ恒等変換で通す。そうした配信形式は、まだ実データで確かめていない。
- 品質の帯は、同じ CRS で、QA の画素が対象の画素の整数倍で入れ子になる格子にだけ、最近傍で写す。再投影、半画素のずれ、別の撮影や別の処理の版の QA では止まる。20 m の SCL を 10 m に写しても、品質の判定は 20 m のまま。
- 同じ撮影でも処理基準が違えば SCL の分類が変わる (原版と再処理版で、有効な画素が 15 ポイント違った例がある)。マスクはその製品にだけ使う。
- 比較の検査そのものは位置のずれを測らない。測るのは `measure_registration.py` で、平行移動だけ (回転、拡大縮小、局所の変形、センサーの間は扱わず、補正もしない)。サブピクセルの精度は合成の模様でだけ確かめた。BRDF、センサーの間の調和、処理系の違いは補正しない。太陽と観測の角度はタイルか撮影の平均。
- 比べるのは同じ格子の 2 つの観測だけ。格子が違えば fail で、共通のマスクも作らない。撮影の選び方は扱わない。
- 指標は 1 つの観測の 6 つの正規化差だけ。指標の合成は扱わない。混ぜる解像度は、同じ CRS で整数倍に入れ子になる格子だけ。欠けた細かい画素を除いた平均はしない。
- 分母の許容値は分析者が決める。量子化の幅、丸め、大気補正の不確かさ、目的から根拠を書く。水面のように両方の帯が暗い画素は、許容値を変えると残る画素も値域も大きく変わる (実データの感度は reference)。1 つの値を最適とは決めていない。
- 指標の値と土地被覆の一致は確かめていない。NDVI は植生の量ではなく、NDBI は市街地の分類ではない。
- 合成は、同じ衛星、センサー、処理系、ネイティブの解像度の 3 つ以上の観測で、全ての組の時間の比較が pass のときだけ。位置合わせの証拠が無ければ合成しない (実データの東京の 3 つの撮影も、ここで止まった)。共通の有効画素の無い組があっても止まる。中央値だけで、medoid などの方法は無い。最低回数は、合成の精度や期間の代表性を保証しない。観測の数は独立な撮影の数で、統計的に独立な標本の数ではない。ブロックの見積もりの外に、Python とライブラリと GDAL のデータセットの分がある (測った例は reference)。
- 指標の差は反射率の指標の差で、地表の特定の変化の証明ではない。季節、植生の状態、土壌水分、太陽の角度、残った雲や影、位置合わせの誤差、閾値の選び方で変わる。分類の面積は地図の画素の面積で、正解の無い実データでは地表の変化の正確さを確かめていない。
