"""uvx --with numpy --with scipy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_change_pipeline.py"""

# The optical change analysis from end to end on a small synthetic pair with answers computed by hand: DN and SCL,
# quality_mask.py, to_reflectance.py, measure_registration.py (NIR and red), compare_scenes.py (per-band measured
# alignment), spectral_indices.py (NDVI), index_change.py (dNDVI), classify_raster.py (a pre-set table) and
# zonal_summary.py (two overlapping zones), with the pixel and area accounting; and the conditions that must stop it.
#
# The scene: a blurred texture f (erf-integrated Gaussian blobs, 200 x 200 pixels of 10 m) as NIR reflectance,
# quantized to 0.002, and red = k x NIR. Wherever red = k NIR, NDVI = (1 - k) / (1 + k) whatever the texture.
# Before: k = 0.5 everywhere (NDVI 1/3). After: k = 0.5 except three 20 x 20 blocks:
#   increase  rows 20-39, cols 20-39   k 0.2   NDVI 2/3   dNDVI (after - before) +1/3
#   gap       rows 20-39, cols 100-119 k 0.25  NDVI 0.6   dNDVI +0.2667 (between the table's classes: unclassified)
#   decrease  rows 100-119, cols 20-39 k 1     NDVI 0     dNDVI -1/3
# and a cloud (SCL 9) over rows 150-169, cols 100-119 after only. The AOI is columns 0-191 (columns 192-199 are
# outside). Table: decrease [-inf, -0.1), no_change [-0.1, 0.1), increase [0.3, inf); change flags true, false, true.
# Counts: total 40000 = outside 1600 + inside 38400; inside = not comparable 400 (the cloud) + change computed 38000;
# increase 400, decrease 400, unclassified 400, no_change 36800.

import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent))
import classify_raster as cr  # noqa: E402
import index_change as ic  # noqa: E402
import measure_registration as mr  # noqa: E402
import test_compare_scenes as tc  # noqa: E402
import test_measure_registration as tmr  # noqa: E402
import test_quality_mask as tq  # noqa: E402
import test_spectral_indices as tsi  # noqa: E402
import zonal_summary as zs  # noqa: E402

TEX = tmr.Texture(7)
BLOCKS = {"increase": ((20, 40), (20, 40), 0.2), "gap": ((20, 40), (100, 120), 0.25),
          "decrease": ((100, 120), (20, 40), 1.0)}
CLOUD = ((150, 170), (100, 120))
AOI_COLS = 192
X0, Y0, RES = tq.X0, tq.Y0, 10.0
TABLE = {"name": "test: dNDVI three classes", "source": "test: chosen before the run for the known answers",
         "applies_to": {"index": "NDVI", "difference": "after_minus_before", "scale": 1},
         "limits": "test thresholds; not a land cover change classification",
         "classes": [{"name": "decrease", "min": None, "max": -0.1, "change": True},
                     {"name": "no_change", "min": -0.1, "max": 0.1, "change": False},
                     {"name": "increase", "min": 0.3, "max": None, "change": True}]}


def nir(dx=0.0):
    return np.round(TEX.render(dx, 0) / 0.002) * 0.002


def dn(refl):
    return np.round(refl * 10000).astype(int) + 1000


def scene(tmp, name, key, k_blocks=None, cloud=False, dx=0.0):
    n = nir(dx)
    k = np.full(n.shape, 0.5)
    for (r, c, kk) in (k_blocks or []):
        k[r[0]:r[1], c[0]:c[1]] = kk
    scl = np.full(n.shape, 4)
    if cloud:
        scl[CLOUD[0][0]:CLOUD[0][1], CLOUD[1][0]:CLOUD[1][1]] = 9
    return tc.s2_scene(tmp, name, scl, red=dn(k * n), nir=dn(n), key=key)


