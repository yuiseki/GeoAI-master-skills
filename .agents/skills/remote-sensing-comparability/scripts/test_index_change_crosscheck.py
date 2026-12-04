"""uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q -s test_index_change_crosscheck.py"""

# index_change.py, classify_raster.py and zonal_summary.py against independent arithmetic: numpy differences of the
# index files, numpy.digitize for the classes, and a cell-centre count with shapely for the zones. With
# GEOAI_REALDATA=1: the Tokyo acquisitions of 2025-01-31 and 02-10 (their comparison abstains for lack of alignment
# evidence, so no change is computed) and NDVI by ward of 2025-01-31 (MLIT N03, 2024).

import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).parent))
import classify_raster as cr  # noqa: E402
import index_change as ic  # noqa: E402
import zonal_summary as zs  # noqa: E402
from test_index_change import FEB, JAN, comparison, date, index  # noqa: E402

KB = Path(__file__).parent.parent / "assets" / "thresholds-dnbr-key-benson.json"


def test_change_classes_and_zones_against_independent_arithmetic(tmp_path):
    rng = np.random.default_rng(0)
    nir_b, sw_b = rng.uniform(0.2, 0.5, (6, 6)), rng.uniform(0.05, 0.2, (6, 6))
    nir_a, sw_a = rng.uniform(0.1, 0.4, (6, 6)), rng.uniform(0.1, 0.35, (6, 6))
    before = date(tmp_path, "b", JAN, {"B8A": nir_b, "B12": sw_b})
    after = date(tmp_path, "a", FEB, {"B8A": nir_a, "B12": sw_a})
    cmp, rep = comparison(tmp_path, before, after, {"nir": "B8A", "swir2": "B12"})
    assert rep["overall"]["verdict"] == "pass"
    bi, ib = index(tmp_path, before, "NBR", "ib", configuration="sentinel2_narrow_nir_b8a")
    ai, ia = index(tmp_path, after, "NBR", "ia", configuration="sentinel2_narrow_nir_b8a")
    assert ic.main(["--before-index", bi, "--after-index", ai, "--comparison", cmp, "--difference",
                    "before_minus_after", "--scale", "1000", "--out-dir", str(tmp_path / "d")]) == 0
    with rasterio.open(tmp_path / "d" / "index_change.tif") as d:
        dnbr, tr = d.read(1), d.transform
    want = ((ib.astype(np.float64) - ia.astype(np.float64)) * 1000).astype(np.float32)
    assert np.allclose(dnbr, want, atol=1e-3, equal_nan=True)
    assert cr.main([str(tmp_path / "d" / "index_change.tif"), "--thresholds", str(KB), "--value-scale", "1000",
                    "--provenance", str(tmp_path / "d" / "index_change.json"), "--out-dir", str(tmp_path / "c")]) == 0
    with rasterio.open(tmp_path / "c" / "classes.tif") as d:
        cl = d.read(1)
    t = json.loads(KB.read_text(encoding="utf-8"))
    edges = [c["min"] for c in t["classes"]] + [t["classes"][-1]["max"]]
    dig = np.digitize(dnbr, edges, right=False)                     # bins [e_i, e_i+1)
    expect = np.where((dig >= 1) & (dig <= len(t["classes"])), dig, 0)
    expect = np.where(np.isfinite(dnbr), expect, 255)
    assert np.array_equal(cl, expect)
    zone = box(tr.c + 13, tr.f - 101, tr.c + 97, tr.f - 7)
    gpd.GeoDataFrame({"zid": ["z"]}, geometry=[zone], crs="EPSG:32654").to_file(tmp_path / "z.gpkg")
    assert zs.main(["classes", str(tmp_path / "c" / "classes.tif"), str(tmp_path / "z.gpkg"), "--zone-id", "zid",
                    "--legend", str(tmp_path / "c" / "legend.csv"), "--provenance", str(tmp_path / "c" / "classes.json"),
                    "--area-unit", "m2", "--min-valid-pixels", "1", "--out", str(tmp_path / "a.csv")]) == 0
    ours = pd.read_csv(tmp_path / "a.csv").set_index("class_code")["pixels"]
    cells = [cl[r, c] for r in range(cl.shape[0]) for c in range(cl.shape[1])
             if zone.contains(Point(*(tr @ (c + 0.5, r + 0.5))))]
    for code, n in pd.Series(cells).value_counts().items():
        assert ours[code] == n
    assert ours.sum() == len(cells)


