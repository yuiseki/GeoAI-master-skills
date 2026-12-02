---
kind: dataset
id: earth-search-sentinel-2-l2a
description: Earth Search v1 の sentinel-2-l2a。Sentinel-2 L2A の原本の JPEG 2000 と、Element 84 が作った COG。全ての処理基準を含み、同じ撮影の原版と再処理版が並ぶ。COG の値は item によってオフセットを引いたものと引いていないものが混ざり、STAC の記述と食い違う item がある。
url: https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a
license: collection の license は proprietary で、link は Sentinel Data Legal Notice (本文は未確認。表示は「Contains modified Copernicus Sentinel data <年>」)
formats:
- Cloud Optimized GeoTIFF (帯ごと、uint16。SCL は uint8)
- JPEG 2000 (原本の帯。href は s3://)
- XML、JSON (グラニュールのメタデータ、tileInfo)
crs: 撮影ごとの UTM (MGRS タイルの帯。54SUE は EPSG:32654)
spatial_coverage: 全世界の陸と沿岸 (MGRS タイル)
temporal_coverage: 2015-06-27 から (collection の extent)
as_of:
  checked: 2026-12-02
contents:
- 12 の分光帯 (共通の名前 coastal、blue、green、red、rededge1〜3、nir、nir08、nir09、swir16、swir22)
- SCL、AOT、WVP、visual (COG と JPEG 2000 の両方)
tables:
- name: item
  read: POST https://earth-search.aws.element84.com/v1/search (collections = sentinel-2-l2a、query mgrs:grid_square など)
  grain: 1 つの原製品の 1 つの MGRS タイル。同じ日の別の製品は ID の末尾の数字 (_0、_1) で分かれる
  rows: null
  id:
  - id
  join_keys:
  - column: s2:product_uri
    type: VARCHAR
    meaning: 原製品の SAFE の名前。同じ原製品なら配信元が違っても一致する
    unique: true
    joins:
    - planetary-computer-sentinel-2-l2a:item.s2:product_uri
    - earth-search-sentinel-2-c1-l2a:item.s2:product_uri
  no_key:
  - name: sat:relative_orbit
    note: この item には無い (Planetary Computer にはある)。相対軌道は s2:product_uri の R074 の部分から読む
  columns:
  - name: earthsearch:boa_offset_applied
    type: BOOLEAN
    meaning: 配信元が付けたオフセットの適用のフラグ。値の状態と食い違う item がある (本文)
  - name: s2:processing_baseline
    type: VARCHAR
    meaning: 原製品の処理基準。COG の値の状態は示さない
---

# Sentinel-2 L2A、`sentinel-2-l2a` (Earth Search v1)

Earth Search v1 の、原本の JPEG 2000 と Element 84 の COG のコレクション。v2 の `sentinel-2-l2a` は別物 (v1 の `sentinel-2-c1-l2a` の後継) なので、API の版と一緒に書く ([README](README.md))。原製品の仕様と、補正の状態の判断の規則は [sentinel-2-l2a](../sentinel-2-l2a.md) にある。

2026-12-02 に、MGRS タイル 54SUE で確かめた。

## item とアセット

- item の ID は `S2B_54SUE_20250131_0_L2A` (衛星、タイル、撮影の日、同じ日の何番目の製品か)。2021 年の撮影には、原版 (`_0`、PB 02.14) と再処理版 (`_1`、PB 05.00) が並ぶ日がある (54SUE の 2021-01-02〜2021-02-21 の雲量 10% 未満の 7 日の全て)。
- `datetime` は Planetary Computer の同じ原製品の値と違った (01:37:24 と 01:28:09)。`s2:generation_time` (原製品の処理の日時) は同じだった。
- `sat:relative_orbit` が無い。`platform` は小文字 (`sentinel-2b`)。
- 帯のアセットは共通の名前 (`red` は B04、`nir` は B08、`nir08` は B8A)。対応は [sentinel-2-l2a](../sentinel-2-l2a.md) の帯の表にある。
- COG の帯の `raster:bands` は、PB 04.00 以上の item で scale 0.0001、offset −0.1、nodata 0。PB 02.14 の item は offset 0。GeoTIFF のファイルには scale も offset も無い (rasterio で 1.0 と 0.0)。NoData 0 は宣言されている。
- JPEG 2000 のアセット (`red-jp2` など) は、COG のアセットと同じ `raster:bands` を持つ。
- 製品メタデータ: `product_metadata` (s3://) を持つ item と持たない item があった。`granule_metadata` (HTTPS の XML) と `tileinfo_metadata` (JSON) はどちらにもあった。

## COG の値の状態 (実測)

同じ原製品 (`s2:product_uri` が一致) の、Earth Search の `sentinel-2-c1-l2a` の COG (原製品の DN のまま。[sentinel-2-c1-l2a](sentinel-2-c1-l2a.md)) と、B04、B08、B11 を同じ格子の窓で比べた。窓は EPSG:32654 の 400 m 四方で、水面 (395700, 3929100, 396100, 3929500)、林 (340620, 3944320, 341020, 3944720)、明るい舗装面 (389860, 3934160, 390260, 3934560)。

| item | 処理基準 | `boa_offset_applied` | `raster:bands` の offset | 値の状態 (画素の比較) | メタデータとの関係 |
|---|---|---|---|---|---|
| `S2B_54SUE_20250131_0_L2A` | 05.11 | true | −0.1 | オフセットを引いた DN (`offset_applied_dn`) | フラグとは合う。offset −0.1 は値と食い違う (当てると二重に引く) |
| `S2B_54SUE_20250210_0_L2A` | 05.11 | false | −0.1 | オフセットを引いた DN | フラグも offset も値と食い違う |
| `S2A_54SUE_20210206_1_L2A` | 05.00 | true | −0.1 | オフセットを引いた DN | フラグとは合う。offset は食い違う |
| `S2B_54SUE_20220226_0_L2A` | 04.00 | false | −0.1 | 原製品の DN と同じ高さ (参考。同じ原製品の比較相手が無い) | フラグとも offset とも合う |
| `S2A_54SUE_20210206_0_L2A` | 02.14 | false | 0 | オフセットの無い原製品の DN (参考) | 合う |

画素の比較の結果 (同じ原製品の 3 つの item、3 帯 × 3 窓の 27 通り):

- 原製品の DN が 1001 以上の画素では、例外なく `sentinel-2-c1-l2a` の値 − 1000 だった。両方が有効な画素は、10 m の帯で 1,600、20 m の帯で 400 で、片方だけ無効な画素は 0。
- 原製品の DN が 1000 以下の画素 (反射率が 0 以下) は、全て値 1 で保存されていた。NoData (0) ではなく有効な値として残り、元の値には戻せない。2025-02-10 の水面の B11 では 400 画素のうち 164、B08 では 1,600 のうち 82 がこれに当たった。
- `raster:bands` の offset −0.1 を当てると、水面の B04 の画素の 100% の反射率が負になった。2025-02-10 の item では、フラグ (false) を見て offset を当てても同じことが起きる。
- 2022-02-26 の `_0` (PB 04.00) の値は、Planetary Computer の同じ日の PB 04.00 の製品とほぼ同じ高さ (水面の B04 の DN の中央値 1,064 と 1,068) だった。ただし 2 つは処理の日時が違う別の原製品 (Earth Search は `..._20220226T040902`、Planetary Computer は `..._20220302T035813`) で、オフセットだけの差の検証にはならない。

同じ item の JPEG 2000 と COG (`S2B_54SUE_20250210_0_L2A` の `red-jp2` と `red`、水面と林の窓): JPEG 2000 は原製品の DN (水面の中央値 1,046、NoData の宣言なし)、COG はそれより 1000 小さく、林の 10 画素は 1 に切り詰められていた。2 つのアセットの `raster:bands` は同じ。同じ item の中でも、アセットごとに値の状態が違う。

## このコレクションの扱い

- `raster:bands` の offset と `earthsearch:boa_offset_applied` から値の状態を決めない。処理基準からも決めない。
- 値の状態は、同じ `s2:product_uri` の `sentinel-2-c1-l2a` か Planetary Computer の COG と、暗い面と明るい面を含む窓で比べて決める。比べられなければ `unknown` として変換しない ([sentinel-2-l2a](../sentinel-2-l2a.md) の判断の規則)。
- オフセットを引いた item では、反射率 0 以下が 0.0001 に切り詰められている。暗い水面や影の反射率、指標、変化の検出に使うなら、`sentinel-2-c1-l2a` か Planetary Computer の同じ原製品を使う。
- 時系列では、同じ撮影の `_0` と `_1` が両方入らないように、処理基準で 1 つに絞る。

## 再現

道具は `scripts/s2_radiometry_probe.py` (rasterio 1.5.2、GDAL 3.12.2、numpy 2.5.5)。

```sh
cd .agents/skills/dataset-discovery/scripts
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  item es sentinel-2-l2a S2B_54SUE_20250210_0_L2A red nir swir16 scl red-jp2 granule_metadata
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  compare --epsg 32654 --bounds 395700 3929100 396100 3929500 --offset-a -1000 --offset-b -1000 \
  es sentinel-2-c1-l2a S2B_T54SUE_20250210T012821_L2A swir16 es sentinel-2-l2a S2B_54SUE_20250210_0_L2A swir16
```

2 つ目は、両方に STAC の offset を当てたときの比較。出力の `share_diff_eq_1000`、`dn_b` の最小値 (1)、`share_negative_b` で、上の結果を確かめられる。`GEOAI_REALDATA=1` でテスト `test_s2_radiometry_probe.py` を流すと、2025-01-31 の水面の B04 の比較 (差が全て 1000、Planetary Computer と Collection 1 の差が全て 0) を確かめる。

## 未確認

- どの期間、どのタイルの item が、オフセットを引いた COG か。54SUE の 5 つの item と、issue の報告の item しか見ていない。
- 2022 年の `_0` で、Planetary Computer と同じ原製品の比較。
- オフセットを引いた COG の作り方 (切り詰めの規則を公式の文書では確かめていない。値で見たのは、DN 1000 以下が 1 になること)。
- AOT、WVP、visual のアセットの値の状態。
