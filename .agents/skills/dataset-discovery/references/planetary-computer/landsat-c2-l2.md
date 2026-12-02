---
kind: dataset
id: planetary-computer-landsat-c2-l2
description: USGS Landsat Collection 2 Level-2 (Landsat 4、5、7、8、9) の地表面反射率と地表面温度の 30 m の COG。Planetary Computer の STAC から撮影ごとの item を探し、匿名の SAS 署名で窓を読む。GeoTIFF は USGS の DN のままで、尺度とオフセットは STAC の raster:bands と MTL にだけある。
url: https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2
license: Public Domain (USGS。collection の license の link が https://www.usgs.gov/core-science-systems/hdds/data-policy)。出典の表示は求められていないが、「Landsat data courtesy of the U.S. Geological Survey」と書く
formats:
- Cloud Optimized GeoTIFF (帯ごとに 1 ファイル、内部タイル 256 × 256、overview 2〜64)
- MTL (txt、xml、json)
crs: 撮影ごとの UTM (item の proj:epsg。東北は EPSG:32654、関西は EPSG:32653 など)
spatial_coverage: 全世界 (WRS-2 の path/row)
temporal_coverage: 1982-08-22〜 (Landsat 5 TM は 1984〜2011 年)
as_of:
  checked: 2026-12-02
contents:
- 地表面反射率 (TM と ETM+ は blue、green、red、nir08、swir16、swir22。OLI はそれに coastal)
- 地表面温度 (TM と ETM+ は lwir、TIRS は lwir11) とその途中の値 (atran、cdist、drad、emis、emsd、trad、urad、qa)
- 画素の品質 qa_pixel、飽和と欠落 qa_radsat。大気補正の QA (TM と ETM+ は cloud_qa と atmos_opacity、OLI は qa_aerosol)
tables:
- name: item
  read: POST https://planetarycomputer.microsoft.com/api/stac/v1/search (collections = landsat-c2-l2、query platform = landsat-5 など)
  grain: 1 撮影 (WRS-2 の path/row × 日時) × Tier
  rows: null
  id:
  - id
  columns:
  - name: landsat:correction
    type: VARCHAR
    meaning: 処理の段 (L2SP か L2SR)
  - name: landsat:collection_category
    type: VARCHAR
    meaning: Tier (T1、T2)
---

# Landsat Collection 2 Level-2 (Planetary Computer)

USGS の Landsat Collection 2 Level-2 の、Planetary Computer の複製。撮影ごとに 1 つの STAC item があり、帯ごとの COG を Range で読む。署名の仕方は [README](README.md) にある (コレクション名のトークン `https://planetarycomputer.microsoft.com/api/sas/v1/token/landsat-c2-l2` で 206)。トークンの期限は約 1 時間なので、長い抽出では取り直す。

USGS の原製品の仕様 (換算、有効範囲の資料の食い違い、センサーごとの帯、QA のビット、既知の問題) は [landsat-c2-l2](../landsat-c2-l2.md) にある。ここには、この配信元に固有の事実と実測を書く。

## 探し方

```sh
curl -X POST https://planetarycomputer.microsoft.com/api/stac/v1/search -H 'Content-Type: application/json' -d '{
  "collections": ["landsat-c2-l2"],
  "intersects": {"type": "Point", "coordinates": [140.5, 39.7]},
  "datetime": "1999-04-01T00:00:00Z/1999-08-31T23:59:59Z",
  "query": {"platform": {"eq": "landsat-5"}}, "limit": 100}'
```

- item の ID は `LT05_L2SP_107032_19990810_02_T1` の形 (センサーと衛星、L2SP、path、row、撮影日、Collection 02、Tier)。USGS の製品の ID の処理日の部分は、item の ID には無く、アセットの href と MTL の名前にある (`LT05_L2SP_107032_19990810_20200907_02_T1_MTL.json`)。
- `landsat:collection_category` が T1 か T2。USGS は時系列に T1 を勧める (以前のカードの記述。Tier の基準の数値は未確認)。
- `landsat:correction` が処理の段 (L2SP、L2SR)、`landsat:wrs_path` と `landsat:wrs_row` が WRS-2 の path と row、`platform` が `landsat-5` などの小文字、`instruments` が `tm`、`etm+`、`oli` と `tirs`。
- `created` は Planetary Computer の item の作成の日時で、USGS の処理日ではない (2008 年の Landsat 7 の撮影で、`created` は 2022-05-06、MTL の `DATE_PRODUCT_GENERATED` は 2020-09-12)。
- `eo:cloud_cover` と `landsat:cloud_cover_land` は scene 全体の雲の割合。地点の周りが晴れているかは qa_pixel で見る。

2026-10-28 に、東北と北海道 渡島半島のブナの 102 地点 (Dryad、北緯 37.8〜42.7 度、東経 139.7〜142.0 度) に重なる Landsat 5 の item を数えた: 1989〜2008 年の 4〜5 月と 7〜8 月で 1,394 件 (T1 915、T2 479)、path/row は 106/032〜109/031 の 13 通り。秋田付近の 1 点では、1 年の 4〜8 月に 26〜27 件 (隣の path と row の重なりを含む)。

## アセット

| アセット | 中身 | センサー |
|---|---|---|
| coastal、blue、green、red、nir08、swir16、swir22 | 地表面反射率 (uint16、30 m) | coastal は OLI だけ。帯の番号の対応は [landsat-c2-l2](../landsat-c2-l2.md) |
| lwir | 地表面温度 (TM と ETM+ の帯 6) | Landsat 4、5、7 |
| lwir11 | 地表面温度 (TIRS の帯 10。`eo:bands` が `TIRS_B10`) | Landsat 8、9。名前の 11 は帯の番号ではない |
| qa_pixel | QA_PIXEL (uint16) | 全て |
| qa_radsat | QA_RADSAT (uint16) | 全て |
| qa | 地表面温度の不確かさ (ST_QA。int16、尺度 0.01、NoData −9999) | 全て。QA_PIXEL ではない。名前で取り違えやすい |
| cloud_qa、atmos_opacity | LEDAPS の SR_CLOUD_QA (uint8) と大気の不透明度 | Landsat 4、5、7 |
| qa_aerosol | LaSRC の SR_QA_AEROSOL (uint8) | Landsat 8、9 |
| atran、cdist、drad、emis、emsd、trad、urad | 地表面温度の途中の値 | 全て |
| ang | 角度の係数 | 全て |
| mtl.json、mtl.xml、mtl.txt | USGS の MTL | 全て |

パンクロマチック (帯 8)、OLI の cirrus (帯 9)、TIRS の帯 11 のアセットは無い (Level-2 の製品に無い)。

## 値と記述の照合 (2026-12-02)

4 つの item (Landsat 9、8、7、5。下の実測の表) で、STAC、GeoTIFF、MTL を照合した。

| 対象 | STAC の `raster:bands` | GeoTIFF | MTL |
|---|---|---|---|
| 反射率の帯 | scale 2.75e-05、offset −0.2、nodata 0、uint16 | uint16、NoData 0、scales 1.0、offsets 0.0 (換算の値を持たない)、マスクは NoData | REFLECTANCE_MULT 2.75e-05、REFLECTANCE_ADD −0.2、QUANTIZE_CAL 1〜65535 |
| 温度の帯 (lwir、lwir11) | scale 0.00341802、offset 149、nodata 0 | uint16、NoData 0、換算の値を持たない | TEMPERATURE_MULT 0.00341802、TEMPERATURE_ADD 149.0 |
| qa_pixel | nodata 1 | NoData の宣言なし (マスクは全部有効) | |
| qa_radsat | nodata なし | NoData の宣言なし | |
| qa_aerosol (OLI) | nodata 1 | NoData の宣言なし | |
| qa (ST_QA) | scale 0.01、nodata −9999、int16 | int16、NoData −9999 | |

- 3 つの記述は、換算の値で一致した。GeoTIFF の値は USGS の DN のままで、配信元が反射率に直してはいない。換算は、STAC の `raster:bands` か MTL の値で、読む側が行う。rasterio の `read()` は換算しない。
- QA のアセットは、STAC の nodata (1) と GeoTIFF の宣言 (なし) が食い違う。ファイルの宣言に頼らず、fill のビット (ビット 0) で fill を判断する。
- Sentinel-2 の Earth Search で見たような、値と記述の食い違い (オフセットを引き済みなのに記述が残る) は、読んだ 4 つの item では見られなかった。ほかの item で起きないかは確かめていない。
- MTL の版の記録: Landsat 8、9 (2024-09 の撮影) は LPGS_16.4.0、LaSRC_1.6.0、st_1.5.0。Landsat 5、7 (2020-09 の処理) は LPGS_15.3.1c、LEDAPS_3.4.0、st_1.3.0。

## 実測 (2026-12-02)

道具は `scripts/landsat_radiometry_probe.py` (rasterio 1.5.2、GDAL 3.12.2、numpy 2.5.5)。窓は各 item の 30 m の格子に合わせた 1.2 km 四方 (40 × 40 = 1,600 画素)。QA は原寸で読んだ。

| item | platform | 撮影 | WRS-2 | Tier | CRS |
|---|---|---|---|---|---|
| `LC09_L2SP_110036_20240912_02_T1` | landsat-9 | 2024-09-12 | 110/036 | T1 | EPSG:32653 |
| `LC08_L2SP_110036_20240904_02_T1` | landsat-8 | 2024-09-04 | 110/036 | T1 | EPSG:32653 |
| `LE07_L2SP_110036_20080527_02_T1` | landsat-7 (SLC OFF) | 2008-05-27 | 110/036 | T1 | EPSG:32653 |
| `LT05_L2SP_107032_19990810_02_T1` | landsat-5 | 1999-08-10 | 107/032 | T1 | EPSG:32654 |

窓 (EPSG:32653 の左下の x、y): 琵琶湖の水面 (597255, 3906825)、比良の林 (581865, 3901125)、京都の市街地 (569775, 3873855)、大阪の市街地 (545775, 3838755)、Landsat 8 と 9 では原寸の QA で雲の割合が 50% に近いブロック (`cloudblocks`)。Landsat 5 は秋田の林 (EPSG:32654 の 457125, 4394565)。

QA の集計 (使う帯は red、nir08、swir16。理由の件数は重なりを含み、有効と無効の合計は全画素に一致する):

| item | 窓 | 有効 | 無効 | 2 つ以上の理由 | 主な理由 | clear のビット | 水 |
|---|---|---:|---:|---:|---|---:|---:|
| Landsat 9 | 琵琶湖 | 1,600 | 0 | 0 | 無し | 1,600 | 1,600 |
| Landsat 9 | 比良の林 | 5 | 1,595 | 393 | 雲 1,408、雲の影 580 | 192 | 0 |
| Landsat 9 | 京都 | 1,130 | 470 | 0 | 雲の影 439、雲 31 | 1,569 | 14 |
| Landsat 9 | 大阪 | 420 | 1,180 | 171 | 雲の影 678、雲 673 | 927 | 43 |
| Landsat 9 | 雲のブロック | 244 | 1,356 | 356 | 雲の影 910、雲 800、cirrus 10 | 800 | 0 |
| Landsat 8 | 琵琶湖 | 1,600 | 0 | 0 | 無し | 1,600 | 1,600 |
| Landsat 8 | 比良の林 | 0 | 1,600 | 88 | 雲 1,600、雲の影 88 | 0 | 0 |
| Landsat 8 | 京都 | 1,600 | 0 | 0 | 無し | 1,600 | 4 |
| Landsat 8 | 大阪 | 1,598 | 2 | 0 | 雲 2 | 1,598 | 230 |
| Landsat 8 | 雲のブロック | 639 | 961 | 401 | 雲 800、雲の影 562 | 800 | 0 |
| Landsat 7 | 琵琶湖 | 0 | 1,600 | 1,600 | fill 1,600 (QA と DN の両方。撮影の範囲の外) | 0 | 0 |
| Landsat 7 | 比良の林 | 1,122 | 478 | 478 | fill 478 (SLC-off の欠け) | 1,122 | 0 |
| Landsat 7 | 京都 | 1,237 | 363 | 363 | fill 363 | 1,237 | 0 |
| Landsat 7 | 大阪 | 1,321 | 279 | 276 | fill 276、使う帯の飽和 3 | 1,300 | 24 |
| Landsat 5 | 秋田の林 | 1,600 | 0 | 0 | 無し | 1,600 | 0 |

- fill は、DN の 0 と QA_PIXEL の fill のビットが、全ての窓で同じ画素に立った (2 つの理由として重なって数えられる)。
- 雪、dropped pixel、terrain occlusion は、どの窓でも 0 だった。使わない帯の飽和は Landsat 7 の大阪の 4 画素。
- clear のビットは有効な画素の数と合わない (京都の Landsat 9 で 1,569 と 1,130)。雲の影は clear のビットに入らない。

DN の範囲 (QA で有効な画素での 7273 未満の数):

- 琵琶湖の Landsat 9: 赤 1,260、近赤外 1,586 (反射率が負)。Landsat 8: 赤 331、近赤外 606。
- 雲の窓の Landsat 8 の比良の林: 赤 130 画素、近赤外 155 画素が 43636 を超えた (反射率が 1 を超える。全て雲の画素)。
- Landsat 7 の大阪: SWIR1 に DN 65535 が 1 画素 (QA_RADSAT で飽和)。

NDVI (QA で有効な画素、3 通りの換算。値は中央値):

| item | 窓 | 有効 | DN のまま | 尺度だけ | 尺度とオフセット |
|---|---|---:|---:|---:|---:|
| Landsat 9 | 琵琶湖 | 1,600 | −0.0019 | −0.0019 | 0.6066 (5〜95% で 0.13〜2.0) |
| Landsat 9 | 京都 | 1,130 | 0.0695 | 0.0695 | 0.1866 |
| Landsat 8 | 琵琶湖 | 1,600 | −0.0018 | −0.0018 | −0.0267 (5〜95% で −1.87〜1.51) |
| Landsat 8 | 京都 | 1,600 | 0.0665 | 0.0665 | 0.1806 |
| Landsat 8 | 大阪 | 1,598 | 0.0346 | 0.0346 | 0.1013 |
| Landsat 7 | 比良の林 | 1,122 | 0.4021 | 0.4021 | 0.8572 |
| Landsat 5 | 秋田の林 | 1,600 | 0.4608 | 0.4608 | 0.8878 |

- 尺度だけの NDVI は、全ての窓で DN のままの NDVI と一致した (尺度は消える)。オフセットを当てると、陸の窓では中央値が 0.05〜0.45 上がった (雲の多い窓を除く)。
- 水面では、両方の帯の反射率が 0 付近で分母が 0 に近く、オフセットを当てた NDVI は −99〜108 に散った。水面の NDVI は、換算が正しくても安定しない。
- この −99 は Landsat 8 の窓の最小 (−99.0)、108 は Landsat 9 の窓の最大 (107.8) だった (2026-12-03、同じ窓を品質マスクと変換に通して数えた)。Landsat 9 の窓では 1,600 画素のうち 1,586 画素で赤か近赤外の反射率が負、1,539 画素で赤と近赤外の和が負で、Landsat 8 の窓では 613 画素と 453 画素だった。|赤 + 近赤外| が 0.005 以下の画素は、Landsat 9 で全て、Landsat 8 で 950 画素あった。
- 分母がちょうど 0 になる画素は、どの窓でも無かった。
- これは換算の違いの大きさで、植生の状態や分類の正しさを示すものではない。

## 再現

```sh
cd .agents/skills/dataset-discovery/scripts
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python landsat_radiometry_probe.py \
  item LC09_L2SP_110036_20240912_02_T1 red nir08 qa_pixel qa_radsat qa lwir11 qa_aerosol
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python landsat_radiometry_probe.py \
  mtl LC09_L2SP_110036_20240912_02_T1
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python landsat_radiometry_probe.py \
  window LC09_L2SP_110036_20240912_02_T1 --bounds 569775 3873855 570975 3875055 --bands red nir08 swir16
env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA -u GDAL_DRIVER_PATH uvx --with numpy --with rasterio python landsat_radiometry_probe.py \
  cloudblocks LC08_L2SP_110036_20240904_02_T1
```

`env -u` で外しているのは、別の GDAL (Anaconda など) の環境変数。付いたままだと、この作業の環境では GeoTIFF の CRS が読めなかった。`GEOAI_REALDATA=1` でテスト `test_landsat_radiometry_probe.py` を流すと、Landsat 9 の item の記述を確かめる。

## Hugging Face への凍結

- ブナの 102 地点の周り 300 m の Landsat 5 の抽出表を [landsat5-fagus-crenata-sites-jp-2026-10](../../references/huggingface/yuiseki/landsat5-fagus-crenata-sites-jp-2026-10.md) に凍結した (撮影の画像そのものは複製しない)。この抽出は、使う帯の DN が 7273〜43636 の外の画素を除いている。範囲の外は反射率が負か 1 を超える値で、上の琵琶湖の窓では QA で有効な水面の画素の大半が当たる。林の地点の抽出では、上の秋田の窓で範囲の外は 0 だった。

## 注意

- 隣り合う row の scene は同じ日に重なるので、地点 × 撮影日で重複する。どちらを使うか決めておく。
- Landsat 5 と Landsat 7、Landsat 7 と 8 の反射率は、センサーの違いを調和しないと混ぜられない (帯の幅が違う。[landsat-c2-l2](../landsat-c2-l2.md))。
- `platform` で絞ると、Landsat 4 TM (1982〜1993 年) は入らない。
- Landsat 7 の SLC-off の撮影は、窓の 17〜30% が欠けた (fill)。合成や時系列では、画素ごとの有効な観測の数を数える。

## 未確認

- ほかの item、ほかの年で、STAC と GeoTIFF と MTL の値が食い違わないか。
- L2SR の item の数と、ST の帯が無い item のアセット。
- Tier の基準の数値。
- Landsat 4 の item。
