---
kind: dataset
id: landsat-c2-l2
description: USGS Landsat Collection 2 Level-2 (Landsat 4、5、7、8、9) の原製品の仕様。配信元によらない事実 (地表面反射率と地表面温度の DN からの換算、有効範囲の資料間の違い、センサーごとの帯、QA_PIXEL と QA_RADSAT と大気補正の QA のビット、既知の問題)。配信元ごとの事実は planetary-computer のカードにある。
url: https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products
license: Public Domain (USGS)。出典の表示は求められていないが、「Landsat data courtesy of the U.S. Geological Survey」と書く
formats:
- Cloud Optimized GeoTIFF (帯ごと)
- MTL (txt、xml、json)
crs: 撮影ごとの UTM (WGS 84)。極域は極ステレオ (未確認)
spatial_coverage: 全世界 (WRS-2 の path/row)
temporal_coverage: 1982-08-22 から (Planetary Computer の collection の extent)。衛星ごとの観測の期間は未確認
as_of:
  checked: 2026-12-02
contents:
- 地表面反射率 (SR。TM と ETM+ は帯 1〜5、7。OLI は帯 1〜7)
- 地表面温度 (ST。TM と ETM+ は帯 6、TIRS は帯 10) とその途中の値
- QA_PIXEL、QA_RADSAT、大気補正の QA (TM と ETM+ は SR_CLOUD_QA と SR_ATMOS_OPACITY、OLI は SR_QA_AEROSOL)、ST の不確かさ (ST_QA)
tables:
- name: product
  read: 配信元のカード (planetary-computer/landsat-c2-l2.md) の STAC から引く
  grain: 1 つの撮影 (WRS-2 の path/row × 撮影日) の 1 つの処理 (Level-2 の製品)
  rows: null
  id:
  - landsat_product_id
  columns:
  - name: landsat_product_id
    type: VARCHAR
    meaning: 製品の ID。LC09_L2SP_110036_20240912_20240913_02_T1 なら、センサー (C は OLI/TIRS、E は ETM+、T は TM)、衛星、処理の段 (L2SP か L2SR)、path と row、撮影日、処理日、Collection 02、Tier (T1、T2、RT)
---

# Landsat Collection 2 Level-2 の原製品の仕様

配信元によらない事実をまとめる。2026-12-02 に USGS の資料を読み、Planetary Computer の Landsat 5、7、8、9 の item で確かめた (配信と実測は [planetary-computer/landsat-c2-l2](planetary-computer/landsat-c2-l2.md))。

## 出典

