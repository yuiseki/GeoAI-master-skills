"""uvx --with numpy --with scipy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q -s test_change_area_estimate.py"""

# The connection between two skills, checked through their file formats only: the classes.tif and classes.json of
# remote-sensing-comparability (classify_raster.py, at the end of the synthetic chain of its test_change_pipeline.py)
# go into area_estimate.py of map-area-estimation unchanged, with no conversion script. The map's NoData code (255) is
# in the file's metadata, as area_estimate.py requires; unclassified (0) is a class of the map, not NoData. The
# population is the pixels with a computed change (38,000), not the AOI (38,400): outside the AOI and the cloud are
# excluded units. Without a sample only the mapped area is written; with a stratified sample of reference labels the
# error-adjusted areas are written.

import csv
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".agents/skills/remote-sensing-comparability/scripts"))
sys.path.insert(0, str(ROOT / ".agents/skills/map-area-estimation/scripts"))
import area_estimate as ae  # noqa: E402
import test_change_pipeline as pipe  # noqa: E402

CLASSES = [("0", "unclassified", "a computed change between the table's classes (0.1 to 0.3)"),
           ("1", "decrease", "dNDVI below -0.1"), ("2", "no_change", "dNDVI from -0.1 to 0.1"),
           ("3", "increase", "dNDVI of 0.3 or more")]


def spec(tmp, classes_tif, samples=None):
    s = {"schema_version": 1,
         "target": {"quantity": "area of the dNDVI classes (synthetic)", "purpose": "test of the connection"},
         "region": {"name": "synthetic AOI", "description": "columns 0 to 191"},
         "period": {"start": "2025-01-31", "end": "2025-02-10"},
         "population": {"definition": "every 10 m pixel with a computed change in the AOI", "excluded": [
             {"what": "NoData 255: outside the AOI (1600) and unobservable (cloud, 400)", "units": 2000,
              "rationale": "no change was computed there; unobservable is not no change"}]},
         "assessment_unit": {"type": "pixel", "area": 100, "area_unit": "m2", "area_method": "bounded_scale_error",
                             "max_relative_area_error": 0.001, "crs": "EPSG:32654",
                             "rationale": "UTM 54N near 141 E: the areal scale stays within 0.1% over the window "
                                          "(checked at the diagnostic points)"},
         "classes": [{"code": c, "name": n, "definition": d} for c, n, d in CLASSES],
         "strata": [{"code": c} for c, _, _ in CLASSES],
         "map": {"raster": str(classes_tif), "nodata": 255, "provenance": "classes.json of classify_raster.py"},
         "confidence_level": 0.95,
         "provenance": {"map": str(classes_tif), "reference": "the known answers of the synthetic scene"}}
    if samples:
        s["sampling_design"] = {"type": "stratified_simple_random_without_replacement", "probability_sample": True,
                                "strata_are_map_classes": True, "allocation": "10 per stratum",
                                "selection_record": "numpy default_rng(20261204), 10 units per stratum without "
                                                    "replacement", "rationale": "test", "deviations": []}
        s["response_design"] = {"reference_source": "the construction of the synthetic scene",
                                "labeling_protocol": "the class of the block each unit is in",
                                "agreement_rule": "same class", "is_another_map_product": False,
                                "independent_of_training": True, "independence_evidence": "the thresholds were set "
                                "before the scene; no label was used to set them",
                                "why_more_accurate": "the reference is the known truth of the synthetic scene"}
        s["samples"] = {"form": "units", "path": str(samples)}
    p = tmp / "spec.json"
    p.write_text(json.dumps(s), encoding="utf-8")
    return p


def sample(tmp, classes_tif):
    """10 units per stratum; the reference: the gap block (unclassified on the map) is a true increase."""
    with rasterio.open(classes_tif) as d:
        cl = d.read(1)
    rng = np.random.default_rng(20261204)
    rows = []
    for code in (0, 1, 2, 3):
        idx = np.flatnonzero(cl.ravel() == code)
        for u in rng.choice(idx, 10, replace=False):
            ref = 3 if code == 0 else code
            rows.append({"unit_id": str(u), "stratum": str(code), "reference": str(ref)})
    p = tmp / "samples.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["unit_id", "stratum", "reference"])
        w.writeheader()
        w.writerows(rows)
    return p


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("chain")
    r = pipe.build(tmp)
    assert r["classify_code"] == 0
    return tmp, tmp / "classes" / "classes.tif"


