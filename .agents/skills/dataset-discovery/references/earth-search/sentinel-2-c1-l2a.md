---
kind: dataset
id: earth-search-sentinel-2-c1-l2a
description: Earth Search v1 の sentinel-2-c1-l2a。Sentinel-2 L2A の Collection 1 (処理基準 05.00 以上) を Element 84 が COG にしたもの。値は原製品の DN のままで、scale 0.0001 と offset −0.1 が STAC とファイルの両方に書かれ、値と合う。v2 の sentinel-2-l2a の中身はこれ。
url: https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a
license: collection の license は proprietary で、link は Sentinel Data Legal Notice (本文は未確認。表示は「Contains modified Copernicus Sentinel data <年>」)
formats:
- Cloud Optimized GeoTIFF (帯ごと、uint16。SCL は uint8)
- XML、JSON (製品とグラニュールのメタデータ、tileInfo)
crs: 撮影ごとの UTM (MGRS タイルの帯。54SUE は EPSG:32654)
spatial_coverage: 全世界の陸と沿岸 (MGRS タイル)。索引に入っていない撮影がある
temporal_coverage: collection の extent は 2015-06-27 から。処理基準 05.00 以上の製品だけ
as_of:
  checked: 2026-12-02
contents:
- 12 の分光帯 (共通の名前のアセット。各アセットの説明に B 番号)
- SCL、AOT、WVP、visual、cloud、snow
- 製品メタデータ (HTTPS で読める product_metadata.xml)
tables:
- name: item
  read: POST https://earth-search.aws.element84.com/v1/search (collections = sentinel-2-c1-l2a)
  grain: 1 つの Collection 1 の原製品の 1 つの MGRS タイル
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
    - earth-search-sentinel-2-l2a:item.s2:product_uri
  columns:
  - name: s2:processing_baseline
    type: VARCHAR
    meaning: 原製品の処理基準 (05.00、05.10、05.11 など)
---

# Sentinel-2 L2A、Collection 1 (`sentinel-2-c1-l2a`、Earth Search v1)

Element 84 が、Copernicus の Collection 1 (処理基準 05.00 以上の再処理と、それ以降の運用の製品) を COG にしたコレクション。開発者の説明 (issue 24) では、値にオフセットを当てず、scale と offset を TIFF のメタデータに書く方針で、実際にそうなっていた。原製品の仕様と、補正の状態の判断の規則は [sentinel-2-l2a](../sentinel-2-l2a.md) にある。

公式の文書によると、v2 の `sentinel-2-l2a` は、このコレクションを置き換え、item の ID は変わらない ([README](README.md))。v2 は確かめていない。

2026-12-02 に、MGRS タイル 54SUE で確かめた。

## item とアセット

- item の ID は `S2B_T54SUE_20250131T013157_L2A` の形。
- `s2:product_uri` は、Planetary Computer の同じ撮影の item と一致した (2025-01-31、2025-02-10)。2021 年の撮影では、Earth Search の `sentinel-2-l2a` の再処理版 (`_1`) と一致し、Planetary Computer の item (PB 02.12) とは一致しなかった (Planetary Computer は原版だけを持っていた)。
- `sat:relative_orbit` が無い。`earthsearch:boa_offset_applied` も無い。
- COG の帯の `raster:bands` は scale 0.0001、offset −0.1、nodata 0。GeoTIFF のファイルにも scales 0.0001、offsets −0.1、NoData 0 が書かれている。rasterio の `read()` は scale と offset を当てない (生の DN を返す) ので、換算は読む側で行う。
- `product_metadata` (HTTPS の MTD_MSIL2A.xml) が読め、13 帯 (B10 を含む) の全てで BOA_ADD_OFFSET −1000、BOA_QUANTIFICATION_VALUE 10000 だった (PB 05.00 の 2021-02-06 の製品、PB 05.11 の 2025 年の 2 つの製品)。
- 54SUE の 2022-02-01〜2022-03-31 の、雲量 10% 未満の item は見つからなかった (同じ条件で Planetary Computer には PB 04.00 と 05.10 の item があった)。索引の欠けか、検索の条件の違いかは確かめていない。

## 値の状態 (実測)

- 同じ原製品の Planetary Computer の COG と、B04、B08、B11 を水面、林、明るい舗装面の 400 m 四方の窓で比べ (EPSG:32654、窓の座標は [planetary-computer/sentinel-2-l2a](../../references/planetary-computer/sentinel-2-l2a.md))、2025-01-31 と 2025-02-10 の 18 通りの全てで、両方が有効な全画素の差が 0 だった。値は原製品の DN そのもの (`raw_dn`)。
- 同じ原製品の Earth Search の `sentinel-2-l2a` の COG (オフセットを引いたもの) とは、原製品の DN が 1001 以上の全画素で、ちょうど 1000 違った。
- STAC、ファイル、製品の XML の 3 つの記述と値が合う。このコレクションでは、ファイルの scale と offset で換算してよいと判断した (54SUE の 3 つの製品で確かめた範囲)。
- 原製品の DN が 1000 以下 (反射率 0 以下) の画素も、そのまま残る。2025-02-10 の水面の B11 では、400 画素のうち 164 画素の DN が 1000 以下だった (換算すると反射率 0 以下)。負の反射率を数えて扱いを決める。

## 撮影の日時と角度 (2026-12-03)

- item の `datetime` (2025-01-31 は 01:37:24.939) は、グラニュールのメタデータ (`granule_metadata`、MTD_TL.xml) の `SENSING_TIME` に近い値で、Planetary Computer の item の `datetime` (データテイクの開始) とは違う。
- STAC に `view:sun_azimuth`、`view:sun_elevation`、`view:incidence_angle` (撮影の平均の 1 つの値、2.806 度)、`view:azimuth` がある。帯ごとの観測の角度は MTD_TL.xml にある。`s2:tile_id` は MTD_TL.xml の `TILE_ID` と一致した。
- 同じ原製品の MTD_TL.xml は、Planetary Computer のものと大きさ (626,849 バイト) は同じで、バイトの列が違った。差は QI_DATA の `MASK_FILENAME` の行にあった (行の並びの違いと推測、確かめていない)。`SENSING_TIME`、太陽の角度、帯ごとの観測の角度、`TILE_ID` は同じ値だった。

## SCL

- overview から 1/6 に縮小して読むと (rasterio の `out_shape`)、定義の外の値は出なかったが、原寸から各ブロックの中央の画素を取った縮小との一致は 88.5% だった。
- 1 段目の overview (1/2) は、原寸から作った最頻との一致が 95.8%、左上の画素との一致が 95.0% で、どれとも完全には一致しなかった (作り方は未確認)。
- SCL のバンドには GDAL の統計のタグ (STATISTICS_MINIMUM など) がある。
- SCL は原寸で読む。

## 再現

```sh
cd .agents/skills/dataset-discovery/scripts
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  item es sentinel-2-c1-l2a S2B_T54SUE_20250131T013157_L2A red nir swir16 scl product_metadata
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  metadata es sentinel-2-c1-l2a S2A_T54SUE_20210206T012831_L2A product_metadata
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  scl es sentinel-2-c1-l2a S2B_T54SUE_20250131T013157_L2A scl --factor 6
```

rasterio 1.5.2、GDAL 3.12.2、numpy 2.5.5。

## 未確認

- v2 の `sentinel-2-l2a` の実際の item と値。
- 処理基準 05.09 の製品が v1 のこのコレクションに入っているか。
- 54SUE の外のタイル。
- `cloud` と `snow` のアセットの意味と値。