| 資料 | 版、日付 | 読んだこと |
|---|---|---|
| [Landsat Collection 2 Level-2 Science Products](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products) | 2026-12-02 に閲覧 | SR と ST の尺度とオフセット、fill、型、有効範囲の表 (下の食い違い) |
| [How do I use a scale factor with Landsat Level-2 science products?](https://www.usgs.gov/faqs/how-do-i-use-a-scale-factor-landsat-level-2-science-products) | 2026-12-02 に閲覧 | 換算の式と計算の例、有効範囲 |
| LSDS-1618 Landsat 4-7 Collection 2 Level 2 Science Product Guide | v4.0、2021-09 | 帯の仕様 (表 5-1)、SR_CLOUD_QA (表 5-2〜5-4)、QA_PIXEL (表 5-5)、QA_RADSAT (表 5-7)、L2SP と L2SR、SR を作らない条件 |
| LSDS-1619 Landsat 8-9 Collection 2 Level 2 Science Product Guide | v6.0、2024-05 | 帯の仕様 (表 6-1)、QA_PIXEL (表 6-2)、QA_RADSAT (表 6-4)、SR_QA_AEROSOL (表 6-5〜6-7)、飽和の 2 つの形 |
| [Landsat Collection 2 Surface Reflectance](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-reflectance) | 2026-12-02 に閲覧 | LEDAPS と LaSRC の対象、SR を作らない帯、注意 |
| [Landsat Collection 2 Quality Assessment Bands](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands) | 2026-12-02 に閲覧 | QA_PIXEL (Landsat 8〜9 の表だけ)、QA_RADSAT |
| [Landsat Collection 2 Known Issues](https://www.usgs.gov/landsat-missions/landsat-collection-2-known-issues) | 2026-12-02 に閲覧 | Landsat 4〜7 の水の上の clear のビット、SR と ST の既知の問題 |
| [What are the band designations for the Landsat satellites?](https://www.usgs.gov/faqs/what-are-band-designations-landsat-satellites) | 2026-12-02 に閲覧 | センサーごとの帯の番号、波長、解像度 |

製品ガイドの PDF は、USGS の頁 (`usgs.gov/media/files/...`) が示す `d9-wret.s3.us-west-2.amazonaws.com` から取得した。Level-2 の Data Format Control Book は探していない (製品ガイドの表で足りた)。

## Collection 2 と Level-2

- Collection 2 は、Landsat のアーカイブの 2 回目の大きな再処理。地上の基準点の改善で位置の正確さが上がり、Level-2 の地表面反射率と地表面温度が加わった (USGS の Collection 2 の頁)。Collection 1 とは尺度も fill も違う (Collection 1 の SR は int16、尺度 0.0001、fill −9999)。混ぜない。
- 製品の ID の処理の段: L2SP は SR と ST の両方を作った製品、L2SR は ST を作れなかった製品 (製品ガイドの 5 章と 6 章)。
- Tier: T1、T2、RT (Real-Time)。USGS の Collection 2 の頁は、Tier を Level-1 の在庫の構造と書き、幾何の精度の基準は Level-1 の資料を指す。基準の数値はこの調査では確かめていない (未確認)。
- SR のアルゴリズム: Landsat 4〜7 は LEDAPS、8〜9 は LaSRC。Surface Reflectance の頁は LEDAPS 3.4.0 と LaSRC 1.5.0 と書くが、2024-09 の Landsat 8 と 9 の製品の MTL は LaSRC_1.6.0 だった (2020 年に処理した Landsat 5 と 7 の製品は LEDAPS_3.4.0)。版は MTL の `LEVEL2_PROCESSING_RECORD` で確かめる。
- SR は、太陽天頂角が 76 度を超える撮影では作られない (LSDS-1618 の 3 章)。
- Landsat 7 の SLC-off: 走査線補正器 (SLC) の故障の後の撮影は、走査線の間が欠ける (製品では fill)。LSDS-1618 は SLC-off の製品に触れている。MTL の `IMAGE_ATTRIBUTES/SENSOR_MODE_SLC` が OFF。2008-05-27 の撮影の 1.2 km 四方の窓 3 つで、17〜30% の画素が fill だった。故障の日付は資料で確かめていない (未確認)。

## 帯と解像度

波長は USGS の FAQ の表 (µm)。地表面反射率は 30 m で配信される。熱赤外は観測の解像度 (TM 120 m、ETM+ 60 m、TIRS 100 m) から 30 m に作り直されている。30 m の格子に載っていても、熱赤外の 1 画素が 30 m の観測の情報を持つわけではない。

| 共通の名前 (Planetary Computer のアセット) | TM (Landsat 4、5) | ETM+ (Landsat 7) | OLI/TIRS (Landsat 8、9) | 地表面反射率か |
|---|---|---|---|---|
| coastal | 無い | 無い | 帯 1、0.43〜0.45 | はい (OLI だけ) |
| blue | 帯 1、0.45〜0.52 | 帯 1、0.45〜0.52 | 帯 2、0.45〜0.51 | はい |
| green | 帯 2、0.52〜0.60 | 帯 2、0.52〜0.60 | 帯 3、0.53〜0.59 | はい |
| red | 帯 3、0.63〜0.69 | 帯 3、0.63〜0.69 | 帯 4、0.64〜0.67 | はい |
| nir08 | 帯 4、0.76〜0.90 | 帯 4、0.77〜0.90 | 帯 5、0.85〜0.88 | はい |
| swir16 | 帯 5、1.55〜1.75 | 帯 5、1.55〜1.75 | 帯 6、1.57〜1.65 | はい |
| swir22 | 帯 7、2.08〜2.35 | 帯 7、2.09〜2.35 | 帯 7、2.11〜2.29 | はい |
| lwir (TM と ETM+) / lwir11 (TIRS) | 帯 6、10.40〜12.50 (120 m) | 帯 6、10.40〜12.50 (60 m) | 帯 10、10.6〜11.19 (100 m) | いいえ。地表面温度 (ST) |
| (配信されない) | | 帯 8 パンクロマチック (15 m) | 帯 8 パンクロマチック (15 m)、帯 9 cirrus、帯 11 TIRS 2 | Level-2 には無い |

- 同じ名前でも帯の番号はセンサーで違う。「帯 4 と帯 3 で NDVI」は TM と ETM+ の書き方で、OLI では帯 5 と帯 4。番号でなく名前で選ぶ。
- Planetary Computer の `lwir11` は、TIRS の帯 11 ではなく帯 10 (アセットの `eo:bands` が `TIRS_B10`)。名前の 11 は波長から来ていると読める (推測)。
- 帯 8 (パンクロマチック) と OLI の帯 9 (cirrus) は、TOA 反射率にも SR にも処理されない (Surface Reflectance の頁)。同じ頁の表には TOA の帯に 9 を含める行があり、頁の中で食い違う。Level-2 の製品の帯には無いことを、Planetary Computer の item で確かめた。
- センサーで分光の応答が違う (たとえば近赤外は TM 0.76〜0.90、OLI 0.85〜0.88)。尺度とオフセットが同じでも、センサーの違う反射率と指標は、そのまま比べられない。調和の方法は扱っていない。

## DN からの換算

```
reflectance = DN × 0.0000275 − 0.2
temperature_kelvin = DN × 0.00341802 + 149.0
```

- 尺度を掛けてからオフセットを足す (FAQ)。FAQ の例: DN 18,639 は反射率 0.313、DN 44,947 は 302.6 K。
- MTL の `LEVEL2_SURFACE_REFLECTANCE_PARAMETERS` に帯ごとの `REFLECTANCE_MULT_BAND_n` と `REFLECTANCE_ADD_BAND_n` があり、読んだ 4 つの製品 (Landsat 5、7、8、9) では全ての帯で 2.75e-05 と −0.2 だった。温度は `TEMPERATURE_MULT_BAND_ST_B10` (または `_B6`) と `TEMPERATURE_ADD_BAND_...` で 0.00341802 と 149.0。
- 保存の型は uint16。fill は 0 (SR と ST)。QA_PIXEL の fill は値 1 (fill のビット)。fill を換算してから観測として使わない (fill の 0 は反射率 −0.2 になり、NDVI では 0 になる。テストの例)。
- 尺度だけを当てると、反射率が 0.2 高くなる。正規化差の指標では、尺度は分子と分母で消えるが、オフセットは消えない。合成の例 (赤 DN 10000、近赤外 DN 20000) で、DN のままと尺度だけの NDVI は 1/3、尺度とオフセットを当てると 11/17 (調査スクリプトのテスト)。実データでは、尺度だけの NDVI は DN のままの NDVI と全ての画素で一致し、オフセットを当てると陸の窓の中央値が 0.05〜0.66 上がった (配信元のカードの実測)。

## 有効範囲の資料の食い違い

| 資料 | 地表面反射率 | 地表面温度 |
|---|---|---|
| 製品ガイド (LSDS-1618 表 5-1、LSDS-1619 表 6-1) | Range 1〜65535、Valid Range 7273〜43636 | Range 1〜65535、Valid Range 293〜61440 |
| FAQ | Valid range 7273〜43636 | Valid range 293〜65535 |
| Level-2 Science Products の頁 | Valid Range 1〜65455 | Valid Range 1〜65535 |
| 製品の MTL (読んだ 4 つの製品) | QUANTIZE_CAL 1〜65535、REFLECTANCE 最小 −0.199972、最大 1.602213 | QUANTIZE_CAL 1〜65535、149.003418〜372.999941 K |

読み方:

- 7273〜43636 は、換算すると反射率 0.0000075〜1.0000 で、物理的な 0〜1 に当たる。製品ガイドの Range 1〜65535 は、符号化できる範囲 (反射率 −0.19997〜1.6022) で、MTL の量子化の範囲と一致する。製品にはこの外側の値 (負の反射率、1 を超える反射率) が実際に入っている。
- Level-2 の頁の 1〜65455 は、どの資料とも合わない。65535 の書き誤りかもしれないが、確かめていない (未解決)。
- 地表面温度の 293〜61440 (製品ガイド) と 293〜65535 (FAQ) の上端の違いも未解決。DN 293 は 150.0 K、61440 は 359.0 K、65535 は 373.0 K。
- 範囲の外の値の扱いは決めない。実データでは、琵琶湖の水面の窓 (QA で有効な 1,600 画素) で、赤の 1,260 画素と近赤外の 1,586 画素が 7273 未満 (反射率が負) だった。雲の上では 43636 を超える画素があった。7273〜43636 の外を一律に除くと、暗い水面の多くを失う。負の値と 1 を超える値は、数を数えて、問いに合わせて扱いを決める。
- 飽和は QA_RADSAT で見る。Landsat 8〜9 では、飽和した画素は 65535 になるか、低い値に回り込む (oversaturation。QA_RADSAT には飽和だけが立つ。LSDS-1619 6.1.2)。65535 の画素は、Landsat 7 の大阪の窓の SWIR で 1 画素あった。

## QA_PIXEL

| ビット | Landsat 4〜7 (LSDS-1618 表 5-5) | Landsat 8〜9 (LSDS-1619 表 6-2) |
|---|---|---|
| 0 | fill | fill |
| 1 | dilated cloud | dilated cloud |
| 2 | 使わない | cirrus (高い確信度) |
| 3 | cloud (高い確信度) | cloud (高い確信度) |
| 4 | cloud shadow (高い確信度) | cloud shadow (高い確信度) |
| 5 | snow (高い確信度) | snow (高い確信度) |
| 6 | clear (cloud と dilated cloud が立っていない) | clear (同じ) |
| 7 | water | water |
| 8〜9 | cloud confidence (00 なし、01 low、10 medium、11 high) | 同じ |
| 10〜11 | cloud shadow confidence (00 なし、01 low、10 reserved、11 high) | 同じ |
| 12〜13 | snow/ice confidence (同上) | 同じ |
| 14〜15 | 使わない | cirrus confidence (同上) |

- 製品ガイドの QA_PIXEL の有効な値の範囲は、Landsat 4〜7 で 5440〜16382、8〜9 で 21824〜65534。fill は値 1。
- clear のビットは、雲の影、雪、飽和を含む。clear だけでは有効な画素にならない。京都の窓 (Landsat 9) では、clear のビットが 1,569 画素なのに、雲の影を除くと有効な画素は 1,130 だった。
- Landsat 4〜7 の水の上の clear のビットには既知の問題があり、USGS は clear のビットだけに頼らず、dilated cloud (ビット 1) と cloud (ビット 3) が立っていないことを確かめるよう勧める (Known Issues、2021-02 に確認、2020-12-01 以降に取得したデータ)。Landsat 8 は影響を受けない。
- USGS の Quality Assessment Bands の頁は Landsat 8〜9 の表だけを載せる。Landsat 4〜7 のビットは製品ガイドで確かめた。

## QA_RADSAT

| ビット | Landsat 4、5 (TM) | Landsat 7 (ETM+) | Landsat 8、9 (OLI/TIRS) |
|---|---|---|---|
| 0〜4 | 帯 1〜5 の飽和 | 帯 1〜5 の飽和 | 帯 1〜5 の飽和 |
| 5 | 帯 6 の飽和 | 帯 6L の飽和 | 帯 6 の飽和 |
| 6 | 帯 7 の飽和 | 帯 7 の飽和 | 帯 7 の飽和 |
| 7 | 使わない | 使わない | 使わない |
| 8 | 使わない | 帯 6H の飽和 | 帯 9 (cirrus) の飽和 |
| 9 | dropped pixel (検出器の値が無い) | dropped pixel | 使わない |
| 11 | 使わない | 使わない | terrain occlusion |

- ビットは帯の番号を指す。同じ共通の名前でも、TM と OLI ではビットが 1 つずれる (近赤外は TM でビット 3、OLI でビット 4)。
- 使う帯の飽和と、使わない帯の飽和を分けて数える。大阪の窓 (Landsat 7) では、使う帯 (赤、近赤外、SWIR1) の飽和が 3 画素、使わない帯の飽和が 4 画素だった。
- USGS の Quality Assessment Bands の頁の表は、terrain occlusion の行の値の説明が「飽和」のままになっている (頁の中の食い違い)。製品ガイドの表 6-4 は terrain occlusion と書く。
- 製品ガイドの QA_RADSAT の有効な値の範囲は 0〜3829。

## 大気補正の QA

- Landsat 4〜7 の SR_CLOUD_QA (LEDAPS、LSDS-1618 表 5-2): ビット 0 DDV (dark dense vegetation)、1 cloud、2 cloud shadow、3 adjacent to cloud、4 snow、5 water、6〜7 使わない。SR_ATMOS_OPACITY (int16、尺度 0.001) は、0.1 未満が澄んだ、0.1〜0.3 が平均、0.3 を超えると霞 (製品ガイド 5.1.2)。Known Issues には、Landsat 4〜7 の大気の不透明度の帯が全て覆われている例が載っている。
- Landsat 8〜9 の SR_QA_AEROSOL (LaSRC、uint8、LSDS-1619 表 6-5): ビット 0 fill、1 valid aerosol retrieval、2 water、3〜4 使わない、5 interpolated aerosol、6〜7 aerosol level (00 climatology、01 low、10 medium、11 high)。製品ガイドは、エアロゾルが high の画素を使わないよう勧める。Known Issues は、無効なエアロゾルの推定と高いエアロゾルの画素は SR の不確かさが大きいとする。
- これらのビットを使ったマスクの効き方は、この調査では測っていない。

## 既知の問題 (Known Issues の頁、2026-12-02)

- Landsat 8、9 の SR: 明るい雪や氷、雲の近くでエアロゾルの推定が失敗し、過補正になる。雪と氷の上で反射率が 1 を超える (短い波長の帯ほど)。水の上に暗い尾を引く (Landsat 8)。雲の縁と影に NoData の画素が出る。
- Landsat 4〜7 の SR: 大気の不透明度の帯が全て覆われる例。Landsat 7 の 2021-05-18〜08-10 の南緯 30〜50 度で、オゾンの入力の誤り (64 撮影、再処理済みと記載)。
- ST: ASTER GED の放射率の欠けによる穴、小さい対象の上のブロック状の乱れ、植生の補正の誤り。
- QA_RADSAT についての既知の問題の記載は無かった。

## 未確認

- Tier の幾何の精度の基準。
- Level-2 の頁の 1〜65455 と、地表面温度の有効範囲の上端の違いの理由。
- 衛星ごとの観測の期間と、Landsat 7 の SLC の故障の日付。
- Landsat 4〜7 の水の上の clear のビットの問題が、どの値の組で起きるか (この調査の窓では見ていない)。
- 大気補正の QA を使ったマスクの効き方。
- 極域の CRS。