def write_aoi(tmp):
    x1 = X0 + AOI_COLS * RES
    g = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {
        "type": "Polygon", "coordinates": [[[X0, Y0], [x1, Y0], [x1, Y0 - 2000], [X0, Y0 - 2000], [X0, Y0]]]}}]}
    p = tmp / "aoi.geojson"
    p.write_text(json.dumps(g), encoding="utf-8")
    return {"path": str(p), "crs": tq.CRS, "rationale": "test: the analysis area, columns 0 to 191"}


def register(tmp, a, b, aoi, band, out):
    s = tmr.reg_spec(a, b, band=band, aoi=aoi)
    if band == "red":                                   # red is half the NIR: half its spread
        s["acceptance"]["min_texture_std"] = {"value": 0.004, "rationale": "test: half of the NIR rule"}
    code, rep, d = tmr.measure(tmp, s, out=out)
    return {"path": str(d / "registration_report.json"), "sha256": mr.tr._sha256(d / "registration_report.json")}, rep


def ndvi(tmp, sc, aoi, out):
    s = {"schema_version": 1, "index": "NDVI", "rationale": "test",
         "denominator_tolerance": {"value": 0.01, "rationale": "test: 100 quantization steps of the sum"},
         "bands": {"red": sc["bands"]["red"], "nir": sc["bands"]["nir"]}, "aoi": aoi}
    code, p, _, _ = tsi.run(tmp, s, out=out)
    assert code == 0, p["errors"]
    return str(tmp / out / "spectral_index.json")


def build(tmp, dx=0.0, table=TABLE):
    """Every step; returns the records and paths. dx shifts the after date's features (same grid)."""
    aoi = write_aoi(tmp)
    a = scene(tmp, "a", "jan31")
    b = scene(tmp, "b", "feb10", k_blocks=BLOCKS.values(), cloud=True, dx=dx)
    regs, reps = [], {}
    for band in ("nir", "red"):
        r, reps[band] = register(tmp, a, b, aoi, band, f"reg_{band}")
        regs.append(r)
    spec = tc.cmp_spec(a, b, alignment=False, aoi=aoi)
    spec["alignment"] = {"registration_reports": regs, "tolerance_pixels": 0.3, "rationale": "test: a third of a "
                         "pixel, the RS-10 rule"}
    _, cmp, od = tc.compare(tmp, spec, out="cmp")
    res = {"aoi": aoi, "registration": reps, "comparison": cmp, "comparison_path": str(od / "comparability.json")}
    bi, ai = ndvi(tmp, a, aoi, "ndvi_a"), ndvi(tmp, b, aoi, "ndvi_b")
    code = ic.main(["--before-index", bi, "--after-index", ai, "--comparison", res["comparison_path"],
                    "--difference", "after_minus_before", "--scale", "1", "--out-dir", str(tmp / "dndvi")])
    res.update(change_code=code, change=json.loads((tmp / "dndvi" / "index_change.json").read_text(encoding="utf-8")))
    if code != 0:
        return res
    (tmp / "table.json").write_text(json.dumps(table), encoding="utf-8")
    code = cr.main([str(tmp / "dndvi" / "index_change.tif"), "--thresholds", str(tmp / "table.json"), "--value-scale",
                    "1", "--provenance", str(tmp / "dndvi" / "index_change.json"), "--out-dir", str(tmp / "classes")])
    res.update(classify_code=code, classes=json.loads((tmp / "classes" / "classes.json").read_text(encoding="utf-8")))
    z = gpd.GeoDataFrame({"zid": ["west", "middle"]}, crs=tq.CRS, geometry=[
        box(X0, Y0 - 2000, X0 + 600, Y0), box(X0 + 400, Y0 - 2000, X0 + 1400, Y0)])
    z.to_file(tmp / "zones.gpkg")
    code = zs.main(["classes", str(tmp / "classes" / "classes.tif"), str(tmp / "zones.gpkg"), "--zone-id", "zid",
                    "--legend", str(tmp / "classes" / "legend.csv"), "--provenance",
                    str(tmp / "classes" / "classes.json"), "--area-unit", "m2", "--min-valid-pixels", "100", "--out",
                    str(tmp / "zones.csv")])
    res.update(zonal_code=code, zones=pd.read_csv(tmp / "zones.csv") if code == 0 else None,
               zonal=json.loads((tmp / "zones.csv.report.json").read_text(encoding="utf-8")))
    return res


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    return build(tmp_path_factory.mktemp("chain"))