REAL = os.environ.get("GEOAI_REALDATA") == "1"
N03_TOKYO = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_13_GML.zip"


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer and MLIT N03; set GEOAI_REALDATA=1")
def test_real_tokyo_change_abstains_and_ndvi_by_ward(tmp_path):
    import test_compare_scenes as tcs
    import test_quality_mask as tq
    a = tcs._s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", tcs.PC_META,
                           "jan31")
    b = tcs._s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925",
                           ("B04", "B08"), "SCL", tcs.PC_META, "feb10")
    spec = tcs.cmp_spec(a, b, alignment=False, tolerances=tcs.REAL_TOL)
    _, rep, od = tcs.compare(tmp_path, spec, out="cmp")
    import test_spectral_indices as tsi
    ndvi = {}
    for name, sc in (("jan31", a), ("feb10", b)):
        s = {"schema_version": 1, "index": "NDVI", "rationale": "real data check",
             "denominator_tolerance": {"value": 0.01, "rationale": "about 100 quantization steps of the sum"},
             "bands": {"red": sc["bands"]["red"], "nir": sc["bands"]["nir"]},
             "aoi": {"whole_grid": True, "rationale": "the window"}}
        code, p, _, _ = tsi.run(tmp_path, s, out=f"ndvi_{name}")
        assert code == 0, p["errors"]
        ndvi[name] = str(tmp_path / f"ndvi_{name}" / "spectral_index.json")
    code = ic.main(["--before-index", ndvi["jan31"], "--after-index", ndvi["feb10"], "--comparison",
                    str(od / "comparability.json"), "--difference", "after_minus_before", "--scale", "1", "--out-dir",
                    str(tmp_path / "chg")])
    chg = json.loads((tmp_path / "chg" / "index_change.json").read_text(encoding="utf-8"))
    assert code == 4 and chg["status"] == "abstain" and chg["comparison"]["abstained"] == ["alignment"]
    with urllib.request.urlopen(N03_TOKYO, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(tmp_path / "n03")
    n03 = gpd.read_file(next((tmp_path / "n03").rglob("*.geojson")))
    wards = n03[n03["N03_005"].notna() | n03["N03_004"].str.endswith("区")].dissolve("N03_007", as_index=False)
    window = box(388000, 3933000, 390000, 3935000)
    wards = wards.to_crs("EPSG:32654")
    wards = wards[wards.intersects(window)][["N03_007", "geometry"]]
    wards.to_file(tmp_path / "wards.gpkg")
    out = tmp_path / "ward_ndvi.csv"
    assert zs.main(["stats", str(tmp_path / "ndvi_jan31" / "spectral_index.tif"), str(tmp_path / "wards.gpkg"),
                    "--zone-id", "N03_007", "--provenance", str(tmp_path / "ndvi_jan31" / "spectral_index.json"),
                    "--min-valid-pixels", "10", "--out", str(out)]) == 0
    t = pd.read_csv(out, dtype={"N03_007": str})
    print(json.dumps({"comparison": rep["overall"], "change": {"status": chg["status"],
                                                               "abstained": chg["comparison"]["abstained"]},
                      "ward_ndvi": t.round(4).to_dict("records")}, ensure_ascii=False, indent=1))
    assert t["valid_pixels"].sum() > 0 and (t["status"].isin(["ok", "too_few_valid_pixels", "no_pixel_centre"])).all()
