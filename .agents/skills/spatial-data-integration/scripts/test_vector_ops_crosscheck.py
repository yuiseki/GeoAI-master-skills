"""uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with numpy --with pytest pytest -q test_vector_ops_crosscheck.py"""

# vector_ops.py against independent implementations: DuckDB spatial (point in polygon, planar area, distance,
# GeographicLib's ellipsoidal area), a ray-casting point-in-polygon written here, and a grid estimate of the covered
# share. With GEOAI_REALDATA=1, Kanagawa's municipalities (MLIT N03, 2024) and schools (MLIT P29, 2021).

import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon

sys.path.insert(0, str(Path(__file__).parent))
import vector_ops as vo  # noqa: E402
from test_vector_ops import UTM, X0, Y0, layer, report  # noqa: E402


def con():
    c = duckdb.connect()
    c.sql("install spatial; load spatial;")
    c.sql("set geometry_always_xy = false")       # EPSG:4326 in latitude, longitude order, as ST_Area_Spheroid wants
    return c


def ray_inside(px, py, ring):
    """Even-odd ray casting; a point exactly on an edge is undefined here, so the tests avoid edges."""
    inside = False
    n = len(ring)
    for i in range(n - 1):
        (x1, y1), (x2, y2) = ring[i], ring[i + 1]
        if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


