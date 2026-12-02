---
kind: catalog
id: earth-search
description: Element 84 の Earth Search。AWS の公開のバケットにある衛星画像 (Sentinel-2、Landsat、Sentinel-1、Copernicus DEM など) の STAC API。認証なしで検索でき、COG は HTTPS で匿名で読める。
url: https://earth-search.aws.element84.com/v1
access: 検索 (POST /v1/search) もファイルも認証なし。署名も要らない。一部の JPEG 2000 とメタデータの href は s3:// で書かれている
license: コレクションごと。Sentinel-2 の 2 つは collection の license が proprietary で、link は Sentinel Data Legal Notice
crs: コレクションごとに違う (Sentinel-2 は MGRS タイルごとの UTM)
spatial_coverage: 全世界
temporal_coverage: コレクションごと
as_of:
  checked: 2026-12-02
contents:
- Sentinel-2 L2A (v1 の sentinel-2-l2a と sentinel-2-c1-l2a)
- Sentinel-2 L1C、Landsat Collection 2 Level-2、Sentinel-1 GRD、Copernicus DEM、NAIP (この調査では読んでいない)
---

# Earth Search (Element 84)

AWS の公開のバケットにある衛星画像の STAC API。2026-12-02 に、Sentinel-2 L2A の 2 つのコレクションを確かめた。

## API の版

| 版 | URL | 状態 | Sentinel-2 L2A のコレクション |
|---|---|---|---|
| v1 | `https://earth-search.aws.element84.com/v1` | 運用中 (STAC 1.0.0) | `sentinel-2-l2a` と `sentinel-2-c1-l2a` |
| v2 | `https://earth-search.aws.element84.com/v2` | ベータ (変わりうる) | `sentinel-2-l2a` だけ。中身は v1 の `sentinel-2-c1-l2a` |

同じ `sentinel-2-l2a` という名前でも、v1 と v2 では中身が違う。カードと分析の記録には、API の URL (版を含む) とコレクションの ID を必ず一緒に書く。この調査で実際に読んだのは v1 だけ。

v2 について、Element 84 の公式の文書 ([docs/collections/sentinel-2-l2a.md](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md)、2026-10-06 の commit 184b253 の版) が書いていること (読んだだけで、確かめていない):

- v1 の `sentinel-2-c1-l2a` の item は、v2 では `sentinel-2-l2a` に入り、item の ID は変わらない。v2 に `sentinel-2-c1-l2a` は無い。
- STAC の版が 1.0.0 から 1.1.0 に上がり、eo、projection、raster、storage の拡張の版も上がる。複数の帯の item は 1.1.0 の `bands` の書き方になる。
- v2 は Collection 1 の処理基準 (05.00 以上) だけを索引し、05.09 を除く (05.09 は Collection 1 から外された)。
- `tileinfo_metadata` のアセットと、v1 の `canonical`、`via`、`thumbnail` のリンクは無くなる。

## Sentinel-2 L2A の 2 つのコレクション (v1)

