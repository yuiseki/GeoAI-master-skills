---
kind: catalog
id: estat-gis
description: e-Stat 統計 GIS の境界データと統計データの目録、および統計 LOD の SPARQL。
url: https://www.e-stat.go.jp/gis
access: 画面 /gis/statmap-search が叩く /gis/statmap-search/search_detail が JSON を返す。認証は不要
license: 政府標準利用規約 2.0。規約に CC BY 4.0 と互換と書いてある (2026-09-26 確認)
crs: 境界は datum の指定で JGD2000 か JGD2011。統計 LOD の WKT は EPSG:4612
spatial_coverage: 日本。境界は小地域とメッシュ (1 km、500 m、250 m、125 m)
temporal_coverage: 調査ごと。統計 LOD は 2015 年で止まっている (最新は労働力調査 2019-01)
as_of:
  checked: 2026-10-02
contents:
- 境界データ 54 件 (小地域、メッシュ)
- 統計 LOD (約 20.9 億トリプル)
---

# e-Stat 統計 GIS

## 目録の引き方

`/gis/statmap-search` は JavaScript で描くので、HTML には何も出ない。その画面が叩く `/gis/statmap-search/search_detail` が JSON を返す。2026-10-02 に境界データ 54 件を列挙でき、公開 (更新) 日も取れた。

効く引数は `type` (1 統計データ、2 境界データ)、`aggregateUnitForBoundary` (A 小地域、S/H/Q/E がメッシュ 1 km/500 m/250 m/125 m)、`toukeiCode`、`serveyId`、`datum`、`coordsys`、`format`、`prefCode`。`download_disp_flg=1` を付けないと末端の一覧が空で返る。エラーにならない静かな失敗。

## 配布の URL

- `datum=2011` で JGD2011 版が返る。書かないと JGD2000。
- `code` は 5 桁の市区町村も受ける (台東区は 45,783 バイト、東京都全体の 5,682,172 バイトの 124 分の 1)。
- `format=gml` も 200 を返す。

## 統計 LOD

`https://data.e-stat.go.jp/lod/sparql/alldata/query` は認証が要らず、GeoSPARQL の関数も動く。ただし `geo:asWKT` の値が `<http://xmlns.oracle.com/rdf/geo/srid/4612> POLYGON(...)` の形で、OGC ではなく Oracle の IRI が前に付く。shapely にそのまま渡すと ParseException で落ちる。`> ` で切ってから渡し、座標系は EPSG:4612 (JGD2000) として扱う。HEAD には 405 を返すので、`curl -I` で生死を判定しない。

LOD は 2015 年で止まっている。2020 年国勢調査の境界と LOD の統計値は、同じ版では結べない。
