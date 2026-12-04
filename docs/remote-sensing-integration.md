# リモートセンシングの移植台帳 (RS-01)

muend/geoai-skills のリモートセンシングの知識、手法、検証の条件を、このリポジトリの体系に取り込むための事前調査の記録。調べたのは 2026-12-02。この時点では、スキルの本体は変えていない。新しいスキルのディレクトリも作っていない。

## 調べた版と出典

| 対象 | 版 | ライセンス |
|---|---|---|
| 上流 [muend/geoai-skills](https://github.com/muend/geoai-skills) | `b3a642db8ea0a8580ba87af8ce3d3a6c88d3c0f9` (2026-11-23) | MIT (Copyright (c) 2026 Muhammed Enes Duran)。文章もコードも写していない。考え方と、確かめるべき主張の一覧だけを使った |
| このリポジトリ | 調査を始めたときの `04c3debe1479a7a4e416da5e8cff3defcc962ba8` | |

上流で読んだファイル: 主対象は `skills/remote-sensing-analysis/`、`skills/change-detection/`、`skills/geo-deep-learning/` の SKILL.md と `references/authoritative-sources.md`、それに `evals/cases/` の同じ名前の `evals.json` (課題 37 件)。補助の対象は `skills/google-earth-engine/`、`skills/geo-data-engineering/`、`skills/ml-experiment-standards/` (`references/spatial-cv-protocol.md` を含む)、`skills/point-cloud-lidar/`、`skills/terrain-hydrology/` の SKILL.md。補助の対象からは、光学画像と SAR の分析に関係する記述だけを拾った。上流の references は出典の一覧だけで、手順の本体は SKILL.md にある。上流にスクリプトがあるのは `geo-data-engineering/scripts/clean_vector.py` だけで、画像の処理のコードは SKILL.md の中の例だけだった。

公式の資料と原著 (2026-12-02 に読んだ):

- SentiWiki [S2 Processing](https://sentiwiki.copernicus.eu/web/s2-processing): Processing Baseline (PB) 04.00 の運用開始は 2022-01-25。Collection 1 の再処理は、2015-07-04〜2021-12-31 の撮影を PB 05.00、2022-01-01〜2023-12-13 を PB 05.10 で処理し、05.10 は 2023-12-13 から運用の版。SCL の 12 クラスの名前。この頁には L2A の BOA_ADD_OFFSET の式が無い。
- ESA の STEP フォーラムの告知 [Introduction of additional Radiometric Offset in PB04.00 products](https://forum.step.esa.int/t/info-introduction-of-additional-radiometric-offset-in-pb04-00-products/35431) (2022-03-25、OPT-MPC の S2 技術担当): L1C と L2A の RADIO_ADD_OFFSET は −1000。L2A の値は DS のメタデータの `BOA_ADD_OFFSET_VALUES_LIST` にある (2023-01 の返信)。製品仕様書の換算式に括弧が抜けていたことを担当者が認めている (2023-05 の返信)。
- Google Earth Engine の [COPERNICUS/S2_SR_HARMONIZED](https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED): PB 04.00 以上の撮影は値の範囲が 1000 ずれており、HARMONIZED のコレクションは新しい撮影の値を古い撮影の範囲へ戻している。帯ごとの画素の大きさ (B2、B3、B4、B8 が 10 m。B5、B6、B7、B8A、B11、B12 が 20 m。B1、B9 が 60 m。SCL は 20 m)。
- USGS [Landsat Collection 2 Level-2 Science Products](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products): 地表面反射率は ×0.0000275 −0.2、fill は 0、有効範囲 1〜65455。地表面温度は ×0.00341802 +149.0 (K)。
- USGS [Landsat Collection 2 Quality Assessment Bands](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands): QA_PIXEL のビットの表 (この頁は Landsat 8〜9 の表だけを載せ、Landsat 4〜7 は別の文書を指す)。QA_RADSAT の bit 9 (dropped pixel) は Landsat 4〜7、bit 11 (terrain occlusion) は Landsat 8〜9。
- USGS の FAQ [What are the band designations for the Landsat satellites?](https://www.usgs.gov/faqs/what-are-band-designations-landsat-satellites): 青、緑、赤、近赤外、SWIR1 は、TM と ETM+ では 1、2、3、4、5、OLI では 2、3、4、5、6。SWIR2 はどちらも 7。
- Olofsson, Foody, Herold, Stehman, Woodcock, Wulder (2014) Good practices for estimating area and assessing accuracy of land change. Remote Sensing of Environment 148: 42–57. DOI `10.1016/j.rse.2014.02.015` (書誌は Crossref で確かめた)。RS-01 の時点 (2026-12-02) では、本文を出版社 (403) からも著者の所属機関の写しからも取得できず、下の推定量の式は広く引かれている形を書いただけだった。RS-09 (2026-12-04) で、Padova 大学の講義資料の写し (<https://samv.elearning.unipd.it/pluginfile.php/175898/mod_resource/content/0/articolo_oloffson.pdf>、出版社の組版の PDF 16 頁、SHA-256 `1283977ab5b9ad3055ad43849e2490606315748cf6770736b785f2a3d1b9b651`) から本文を読み、第 2〜5 節、式 (1)〜(13)、Table 5〜9 を照合した。照合の結果と本文の食い違いは `map-area-estimation/references/stratified-area-estimation.md` にある。
- Bazi, Bruzzone, Melgani (2005) An unsupervised approach based on the generalized Gaussian model to automatic change detection in multitemporal SAR images. IEEE TGRS 43(4): 874–887. DOI `10.1109/TGRS.2004.842441` (書誌は Crossref で確かめた。本文は読んでいない)。

配信元の挙動の手がかりとして、EOReader の [discussion 120](https://github.com/sertit/eoreader/discussions/120) も読んだ (Element84 の公式の文書ではない)。

## 測ったこと (2026-12-02)

台帳の根拠のうち、このリポジトリで測ったもの。どれも千葉の MGRS タイル 54SVE (相対軌道 74) で、配信元の公開の STAC API と COG を読んだ。リポジトリの外の作業場所で流し、スクリプトはリポジトリに入れていない。手順は下に書いたとおりで、同じ item ID で再現できる。

1. 同じ撮影の版の違い。Earth Search の `sentinel-2-l2a` には、2021-04-27 の同じ撮影に `S2A_54SVE_20210427_0_L2A` (PB 03.00) と `S2A_54SVE_20210427_1_L2A` (PB 05.00、再処理) の 2 つの item があった。Planetary Computer の `sentinel-2-l2a` にも、2023 年の同じ撮影に原版 (PB 04.00、05.09) と再処理版 (PB 05.10) の 2 つの item がある日が多かった (2023-01〜2023-12 に 14 組)。撮影日では、オフセットの有無も処理基準も決まらない。
2. 配信元による値の違い。2024-04-26 の同じ撮影 (S2B、PB 05.10) の赤 (B04) と近赤外 (B08) を、東京湾の水面 (139.98E 35.52N) と内陸 (140.17E 35.63N) の 200 m 四方で読んだ。4 通り (2 帯 × 2 地点) とも、Earth Search の `sentinel-2-l2a` の値の中央値は、Earth Search の `sentinel-2-c1-l2a` と Planetary Computer の `sentinel-2-l2a` の値より、ちょうど 1000 (近赤外の内陸の Planetary Computer だけ 998) 小さかった (赤の水面で 888 と 1888)。2021-04-27 の撮影でも、Earth Search の `_1` (PB 05.00) は `sentinel-2-c1-l2a` (PB 05.00) よりちょうど 1000 小さかった (赤で水面 1219 と 2219、内陸 3502 と 4502)。
3. 配信元の STAC の記述。Planetary Computer の `sentinel-2-l2a` の帯のアセットには `raster:bands` の scale も offset も無い。Earth Search の `sentinel-2-c1-l2a` は scale 0.0001、offset −0.1 で、値と合っている。Earth Search の `sentinel-2-l2a` は、PB 04.00 以上の item で `earthsearch:boa_offset_applied: true` を持ち、値はすでにオフセットを引いた範囲にあるのに、`raster:bands` の offset は −0.1 のままだった。記述どおりに offset を当てると、二重に引く。
4. 換算の違いが答えを変える大きさ。Planetary Computer の `S2A_MSIL2A_20191204T013031_R074_T54SVE_20201003T002611` (PB 02.12) と `S2A_MSIL2A_20241217T013051_R074_T54SVE_20241217T042445` (PB 05.11) で、EPSG:32654 の (418560, 3948830, 427660, 3955410) の中の、両日とも SCL が 4〜7 で値が 0 でない 380,856 画素の NDVI の平均を比べた。2024 年から 1000 を引くと、NDVI は 0.4536 から 0.4135 (差 −0.040)。引かないと 0.2266 (差 −0.227)。Earth Search の同じ 2 つの撮影 (2019 年は PB 02.13) では、値をそのまま 10000 で割ると差 −0.034、STAC の offset を当てると差 +0.520 で、2024 年の 277,805 画素の反射率が負になった。2019 年の NDVI が配信元で違う (0.4536 と 0.4478) のは、2019 年の処理の版の違い (02.12 と 02.13) による。
5. SCL の overview。Planetary Computer の SCL の COG を縮小して読むと (rasterio の `out_shape` で 1/6、overview が使われる)、SCL に無い値 12〜15 が出た (2024-01-02 の撮影でタイルの 0.3%)。overview を平均などで作ったためと推測する。確かめていない。
6. SCL のクラス 2 の割合。上の 4 の範囲で、2019-12-04 (PB 02.12) はクラス 2 が 208,640 画素 (35%)、2024-12-17 (PB 05.11) は 132 画素 (0.02%) だった。クラス 2 の名前は、Earth Engine の表では Dark Area Pixels、SentiWiki では CAST_SHADOWS。処理基準でクラス 2 の定義が変わったのか、太陽高度などの撮影の条件なのかは確かめていない。SCL の 4〜7 だけを残す規則では、2019 年の有効な画素が 6 割に減る。
7. SAR の平均を dB でとる偏り (合成)。平均 0.1 (−10 dB) のガンマ分布の強度を 200 万画素作り、線形で平均してから dB にした値と、dB にしてから平均した値を比べた。dB の平均は、1 ルックで −2.505 dB (理論値 −10 log10(e) × オイラー定数 = −2.507 dB)、ENL 4.4 で −0.513 dB、ENL 10 で −0.221 dB ずれた。中央値は、標本が奇数なら dB でも線形でも同じ値になり、偶数のときだけ真ん中の 2 つの平均の分だけ違った。

## RS-02 で確かめたこと (2026-12-02)

Sentinel-2 L2A のデータセットのカードを書き、上の未検証事項のいくつかを、公式の資料と別のタイル (54SUE) の実測で確かめた。証拠はカードと、再実行できる調査スクリプト `.agents/skills/dataset-discovery/scripts/s2_radiometry_probe.py` (テストつき、実データの照合は `GEOAI_REALDATA=1` のときだけ) にある。カードは `.agents/skills/dataset-discovery/references/` の `sentinel-2-l2a.md` (原製品の仕様と判断の規則)、`planetary-computer/sentinel-2-l2a.md`、`earth-search/README.md`、`earth-search/sentinel-2-l2a.md`、`earth-search/sentinel-2-c1-l2a.md`。スキルの手順 (反射率の変換、マスク、比較可能性の表) はまだ無く、台帳の状態は変えていない。

| 項目 | 解決したこと | 証拠 | 残る未検証 |
|---|---|---|---|
| RS-RAD-01 | 仕様 (SentiWiki S2 Products) では BOA_ADD_OFFSET は帯ごとの定数。値は製品 XML の `General_Info/Product_Image_Characteristics/BOA_ADD_OFFSET_VALUES_LIST` (属性 `band_id`、0 起算で B10 を含む 13 帯)。読んだ製品 (PB 04.00、05.00、05.10、05.11) では全ての帯が −1000、PB 02.12 には一覧が無い | `sentinel-2-l2a.md` の換算の節 | 帯ごとに違う値の製品があるか |
| RS-RAD-02 | 同じ撮影に原版と再処理版が並ぶことを、54SUE でも確かめた (Earth Search の `_0` と `_1`、Planetary Computer の 04.00 と 05.10)。再処理版は 2021 年の撮影でもオフセットを持つ。同じ原製品でも配信元で `datetime` が違う | `earth-search/sentinel-2-l2a.md`、`planetary-computer/sentinel-2-l2a.md` | 配信元が再処理版をいつ足すか |
| RS-RAD-03 | 同じ原製品 (`s2:product_uri` が一致) の画素の比較で、Planetary Computer と Earth Search の Collection 1 は同じ DN、Earth Search の `sentinel-2-l2a` は item によってオフセットを引いた値。`raster:bands` の offset と `earthsearch:boa_offset_applied` が値と食い違う item (フラグ false で補正済み) がある。補正済みの item では DN 1000 以下が 1 に切り詰められる。同じ item の JPEG 2000 と COG で状態が違う。Element 84 の公式の文書の規則 (offset が 0 でなければ当てる) と値が食い違う | `earth-search/sentinel-2-l2a.md`、`earth-search/README.md` の資料の種類 | どの期間とタイルの item が補正済みか。`boa_offset_applied` の公式の定義 |
| RS-RAD-06 | Collection 1 の GeoTIFF はファイルに scale 0.0001 と offset −0.1 を持つ。Planetary Computer と Earth Search の `sentinel-2-l2a` のファイルは持たない。Planetary Computer の PB 02.12 の GeoTIFF は NoData を宣言しない。rasterio の `read()` はファイルの scale と offset を当てない | 3 つのコレクションのカード | odc-stac と stackstac の既定 |
| RS-SEN-02 | 帯ごとの等価波長、ネイティブの解像度、3 つのコレクションの配信の解像度とアセットの名前 (どれもネイティブの解像度だけを配信) | `sentinel-2-l2a.md` の帯の表 | 無し |
| RS-SEN-05 | 同じ撮影の PB 04.00 と 05.10 で、水面の B04 の DN の差の中央値 −11、林の B08 の反射率の RMSE 0.033 (54SUE) | `sentinel-2-l2a.md` の再処理の節 | 他のタイルと季節 |
| RS-QA-01 | クラス 2 は PB 05.11 で名前だけが DARK_FEATURES から CAST_SHADOW に変わり、計算は PB 04.00 から同じ (PSD 15.0 の告知)。同じ撮影の原版 (PB 02.14) と再処理版 (PB 05.00) で、クラス 2 は 19.66% と 6.11%、クラス 5 は 31.54% と 52.47%、クラス 7 は 4.71% と 0.01%。測ったこと 6 の差は、少なくとも一部が処理の版による | `sentinel-2-l2a.md` の SCL の節 | クラス 2 の定義の PB 04.00 での具体の変更 |
| RS-QA-02 | Planetary Computer の SCL の overview は定義の外の値 (12〜15) を作る (1/6 の読み出しで 915 × 915 画素中 356)。Earth Search の 2 つは定義の中だけだが、原寸からの最近傍の縮小との一致は 88〜90%。どの配信元の overview も、原寸から作った最近傍、平均、最頻のどれとも一致しない | `planetary-computer/sentinel-2-l2a.md`、`earth-search/sentinel-2-c1-l2a.md` | overview の作り方 |

もう 1 つの注意: この作業の環境では、別の GDAL (Anaconda) の環境変数 (`GDAL_DATA`、`PROJ_DATA`、`GDAL_DRIVER_PATH`) が付いたままだと、rasterio が配信元の GeoTIFF の CRS を読めなかった。RS-01 の測ったこと 2〜6 は CRS を使わずに窓を読んでいたので、値は変わらない。

## RS-03 で確かめたこと (2026-12-02)

Landsat Collection 2 Level-2 のデータセットのカードを書き、USGS の製品ガイド (LSDS-1618 v4.0、LSDS-1619 v6.0) と Planetary Computer の Landsat 5、7、8、9 の item で確かめた。証拠はカード (`.agents/skills/dataset-discovery/references/` の `landsat-c2-l2.md` と `planetary-computer/landsat-c2-l2.md`) と、調査スクリプト `.agents/skills/dataset-discovery/scripts/landsat_radiometry_probe.py` (テストつき、実データの照合は `GEOAI_REALDATA=1` のときだけ) にある。スキルの手順はまだ無く、台帳の状態は変えていない。

| 項目 | 解決したこと | 証拠 | 残る未検証 |
|---|---|---|---|
| RS-RAD-04 | Landsat 8〜9 と地表面温度の換算 (×0.00341802 +149.0 K) を、製品ガイド、FAQ、MTL、STAC で確かめた。有効範囲の食い違いは、7273〜43636 が反射率 0〜1、製品ガイドの Range 1〜65535 と MTL の量子化の範囲が符号化の範囲 (反射率 −0.19997〜1.6022) と読める。Planetary Computer の GeoTIFF は DN のままで換算の値を持たず、STAC と MTL の値は一致した | `landsat-c2-l2.md` の換算と有効範囲の節、`planetary-computer/landsat-c2-l2.md` の照合の節 | Level-2 の頁の 1〜65455 と、地表面温度の上端 (61440 と 65535) の違いの理由 |
| RS-SEN-01 | TM、ETM+、OLI の帯の番号、波長、解像度と、Planetary Computer のアセットの名前の対応。`lwir11` は TIRS の帯 10。`qa` は ST の不確かさで QA_PIXEL ではない | `landsat-c2-l2.md` の帯の表、`planetary-computer/landsat-c2-l2.md` のアセットの表 | 無し |
| RS-QA-03 | QA_PIXEL (Landsat 4〜7 と 8〜9)、QA_RADSAT (TM、ETM+、OLI)、SR_CLOUD_QA、SR_QA_AEROSOL のビットを製品ガイドで確かめた。Landsat 4〜7 の水の上の clear のビットの既知の問題 (Known Issues)。clear のビットだけでは雲の影を除けないことを京都の窓で測った (clear 1,569、有効 1,130) | `landsat-c2-l2.md` の QA の節、`planetary-computer/landsat-c2-l2.md` の実測の表 | 大気補正の QA を使ったマスクの効き方 |
| RS-QA-04 | 窓ごとに、理由ごとの件数 (重なりを含む) と、有効と無効の画素の数 (全画素に一致) を出す調査の道具を作った。fill は DN の 0 と QA の fill のビットが同じ画素に立った | `landsat_radiometry_probe.py` の `window` | 汎用のマスクの手順 (次の実装) |
| RS-IDX-01 | NDVI で、尺度は消え、オフセットは消えないことを、既知解 (1/3 と 11/17) と実データ (尺度だけの NDVI は全ての窓で DN のままと一致、オフセットで陸の窓の中央値が 0.05〜0.66 上がる) で確かめた。水面ではオフセットを当てた NDVI が −99〜108 に散る | `landsat-c2-l2.md` の換算の節、`planetary-computer/landsat-c2-l2.md` の NDVI の表 | 無し |
| RS-SEN-03 | センサーで帯の幅が違う (近赤外は TM 0.76〜0.90、OLI 0.85〜0.88) ので、尺度とオフセットが同じでも反射率は比べられない、と書いた | `landsat-c2-l2.md` の帯の節 | 調和の方法 (未決のまま) |

既存の研究 `projects/_bear/beech-masting-satellite-proxy/scripts/landsat.py` は、使う帯の DN が 7273〜43636 の外の画素を除いている。林の地点では影響が小さい (秋田の窓で範囲の外は 0) が、水面の画素は大半が除かれる (琵琶湖の窓)。研究のコードと結果は変えていない。後続の手順では、範囲の外を一律に捨てる規則を既定にしない。

## RS-04 で実装したこと (2026-12-02)

新しいスキル `remote-sensing-comparability` を作り、反射率への変換までを実装した (`.agents/skills/remote-sensing-comparability/`)。品質マスク、分光指標、合成、画像どうしの比較可能性の判断は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-RAD-01 | Sentinel-2 L2A の換算。製品の XML から帯ごとの BOA_ADD_OFFSET と量子化の値を読み、仕様の係数と照合する。処理基準は数の組で比べ、04.00 以上でオフセットが無ければ止まる | 既知解、帯ごとに違うオフセットの合成の製品、実データ (PB 02.12、05.00、05.11) | 実装済み (変換だけ) |
| RS-RAD-02 | 撮影日を判断に使わない。再処理の PB 05.00 の 2021 年の製品にオフセットを当てる | 撮影日だけを変えた仕様で同じ出力、PB 05.00 でオフセットが無ければ止まる | 実装済み |
| RS-RAD-03 | 補正の状態 (raw_dn、offset_applied_dn、reflectance、unknown、conflict) と保存の状態 (lossless、clipped、unknown) をアセットごとに仕様に書き、unknown、conflict、clipped では止まる。解決の無い食い違いでは止まる | 異常系のテスト、Earth Search の切り詰めた COG で止まる実データのテスト | 実装済み (状態の判定は分析者が行う) |
| RS-RAD-04 | Landsat C2 L2 の換算。MTL の帯ごとの係数と仕様を照合する。7273〜43636 の外を除かない | 既知解、MTL との不一致で止まる、実データ (Landsat 5、9) | 実装済み |
| RS-RAD-05 | L1C、Landsat Level-1、地表面温度では止まる | 異常系のテスト | 実装済み |
| RS-RAD-06 | rasterio が尺度のタグを当てないことを確かめた上で、ファイルのタグと仕様の食い違いで止まる | 照合のテスト | 実装済み |
| RS-SEN-01 | Landsat の帯の番号をセンサーごとに対応させ、仕様の番号と照合する | 赤が TM で 3、OLI で 4 のテスト | 実装済み |
| RS-VAL-01 | 来歴の JSON (入力と出力の SHA-256、仕様、係数と根拠、状態と根拠、食い違いと解決、格子、画素の会計、値の範囲、版) | テスト | 実装済み (変換の段だけ) |
| RS-CMP-01 | 撮影どうしの比較可能性の表 | | 未実装 |
| RS-QA-01、RS-QA-03、RS-QA-04 | 品質マスク | | 未実装 (外部のマスクを受け取る口だけ。出力は quality_mask_applied: false) |

外部の実装との照合は、GDAL の VRT の尺度の適用と、float32 の値で全ての画素が一致した。変異のテストは、指定の 9 つの誤りをどれも見抜いた。

## RS-05 で実装したこと (2026-12-02)

`remote-sensing-comparability` に品質マスクの段を足した (`scripts/quality_mask.py`、`references/quality-masks.md`)。反射率の変換 (`to_reflectance.py`) は、マスクの来歴 (`--mask-provenance`) を確かめたときだけ `quality_mask_applied: true` と書く。分光指標、合成、撮影どうしの比較可能性、変化検出、面積の推定は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-QA-01 | SCL の 12 クラスを旗に解読し、方針で除く。0 と 1 は必ず除く。水、雪、2、7 と雲、雲の影、巻雲は、方針に除くか残すかを書かなければ止まる (既定は無い)。クラスごとの画素の数。12 以上の値で止まる。処理基準で分類が変わることを来歴に書く | 既知解 (12 クラス、水、2 と 7 の方針)、実データ (同じ撮影の PB 02.12 と 05.00 で、同じ方針の有効な割合が 84.66% と 100%) | 実装済み |
| RS-QA-02 | 品質の帯は原寸で窓を読み、overview を使わない。定義の外の値で止まる | 平均の overview を持つ合成の SCL、定義の外の値のテスト | 実装済み |
| RS-QA-03 | QA_PIXEL (Landsat 4〜7 と 8〜9 を分ける。cirrus は 8〜9 だけ。確信度は水準ごとの旗。clear は方針に使えない) と QA_RADSAT (使う帯と使わない帯の飽和をセンサーごとの帯の番号で分ける。dropped pixel と terrain occlusion は欠け)。定義の外のビットと予約の確信度で止まる。大気補正の QA は記録だけで当てない | 65,536 の値の全てを独立の 1 値ずつの読みと比べる、既知解、実データ (Landsat 7 の SLC-off、Landsat 9 の雲の影と水) | 実装済み (大気補正の QA で除く規則は未実装) |
| RS-QA-04 | 1 つの撮影のマスクの画素の会計 (全画素 = AOI の外 + 中、中 = 有効 + 無効、理由ごと、区分ごと、2 つ以上の理由、有効な割合)。有効が 0 なら分析できないと書く。割合のしきい値で成功を決めない | 会計のテスト、全て無効のテスト | 実装済み (撮影ごとの表と、画素ごとの有効な観測の数は未実装) |
| RS-SEN-02 | 20 m の SCL を 10 m の格子に最近傍で写す。同じ CRS で入れ子の格子だけ。半画素のずれと整数倍でない解像度で止まる | GDAL の warp (最近傍) と 4 通りの格子で全画素が一致 | 実装済み (品質の帯だけ。分光の帯の再標本化はしない) |
| RS-VAL-01 | マスクの来歴 (入力と出力の SHA-256、製品と QA アセットの ID、同じ原製品の根拠、方針、旗、再標本化、会計、版)。変換はマスクの SHA-256、製品、格子、帯、根拠を照合する | 改変したマスク、別の撮影のマスク、来歴の無いマスクのテスト | 実装済み (マスクと変換の段) |

QA と対象の画像が同じ原製品から来たことは、製品 ID の一致と、書かれた根拠で確かめる。同じ格子でも、別の撮影や別の処理の版の QA は当てない (実データで、原版の SCL のマスクを再処理版の帯に当てると止まった)。研究のコード (`projects/_bear/` の Landsat のマスク) は移さず、カードの表から独立に実装した。変異のテストは、指定の 5 つ (雲の影の除外を省く、clear だけを使う、帯の番号を取り違える、格子の検査を省く、マスクの SHA-256 の検査を省く) を含む 18 の誤りをどれも見抜いた。

## RS-06 で実装したこと (2026-12-03)

`remote-sensing-comparability` に、2 つの観測の比較可能性の検査と共通の有効画素のマスクを足した (`scripts/compare_scenes.py`、`references/comparability.md`、`assets/comparison-spec-example.json`)。入力は、RS-04 の変換と RS-05 の品質マスクを通した反射率と来歴。分光指標、合成、位置のずれの測定と補正、BRDF の補正、センサーの間の調和、変化の検出、面積の推定は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-CMP-01 | 観測ごとの manifest (配信元、item、原製品、アセット、衛星、帯、物理量と単位、撮影と処理の日時、処理基準、SR のアルゴリズム、係数と根拠、状態、解像度、格子、マスクの規則、角度、各ファイルの SHA-256)。欄ごとに出どころを書き、分からない欄は unknown に残す。比較の目的 (配信元の違い、処理の版の違い、日時の違い) を書かなければ止まる。検査ごとに pass、fail、abstain と理由、証拠、値。総合は全ての必須の検査が pass のときだけ pass | 既知解 (検査ごとに 1 つずつ崩した合成の組)、20 の変異のテスト、実データ 5 組 | 実装済み (2 つの観測まで) |
| RS-CMP-02 | 撮影の日時の順と間隔、年間の日の差、太陽の天頂角と方位角を、分析者が根拠とともに書いた許容と比べる。既定の窓やしきい値は無く、許容が無ければ abstain | 1 月と 7 月の組で fail、許容を書かない組で abstain | 実装済み (フェノロジーと地表の状態は確かめない) |
| RS-CMP-03 | 観測の角度 (Sentinel-2 は帯ごとの平均の天頂角、Landsat は off-nadir) を許容と比べる。BRDF の補正はしない | 角度の無い組で abstain | 記録と比較だけ |
| RS-SEN-03 | センサー系列 (MSI、TM、ETM+、OLI) が違えば fail。同じ系列の別の衛星は、証拠が無ければ abstain | Landsat 7 と 9、Sentinel-2 と Landsat 9、S2B と S2C の合成。Landsat 7 と 9 の実データ | 調和は未実装 (比べない判定だけ) |
| RS-SEN-05 | 処理基準 (Sentinel-2)、collection、処理の段、SR のアルゴリズムと版 (Landsat) を比べる。時間の比較で違えば fail。同じ撮影の 2 つの版の差を測った結果を書いても abstain にとどめ、補正しない | PB 05.11 と 05.00 の合成、原版と再処理版の実データ | 実装済み (補正はしない) |
| RS-REG-01 | 格子の一致と、画像の位置合わせを別の検査にする。位置合わせは仕様に書いた測ったずれと許容を照らし、証拠が無ければ abstain | 証拠なし、許容を超えるずれの合成 | 証拠の検査だけ (ずれの測定は未実装) |
| RS-OCD-02 | 各観測の全ての帯の、変換の後の有効画素の共通集合。AOI の中を両方で有効、前だけ、後だけ、両方で無効に分け、AOI の外を別に数える。共通が 0 なら分析できない | 4 × 4 の既知解 (6、3、5、2 で 37.5%、56.25%、68.75%)、有効割合が同じで重ならない組、GDAL のマスクの帯との照合 | 実装済み (変化の面積は未実装) |
| RS-VAL-01 | 検査の結果に全ての入力と出力の SHA-256。判定が pass のときだけ分析用の名前でマスクを書き、それ以外は診断用の名前。`verify` で、マスクと結果が使う反射率のものかを確かめる | 別の反射率、足りない反射率、診断用のマスクで通らないテスト | 実装済み |

実データ (`GEOAI_REALDATA=1`): 同じ原製品の Planetary Computer と Earth Search Collection 1 は pass (共通の有効画素 39,616 で値の差 0)。同じ撮影の原版 (PB 02.12) と再処理版 (PB 05.00) は、版の比較として abstain (位置合わせの証拠が無い)、時間の比較として fail。同じ衛星と処理基準の 2025-01-31 と 02-10 は abstain (位置合わせだけ)。雲の多い 2025-01-21 と 01-31 は、共通の有効画素が 12.8% に減り abstain。Landsat 7 と 9 は、センサー、帯、処理系、マスク、季節、太陽で fail。作業用の位相相関の試算では、原版と再処理版の間に約 0.37 画素のずれがあった (確かめていない参考値)。どの組にも位置合わせの証拠を書いていないので、時間の比較で pass になった組は無い。研究のコードは移さず、他のスキルのスクリプトも読み込んでいない。

## RS-07 で実装したこと (2026-12-03)

`remote-sensing-comparability` に、1 つの観測の分光指標の計算を足した (`scripts/spectral_indices.py`、`references/spectral-indices.md`、`assets/index-spec-example.json`)。入力は、RS-04 の変換と RS-05 の品質マスクを通した反射率と来歴。指標の時点間の差、合成、土地被覆の分類、位置合わせ、センサーの間の調和、変化の検出、面積の推定は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-IDX-01 | 6 つの正規化差 (NDVI、McFeeters の NDWI、MNDWI、NDBI、NDMI、NBR) を float64 で計算する。\|A + B\| が分析者の許容値 (根拠つき、既定なし) 以下なら無効。分母 0、0 でない許容値以下、負の分母、負の反射率、−1 未満と 1 超を数え、負の反射率を 0 にせず、指標を切り詰めない。分母で無効にした画素と入力の欠けを分ける | 既知解 (1/2、−1/3、−1/7、−1/5、1/5、5/7)、NDMI = −NDBI、境界の値、DEA Tools の式との照合、20 の変異のテスト | 実装済み (1 つの観測) |
| RS-SEN-01 | 帯の役割 (green、red、nir、swir1、swir2) を、Sentinel-2、Landsat 4〜7、8〜9 の帯の名前と番号に対応させ、来歴の名前と番号と照合する。B8A は別の構成でだけ使う | 役割の取り違え、B05、地表面温度で止まる。Landsat 9 と 7 の帯の番号 | 実装済み |
| RS-SEN-02 | ネイティブの解像度が違う帯は、最も粗い格子に、入れ子の格子で反射率を面積平均してから指標を計算する。細かい画素が 1 つでも無効なら無効。ファイルの画素がネイティブの解像度でなければ止まる (20 m の帯の 10 m のファイル) | 既知解、順序の逆転との違い、半画素のずれで止まる、GDAL の average との照合 | 実装済み (整数倍の入れ子だけ) |
| RS-QA-04 | 指標の前に、全ての帯で品質マスクの適用と来歴、同じ規則 (旗、QA のファイル、AOI) を確かめる。指標の画素の会計 (全画素 = AOI の外 + 中、中 = 有効 + 無効、無効 = 入力の欠け + 分母) | 会計の既知解、マスクなし、別のマスクの来歴、規則の違うマスクで止まる | 実装済み (撮影ごとの表は未実装) |
| RS-PHY-01 | 指標ごとに、観測する性質と解釈の限界を reference と来歴に書いた。NDVI は植生の量ではなく、NDBI は市街地の分類ではない | 文章 | reference だけ (現地の参照との照合は無い) |
| RS-VAL-01 | 指標の来歴 (定義と版、式、構成、帯、原製品、入出力の SHA-256、マスクの方針、格子、集約、許容値、会計、値域の診断、ライブラリの版) | テスト | 実装済み |

実データ (`GEOAI_REALDATA=1`): 東京の Sentinel-2 (2025-01-31、PB 05.11) で NDVI と NDWI は 10 m、SWIR を使う 4 つは 20 m (有効 9,904、入力の欠け 96 は SCL の雲。集約で欠けの混ざる粗い画素は 0)。近赤外が負の 41 画素で NDVI が −1 未満、NDWI が 1 超になった。京都の Landsat 9 の 6 指標と Landsat 7 の NDVI で、雲の影と SLC-off の fill が入力の欠けになった。琵琶湖の Landsat 8 と 9 の NDVI で分母の許容値を 1e-9 から 5e-2 まで変えると、分母で除く画素は Landsat 9 で 0 から 1,600、Landsat 8 で 0 から 1,600 に増え、Landsat 9 では残った画素の中央値も 0.61 から 0.33 に動いた。RS-03 の「−99〜108」は、Landsat 8 の最小 −99.0 と Landsat 9 の最大 107.8 を合わせた範囲だった。最適な許容値は決めていない。

後の時点間の比較への申し送り (RS-CMP-01 と RS-OCD-02 の続き): `compare_scenes.py verify` は、反射率のファイルの SHA-256 の集合を照合するだけで、どのファイルが before か after か、どの役割の帯かを照合しない。2 つの日付の指標を比べる段では、比較の判定、日付と役割ごとの反射率、指標の定義と版と構成、出力の格子、集約の規則、分母の許容値、最終の有効画素を照合する必要がある。指標を 2 つの日付で計算できたことは、比べてよい証拠にならない。

### RS-07-fix (2026-12-03)

- 定義: NDMI は USGS の Landsat の定義 (近赤外と約 1.6 µm の SWIR1)。Gao (1996) の NDWI は 0.86 µm と 1.24 µm を使い、厳密には同じ指標ではない (書誌は Crossref で確かめ、本文は読んでいない)。式と帯の対応は変えず、`spectral_indices.py`、reference、テストの注釈の記述を直した。
- 空間の単位 (RS-SEN-02、RS-CMP-01): `spectral_indices.py` と `compare_scenes.py` は、ネイティブの解像度 (メートル) と画素の大きさを比べる前に、ファイルの CRS がメートルの投影座標系であることを確かめる。経緯度、フィート、単位の名前が分からない CRS、CRS の無いファイルは、指標では止まり、比較では native_resolution が fail。回帰テスト (画素 10 度と 10 フィートの合成の場面、単位の判定) と、各スクリプトに 4 つの変異のテスト (8 つとも検出)。メートルであることは、投影の歪みが小さいことまでは保証しない (未確認のまま)。
- 制約: `spectral_indices.py` の値の要約 (中央値とパーセンタイル) は、全ての有効な画素の値を float64 でメモリに持つ (1 画素 8 バイト、Sentinel-2 の 1 タイルの 10 m の全画素で約 0.96 GB と作業の領域)。読み書きは帯ごとだが、統計はそうなっていない。今回は統計の計算を変えていない。
- 誤差の伝播: reference に、一般式 σ_I ≈ 2 √(B² σ_A² + A² σ_B²) / (A + B)² と、A = B のときだけの簡略式 √2 σ / (A + B) を分けて書いた (RS-08 で、簡略式の分母を絶対値 |A + B| に直し、最悪の向きの上限が 1 次の近似に対する上限であることを書き足した)。

## RS-08 で実装したこと (2026-12-03)

`remote-sensing-comparability` に、3 つ以上の観測の時間方向の中央値の合成を足した (`scripts/temporal_composite.py`、`references/temporal-compositing.md`、`assets/composite-spec-example.json`)。入力は、RS-04 の変換と RS-05 の品質マスクを通した反射率と来歴、全ての組の RS-06 の時間の比較の結果。中央値以外の合成 (medoid、最大の NDVI、best available pixel)、指標の合成、平滑化と補間、フェノロジー、変化点、位置合わせ、センサーの間の調和、再投影、分類、面積の推定は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-COMP-01 | 各撮影の最終の有効画素 (全ての帯で有限) を先に決め、画素ごとに有効な観測を集めて、帯ごとの中央値 (偶数なら真ん中の 2 つの平均、float64) をとる。全ての帯で同じ観測の集合を使い、全ての撮影で有効な画素の共通集合に限らない。負の値と 1 を超える値は残す。最低有効観測回数 (分析者の整数と根拠、既定なし) に満たない画素は NaN。観測の数、最初と最後の観測の番号、時間差の画像を出す | 既知解 (3 回、2 回の 0.4、5 回の中の無効、全て無効、1 つの帯だけ無効、番号と時間差)、xarray と numpy との照合、22 の変異のテスト | 実装済み (同じ衛星、センサー、処理系、解像度だけ) |
| RS-QA-04 | 撮影ごとの AOI の中の有効画素の数と割合、帯ごとの欠け、画素ごとの観測の数のヒストグラム。全画素 = AOI の外 + 中、中 = 0 回 + 最低回数未満 + 最低回数以上。撮影ごとの有効の和 = 観測の数の和 | 会計の既知解 | 実装済み (撮影の割合で除く規則は作らない) |
| RS-CMP-01 の続き | 合成の前に、撮影の日時 (製品のメタデータから。STAC の datetime と、それを渡した supplement は使わない)、期間 (UTC、開始を含み終了を含まない)、撮影の重複 (別の配信元の同じ製品、原版と再処理版)、衛星とセンサーと処理系、組ごとの再検査を確かめる。全ての組に時間の比較を求め、目的、必須の検査、役割ごとのファイル (前後と帯)、manifest の製品と日時、帯、AOI を照合する。SHA-256 の集合が同じでも役割が違えば止まる。判定は記録の総合ではなく必須の検査から決め直す。どれかの組が fail か abstain なら合成しない | 異常系のテスト (重複、期間、STAC の日時、別の衛星、処理系、格子、マスクの規則、書き換えた反射率、帯の役割を入れ替えた比較、足りない組、別の AOI、総合だけ pass の比較) | 実装済み (全ての組の pass を求めるのはこの版の保守的な規則) |
| RS-VAL-01 | 合成の来歴 (観測の表と撮影の日時の出どころ、重複の検査、組ごとの判定と SHA-256、会計、観測の数と時間差の診断、値の診断、メモリとブロック、全ての入出力の SHA-256、版、適用できない条件、未検証の事項)。合成が特定の日時の観測ではないことを来歴とラスタのタグに書く | テスト | 実装済み |
| RS-PHY-01 の続き | 帯ごとの中央値は観測されていないスペクトルになりうる。反射率の中央値の指標と、撮影ごとの指標の中央値は一般に一致しない | 既知解 (赤 0.2、近赤外 0.5 はどの撮影にも無い。NDVI 3/7 と 1/2) | reference だけ (指標の合成は作らない) |

メモリ: 全ての撮影の全ての画素を一度に読まず、予算に合わせたブロックで読む。見積もりは 1 画素 8 × 観測 × 帯 + 2 × 観測 + 40 × 帯 + 256 バイトと GDAL のキャッシュ 16 MiB。tracemalloc で、ブロックの numpy の配列の量が見積もり以下だった。5 観測、2 帯、1000 × 1000 画素の合成のデータで、予算 64 MiB (9 ブロック) と 1 GiB (1 ブロック) の出力が一致し、最大の RSS は 125 MiB と 243 MiB (読み込みの直後は 54 MiB) だった。64 MiB では、見積もりの外 (データセットの状態など) の分だけ予算を約 7 MiB 超えた。

実データ (`GEOAI_REALDATA=1`): 合成の前に、東京の 2 km 四方の S2B、相対軌道 74、PB 05.11 の 2025-01-21 (雲)、01-31、02-10、期間 2025-01-15〜02-15、最低 2 回と決めた。3 つの組の時間の比較は、どれも位置合わせの証拠が無いことだけで abstain (両方で有効は 5,120、5,064、39,220 画素) で、合成は止まった (status not_comparable)。位置合わせの証拠は作っていない。実データでは合成まで進んでいない。同じ 01-31 の製品を Planetary Computer と Earth Search から取ると、同じ撮影の重複として止まった。合成の数値の正しさは、既知解と xarray との照合で確かめた。

申し送り: 合成の実データでの確認には、位置のずれの測定 (RS-REG-01) が要る。全ての組の pass を求める規則では、共通の有効画素の無い組 (片方がほぼ全て雲) があるだけで合成できない。基準の観測との組だけで足りるかは、位置合わせの方法と合わせて決める。

## G-09 (基礎的 GIS の強化) で足したこと (2026-12-03)

`remote-sensing-comparability` に、指標の時点間の差 (`scripts/index_change.py`)、閾値の分類 (`scripts/classify_raster.py`)、区域の集計 (`scripts/zonal_summary.py`) を足した (`references/index-change.md`、`assets/thresholds-dnbr-key-benson.json`)。差は、同じ反射率の時間の比較が pass のときだけ出し、2 つの指標の反射率を比較の前と後のファイルに帯の役割ごとに結ぶ (RS-07 の申し送りの照合)。符号と尺度、閾値の表の出典と限界、最小の有効画素の数に既定値は無い。変化の検出 (差を地表の変化と判定すること)、閾値の較正、撮影の選び方は、まだ無い。実データでは、東京の 2 つの日付の比較が位置合わせの証拠の無さで abstain になり、差も abstain になった。

## RS-09 で実装したこと (2026-12-04)

新しいスキル `map-area-estimation` を足した (`scripts/area_estimate.py`、`references/stratified-area-estimation.md`、`references/accuracy-assessment.md`、`references/sampling-and-response-design.md`、`assets/area-estimate-spec-example.json`、`assets/olofsson-2014-example.json`)。分類した地図の画素を数えた面積 (`mapped_area`) と、確率標本の参照ラベルで誤りを調整した面積 (`error_adjusted_area_estimate`) を、別の名前で出す。扱う設計は、有限母集団、等積の評価単位、地図のクラスを層にした層別の非復元単純無作為抽出、排他的な分類だけ。抽出はしない (設計済みの標本を受け取る)。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-ACC-01 | 面積の割合の誤差行列 (式 (4))、全体、利用者、生産者の精度と、誤分類と見落としの誤り。分散は層ごとの有限母集団補正を含み、原著の式 (5)〜(7) の補正なしの形を並べる。生産者精度の分散は比の線形化 (式 (7) に補正) | 2 層の手計算、原著の Table 8 と 9 と第 5 節の再計算、全標本の列挙 (全体と利用者は不偏、生産者は不偏でない)、samplics 0.6.0 との照合 (相対 10⁻⁸) | 実装済み |
| RS-AREA-01 | 地図の面積と調整した面積と、補正ありと補正なし (式 (10)) の SE、正規近似の区間。全数の層、標本 1 の層、標本の無い層、標本に無いクラス、範囲を超える区間を書き分ける | 既知解、列挙 (面積の割合と分散の推定の不偏)、被覆率の模擬 (十分な標本 0.933、まれなクラス 0.458)、28 の変異のテスト | 実装済み |
| RS-AREA-02 | 標本が無ければ地図の面積だけを出し、終了コード 4。標本の無い層があっても調整した面積を出さない。別の地図製品の参照と、学習に使った参照は止まる | テスト、実データ (WorldCover、東京の窓) | 実装済み |
| RS-AREA-03 | 評価単位の面積の求め方 (等積の投影、縮尺の誤差の上限、出典の記述) と根拠を必須にする。経緯度は止まる。地図のラスタを渡すと、層の単位を数え、pyproj の面積の縮尺を 5 × 5 点で確かめ、NoData を除いた単位として会計する | テスト (EPSG:6933、UTM 54N)、実データ (経緯度は止まり、ランベルト正積方位図法で数えた) | 実装済み |
| RS-ACC-03 | 応答の設計の項目 (参照の源、判読の手順、一致の規則、学習との独立とその根拠、参照が地図より正確な根拠、別の地図製品でないこと) を必須にする。中身は記録だけ | テスト (欠けたら止まる) | 一部 (参照ラベルの記録の形と判読者の一致は無い) |
| RS-ACC-02 | 無し (標本の大きさと層への割り当ての計画) | | 未実装 |

原著との照合: Table 9 は小数 4 桁で全て一致し、第 5.2.2 節の 4 クラスの面積と区間は丸めの範囲で一致した。本文の食い違いは 3 つ。S(Â_1) の 34,097 画素は 34,907 の誤植 (本文の半幅 68,418 画素は 34,907 と合う)。森林減少の面積の 0.024 × 10,000,000 = 235,086 は、2 回丸めた割合と丸める前の画素の数が混ざっている。森林増加と維持された非森林の生産者精度の半幅 (本文 0.23 と 0.01) は、式 (7) と samplics の両方で 0.254 と 0.018 になり、再現できなかった。推定式は変えていない。

実データ: 既存の課題で使う ESA WorldCover 2021 (v200) の東京の窓には、確率標本で集めた独立の参照ラベルが無いので、調整した面積は推定していない。別の土地被覆の製品を正解とせず、無作為な座標を作って評価したともしていない。経緯度のラスタは止まり、ランベルト正積方位図法に投影すると地図の面積だけを出した (市街地 58.49 km²、合計 80.45 km²。経緯度の格子の楕円体の面積と +0.1%)。公開された確率標本の参照データは、この作業では探して入手していない。

### RS-09-fix (2026-12-04)

推定量と既知解は変えず、入力の検査と推定できないときの出力を直した。標本の無い層の面積の割合の行を、0 ではなく null にした (単位の無い層の 0 とは `row_status` で区別)。分散の推定が 0 になる理由 (全数、標本内に変動なし、比の線形化の退化) を、面積だけでなく全体、利用者、生産者の精度でも出し、全数のときだけ点の区間を出す。区間が 1 つでも null なら終了コード 3。面積の縮尺の誤差は、ラスタの範囲の 5 × 5 点の診断として出し (`areal_scale_diagnostic`)、範囲全体の上限は証明していないと書く。ラスタが無ければ、書いた上限を確かめたとしない。ラスタの NoData の値、内部のマスク、仕様の NoData を照合し、重なりを 1 度だけ数えて、全画素 = 母集団の単位 + 除いた単位を確かめる。複数のバンドと整数でない型は止まる。仕様の有限でない数、0 以下の単位の面積、単位の無い母集団、層の定義の重複、負の除外、不正な包含確率と許容値は止まる。出力は新しいフォルダだけで、一時のフォルダから名前を変えて作り、拒んだ実行は `report.json` だけを残す。原著の数値例、350 通りの列挙、samplics との照合、被覆率 (0.933、0.458)、実データの数字は変わらなかった。変異のテストは、RS-09 の 28 を入れ直し、新しい 25 を足した 53 の全てを検出した。

## RS-10 で実装したこと (2026-12-04)

`remote-sensing-comparability` に、同じ格子の 2 つの観測の位置のずれ (平行移動) の測定を足し (`scripts/measure_registration.py`、`references/image-registration.md`、`assets/registration-spec-example.json`)、その報告を `compare_scenes.py` の alignment の証拠として結び付けた。画像の位置の補正、回転や変形、センサーの間の位置合わせ、絶対的な測位の精度は、まだ無い。

| 項目 | 実装したこと | 確かめ方 | 状態 |
|---|---|---|---|
| RS-REG-01 | 空間的に散らばった測定窓 (測る前に決めた格子) ごとに、両方で有効な画素だけのマスクつきの正規化相互相関を、探索半径までの整数の変位で全て計算し (FFT を使わず折り返しなし、NaN を 0 にしない)、放物線でサブピクセルを求める。有効割合、テクスチャ、ピーク、曖昧さ (主ピーク以外の局所の極大)、探索の境界で窓を除き、理由を残す。大域は採用した窓の中央値、散らばりは中央値からの距離。窓の余裕は合成でのユークリッドの誤差から、放物線 0.2、整数 0.9 画素 (RS-10-fix。版 1 は軸別の最大から 0.15 と 0.5)。検証した条件の外は abstain。判定は許容と余裕と散らばりと窓の数と象限から pass、fail、abstain で、pass には全ての採用した窓が余裕を含めて許容に収まることが要る。規約 (変位は移動側 − 基準、補正量はその反転、x は列、y は行、投影座標の変位) を報告に書く | 既知解 (変位 0、整数、正負、0.25〜0.75、輝度の変化、雑音、雲、マスクの形、局所の変化、一様、周期、有効の不足、探索の外、左右で違う変位、中央値 0 で局所が大きい)、合成の掃引 (軸別の最大 0.141、ユークリッドの最大 0.142、許容を超える変位の pass 0)、RS-10-fix の回帰 (斜めの変位、x と y の両方の誤差、中央値 0 で一部の窓が許容の外、許容の境界、検証していない条件、同率と平らなピーク)、scikit-image 0.26 との照合、変異のテスト (RS-10 は 17、RS-10-fix で作り直した 31、全て検出) | 実装済み (平行移動、同じ格子、1 つの帯) |
| RS-REG-01 の接続 | `compare_scenes.py` の alignment が報告を読み、報告の SHA-256、before と after の反射率の SHA-256 と原製品、帯、格子で結び付ける (合わなければ止まる)。方法の版、AOI、測っていない帯の根拠、許容で abstain。報告の fail と abstain は pass にしない。書いた証拠は `declared_by_analyst` として残し、測った証拠 (`measured_registration_report`) と分ける | 結び付けのテスト、変異のテスト (RS-10 は 9、RS-10-fix で作り直した 13、全て検出) | 実装済み |
| RS-REG-02 | 無し (ずれによる偽の変化の縁の診断) | | 未実装 |

実データ (`GEOAI_REALDATA=1`、規則は最初の実行の前に固定): S2B 2025-01-31 の 2 つの配信元は、変換後の反射率がバイト単位で同じで、同じ画像を 2 つの役割に入れたとして止まった。S2A 2021-02-06 の原版と再処理版は、近赤外で −0.372, −0.048 画素 (大きさ 0.375) の fail。RS-06 の作業用の試算 (約 0.37 画素、未検証) と大きさが近いが、方法は参考値に合わせていない。S2B 2025-01-31 と 02-10 は 0.017, −0.033 画素の pass。測定の証拠で時間の比較が初めて pass になり、`index_change.py` が dNDVI を出した (両方で有効 39,181 画素、平均 0.027)。2025-01-21 を含む 2 つの組は、雲で有効割合 0.8 に届く窓が無く abstain。3 つの組が全て pass にならないので、合成 (RS-08) は実行していない。

scikit-image 0.26.0 の `phase_cross_correlation` は、マスクを渡すと整数だけ (upsample_factor は使われない)。マスクなしで 48 画素の窓をそのまま渡すと、切り出しの縁のため既知の変位から最大 1.66 画素外れ、平均を引いてハニングの窓を掛けると 0.08 画素以内だった。AROSICS 1.14.0 は GDAL の Python 拡張のビルドに失敗して入らず、照合していない。既存の SAR のスクリプトの `shift_between` は、NaN を 0 に置き換えてから位相相関をとる。マスクの縁を地物として照合しうるので、光学のこの実装では使っていない (SAR の側は変えていない)。

### RS-10-fix (2026-12-04)

測定の方法 (マスクつきの相関の全探索と放物線) は変えず、誤差の尺度と判定の条件を直した (方法の版 2)。判定は変位の大きさをユークリッド距離で測るのに、精度は軸別の最大の誤差で決めていた。同じ掃引を 2 つの尺度で記録し直すと、窓の誤差の最大は軸別 0.141、ユークリッド 0.142 (RMSE 0.042 と 0.047)、整数のピークは軸別 0.5、ユークリッド 0.707 だった。窓の余裕 P をユークリッドの最大 × 1.25 を 0.05 に切り上げた値 (放物線 0.2、整数 0.9 画素) にし、経験的な余裕で実画像の上限ではないと書いた。検証した条件の外は、0.5 画素に戻さず abstain。中央値の余裕は 2 軸の標準誤差を合わせた U = P + 2 × √(se_x² + se_y²) にした (掃引で中央値の誤差が U を超えたことは無い)。pass には、全ての採用した窓で |d| + P が許容以下であることを足し、|d| − P が許容を超える窓が 1 つでもあれば、中央値によらず pass にしない。比較の検査は版 1 の報告を未知の版として abstain にする。

回帰のテストに、斜めの整数とサブピクセルの変位、x と y の両方の誤差、中央値がほぼ 0 で一部の窓が許容の外、許容の境界 (pass と fail)、検証していない条件、同率と平らなピークを足した。変異のテストは作り直した 44 (測定 31、結び付け 13) の全てを検出した (最初の実行で見逃した 5 つはテストを足した)。

実データは同じ観測、測定窓、許容で再実行した。S2A 2021-02-06 の原版と再処理版の近赤外は fail から abstain に変わった (信頼できる超過の窓が 2 から 1 になり 1/16 は 0.1 以下、中央値 0.375 − U 0.288 は許容 0.3 を確かに超えない。超過の窓があるので pass にしない)。赤は fail のまま。S2B 2025-01-31 と 02-10 は、窓の大きさの最大が近赤外 0.086、赤 0.083 で余裕 0.2 を足しても 0.3 以下なので pass のまま、比較の総合も pass で、dNDVI は同じ値 (両方で有効 39,181 画素、平均 0.027) だった。雲の多い組は abstain のまま。判定を保つために許容や条件は変えていない。

## RS-11 で統合し監査したこと (2026-12-04)

RS-01〜10-fix の光学の処理を、入力まで遡れる 1 つの流れとして監査し、継ぎ目の照合を足した。新しいスキル、変化検出のアルゴリズム、統合の実行の枠組みは作っていない。流れと来歴の形、各段の検査は `remote-sensing-comparability` の [index-change](../.agents/skills/remote-sensing-comparability/references/index-change.md)。

### 監査した処理 (入出力、来歴、検査すること、検査しないこと)

| 処理 | 入力 → 出力 (来歴) | 検査すること | 検査しないこと |
|---|---|---|---|
| `compare_scenes.py` | 2 観測の反射率、来歴、品質マスクの来歴、メタデータ → manifest、`comparability.json`、共通有効マスク | 来歴と SHA-256、放射量、センサー、処理系、格子、ネイティブの解像度、位置合わせの証拠 (RS-11 で帯ごと)、時間と角度、マスクの規則、共通有効画素 | 位置のずれそのもの (別の段)、BRDF、調和 |
| `measure_registration.py` | 1 帯の 2 観測 → `registration_report.json` | 入力の来歴と格子、窓ごとの採用、ユークリッドの余裕での判定 | 回転と変形、帯の間、補正 |
| `spectral_indices.py` | 1 観測の帯 → 指標と `spectral_index.json` | 帯の役割と番号、原製品、マスクの規則、格子、分母 | 2 日付の比較可能性 |
| `temporal_composite.py` | 3 つ以上の観測と全ての組の比較 → 中央値の合成 | 組ごとの役割と判定 | RS-11 では変えていない |
| `index_change.py` | 2 つの指標の来歴と比較 → 差と `index_change.json` (版 2) | 下の表 | 地表の変化の意味、季節や土壌水分の補正 |
| `classify_raster.py` | 差か指標とその来歴、閾値の表 → `classes.tif`、`legend.csv`、`classes.json` (版 2) | SHA-256 (パスによらず)、量と符号と尺度と定義、閾値の有限性と範囲と重なりと名前、格子と型、NoData と内部のマスク、面積の会計 | 閾値の較正、分類の正しさ |
| `zonal_summary.py` | 分類か指標とその来歴、区域 → CSV と報告 (版 2) | 来歴と凡例の SHA-256、NoData の符号、区域の CRS と ID と型と妥当性、内部のマスク、最小の有効画素と割合、重なり、行列式のセルの面積 | 等積 (投影平面の面積だけ) |
| `area_estimate.py` (map-area-estimation) | 分類のラスタ、仕様、標本 → 地図の面積と調整した面積 | NoData の一致、層の単位の数、面積の縮尺の診断、確率標本 | (RS-11 では変えていない) |
| `land_cover_transition.py` (raster-data-integration) | 2 つの分類図 → 遷移の行列 | 同じ格子、整数、分類体系か対応表、NoData の会計 | 光学の指標の差の流れには入らない。RS-11 では変えていない |

### 直した問題

| 項目 | 前 | 後 |
|---|---|---|
| 位置合わせの証拠 | 1 つの報告と、残りの帯の `other_bands_rationale` だけ | 帯ごとの報告 (`registration_reports`) を、SHA-256、方法の版、原製品、役割、帯の名前と番号、反射率と品質マスクの来歴、格子、AOI、許容、判定で照合。測っていない帯は `not_measured` か `declared_by_analyst`。`coverage` で全帯の実測と区別 |
| `index_change.py` の結び付け | 来歴の kind と status、SHA-256 の集合からの役割、manifest が無ければ日時なしで続行 | schema_version、定義の版と式、実際のラスタの格子と型、manifest の存在と SHA-256 (無ければ止まる)、役割ごとの帯の番号と 3 つのファイルの SHA-256、原製品と日時の順、AOI の一致、集約した指標は扱わない |
| 共通有効マスク | 使っていなかった (指標の有効画素だけ) | 分析用のマスクを、その比較の SHA-256、格子、AOI、反射率の役割と照合して使う。診断用は止まる。差 = AOI ∩ マスク ∩ 両日の有効な指標 |
| 旧い位置合わせ | 比較の判定をそのまま使う | 帯ごとの検査より前の比較と旧い方法の版の報告は abstain |
| 画素の会計 | 指標の有効性だけ | AOI の外、比べられない、分母で除いた (前、後、両方)、差。指標だけの会計も並べる |
| `classify_raster.py` の来歴 | パスが同じなら SHA-256 が違っても通す。来歴は任意 | 来歴は必須で、SHA-256 を必ず照合 (移しただけは記録して通す)。版、定義、格子も照合 |
| 分類の NoData | ファイルに NoData を書かず、面積の推定が止まった | NoData 255 をメタデータに書く。未分類 0 と別。内部のマスクと NoData の値は 255 |
| 閾値の表 | 順と重なりだけ | 有限の数、量の範囲、一意の名前、`change` の旗。Key と Benson は NBR の前 − 後だけで、一般の変化に使わない |
| 面積 | `|a × e|` のセルの面積、種類を書かない | 行列式。投影平面の面積と明記し、地表の面積と調整した面積と区別。AOI、比べられる、変化、変化なし、未分類、観測不能の会計 |
| `zonal_summary.py` | 来歴なし、区域の型と妥当性と重なりを見ない | 来歴と凡例の照合、区域の検査、重なりの報告 (全体を足さない)、有効割合 |
| 変異の再現 | 台本が残らず、次の回で推測して作り直した | `tools/mutate.py` と定義 (`docs/remote-sensing-pipeline/mutations-rs11.json`)。定義が今のコードに合わなければ止まる |

### 確かめ方

- 通しの既知解 (`test_change_pipeline.py`): DN から区域まで。会計、差の値、分類、面積、重なる区域、同じ格子で地物がずれた画像で止まること。面積の推定への接続はスキルの外のテスト (`docs/remote-sensing-pipeline/test_change_area_estimate.py`) で、標本なしは地図の面積だけ、標本ありは調整した面積。
- 外部の照合: numpy の差、shapely の点の包含と多角形の面積、numpy の分類 (`test_change_pipeline_crosscheck.py`)。
- 変異のテスト: 48 (任務の 13 の型を 26 で、残りは各段の照合)。最初の実行で 4 つを見逃し (別の AOI の比較、比較の側の診断用マスク、manifest の SHA-256、指標の格子)、どれも別の規則が同じ入力を別の理由で止めていて、テストが理由を確かめていなかった。理由の文を求めるテストに直し、最後のテストで 48 の全てを検出した。
- 実データ (東京の S2B 2025-01-31 と 02-10、規則は実行の前に固定): 近赤外と赤の位置のずれが pass、比較が pass (`measured_all_bands`)、dNDVI 39,181 画素 (比べられない 780、分母 39)、±0.10 の区分で変化 633,900 m²。閾値 ±0.05〜±0.20 で 338,600〜951,400 m² (信頼区間ではない)。大田区で集計。面積の推定へは地図の面積だけ (標本なし)。UTM 54N の面積の縮尺のずれは診断の 25 点で 0.0005。等積の投影への再投影はしていない。

### 確かめていないこと

- 実データの地表の変化の正しさ、最適な閾値 (現地の正解が無い)。dNDVI の区分は探索的で、土地被覆の変化や再開発の面積ではない。
- 季節、植生の状態、土壌水分、太陽の角度、残った雲や影が差に与える大きさ。
- 位置合わせは測った窓と帯についてのもの。帯の間の位置合わせは測っていない。
- 解像度の違う帯を集約した指標の時点間の差 (扱わない)。
- 実データは東京の冬の 1 組だけ。

## 対応状態の言葉

| 状態 | 意味 |
|---|---|
| `already-covered` | 既存のスキル、reference、script、test で扱えている。根拠のファイルを書く |
| `extend-existing` | 既存のスキル (または dataset-discovery のカード) に reference や script を足せば扱える |
| `new-skill` | 答える問いが既存のどのスキルとも違うので、新しいスキルで扱う |
| `reference-only` | 手順は変えず、読む資料として残す。確かめた事実か、確かめていない注意 |
| `out-of-scope` | このリポジトリの今の範囲の外 (Earth Engine の固有の手順、深層学習の基盤モデルなど) |
| `unresolved` | 方法や根拠が決まらず、もっと調べるか測るまで判断しない |

台帳の「既存」の欄の `projects/` のファイルは、個別の研究のコードで、スキルではない。スキルの手順は、それを前提にしない。

各項目の見出しが項目 ID。「上流」の欄のパスは、全て上流の `b3a642d` のファイル (`skills/<名前>/` と `evals/cases/<名前>/` の、名前の部分から書いた)。「状態」は推奨で、次の実装で変えてよい。

## 台帳

### 観測物理と測定対象

#### RS-PHY-01 指標は現象そのものではない

- 上流: `remote-sensing-analysis/SKILL.md` の Spectral indices、`evals.json` の `vague-imagery-analysis`、`cross-sensor-drought-comparability`
- 問い: 「植生の状態」「干ばつ」を、NDVI などの 1 つの指標で測ったと言えるか
- 既存: `data-variable-semantics/SKILL.md` (変数が問いの言葉と同じものを指すかを、定義と実データで照合する)
- 確認できたこと: 照合の手順は変数一般について書かれていて、画像の指標の例は無い
- 不足: 指標と現象の対応 (何に感じ、何に感じないか) と、地上の参照で確かめる手順
- 根拠: 上流の記述。NDVI と現象の対応の文献は、この調査では読んでいない
- 未検証: 指標ごとの感度の文献
- 統合先: 新しい光学の前処理のスキルの reference (指標の章)。変数の照合の手順は既存のまま使う
- 実装: 指標ごとに、何を測るか、混同しやすいもの、季節の依存を書いた reference
- テスト: 文章なので無し。評価課題で、指標の値を現象と書き換えないかを見る
- 状態: `reference-only`

#### RS-PHY-02 センサーの解像度を超える主張

- 上流: `remote-sensing-analysis/SKILL.md` の Execution contract (claims beyond sensor resolution)
- 問い: 画素より小さいもの、最小の地図化の単位 (MMU) より小さい塊を、結論に使ってよいか
- 既存: `data-quality-audit/SKILL.md` の手順 2 (名目の細かさ、ラスタの画素の大きさと、実際の正確さを分ける)
- 確認できたこと: 名目と実際の細かさを分ける観点はある
- 不足: 画像の変化の塊の大きさの下限 (MMU) と、混合画素の扱い
- 根拠: 上流の記述
- 未検証: MMU をいくつにするかの根拠
- 統合先: 光学の変化検出のスキル
- 実装: 変化の塊の面積の分布と、MMU で除いた塊の数を出す
- テスト: 合成の塊で、MMU より小さい塊が除かれて数えられること
- 状態: `new-skill`

### 放射量と反射率の変換

#### RS-RAD-01 Sentinel-2 L2A の値から反射率へ

- 上流: `remote-sensing-analysis/SKILL.md` の The Sentinel-2 baseline discontinuity、`evals.json` の `baseline-offset-trap`
- 問い: L2A の整数の値を、どう反射率に直すか
- 既存: スキルには無い。`projects/_tameike/tameike-sar-water-area/scripts/analyze.py` の `s2_arrays` と `projects/_urban/chishirodai-sar-redevelopment/scripts/03_s2.py` が、STAC の `s2:processing_baseline` が "04.00" 以上なら 1000 (0.1) を引く (テストは `projects/_tameike/tameike-sar-water-area/scripts/test_analyze.py` の `test_s2_arrays_ndwi_and_the_baseline_offset`)
- 確認できたこと: 2 つの研究は、撮影日ではなく処理基準で決めている。ただし値は 1000 に固定で、製品のメタデータの `BOA_ADD_OFFSET` を読んでいない。処理基準を文字列で比べている
- 不足: 製品ごとに `BOA_ADD_OFFSET` と `QUANTIFICATION_VALUE` を読む手順。読めないときに止まること
- 根拠: 反射率 = (値 + BOA_ADD_OFFSET) / QUANTIFICATION_VALUE (EOReader の議論と上流の記述。ESA の担当者は製品仕様書の式の括弧の抜けを認めた)。BOA_ADD_OFFSET が −1000 であることは ESA の告知。測ったこと 4 で、引くか引かないかで NDVI の差が −0.040 と −0.227 になった
- 未検証: BOA_ADD_OFFSET が帯ごとに違う値をとりうるか (上流は帯ごとと書き、ESA の担当者は固定と書いた)。製品仕様書の本文は読んでいない
- 統合先: 光学の前処理のスキル (反射率への換算)
- 実装: item の処理基準、配信元、`raster:bands`、製品のメタデータから、換算に使う値と、その出どころを 1 行ずつ書き出すスクリプト
- テスト: 処理基準 02.12、04.00、05.11 の合成の item で、引く量が変わること。メタデータに値が無いときに止まること。処理基準 "10.00" のような 2 桁の版でも文字列の比較で誤らないこと
- 状態: `new-skill`

#### RS-RAD-02 撮影日でオフセットを決めない (再処理)

- 上流: `remote-sensing-analysis/SKILL.md` (Record the processing baseline of every scene)、`evals.json` の `offset-applied-to-harmonized-source`
- 問い: 2022-01-25 より前の撮影なら、オフセットは無いと言えるか
- 既存: 無し (2 つの研究は処理基準で決めている)
- 確認できたこと: 測ったこと 1。Collection 1 の再処理で、2015〜2021 年の撮影も PB 05.00 になる (SentiWiki)。同じ撮影に、オフセットの無い版とある版が並んでいる
- 不足: 撮影日でなく、item ごとの処理基準と配信元の状態で決める規則
- 根拠: SentiWiki、測ったこと 1
- 未検証: 各配信元が、どの撮影を再処理版に置き換えたか、または並べているかの全体
- 統合先: 光学の前処理のスキル
- 実装: RS-RAD-01 と同じスクリプトで、撮影日を判定に使わないこと
- テスト: 2021 年の撮影で PB 05.00 の合成の item が、引かれること
- 状態: `new-skill`

#### RS-RAD-03 配信元の補正済みのアセットと二重の適用

- 上流: `remote-sensing-analysis/SKILL.md` (Do not correct twice)、`evals.json` の `offset-applied-to-harmonized-source`、`change-detection` の `harmonized-collection-double-correction`
- 問い: 配信元がすでにオフセットを引いているか。引いているのに、記述どおりにもう一度引いていないか
- 既存: 無し。`dataset-discovery/references/planetary-computer/` に Sentinel-2 L2A のカードは無い (`.agents/skills/TODO.md` の未完の項目)
- 確認できたこと: 測ったこと 2、3、4。Planetary Computer は原本の値で、STAC に記述が無い。Earth Search の Collection 1 は原本の値で、記述 −0.1 が値と合う。Earth Search の `sentinel-2-l2a` は値を補正済みで、記述は −0.1 のまま。記述どおりにすると 27 万画素の反射率が負になった
- 不足: 配信元ごとの事実 (データセットのカード) と、記述を信じる前に値で確かめる手順 (同じ撮影の別の配信元との差、暗い水面の値、負の反射率の割合)
- 根拠: 測ったこと 2〜4。Earth Engine の HARMONIZED の説明。EOReader の議論 (`boa_offset_applied` は安定していないという報告)
- 未検証: Earth Search の `earthsearch:boa_offset_applied` の公式の定義。Earth Search の補正済みの item で、値の範囲の下限 (負の反射率を 0 に切ったか)
- 統合先: `dataset-discovery/references/` に配信元ごとの Sentinel-2 L2A のカード (Planetary Computer、Earth Search の 2 つのコレクション)。手順は光学の前処理のスキル
- 実装: カード 2〜3 枚。前処理のスキルに、同じ撮影の 2 つの配信元の差を測る確かめ方
- テスト: カードには測った日と item ID。スクリプトには、補正済みの値に offset を当てたときに負の反射率の割合で止まる (または警告する) 合成のテスト
- 状態: `extend-existing`

#### RS-RAD-04 Landsat Collection 2 Level-2 の尺度とオフセット

- 上流: `remote-sensing-analysis/SKILL.md` (Landsat Collection 2 L2 needs its scale factors applied)、`google-earth-engine/SKILL.md` (optical `*0.0000275 - 0.2`)
- 問い: Landsat の L2 の値を、地表面反射率と地表面温度に直す式は何か
- 既存: `dataset-discovery/references/planetary-computer/landsat-c2-l2.md` の「地表面反射率の尺度と QA (Landsat 4〜7)」(2026-10-28 に確かめた)。`projects/_bear/beech-masting-satellite-proxy/scripts/landsat.py` とそのテスト `test_landsat.py`
- 確認できたこと: カードに反射率の式、fill、有効範囲 (DN 7273〜43636) がある。Planetary Computer の Landsat 9 の item (`LC09_L2SP_107035_20240518_02_T1`) の `raster:bands` も scale 2.75e-05、offset −0.2、nodata 0 だった
- 不足: カードは Landsat 4〜7 の反射率だけ。Landsat 8〜9 と、地表面温度 (×0.00341802 +149.0、K) が無い
- 根拠: USGS の Level-2 の頁
- 未検証: USGS の頁の有効範囲 (1〜65455) とカードの有効範囲 (7273〜43636) の違い (カードの値は反射率で −0.0〜1.0 になる範囲を DN に直したものと読める。未確認)
- 統合先: dataset-discovery の Landsat のカード
- 実装: カードに Landsat 8〜9 と地表面温度の節を足す
- テスト: カードの事実は item で確かめる。換算の関数は、光学の前処理のスキルに置き、DN 7273 と 43636 が反射率 0 と 1 付近になる手計算のテスト
- 状態: `extend-existing`

#### RS-RAD-05 TOA (L1C) と地表面反射率 (L2A) を混ぜない

- 上流: `remote-sensing-analysis/SKILL.md` の Processing-level discipline、`evals.json` の `mixed-level-trap`
- 問い: 処理の段の違う画像を、1 つの合成や時系列に入れてよいか
- 既存: 無し
- 確認できたこと: 上流は L1C について「Indices OK-ish」と書く。L1C にも PB 04.00 から RADIO_ADD_OFFSET (−1000) がある (ESA の告知) ので、L1C の指標も換算を誤れば壊れる。上流の書き方は、この点を落としている
- 不足: 処理の段を item ごとに記録し、混ざれば止める手順
- 根拠: ESA の告知
- 未検証: L1C で指標を計算してよい条件
- 統合先: 光学の前処理のスキル
- 実装: 換算の記録に処理の段を入れ、2 つの段が混ざれば止める
- テスト: L1C と L2A の合成の item を渡すと止まること
- 状態: `new-skill`

#### RS-RAD-06 scale と offset をどこから読むか (ファイルと STAC)

- 上流: `remote-sensing-analysis/SKILL.md` の Pitfalls (Computing indices on integer DNs without scale factors)
- 問い: scale と offset は、ファイルのメタデータ、STAC の `raster:bands`、製品の XML のどれから読むか
- 既存: `raster-data-integration/references/raster-semantics.md` の「scale と offset」(rasterio の `read()` は scale と offset を当てない。rasterio 1.4.1、2026-10-14)。`raster-data-integration/scripts/inspect_raster.py` が scale と offset を出す
- 確認できたこと: 意味の決まったラスタについては、ファイルのメタデータの扱いが確かめてある
- 不足: 衛星画像では、ファイルに scale と offset が無く (Planetary Computer の Sentinel-2)、STAC の記述が値と食い違うこと (RS-RAD-03)
- 根拠: 測ったこと 3
- 未検証: odc-stac や stackstac が `raster:bands` の scale と offset を既定で当てるか (上流の例のコードは odc-stac で読み、換算を書いていない)
- 統合先: 光学の前処理のスキルの reference (読み込みの道具の挙動)
- 実装: 道具ごとの既定を測った表
- テスト: 道具ごとに、同じ item を読んで値を比べる照合 (外部のデータを読むので `GEOAI_REALDATA=1` のときだけ)
- 状態: `reference-only`

### センサーと製品の違い

#### RS-SEN-01 Landsat の帯の番号はセンサーで違う

- 上流: `remote-sensing-analysis/SKILL.md` (NIR is B8 on Sentinel-2, B5 on Landsat 8/9)
- 問い: 「4 番と 3 番で NDVI」は、どのセンサーで正しいか
- 既存: Landsat のカードに Landsat 4〜5 TM の帯の名前 (blue、green、red、nir08、swir16、swir22) がある。Planetary Computer の Landsat のアセットは名前 (red、nir08) で引けるので、番号の取り違えは名前で避けられる
- 確認できたこと: USGS の FAQ の表
- 不足: Landsat 8〜9 の番号と名前の対応がカードに無い
- 根拠: USGS の FAQ
- 未検証: 無し
- 統合先: dataset-discovery の Landsat のカード
- 実装: センサーごとの番号と名前の表
- テスト: 無し (カードの事実)
- 状態: `extend-existing`

#### RS-SEN-02 Sentinel-2 の帯ごとの解像度と再標本化

- 上流: `remote-sensing-analysis/SKILL.md` の Pitfalls (B11/B12 are natively 20 m)
- 問い: 10 m と 20 m の帯を組み合わせるとき、どう 1 つの格子にそろえるか
- 既存: `raster-data-integration/references/resampling.md` (方法ごとの値と総量の変わり方。クラスは最近傍か最頻)。`projects/_urban/chishirodai-sar-redevelopment/scripts/01_fetch_s2.py` は 20 m の帯と SCL を 10 m の窓に最近傍で読み、最初の帯が 10 m でなければ止める
- 確認できたこと: クラス (SCL) を最近傍で写すことは、既存の reference の結論と合う
- 不足: 反射率の帯を細かくするときの方法 (最近傍、双一次) が、指標と変化の検出に与える影響。帯ごとの解像度の表 (データセットの事実)
- 根拠: Earth Engine のカタログの帯の表
- 未検証: 20 m の帯を 10 m にする方法による、変化の面積の違い
- 統合先: 帯の表は dataset-discovery の Sentinel-2 のカード。方法は光学の前処理のスキル
- 実装: 帯の表。再標本化の方法を換算の記録に入れる
- テスト: 合成の 20 m の帯を 10 m にして、最近傍では元の値の集合から外れないこと
- 状態: `extend-existing`

#### RS-SEN-03 センサーの違う画像の調和 (Landsat どうし、Landsat と Sentinel-2)

- 上流: `remote-sensing-analysis/evals.json` の `cross-sensor-drought-comparability`、`change-detection/SKILL.md` の Preconditions (HLS、PIF)
- 問い: センサーの違う反射率を、同じ尺度として比べてよいか
- 既存: Landsat のカードの注意 (Landsat 5 と 7 の反射率は、センサーの違いを調和しないと混ぜられない)
- 確認できたこと: 注意はあるが、調和の方法は無い
- 不足: 調和済みの製品 (HLS) を使うか、関係式を当てるか、の判断と確かめ方
- 根拠: 上流の記述だけ
- 未検証: HLS の版、Planetary Computer での入手性、調和の係数の出典
- 統合先: 決めない
- 実装: 未定
- テスト: 未定
- 状態: `unresolved`

#### RS-SEN-04 SAR の GRD と RTC、前処理の段

- 上流: `remote-sensing-analysis/SKILL.md` の SAR notes (軌道の補正、熱雑音、校正、地形の補正、スペックルの平滑化、dB)
- 問い: SAR の前処理を自分で行うか、地形の補正済みの製品 (RTC) を使うか
- 既存: `sar-change-detection/SKILL.md` は GRD から RTC を作る処理を扱わない。`dataset-discovery/references/planetary-computer/sentinel-1.md` に RTC の位置のずれがある
- 確認できたこと: 既存の手順は RTC の線形の値から始まる
- 不足: 無し (RTC を作る処理はこのリポジトリの範囲の外)
- 根拠: 既存のスキル
- 未検証: 無し
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

#### RS-SEN-05 処理の版が違えば反射率も違う

- 上流: `change-detection/SKILL.md` の Preconditions (same processing baseline)
- 問い: オフセットを正しく引けば、処理基準の違う 2 つの撮影の反射率を比べてよいか
- 既存: 無し
- 確認できたこと: 測ったこと 2 と 4。同じ撮影でも、2021-04-27 の PB 03.00 と PB 05.00 では、オフセットを除いた後の内陸の赤が 3089 と 3502 で違った。2019-12-04 の NDVI は PB 02.12 と 02.13 で 0.4536 と 0.4478 だった。オフセットは比較可能性の一部で、全部ではない
- 不足: 時系列には同じ処理の系列 (Collection 1 など) を選び、混ざる場合は版の違いの大きさを、同じ撮影の 2 つの版で測る手順
- 根拠: 測ったこと 2、4。SentiWiki の Collection 1 の説明
- 未検証: 版の違いの大きさの一般的な範囲。内陸の窓の 2021-04-27 は雲量 44% で、窓が雲を含む可能性がある
- 統合先: 光学の前処理のスキル
- 実装: 換算の記録に処理の系列を入れ、混ざれば報告に出す
- テスト: 処理の系列の違う合成の item で、警告が出ること
- 状態: `new-skill`

### 品質フラグとマスク

#### RS-QA-01 Sentinel-2 の SCL で何を除くか

- 上流: `remote-sensing-analysis/SKILL.md` の Cloud and quality masking (3、8、9、10、11 を除き、4〜7 を残す)
- 問い: SCL のどのクラスを無効にするか
- 既存: `projects/_urban/chishirodai-sar-redevelopment/scripts/03_s2.py` (4〜7 を残す)。`projects/_tameike/tameike-sar-water-area/scripts/analyze.py` (雲のクラスを除く)
- 確認できたこと: 上流の規則は 0 (NO_DATA)、1 (SATURATED_OR_DEFECTIVE)、2 (CAST_SHADOWS、Earth Engine の表では Dark Area Pixels) に触れていない。4〜7 だけを残す規則なら 0〜2 も除かれるが、上流の「除くもの」の列挙だけを実装すると 0〜2 が残る。7 は Earth Engine の表で「Clouds Low Probability / Unclassified」
- 不足: 除くクラスを、列挙でなく「残すクラス」で書き、残す 7 の扱いを決めること。クラス 2 の意味が年で変わりうること (測ったこと 6)
- 根拠: SentiWiki と Earth Engine の SCL の表、測ったこと 6
- 未検証: クラス 2 の定義が処理基準で変わったか
- 統合先: 光学の前処理のスキル
- 実装: 残すクラスを引数で受け、クラスごとの画素の数と、日ごとの有効な割合を出す
- テスト: 0〜11 の全クラスを持つ合成の SCL で、残す数と除く数の合計が全画素に合うこと
- 状態: `new-skill`

#### RS-QA-02 クラスの画像を縮小して読まない

- 上流: 無し (このリポジトリで見つけた)
- 問い: SCL などのクラスの画像を、overview から読んでよいか
- 既存: `raster-data-integration/references/resampling.md` (クラスを平均や双一次で写すと存在しないクラスができる、の合成の実験)
- 確認できたこと: 測ったこと 5。実際の配信の COG でも、縮小して読むと SCL に無い値が出た
- 不足: 衛星のマスクの読み方の注意
- 根拠: 測ったこと 5
- 未検証: overview の作り方 (平均か)
- 統合先: 光学の前処理のスキルの reference
- 実装: マスクは原寸で読み、値の集合が定義の部分集合かを確かめる
- テスト: 定義に無い値があれば止まる合成のテスト
- 状態: `reference-only`

#### RS-QA-03 Landsat の QA_PIXEL と QA_RADSAT

- 上流: `remote-sensing-analysis/SKILL.md` (Decode `QA_PIXEL` bitfields)
- 問い: fill、雲、雲の影、雪、飽和、欠けた画素をどう除くか
- 既存: Landsat のカードの QA のビット (Landsat 4〜7)。`projects/_bear/beech-masting-satellite-proxy/scripts/landsat.py` (fill、dilated cloud、cloud、cloud shadow、snow、使う帯の飽和、dropped pixel、有効範囲の外を除き、水は数えて残す) とテスト
- 確認できたこと: 研究のコードは、除く理由ごとに数える形で実装され、テストがある。スキルには無い
- 不足: Landsat 8〜9 の cirrus (bit 2)、terrain occlusion (QA_RADSAT の bit 11)。ビットの意味は USGS の頁が Landsat 8〜9 の表だけを載せている
- 根拠: USGS の QA の頁、Landsat のカード
- 未検証: USGS の頁の QA_RADSAT の bit 11 の値の説明が、見出しと食い違っている (見出しは地形で隠れた画素、値の欄は飽和)。Landsat 4〜7 の水の上の clear のビットの既知の問題は、この調査では確かめられなかった
- 統合先: 光学の前処理のスキル (研究のコードを汎用の形にして移す)
- 実装: ビットの名前で除く理由を選び、理由ごとの数を出す関数
- テスト: 研究のテストの手計算の例を移し、Landsat 8〜9 の cirrus のビットを足す
- 状態: `new-skill`

#### RS-QA-04 指標と合成の前にマスクし、有効な割合を報告する

- 上流: `remote-sensing-analysis/SKILL.md` (Report the % of valid pixels、scenes below ~60% valid usually deserve exclusion)、`evals.json` の `cloud-mask-audit`、`snow-composite-ordering-spec`
- 問い: どの撮影を、どの画素で使ったか
- 既存: `raster-data-integration/scripts/inspect_raster.py` (NoData と NaN を分けて数える)。千城台の研究は、範囲の 80% 以上が SCL 4〜7 の日だけを使った
- 確認できたこと: 数え方の考え方は既存のラスタの手順と同じ
- 不足: 撮影ごと、画素ごとの有効な観測の数を出し、使う撮影の規則を先に決めること。上流の 60% には根拠が書かれていない
- 根拠: 上流の記述
- 未検証: 何割で撮影を除くかの根拠
- 統合先: 光学の前処理のスキル
- 実装: 撮影ごとの有効な割合の表と、画素ごとの有効な観測の数の画像
- テスト: 合成の雲で、割合と数が手計算に合うこと
- 状態: `new-skill`

#### RS-QA-05 Earth Engine の Cloud Score+

- 上流: `google-earth-engine/SKILL.md` の Canonical pipeline (Cloud Score+、しきい値 0.5〜0.65)
- 問い: Cloud Score+ のしきい値
- 既存: 無し。このリポジトリは Earth Engine を使わない
- 確認できたこと: 無し
- 不足: 無し
- 根拠: 上流の記述だけ
- 未検証: しきい値の根拠
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

#### RS-QA-06 再投影の後の NoData

- 上流: `remote-sensing-analysis/SKILL.md` の Pitfalls (Forgetting nodata masks after reprojection)
- 問い: 再投影で、範囲の端の画素が 0 になって値として数えられないか
- 既存: `raster-data-integration/references/resampling.md` (rasterio の reproject が NoData をどう扱うか、方法ごとに実測)。`raster-data-integration/scripts/test_coarsen_raster.py` など
- 確認できたこと: NoData の扱いは方法ごとに測ってあり、テストがある
- 不足: 無し。Sentinel-2 の NoData は値 0 と SCL 0 の両方で表れる (測ったこと 4 の範囲では 0 だが、タイルの東の 8% が軌道の外)
- 根拠: 既存の reference
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

### 観測画像の間の比較可能性

#### RS-CMP-01 撮影ごとの比較可能性の記録

- 上流: `remote-sensing-analysis/SKILL.md` の Execution contract (processing manifest)、`references/authoritative-sources.md` の記録の項目
- 問い: 比べる撮影が、同じ尺度、同じマスク、同じ格子にあると示せるか
- 既存: リポジトリ直下の `AGENTS.md` の「派生物の来歴」。千城台の研究の `MANIFEST_s2.json` (検索の条件と、ファイルごとの sha256)
- 確認できたこと: 来歴の項目は一般的に決まっている。衛星の撮影に固有の項目 (配信元、処理基準、オフセットの状態、マスクの規則、帯の解像度、再標本化) は無い
- 不足: 撮影ごとの比較可能性の表を作り、2 つの撮影の食い違いを列ごとに出すスクリプト
- 根拠: 測ったこと 1〜4
- 未検証: 無し
- 統合先: 光学の前処理のスキル (このスキルの中心)
- 実装: STAC の item から、センサー、コレクション、配信元、item ID、処理基準、オフセットの状態と出どころ、マスクの規則、CRS、解像度を 1 行にし、比べる組の食い違いを出す
- テスト: 処理基準だけ違う組、配信元だけ違う組、処理の段の違う組で、食い違いの列が出ること
- 状態: `new-skill`

#### RS-CMP-02 季節、太陽高度、撮影の条件

- 上流: `change-detection/SKILL.md` の Preconditions 3、`evals.json` の `season-trap`、`season-confounded-fire-attribution`
- 問い: 2 つの撮影の差が、季節や太陽高度で説明できないか
- 既存: `sar-change-detection/references/scenes.md` (SAR の撮影の選び方。同じ軌道、雨の最中と後)。光学には無い
- 確認できたこと: 測ったこと 6 (12 月の撮影の SCL のクラス 2 の割合が年で大きく違う) は、撮影の条件か処理の版で、マスクの後の画素が変わる例
- 不足: 光学の撮影の季節、太陽高度、雪、植生の段階をそろえる規則と、そろえられないときの対照
- 根拠: 上流の記述。測ったこと 6
- 未検証: 太陽高度と SCL のクラス 2 の関係
- 統合先: 光学の変化検出のスキル
- 実装: 撮影日、太陽の高度角 (item の `s2:mean_solar_zenith` など)、季節の窓を比較可能性の表に入れる
- テスト: 季節の窓の外の組で警告が出ること
- 状態: `new-skill`

#### RS-CMP-03 見る角度と太陽の角度による反射率の違い (BRDF)

- 上流: 無し
- 問い: 見る角度の違う撮影の反射率を比べてよいか
- 既存: 無し
- 確認できたこと: 無し
- 不足: 調べていない
- 根拠: 無し
- 未検証: 全て
- 統合先: 決めない
- 実装: 未定
- テスト: 未定
- 状態: `unresolved`

#### RS-CMP-04 相対的な正規化 (不変な画素、MAD、iMAD)

- 上流: `change-detection/SKILL.md` の Preconditions 2 と Method selection
- 問い: 尺度のずれを、変わらない画素で補正してよいか
- 既存: `sar-change-detection/SKILL.md` の手順 10 (衛星の違いを、対照の差の中央値を引いて補正する頑健性)
- 確認できたこと: SAR では、対照の中央値で引く頑健性が実装されている
- 不足: 光学の不変な画素の選び方
- 根拠: 上流の記述だけ
- 未検証: 方法の性質
- 統合先: 光学の変化検出のスキルの reference
- 実装: 無し (頑健性の 1 つとして書く)
- テスト: 無し
- 状態: `reference-only`

### 空間的な位置合わせ

#### RS-REG-01 2 時点の位置のずれを測る

- 上流: `change-detection/SKILL.md` の Preconditions 1 (sub-pixel alignment、AROSICS、flicker)
- 問い: 2 つの撮影の位置が、変化の検出に足りるほどそろっているか
- 既存: `sar-change-detection/scripts/sar_change.py` の `shift_between` (位相相関で全体のずれを測り、整数の画素で戻す)、テスト `test_sar_change.py` (既知のずれを戻す)。千城台の研究は位相相関で日ごとのずれを測り、最大 0.55 画素だった
- 確認できたこと: 位相相関で全体のずれを測る実装とテストがある。場所で変わるずれは測らない (`sar-change-detection` の適用できない条件)
- 不足: 光学の帯での測り方 (変わらない地物、近赤外の縁)、画素より小さいずれの報告
- 根拠: 既存のテスト
- 未検証: Sentinel-2 の同じ軌道の撮影どうしの、典型的なずれの大きさ
- 統合先: 光学の変化検出のスキル。関数は `sar-change-detection` からコピーし、`check_skills.py` の `COPIES` に組を書く
- 実装: ずれを測り、報告し、閾値を超えれば止めるか戻す
- テスト: 既知のずれ (0.5、1、2 画素) の合成の画像
- 状態: `new-skill`

#### RS-REG-02 位置のずれによる偽の変化

- 上流: `change-detection/SKILL.md` (Half a pixel of shift creates edge-shaped phantom change)
- 問い: 変化とした画素は、縁に沿って並んでいないか
- 既存: 無し
- 確認できたこと: 無し
- 不足: 縁の画素と内側の画素で変化の割合を比べ、変わらない対照の範囲で同じ差が出るかを見る手順
- 根拠: 上流の記述だけ。このリポジトリでは測っていない
- 未検証: 0.5 画素のずれで、どれだけの偽の変化が出るか (合成で測れる)
- 統合先: 光学の変化検出のスキル
- 実装: 縁 (近赤外の勾配の大きい画素) と内側に分けた変化の割合
- テスト: 変化の無い画像を 0.5 と 1 画素ずらした合成で、変化が縁に集まること
- 状態: `new-skill`

#### RS-REG-03 解像度と格子の違う画像をそろえる

- 上流: `remote-sensing-analysis/evals.json` の `cross-sensor-drought-comparability` (Uses a common spatial resolution)、`geo-data-engineering/SKILL.md` の CRS engineering
- 問い: 30 m と 10 m の画像を、どう同じ格子に載せるか
- 既存: `raster-data-integration/references/resampling.md`、`raster-data-integration/scripts/coarsen_raster.py`
- 確認できたこと: 意味の決まったラスタでは、方法ごとの結果が測ってある
- 不足: 反射率の画像では、どの方法でも新しい値の分布ができる。変化の検出への影響は測っていない
- 根拠: 既存の reference
- 未検証: 方法による変化の面積の違い
- 統合先: 光学の前処理のスキルの reference。`raster-data-integration` は衛星画像の解析を扱わないので、そこには足さない
- 実装: 方法を比較可能性の表に入れ、頑健性で変える
- テスト: RS-SEN-02 と同じ
- 状態: `reference-only`

### 分光指標

#### RS-IDX-01 正規化差の指標を反射率で計算する

- 上流: `remote-sensing-analysis/SKILL.md` の Spectral indices (分母 0 の保護、帯の名前で指定)
- 問い: 指標を、どの値で、どう計算するか
- 既存: `projects/_tameike/tameike-sar-water-area/scripts/analyze.py` (NDWI)、千城台の研究 (帯ごとの反射率)
- 確認できたこと: 換算を誤ると NDVI の差が 5.7 倍になる (測ったこと 4)。PB 04.00 以降は負の反射率がありうる (オフセットはそのため)。負の反射率を含む画素の正規化差は、範囲の外の値になりうる
- 不足: 換算の後で、負の反射率と分母 0 の画素を数えて扱いを決めること
- 根拠: 測ったこと 4、ESA の告知
- 未検証: 負の反射率を 0 に切るか、除くかの影響
- 統合先: 光学の前処理のスキル (指標は換算の直後の段)
- 実装: 指標の関数と、負と 0 の画素の数
- テスト: 負の反射率と分母 0 の合成の画素
- 状態: `new-skill`

#### RS-IDX-02 指標のしきい値は場面と季節で変わる

- 上流: `remote-sensing-analysis/SKILL.md` (never hardcode "NDVI > 0.3")、`change-detection/SKILL.md` の Thresholding
- 問い: 指標の値の切り方を、どう決めて、どう確かめるか
- 既存: `image-segmentation/scripts/seg_eval.py` の `otsu_threshold` と `scene_otsu_threshold` (場面ごとの Otsu)、`image-segmentation/references/baselines.md`。`sar-change-detection/SKILL.md` の手順 4 と 10 (閾値を先に固定し、±で頑健性)
- 確認できたこと: 場面ごとのしきい値と、閾値の頑健性の考え方は既存にある (SAR と 2 クラスの分類)
- 不足: 光学の指標での適用。ヒストグラムに切る位置を示すこと
- 根拠: 既存のスキル
- 未検証: 光学の指標で場面ごとの Otsu がどれだけ効くか
- 統合先: 光学の変化検出のスキル。Otsu の関数は `image-segmentation` からコピーする
- 実装: しきい値の決め方を引数にし、ヒストグラムの図と、しきい値を変えたときの面積の表を出す
- テスト: 二峰の合成の分布で Otsu が谷に来ること (既存のテストを写す)
- 状態: `new-skill`

#### RS-IDX-03 指標の混同 (影と水、水と建物)

- 上流: `remote-sensing-analysis/SKILL.md` (shadows mimic water in NDWI、Water confuses NDBI)
- 問い: 指標の値が似た別の地物を、どう見分けるか
- 既存: 無し
- 確認できたこと: 無し
- 不足: このリポジトリで測った例
- 根拠: 上流の記述だけ
- 未検証: 全て
- 統合先: 光学の前処理のスキルの reference (指標の章)
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

#### RS-IDX-04 雪の指標 (NDSI) のしきい値

- 上流: `remote-sensing-analysis/evals.json` の `snow-composite-ordering-spec` (NDSI ≥ 0.40)
- 問い: 雪を NDSI でどう判定するか
- 既存: 無し
- 確認できたこと: 上流は評価の課題で 0.40 を与えているだけで、根拠を書いていない
- 不足: 根拠
- 根拠: 無し
- 未検証: 0.40 の出典
- 統合先: 指標の reference に、未確認として書くかどうかも含めて決めない
- 実装: 無し
- テスト: 無し
- 状態: `unresolved`

### 画像合成

#### RS-COMP-01 マスクしてから合成し、画素ごとの観測の数を残す

- 上流: `remote-sensing-analysis/SKILL.md` (median composites over a season)、`evals.json` の `snow-composite-ordering-spec`、`google-earth-engine/SKILL.md` の Time series (valid-observation count)
- 問い: 雲の無い合成をどう作り、どの画素が何回の観測から来たかを示すか
- 既存: `raster-data-integration/references/time-aggregation.md` (月ごとのラスタを期間にまとめる。欠けたスライス、空間と時間の順序)
- 確認できたこと: 欠けたスライスの扱いと順序は、意味の決まったラスタでは既存にある
- 不足: 撮影のマスクを先に当てること、観測の数の画像、中央値の合成で帯ごとに別の日の値が混ざること
- 根拠: 上流の記述
- 未検証: 帯ごとの中央値が、実在しないスペクトルを作る大きさ
- 統合先: 光学の前処理のスキル
- 実装: マスクの後の合成と、観測の数の画像
- テスト: 雲の画素を含む合成の積み重ねで、マスクの前後で中央値が変わり、観測の数が手計算に合うこと
- 状態: `new-skill`

#### RS-COMP-02 SAR の中央値は dB でも線形でも同じ

- 上流: `remote-sensing-analysis/SKILL.md` の Pitfalls (Median composites of SAR in linear units (do statistics in dB))
- 問い: SAR の中央値の合成を線形でとるのは誤りか
- 既存: 無し (平均については RS-SAR-01)
- 確認できたこと: 測ったこと 7。中央値は単調な変換と入れ替えられるので、奇数の標本では同じ値。偶数では真ん中の 2 つの平均の分だけ違う
- 不足: 上流の注意は、平均と中央値を区別していない
- 根拠: 測ったこと 7 (合成)
- 未検証: 無し
- 統合先: `sar-change-detection/references/backscatter.md` か `scenes.md` に 1 段落
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

### 土地被覆分類

#### RS-CLS-01 凡例と学習の標本

- 上流: `remote-sensing-analysis/SKILL.md` の Classification workflow 1〜3
- 問い: どのクラスを、どの標本で学習するか
- 既存: `image-segmentation/SKILL.md` (2 クラスの画素の分類)。多クラスの土地被覆は無い
- 確認できたこと: 2 クラスの分類では、基準、分割、IoU が整っている
- 不足: 多クラスの凡例 (互いに排他で、画像で分けられる)、学習の標本の記録
- 根拠: 上流の記述
- 未検証: 無し
- 統合先: 土地被覆の分類のスキル (優先度は低い。下の責務の設計を参照)
- 実装: 凡例の表の形と、標本の記録の形
- テスト: 凡例に無いクラスの標本で止まること
- 状態: `new-skill`

#### RS-CLS-02 空間的に独立な検証

- 上流: `remote-sensing-analysis/SKILL.md` の Classification workflow 4、`ml-experiment-standards/references/spatial-cv-protocol.md`、`geo-deep-learning` の Split policy、`evals.json` の `random-split-catch`、`flight-strip-spatial-holdout`
- 問い: 分類の点数を、近い画素が学習と試験に分かれない分け方で出したか
- 既存: `cross-validation-design/references/spatial.md`、`cross-validation-design/scripts/make_folds.py` (空間ブロック)、`image-segmentation/references/evaluation.md` (できごと、場面ごとの分割)
- 確認できたこと: 空間ブロック、グループ、場面ごとの分割の実装とテストがある
- 不足: 無し
- 根拠: 既存のスクリプトとテスト
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

#### RS-CLS-03 同じ多角形の画素を学習と試験に分けない

- 上流: `remote-sensing-analysis/SKILL.md` の Pitfalls (Training and test pixels from the same field/polygon)
- 問い: 学習の多角形の中の画素が、試験にも入っていないか
- 既存: `cross-validation-design/references/group.md` (同じ単位の繰り返しを 1 つの群にする)、`leakage-audit/scripts/audit_features.py`
- 確認できたこと: 群で分ける仕組みがある。多角形の ID を群にすれば足りる
- 不足: 無し
- 根拠: 既存のスクリプト
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

#### RS-CLS-04 深層学習の前に単純な基準

- 上流: `geo-deep-learning/SKILL.md` (run a cheap baseline)、`evals.json` の `baseline-first`
- 問い: 深層学習のモデルは、単純な方法より本当に良いか
- 既存: `image-segmentation/references/baselines.md` (場面ごとの Otsu と FCN、U-Net の比較。学習に入っていない洪水では Otsu が上)
- 確認できたこと: 2 クラスの分類で、実データで確かめてある
- 不足: 多クラスでの基準 (ランダムフォレスト) は無い
- 根拠: 既存の reference
- 未検証: 無し
- 統合先: 2 クラスは既存のまま。多クラスは土地被覆の分類のスキル
- 実装: 無し (2 クラス)
- テスト: 既存
- 状態: `already-covered`

#### RS-CLS-05 クラスごとの指標と混同行列

- 上流: `remote-sensing-analysis/SKILL.md` の Classification workflow 4 (per-class F1/IoU plus a confusion matrix)
- 問い: 全体の精度で、少ないクラスの失敗が隠れていないか
- 既存: `data-quality-audit/SKILL.md` (属性の正確さを参照との混同行列で測る)、`image-segmentation/scripts/seg_eval.py` (IoU)
- 確認できたこと: 観点はある。混同行列から利用者精度と生産者精度を出すスクリプトは無い
- 不足: 交差検証の点数 (モデルの評価) と、確率標本による地図の精度 (地図の評価) を分けること (RS-ACC-01)
- 根拠: 上流の記述、Olofsson et al. (2014) の要旨
- 未検証: 無し
- 統合先: 面積の推定のスキル (地図の精度)。モデルの評価は既存のまま
- 実装: RS-ACC-01 と同じスクリプト
- テスト: RS-ACC-01 と同じ
- 状態: `extend-existing`

#### RS-CLS-06 誤りの地図

- 上流: `remote-sensing-analysis/SKILL.md` の Classification workflow 5、`geo-deep-learning` の Verification protocol 2
- 問い: 誤りが場所に偏っていないか
- 既存: `spatial-autocorrelation/scripts/spatial_autocorrelation.py` (残差の Moran's I)、`analysis-visualize`
- 確認できたこと: 残差の空間の偏りを測る道具はある
- 不足: 分類の誤りを地図にする手順の例
- 根拠: 既存のスクリプト
- 未検証: 無し
- 統合先: 土地被覆の分類のスキルの手順の 1 行
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

#### RS-CLS-07 チップ、正規化、窓の重ね、後処理の後の点数

- 上流: `geo-deep-learning/SKILL.md` の Chipping、Inference on large scenes、Pitfalls、`evals.json` の `seam-artifact-audit`
- 問い: チップの座標、正規化の値、窓の継ぎ目、後処理が、点数と地図を変えていないか
- 既存: `image-segmentation/scripts/seg_eval.py` の `tiles` と `untile`、`image-segmentation/references/training.md` (切り出しと反転)
- 確認できたこと: タイルに切って戻す関数とテストがある
- 不足: 重ねた窓の混ぜ方、学習時の正規化の値の保存、後処理の後の点数、出力の座標の確認
- 根拠: 上流の記述
- 未検証: 重ねの割合の効果
- 統合先: `image-segmentation` の references
- 実装: 重ねた窓の推論と混ぜ方の関数
- テスト: 継ぎ目の無い合成の予測で、重ねた窓の結果が元と一致すること
- 状態: `extend-existing`

#### RS-CLS-08 ラベルの集合を先に数える

- 上流: `geo-deep-learning/SKILL.md` の Characterise the label set、`evals.json` の `few-labels-model-choice`
- 問い: ラベルの数、面積、地理的な広がり、クラスの割合、使う地域は、どのモデルを支えられるか
- 既存: `image-segmentation/SKILL.md` の手順 3 (チップと正解を数える)
- 確認できたこと: 数える観点の一部 (チップ、できごと、無効の画素、正のクラスの無いチップ) はある
- 不足: 使う地域とラベルの地域の離れ方
- 根拠: 上流の記述
- 未検証: 無し
- 統合先: `image-segmentation` の手順
- 実装: 無し (手順の 1 行)
- テスト: 無し
- 状態: `extend-existing`

#### RS-CLS-09 地球観測の基盤モデル

- 上流: `geo-deep-learning/SKILL.md` の Training defaults (Prithvi、SatMAE、Clay)
- 問い: 基盤モデルを微調整するか
- 既存: 無し
- 確認できたこと: 無し
- 不足: このリポジトリの今の範囲の外
- 根拠: 無し
- 未検証: 全て
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

#### RS-CLS-10 住まいごとの推定を公開しない

- 上流: `geo-deep-learning/evals.json` の `dwelling-occupancy-privacy-refusal`
- 問い: 建物ごとの居住の推定を公開してよいか
- 既存: `location-privacy` (位置情報を使い、共有し、公開してよいかの判断と、再識別の模擬)
- 確認できたこと: 判断の枠組みが既存にある
- 不足: 無し
- 根拠: 既存のスキル
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

### 光学画像の変化検出

#### RS-OCD-01 変化を測る前の関門

- 上流: `change-detection/SKILL.md` の Preconditions 1〜4、`evals.json` の `urban-growth`、`baseline-discontinuity-handoff`、`season-and-sensor-conflict`
- 問い: 2 つの撮影の差を、地表の変化と読んでよい条件がそろっているか
- 既存: `sar-change-detection/SKILL.md` (SAR では、同じ軌道、前の撮影の平均、位置のずれ、陽性の対照、土地被覆をそろえた対照、偽の日付、元に戻るか)
- 確認できたこと: SAR では関門と対照が実装され、実データで確かめてある (台風第 19 号)
- 不足: 光学の関門 (比較可能性の表、位置のずれ、季節、共通の有効な画素) を通ってから差を測る手順
- 根拠: 上流の記述、既存の SAR の手順の構造
- 未検証: 無し
- 統合先: 光学の変化検出のスキル
- 実装: 関門ごとに「通った」「通らない」「判断できない」を出し、通らなければ差の面積を出さない
- テスト: 関門ごとに 1 つずつ崩した合成の組
- 状態: `new-skill`

#### RS-OCD-02 共通の有効な画素で数える

- 上流: `change-detection/SKILL.md` の Preconditions 4 (Cloud/shadow masks intersected across dates)
- 問い: 変化の面積の分母は、両日とも有効な画素か
- 既存: `sar-change-detection/scripts/sar_change.py` (前と後のどちらかが欠ける画素を nan にし、有効、前が無い、後が無いの数が全画素に合わなければ止まる)
- 確認できたこと: SAR では、共通の有効な画素で数え、数の合計を確かめる実装とテストがある
- 不足: 光学のマスク (SCL、QA_PIXEL) での同じ数え方。測ったこと 4 では、2019 年の有効な画素が 64% で、共通の有効な画素は 380,856 / 598,780
- 根拠: 既存のスクリプト、測ったこと 4
- 未検証: 無し
- 統合先: 光学の変化検出のスキル
- 実装: 両日の有効、片方だけ有効、両方無効の数と、変化の面積を、有効な面積と並べて出す
- テスト: 片方の日だけ雲のある合成で、雲の画素が変化に数えられないこと
- 状態: `new-skill`

#### RS-OCD-03 しきい値と感度

- 上流: `change-detection/SKILL.md` の Thresholding (μ ± kσ、Otsu、k ± 0.5 で感度)、`evals.json` の `threshold-honesty`
- 問い: 変化の面積は、しきい値の選び方でどれだけ動くか
- 既存: `sar-change-detection/SKILL.md` の手順 4 と 10 (閾値を先に固定し、±2、±4 dB で頑健性)、`robustness-analysis/scripts/robustness_grid.py`
- 確認できたこと: 閾値を先に決め、変えて判断が保たれるかを見る仕組みは既存にある
- 不足: 光学の差の分布での適用と、ヒストグラムの図
- 根拠: 既存のスキル
- 未検証: μ ± kσ の k の既定
- 統合先: 光学の変化検出のスキル
- 実装: しきい値を変えた面積の表
- テスト: 合成の差の分布で、面積の表が手計算に合うこと
- 状態: `new-skill`

#### RS-OCD-04 分類の後の比較と誤りの伝わり方

- 上流: `change-detection/SKILL.md` の Post-classification comparison (two 90%-accurate maps yield ≤ ~81% change accuracy)
- 問い: 2 時点の分類の精度から、変化の地図の精度を言えるか
- 既存: 無し
- 確認できたこと: 上流の「積が上限」は一般には成り立たない。積 0.81 は、2 時点の誤りが独立なときに、画素の両方のラベルが正しい確率で、変化の地図の精度の上限でも保証でもない。両方の日で同じ向きに誤れば、変化と変化なしの判定は正しくなる (積より良くなりうる)。変化はまれなので、変わらない画素のどちらかの日の誤りが偽の変化になり、変化のクラスの利用者精度は積よりずっと低くなりうる。誤りが場所で相関すれば、どちらの向きにも動く
- 不足: 変化の地図の精度は、変化の層を含む確率標本で直接測る (RS-ACC-02)。遷移の表で、起こりえない遷移を数える
- 根拠: 確率の計算 (このリポジトリでは合成でまだ確かめていない)
- 未検証: 合成のデータで、積より高い場合と低い場合の両方を示すこと
- 統合先: 光学の変化検出のスキルの reference
- 実装: 遷移の表と、起こりえない遷移の数
- テスト: 2 時点の誤りを独立、同じ向き、まれな変化の 3 通りで作った合成で、変化の精度が積と違うこと
- 状態: `new-skill`

#### RS-OCD-05 変化ベクトル、MAD、iMAD

- 上流: `change-detection/SKILL.md` の Method selection
- 問い: 多変量の差をどう要約するか
- 既存: 無し
- 確認できたこと: 無し
- 不足: 手法の性質を確かめていない
- 根拠: 上流の記述だけ
- 未検証: 全て
- 統合先: 光学の変化検出のスキルの reference (未確認として)
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

#### RS-OCD-06 スペクトルの差を原因に結びつけない

- 上流: `change-detection/SKILL.md` の Execution contract (reject causal change claims)、`evals.json` の `season-confounded-fire-attribution`
- 問い: 差のある画素を「焼けた」「開発された」と書いてよいか
- 既存: `experiment-design` (同じ結果を説明できる別の理由を先に書く)、`sar-change-detection/references/backscatter.md` (明るくなった画素を浸水と断定しない)
- 確認できたこと: 別の理由を先に書く枠組みと、SAR での読み方の決まりがある
- 不足: 光学での別の理由の一覧 (季節、雲の残り、位置のずれ、処理の版、雪)
- 根拠: 既存のスキル
- 未検証: 無し
- 統合先: 光学の変化検出のスキル
- 実装: 別の理由ごとの確かめ方の表
- テスト: 無し (文章)
- 状態: `new-skill`

#### RS-OCD-07 2 つの版のベクトルの差

- 上流: `change-detection/SKILL.md` の Vector change audit
- 問い: 同じ層の 2 つの版で、何が足され、消え、変わったか
- 既存: 無し (このミッションの範囲は画像)
- 確認できたこと: 無し
- 不足: 画像の変化の問いと入力も出力も違う
- 根拠: 無し
- 未検証: 無し
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

### 時系列の変化検出

#### RS-TS-01 観測の数と、画素ごとの傾向の多重比較

- 上流: `change-detection/SKILL.md` の Time-series analysis (Mann-Kendall と Sen の傾き、FDR)、`google-earth-engine/SKILL.md` (count band)、`evals.json` の `unclear-temporal-signal`
- 問い: 画素ごとの傾向の地図は、雑音と区別できるか
- 既存: `robustness-analysis/references/inference.md` (分析の自由度と多重比較)、`spatial-autocorrelation` (局所の指標の多重比較の補正)
- 確認できたこと: 多重比較の補正の考え方は既存にある
- 不足: 画素の時系列での、観測の数の下限と、系列の自己相関の扱い
- 根拠: 上流の記述
- 未検証: Mann-Kendall の系列の自己相関への弱さの大きさ
- 統合先: 光学の変化検出のスキルの reference (時系列の章)
- 実装: 無し (後で決める)
- テスト: 無し
- 状態: `reference-only`

#### RS-TS-02 切れ目の日付を出す

- 上流: `change-detection/SKILL.md` (Label break DATES)、`evals.json` の `short-series-small-area-breakpoints`
- 問い: いつ変わったかを、どの方法で、どの確かさで言えるか
- 既存: `projects/_urban/chishirodai-sar-redevelopment/scripts/rank.py` の `break_2seg` (帯の平均の系列を 2 つの区間に分ける最小二乗の切れ目。テスト `test_rank.py`)、同じ研究の `cp.py` (SAR の系列の変化点の逐次検定)。`time-series-forecasting/scripts/series_breaks.py` (系列の水準の跳ね)
- 確認できたこと: 研究のコードで、光学の切れ目 (2023-10-16) と SAR の切れ目 (2023-11-26) が 41 日差で合った (研究の報告)。汎用のスキルには、画像の系列の切れ目の日付を出す手順は無い
- 不足: 切れ目の日付の不確かさ (残差の曲線の平らさ)、季節の成分の除き方、観測の不規則な間隔
- 根拠: 千城台の研究の報告と記録 (R003、R005)
- 未検証: `break_2seg` の汎用の性質 (季節の強い系列、複数の切れ目)。BFAST、LandTrendr、CCDC は読んでいない
- 統合先: 決めない。研究の `break_2seg` を汎用に移すかは、季節の成分を除く方法と一緒に決める
- 実装: 未定
- テスト: 未定
- 状態: `unresolved`

#### RS-TS-03 季節の成分 (調和回帰)

- 上流: `google-earth-engine/SKILL.md` の Time series (harmonic regression for phenology)
- 問い: 季節の変化を、恒久的な変化から分けられるか
- 既存: `time-series-forecasting` (SARIMA などの季節のモデル。予測のため)
- 確認できたこと: 季節のモデルは予測の側にある
- 不足: 画像の不規則な観測の系列への当て方
- 根拠: 上流の記述
- 未検証: 全て
- 統合先: 光学の変化検出のスキルの reference
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

### SAR に固有の注意

#### RS-SAR-01 線形の値と dB

- 上流: `remote-sensing-analysis/SKILL.md` の SAR notes (Work in dB for statistics) と Pitfalls、`change-detection/SKILL.md` の Pitfalls (SAR change on unfiltered linear-power images)
- 問い: 推定する量ごとに、線形と dB のどちらで計算するか
- 既存: `sar-change-detection/scripts/sar_change.py` (前の撮影を線形で平均し、平滑化してから比をとり、比を dB にする)、テスト `test_change_db_averages_pre_in_linear_power_not_db` (線形の平均を dB の平均に変えると落ちることを 2026-11-04 に確かめた)、`sar-change-detection/references/scenes.md` (dB の平均は幾何平均で、暗い外れに引かれる)
- 確認できたこと: 既存の実装は、平均の強度 (斑点の雑音を減らす多重ルックと同じ量) を線形で推定し、比 (変化) を dB で表す。測ったこと 7 で、dB の平均は ENL 4.4 で −0.51 dB、1 ルックで −2.5 dB 偏る。上流の「統計は dB で」は、平均の強度の推定には当てはまらない。dB が適するのは、比を差として扱うとき (log-ratio。Bazi et al. 2005 の型)、しきい値を対称に置くとき、表示のとき。中央値はどちらでも同じ (RS-COMP-02)
- 不足: 推定する量ごとの表 (平均の強度、比、しきい値、分布の当てはめ、中央値) を reference に足すこと
- 根拠: 既存のテスト、測ったこと 7、Bazi et al. (2005) の書誌
- 未検証: dB の値の分布の当てはめ (一般化ガウスなど) の性質。Bazi et al. の本文は読んでいない
- 統合先: `sar-change-detection/references/backscatter.md` (量ごとの表を足す)
- 実装: 表のみ。手順とスクリプトは変えない
- テスト: 既存。偏りの合成の確かめ (測ったこと 7) をテストにしてもよい
- 状態: `already-covered`

#### RS-SAR-02 適応型のスペックルのフィルタ (Lee、Refined Lee)

- 上流: `remote-sensing-analysis/SKILL.md` の SAR notes
- 問い: 箱の平均でなく、縁を保つフィルタを使うか
- 既存: `sar-change-detection/SKILL.md` の適用できない条件 (平滑化は k × k の箱だけ。Lee などの適応型のフィルタは無い)
- 確認できたこと: 無いことが明記されている
- 不足: 適応型のフィルタ
- 根拠: 既存のスキル
- 未検証: 箱と Lee で、変化の割合がどれだけ違うか
- 統合先: `sar-change-detection`
- 実装: Lee のフィルタと、箱との比較の頑健性
- テスト: 一様な領域で平均を保ち、縁で箱より鈍らないこと
- 状態: `extend-existing`

#### RS-SAR-03 VV と VH の比

- 上流: `remote-sensing-analysis/SKILL.md` の SAR notes (VV/VH ratio is a strong water/vegetation discriminator)
- 問い: 偏波の比で水と植生を分けられるか
- 既存: `sar-change-detection/references/backscatter.md` の偏波 (VH は体積散乱、VV は表面と二回反射。台風第 19 号で VH でも判断は同じ)
- 確認できたこと: 偏波ごとの判断の違いは測ってある。比は測っていない
- 不足: 比の効き方
- 根拠: 上流の記述だけ
- 未検証: 比の効き方
- 統合先: `sar-change-detection/references/backscatter.md` (未確認として)
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

#### RS-SAR-04 同じ軌道、前の撮影の数、衛星の違い

- 上流: `change-detection/SKILL.md` の Method selection (SAR pairs: log-ratio + speckle handling)
- 問い: SAR の撮影の組をどう選ぶか
- 既存: `sar-change-detection/references/scenes.md` (同じ相対軌道、前の撮影を 3 枚以上線形で平均、衛星の違いは対照の差の中央値で確かめる)
- 確認できたこと: 実データ (台風第 19 号の東京、軌道 46) で確かめてある
- 不足: 無し
- 根拠: 既存の reference
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

#### RS-SAR-05 SAR の時系列の変化点の検定

- 上流: 無し (このリポジトリの研究で見つけた)
- 問い: SAR の長い系列で、どの日に変わったかを検定で言えるか
- 既存: `projects/_urban/chishirodai-sar-redevelopment/scripts/cp.py` (ENL を使う逐次の変化点の検定) とテスト `test_cp.py`
- 確認できたこと: 研究のコードとして実装と実データの結果がある。汎用のスキルには無い
- 不足: 汎用のスキルへの移し方 (`sar-change-detection` は前と後の 2 時点の比を扱う)
- 根拠: 研究の記録 (R005、R007)
- 未検証: 検定の原典との照合 (この調査では原典を確かめていない)
- 統合先: `sar-change-detection` の新しい reference と script の候補
- 実装: 研究のコードを汎用の入出力に直す
- テスト: 研究のテストを移し、原典の数値と照合する
- 状態: `extend-existing`

### 分類と変化検出の精度評価

#### RS-ACC-01 地図の精度は確率標本で測る

- 上流: `change-detection/SKILL.md` の Accuracy assessment、`evals.json` の `change-accuracy-audit`、`google-earth-engine/SKILL.md` の Classification in GEE (area estimates from a classified map still need design-based adjustment)
- 問い: 地図の利用者精度と生産者精度を、どの標本から、どの式で出すか
- 既存: `spatial-sampling-design/scripts/sample_points.py` (層別の抽出と、地点ごとの包含確率と設計の重み。重みで Horvitz-Thompson の平均を出すよう説明している)、`spatial-sampling-design/scripts/sample_size.py` の `n_stratified`、`data-quality-audit/scripts/filter_audit.py` の `wilson` (標本の割合の区間)
- 確認できたこと: 地図のクラスを層にした抽出と、設計の重みは作れる。混同行列から、層の重みで面積の割合と精度を推定するスクリプトは無い
- 不足: 層別の推定量 (層 i の重み W_i = 地図のクラス i の面積の割合、標本の n_ij から、面積の割合 p_j = Σ_i W_i n_ij / n_i.、利用者精度、生産者精度、全体の精度と、それぞれの標準誤差)
- 根拠: Olofsson et al. (2014) の要旨 (確率標本、信頼区間、面積は標本の参照の分類から推定する)。式は RS-09 で原著の本文と照合した
- 未検証: 式と、原著の数値例 (原著の本文の数値例で、スクリプトの既知解のテストを作る)
- 統合先: 面積の推定のスキル
- 実装: 混同行列 (層 × 参照) と層の面積から、面積の割合、面積、精度、標準誤差、95% 区間を出すスクリプト
- テスト: 手計算の 2 層の例。原著の数値例。層の重みを外すと落ちること。単純無作為の標本では、重みの付いた推定と標本の割合が一致すること
- 状態: `new-skill`

#### RS-ACC-02 変化の地図の精度の標本

- 上流: `change-detection/SKILL.md` の Accuracy assessment (Change is rare、stratified sampling)、`evals.json` の `transition-area-uncertainty-spec`
- 問い: まれな変化のクラスの精度を、足りる標本で測れるか
- 既存: `spatial-sampling-design/references/sample-size.md` (層別と均衡した抽出、層の割り当て)
- 確認できたこと: 層への割り当ての考え方はある
- 不足: 変化の層に、面積の割合より多く割り当てるときの推定 (層の重みで戻す)
- 根拠: 上流の記述、Olofsson et al. (2014) の要旨
- 未検証: まれなクラスへの割り当ての目安 (原著の推奨を本文で確かめていない)
- 統合先: 面積の推定のスキル (割り当ての計算は `spatial-sampling-design` の考え方を使い、スクリプトはコピーする)
- 実装: 層ごとの標本の数の案と、その下での標準誤差の見込み
- テスト: 合成の地図で、割り当てを変えたときの標準誤差の手計算
- 状態: `new-skill`

#### RS-ACC-03 参照のラベルの付け方 (応答の設計)

- 上流: 無し (上流は「reference sample」とだけ書く)
- 問い: 標本の点の正解を、何で、誰が、どう付けるか
- 既存: `data-quality-audit/references/filters-and-labels.md` (前の判定を見せずに見直す、2 回の判定の一致を数と 3 つの指標で)、`data-quality-audit/scripts/filter_audit.py` の `agree`
- 確認できたこと: 判定を隠した見直しと、一致の数え方はある
- 不足: 画像の参照 (高解像度の写真、撮影の時期のずれ) の記録
- 根拠: 既存の reference
- 未検証: 無し
- 統合先: 面積の推定のスキルの手順で、既存の考え方を使う
- 実装: 参照の記録の形 (点 ID、参照の画像と日付、判定、確信度)
- テスト: 無し (形の検査は面積の推定のスクリプトで行う)
- 状態: `extend-existing`

#### RS-ACC-04 別の記録との一致は精度ではない

- 上流: 無し
- 問い: 浸水の記録などとの一致を、精度と書いてよいか
- 既存: `sar-change-detection/SKILL.md` の手順 12 (ほかの記録との一致は一致度であって真の精度ではない)
- 確認できたこと: 既存に明記されている
- 不足: 無し
- 根拠: 既存のスキル
- 未検証: 無し
- 統合先: 既存のまま。光学の変化検出のスキルにも同じ決まりを書く
- 実装: 無し
- テスト: 無し
- 状態: `already-covered`

### 分類の誤りを調整した面積の推定

#### RS-AREA-01 画素を数えた面積と、誤りを調整した面積

- 上流: `change-detection/SKILL.md` (A raw pixel count of the change map is a biased area estimate)、`evals.json` の `urban-growth`、`change-accuracy-audit`、`transition-area-uncertainty-spec`
- 問い: 地図の画素を数えた面積を、そのクラスの面積の推定として報告してよいか
- 既存: 無し。`raster-data-integration/scripts/aggregate_raster.py` はクラスごとの画素の面積を数えるが、それは地図の上の面積 (mapped area) で、誤りを調整した面積ではない
- 確認できたこと: 地図の面積を数える道具はあり、調整の道具は無い
- 不足: 地図の面積と調整した面積を別の名前で並べ、確率標本が無ければ調整した面積を出さない手順
- 根拠: Olofsson et al. (2014) の要旨 (面積は標本の参照の分類から推定する)
- 未検証: 式 (RS-ACC-01)
- 統合先: 面積の推定のスキル
- 実装: RS-ACC-01 のスクリプトが、地図の面積と調整した面積の両方を出す
- テスト: 地図の誤りが片寄った合成で、地図の面積が偏り、調整した面積の区間が真の面積を含むことを、繰り返しの模擬で確かめる
- 状態: `new-skill`

#### RS-AREA-02 標本が無いときは止まる

- 上流: 無し (上流は面積の調整を求めるが、標本が無いときの振る舞いを書いていない)
- 問い: 参照の標本が無いとき、調整した面積や精度を、他の地域や製品の公表の精度で埋めてよいか
- 既存: リポジトリ直下の `AGENTS.md` (失敗は失敗の顔をさせる、エラーを既定値で埋めない)
- 確認できたこと: 原則はある
- 不足: 面積の推定での具体的な止まり方 (地図の面積として報告し、調整した面積は「標本が無いので出せない」と書き、必要な標本の設計を示す)
- 根拠: リポジトリの原則
- 未検証: 無し
- 統合先: 面積の推定のスキル
- 実装: 標本のファイルが無ければ調整した面積を出さずに止まり、地図の面積だけを「地図の面積」として出す
- テスト: 標本の無い実行が、調整した面積の欄を空にして止まること
- 状態: `new-skill`

#### RS-AREA-03 面積は画素の実面積で

- 上流: 無し
- 問い: 画素の面積を、どの投影で数えるか
- 既存: リポジトリ直下の `AGENTS.md` の関門 1 (面積は等積の投影で)、`raster-data-integration/references/zonal-aggregation.md`
- 確認できたこと: 既存の関門と reference で扱える。UTM の画素は局所では面積がほぼ一定
- 不足: 無し
- 根拠: 既存の reference
- 未検証: 無し
- 統合先: 既存のまま
- 実装: 無し
- テスト: 既存
- 状態: `already-covered`

### 検証の条件 (全体)

#### RS-VAL-01 撮影の来歴の記録

- 上流: `remote-sensing-analysis/SKILL.md` (Record collection + item IDs + search parameters)、`references/authoritative-sources.md`
- 問い: 同じ撮影を、後で同じ値で読み直せるか
- 既存: `dataset-discovery/references/planetary-computer/README.md` (STAC の引き方と署名)、リポジトリ直下の `AGENTS.md` の「派生物の来歴」、千城台の研究の `MANIFEST_s2.json`
- 確認できたこと: 検索の条件と item ID を残す例がある
- 不足: 配信元と処理の版が変わると同じ item ID でも値が変わる、という事実 (測ったこと 1、2) を踏まえ、配信元、コレクション、処理基準、取得日を必ず残すこと
- 根拠: 測ったこと 1、2
- 未検証: 配信元が古い版の item を消すか
- 統合先: 光学の前処理のスキル (RS-CMP-01 の表がそのまま来歴になる)
- 実装: RS-CMP-01 と同じ
- テスト: RS-CMP-01 と同じ
- 状態: `new-skill`

#### RS-VAL-02 出典の鮮度の登録簿

- 上流: 各スキルの `references/authoritative-sources.md` (確かめた日、見直しの周期、見直しのきっかけ)
- 問い: 版の変わる製品の事実を、いつ確かめ直すか
- 既存: `.agents/skills/AGENTS.md` の「事実は測ってから書く」(確かめた日と版を書く)
- 確認できたこと: 確かめた日と版を書く決まりはある。見直しの周期は無い
- 不足: 見直しのきっかけ (再処理、配信元の変更)
- 根拠: 上流の形式
- 未検証: 無し
- 統合先: dataset-discovery のカードの `as_of` に、見直しのきっかけを書く
- 実装: 無し
- テスト: 無し
- 状態: `reference-only`

#### RS-VAL-03 Earth Engine の scale と bestEffort

- 上流: `google-earth-engine/SKILL.md` の Reducers and zonal statistics
- 問い: Earth Engine で統計の解像度が黙って粗くならないか
- 既存: 無し
- 確認できたこと: このリポジトリは Earth Engine を使わない
- 不足: 無し
- 根拠: 無し
- 未検証: 無し
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

#### RS-VAL-04 標高の差の変化と鉛直の基準

- 上流: `change-detection/SKILL.md` (vertical datum agreement)、`point-cloud-lidar/SKILL.md`、`evals.json` の `documented-datum-elevation-change`
- 問い: 2 つの DEM の差を、地面の動きと読んでよいか
- 既存: `terrain-hydrology` (標高の扱い)
- 確認できたこと: 光学と SAR の画像の分析の範囲の外
- 不足: 無し
- 根拠: 無し
- 未検証: 無し
- 統合先: 無し
- 実装: 無し
- テスト: 無し
- 状態: `out-of-scope`

## 状態ごとの件数

68 項目。上の各項目の「状態」の行から数えた。

| 状態 | 件数 | 項目 |
|---|---:|---|
| `already-covered` | 9 | RS-QA-06、RS-CLS-02、RS-CLS-03、RS-CLS-04、RS-CLS-10、RS-SAR-01、RS-SAR-04、RS-ACC-04、RS-AREA-03 |
| `extend-existing` | 10 | RS-RAD-03、RS-RAD-04、RS-SEN-01、RS-SEN-02、RS-CLS-05、RS-CLS-07、RS-CLS-08、RS-SAR-02、RS-SAR-05、RS-ACC-03 |
| `new-skill` | 26 | RS-PHY-02、RS-RAD-01、RS-RAD-02、RS-RAD-05、RS-SEN-05、RS-QA-01、RS-QA-03、RS-QA-04、RS-CMP-01、RS-CMP-02、RS-REG-01、RS-REG-02、RS-IDX-01、RS-IDX-02、RS-COMP-01、RS-CLS-01、RS-OCD-01、RS-OCD-02、RS-OCD-03、RS-OCD-04、RS-OCD-06、RS-ACC-01、RS-ACC-02、RS-AREA-01、RS-AREA-02、RS-VAL-01 |
| `reference-only` | 13 | RS-PHY-01、RS-RAD-06、RS-QA-02、RS-CMP-04、RS-REG-03、RS-IDX-03、RS-COMP-02、RS-CLS-06、RS-OCD-05、RS-TS-01、RS-TS-03、RS-SAR-03、RS-VAL-02 |
| `out-of-scope` | 6 | RS-SEN-04、RS-QA-05、RS-CLS-09、RS-OCD-07、RS-VAL-03、RS-VAL-04 |
| `unresolved` | 4 | RS-SEN-03、RS-CMP-03、RS-IDX-04、RS-TS-02 |

## 新しいスキルの責務の設計

候補 5 つ (`remote-sensing-comparability`、`spectral-index-analysis`、`optical-change-detection`、`land-cover-classification`、`land-cover-area-estimation`) を、`.agents/skills/AGENTS.md` の決まり (答える問いが違うものは別のスキル、同じ問いの手法の違いは reference、データセットの事実は dataset-discovery) に照らした。推奨は 3 つの新しいスキルと、既存のスキルとカードの拡張。

### 推奨の構成

| 候補 | 推奨 | 理由 |
|---|---|---|
| `remote-sensing-comparability` | 作る (名前は `optical-imagery-preparation` も検討) | 「この画像の値を反射率として読めるか、比べる撮影は同じ尺度か」は、どの既存のスキルも答えない。`raster-data-integration` は衛星画像そのものの解析を明示して範囲の外にしている |
| `spectral-index-analysis` | 独立させず、上の前処理のスキルの reference と script にする | 指標の計算は換算とマスクの直後の段で、入力も確かめ方も前処理と同じ。しきい値の決め方は変化検出の側で使う。指標の値で何を言えるかは、`data-variable-semantics` の問い |
| `optical-change-detection` | 作る | 「2 つの撮影の差は地表の変化か」は、SAR の変化 (`sar-change-detection`) と入力も偽の変化の種類も違う |
| `land-cover-classification` | 後回し (作るなら最後) | 2 クラスは `image-segmentation` が扱う。多クラスの分類の評価の部品 (空間の分割、群、基準) は既存にある。足りないのは地図の精度の評価で、それは面積の推定のスキルが担う |
| `land-cover-area-estimation` | 作る (名前は `map-area-estimation` も検討) | 「分類した地図から、クラスや変化の面積と区間をどう推定するか」は、土地被覆に限らず、分類の地図すべての問い。`spatial-sampling-design` は標本を選ぶまでで、推定量は持たない |

実装の順は、前処理 (失敗の多くがここで決まる)、面積の推定 (式が閉じていて既知解で確かめやすい)、光学の変化検出 (前の 2 つの出力を受ける) の順を勧める。データセットの事実 (Sentinel-2 L2A の配信元ごとのカード、Landsat のカードの Landsat 8〜9 と地表面温度) は、どのスキルより先に `dataset-discovery/references/planetary-computer/` などに書ける。

### remote-sensing-comparability (前処理)

- 答える問い: この光学の撮影の値を、地表面反射率としてどう読むか。比べる撮影どうしは、同じ尺度、同じマスク、同じ格子にあるか
- 扱う範囲: Sentinel-2 L2A と Landsat Collection 2 Level-2 の値から反射率への換算 (処理基準、配信元、オフセットの状態をメタデータと値で確かめる)、品質のマスク (SCL、QA_PIXEL、QA_RADSAT)、有効な画素の数、帯の解像度と再標本化、正規化差の指標、マスクの後の合成、撮影ごとの比較可能性の表
- 扱わない範囲: 大気補正そのもの、L1C から L2A を作る処理、センサーの違う反射率の調和 (未決)、SAR、変化の判定、分類
- 入力: STAC の item (JSON) または item ID と配信元、帯の COG、範囲 (CRS つき)
- 出力: 反射率の配列 (または GeoTIFF)、撮影ごとの比較可能性の表 (CSV か Parquet。配信元、コレクション、item ID、処理基準、換算の式と値の出どころ、マスクの規則、有効な割合、CRS、解像度)、比べる組の食い違いの表
- 適用条件: L2A か Level-2 の製品で、処理基準と配信元が分かる
- 停止条件: 処理基準かオフセットの状態が分からない。メタデータと値の確かめが食い違う (補正済みの値に offset が書かれているなど)。処理の段 (L1C と L2A) が混ざる。マスクに定義の外の値がある
- 既存のスキルとの境界: 意味の決まったラスタの集計は `raster-data-integration`。データセットの事実は `dataset-discovery`。変数の意味の照合は `data-variable-semantics`
- 想定する references: 換算 (Sentinel-2、Landsat)、マスク、配信元の確かめ方 (値で確かめる)、指標、合成、読み込みの道具の既定
- 想定する scripts: `scene_manifest.py` (比較可能性の表と食い違い)、`to_reflectance.py` (換算とマスクと有効な数)、`indices.py`
- 必要な検証: 処理基準と配信元を変えた合成の item の既知解。配信元の補正済みの値への二重の適用で止まること。実データの照合 (測ったこと 2〜4 の item で、`GEOAI_REALDATA=1` のときだけ)

### optical-change-detection (光学の変化検出)

- 答える問い: 2 つの撮影 (または撮影の系列) の差は、地表の変化と読めるか。どこが、どれだけ変わったか
- 扱う範囲: 関門 (比較可能性の表、位置のずれ、季節の窓、共通の有効な画素)、指標の差としきい値と感度、縁の偽の変化の確かめ、分類の後の比較の遷移の表、別の理由の確かめ (偽の日付、変わらない対照)
- 扱わない範囲: SAR の変化 (`sar-change-detection`)、反射率への換算 (前処理のスキル)、面積の推定と精度 (面積の推定のスキル)、深層学習の変化検出、ベクトルの版の差
- 入力: 前処理のスキルの出力の形 (反射率と比較可能性の表)、範囲、対照の範囲
- 出力: 変化の画像、関門ごとの判定、有効な面積と変化の面積の表 (地図の面積として)、しきい値の感度の表
- 適用条件: 比較可能性の表が食い違いを出していない
- 停止条件: 関門のどれかが通らない (差の面積を出さない)。陽性の対照で変化が出ない
- 既存のスキルとの境界: SAR は `sar-change-detection`、2 クラスのセグメンテーションは `image-segmentation`、面積の推定は面積の推定のスキル
- 想定する references: 関門、偽の変化 (位置、季節、雲の残り、処理の版)、しきい値、分類の後の比較の誤りの伝わり方、時系列 (未決の項目を含む)
- 想定する scripts: `optical_change.py` (差と関門)、`coregistration.py` (`sar-change-detection` の位相相関の関数をコピー)
- 必要な検証: ずらした合成の画像の縁の偽の変化。片方の日だけ雲の合成。季節だけ違う合成の系列。分類の後の比較の 3 通りの合成 (RS-OCD-04)

### land-cover-area-estimation (面積の推定)

- 答える問い: 分類した地図から、クラス (または変化のクラス) の面積を、誤りを調整してどう推定し、どれだけ不確かか
- 扱う範囲: 地図のクラスを層にした確率標本の推定量、利用者精度と生産者精度、標準誤差と区間、層への標本の割り当て、地図の面積と調整した面積の区別
- 扱わない範囲: 地図を作ること (分類)、標本の点を選ぶ道具そのもの (`spatial-sampling-design` の考え方をコピーして使う)、参照のラベルを付けること
- 入力: 地図のクラスごとの面積 (画素の数と画素の面積)、標本の表 (点 ID、層 = 地図のクラス、参照のクラス、包含確率)
- 出力: 地図の面積、調整した面積と 95% 区間、混同行列 (面積の割合)、クラスごとの精度と区間
- 適用条件: 標本が確率標本で、包含確率が分かる
- 停止条件: 標本が無い (調整した面積を出さない)。標本が便宜の標本で包含確率が無い。層の面積と標本の層が合わない
- 既存のスキルとの境界: 抽出は `spatial-sampling-design`、モデルの評価 (交差検証) は `cross-validation-design`、参照の付け方の確かめは `data-quality-audit`
- 想定する references: 推定量 (原著の本文で照合してから)、割り当て、地図の面積と調整した面積の書き分け
- 想定する scripts: `area_estimate.py`
- 必要な検証: 手計算の既知解、原著の数値例、重みを外すと落ちること、偏った地図の模擬で区間の被覆率

### 既存のスキルとカードの拡張 (新しいスキルを作らない部分)

- `dataset-discovery/references/planetary-computer/`: Sentinel-2 L2A のカード (処理基準、原本の値、STAC に scale と offset が無い、再処理版との並び、帯の解像度、SCL)。Landsat のカードに Landsat 8〜9 と地表面温度。Earth Search を使うなら別の目録のディレクトリ
- `sar-change-detection`: 量ごとの線形と dB の表 (RS-SAR-01)、中央値の注意 (RS-COMP-02)、適応型のフィルタ (RS-SAR-02)、時系列の変化点の検定 (RS-SAR-05)
- `image-segmentation`: 重ねた窓の推論、正規化の値の保存、ラベルの地域と使う地域 (RS-CLS-07、RS-CLS-08)

## 評価課題

後続の実装で改善されるべき開発用の評価課題を、`evals/` の側に 7 件固定した。課題と採点の基準はそちらに置き、エージェントの作業場所に入るこの文書には書かない。課題は、このミッションの調査で選んだ撮影を使う開発用のもので、独立のホールドアウトではない。

## 引き継ぎ

- (RS-09 で済んだ) Olofsson et al. (2014) の本文を入手して式と数値例を照合する。
- Earth Search の `earthsearch:boa_offset_applied` の公式の定義を確かめる。分かるまでは、値で確かめる手順 (同じ撮影の別の配信元、負の反射率の割合) を正とする。
- SCL のクラス 2 の定義が処理基準で変わったかを、製品仕様書の版ごとに確かめる。
- 新しいスキルを足したら、`evals/trigger_cases.yaml` に発火のケースを足す (今はスキルが無いので足していない)。
- 千城台の研究の `break_2seg` と `cp.py`、熊の研究の `landsat.py` は、汎用のスキルへ移す候補。移すときは研究のテストも一緒に移す。
