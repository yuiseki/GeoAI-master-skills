# 撮影どうしの比較可能性と共通の有効画素

`scripts/compare_scenes.py` が何を確かめ、何を出し、どう確かめたか。反射率に変換し (`to_reflectance.py`)、品質マスクを当てた (`quality_mask.py`) 2 つの観測について、比べてよいかを検査し、観測ごとの manifest、検査の結果、共通の有効画素のマスクを書く。データセットの事実 (メタデータの要素名、配信元ごとの癖) は dataset-discovery のカード (`dataset-discovery/references/sentinel-2-l2a.md`、`dataset-discovery/references/landsat-c2-l2.md`、`planetary-computer/` と `earth-search/` のカード) を正とし、ここには道具の振る舞いを書く。

## 前提

- 入力の反射率は、このスキルの変換と品質マスクを通ったもの。来歴の JSON があり、ファイルの SHA-256 が来歴と合う。
- 比べるのは 2 つの観測 (before と after)。3 つ以上の系列、合成、撮影を選ぶ規則は扱わない。
- 検査は、記録された証拠と分析者が仕様に書いた許容と根拠を照らし合わせる。画像の位置のずれを測ること、BRDF の補正、センサーの間の調和、処理系の違いの補正はしない。
- 検査が pass でも、地表の変化が読めることまでは言わない。差を測ることと、差を地表の変化と読むことは、後の変化の検出の段で扱う。

## 比較の目的

目的は仕様の `purpose` に書く。書かなければ止まる。目的で、必要な検査と判定の向きが変わる。

| 目的 | 問い | 同じ観測か | 主な違い |
|---|---|---|---|
| `distributor_equivalence` | 同じ原製品を別の配信元 (またはアセット) から取ったとき、反射率は同じか | 同じ製品 ID | 全ての共通有効画素で値が一致するか (`values_equal`) |
| `processing_difference` | 同じ撮影の 2 つの処理の版 (原版と再処理版) で、反射率はどれだけ違うか | 同じ撮影で別の製品 | 処理系が違うことが前提。差の大きさを測る。地表の変化ではない |
| `temporal_surface_reflectance` | 日時の違う 2 つの観測の反射率を、画素ごとに比べてよいか | 別の撮影 | 位置合わせ、時間、季節、太陽と観測の角度を検査する |

同じ撮影の原版と再処理版を `temporal_surface_reflectance` で比べると、同じ撮影であることで `acquisition_identity` が fail になり、処理系の違いで `processing` も fail になる。時間の比較として扱わない。

## 仕様

`assets/comparison-spec-example.json` が例。相対パスは仕様のファイルのディレクトリから読む。

| 欄 | 中身 |
|---|---|
| `purpose`、`purpose_rationale` | 目的と、その理由 |
| `bands` | 比べる帯の名前 (シーンの中の名前。例 red、nir) |
| `aoi` | `{whole_grid: true, rationale}` か `{path, crs}` (GeoJSON の多角形。格子と同じ CRS)。書かなければ止まる |
| `scenes.before`、`scenes.after` | 帯ごとの `reflectance`、`provenance`、`quality_mask_provenance`。任意で `product_metadata` (MTD_MSIL2A.xml か MTL.json)、`granule_metadata` (Sentinel-2 の MTD_TL.xml)、`stac_item` (JSON)、`supplement` |
| `tolerances` | 分析者が決める許容。それぞれ `max` (と `min`) と `rationale`。`acquisition_interval_days`、`day_of_year_difference`、`periods`、`sun_zenith_difference_deg`、`sun_azimuth_difference_deg`、`view_angle_difference_deg` |
| `alignment` | 位置合わせの証拠。測った証拠は `registration_reports` (帯ごとの measure_registration.py の報告の `{path, sha256}`。1 つなら旧い形の `registration_report` と `registration_report_sha256` も可)、`tolerance_pixels`、`rationale`、測った帯の外に当てるなら `other_bands_rationale` (宣言)。書いた証拠 (互換) は `method`、`measured_shift_pixels {x, y}`、`tolerance_pixels`、`rationale`、`evidence` |
| `platform_difference_evidence` | 同じセンサー系列の別の衛星を比べるときの証拠 (文字列の一覧) |
| `processing_difference_evidence` | `{report, rationale}`。`processing_difference` の目的で作った検査の結果 |
| `minimum_common_valid_fraction` | `{value, rationale}`。目的ごとに事前に決めた共通の有効割合の基準 (任意) |
| `equivalence_tolerance` | `{max_abs_difference, rationale}`。既定は完全な一致 |

