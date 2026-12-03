"""uvx --with numpy --with scipy --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with pandas --with pointpats --with pytest pytest -q -s test_ann_crosscheck.py"""

# ann.py against independent work: PySAL's pointpats for the nearest-neighbour distances, and Monte Carlo
# simulations of complete spatial randomness on a torus (no edge: the Clark and Evans mean and its standard error) and
# in a square (with an edge: why the plain expectation is too small and how Donnelly's correction does). With
# GEOAI_REALDATA=1: the schools of Yokohama (MLIT P29, 2021) in the city's area (MLIT N03, 2024).

import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ann  # noqa: E402
from test_ann import X0, Y0, layer  # noqa: E402


def test_nearest_distances_against_pointpats(tmp_path):
    import pointpats
    rng = np.random.default_rng(0)
    xy = rng.uniform(0, 5000, (400, 2))
    pts = layer(tmp_path / "p.gpkg", [(X0 + x, Y0 + y) for x, y in xy])
    assert ann.main([pts, "--area-m2", "2.5e7", "--coincident", "keep", "--distance", "euclidean", "--out",
                     str(tmp_path / "a.csv")]) == 0
    ours = pd.read_csv(tmp_path / "a.csv").iloc[0]
    pp = pointpats.PointPattern(xy)
    assert ours["observed_mean_m"] == pytest.approx(pp.mean_nnd, rel=1e-9)
    assert np.allclose(np.sort(ann.nearest(xy, "euclidean")), np.sort(pp.nnd.ravel()))


def torus_nn(xy, side):
    from scipy.spatial import cKDTree
    d, _ = cKDTree(xy, boxsize=side).query(xy, k=2)
    return d[:, 1]


def test_the_csr_mean_and_its_standard_error_on_a_torus():
    rng = np.random.default_rng(1)
    n, side, reps = 200, 1000.0, 4000
    means = np.array([torus_nn(rng.uniform(0, side, (n, 2)), side).mean() for _ in range(reps)])
    s = ann.stats(np.array([1.0, 1.0]), n, side * side)
    print("torus: mean", means.mean(), "expected", s["expected_mean_m"], "sd", means.std(ddof=1), "se",
          s["standard_error_m"])
    assert means.mean() == pytest.approx(s["expected_mean_m"], rel=0.01)
    assert means.std(ddof=1) == pytest.approx(s["standard_error_m"], rel=0.05)


def test_the_edge_of_a_square_and_donnelly():
    rng = np.random.default_rng(2)
    n, side, reps = 100, 1000.0, 3000
    means = np.array([ann.nearest(rng.uniform(0, side, (n, 2)), "euclidean").mean() for _ in range(reps)])
    plain = ann.stats(np.array([1.0, 1.0]), n, side * side)
    don = ann.stats(np.array([1.0, 1.0]), n, side * side, "donnelly", 4 * side)
    z_plain = (means - plain["expected_mean_m"]) / plain["standard_error_m"]
    print("square: simulated mean", means.mean(), "plain", plain["expected_mean_m"], "donnelly",
          don["expected_mean_m"], "share |z| > 1.96 plain", float((abs(z_plain) > 1.96).mean()))
    # the edge makes neighbours farther: the plain expectation is too small, Donnelly's is within 1 %
    assert means.mean() > plain["expected_mean_m"] * 1.03
    assert means.mean() == pytest.approx(don["expected_mean_m"], rel=0.01)
    assert float((abs(z_plain) > 1.96).mean()) > 0.1           # CSR is rejected too often without the correction


REAL = os.environ.get("GEOAI_REALDATA") == "1"
N03 = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_14_GML.zip"
P29 = "https://nlftp.mlit.go.jp/ksj/gml/data/P29/P29-21/P29-21_14_GML.zip"


@pytest.mark.skipif(not REAL, reason="reads MLIT N03 and P29 for Kanagawa; set GEOAI_REALDATA=1")
def test_real_schools_of_yokohama(tmp_path):
    import geopandas as gpd
    for u, d in ((N03, "n03"), (P29, "p29")):
        with urllib.request.urlopen(u, timeout=120) as r:
            zipfile.ZipFile(io.BytesIO(r.read())).extractall(tmp_path / d)
    n03 = gpd.read_file(next((tmp_path / "n03").rglob("*.geojson")))
    city = n03[n03["N03_004"] == "横浜市"].dissolve("N03_004", as_index=False)
    city.to_file(tmp_path / "yokohama.gpkg")
    schools = str(next((tmp_path / "p29").rglob("*.geojson")))
    res = {}
    poly = ["--area-polygon", str(tmp_path / "yokohama.gpkg"), "--keep-inside"]
    cases = {"keep": poly + ["--coincident", "keep"], "merge": poly + ["--coincident", "merge"],
             "donnelly": poly + ["--coincident", "keep", "--edge-correction", "donnelly"],
             "rectangle": ["--area-enclosing-rectangle", "axis-aligned", "--where", "P29_001 = '14100'",
                           "--coincident", "keep"]}
    for name, args in cases.items():
        out = tmp_path / f"{name}.csv"
        assert ann.main([schools, *args, "--distance", "euclidean", "--work-crs", "EPSG:6677", "--out",
                         str(out)]) == 0
        rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
        res[name] = {k: round(rep[k], 4) for k in ("n", "observed_mean_m", "expected_mean_m", "nn_ratio", "z_score")}
        res[name]["area_km2"] = round(rep["area"]["km2"], 2)
        res[name]["coincident_points"] = rep["points"]["coincident_points"]
    print(json.dumps(res, ensure_ascii=False, indent=1))
    assert res["keep"]["n"] > 1000 and res["keep"]["nn_ratio"] < 1
    assert res["merge"]["n"] <= res["keep"]["n"]
