"""uvx --with numpy --with scipy --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with pandas --with pytest pytest -q test_ann.py"""

# Known answers for ann.py: the average nearest neighbour statistics of Clark and Evans (1954), which ArcGIS Pro's
# Average Nearest Neighbor tool also uses, on small point sets whose distances are known by hand.

import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).parent))
import ann  # noqa: E402

UTM = "EPSG:32654"
X0, Y0 = 500000.0, 3900000.0


def layer(path, xy, crs=UTM, extra=None):
    gpd.GeoDataFrame({"pid": range(len(xy)), **(extra or {})}, geometry=[Point(x, y) for x, y in xy],
                     crs=crs).to_file(path)
    return str(path)


def area_layer(path, geom, crs=UTM):
    gpd.GeoDataFrame({"k": [1]}, geometry=[geom], crs=crs).to_file(path)
    return str(path)


def run(tmp, args, name="a"):
    out = tmp / f"{name}.csv"
    code = ann.main([*map(str, args), "--out", str(out)])
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    return code, (pd.read_csv(out).iloc[0] if out.exists() else None), rep


def square_grid(k, step):
    return [(X0 + i * step, Y0 + j * step) for i in range(k) for j in range(k)]


def test_a_regular_grid_against_the_formulas(tmp_path):
    pts = layer(tmp_path / "p.gpkg", square_grid(10, 100.0))          # 100 points, every nearest neighbour 100 m
    code, r, rep = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean"])
    n, a = 100, 1e6
    de = 0.5 / math.sqrt(n / a)
    se = 0.26136 / math.sqrt(n * n / a)
    assert code == 0 and r["n"] == 100
    assert r["observed_mean_m"] == pytest.approx(100.0)
    assert r["expected_mean_m"] == pytest.approx(de) == pytest.approx(50.0)
    assert r["nn_ratio"] == pytest.approx(2.0)
    assert r["standard_error_m"] == pytest.approx(se)
    assert r["z_score"] == pytest.approx((100.0 - de) / se)
    assert r["p_value"] == pytest.approx(math.erfc(abs(r["z_score"]) / math.sqrt(2)))
    assert rep["pattern"] == "dispersed" and rep["area"]["source"] == "value"


def test_the_constant_is_the_standard_deviation_of_the_csr_mean():
    # Var(d) under complete spatial randomness = (4 - pi) / (4 pi rho): its square root is 0.26136 / sqrt(rho)
    assert math.sqrt((4 - math.pi) / (4 * math.pi)) == pytest.approx(0.26136, abs=1e-5)


def test_coincident_points_are_a_choice(tmp_path):
    xy = [(X0, Y0), (X0, Y0), (X0 + 300, Y0), (X0 + 300, Y0 + 400)]
    pts = layer(tmp_path / "p.gpkg", xy)
    base = [pts, "--area-m2", "1e6", "--distance", "euclidean"]
    code, _, rep = run(tmp_path, base + ["--coincident", "stop"], "stop")
    assert code == 1 and "coincident" in " ".join(rep["errors"])
    code, r, rep = run(tmp_path, base + ["--coincident", "keep"], "keep")
    # nearest distances 0, 0, 300, 400 (the pair at one place counts twice, at distance 0)
    assert code == 0 and r["n"] == 4 and r["observed_mean_m"] == pytest.approx(175.0)
    assert rep["points"]["coincident_points"] == 2
    code, r, rep = run(tmp_path, base + ["--coincident", "merge"], "merge")
    # one point per location: 300 and 300 and 400
    assert code == 0 and r["n"] == 3 and r["observed_mean_m"] == pytest.approx(1000.0 / 3)


def test_manhattan_distance(tmp_path):
    pts = layer(tmp_path / "p.gpkg", [(X0, Y0), (X0 + 30, Y0 + 40), (X0 + 1000, Y0 + 1000)])
    _, e, _ = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean"], "e")
    _, m, _ = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "manhattan"], "m")
    assert e["observed_mean_m"] == pytest.approx((50 + 50 + math.hypot(970, 960)) / 3)
    assert m["observed_mean_m"] == pytest.approx((70 + 70 + 1930) / 3)