許容の既定値は無い。季節の窓、太陽高度、観測の角度、有効割合の一律のしきい値を、スクリプトは持たない。許容が書かれていなければ、その検査は abstain になる。同じ月の撮影であることを、季節が同じ証拠として扱う規則も無い。

## manifest

観測ごとに `manifest_before.json`、`manifest_after.json` を書く。

- 帯ごと: 配信元、API の版、コレクション、item ID、原製品 ID、アセット ID、衛星、帯の名前と番号、物理量 (`surface_reflectance`) と単位 (無次元の反射率)、補正の状態、保存の状態、scale と offset、式、係数の根拠、ネイティブの解像度、出力の解像度、格子 (CRS、affine、幅、高さ)、各ファイルのパスと SHA-256、来歴に記録された SHA-256、品質マスクの要約 (方針の名前、実際に除いた旗、必ず除く旗、当てた QA と当てていない QA、再標本化、AOI)、観測の角度 (Sentinel-2 は帯ごと)。
- 観測ごと (`fields`): 撮影の日時、処理の日時、処理基準、処理の段、太陽の天頂角と方位角、タイルの ID、Landsat の collection、SR のアルゴリズムと版、処理のソフトウェア、off-nadir の角度、STAC の `datetime` と `created`、雲量 (シーン全体)。

各欄は `{value, source}` で、出どころのファイルと SHA-256 の頭を書く。出どころの優先は、変換の来歴、製品のメタデータ、グラニュールのメタデータ、STAC の item、`supplement` の順。後の出どころが違う値を持てば `field_conflicts` に残す。見つからない欄は `unknown` に名前を書き、推測で埋めない。`supplement` は `value`、`source`、`evidence` が揃わなければ止まる。

撮影の日時は製品のメタデータから取る。Sentinel-2 はグラニュールの `SENSING_TIME`、Landsat は MTL の `DATE_ACQUIRED` と `SCENE_CENTER_TIME`。STAC の `datetime` は配信元が決める値で、同じ製品でも Planetary Computer はデータテイクの開始、Earth Search はグラニュールの撮影時刻だった (下の実データ)。`stac_datetime` として別に残し、撮影の日時には使わない。

Landsat の太陽天頂角は、MTL の `SUN_ELEVATION` から 90 − 高度で求め、そのことを `note` に書く。

グラニュールのメタデータが同じ製品のものかは、STAC の item があれば、その `s2:granule_id` (Planetary Computer) か `s2:tile_id` (Earth Search) と TILE_ID の一致で確かめる。無ければ、衛星、タイル、処理基準、撮影日を製品 ID と照らす。TILE_ID の中の処理の時刻は比べない。2021-02-06 の PB 02.12 の製品では、TILE_ID の時刻が製品 ID より 1 秒後だった。

## 判定

各検査は `pass` (条件が成り立つ根拠がある)、`fail` (条件に反する)、`abstain` (判断に要る情報か検証が足りない) のどれかを、理由 (`reason`)、証拠 (`evidence`)、比べた値 (`values`) とともに返す。総合の判定は、目的が求める検査が全て pass のときだけ pass。1 つでも fail なら fail、fail が無く abstain があれば abstain。点数や平均は作らない。目的が求めない検査は `not_applicable` に理由を書く。