@pytest.fixture
def irregular(tmp_path):
    rng = np.random.default_rng(3)
    polys = []
    for k in range(6):
        cx, cy = X0 + (k % 3) * 3000, Y0 + (k // 3) * 3000
        ang = np.sort(rng.uniform(0, 2 * np.pi, 9))
        r = rng.uniform(600, 1400, 9)
        polys.append({"zid": f"z{k}", "geometry": Polygon(list(zip(cx + r * np.cos(ang), cy + r * np.sin(ang))))})
    pts = [{"pid": i, "geometry": Point(X0 - 1500 + x, Y0 - 1500 + y)}
           for i, (x, y) in enumerate(rng.uniform(0, 9000, (3000, 2)))]
    return layer(tmp_path / "z.gpkg", polys), layer(tmp_path / "p.gpkg", pts), polys, pts


def test_counts_against_duckdb_and_ray_casting(tmp_path, irregular):
    z, p, polys, pts = irregular
    assert vo.main(["count-points", z, p, "--zone-id", "zid", "--predicate", "contains", "--out",
                    str(tmp_path / "c.csv"), "--report", str(tmp_path / "c.json")]) == 0
    ours = dict(pd.read_csv(tmp_path / "c.csv").values)
    ray = {q["zid"]: sum(ray_inside(t["geometry"].x, t["geometry"].y, list(q["geometry"].exterior.coords))
                         for t in pts) for q in polys}
    c = con()
    duck = dict(c.sql(f"""select z.zid, count(p.pid) from st_read('{z}') z left join st_read('{p}') p
                          on st_contains(z.geom, p.geom) group by z.zid""").fetchall())
    assert ours == ray == duck
    r = report(tmp_path / "c.json")
    assert r["points"]["counted"] + r["points"]["outside_all_zones"] == 3000


def test_areas_against_duckdb_planar_and_geographiclib(tmp_path, irregular):
    z, _, polys, _ = irregular
    for method in ("projected", "ellipsoidal"):
        assert vo.main(["area-by", z, "--by", "zid", "--area-unit", "m2", "--area-method", method, "--overlaps",
                        "union", "--out", str(tmp_path / f"{method}.csv"), "--report",
                        str(tmp_path / f"{method}.json")]) == 0
    proj = dict(pd.read_csv(tmp_path / "projected.csv").values)
    ell = dict(pd.read_csv(tmp_path / "ellipsoidal.csv").values)
    c = con()
    planar = dict(c.sql(f"select zid, st_area(geom) from st_read('{z}')").fetchall())
    sph = dict(c.sql(f"""select zid, st_area_spheroid(st_transform(geom, 'EPSG:32654', 'EPSG:4326'))
                         from st_read('{z}')""").fetchall())
    for k in planar:
        assert proj[k] == pytest.approx(planar[k], rel=1e-12)
        assert ell[k] == pytest.approx(sph[k], rel=1e-9)
        # near the UTM central meridian the planar area is k0^2 = 0.9992 of the ellipsoidal area
        assert proj[k] / ell[k] == pytest.approx(0.9996 ** 2, rel=2e-4)


def test_distances_against_duckdb(tmp_path, irregular):
    z, p, _, _ = irregular
    sample = gpd.read_file(p).iloc[:200]
    sp = tmp_path / "s.gpkg"
    sample.to_file(sp)
    assert vo.main(["distance", str(sp), z, "--a-id", "pid", "--distance-unit", "m", "--out",
                    str(tmp_path / "d.csv"), "--report", str(tmp_path / "d.json")]) == 0
    ours = dict(pd.read_csv(tmp_path / "d.csv").values)
    c = con()
    duck = dict(c.sql(f"""select p.pid, min(st_distance(p.geom, z.geom)) from st_read('{sp}') p, st_read('{z}') z
                          group by p.pid""").fetchall())
    for k, v in duck.items():
        assert ours[k] == pytest.approx(v, abs=1e-6)


def test_coverage_against_a_grid_of_distances(tmp_path):
    zone = layer(tmp_path / "z.gpkg", [{"gid": "t", "geometry": Polygon([(X0, Y0), (X0 + 3000, Y0),
                                                                         (X0 + 3000, Y0 + 2000), (X0, Y0 + 2000)])}])
    rng = np.random.default_rng(5)
    parks = [{"geometry": Point(X0 + x, Y0 + y).buffer(r)} for x, y, r in
             zip(rng.uniform(-500, 3500, 8), rng.uniform(-500, 2500, 8), rng.uniform(20, 200, 8))]
    pk = layer(tmp_path / "p.gpkg", parks)
    assert vo.main(["coverage", zone, pk, "--zone-id", "gid", "--buffer", "400", "--distance-unit", "m",
                    "--area-method", "projected", "--out", str(tmp_path / "c.csv"), "--report",
                    str(tmp_path / "c.json")]) == 0
    ours = pd.read_csv(tmp_path / "c.csv")["pct_covered"].iloc[0]
    # independent: cell centres of a 5 m grid within 400 m of any park (no union, no buffer polygon)
    xs, ys = np.meshgrid(X0 + 2.5 + 5 * np.arange(600), Y0 + 2.5 + 5 * np.arange(400))
    pts = gpd.GeoSeries(gpd.points_from_xy(xs.ravel(), ys.ravel()), crs=UTM)
    near = np.zeros(len(pts), bool)
    for g in gpd.read_file(pk).geometry:
        near |= pts.distance(g).to_numpy() <= 400
    assert ours == pytest.approx(100 * near.mean(), abs=0.3)


# Real data (GEOAI_REALDATA=1)

REAL = os.environ.get("GEOAI_REALDATA") == "1"
N03 = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_14_GML.zip"
P29 = "https://nlftp.mlit.go.jp/ksj/gml/data/P29/P29-21/P29-21_14_GML.zip"


def ksj(url, d):
    with urllib.request.urlopen(url, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(d)
    return next(Path(d).rglob("*.geojson"))


@pytest.mark.skipif(not REAL, reason="reads MLIT N03 and P29 for Kanagawa; set GEOAI_REALDATA=1")
def test_real_schools_per_municipality_in_kanagawa(tmp_path):
    n03 = gpd.read_file(ksj(N03, tmp_path / "n03"))
    p29 = ksj(P29, tmp_path / "p29")
    raw = tmp_path / "n03.gpkg"
    n03.to_file(raw)
    # the raw layer has one row per polygon (islands): the code is not a unique zone id
    assert vo.main(["count-points", str(raw), str(p29), "--zone-id", "N03_007", "--predicate", "contains", "--out",
                    str(tmp_path / "raw.csv"), "--report", str(tmp_path / "raw.json")]) == 1
    assert vo.main(["dissolve", str(raw), "--by", "N03_007", "--out", str(tmp_path / "muni.gpkg"), "--report",
                    str(tmp_path / "muni.json")]) == 0
    muni = report(tmp_path / "muni.json")["rows"]
    # the school code repeats for branch classrooms and second sites at other places (17 codes, 43 records): the
    # run stops until the rule is chosen; here every record is a site and counts
    args = ["count-points", str(tmp_path / "muni.gpkg"), str(p29), "--zone-id", "N03_007", "--predicate", "contains",
            "--point-id", "P29_002"]
    assert vo.main(args + ["--out", str(tmp_path / "s.csv"), "--report", str(tmp_path / "s.json")]) == 1
    assert vo.main(args + ["--duplicate-ids", "keep-all", "--out", str(tmp_path / "c.csv"), "--report",
                           str(tmp_path / "c.json")]) == 0
    r = report(tmp_path / "c.json")
    counts = pd.read_csv(tmp_path / "c.csv", dtype={"N03_007": str})
    # agreement with the schools' own municipality code (designated cities carry the city's code, not the ward's)
    names = gpd.read_file(tmp_path / "muni.gpkg")
    pts = gpd.read_file(p29).to_crs(names.crs)
    j = gpd.sjoin(pts, names, predicate="within")
    designated = {"横浜市": "14100", "川崎市": "14130", "相模原市": "14150"}
    name_of = dict(zip(n03["N03_007"], n03["N03_004"]))
    city = [designated.get(name_of[c], c) for c in j["N03_007"]]
    agree = float((pd.Series(city, index=j.index) == j["P29_001"].astype(str)).mean())
    print(json.dumps({"n03_rows": muni["input"], "municipalities": muni["groups"], "points": r["points"],
                      "zones_with_zero": r["zones"]["with_zero"], "code_agreement": agree}, ensure_ascii=False))
    assert r["points"]["input"] == 2638 and counts["count"].sum() == r["points"]["counted"]
    assert len(counts) == muni["groups"] and agree > 0.99
