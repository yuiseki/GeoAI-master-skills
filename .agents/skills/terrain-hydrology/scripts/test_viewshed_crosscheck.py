"""uvx --python 3.12 --with numpy --with rasterio --with pyproj --with shapely --with geopandas --with pyogrio --with pandas --with scipy --with whitebox_workflows --with pytest pytest -q -s test_viewshed_crosscheck.py"""

# The two engines of viewshed.py against each other: GDAL's gdal_viewshed (the established implementation, a
# horizon propagated cell by cell) and the line of sight written here. With GEOAI_REALDATA=1: AW3D30 (a DSM) around
# Kamiyama, the highest summit of Hakone, where Whitebox Workflows' viewshed is a third implementation and a dense
# profile (scipy) decides between the engines on cells where they disagree.

import json
import math
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import viewshed as vs  # noqa: E402
from test_terrain import UTM, dem  # noqa: E402
from test_viewshed import BASE, centre  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("gdal_viewshed") is None, reason="gdal_viewshed is not installed")


def both(tmp, path, obs, extra, crs=UTM):
    res = {}
    for eng in ("los", "gdal"):
        out = tmp / f"{eng}_{len(list(tmp.glob(eng + '_*')))}"
        assert vs.main([str(path), "--observer", str(obs[0]), str(obs[1]), "--observer-crs", crs, "--engine", eng,
                        "--out-dir", str(out), *map(str, extra)]) == 0
        with rasterio.open(out / "viewshed.tif") as d:
            res[eng] = (d.read(1), json.loads((out / "viewshed.json").read_text(encoding="utf-8")))
    return res


def test_known_answers_with_both_engines(tmp_path):
    z = np.full((21, 41), 0.0)
    z[:, 30] = 10.0
    r = both(tmp_path, dem(tmp_path / "wall.tif", z), centre(10, 20), BASE + ["--max-distance-m", "1000"])
    for eng, (v, _) in r.items():
        assert (v[10, 31:] == 0).all() and (v[10, :30] == 1).all(), eng
    z = np.full((3, 121), 0.0)
    r = both(tmp_path, dem(tmp_path / "far.tif", z, res=100.0), centre(1, 0, 100.0),
             ["--observer-height-m", "1.75", "--target-height-m", "0", "--curvature", "earth", "--refraction", "0",
              "--snap", "none", "--max-distance-m", "12000"])
    horizon = math.sqrt(2 * 6371000 * 1.75)
    for eng, (v, _) in r.items():
        far = max(c for c in range(121) if v[1, c] == 1) * 100
        print(eng, "farthest visible", far, "horizon", round(horizon))
        assert abs(far - horizon) <= 200, eng


def test_the_engines_agree_on_random_terrain(tmp_path):
    rng = np.random.default_rng(4)
    rr, cc = np.mgrid[:161, :161]
    z = np.full((161, 161), 200.0)
    for r0, c0, hgt, wid in zip(rng.uniform(0, 160, 12), rng.uniform(0, 160, 12), rng.uniform(10, 60, 12),
                                rng.uniform(5, 25, 12)):
        z += hgt * np.exp(-((rr - r0) ** 2 + (cc - c0) ** 2) / (2 * wid ** 2))      # twelve hills
    p = dem(tmp_path / "rough.tif", z)
    r = both(tmp_path, p, centre(80, 80), BASE + ["--max-distance-m", "750"])
    lv, gv = r["los"][0], r["gdal"][0]
    inside = lv != vs.OUTSIDE
    agree = float((lv[inside] == gv[inside]).mean())
    jacc = float(((lv == 1) & (gv == 1)).sum() / ((lv == 1) | (gv == 1)).sum())
    la, ga = r["los"][1]["visible_km2"], r["gdal"][1]["visible_km2"]
    print(json.dumps({"cells": int(inside.sum()), "agreement": round(agree, 4), "jaccard_visible": round(jacc, 4),
                      "visible_share": round(float((lv[inside] == 1).mean()), 3), "los_km2": la, "gdal_km2": ga,
                      "gdal_version": r["gdal"][1]["engine"]["version"]}))
    assert (gv == vs.OUTSIDE).sum() == (lv == vs.OUTSIDE).sum()
    assert agree > 0.9 and jacc > 0.85 and abs(la - ga) / la < 0.1


REAL = os.environ.get("GEOAI_REALDATA") == "1"
KAMIYAMA = (139.0236, 35.2331)          # the summit of Kamiyama (1,438 m), JGD2011 longitude and latitude


