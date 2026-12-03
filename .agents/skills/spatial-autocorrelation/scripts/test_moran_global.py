"""uvx --with numpy --with shapely --with geopandas --with pyogrio --with pandas --with pytest pytest -q test_moran_global.py"""

# Known answers for moran_global.py: global Moran's I with contiguity weights and its analytical test under the
# normality assumption, computed by hand for four squares in a row.

import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent))
import moran_global as mg  # noqa: E402

UTM = "EPSG:32654"


def polys(path, boxes, values=None, ids=None):
    ids = ids or [f"u{i}" for i in range(len(boxes))]
    d = {"uid": ids}
    if values is not None:
        d["v"] = values
    gpd.GeoDataFrame(d, geometry=[box(*b) for b in boxes], crs=UTM).to_file(path)
    return str(path)


ROW4 = [(0, 0, 1, 1), (1, 0, 2, 1), (2, 0, 3, 1), (3, 0, 4, 1)]


def run(tmp, args, name="m"):
    out = tmp / f"{name}.csv"
    code = mg.main([*map(str, args), "--out", str(out)])
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    return code, (pd.read_csv(out).iloc[0] if out.exists() else None), rep


BASE = ["--id", "uid", "--value", "v", "--contiguity", "queen", "--standardization", "row", "--islands", "stop"]


def test_four_squares_in_a_row(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [1, 2, 3, 4])
    code, r, rep = run(tmp_path, [p, *BASE])
    assert code == 0
    assert r["morans_i"] == pytest.approx(0.4)
    assert r["expected_i"] == pytest.approx(-1 / 3)
    assert r["variance_normality"] == pytest.approx(68 / 240 - 1 / 9)
    assert r["z_normality"] == pytest.approx((0.4 + 1 / 3) / math.sqrt(68 / 240 - 1 / 9))
    assert r["p_normality"] == pytest.approx(math.erfc(abs(r["z_normality"]) / math.sqrt(2)))
    w = rep["weights"]
    assert (w["s0"], w["s1"], w["s2"]) == pytest.approx((4.0, 5.5, 17.0))
    assert w["neighbours"] == {"min": 1, "median": 1.5, "max": 2} and w["islands"] == []


def test_binary_weights(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [1, 2, 3, 4])
    code, r, rep = run(tmp_path, [p, "--id", "uid", "--value", "v", "--contiguity", "queen", "--standardization",
                                  "binary", "--islands", "stop"])
    # binary: S0 = 6, z'Wz = 2 (0.75 - 0.25 + 0.75) = 2.5, I = 4 / 6 * 2.5 / 5 = 1 / 3
    assert r["morans_i"] == pytest.approx(1 / 3)
    assert rep["weights"]["s0"] == 6.0


def test_queen_and_rook_differ_on_corners(tmp_path):
    # a 2 x 2 block: rook has no diagonal neighbours
    p = polys(tmp_path / "p.gpkg", [(0, 0, 1, 1), (1, 0, 2, 1), (0, 1, 1, 2), (1, 1, 2, 2)], [1, 5, 5, 1])
    _, q, qr = run(tmp_path, [p, *BASE], "q")
    _, r, rr = run(tmp_path, [p, "--id", "uid", "--value", "v", "--contiguity", "rook", "--standardization", "row",
                              "--islands", "stop"], "r")
    assert qr["weights"]["s0"] == 4.0 and qr["weights"]["neighbours"]["max"] == 3
    assert rr["weights"]["neighbours"]["max"] == 2
    assert r["morans_i"] == pytest.approx(-1.0) and q["morans_i"] > r["morans_i"]
    # queen on 2 x 2 is a complete graph: I = E[I] = -1/3 for any values, and the variance is 0
    assert q["morans_i"] == pytest.approx(-1 / 3) and math.isnan(q["z_normality"]) and "degenerate" in qr


