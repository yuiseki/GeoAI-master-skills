---
kind: dataset
id: ctrees-agb-100m
description: CTrees が推定した全球の地上部バイオマス密度と不確実性の年次100mラスタ。
url: https://registry.opendata.aws/ctrees-agb-100m-global/
license: CC-BY-4.0。再配布可、出典表示が必要
formats:
- Cloud Optimized GeoTIFF
- Icechunk
crs: EPSG:4326 (配布元のカタログ記載。ファイル自体は未実読)
spatial_coverage: 全球の植生のある陸域
temporal_coverage: 2000〜2025年、年次
as_of:
  checked: 2026-10-25
contents:
- 地上部バイオマス密度の推定値 (Mg/ha)
- 推定の不確実性
tables:
- name: annual_cogs
  read: s3://ctrees-agb-100m-global/cogs/
  grain: 年 × 100m画素。AGBと不確実性が別のCOG
  rows: null
  id: []
  columns:
  - name: agb
    type: raster
    meaning: 地上部バイオマス密度のモデル推定値 (Mg/ha)。炭素量ではない
---

# CTrees の全球地上部バイオマス

## 料金、規模、取得経路

- データ取得は無料。Earthmover の無料アカウントから利用できるほか、AWS Open Data の S3 バケットは匿名で一覧とダウンロードができる。AWS、Earthmover、転送先の計算・保存・通信費は別に確認する。
- 2026-10-25 に `aws s3 ls --no-sign-request s3://ctrees-agb-100m-global/cogs/ --recursive --summarize` を実行し、54 オブジェクト、1,903,959,046,855 バイトを確認した。うち年次AGBと不確実性のCOGが26年 × 2ファイルで、2000年のAGBは38,097,412,231バイト、不確実性は35,285,977,829バイト。残りは補助ファイル。ラスタ画素の値は未実読。
- 入口は [AWS Open Data 登録](https://registry.opendata.aws/ctrees-agb-100m-global/) と [CTrees の公開案内](https://ctrees.org/news/2026-aboveground-biomass-data-release)。AWS では `cogs/` にCOG、`agb_100m_global/` にIcechunkがある。専用の検索APIは未確認。COGをHTTP Rangeで部分読みする方法はあるが、実動作は未確認。
- ライセンスは AWS Open Data 登録で [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) と明記。再配布・改変は出典表示等の条件付きで可能。
- 来歴は CTrees のモデル推定値。衛星画像、航空機LiDAR、現地調査・森林インベントリ等を組み合わせると[CTrees](https://ctrees.org/news/2026-aboveground-biomass-data-release)が説明する。独立した地上真値ではない。

## Hugging Face への凍結

全球・全期間の複製は約1.90 TBなので対象外。日本など対象範囲、対象年、AGBと不確実性を選んだ切り出しなら候補。ただし切り出した結果は派生物なので、原本の版、取得日、切り出し範囲、画素変換の有無、各ファイルのハッシュ、CC BY 4.0 の表示を記録する。数GBに収まるかは切り出し後の実測が必要。公開版を作ったわけではない。

2026-10-25 に東北海道の矩形 (東経143〜147度、北緯42〜46度) を作成し、[Hugging Face に公開](https://huggingface.co/datasets/yuiseki/ctrees-agb-hokkaido-east-100m)した。2010年と2025年のAGB・不確実性を、各10×10画素のブロックに集約した GeoParquet (43,550行) と、4枚の切り出し GeoTIFF を含む。全球の元COGを丸ごと保存せず、AWS の COG を `/vsicurl/` で窓読みした。
- 公開可否は、AWS Open Data Registry の CC BY 4.0 表記に加え、[データセット DOI の DataCite rights metadata](https://api.datacite.org/dois/10.82924/7vmb-zv66) が `cc-by-4.0` と記録していることを根拠にした。帰属表示、DOI、改変内容をカードと `source/ATTRIBUTION.txt` に記載。

- 実測した元ラスターは EPSG:4326、405,000×202,500、int16、0.0008888889度格子。4つの年・変数で有効画素数はそれぞれ4,231,515。元値は10で割って Mg/ha にし、NoData の -9999 を除外した。スケールとNoDataの扱いは[CTrees公式アクセスノートブック](https://github.com/ctrees-products/open-data-examples/blob/main/CTrees_Above_Ground_Biomass_Data_Access.ipynb)に基づく。
- 10×10画素セルは北緯44度で南北約989 m、東西約712 m。1 km は概数であり、セルは正方形・等面積ではない。海など両年とも全画素がNoDataのセルは出力から除いた。
- 公開したGeoParquetの全10属性列を元ラスターから再計算して照合し、形状、EPSG:4326、サンプルジオメトリ境界と5つの大容量ファイルのリモート SHA-256 を確認した。公開リビジョン `5aca74e4aef7799387b5da57ee2dd73f8452772f`。
- 2010年は2020年より前の推定で、提供元は時間外挿への依存が強い可能性を注意している。2010年と2025年の差を実測変化とは扱わない。

## 注意

100m は粒度であり、1画素の実測精度ではない。年ごとの数値を単純に引いて変化と断定せず、不確実性、モデルの版、時間外挿を確認する。ほかの衛星由来の推定値との比較を「独立した現地検証」とは呼ばない。

## サイトの規約との食い違いと、同じ団体のほかのデータ (2026-10-26 確認)

- ctrees.org の利用規約 (terms-of-use) は、サイトからダウンロードするデータを「依頼制、個人・社内利用のみ、商用不可」とする。AWS Open Data の登録とデータセット DOI の CC BY 4.0 とは食い違う。再配布の根拠は AWS の登録と DOI の権利の記載に置き、公開の前にその版を保存する。食い違いは CTrees (info@ctrees.org) への確認が残る。
- AWS Open Data にある CTrees のほかの 2 件 (どちらも匿名で `aws s3 ls --no-sign-request`、us-west-2):
  - `ctrees-amazon-canopy-height`: アマゾンの樹高 4.78 m、2020〜2024 年の平均。Planet NICFI の派生物で NICFI の条件に従う。再配布の可否は NICFI の条件を読むまで未確認。先頭 1,000 件で 7.9 GB、全体は 1,000 件を超え未測定。
  - `ctrees-tree-height-ca-2020`: カリフォルニアの樹高 2020 (NAIP から)、CC BY 4.0。先頭 1,000 件で 18.4 GB、全体は未測定。
- `agb_100m_global/` の Icechunk の合計の大きさは未測定。GitHub の `ctrees-products/open-data-examples` に、Icechunk 経由で AGB を切り出すノートブックがある (ライセンスの記載は無い)。
