---
kind: dataset
id: planetary-computer-sentinel-2-l2a
description: Sentinel-2 L2A (地表面反射率) の Planetary Computer の複製。ESA の原製品の値を COG にしたもので、処理基準 04.00 以降の値にはオフセット (+1000) が入ったまま。STAC にもファイルにも尺度とオフセットが無く、換算の値は item ごとの製品メタデータ XML から読む。
url: https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-2-l2a
license: collection の license は proprietary で、link は Copernicus Sentinel Data Terms and Conditions (本文は未確認。表示は「Contains modified Copernicus Sentinel data <年>」と書く)
formats:
- Cloud Optimized GeoTIFF (帯ごと、uint16。SCL は uint8)
- XML (製品、グラニュール、データストリップのメタデータ、SAFE の manifest)
crs: 撮影ごとの UTM (MGRS タイルの帯。54SUE は EPSG:32654)
spatial_coverage: 全世界の陸と沿岸 (MGRS タイル)
temporal_coverage: 2015-06-27 から (collection の extent)。同じ撮影に原版と再処理版の 2 つの item がある日がある
as_of:
  checked: 2026-12-02
contents:
- 12 の分光帯 (B01〜B09、B8A、B11、B12。B10 は L2A に無い) をネイティブの解像度で
- SCL (シーン分類)、AOT、WVP、visual (真色の合成)
- 製品メタデータ (MTD_MSIL2A.xml)、グラニュールとデータストリップのメタデータ
tables:
- name: item
  read: POST https://planetarycomputer.microsoft.com/api/stac/v1/search (collections = sentinel-2-l2a、query s2:mgrs_tile と eo:cloud_cover)
  grain: 1 つの原製品 (SAFE) の 1 つの MGRS タイル。同じ撮影でも処理の版が違えば別の item
  rows: null
  id:
  - id
  join_keys:
  - column: s2:product_uri
    type: VARCHAR
    meaning: 原製品の SAFE の名前 (処理基準 N0511 と処理の日時を含む)。配信元が違っても同じ原製品なら一致する
    unique: true
    joins:
    - earth-search-sentinel-2-l2a:item.s2:product_uri
    - earth-search-sentinel-2-c1-l2a:item.s2:product_uri
  no_key:
  - name: datetime
    note: 同じ原製品でも配信元で値が違う (Planetary Computer は 01:28:09、Earth Search は 01:37:24 だった)。撮影日時の一致で同じ原製品と判断しない
  columns:
  - name: s2:processing_baseline
    type: VARCHAR
    meaning: 処理基準 (02.12、04.00、05.10、05.11 など)。値が持つオフセットを示すが、配信のアセットの状態は示さない
  - name: s2:generation_time
    type: VARCHAR
    meaning: 原製品の処理の日時
---

# Sentinel-2 L2A (Planetary Computer)

ESA の Sentinel-2 L2A の原製品を、帯ごとの COG にした複製。2026-12-02 に、MGRS タイル 54SUE (東京湾、多摩の丘陵、都心) で確かめた。署名の仕方は [README](README.md) にある (コレクション名のトークン `https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a`)。STAC API の版は STAC 1.0.0 (root の `stac_version`)。

## 探し方

```sh
curl -X POST https://planetarycomputer.microsoft.com/api/stac/v1/search -H 'Content-Type: application/json' -d '{
  "collections": ["sentinel-2-l2a"],
  "intersects": {"type": "Point", "coordinates": [139.6, 35.55]},
  "datetime": "2025-01-01T00:00:00Z/2025-02-28T23:59:59Z",
  "query": {"s2:mgrs_tile": {"eq": "54SUE"}, "eo:cloud_cover": {"lt": 10}}, "limit": 50}'
```

- item の ID は `S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538` の形 (衛星、撮影の日時、相対軌道、タイル、処理の日時)。処理の日時が違えば別の item。
- 同じ撮影に、原版と、Collection 1 で再処理した版が並ぶ日がある。54SUE の 2022-02-26 は、`..._20220302T035813` (PB 04.00) と `..._20240530T052430` (PB 05.10) の 2 つ。どちらを使うかを決め、`s2:processing_baseline` と `s2:product_uri` で区別する。
- 同じ撮影でも、配信元ごとに原製品が違うことがある。2021-02-06 の 54SUE は、Planetary Computer では N0212 (`..._20210206T143955`)、Earth Search の原版では N0214 で、処理の日時も違った。

