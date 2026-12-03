---
name: spatial-data-integration
description: 複数の地理データを、分析の単位として決めた単位に結合する。点を面に入れる、最近傍に割り当てる、キーで結ぶ、単位ごとに集計する。ベクタの基本の空間演算 (区域ごとの点の数、Clip、Intersection、Dissolve、Buffer、最短距離、空間の条件での抽出、属性ごとの面積、区域の被覆の割合) を、単位と述語と重なりの規則を明示して行う。結合の前後で全ての行を数え、落ちた行と重複した行を報告する。
---

# spatial-data-integration

結合は、黙って行を落とし、黙って行を増やす。どの結合でも、入力の全ての行がどうなったかを数えてから先に進む。

## すぐ使う

- 使う依頼: 区域ごとの点の数 (0 件の区域も)、区域の中の属性ごとの面積、線や面から一定距離の中の地物、区域のうち施設から一定距離以内の割合、Clip、Intersection、Dissolve、Buffer、点を面に割り当てる結合。
- 使わない依頼: ラスタの値の区域の集計、道路網の上の道のりの距離、境界の違う区域へ集計値を移すこと。これらは別の手順で扱う。
- 入力: GeoPackage、GeoJSON、Shapefile、GeoParquet。CRS が付いていること。
- 実行: `uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb python scripts/vector_ops.py COMMAND ... --out OUT --report OUT.json`。コマンドの一覧と引数は `--help` と [references/vector-operations.md](references/vector-operations.md)。

  ```sh
  uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb python scripts/vector_ops.py \
    count-points tmp/municipalities.gpkg tmp/stations.gpkg --zone-id name --predicate contains \
    --out tmp/stations_per_municipality.csv --report tmp/stations_per_municipality.json
  ```

- 必ず決める引数: 述語 (`--predicate contains|covers`)、距離の単位 (`--distance-unit`)、面積の単位と方法 (`--area-unit`、`--area-method projected|ellipsoidal`)、重なりの規則 (`--overlaps union|sum`)。経緯度のデータで距離や面積を測るなら `--work-crs` (メートルの投影)。
- 出力: 表は CSV、形は GeoPackage。報告の JSON に、行の会計、選んだ規則、単位、投影の尺度、直した形。
- 成否: 終了コード 0 で出力あり。1 は中断で、報告の `errors` に原因と直し方 (経緯度、単位の無い CRS、重複した ID、複数の区域に入る点、無効な形)。中断を既定値で回避しない。

## 手順

1. 結合する 2 つのデータについて、CRS の名前、座標の順、結合キー、時点 (値が表す時点と、公表された時点) と境界の版を確かめる。データセットの説明 (CRS、座標の順、結合キーの一致) と、このスキルの [references/duckdb-spatial.md](references/duckdb-spatial.md) を読む。座標系と測地系 (地理と投影、測地系のずれ、座標の順、距離と面積に向く座標系) は [references/crs-and-datum.md](references/crs-and-datum.md)、述語の違い (contains と covers、touches)、重心、無効な形、隙間と重なりは [references/topology.md](references/topology.md)。 因果の問いで処置の決まった時点が決めてあるなら、処置より前の変数として結ぶ値は、その時点より前に決まった値に限る。
2. 結合の種類を選ぶ (下の表)。時点が違うデータを結ぶなら、同じ年で結ばず、as-of の結合 (行の時刻以前で最も新しい値) にして値の古さを列に残す。記述なら値が表す時点、予測なら公表された時点でそろえる。境界やコードが途中で変わっていれば、共通の単位にそろえてから比べる (`scripts/align_time.py`、[references/spatiotemporal-alignment.md](references/spatiotemporal-alignment.md))。
3. 結合する。入力の各行を、ちょうど 1 つに入った、複数に入った、どれにも入らなかった、に分けて数える。
4. どれにも入らなかった行を見る。種類、場所、値で偏っていないか。最寄りに割り当てるなら距離の上限を決め、割り当てた距離の分布を書く。
5. 複数に入った行の扱いを決める (境界上の点、重なる面)。
6. 単位ごとに集計する。単位の表から左結合して、件数 0 の単位も行として残す。
7. 別の手がかりがあれば照合する。点の属性の国コードと、面に入れて決まった国が一致するか、など。

## 結合の種類

| 種類 | 使う場面 | DuckDB | 気をつけること |
|---|---|---|---|
| 包含 (点を面に) | 点を国、行政区、格子に入れる | `ST_Intersects(面, 点)` | 境界上の点は 2 つの面に入る。海岸の点は面から外れる |
| 最近傍 | 面から外れた点、施設から最寄りの点 | `ST_DWithin` で候補を絞り、距離の最小 | 距離はメートルで測る。上限を決める |
| キー | 国コード、ID で結ぶ | 普通の `join` | 一致しない値を全部書き出す。欠損の符号 (`-99`) |
| 集計 | 単位ごとに件数、合計 | `group by` の後、単位の表から `left join` | 0 の単位を落とさない |
| 空間の演算 | Clip、Intersection、Dissolve、Buffer、距離、被覆の割合 | `scripts/vector_ops.py` | 単位、面積の方法、重なりの規則を選ぶ ([references/vector-operations.md](references/vector-operations.md)) |

## 点を面に割り当てる

`scripts/assign_points.py` は、点を含む面に割り当て、どの面にも入らなければ上限距離以内の最寄りの面に割り当てる。全ての点を `contained`、`contained_multiple`、`nearest`、`unassigned` のどれかに数え、合計が入力と合わなければ止まる。

```sh
uvx --from 'duckdb>=1.5.5' python scripts/assign_points.py \
  hf://datasets/yuiseki/ourairports-2026-08/parquet/airports.parquet id \
  hf://datasets/yuiseki/natural-earth/parquet/v5.1.2/10m_cultural/ne_10m_admin_0_countries.parquet ADM0_A3 \
  --max-km 5 --out airports_country.parquet
```

テストは `uvx --from 'duckdb>=1.5.5' --with pytest pytest scripts/test_assign_points.py`。

`scripts/vector_ops.py` のテストは次のとおり (照合は DuckDB の spatial と、自前の光線の判定、格子の推定と比べる。`GEOAI_REALDATA=1` で国土数値情報の神奈川県の行政区域と学校)。

```sh
uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with pytest pytest -q scripts/test_vector_ops.py
uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with numpy --with pytest pytest -q scripts/test_vector_ops_crosscheck.py
```

上の例は約 1 分で終わる。結合して分かったデータセット固有のことは、このスキルでなく、そのデータセットの説明 (リポジトリにデータセットごとの reference があればそこ) に書く。

## 書き出すもの

- 結合したデータ、結合の種類、キーか空間の条件
- 入力の行数と、区分ごとの件数
- 最寄りに割り当てた距離の上限と、距離の分布
- 割り当たらなかった行の内訳と、それを除いたことで結論が偏りうる向き
- 別の手がかりとの照合の結果
- 各データの時点と境界の版、結合に使った時刻と方法、時点の差の分布、境界の変化をそろえた単位