| 検査 | 確かめること | fail | abstain |
|---|---|---|---|
| provenance | 反射率のファイルと品質マスクの来歴の SHA-256 が来歴と合う、変換とマスクの status が ok、ファイルの格子が来歴と合う、1 つの観測の帯が 1 つの製品から来ている、メタデータと STAC の item が同じ製品のもの | どれかが合わない | |
| radiometry | 物理量が地表面反射率、補正の状態が変換済み、保存の状態が lossless、式と係数の根拠がある、ファイルが float32 で NoData が NaN で尺度のタグが無い | どれかが違う | |
| bands | センサー系列、帯の名前、帯の番号が同じ | 違う帯 (B08 と B8A、TM の赤と OLI の赤) | |
| sensor | センサー系列 (MSI、TM、ETM+、OLI) と衛星 | 系列が違う (調和していない) | 同じ系列の別の衛星で、証拠が無い |
| processing | Sentinel-2 は処理基準。Landsat は collection、処理の段、SR のアルゴリズムと版 | 時間の比較と同一製品の比較で違う。版の比較で同じ | 処理系が分からない。時間の比較で違うが、版の違いを測った結果がある |
| acquisition_identity | 製品 ID から読んだ撮影 (衛星、撮影の時刻、軌道、タイルか path/row) | 目的に合わない (時間の比較で同じ撮影、版の比較で別の撮影か同じ製品、同一製品の比較で別の製品) | 製品 ID から撮影が読めない |
| grid | CRS、affine、幅と高さ。画素の大きさと範囲も値に出す | どれかが違う (半画素のずれを含む) | |
| native_resolution | 帯のネイティブの解像度 (Sentinel-2 は帯の表、Landsat の SR は 30 m) | 2 つの観測で違う。どれかのファイルの CRS がメートルの投影座標系でない (経緯度、フィート、単位の名前が分からない、CRS が無い) | 解像度が分からない。格子がネイティブと違い、再標本化の記録が無い |
| alignment | 帯ごとの位置のずれの報告 (SHA-256、before と after の画像と原製品、帯の名前と番号、反射率と品質マスクの来歴、格子、AOI、方法の版、判定、許容) か、分析者が書いたずれと許容。帯ごとの証拠の種類と全体の `coverage` を記録 | どれかの報告が fail。書いたずれが許容を超える | 証拠が無い、欠けがある。報告が abstain、別の AOI、未知の版、比較より緩い許容、測っていない帯に根拠が無い。報告が別の画像、入れ替えた before と after、別の帯の番号や来歴、別の格子、同じ帯に 2 つなら止まる |
| acquisition_time | before が after より前、間隔が許容の中 | 順が逆、間隔が許容の外 | 日時が分からない、許容が無い |
| season | 年間の日の差 (年をまたぐ差は短い方)、または観測ごとの期間 | 許容の外 | 日時が分からない、許容が無い |
| sun_angles | 太陽天頂角の差 (方位角は許容があるときだけ) | 許容の外 | 角度が分からない、許容が無い |
| view_angles | Sentinel-2 は帯ごとの平均の観測の天頂角、Landsat は off-nadir の角度 | 許容の外 | 角度が分からない、許容が無い |
| quality_mask | 品質マスクを当てたか。実際に除いた旗、必ず除く旗、当てた QA、再標本化、AOI | 当てていない帯がある、どれかが違う (方針の名前が同じでも) | |
| common_valid_pixels | 共通の有効画素の数と、仕様に基準があれば割合 | 0 画素、基準を下回る | 格子が違い、数えられない |
| values_equal | 同一製品の比較で、共通の有効画素の反射率が一致するか | 一致しない | 数えられない、共通の有効画素が無い |

補足:

- 変換の前の値の scale と offset が違うことは、fail の理由にしない (radiometry の証拠に、違うことと、それが拒む理由にならないことを書く)。逆に、同じであることは pass の根拠にしない。同じ係数でも値が違えば values_equal が fail になる。
- 位置合わせは、格子の一致とは別の検査。同じ格子でも、画像の中の地物が同じ画素にある保証は無い。このスクリプトはずれを測らない。測るのは `measure_registration.py` で ([image-registration](image-registration.md))、その報告を証拠にすると `evidence_kind` が `measured_registration_report` になる。分析者が書いたずれは `declared_by_analyst` で、理由の文に測っていないと書く。証拠が無ければ abstain になり、画素ごとの比較の総合の判定は pass にならない。
- 同じ系列の別の衛星 (Sentinel-2A と 2B、Landsat 8 と 9) は、差が無いとは仮定しない。証拠を書けば pass、書かなければ abstain。
- 処理系の違いは補正しない。時間の比較で処理系が違えば fail。同じ撮影の 2 つの版の差を測った結果 (`processing_difference` の目的の検査の結果) を `processing_difference_evidence` に書くと abstain になる。差の大きさが目的に十分小さいかは、スクリプトは決めない。
- 品質マスクの除外の規則が同じでも、処理基準が違えば、旗の背後のクラスの意味が違いうる。そのことを quality_mask の証拠に書く。
- 太陽と観測の角度は、タイルか撮影の平均で、AOI の画素ごとの値ではない。