## アセットとバンド

帯のアセットの名前は ESA の帯の番号 (B01〜B12、B8A)。どれもネイティブの解像度で配信される (`proj:shape` は 10 m で 10980、20 m で 5490、60 m で 1830)。波長と用途、ほかの配信元のアセットの名前は [sentinel-2-l2a](../sentinel-2-l2a.md) の帯の表にある。

| アセット | 解像度 | 型 | ファイルの NoData |
|---|---|---|---|
| B02、B03、B04、B08 | 10 m | uint16 | 0 (2022 年以降の item)。PB 02.12 の item は宣言なし |
| B05、B06、B07、B8A、B11、B12 | 20 m | uint16 | 同上 |
| B01、B09 | 60 m | uint16 | 同上 |
| SCL | 20 m | uint8 | 同上 |
| AOT、WVP | 10 m | uint16 | |
| product-metadata | XML | | MTD_MSIL2A.xml |

- 帯のアセットの STAC には `raster:bands` が無い (scale も offset も nodata も無い)。
- GeoTIFF にも尺度とオフセットが無い (rasterio で scales 1.0、offsets 0.0)。
- PB 02.12 の item (2021-02-06) の GeoTIFF は NoData を宣言しておらず、マスクは「全部有効」だった。製品の仕様では値 0 が NoData なので、ファイルの宣言に頼らず 0 を NoData として扱う。PB 04.00 以降の item は NoData 0 を宣言していた。

## 値の意味と換算

- 値は ESA の原製品の DN そのもの。同じ原製品 (`s2:product_uri` が一致) の Earth Search の Collection 1 のアセットと、B04、B08、B11 の水面、林、明るい舗装面の窓で比べ、全ての画素で同じ値だった (下の実測)。
- 換算は、製品の仕様 (SentiWiki の S2 Products) のとおり、反射率 = (DN + BOA_ADD_OFFSET_i) / QUANTIFICATION_VALUE。値は item の `product-metadata` (MTD_MSIL2A.xml) の `General_Info/Product_Image_Characteristics` にある。`BOA_ADD_OFFSET_VALUES_LIST` の `BOA_ADD_OFFSET` が帯ごと (属性 `band_id`)、`QUANTIFICATION_VALUES_LIST/BOA_QUANTIFICATION_VALUE` が全体の 1 つ。`band_id` は 0 起算の帯の番号で、`Spectral_Information` の `bandId` と `physicalBand` で帯の名前に直す (0 が B1、7 が B8、8 が B8A、10 が B10、12 が B12)。一覧は L2A に無い B10 も含む 13 帯。
- 読んだ製品の値: PB 04.00、05.10、05.11 の item では、XML の 13 帯 (B10 を含む) の全てで BOA_ADD_OFFSET が −1000、BOA_QUANTIFICATION_VALUE が 10000 (AOT と WVP の量子化の値は 1000)。PB 02.12 の item には `BOA_ADD_OFFSET_VALUES_LIST` が無かった (オフセット無し)。仕様は帯ごとに値を持てる設計で、全ての帯が同じ値だったのは、ここで読んだ製品の事実。
- STAC の `s2:processing_baseline` は原製品の処理基準を示す。この配信元では値が原製品のままなので、処理基準が 04.00 以上ならオフセットが入っている。ただし、ほかの配信元では処理基準からアセットの状態は決まらない ([earth-search/sentinel-2-l2a](../../references/earth-search/sentinel-2-l2a.md))。

## SCL

クラスの定義と処理基準による変化、補正の状態の判断の規則は [sentinel-2-l2a](../sentinel-2-l2a.md) にある。この配信元に固有のこと:

- SCL の COG の overview から縮小して読むと、SCL に無い値が出る。2025-01-31 の item (`S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538`) を rasterio の `out_shape` で 1/6 に読むと、915 × 915 画素のうち 356 画素が 12〜15 で、雲の影 (3) の割合が原寸の 0.11% から 1.34% に増えた。原寸を読んでから各 6 × 6 の中央の画素を取った縮小では、定義の外の値は 0 で、割合は原寸と同じだった。2 つの縮小の一致は 81.4%。
- 1 段目の overview (1/2) を直接読み、原寸から作った候補と比べた: 左上の画素 92.0%、右下の画素 79.5%、2 × 2 の平均の四捨五入 84.5%、最頻 85.5%。12〜15 の値は 0〜11 の平均や最頻からは出ないので、補間 (三次など) で overview を作ったと推測する。確かめていない。
- SCL は原寸で読み、縮小するなら原寸から最近傍か最頻で自分で作る。

