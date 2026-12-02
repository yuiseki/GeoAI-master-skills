---
kind: dataset
id: sentinel-2-l2a
description: Copernicus Sentinel-2 の L2A (地表面反射率) の原製品の仕様。配信元をまたいで共通の事実 (DN から反射率への換算、処理基準と再処理、帯と解像度、SCL のクラス) と、配信のアセットの補正の状態を判断する規則。配信元ごとの事実は planetary-computer と earth-search のカードにある。
url: https://sentiwiki.copernicus.eu/web/s2-products
license: Copernicus Sentinel data の無償、無制限の利用の条件 (Sentinel Data Legal Notice。本文は未確認)。表示は「Contains modified Copernicus Sentinel data <年>」
formats:
- SAFE (JPEG 2000 の帯と XML のメタデータ)。配信元が COG に直したものもある
crs: MGRS タイルごとの UTM (WGS 84)
spatial_coverage: 全世界の陸と沿岸、MGRS の 109.8 km 四方のタイル
temporal_coverage: 2015-06-27 から (配信元の collection の extent)。衛星ごとの観測の開始と終わりは未確認 (54SUE では 2025-01 に Sentinel-2C の item がある)
as_of:
  checked: 2026-12-02
contents:
- 12 の分光帯の地表面反射率 (B10 は L2A に無い)
- SCL (シーン分類の 12 クラス)、AOT、WVP
- 製品、グラニュール、データストリップの XML メタデータ
tables:
- name: product
  read: 配信元のカード (planetary-computer/sentinel-2-l2a.md、earth-search/sentinel-2-l2a.md、earth-search/sentinel-2-c1-l2a.md) の STAC から引く
  grain: 1 つの原製品 (SAFE) の 1 つの MGRS タイル。同じ撮影でも処理の版が違えば別の製品
  rows: null
  id:
  - s2:product_uri
  columns:
  - name: s2:product_uri
    type: VARCHAR
    meaning: SAFE の名前。S2B_MSIL2A_20250131T012809_N0511_R074_T54SUE_20250131T050538.SAFE なら、衛星、撮影の日時、処理基準 (N0511)、相対軌道、タイル、処理の日時
  - name: s2:processing_baseline
    type: VARCHAR
    meaning: 処理基準。04.00 以上なら、原製品の値にオフセット (+1000) が入る
---

# Sentinel-2 L2A の原製品の仕様

配信元によらない事実をまとめる。2026-12-02 に公式の資料を読み、配信元の 3 つのコレクションの実際の値で確かめた (確かめた範囲は各節に書く)。配信元ごとの事実は [planetary-computer/sentinel-2-l2a](planetary-computer/sentinel-2-l2a.md)、[earth-search/sentinel-2-l2a](earth-search/sentinel-2-l2a.md)、[earth-search/sentinel-2-c1-l2a](earth-search/sentinel-2-c1-l2a.md) にある。

## 出典

