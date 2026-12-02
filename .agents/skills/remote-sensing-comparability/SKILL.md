---
name: remote-sensing-comparability
description: 光学衛星画像 (Sentinel-2 L2A、Landsat 4〜9 Collection 2 Level-2 の地表面反射率の帯) の保存値を、地表面反射率として正しく読めるかを判断し、根拠を確かめた変換仕様で反射率に変換して、来歴を出力する。配信アセットごとの補正の状態 (原製品の DN、オフセットを引いた DN、反射率) と、値の保存の状態 (失われていないか) を分けて記録し、決められないときと値が失われているときは変換しない。今の版は反射率への変換まで。品質マスク、分光指標、画像どうしの比較可能性の判断はまだ無い。
---

# remote-sensing-comparability

このスキルが最後に答える問いは「光学衛星画像の値を正しく読めるか、複数の観測画像を比べてよいか」。今の版が答えるのは前半の、保存値を地表面反射率として正しく読めるか、まで。

同じ製品の同じ帯でも、配信元とアセットによって、保存値の意味が違う。原製品の DN のまま、配信元がオフセットを引いた DN、反射率に直した値がある。オフセットを引いたときに、暗い画素の値を切り詰めたアセットもある。撮影日、処理基準、コレクションの名前、STAC の `raster:bands`、配信元のフラグは、どれも単独では状態を決めない。

## 扱う範囲

扱うのは、Sentinel-2 L2A と、Landsat 4、5、7、8、9 の Collection 2 Level-2 の地表面反射率の帯の、1 つの帯の GeoTIFF を反射率に変換すること。メタデータを読み、状態を記録して確かめ、fill と NoData を除き、値を変換し、画素を数え、来歴を書く。

扱わないもの: Sentinel-2 L1C、Landsat Level-1、地表面温度、SAR、大気補正そのもの、雲や雲の影の品質マスク、再投影と再標本化と位置合わせ、センサーの間の調和、分光指標、画像の合成、変化の検出。データセットの事実 (配信元ごとの状態、帯の対応、QA のビット) は `dataset-discovery/references/` の `sentinel-2-l2a.md`、`landsat-c2-l2.md` と、配信元ごとのカード (`planetary-computer/`、`earth-search/`) にある。

変換の成功は、反射率への換算が正しいことだけを意味する。大気補正の品質、雲の除去、センサーの間の比較可能性、地表の真の反射率との一致、分光指標の安定、変化の検出の精度は保証しない。

| reference | 読むとき | 中身 |
|---|---|---|
| [reflectance](references/reflectance.md) | 変換仕様を書くとき、いつも (手順 3 の前) | 変換の式と前提、補正の状態と保存の状態の決め方、既知解、外部の実装との照合、実データの結果、適用できない条件 |

## 手順

1. 何を観測した製品かを確かめる。衛星、センサー、処理の段 (L2A、L2SP)、処理基準、原製品の ID (`s2:product_uri`、Landsat の製品 ID)。L1C、Level-1、地表面温度なら、このスキルでは変換しない。
2. 配信アセットを識別する。配信元、API の版、コレクション、item、アセット (同じ item の COG と JP2 は別のアセット)。状態はアセットごとに決める。
3. 保存値の単位と補正の状態を決める ([reflectance](references/reflectance.md))。製品のメタデータ (Sentinel-2 の MTD_MSIL2A.xml、Landsat の MTL) の係数、配信元のカードの実測、同じ原製品の状態の分かっているアセットとの画素の比較を突き合わせる。決まらなければ `unknown`、証拠が食い違えば `conflict` と書き、変換しない。
4. 値が失われていないかを決める。切り詰めの知られたアセット (配信元のカードに書いてある) は `clipped` で、変換しない。原製品の値を保つ別のアセットを使う。分からなければ `unknown` で、変換しない。
5. 変換仕様 (JSON) を書く。係数とその出どころ、状態の証拠、メタデータの食い違いと、それをどう解決したか ([assets/spec-example-sentinel2.json](assets/spec-example-sentinel2.json)、[assets/spec-example-landsat.json](assets/spec-example-landsat.json))。解決していない食い違いを残したまま書かない。
6. `scripts/to_reflectance.py` で変換する。仕様の整合 (係数が量子化の値とオフセット、MTL の係数から導けるか、帯の番号、処理基準、ファイルの型とタグ、格子) を確かめ、fill、NoData、有限でない値、GeoTIFF の中のマスクの帯の外、外部のマスクの外を除いてから変換する。DN の仕様の `fill_values` には製品の fill の 0 が要り、反射率の仕様には 0 を書かない (0 は有効な反射率)。外部のマスクは 1 つの帯で 0 と 1 だけ、欠けが無く、同じ格子のもの。

   ```sh
   uvx --with numpy --with rasterio python scripts/to_reflectance.py tmp/B04.tif --spec tmp/spec.json \
     --metadata tmp/MTD_MSIL2A.xml --out tmp/B04_reflectance.tif --provenance tmp/B04_reflectance.json
   ```

7. 来歴の JSON の画素の会計を読む。全画素 = 有効 + 無効。理由ごとの数は重なりを含む。負の反射率、0、1 を超える反射率の数。負の値と 1 を超える値は捨てず、問いに合わせて扱いを決める。
8. 来歴を成果物の隣に残す。`quality_mask_applied` は false。外部のマスクを当てたかと、その SHA-256 は `external_mask` に別に書く (品質マスクではない)。雲と影のマスク、画像どうしの比べは、この変換の後の別の段で、まだこのスキルに無い。

## スクリプト

| スクリプト | 入力 | 出力 |
|---|---|---|
| `to_reflectance.py` | 1 つの帯の GeoTIFF、変換仕様の JSON、任意で製品のメタデータと有効画素のマスク (同じ格子、0 と 1) | 反射率の GeoTIFF (float32、NoData は NaN、入力と同じ格子、尺度とオフセットのタグなし) と来歴の JSON |

出力と来歴のパスは、入力、仕様、メタデータ、マスクと同じファイル (リンクを含む) であってはならない。出力と来歴は一時ファイルに書き、来歴、出力の順に名前を変えるので、来歴の無い出力は残らない。失敗したときは前の出力と来歴の組を変えず、来歴に status failed と理由を書く (組が既にあれば隣の `*.failed.json` に書く)。

テストは次のとおり (scripts の中で流す)。

```sh
uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance.py
uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance_crosscheck.py
```

`GEOAI_REALDATA=1` のときだけ、固定した実際の item (Planetary Computer と Earth Search v1) を読むテストが流れる。

## 適用できない条件

- 状態の判定を自動ではしない。分析者が証拠を確かめて仕様に書き、スクリプトは整合を確かめるだけ。
- 切り詰めたアセットから近似の反射率は作らない。
- 1 つの帯ずつ。複数の帯の GeoTIFF は扱わない。
- 浮動小数の反射率のアセットは、単位と尺度を確かめた (`reflectance_units_verified`) 場合だけ恒等変換で通す。そうした配信形式は、まだ実データで確かめていない。
