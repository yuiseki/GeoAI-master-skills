"""uvx --with numpy --with scipy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q -s test_change_pipeline_crosscheck.py"""

# The chain of test_change_pipeline.py against what it is not: the NDVI change computed with numpy from the
# reflectance files themselves, the AOI membership by shapely point-in-polygon of the pixel centres, the AOI's area
# from the polygon (shapely), and the classes by numpy comparisons of the change. With GEOAI_REALDATA=1: the Tokyo
# acquisitions of 2025-01-31 and 02-10 from reflectance to areas, with every rule fixed below before the first run
# (2026-12-04), and the sensitivity of the class areas to thresholds chosen before the run.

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
from shapely.geometry import Point, box, shape

sys.path.insert(0, str(Path(__file__).parent))
import classify_raster as cr  # noqa: E402
import index_change as ic  # noqa: E402
import measure_registration as mr  # noqa: E402
import test_change_pipeline as pipe  # noqa: E402
import zonal_summary as zs  # noqa: E402


def test_the_chain_against_numpy_and_shapely(tmp_path):
    r = pipe.build(tmp_path)
    assert r["change_code"] == 0 and r["classify_code"] == 0
    cmp = json.loads(Path(r["comparison_path"]).read_text(encoding="utf-8"))
    files = {x["role"]: x["path"] for x in cmp["inputs"] if x["role"].endswith("/reflectance")}
    refl = {}
    for role, p in files.items():
        with rasterio.open(p) as d:
            refl[role] = d.read(1).astype(np.float64)
            tr = d.transform
    nd = {s: (refl[f"{s}/nir/reflectance"] - refl[f"{s}/red/reflectance"]) /
          (refl[f"{s}/nir/reflectance"] + refl[f"{s}/red/reflectance"]) for s in ("before", "after")}
    poly = shape(json.loads(Path(r["aoi"]["path"]).read_text(encoding="utf-8"))["features"][0]["geometry"])
    h, w = nd["before"].shape
    inside = np.array([[poly.contains(Point(*(tr @ (c + 0.5, rr + 0.5)))) for c in range(w)] for rr in range(h)])
    want = np.where(inside & np.isfinite(nd["before"]) & np.isfinite(nd["after"]), nd["after"] - nd["before"], np.nan)
    with rasterio.open(r["change"]["outputs"]["index_change"]["path"]) as d:
        got = d.read(1).astype(np.float64)
    assert np.array_equal(np.isnan(got), np.isnan(want)) and np.nanmax(np.abs(got - want)) < 1e-6
    a = r["classes"]["area_accounting"]["areas"]
    assert a["aoi"]["m2"] == pytest.approx(poly.area)                      # 1920 m x 2000 m
    with rasterio.open(r["classes"]["outputs"]["classes"]["path"]) as d:
        cl = d.read(1)
    expect = np.where(want < -0.1, 1, np.where(want < 0.1, 2, np.where(want >= 0.3, 3, 0)))
    expect = np.where(np.isfinite(want), expect, 255)
    assert np.array_equal(cl, expect)


# Real data (GEOAI_REALDATA=1). Everything below was fixed on 2026-12-04 before the first run.
REAL = os.environ.get("GEOAI_REALDATA") == "1"
N03_TOKYO = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_13_GML.zip"
REAL_PLAN = {
    "acquisitions": {"before": "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538",
                     "after": "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925",
                     "note": "Sentinel-2B, PB 05.11, relative orbit 74, the 2 km window of RS-06 (EPSG:32654)"},
    "bands": "B04 (red) and B08 (NIR), each with its own registration report (the RS-10 rules)",
    "index": "NDVI, denominator tolerance 0.01",
    "change": "dNDVI = NDVI after - NDVI before, scale 1",
    "thresholds": [0.05, 0.10, 0.15, 0.20],
    "primary_threshold": 0.10,
    "classes": "decrease [-inf, -t), no_change [-t, t), increase [t, inf): an exploratory split of an index "
               "difference, not land cover change and not redevelopment",
    "zones": "MLIT N03 (2024) wards of Tokyo intersecting the window, dissolved by N03_007, min 10 valid pixels",
    "area": "projected planar areas of UTM 54N; no reprojection to an equal-area CRS (no resampling of the classes)",
}


