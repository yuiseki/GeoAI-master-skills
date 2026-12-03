"""uvx --with numpy --with shapely --with geopandas --with pyogrio --with pandas --with esda --with libpysal --with pytest pytest -q -s test_moran_global_crosscheck.py"""

# moran_global.py against PySAL: esda.Moran with libpysal's Queen and Rook weights (row-standardised and binary), on
# irregular polygons with and without an island. With GEOAI_REALDATA=1: school density (MLIT P29, 2021) across the
# municipalities of Kanagawa (MLIT N03, 2024).

import io
import json
import os
import sys
import urllib.request
import warnings
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent))
import moran_global as mg  # noqa: E402


def esda_moran(gdf, rule, transform, values):
    import esda
    from libpysal import weights
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        w = (weights.Queen if rule == "queen" else weights.Rook).from_dataframe(gdf, use_index=False)
        # esda.Moran re-standardises the weights by its own argument (default "r"): it must be passed explicitly
        return esda.Moran(values, w, transformation=transform, permutations=0)


def jittered_grid(n=8, seed=0):
    rng = np.random.default_rng(seed)
    xs = np.cumsum(np.r_[0, rng.uniform(0.5, 1.5, n)])
    ys = np.cumsum(np.r_[0, rng.uniform(0.5, 1.5, n)])
    return [box(xs[i], ys[j], xs[i + 1], ys[j + 1]) for i in range(n) for j in range(n)]


@pytest.mark.parametrize("rule, std", [("queen", "row"), ("rook", "row"), ("queen", "binary")])
def test_against_esda(tmp_path, rule, std):
    rng = np.random.default_rng(1)
    geoms = jittered_grid()
    vals = rng.normal(size=len(geoms)).cumsum()                 # autocorrelated along the grid order
    gdf = gpd.GeoDataFrame({"uid": [f"u{i}" for i in range(len(geoms))], "v": vals}, geometry=geoms,
                           crs="EPSG:32654")
    gdf.to_file(tmp_path / "p.gpkg")
    out = tmp_path / "m.csv"
    assert mg.main([str(tmp_path / "p.gpkg"), "--id", "uid", "--value", "v", "--contiguity", rule,
                    "--standardization", std, "--islands", "stop", "--out", str(out)]) == 0
    r = pd.read_csv(out).iloc[0]
    m = esda_moran(gdf, rule, "r" if std == "row" else "b", vals)
    print(rule, std, "I", r["morans_i"], m.I, "z", r["z_normality"], m.z_norm, "p", r["p_normality"], m.p_norm)
    assert r["morans_i"] == pytest.approx(m.I, rel=1e-10)
    assert r["expected_i"] == pytest.approx(m.EI)
    assert r["variance_normality"] == pytest.approx(m.VI_norm, rel=1e-10)
    assert r["z_normality"] == pytest.approx(m.z_norm, rel=1e-10)
    assert r["p_normality"] == pytest.approx(m.p_norm, rel=1e-9)        # esda's default is two-sided


def test_an_island_kept_as_a_zero_row_against_esda(tmp_path):
    geoms = jittered_grid(5) + [box(100, 100, 101, 101)]
    vals = np.arange(len(geoms), dtype=float) % 7
    gdf = gpd.GeoDataFrame({"uid": [f"u{i}" for i in range(len(geoms))], "v": vals}, geometry=geoms,
                           crs="EPSG:32654")
    gdf.to_file(tmp_path / "p.gpkg")
    out = tmp_path / "m.csv"
    assert mg.main([str(tmp_path / "p.gpkg"), "--id", "uid", "--value", "v", "--contiguity", "queen",
                    "--standardization", "row", "--islands", "keep", "--out", str(out)]) == 0
    r = pd.read_csv(out).iloc[0]
    m = esda_moran(gdf, "queen", "r", vals)
    assert r["morans_i"] == pytest.approx(m.I, rel=1e-10) and r["z_normality"] == pytest.approx(m.z_norm, rel=1e-10)


REAL = os.environ.get("GEOAI_REALDATA") == "1"
N03 = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_14_GML.zip"
P29 = "https://nlftp.mlit.go.jp/ksj/gml/data/P29/P29-21/P29-21_14_GML.zip"


@pytest.mark.skipif(not REAL, reason="reads MLIT N03 and P29 for Kanagawa; set GEOAI_REALDATA=1")
def test_real_school_density_across_kanagawa(tmp_path):
    for u, d in ((N03, "n03"), (P29, "p29")):
        with urllib.request.urlopen(u, timeout=120) as r:
            zipfile.ZipFile(io.BytesIO(r.read())).extractall(tmp_path / d)
    n03 = gpd.read_file(next((tmp_path / "n03").rglob("*.geojson")))
    muni = n03.dissolve("N03_007", as_index=False)[["N03_007", "geometry"]].to_crs("EPSG:6677")
    schools = gpd.read_file(next((tmp_path / "p29").rglob("*.geojson"))).to_crs("EPSG:6677")
    j = gpd.sjoin(schools, muni, predicate="within")
    counts = j.groupby("N03_007").size()
    muni["density_per_km2"] = [counts.get(k, 0) / (a / 1e6) for k, a in zip(muni["N03_007"], muni.area)]
    muni.to_file(tmp_path / "muni.gpkg")
    res = {}
    for rule in ("queen", "rook"):
        out = tmp_path / f"{rule}.csv"
        code = mg.main([str(tmp_path / "muni.gpkg"), "--id", "N03_007", "--value", "density_per_km2", "--contiguity",
                        rule, "--standardization", "row", "--islands", "stop", "--permutations", "999", "--out",
                        str(out)])
        rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
        assert code == 0, rep["errors"]
        r = pd.read_csv(out).iloc[0]
        m = esda_moran(muni, rule, "r", muni["density_per_km2"].to_numpy())
        res[rule] = {"n": int(r["n"]), "I": round(r["morans_i"], 4), "z": round(r["z_normality"], 3),
                     "p_normality": float(r["p_normality"]), "p_permutation": float(r["p_permutation"]),
                     "esda_I": round(m.I, 4), "esda_z": round(m.z_norm, 3), "islands": rep["weights"]["islands"],
                     "neighbours": rep["weights"]["neighbours"]}
        assert r["morans_i"] == pytest.approx(m.I, rel=1e-9) and r["z_normality"] == pytest.approx(m.z_norm)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    assert res["queen"]["n"] == 58 and res["queen"]["I"] > 0