def test_registration_and_comparison_pass_with_every_band_measured(chain):
    assert {b: r["verdict"] for b, r in chain["registration"].items()} == {"nir": "pass", "red": "pass"}
    al = chain["comparison"]["checks"]["alignment"]
    assert chain["comparison"]["overall"]["verdict"] == "pass" and al["values"]["coverage"] == "measured_all_bands"


def test_the_change_and_its_accounting(chain, tmp_path):
    p = chain["change"]["pixels"]
    assert chain["change_code"] == 0
    assert (p["total"], p["outside_aoi"], p["inside_aoi"]) == (40000, 1600, 38400)
    assert (p["not_common_valid"], p["common_valid"], p["change_valid"]) == (400, 38000, 38000)
    with rasterio.open(Path(chain["change"]["outputs"]["index_change"]["path"])) as d:
        v = d.read(1).astype(np.float64)
    assert np.isnan(v[:, AOI_COLS:]).all() and np.isnan(v[150:170, 100:120]).all()
    assert np.allclose(v[20:40, 20:40], 2 / 3 - 1 / 3, atol=1e-6)
    assert np.allclose(v[20:40, 100:120], 0.6 - 1 / 3, atol=1e-6)
    assert np.allclose(v[100:120, 20:40], -1 / 3, atol=1e-6)
    assert np.nanmax(np.abs(v[60:90, 50:90])) < 1e-6                       # unchanged ground: 0
    assert chain["change"]["alignment_evidence"]["coverage"] == "measured_all_bands"


def test_the_classes_and_the_area_accounting(chain):
    c = chain["classes"]
    assert chain["classify_code"] == 0
    assert {k: c["counts"][k] for k in ("decrease", "no_change", "increase", "unclassified", "nodata")} == \
        {"decrease": 400, "no_change": 36800, "increase": 400, "unclassified": 400, "nodata": 2000}
    m2 = {k: v["m2"] for k, v in c["area_accounting"]["areas"].items()}
    assert m2["aoi"] == 3_840_000 and m2["outside_aoi"] == 160_000 and m2["comparable"] == 3_800_000
    assert m2["classified_change"] == 80_000 and m2["classified_no_change"] == 3_680_000
    assert m2["unclassified"] == 40_000 and m2["unobservable"] == 40_000          # the cloud, not no change


def test_overlapping_zones(chain):
    t = chain["zones"]
    assert chain["zonal_code"] == 0
    w = t[t["zid"] == "west"].set_index("class")["pixels"]
    m = t[t["zid"] == "middle"].set_index("class")["pixels"]
    assert (w["increase"], w["decrease"], w["no_change"], w.sum()) == (400, 400, 11200, 12000)
    assert (m["unclassified"], m["nodata"], m.sum()) == (400, 400, 20000)
    o = chain["zonal"]["zones"]["overlap"]
    assert o["pixels_in_more_than_one_zone"] == 4000 and o["overlapping_pairs"] == [["west", "middle"]]


def test_shifted_features_on_one_grid_stop_the_change(tmp_path):
    r = build(tmp_path, dx=1.0)
    assert r["registration"]["nir"]["verdict"] == "fail"
    assert r["comparison"]["checks"]["alignment"]["verdict"] == "fail"
    assert r["change_code"] == 4 and r["change"]["status"] == "abstain"
    assert not (tmp_path / "dndvi" / "index_change.tif").exists()