## 共通の有効画素と会計

各観測の有効画素は、比べる全ての帯で反射率が有限の画素 (変換の後の最終の有効画素)。品質マスクだけでは決めない。fill、NoData、ファイルの中のマスク、品質マスクの外は、変換の段で NaN になっている。各観測の全ての帯の有効画素の共通集合を取ってから、観測の間の共通集合を取る。

AOI の中の画素を、排他的な 4 つに分ける。AOI の外は別に数える。

```
全画素 = AOI の外 + AOI の中
AOI の中 = 両方で有効 + 前だけ有効 + 後だけ有効 + 両方で無効
```

どちらかが成り立たなければ止まる。来歴の `pixels` に、4 つの数、AOI の外と中、前の有効割合、後の有効割合、共通の有効割合 (どれも分母は AOI の中) と、観測と帯ごとの AOI の中の無効の数を書く。有効割合が同じでも、有効な画素の位置は一致するとは限らない。共通の有効画素が 0 なら `analysable: false` で、common_valid_pixels は fail。

AOI は、画素の中心が多角形の中にある画素を中とする (GDAL の rasterize、all_touched false)。

## 出力と結び付け

出力のディレクトリには、`manifest_before.json`、`manifest_after.json`、`comparability.json` と、マスクとその来歴を書く。ディレクトリに出力の名前のファイルが 1 つでもあれば、何も書かずに止まる (前の結果を上書きしない)。

- マスクは uint8 の 1 つの帯で、1 が両方で有効、0 が除外。NoData は無い。共通の格子に書く。格子が違えば作らない。
- 総合の判定が pass で、共通の有効画素があるときだけ、`common_valid_mask.tif` と `common_valid_mask.json` (`use: analysis`)。それ以外は `common_valid_mask.diagnostic.tif` と `.diagnostic.json` (`use: diagnostic_only`)。名前で分けるので、診断用のマスクを分析用の名前で読むことはできない。GeoTIFF のタグ `COMPARABILITY_USE` にも書く。
- 検査の結果は、全ての入力 (仕様、帯ごとの反射率と来歴と品質マスクの来歴、メタデータ、STAC の item、AOI) の SHA-256、manifest の SHA-256、マスクの SHA-256 を持つ。マスクの来歴は、検査の結果の SHA-256 と、比べた反射率のファイルの SHA-256 を持つ。
- `compare_scenes.py verify --mask-provenance P --reflectance F...` は、マスクが来歴どおりのファイルか、検査の結果が書いたときのままか、判定が pass か、渡した反射率のファイルの集合が比べたものと一致するかを確かめ、1 つでも違えば終了コード 1。後の段 (分光指標、変化の検出) は、これで別の入力の比較の結果を使っていないことを確かめる。結び付けは中身の SHA-256 なので、中身が同じファイルは同じものとして扱う。

終了コードは、判定が pass なら 0、検査の結果を書いて fail か abstain なら 3、仕様や入力の誤りで止まれば 1 (`comparability.json` に status failed と理由)。

## 既知解 (テスト)

`scripts/test_compare_scenes.py`。合成の DN と QA の GeoTIFF を、このスキルの `quality_mask.py` と `to_reflectance.py` に通して観測を作り、比べる。