def test_without_a_sample_only_the_mapped_area(chain, tmp_path):
    _, tif = chain
    code = ae.main([str(spec(tmp_path, tif)), "--out-dir", str(tmp_path / "area")])
    rep = json.loads((tmp_path / "area" / "report.json").read_text(encoding="utf-8"))
    assert code == 4
    pop = rep["population"]["raster_pixels"]
    assert (pop["population_units"], pop["excluded_units"]) == (38000, 2000)
    assert all("error_adjusted_area_estimate" not in r for r in rep["areas"]) and rep["not_estimable"]
    assert rep["mapped_area_total"] == pytest.approx(3_800_000)          # the population, not the AOI's 3,840,000
    with open(tmp_path / "area" / "areas.csv", encoding="utf-8") as f:
        a = {r["class"]: r for r in csv.DictReader(f)}
    assert float(a["3"]["mapped_area"]) == pytest.approx(40_000) and float(a["2"]["mapped_area"]) == \
        pytest.approx(3_680_000)
    assert all("error_adjusted_area_estimate" not in r for r in a.values())


def test_with_a_sample_the_adjusted_areas(chain, tmp_path):
    _, tif = chain
    code = ae.main([str(spec(tmp_path, tif, sample(tmp_path, tif))), "--out-dir", str(tmp_path / "area")])
    assert code in (0, 3)
    with open(tmp_path / "area" / "areas.csv", encoding="utf-8") as f:
        a = {r["class"]: r for r in csv.DictReader(f)}
    # the map's unclassified 400 units are increase in the reference: increase 400 + 400 units of 100 m2
    assert float(a["3"]["error_adjusted_area_estimate"]) == pytest.approx(80_000)
    assert float(a["0"]["error_adjusted_area_estimate"]) == pytest.approx(0)
    assert float(a["3"]["mapped_area"]) == pytest.approx(40_000)


@pytest.mark.skipif(__import__("os").environ.get("GEOAI_REALDATA") != "1",
                    reason="reads Planetary Computer and MLIT N03; set GEOAI_REALDATA=1")
def test_real_tokyo_classes_give_a_mapped_area_only(tmp_path):
    # the primary exploratory split of the real chain (remote-sensing-comparability's crosscheck, rules fixed before
    # the run); no reference sample exists, so only the mapped area, never an adjusted one
    import test_change_pipeline_crosscheck as rc
    out, primary = rc.real_chain(tmp_path)
    assert primary is not None, out
    c = json.loads((primary / "classes.json").read_text(encoding="utf-8"))
    excluded = c["counts"]["nodata"]
    s = json.loads(spec(tmp_path, primary / "classes.tif").read_text(encoding="utf-8"))
    s["classes"] = [{"code": "0", "name": "unclassified", "definition": "none (the split has no gap)"},
                    {"code": "1", "name": "decrease", "definition": "dNDVI below -0.1"},
                    {"code": "2", "name": "no_change", "definition": "dNDVI from -0.1 to 0.1"},
                    {"code": "3", "name": "increase", "definition": "dNDVI of 0.1 or more"}]
    s["region"] = {"name": "Tokyo 2 km window (EPSG:32654 388000-390000, 3933000-3935000)", "description": "RS-06"}
    s["population"]["excluded"] = [{"what": "NoData 255: no computed change (quality mask, denominator)",
                                    "units": excluded, "rationale": "unobservable is not no change"}]
    p = tmp_path / "real_spec.json"
    p.write_text(json.dumps(s), encoding="utf-8")
    code = ae.main([str(p), "--out-dir", str(tmp_path / "real_area")])
    rep = json.loads((tmp_path / "real_area" / "report.json").read_text(encoding="utf-8"))
    print(json.dumps({"exit": code, "areas": rep.get("areas"), "population": rep.get("population"),
                      "areal_scale": (rep.get("assessment_unit") or {}).get("areal_scale_diagnostic")},
                     ensure_ascii=False, indent=1))
    assert code == 4 and all("error_adjusted_area_estimate" not in r for r in rep["areas"])
