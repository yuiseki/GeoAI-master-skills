---
kind: catalog
id: mlit-nlftp
description: 国土交通省の国土数値情報の目録 (鉄道、バス停、医療機関、学校、浸水想定区域、将来推計人口メッシュなど)。yuiseki が作った非公式の STAC で、持っているのはメタデータだけ。
url: https://stac.yuiseki.net/mlit-nlftp/
access: items.parquet を DuckDB で読む。使い方の正本は目録の AGENTS.md。配布は zip だけで、範囲だけを読むことはできない
license: 年とデータセットごとに違う。redistribution 列 (allowed、not-allowed、check) で絞る
crs: JGD2011 と JGD2000 が混ざる
spatial_coverage: 日本。範囲 (footprint) は都道府県の外接矩形
temporal_coverage: 年ごと。is_latest は地域ごとの最新
as_of:
  checked: 2026-10-10
contents:
- 国土数値情報の各データセット
tables:
- name: items
  read: https://stac.yuiseki.net/mlit-nlftp/items.parquet
  grain: 1 つのファイル (データセット × 年 × 地域)
  rows: 21603
  id: []
---

# 国土数値情報 (mlit-nlftp)

国土交通省の国土数値情報の目録。鉄道、バス停、医療機関、学校、浸水想定区域、将来推計人口メッシュなど。yuiseki が作った非公式の STAC で、持っているのはメタデータだけ。ファイル (zip) は国土数値情報の配布元にある。

## 目録の引き方

- 入口: `https://stac.yuiseki.net/mlit-nlftp/`
- 使い方の正本は目録の直下の `AGENTS.md` (`https://stac.yuiseki.net/mlit-nlftp/AGENTS.md`)。入口の選び方、ファイルの選び方、データセットの組み合わせ方、再配布の前に確かめること、目録の弱い所が書いてある。まずそれを読む。
- 横断的な問いには `items.parquet` を 1 回引く。2026-10-10 に 21,603 行 (1 行が 1 ファイル)。`catalog.json` (STAC の木) もある。
- `collections.parquet` と `assets.parquet` は無い (404)。

```sql
load httpfs;
select count(*) from 'https://stac.yuiseki.net/mlit-nlftp/items.parquet';
```

## 気をつけること

- Python の `urllib` の既定の User-Agent では、Cloudflare に 403 を返される。User-Agent を付ければ 200 (2026-10-10 に確かめた)。DuckDB と curl は通る。
- ライセンスはデータセットではなく年に付く。`redistribution` 列 (`allowed`、`not-allowed`、`check`) で絞る。ただし `allowed` でも、国土地理院の承認の注記 (`ksj:source_material`) によってはファイルの再配布に承認が要る (以前の調査の記録、未確認)。分析の結果の公開とファイルの再配布を分けて考える。
- 最新の年は都道府県ごとに違う。`is_latest` は地域ごとの最新。
- 範囲 (footprint) は都道府県の外接矩形で、中身の実測ではない。
- 測地系が JGD2011 と JGD2000 で混ざる。古い Shapefile は Shift-JIS。
- 配布は zip だけで、必要な範囲だけを読むことはできない。東京都の 4 データセットは、GeoParquet にしたミラーが `https://z.yuiseki.net/static/ksj/` にある (以前の調査の記録、未確認)。

## 国土地理院の承認の注記 (2026-09〜10 に確かめた)

- カタログが CC BY 4.0、`redistribution` が `allowed` でも、元資料の欄に「測量法に基づく国土地理院長承認 (複製)」があるデータは、ファイルそのものの再配布に国土地理院長の承認が要る。N13 道路 (数値地図 (国土基本情報) が元) がそう。データを分析して結果を公開するのは、出典を書けば問題ない。
- 「承認 (使用)」は別物で、再配布の制約は無い (例: P29 学校 2023 は使用承認)。
- 注記はページだけでなく zip の中のメタデータの来歴も読む。N02 鉄道は、ページに注記の無い 2011、2014 年度も zip の中は複製承認だった。2005〜2014 年度は複製承認つきの 2005 年度版を毎年更新したもので、注記の無い年度も実質は複製の承認の下にあると見る (2026-10-04)。
- A45 国有林野 (2019 年度) は、ページに「複製には国土地理院の長の承認が要る」とあるが承認番号が無く、zip の中の来歴は林野庁の業務資料だけ (2026-10-10)。同じ小班データの上流の林野庁の国有林 GIS データ (G空間情報センター) は PDL1.0。
- 「商用可」の区分 (2019 年度以前など) は旧約款に従い、約款の内容と適用の限界を最終利用者まで伝える義務がある。
- 承認の扱いはデータセットごとにまちまちなので、まとめてミラーしない。ミラーの前に `ksj:source_material` を読む。
- N03 行政区域 (2024 年 1 月 1 日、神奈川県) は 1,275 行で、島ごとに行が分かれる。行政区域コード (N03_007) は一意でなく、市区町村の単位にするには dissolve が要る (58 になる)。P29 学校 (2021 年度、神奈川県) の学校コード (P29_002) は、分教室や別の校舎で繰り返す (17 のコードで 43 件、どれも位置か名前が違う)。属性の行政区域コード (P29_001) は、政令市では区ではなく市のコード (横浜市 14100 など)。2,638 校の位置は、N03 の市区町村と 99.92% 一致した (2026-12-03)。