| 確かめること | 入力 | 結果 |
|---|---|---|
| 同じ物理量、処理系、格子、位置合わせの証拠あり | 2025-01-31 と 02-10 の S2B、PB 05.11 | 全ての検査が pass、マスクは分析用 |
| 共通マスクの既知解 | 6 × 4 の格子の中央の 4 × 4 が AOI。両方 6、前だけ 3、後だけ 5、両方無効 2。AOI の外は両方で有効 | 外 8、中 16、共通 37.5%、前 56.25%、後 68.75%。マスクの和は 6 |
| scale と offset が違うが反射率は同じ | 同じ製品の原製品の DN (offset −0.1) とオフセットを引いた DN (offset 0) | 総合 pass、値の差 0 |
| 係数は同じだが値が違う | 同じ製品で 1 画素の DN が違う | values_equal が fail、マスクは診断用 |
| 調和していないセンサー系列 | Landsat 7 と 9 (同じ格子)、Sentinel-2 と Landsat 9 | sensor と bands が fail。後者は grid も fail でマスクを作らない |
| 同じ系列の別の衛星 | S2B と S2C | 証拠が無ければ abstain、あれば pass |
| 処理基準だけが違う | PB 05.11 と 05.00 | processing だけが fail。版の差を測った結果を書くと abstain (pass にはならない) |
| 同じ格子で位置合わせが未検証 | 証拠なし | alignment が abstain、総合 abstain、マスクは診断用 |
| 測ったずれが許容を超える | 0.5 画素、許容 0.25 | alignment が fail |
| 半画素ずれた格子 | 原点を 5 m ずらす | grid が fail、画素を数えない |
| ネイティブの解像度が違う | B08 と B8A | native_resolution と bands が fail |
| ネイティブより細かい格子 | 両方 B8A を 10 m で | native_resolution が abstain |
| メートルでない CRS | EPSG:4326 (画素 10 度) と EPSG:2229 (画素 10 フィート)。数としてはネイティブの 10 と同じ | native_resolution が fail (単位)、総合 fail |
| 季節と太陽が違う | 1 月と 7 月 | season (日の差 170) と sun_angles が fail |
| 同じ月の規則が無いこと | 日の差の許容を書かない | season が abstain |
| 日時と角度の情報が無い | メタデータなし | 時間、季節、太陽、観測の角度が abstain。manifest の `unknown` に名前 |
| supplement | 出どころつきの撮影の日時 | 時間は pass、角度は abstain のまま。根拠の無い supplement は止まる |
| 名前は同じだが除外の規則が違う | どちらも方針名 clouds、片方だけ水を除く | quality_mask が fail |
| 来歴や SHA-256 の不一致 | 反射率を 1 画素書き換える、品質マスクの来歴を書き換える | provenance が fail |
| 1 つの観測の帯が別の製品 | 赤と近赤外が別の撮影 | provenance が fail |
| 別の製品のメタデータ | グラニュールの XML を取り違える | provenance が fail |
| 同じ撮影の原版と再処理版 | PB 02.12 と 05.00 | 版の比較では acquisition_identity と processing が pass で差を測る。時間の比較では両方 fail |
| 有効割合が同じで重ならない | 左半分と右半分 | どちらも 50%、共通 0、analysable false |
| 有効割合が同じで一部が重なる | 上半分と左半分 | どちらも 50%、共通 25% |
| 複数の帯の欠け | 近赤外だけ DN の fill | その画素は前の観測で無効 |
| 品質マスクではなく変換の後の有効画素 | QA は残すが DN が fill | その画素は共通の有効画素に入らない |
| 品質マスクを当てていない帯 | マスクの来歴なし | quality_mask が fail |
| 共通の有効画素が 0 | 片方が全て雲 | analysable false、common_valid_pixels が fail |
| 目的ごとの基準 | 基準 0.5 と共通 25% | fail。基準が無ければ pass |
| 判定の規則 | pass と abstain、fail と abstain など | 点数を作らない。abstain は pass にならない |
| 目的、AOI を書かない | | 止まる |
| 結び付け | 別の反射率、足りない反射率、診断用のマスク | verify が通らない |

## 変異のテスト (2026-12-03)

次の 20 の誤りを 1 つずつ入れ、スキル全体を複製した上で、どれもテストが落ちた: 格子の検査を省く、処理基準の違いを無視する、センサーの違いを無視する、来歴の SHA-256 の検査を省く、共通集合を和集合にする、AOI の外を有効割合の分母に入れる、abstain を pass として扱う、品質マスクだけで最終の有効画素を決める、同じ格子を位置合わせの証拠とみなす、マスクを方針の名前だけで比べる、季節の許容を無視する、最初の帯の有効画素だけを使う、同じ撮影を時間の比較として通す、診断用のマスクを分析用の名前で書く、結び付けで反射率のファイルを確かめない、証拠の無い別の衛星を通す、オフセットの違いで拒む、太陽天頂角の許容を無視する、別の製品のグラニュールを通す、値の一致を確かめない。

CRS の単位の検査 (RS-07-fix) には 4 つの誤りを入れ、どれもテストが落ちた: 検査を外す、経緯度の CRS を通す、フィートの CRS を通す、単位の名前を見ずに係数だけを見る。

## 外部の実装との照合

`scripts/test_compare_scenes_crosscheck.py`:

