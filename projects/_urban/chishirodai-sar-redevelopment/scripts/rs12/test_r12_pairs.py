"""uvx --with numpy --with scipy --with rasterio --with shapely --with pyproj --with geopandas --with pyogrio --with pandas --with pytest pytest -q test_r12_pairs.py"""

# The fixed parts of r12_pairs.py: the threshold tables follow the plan's class rule, the registration spec carries
# every acceptance rule of the skill with the plan's values, and the zone shares count mask pixels only.

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import common12 as c  # noqa: E402
import r12_pairs as p  # noqa: E402


def test_threshold_tables_follow_the_class_rule():
    t = p.thresholds_table(0.1)
    assert [(x["name"], x["min"], x["max"], x["change"]) for x in t["classes"]] == [
        ("decrease", None, -0.1, True), ("no_change", -0.1, 0.1, False), ("increase", 0.1, None, True)]
    assert t["applies_to"] == {"index": "NDVI", "difference": "after_minus_before", "scale": 1}
    s = c.spec()
    assert s["main_analysis"]["thresholds"]["primary"] == 0.10
    assert s["main_analysis"]["class_rule"].startswith("[min, max)")


def test_the_registration_spec_has_every_rule_of_the_plan():
    s = c.spec()
    z = {"aoi_geojson": {"path": "aoi.geojson"}, "files": {"registration_exclude": {"path": "x.tif"}}}
    r = p.registration_spec(s, {"bands": {}}, {"bands": {}}, "nir", z)
    assert set(r["acceptance"]) == set(p.mr.ACCEPTANCE)
    rules = s["main_analysis"]["registration_rules"]
    assert all(r["acceptance"][k]["value"] == rules[k] for k in r["acceptance"])
    assert r["tolerance"]["pixels"] == 0.3 and r["measurement_region"]["decided_before_measurement"] is True
    assert r["measurement_region"]["exclude_mask"]["path"] == "x.tif"


def test_shares_count_the_zone_pixels():
    zs = {"site": np.array([[True, True], [False, False]]), "ctrl": np.array([[False, False], [True, True]])}
    m = np.array([[True, False], [True, True]])
    assert p.shares(m, zs) == {"SITE": 0.5, "CTRL": 1.0}