def test_an_island_is_a_choice(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4 + [(10, 10, 11, 11)], [1, 2, 3, 4, 9])
    code, _, rep = run(tmp_path, [p, *BASE], "stop")
    assert code == 1 and "island" in " ".join(rep["errors"]) and "u4" in " ".join(rep["errors"])
    base = ["--id", "uid", "--value", "v", "--contiguity", "queen", "--standardization", "row"]
    code, k, krep = run(tmp_path, [p, *base, "--islands", "keep"], "keep")
    assert code == 0 and krep["weights"]["islands"] == ["u4"] and krep["weights"]["s0"] == 4.0 and k["n"] == 5
    code, d, drep = run(tmp_path, [p, *base, "--islands", "drop"], "drop")
    assert code == 0 and d["n"] == 4 and d["morans_i"] == pytest.approx(0.4)
    assert drep["units"]["dropped_islands"] == ["u4"]


def test_values_joined_by_id(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4)
    vals = tmp_path / "v.csv"
    pd.DataFrame({"code": ["u3", "u1", "u0", "u2"], "density": [4, 2, 1, 3]}).to_csv(vals, index=False)
    code, r, rep = run(tmp_path, [p, "--id", "uid", "--values", vals, "--values-id", "code", "--value", "density",
                                  "--contiguity", "queen", "--standardization", "row", "--islands", "stop"])
    assert code == 0 and r["morans_i"] == pytest.approx(0.4)
    pd.DataFrame({"code": ["u3", "u1", "u0"], "density": [4, 2, 1]}).to_csv(vals, index=False)
    code, _, rep = run(tmp_path, [p, "--id", "uid", "--values", vals, "--values-id", "code", "--value", "density",
                                  "--contiguity", "queen", "--standardization", "row", "--islands", "stop"], "miss")
    assert code == 1 and "u2" in " ".join(rep["errors"])
    pd.DataFrame({"code": ["u3", "u1", "u0", "u2", "u2"], "density": [4, 2, 1, 3, 3]}).to_csv(vals, index=False)
    code, _, rep = run(tmp_path, [p, "--id", "uid", "--values", vals, "--values-id", "code", "--value", "density",
                                  "--contiguity", "queen", "--standardization", "row", "--islands", "stop"], "dup")
    assert code == 1 and "duplicate" in " ".join(rep["errors"])


def test_missing_values_and_duplicate_unit_ids_stop(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [1, None, 3, 4])
    code, _, rep = run(tmp_path, [p, *BASE], "nan")
    assert code == 1 and "missing" in " ".join(rep["errors"])
    p = polys(tmp_path / "q.gpkg", ROW4, [1, 2, 3, 4], ids=["a", "a", "b", "c"])
    code, _, rep = run(tmp_path, [p, *BASE], "dupid")
    assert code == 1 and "unique" in " ".join(rep["errors"])


def test_the_permutation_test_is_reported_apart(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [1, 2, 3, 4])
    code, r, rep = run(tmp_path, [p, *BASE, "--permutations", "999", "--seed", "1"])
    assert code == 0 and "p_permutation" in r and r["p_normality"] != r["p_permutation"]
    assert rep["tests"]["normality"]["kind"] == "analytical" and rep["tests"]["permutation"]["permutations"] == 999
    # 4! = 24 orderings: the permutation p-value cannot be smaller than 1 / 1000
    assert r["p_permutation"] >= 1 / 1000


def test_the_weights_and_islands_have_no_default(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [1, 2, 3, 4])
    with pytest.raises(SystemExit):
        mg.main([p, "--id", "uid", "--value", "v", "--contiguity", "queen", "--out", str(tmp_path / "x.csv")])


def test_a_constant_value_stops(tmp_path):
    p = polys(tmp_path / "p.gpkg", ROW4, [2, 2, 2, 2])
    code, _, rep = run(tmp_path, [p, *BASE])
    assert code == 1 and "constant" in " ".join(rep["errors"])