- AOI の画素の中心の規則を、shapely の点と多角形の内外判定 (各画素の中心) と比べ、凹みのある多角形で AOI の中と外の数が一致し、AOI の外にマスクの 1 が無かった。
- 最終の有効画素を、GDAL のマスクの帯 (反射率の GeoTIFF の `read_masks`。NaN の NoData から作られる) と比べ、乱数の雲 (25%) と近赤外だけの fill (5%) を入れた 20 × 15 の 2 つの観測で、共通のマスクと 3 つの数が一致した。
- 格子の範囲を、GDAL の bounds と比べて一致した。
- 5 m と 10 m ずらした格子を、GDAL の warp (最近傍) は値を返して写すが、比較は grid の fail で止まる。止めるのは道具の限界ではなく、位置のずれを丸めないための選択。

判定の規則 (どの条件で pass、fail、abstain か) は外部の実装が無いので、上の既知解で確かめた。

## 実データでの確認 (2026-12-03、GEOAI_REALDATA=1)

Python 3.12.2、numpy 2.5.5、rasterio 1.5.2、GDAL 3.12.2。Sentinel-2 は東京の 2 km 四方 (EPSG:32654 の 388000〜390000、3933000〜3935000、10 m で 40,000 画素)、赤 (B04) と近赤外 (B08)。品質マスクの方針は雲、雲の影、巻雲を除き、水、雪、SCL 2 と 7 を残す (clouds-and-shadows)。Landsat は京都の 1.2 km 四方 (EPSG:32653 の 569775、3873855 から、30 m で 1,600 画素)、赤と近赤外 (nir08)。どれも RS-04 と RS-05 の手順 (窓の切り出し、品質マスク、メタデータつきの変換) を通した。位置合わせの証拠は、どの組にも書いていない。

| 組 | 目的 | 総合 | 検査の結果 | 画素 (AOI の中) |
|---|---|---|---|---|
| S2B 2025-01-31 (N0511) の Planetary Computer と Earth Search Collection 1 | distributor_equivalence | pass | 全て pass。共通の有効画素で赤と近赤外の値の差が 0 | 両方 39,616、両方無効 384 |
| S2A 2021-02-06 の原版 (N0212、Planetary Computer) と再処理版 (N0500、Earth Search Collection 1) | processing_difference | abstain | alignment だけが abstain | 両方 39,704、後だけ 296 |
| 同じ組 | temporal_surface_reflectance | fail | processing、acquisition_identity、acquisition_time が fail | |
| S2B 2025-01-31 と 2025-02-10 (どちらも N0511、R074) | temporal_surface_reflectance | abstain | alignment だけが abstain。時間 (10 日)、季節 (日の差 10)、太陽天頂角 (56.15 度と 53.35 度)、観測の天頂角 (赤 2.685 度と 2.679 度) は許容の中 | 両方 39,220 (98.05%)、前だけ 396、後だけ 124、両方無効 260 |
| S2B 2025-01-21 (雲) と 2025-01-31 | temporal_surface_reflectance | abstain | alignment だけが abstain | 両方 5,120 (12.8%)、前だけ 40、後だけ 34,496、両方無効 344。前の有効割合 12.9%、後 99.04% |
| LE07 2008-05-27 (SLC-off) と LC09 2024-09-12 | temporal_surface_reflectance | fail | sensor (ETM+ と OLI)、bands、processing (LEDAPS_3.4.0 と LaSRC_1.6.0)、quality_mask (除く旗が違う)、season (日の差 108)、sun_angles (24.3 度と 35.9 度) が fail。grid は pass | 両方 874 (54.6%)、前だけ 363、後だけ 256、両方無効 107 |

時間の比較の許容は、テストの中で冬の同じ季節の比較として書いた (間隔 1〜40 日、日の差 30、太陽天頂角の差 6 度、観測の角度の差 2 度)。これらは確かめた値ではなく、この試験のための分析者の判断。