def test_the_area_from_a_polygon_a_value_or_the_enclosing_rectangle(tmp_path):
    xy = [(X0 + 100, Y0 + 100), (X0 + 400, Y0 + 100), (X0 + 100, Y0 + 300)]
    pts = layer(tmp_path / "p.gpkg", xy)
    region = area_layer(tmp_path / "r.gpkg", box(X0, Y0, X0 + 1000, Y0 + 2000))
    _, r, rep = run(tmp_path, [pts, "--area-polygon", region, "--coincident", "keep", "--distance", "euclidean"], "p")
    assert rep["area"]["m2"] == pytest.approx(2e6) and r["expected_mean_m"] == pytest.approx(0.5 / math.sqrt(3 / 2e6))
    _, r, rep = run(tmp_path, [pts, "--area-enclosing-rectangle", "axis-aligned", "--coincident", "keep",
                               "--distance", "euclidean"], "mer")
    assert rep["area"]["m2"] == pytest.approx(300 * 200) and rep["area"]["source"] == "axis-aligned enclosing rectangle"
    pts2 = layer(tmp_path / "q.gpkg", [(X0, Y0), (X0 + 300, Y0 + 300), (X0 + 10, Y0 + 20), (X0 + 290, Y0 + 280)])
    _, _, a = run(tmp_path, [pts2, "--area-enclosing-rectangle", "axis-aligned", "--coincident", "keep",
                             "--distance", "euclidean"], "axis")
    _, _, b = run(tmp_path, [pts2, "--area-enclosing-rectangle", "minimum-rotated", "--coincident", "keep",
                             "--distance", "euclidean"], "rot")
    assert a["area"]["m2"] == pytest.approx(90000) and b["area"]["m2"] < 0.2 * a["area"]["m2"]


def test_the_area_has_no_default(tmp_path):
    pts = layer(tmp_path / "p.gpkg", square_grid(3, 100.0))
    with pytest.raises(SystemExit):
        ann.main([pts, "--coincident", "keep", "--distance", "euclidean", "--out", str(tmp_path / "x.csv")])


def test_points_outside_the_polygon_and_filters_are_counted(tmp_path):
    xy = [(X0 + 100, Y0 + 100), (X0 + 200, Y0 + 100), (X0 + 5000, Y0), (X0 + 300, Y0 + 100)]
    pts = layer(tmp_path / "p.gpkg", xy, extra={"open": ["Y", "Y", "Y", "N"]})
    region = area_layer(tmp_path / "r.gpkg", box(X0, Y0, X0 + 1000, Y0 + 1000))
    code, r, rep = run(tmp_path, [pts, "--area-polygon", region, "--keep-inside", "--where", "open = 'Y'",
                                  "--coincident", "keep", "--distance", "euclidean"])
    p = rep["points"]
    assert code == 0 and r["n"] == 2 and r["observed_mean_m"] == pytest.approx(100.0)
    assert (p["input"], p["excluded_by_filter"], p["outside_area"], p["used"]) == (4, 1, 1, 2)


def test_a_clustered_pattern(tmp_path):
    xy = [(X0 + 500 + dx, Y0 + 500 + dy) for dx in (0, 5) for dy in (0, 5)] * 1
    pts = layer(tmp_path / "p.gpkg", xy)
    code, r, rep = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean"])
    assert r["nn_ratio"] < 1 and r["z_score"] < -1.96 and rep["pattern"] == "clustered"


def test_donnelly_edge_correction(tmp_path):
    pts = layer(tmp_path / "p.gpkg", square_grid(10, 100.0))
    region = area_layer(tmp_path / "r.gpkg", box(X0 - 50, Y0 - 50, X0 + 950, Y0 + 950))
    _, r, rep = run(tmp_path, [pts, "--area-polygon", region, "--coincident", "keep", "--distance", "euclidean",
                               "--edge-correction", "donnelly"])
    n, a, perim = 100, 1e6, 4000.0
    de = 0.5 * math.sqrt(a / n) + (0.0514 + 0.041 / math.sqrt(n)) * perim / n
    se = math.sqrt(0.0703 * a / n ** 2 + 0.037 * perim * math.sqrt(a / n ** 5))
    assert r["expected_mean_m"] == pytest.approx(de) and r["standard_error_m"] == pytest.approx(se)
    assert rep["edge_correction"]["method"] == "donnelly"


def test_longitude_latitude_is_refused(tmp_path):
    pts = layer(tmp_path / "p.gpkg", [(139.0, 35.0), (139.001, 35.0), (139.0, 35.001)], crs="EPSG:4326")
    code, _, rep = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean"])
    assert code == 1 and "metre" in " ".join(rep["errors"])
    code, r, _ = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean",
                                "--work-crs", UTM], "w")
    assert code == 0 and r["n"] == 3


def test_fewer_than_two_points_stop(tmp_path):
    pts = layer(tmp_path / "p.gpkg", [(X0, Y0)])
    code, _, rep = run(tmp_path, [pts, "--area-m2", "1e6", "--coincident", "keep", "--distance", "euclidean"])
    assert code == 1 and "two" in " ".join(rep["errors"])


def test_the_p_value_is_two_sided():
    n, a = 100, 1e6
    s0 = ann.stats(np.array([50.0, 50.0]), n, a)                    # observed = expected: z 0, p 1
    d = 50.0 + 1.96 * s0["standard_error_m"]
    s = ann.stats(np.array([d, d]), n, a)
    assert s0["p_value"] == pytest.approx(1.0) and s["z_score"] == pytest.approx(1.96)
    assert s["p_value"] == pytest.approx(0.05, abs=1e-3)
