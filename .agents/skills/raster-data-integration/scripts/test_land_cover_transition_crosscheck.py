"""uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pyarrow --with 'duckdb>=1.5.5' --with pytest pytest -q -s test_land_cover_transition_crosscheck.py"""

# land_cover_transition.py against independent counts: numpy's unique pairs for the matrix, and aggregate_raster.py
# (this skill's zonal aggregation, categorical) for each date's class areas in a zone. With GEOAI_REALDATA=1: ESA
# WorldCover 2020 (v100) and 2021 (v200) over central Tokyo from Planetary Computer, two versions of one legend.

import json
import os
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent))
import aggregate_raster as ar  # noqa: E402
import land_cover_transition as lct  # noqa: E402
from test_land_cover_transition import UTM, X0, Y0, scheme, tif  # noqa: E402

CODES = [11, 21, 22, 41, 42, 81]


def random_pair(tmp_path, seed=0, n=60):
    rng = np.random.default_rng(seed)
    b = rng.choice(CODES, (n, n))
    f = np.where(rng.random((n, n)) < 0.7, b, rng.choice(CODES, (n, n)))
    b[rng.random((n, n)) < 0.03] = 0
    f[rng.random((n, n)) < 0.03] = 0
    return tif(tmp_path / "b.tif", b), tif(tmp_path / "a.tif", f), b, f


def test_the_matrix_against_numpy_pairs(tmp_path):
    bp, ap, b, f = random_pair(tmp_path)
    s = scheme(tmp_path / "s.json")
    assert lct.main([bp, ap, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--out-dir",
                     str(tmp_path / "o")]) == 0
    m = pd.read_csv(tmp_path / "o" / "matrix_pixels.csv", index_col=0)
    ok = (b != 0) & (f != 0)
    pairs, counts = np.unique(np.stack([b[ok], f[ok]]), axis=1, return_counts=True)
    for (x, y), c in zip(pairs.T, counts):
        assert m.loc[x, str(y)] == c
    assert int(m.values.sum()) == int(ok.sum())


def test_class_areas_in_a_zone_against_aggregate_raster(tmp_path):
    bp, ap, b, f = random_pair(tmp_path, seed=1)
    s = scheme(tmp_path / "s.json")
    zone = box(X0 + 140, Y0 - 1480, X0 + 1370, Y0 - 220)      # edges cut cells whose centres lie outside
    gpd.GeoDataFrame({"zid": ["z"]}, geometry=[zone], crs=UTM).to_file(tmp_path / "z.gpkg")
    # the after date alone, as a "transition" from itself, gives its class areas over pixels valid on that date
    assert lct.main([ap, ap, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--zones",
                     str(tmp_path / "z.gpkg"), "--zone-id", "zid", "--out-dir", str(tmp_path / "o")]) == 0
    ours = pd.read_csv(tmp_path / "o" / "transitions.csv")
    ours = ours[ours["from"] == ours["to"]].set_index("from")["area"]
    gpd.GeoDataFrame({"zid": ["z"]}, geometry=[zone], crs=UTM).to_parquet(tmp_path / "z.parquet")
    import subprocess
    subprocess.run([sys.executable, ar.__file__, ap, str(tmp_path / "z.parquet"), "zid", "--kind", "categorical",
                    "--units-crs", UTM, "--method", "centre", "--out", str(tmp_path / "agg.parquet")], check=True,
                   capture_output=True)
    agg = pd.read_parquet(tmp_path / "agg.parquet")
    for code in CODES:
        share = float(agg[f"class_{code}"].iloc[0])
        valid_m2 = float(agg["area_valid_km2"].iloc[0]) * 1e6
        assert ours.get(code, 0.0) == pytest.approx(share * valid_m2, rel=1e-6)


REAL = os.environ.get("GEOAI_REALDATA") == "1"
WINDOW = (139.70, 35.62, 139.80, 35.70)          # central Tokyo
LEGEND = {"10": "tree cover", "20": "shrubland", "30": "grassland", "40": "cropland", "50": "built-up",
          "60": "bare / sparse vegetation", "70": "snow and ice", "80": "permanent water bodies",
          "90": "herbaceous wetland", "95": "mangroves", "100": "moss and lichen"}


def worldcover(year, version, path):
    from rasterio.windows import from_bounds
    url = (f"https://ai4edataeuwest.blob.core.windows.net/esa-worldcover/{version}/{year}/map/"
           f"ESA_WorldCover_10m_{year}_{version}_N33E138_Map.tif")
    with urllib.request.urlopen("https://planetarycomputer.microsoft.com/api/sas/v1/token/esa-worldcover",
                                timeout=60) as r:
        token = json.load(r)["token"]
    with rasterio.open(f"{url}?{token}") as src:
        w = from_bounds(*WINDOW, transform=src.transform).round_offsets().round_lengths()
        a = src.read(1, window=w)
        prof = {"driver": "GTiff", "width": a.shape[1], "height": a.shape[0], "count": 1, "dtype": a.dtype,
                "crs": src.crs, "transform": src.window_transform(w), "nodata": src.nodata}
    with rasterio.open(path, "w", **prof) as d:
        d.write(a, 1)
    return str(path)


@pytest.mark.skipif(not REAL, reason="reads ESA WorldCover from Planetary Computer; set GEOAI_REALDATA=1")
def test_real_worldcover_2020_and_2021_over_tokyo(tmp_path):
    b = worldcover(2020, "v100", tmp_path / "wc2020.tif")
    a = worldcover(2021, "v200", tmp_path / "wc2021.tif")
    s1 = tmp_path / "v100.json"
    s1.write_text(json.dumps({"name": "ESA WorldCover", "version": "v100", "classes": LEGEND}), encoding="utf-8")
    s2 = tmp_path / "v200.json"
    s2.write_text(json.dumps({"name": "ESA WorldCover", "version": "v200", "classes": LEGEND}), encoding="utf-8")
    base = [b, a, "--before-scheme", str(s1), "--after-scheme", str(s2), "--area-unit", "km2"]
    assert lct.main(base + ["--out-dir", str(tmp_path / "refused")]) == 1
    assert lct.main(base + ["--same-classes-rationale", "ESA's product user manual for v200 keeps the v100 legend "
                            "(11 classes); the algorithm changed, so differences mix land change and method change",
                            "--group", "built=50", "--group", "vegetation=10,20,30,40,90",
                            "--from-group", "vegetation", "--to-group", "built",
                            "--out-dir", str(tmp_path / "ok")]) == 0
    rep = json.loads((tmp_path / "ok" / "transition.json").read_text(encoding="utf-8"))
    m = pd.read_csv(tmp_path / "ok" / "matrix_pixels.csv", index_col=0)
    same = sum(m.loc[c, str(c)] for c in m.index if str(c) in m.columns)
    summary = {"pixels": rep["pixels"], "area": rep["area"], "unchanged_share": round(same / m.values.sum(), 4),
               "vegetation_to_built": rep["selected"], "margins": rep["margins"]}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    assert rep["pixels"]["total"] == rep["pixels"]["valid_both"] + rep["pixels"]["nodata_before_only"] + \
        rep["pixels"]["nodata_after_only"] + rep["pixels"]["nodata_both"]
    assert rep["area"]["method"] == "ellipsoidal (per row)" and 0.5 < summary["unchanged_share"] < 1