@pytest.mark.skipif(not REAL, reason="reads AW3D30 from JAXA Earth; set GEOAI_REALDATA=1")
def test_real_kamiyama_viewshed(tmp_path):
    import terrain as tr
    from test_terrain_crosscheck import aw3d30_window
    raw = aw3d30_window((138.90, 35.12, 139.15, 35.35), tmp_path / "ll.tif")
    utm = tmp_path / "utm.tif"
    assert tr.main(["prepare", raw, "--dst-crs", UTM, "--resolution", "30", "--resampling", "bilinear", "--out",
                    str(utm)]) == 0
    common = ["--observer-height-m", "1.75", "--target-height-m", "0", "--snap", "highest", "--snap-radius-m", "60",
              "--max-distance-m", "10000", "--surface", "dsm"]
    flat = both(tmp_path, utm, KAMIYAMA, common + ["--curvature", "none"], crs="EPSG:6668")
    earth = both(tmp_path, utm, KAMIYAMA, common + ["--curvature", "earth", "--refraction", "0.13"], crs="EPSG:6668")
    lv, gv = flat["los"][0], flat["gdal"][0]
    inside = lv != vs.OUTSIDE
    summary = {"observer": flat["los"][1]["observer"], "coverage": flat["los"][1]["coverage"],
               "km2": {f"{c}_{e}": r[e][1]["visible_km2"] for c, r in (("flat", flat), ("earth", earth))
                       for e in ("los", "gdal")},
               "agreement_flat": round(float((lv[inside] == gv[inside]).mean()), 4),
               "unknown_los": flat["los"][1]["cells"]["unknown"], "findings": flat["los"][1]["findings"]}
    # a third implementation: Whitebox Workflows' viewshed on the same DEM (NaN filled) and observer
    import geopandas as gpd
    import whitebox_workflows as wb
    from shapely.geometry import Point
    with rasterio.open(utm) as d:
        a, prof = d.read(1), d.profile
    prof.update(nodata=-1000)
    with rasterio.open(tmp_path / "fill.tif", "w", **prof) as d:
        d.write(np.where(np.isnan(a), -1000, a).astype("float32"), 1)
    o = summary["observer"]
    gpd.GeoDataFrame(geometry=[Point(o["x"], o["y"])], crs=UTM).to_file(tmp_path / "obs.shp")
    e = wb.WbEnvironment()
    e.write_raster(e.viewshed(e.read_raster(str(tmp_path / "fill.tif")), e.read_vector(str(tmp_path / "obs.shp")),
                              height=1.75), str(tmp_path / "wb.tif"))
    with rasterio.open(tmp_path / "wb.tif") as d:
        wbv = d.read(1) > 0
    known = inside & (lv != vs.UNKNOWN)
    summary["whitebox_km2_in_radius"] = float((wbv & inside).sum() * 900 / 1e6)
    summary["agreement_los_whitebox"] = round(float((wbv[known] == (lv[known] == 1)).mean()), 4)
    # a dense profile (4,000 bilinear samples, scipy) on cells where los and gdal disagree
    from scipy.ndimage import map_coordinates
    z, valid, _, _, _ = tr.read_dem(utm)
    zz, r0, c0, eye = np.where(valid, z, np.nan), o["row"], o["col"], o["eye_m"]

    def dense(r, c):
        t = np.linspace(0, 1, 4000)[1:-1]
        zs = map_coordinates(zz, [r0 + t * (r - r0), c0 + t * (c - c0)], order=1)
        dd = np.hypot(r - r0, c - c0) * 30
        return (z[r, c] - eye) / dd >= np.nanmax((zs - eye) / (t * dd))
    rng = np.random.default_rng(0)
    for name, sel in (("los_visible_gdal_hidden", (lv == 1) & (gv == 0)), ("gdal_visible_los_hidden",
                                                                          (lv == 0) & (gv == 1))):
        cells = np.argwhere(sel)
        pick = cells[rng.choice(len(cells), min(100, len(cells)), replace=False)] if len(cells) else cells
        summary[f"dense_says_visible_{name}"] = [int(sum(dense(r, c) for r, c in pick)), len(pick), len(cells)]
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    k = summary["km2"]
    assert summary["observer"]["moved_m"] <= 60 and k["earth_los"] <= k["flat_los"]
    assert summary["agreement_los_whitebox"] > 0.99
    assert abs(summary["whitebox_km2_in_radius"] - k["flat_los"]) / k["flat_los"] < 0.02
    # gdal_viewshed 3.9.2 saw about a third of it here (measured 2026-12-03, cause not found). If this changes with
    # another GDAL, measure again and update the reference.
    assert k["flat_gdal"] < 0.5 * k["flat_los"]