| | [sentinel-2-l2a](sentinel-2-l2a.md) | [sentinel-2-c1-l2a](sentinel-2-c1-l2a.md) |
|---|---|---|
| 公式の文書の説明 | 原本の JPEG 2000 と COG のアセット、全ての処理基準 | 処理基準 5.0 以上 (Collection 1) の COG |
| item の数 (公式の文書) | 約 5,160 万 | 約 3,060 万 |
| item の ID | `S2B_54SUE_20250131_0_L2A` (末尾の 0、1 は同じ日の別の製品) | `S2B_T54SUE_20250131T013157_L2A` |
| 同じ撮影の原版と再処理版 | 両方が並ぶ (`_0` が原版、`_1` が再処理版の例がある) | 再処理版か、05.00 以上の原版だけ |
| COG の値 (2026-12-02 の実測) | item によって、原製品の DN のままのものと、オフセットを引いて 1 で切り詰めたものが混ざる | 原製品の DN のまま |
| 尺度とオフセットの記述 | STAC の `raster:bands` だけ (ファイルには無い)。値の状態と食い違う item がある | STAC とファイルの両方に scale 0.0001、offset −0.1。値と合う |
| JPEG 2000 のアセット | あり (`red-jp2` など。href は s3://) | なし |
| 製品メタデータ | `product_metadata` (s3://) が無い item もある | `product_metadata` (HTTPS) |

どちらも Copernicus の同じ原製品から作られるので、`s2:product_uri` (SAFE の名前) が一致すれば同じ原製品。Planetary Computer の [sentinel-2-l2a](../../references/planetary-computer/sentinel-2-l2a.md) とも、このキーで結べる。原製品の仕様と、補正の状態の判断の規則は [sentinel-2-l2a](../sentinel-2-l2a.md) にある。

## 資料の種類

配信元の挙動について読んだ資料を、確からしさで分ける。

| 資料 | 種類 | 書いていること |
|---|---|---|
| [Element 84 の文書](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md) | 公式の文書 | 2022-01-25 以降の item は、COG への変換で一部にオフセットを当てた。当てたかどうかは `raster:bands` で分かり、offset が 0 でなければ scale の後に当てる |
| [issue 24](https://github.com/Element84/earth-search/issues/24) の Element 84 の開発者 (gadomski、2023-12-12) の返信 | 開発者の説明 | アーカイブ全体を `sentinel-2-c1-l2a` に再処理する。そこでは値にオフセットを当てず、scale と offset を TIFF のメタデータに書く。既存のコレクションはいずれ廃止 |
| [issue 66](https://github.com/Element84/earth-search/issues/66) (2025-03〜2026-10)、[issue 71](https://github.com/Element84/earth-search/issues/71) (2025-09〜2026-08) | 第三者の報告 | `sentinel-2-l2a` で、`earthsearch:boa_offset_applied` が false なのに値は補正済みの item、`raster:bands` の offset −0.1 を当てると反射率の多くが負になる item の例。2022 年、2024 年、2025 年の item。Element 84 の返信は無い |

issue の報告は、報告された item についての事実で、全てのアセットに成り立つ仕様ではない。このカードでは、自分で読んだ item の結果 (各コレクションのカード) と並べて扱う。

## 探し方とアクセス

```sh
curl -X POST https://earth-search.aws.element84.com/v1/search -H 'Content-Type: application/json' -d '{
  "collections": ["sentinel-2-c1-l2a"],
  "intersects": {"type": "Point", "coordinates": [139.6, 35.55]},
  "datetime": "2025-01-01T00:00:00Z/2025-02-28T23:59:59Z",
  "query": {"mgrs:grid_square": {"eq": "UE"}, "eo:cloud_cover": {"lt": 10}}, "limit": 50}'
```

- `datetime` は RFC 3339 の日時で書く。`2018-04-01/2018-04-30` のような日付だけの範囲は 400 になった (2026-12-02)。
- MGRS タイルの絞り込みは `mgrs:utm_zone`、`mgrs:latitude_band`、`mgrs:grid_square` の 3 つ (Planetary Computer の `s2:mgrs_tile` は無い)。
- COG の href は HTTPS (`sentinel-cogs.s3.us-west-2.amazonaws.com`、`e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com`) で、署名なしで Range で読める。
- `sentinel-2-l2a` の JPEG 2000 の href は `s3://sentinel-s2-l2a/tiles/...`。`https://sentinel-s2-l2a.s3.eu-central-1.amazonaws.com/tiles/...` に置き換えると、2025-02-10 の item の `R10m/B04.jp2` は匿名で読めた (Range で 206)。2025-01-31 と 2021-02-06 の item の href は `R10m/` を含まないパスを指し、そこには何も無かった (404)。href を推測で直して読むことはしていない。
- 製品メタデータの href (`.../product_metadata.xml`、s3://) を同じように置き換えると 404 だった (2025-02-10 の item)。

## 未確認

- v2 の実際の item と値。
- `earthsearch:boa_offset_applied` の公式の定義。
- `sentinel-s2-l2a` のバケットの利用の条件 (料金を払う側の設定かどうか)。匿名で読めたのは 1 件の Range の要求だけ。
- Landsat など、ほかのコレクション。