## 実測 (2026-12-02)

道具は `scripts/s2_radiometry_probe.py` (rasterio 1.5.2、GDAL 3.12.2、numpy 2.5.5)。窓は EPSG:32654 の 400 m 四方で、水面 (395700, 3929100, 396100, 3929500)、林 (340620, 3944320, 341020, 3944720)、明るい舗装面 (389860, 3934160, 390260, 3934560)。

| 比べた組 | 同じ原製品か | B04、B08、B11 × 3 つの窓の結果 |
|---|---|---|
| この配信元 `S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538` と Earth Search の Collection 1 `S2B_T54SUE_20250131T013157_L2A` | 同じ (N0511、`..._20250131T050538.SAFE`) | 9 通り全てで、両方が有効な画素の差が 0 (1,600 か 400 画素) |
| `S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925` と Collection 1 `S2B_T54SUE_20250210T012821_L2A` | 同じ (N0511) | 同上 |
| PB 05.10 `..._20240530T052430` と PB 04.00 `..._20220302T035813` (2022-02-26) | 違う (再処理) | 差の中央値は水面で −11 (B04)、−9 (B08)、−2 (B11)。林の B08 で反射率の RMSE 0.033 |

再処理で値は小さく変わる。オフセットの有無だけの差ではないので、原版と再処理版の差を換算の検証に使わない。

```sh
cd .agents/skills/dataset-discovery/scripts
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  item pc sentinel-2-l2a S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538 B04 B08 B11 SCL product-metadata
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  metadata pc sentinel-2-l2a S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538 product-metadata
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  compare --epsg 32654 --bounds 395700 3929100 396100 3929500 \
  pc sentinel-2-l2a S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538 B04 \
  es sentinel-2-c1-l2a S2B_T54SUE_20250131T013157_L2A red
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python s2_radiometry_probe.py \
  scl pc sentinel-2-l2a S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538 SCL --factor 6
```

`env -u` で外しているのは、別の GDAL (Anaconda など) の環境変数。付いたままだと、この作業の環境では GeoTIFF の CRS が読めなかった。

## 撮影の日時と角度 (2026-12-03)

- item の `datetime` は、製品のメタデータの `PRODUCT_START_TIME` (データテイクの開始) と同じ値だった (2025-01-31 は 01:28:09.024)。タイルの撮影の時刻は、グラニュールのメタデータ (`granule-metadata`、MTD_TL.xml) の `SENSING_TIME` (01:37:24.93913) にある。Earth Search の item の `datetime` は後者に近い値 (01:37:24.939) で、配信元で定義が違う。
- STAC に太陽の角度 (`s2:mean_solar_zenith`、`s2:mean_solar_azimuth`) はあるが、観測の角度は無い。MTD_TL.xml の `Mean_Viewing_Incidence_Angle_List` に、帯ごと (`bandId`) の平均の天頂角と方位角がある (2025-01-31 の B04 で 2.685 度)。
- `s2:granule_id` は MTD_TL.xml の `TILE_ID` と一致した。2021-02-06 の PB 02.12 の製品では、`TILE_ID` の時刻 (20210206T143956) が製品 ID の時刻 (20210206T143955) より 1 秒後だった。グラニュールを製品に結び付けるときは、時刻の一致ではなく `s2:granule_id` との一致で確かめる。
- 同じ撮影の原版 (PB 02.12) と Earth Search の再処理版 (PB 05.00) の `SENSING_TIME` は、01:37:21.683971 と 01:37:21.684441 で 0.5 ミリ秒違った。

## 未確認

- Copernicus Sentinel Data Terms and Conditions の本文。
- 再処理版がいつ、どの撮影に足されるか。原版の item が消されるか。
- overview の作り方 (補間の種類)。
- 54SUE の外のタイルと、2022〜2024 年の 05.10 以外の処理基準の item の値。