| 資料 | 種類 | 読んだこと |
|---|---|---|
| [SentiWiki S2 Products](https://sentiwiki.copernicus.eu/web/s2-products) | 公式 | L1C と L2A の定義、換算の式、オフセットの理由、DN=0 |
| [SentiWiki S2 Processing](https://sentiwiki.copernicus.eu/web/s2-processing) | 公式 | PB 04.00 の開始日、Collection 1 の再処理の処理基準と期間、SCL のクラスの名前、PB 05.11 の変更 |
| [Sentinel-2 PSD 15.0 の告知](https://dataspace.copernicus.eu/news/2024-7-18-sentinel-2-product-specification-document-psd-version-150) (2024-07-18) | 公式 | PSD 15.0 の製品は PB 05.11。SCL のクラス 2 の名前の変更 |
| [PB 05.11 の配備の告知](https://dataspace.copernicus.eu/news/2024-7-19-deployment-sentinel-2-processing-baseline-version-0511-23-july) | 公式 | PB 05.11 の変更点 |
| PSD 14.9 (S2-PDGS-TAS-DI-PSD、2021-09、SentiWiki の添付) | 公式 | `BOA_ADD_OFFSET_VALUES_LIST` を足した箇所 (データストリップと利用者向けの L2A の製品のメタデータ)。オフセットは負の値で書く |
| [ESA STEP フォーラムの告知](https://forum.step.esa.int/t/info-introduction-of-additional-radiometric-offset-in-pb04-00-products/35431) (2022-03-25) | ESA の担当者 | RADIO_ADD_OFFSET は −1000 (L1C と L2A)。値は固定 |
| [SentiWiki S2 Mission](https://sentiwiki.copernicus.eu/web/s2-mission) | 公式 | 帯の等価波長と帯域幅 |

指定された PSD 15.0 の頁 (sentinels.copernicus.eu) は 404 で、PDF の置き場所 (sentinel.esa.int) には接続できなかった (2026-12-02)。PSD は 14.9 だけを読んだ。

## L1C と L2A

- L1C は大気の上端 (TOA) の反射率。L2A は大気補正した地表面反射率 (Surface Reflectance、SR)。SentiWiki は、かつての「Bottom of Atmosphere (BOA) reflectance」を SR と言い換えたと書いている。メタデータの要素名には BOA が残る。
- 処理の段の違う画像 (L1C と L2A) を、1 つの合成や時系列に入れない。

## DN から反射率へ

```
reflectance_i = (DN_i + BOA_ADD_OFFSET_i) / QUANTIFICATION_VALUE
```

- 仕様 (SentiWiki S2 Products) は、オフセットを帯ごとの定数 (band-dependent constant) とする。帯ごとの値は製品のメタデータの `General_Info/Product_Image_Characteristics` の `BOA_ADD_OFFSET_VALUES_LIST/BOA_ADD_OFFSET` (属性 `band_id`) にある。PSD 14.9 は、データストリップのメタデータ (`Image_Data_Info/Radiometric_Info`) にも同じ一覧を足したと書く。
- `QUANTIFICATION_VALUE` は同じ場所の `QUANTIFICATION_VALUES_LIST/BOA_QUANTIFICATION_VALUE`。AOT と WVP は別の値 (`AOT_QUANTIFICATION_VALUE`、`WVP_QUANTIFICATION_VALUE`)。
- `band_id` は 0 起算の番号で、`Spectral_Information` の `bandId` と `physicalBand` で帯の名前に直す。製品の XML では 0〜12 が B1、B2、B3、B4、B5、B6、B7、B8、B8A、B9、B10、B11、B12 (B10 を含む 13 帯。2026-12-02 に MTD_MSIL2A.xml で確かめた)。
- 読んだ製品 (54SUE の PB 04.00、05.00、05.10、05.11) では、13 帯の全てで BOA_ADD_OFFSET は −1000、BOA_QUANTIFICATION_VALUE は 10000 だった。PB 02.12 の製品の XML には `BOA_ADD_OFFSET_VALUES_LIST` が無かった。仕様は帯ごとに違う値を持てる設計で、全ての帯が同じ値だったのは、読んだ製品の事実にすぎない。換算では、値を帯ごとに読み、固定の −1000 を書き込まない。
- 処理基準 04.00 は 2022-01-25 から運用された (SentiWiki)。オフセットは、とても暗い面で起こりうる負の地表面反射率を表せるように入れた (L2A)。L1C では負の値の切り捨てを避けるためと書かれている。
- DN=0 は NoData (SentiWiki)。有効な DN の範囲は、頁の表記が崩れているが 1〜2^15−1 と読める (未確認)。オフセット −1000 なら、表せる反射率は約 −0.0999 から約 3.18。
- 反射率の値の物理の限界: 負の値は、大気補正の誤差などで暗い面 (水面、影) に出る値で、実在の負の反射ではない。1 を超える値も明るい面や鏡面の反射で出うる。負の値を黙って 0 に切ったり、除いたりせず、数を数えて扱いを決める。

## 再処理 (Collection 1)

- SentiWiki: 2015-07-04〜2021-12-31 の撮影を PB 05.00、2022-01-01〜2023-12-13 を PB 05.10 で再処理した。少数の製品は PB 05.11。PB 05.10 は 2023-12-13 から運用の版。PSD 15.0 の製品は PB 05.11 (2024-07 の告知)。PB 05.11 の配備の告知の頁は、本文に「23 July 2023」、日付の欄に 2024-07-19 とあり、年が食い違う。
- 再処理版の値にもオフセットが入る。2021 年の撮影でも、PB 05.00 の製品の XML には BOA_ADD_OFFSET −1000 があった (54SUE の 2021-02-06)。撮影日でオフセットの有無を決めない。
- 再処理は値も変える。同じ撮影 (54SUE の 2022-02-26) の PB 04.00 と 05.10 で、水面の B04 の DN の差の中央値は −11 (反射率で −0.0011)、林の B08 で反射率の RMSE 0.033 だった。原版と再処理版の差を、オフセットの検証に使わない。

## 帯と解像度

等価波長と帯域幅は SentiWiki S2 Mission の表 (Sentinel-2A。2B と 2C は数 nm 違う)。配信の解像度は、3 つのコレクションとも 2026-12-02 の item の `proj:shape` で確かめた。用途は一般的な使い方で、このリポジトリでは確かめていない。

| 帯 | 等価波長 (nm) | 帯域幅 (nm) | ネイティブの解像度 | 配信の解像度 | Planetary Computer | Earth Search `sentinel-2-l2a` | Earth Search `sentinel-2-c1-l2a` | 主な用途 |
|---|---:|---:|---|---|---|---|---|---|
| B1 | 442.7 | 21 | 60 m | 60 m | B01 | coastal | coastal | エアロゾル、沿岸 |
| B2 | 492.7 | 65 | 10 m | 10 m | B02 | blue | blue | 青、真色 |
| B3 | 559.9 | 35 | 10 m | 10 m | B03 | green | green | 緑、NDWI |
| B4 | 664.6 | 31 | 10 m | 10 m | B04 | red | red | 赤、NDVI |
| B5 | 704.1 | 15 | 20 m | 20 m | B05 | rededge1 | rededge1 | レッドエッジ |
| B6 | 740.5 | 13 | 20 m | 20 m | B06 | rededge2 | rededge2 | レッドエッジ |
| B7 | 782.8 | 19 | 20 m | 20 m | B07 | rededge3 | rededge3 | レッドエッジ |
| B8 | 832.8 | 118 | 10 m | 10 m | B08 | nir | nir | 近赤外、NDVI |
| B8A | 864.7 | 20 | 20 m | 20 m | B8A | nir08 | nir08 | 狭い近赤外 |
| B9 | 945.1 | 20 | 60 m | 60 m | B09 | nir09 | nir09 | 水蒸気 |
| B11 | 1613.7 | 89 | 20 m | 20 m | B11 | swir16 | swir16 | 短波赤外、雪、焼失 |
| B12 | 2202.4 | 180 | 20 m | 20 m | B12 | swir22 | swir22 | 短波赤外、焼失 |
| SCL | | | 20 m | 20 m | SCL | scl | scl | シーン分類 |

- B10 (1373.5 nm、巻雲) は L1C だけにあり、L2A には無い。
- Earth Search の `nir` は B8、`nir08` は B8A。名前の数字は波長でなく、取り違えやすい。
- 3 つのコレクションとも、分光の帯はネイティブの解像度でだけ配信している。原製品の SAFE には、10 m の帯を 20 m と 60 m に、20 m の帯を 60 m に作り直した版もあるが、これらのコレクションには無い。
- 20 m の帯を 10 m の格子に作り直しても、10 m の観測の情報は増えない。1 つの 20 m の画素の値が 4 つの 10 m の画素に写るだけで、指標や変化の検出の細かさは 20 m のまま。

## SCL のクラス

SentiWiki S2 Processing の分類の凡例 (表 3) の名前。Earth Engine のカタログの名前が違うものは括弧に書く。

| 値 | 名前 | 注意 |
|---:|---|---|
| 0 | NO_DATA | 撮影の範囲の外。帯の DN も 0 |
| 1 | SATURATED_OR_DEFECTIVE | 飽和か欠陥。欠けた計器のパケットの画素もここに入る (PB 05.09 の頃からの変更として SentiWiki に記載) |
| 2 | CAST_SHADOWS (旧 DARK_FEATURES。Earth Engine では Dark Area Pixels) | 下を参照 |
| 3 | CLOUD_SHADOWS | |
| 4 | VEGETATION | |
| 5 | NOT_VEGETATED | |
| 6 | WATER | |
| 7 | UNCLASSIFIED (Earth Engine では Clouds Low Probability / Unclassified) | 雲の確率の低い画素も入る |
| 8 | CLOUD_MEDIUM_PROBABILITY | |
| 9 | CLOUD_HIGH_PROBABILITY | |
| 10 | THIN_CIRRUS | |
| 11 | SNOW or ICE | |

クラス 2 について分かったことと、分からないこと:

- 名前の変更: PB 05.11 で DARK_FEATURES から CAST_SHADOW に名前を変えた。PSD 15.0 の告知は、計算は PB 04.00 から変わらず、名前だけを変えたと書く。名前の変更は分類の変更ではない。
- 分類の変更: SentiWiki は、PB 04.00 の機能として L2A のシーン分類の改善を挙げ、Sen2Cor 2.10 (PB 04.00 以上) から雲の影の検出に MSI の視差を使い、雲、雲の影、雪を膨らませると書く。地形の影の画素を cast shadows に分類するという記述もある。ただし、クラス 2 の定義の何が PB 04.00 でどう変わったかの具体の記述は、読んだ資料には無かった (未確認)。
- 実測: 同じ撮影 (54SUE の 2021-02-06) の原版 (PB 02.14) と再処理版 (PB 05.00) の SCL を原寸で数えると、NoData を除く画素に対するクラス 2 は 19.66% と 6.11%、クラス 5 は 31.54% と 52.47%、クラス 7 は 4.71% と 0.01% だった。撮影が同じなので、この差は処理の版による。PB 02.12 の Planetary Computer の版もクラス 2 が 19.80% だった。同じ規則 (たとえば 4〜7 を残す) でマスクしても、処理の版が違えば有効な画素の集合が系統的に変わる。

SCL の画像を縮小して読むときの注意は配信元のカードにある (Planetary Computer の overview は、SCL に無い値を作る)。

## 配信のアセットの補正の状態を判断する規則

配信元が値をどう変えたかは、配信元ごと、コレクションごと、さらに同じ item のアセットごとに違う (配信元のカードの実測)。後続の反射率の変換は、アセットごとに状態を 1 つに決め、決まらなければ変換しない。

| 状態 | 意味 | 換算 |
|---|---|---|
| `raw_dn` | 原製品の DN のまま | (DN + BOA_ADD_OFFSET_i) / QUANTIFICATION_VALUE。処理基準 04.00 未満で XML にオフセットが無ければ DN / QUANTIFICATION_VALUE |
| `offset_applied_dn` | 配信元がオフセットを引いた DN | DN / QUANTIFICATION_VALUE。0 以下の反射率が切り詰められていないかを確かめる |
| `reflectance` | 配信元が反射率に直した値 (浮動小数) | そのまま。単位と尺度を確かめる (この調査では見ていない) |
| `unknown` | 状態を決める証拠が足りない | 変換しない |
| `conflict` | メタデータと画素の値が食い違う | 変換しない。食い違いを記録する |

証拠の種類と、それぞれで言えること:

| 証拠 | 言えること | 言えないこと |
|---|---|---|
| 製品の XML の BOA_ADD_OFFSET と QUANTIFICATION_VALUE | 原製品の DN に当てる換算 | 配信のアセットが原製品の DN のままか |
| 配信元の公式の文書 | 配信元が意図した状態 | 個々の item がそのとおりか (Earth Search の `sentinel-2-l2a` は文書と値が食い違った) |
| `raster:bands` の offset、GeoTIFF の scale と offset | 書いた人が想定した換算 | 値がその状態か (Earth Search の `sentinel-2-l2a` は値を補正済みなのに −0.1 を持つ) |
| `earthsearch:boa_offset_applied` | 配信元が付けたフラグ | 値の状態 (false でも補正済みの item があった) |
| 同じ原製品 (`s2:product_uri` が一致) の別のアセットとの、同じ格子の画素の比較 | 差が 0 なら同じ状態、ちょうど 1000 (原製品の DN が 1001 を超える画素で) なら片方がオフセットを引いた | 両方が同じ誤りをしていないか。片方が原製品の DN であることは、別の証拠と組み合わせて言う |
| 負の反射率の割合、暗い水面の値 | 換算が状態と食い違う疑い (診断) | 正しい換算。暗い面は本当に 0 付近で、負の値も原製品で正当に出る |

判断の手順:

1. アセットごとに、製品の XML (同じ `s2:product_uri` のものなら、どの配信元の XML でもよい) からオフセットと量子化の値を読む。読めなければ `unknown`。
2. 配信元の文書、`raster:bands`、GeoTIFF のタグ、配信元のフラグを集め、どの状態を示すかを書く。
3. 同じ原製品の、状態の分かっているアセット (原製品の DN と確かめたもの) と、同じ格子の窓で画素を比べる。暗い面と明るい面を含む窓を使う。
4. 2 と 3 が一致すれば、その状態に決める。一致しなければ `conflict`。3 ができなければ、2 の証拠が全て同じ状態を示し、配信元のカードがそのコレクションで値との一致を確かめている場合だけ決め、それ以外は `unknown`。
5. `unknown` と `conflict` では変換しない。負の反射率の割合が多いことは、状態を変える理由にしない (診断として記録する)。

してはいけないこと: 撮影日だけで状態を決める。処理基準だけで配信のアセットの状態を決める。`raster:bands` の offset を無条件に当てる。`earthsearch:boa_offset_applied` を無条件に信じる。負の反射率が多いからと換算を自動で変える。

## 未確認

- 有効な DN の範囲と、飽和の値 (L2A)。
- クラス 2 の定義が PB 04.00 で具体的にどう変わったか。
- PSD 15.0 の本文 (取得できなかった)。
- Copernicus Sentinel Data Legal Notice の本文。
- 54SUE の外のタイル、高緯度、雪の多い場所での値と SCL。