def table(t):
    return {"name": f"exploratory dNDVI split at +-{t}", "source": "RS-11 plan, fixed before the run (REAL_PLAN)",
            "applies_to": {"index": "NDVI", "difference": "after_minus_before", "scale": 1},
            "limits": "an arbitrary split of an index difference for exploration; no field data; not land cover "
                      "change, not a calibrated threshold",
            "classes": [{"name": "decrease", "min": None, "max": -t, "change": True},
                        {"name": "no_change", "min": -t, "max": t, "change": False},
                        {"name": "increase", "min": t, "max": None, "change": True}]}


def real_chain(tmp):
    """Reflectance to areas for the fixed Tokyo pair; returns what each step wrote."""
    import test_compare_scenes as tcs
    import test_measure_registration_crosscheck as tmc
    import test_quality_mask as tq
    import test_spectral_indices as tsi
    sc = {k: tcs._s2_real_scene(tmp, tq.PC, "sentinel-2-l2a", REAL_PLAN["acquisitions"][k], ("B04", "B08"), "SCL",
                                tcs.PC_META, k) for k in ("before", "after")}
    regs, out = [], {"plan": REAL_PLAN}
    for band in ("nir", "red"):
        sp = tmp / f"reg_{band}.json"
        sp.write_text(json.dumps(tmc.real_spec(sc["before"], sc["after"], band)), encoding="utf-8")
        mr.main(["--spec", str(sp), "--out-dir", str(tmp / f"reg_{band}")])
        rp = tmp / f"reg_{band}" / "registration_report.json"
        rep = json.loads(rp.read_text(encoding="utf-8"))
        out[f"registration_{band}"] = {k: rep.get(k) for k in ("verdict", "accepted_windows", "max_window_magnitude",
                                                               "reasons")}
        out[f"registration_{band}"]["global"] = {k: round(v, 4) for k, v in (rep.get("global") or {}).items()
                                                 if isinstance(v, float)}
        regs.append({"path": str(rp), "sha256": mr.tr._sha256(rp)})
    spec = tcs.cmp_spec(sc["before"], sc["after"], alignment=False, tolerances=tcs.REAL_TOL)
    spec["alignment"] = {"registration_reports": regs, "tolerance_pixels": 0.3,
                         "rationale": tmc.REAL_RULES["tolerance"]["rationale"]}
    code, cmp, od = tcs.compare(tmp, spec, out="cmp")
    out["comparison"] = {"exit": code, "overall": cmp["overall"]["verdict"],
                         "alignment": cmp["checks"]["alignment"]["verdict"],
                         "coverage": cmp["checks"]["alignment"]["values"].get("coverage"), "pixels": cmp["pixels"]}
    if cmp["overall"]["verdict"] != "pass":
        return out, None
    nd = {}
    for k in ("before", "after"):
        s = {"schema_version": 1, "index": "NDVI", "rationale": "RS-11 real data",
             "denominator_tolerance": {"value": 0.01, "rationale": "about 100 quantization steps of the sum"},
             "bands": {"red": sc[k]["bands"]["red"], "nir": sc[k]["bands"]["nir"]},
             "aoi": {"whole_grid": True, "rationale": "the window"}}
        c, p, _, _ = tsi.run(tmp, s, out=f"ndvi_{k}")
        assert c == 0, p["errors"]
        nd[k] = str(tmp / f"ndvi_{k}" / "spectral_index.json")
    code = ic.main(["--before-index", nd["before"], "--after-index", nd["after"], "--comparison",
                    str(od / "comparability.json"), "--difference", "after_minus_before", "--scale", "1", "--out-dir",
                    str(tmp / "dndvi")])
    chg = json.loads((tmp / "dndvi" / "index_change.json").read_text(encoding="utf-8"))
    out["change"] = {"exit": code, "pixels": chg.get("pixels"), "values": chg.get("values"),
                     "alignment_evidence": (chg.get("alignment_evidence") or {}).get("coverage"),
                     "dates": chg["comparison"]["dates"]}
    if code != 0:
        return out, None
    sens = {}
    for t in REAL_PLAN["thresholds"]:
        (tmp / f"t{t}.json").write_text(json.dumps(table(t)), encoding="utf-8")
        assert cr.main([str(tmp / "dndvi" / "index_change.tif"), "--thresholds", str(tmp / f"t{t}.json"),
                        "--value-scale", "1", "--provenance", str(tmp / "dndvi" / "index_change.json"), "--out-dir",
                        str(tmp / f"classes_{t}")]) == 0
        c = json.loads((tmp / f"classes_{t}" / "classes.json").read_text(encoding="utf-8"))
        sens[t] = {"counts": c["counts"], "areas_m2": {k: v["m2"] for k, v in c["area_accounting"]["areas"].items()}}
    out["sensitivity"] = sens
    a = [v["areas_m2"]["classified_change"] for v in sens.values()]
    out["sensitivity_range_classified_change_m2"] = {"min": min(a), "max": max(a),
                                                     "note": "the spread over thresholds chosen before the run; "
                                                             "not a confidence interval"}
    with urllib.request.urlopen(N03_TOKYO, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(tmp / "n03")
    n03 = gpd.read_file(next((tmp / "n03").rglob("*.geojson")))
    wards = n03[n03["N03_005"].notna() | n03["N03_004"].str.endswith("区")].dissolve("N03_007", as_index=False)
    wards = wards.to_crs("EPSG:32654")
    wards = wards[wards.intersects(box(388000, 3933000, 390000, 3935000))][["N03_007", "geometry"]]
    wards["geometry"] = wards.geometry.make_valid()
    wards.to_file(tmp / "wards.gpkg")
    p = REAL_PLAN["primary_threshold"]
    code = zs.main(["classes", str(tmp / f"classes_{p}" / "classes.tif"), str(tmp / "wards.gpkg"), "--zone-id",
                    "N03_007", "--legend", str(tmp / f"classes_{p}" / "legend.csv"), "--provenance",
                    str(tmp / f"classes_{p}" / "classes.json"), "--area-unit", "m2", "--min-valid-pixels", "10",
                    "--out", str(tmp / "wards.csv")])
    zr = json.loads((tmp / "wards.csv.report.json").read_text(encoding="utf-8"))
    out["zones"] = {"exit": code, "errors": zr.get("errors"), "overlap": (zr.get("zones") or {}).get("overlap")}
    if code == 0:
        t = pd.read_csv(tmp / "wards.csv", dtype={"N03_007": str})
        out["zones"]["rows"] = t.round(4).to_dict("records")
    return out, tmp / f"classes_{p}"


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer and MLIT N03; set GEOAI_REALDATA=1")
def test_real_tokyo_chain_and_threshold_sensitivity(tmp_path):
    out, primary = real_chain(tmp_path)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    assert out["registration_nir"]["verdict"] in ("pass", "fail", "abstain")
    # what the first run found, kept as a regression check, not as a target
    assert out["comparison"]["overall"] == "pass" and out["comparison"]["coverage"] == "measured_all_bands"
    assert out["change"]["exit"] == 0 and out["change"]["alignment_evidence"] == "measured_all_bands"
    px = out["change"]["pixels"]
    assert px["total"] == px["outside_aoi"] + px["not_common_valid"] + px["common_valid"]
    assert out["zones"]["exit"] == 0
    assert (px["not_common_valid"], px["index_invalid_before_only"], px["change_valid"]) == (780, 39, 39181)
    assert out["registration_nir"]["max_window_magnitude"] == pytest.approx(0.0856, abs=1e-3)
    assert out["registration_red"]["max_window_magnitude"] == pytest.approx(0.0832, abs=1e-3)
    assert out["sensitivity"][0.10]["areas_m2"]["classified_change"] == pytest.approx(633_900)
    r = out["sensitivity_range_classified_change_m2"]
    assert (r["min"], r["max"]) == (pytest.approx(338_600), pytest.approx(951_400))
    assert all(v["areas_m2"]["unobservable"] == pytest.approx(81_900) for v in out["sensitivity"].values())