- 同じ原製品の配信元の違いは、変換の後の反射率が全ての画素で一致し、総合 pass になった (位置合わせの証拠は、この目的では要らない)。
- 原版と再処理版の、両方で有効な 39,704 画素の差 (再処理版 − 原版) は、赤で平均 −0.0015、RMSE 0.0215、最大の絶対値 0.486、近赤外で平均 −0.0013、RMSE 0.0246、最大 0.445 だった。後だけ有効の 296 画素は、原版だけにある雲と雲の影で、RS-05 で測った差と同じ数。
- 参考 (スキルの外の試算で、確かめていない): 同じ窓の近赤外を、作業用の位相相関 (ハニングの窓、ピークの放物線の当てはめ) で比べると、原版と再処理版の間に列の方向に約 0.36 画素、行の方向に約 0.07 画素のずれが出た。2025-01-31 と 02-10 の間は 0.01 画素ほど、同じ製品の 2 つの配信元の間は 0 だった。再処理で位置が変わった可能性があり、版の差の一部が位置のずれによることもありうる。方法の確かめ (既知のずれの合成での精度) はしていない。位置合わせの証拠が無い組を pass にしない理由の例として残す。
- STAC の `datetime` は、同じ製品でも Planetary Computer が 01:28:09.024 (データテイクの開始、`PRODUCT_START_TIME`)、Earth Search が 01:37:24.939 (グラニュールの `SENSING_TIME`) だった。manifest の撮影の日時は、どちらもグラニュールの 01:37:24.93913 で一致した。
- 原版と再処理版のグラニュールの `SENSING_TIME` は 01:37:21.683971 と 01:37:21.684441 で、0.5 ミリ秒違った。
- Planetary Computer の Sentinel-2 の STAC には観測の角度が無く (`s2:mean_solar_zenith` と方位角はある)、グラニュールのメタデータ (MTD_TL.xml) に帯ごとの平均の観測の天頂角と方位角がある。Earth Search の STAC の `view:incidence_angle` は撮影の平均の 1 つの値。Landsat の観測の角度は STAC の `view:off_nadir` (どちらの撮影も 0) で、MTL には `ROLL_ANGLE` (Landsat 8〜9) がある。
- Landsat の manifest では、MTL から撮影の日時、太陽の角度、SR のアルゴリズムと版、collection、処理の段を読み、`unknown` は空だった。

## RS-10 の測定の証拠での再実行 (2026-12-04)

2025-01-31 と 02-10 の時間の比較を、近赤外の位置のずれの報告 (pass、変位 0.017, −0.033 画素) を証拠に、赤は別に測った報告を `other_bands_rationale` に書いて流し直すと、alignment が pass、総合も pass になった。原版と再処理版の組は、近赤外の測定が版 1 で fail、版 2 (RS-10-fix の判定) で abstain (中央値 0.375 画素、1 窓が信頼できる超過)、赤は fail なので再実行していない。版 2 でも 2025-01-31 と 02-10 は、全ての窓が余裕を含めて許容に収まり pass のまま。雲の多い 2 つの組は測定が abstain。詳しくは [image-registration](image-registration.md)。

## RS-11 の帯ごとの測定の証拠での再実行 (2026-12-04)

2025-01-31 と 02-10 の時間の比較を、近赤外 (B08) と赤 (B04) のそれぞれの位置のずれの報告 (どちらも pass、RS-10 と同じ規則と許容 0.3 画素) を `registration_reports` に並べて流し直すと、alignment が pass、`coverage` は `measured_all_bands` (宣言の帯なし)、総合も pass になった。その後の指標の差、分類、区域の集計は [index-change](index-change.md)。

## 適用できない条件と未確認

- このスクリプトは位置のずれを測らない。測るのは `measure_registration.py` (平行移動だけ)。分析者が書いた証拠は、許容と照らすだけで正しさを確かめない。証拠が無ければ、画素ごとの時間の比較は abstain。画像の位置の補正はしない。
- BRDF の補正、センサーの間の調和 (HLS など)、処理系の違いの補正はしない。調和済みの製品も、このスキルではまだ扱わない。
- 太陽と観測の角度は、タイルか撮影の平均。AOI の中の画素ごとの角度 (Sentinel-2 の 5 km の格子の角度) は使っていない。
- 季節と植生の段階、雪、浸水、収穫などの地表の状態は確かめない。日付の窓が許容の中でも、フェノロジーが同じとは言えない。
- 3 つ以上の観測の系列、合成、撮影を選ぶ規則、画素ごとの有効な観測の数は扱わない。
- 再投影と再標本化はしない。格子が違えば検査は fail で、共通のマスクも作らない。
- 処理系の違いの大きさを測った結果を、他の撮影や他の場所に当てはめてよいかは確かめていない。
- 実データの窓は東京と京都の冬と秋の撮影だけで、雪、高緯度、山の影の多い場所は確かめていない。
