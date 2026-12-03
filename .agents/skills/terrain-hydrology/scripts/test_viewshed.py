"""uvx --with numpy --with rasterio --with pyproj --with shapely --with geopandas --with pyogrio --with pandas --with pytest pytest -q test_viewshed.py"""

# Known answers for viewshed.py: flat ground, a wall, a target above the wall, the Earth's curvature and refraction,
# the observer's snap to the highest cell, NoData on the way, and a radius beyond the DEM. The line-of-sight engine
# (los) is checked against these answers; the GDAL engine is compared with it in test_viewshed_crosscheck.py.

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import viewshed as vs  # noqa: E402
from test_terrain import UTM, X0, Y0, dem  # noqa: E402


def run(tmp, z, obs, extra=(), res=10.0, name="out", engine="los", crs=UTM):
    p = dem(tmp / f"{name}_dem.tif", z, res=res, crs=crs)
    out = tmp / name
    code = vs.main([p, "--observer", str(obs[0]), str(obs[1]), "--observer-crs", crs, "--engine", engine,
                    "--out-dir", str(out), *map(str, extra)])
    rep = json.loads((out / "viewshed.json").read_text(encoding="utf-8")) if (out / "viewshed.json").exists() else None
    v = None
    if (out / "viewshed.tif").exists():
        with rasterio.open(out / "viewshed.tif") as d:
            v = d.read(1)
    return code, v, rep, out


BASE = ["--observer-height-m", "1.75", "--target-height-m", "0", "--curvature", "none", "--snap", "none"]


def centre(r, c, res=10.0):
    return X0 + (c + 0.5) * res, Y0 - (r + 0.5) * res


def within(shape, r0, c0, d, res=10.0):
    rr, cc = np.mgrid[:shape[0], :shape[1]]
    return np.hypot(rr - r0, cc - c0) * res <= d


def test_flat_ground_is_all_visible_inside_the_radius(tmp_path):
    z = np.full((41, 41), 100.0)
    code, v, rep, out = run(tmp_path, z, centre(20, 20), BASE + ["--max-distance-m", "150"])
    assert code == 0
    inside = within(z.shape, 20, 20, 150)
    assert (v[inside] == 1).all() and (v[~inside] == vs.OUTSIDE).all()
    assert rep["cells"]["visible"] == int(inside.sum()) and rep["visible_km2"] == pytest.approx(inside.sum() * 1e-4)
    s = pd.read_csv(out / "viewshed_area.csv")
    assert s["visible_km2"].iloc[0] == pytest.approx(rep["visible_km2"])


def test_a_wall_hides_the_ground_behind_it(tmp_path):
    z = np.full((21, 41), 0.0)
    z[:, 30] = 10.0                                            # a wall 100 m east of the observer
    code, v, rep, _ = run(tmp_path, z, centre(10, 20), BASE + ["--max-distance-m", "1000"])
    assert code == 0
    assert (v[10, 31:] == 0).all() and (v[10, :30] == 1).all() and v[10, 30] == 1
    assert (v[:, :20] == 1).all()                              # nothing west is hidden


def test_a_target_above_the_wall_is_seen_up_to_a_known_distance(tmp_path):
    # eye 1.75 m, wall 10 m at 100 m, target 20 m: visible while 18.25 / D > 8.25 / 100, D < 221.2 m
    z = np.full((3, 61), 0.0)
    z[:, 20] = 10.0
    code, v, _, _ = run(tmp_path, z, centre(1, 10), ["--observer-height-m", "1.75", "--target-height-m", "20",
                                                     "--curvature", "none", "--snap", "none", "--max-distance-m",
                                                     "500"])
    seen = [c for c in range(21, 61) if v[1, c] == 1]
    assert seen == list(range(21, 33))                         # targets 110 .. 220 m from the eye are seen


@pytest.mark.parametrize("k, horizon", [(0.0, math.sqrt(2 * 6371000 * 1.75)),
                                        (0.13, math.sqrt(2 * 6371000 * 1.75 / (1 - 0.13)))])
def test_the_earth_curvature_and_refraction_set_the_horizon(tmp_path, k, horizon):
    z = np.full((3, 121), 0.0)                                 # 100 m cells, 12 km east
    code, v, rep, _ = run(tmp_path, z, centre(1, 0, 100.0), ["--observer-height-m", "1.75", "--target-height-m", "0",
                                                             "--curvature", "earth", "--refraction", str(k),
                                                             "--snap", "none", "--max-distance-m", "12000"],
                          res=100.0)
    far = max(c for c in range(121) if v[1, c] == 1) * 100
    assert abs(far - horizon) <= 100 and rep["conditions"]["curvature_coefficient"] == pytest.approx(1 - k)
    code, v, _, _ = run(tmp_path, z, centre(1, 0, 100.0), BASE + ["--max-distance-m", "12000"], res=100.0,
                        name="flat")
    assert (v[1, :] == 1).all()                                # no curvature: the flat ground never drops away


def test_the_observer_moves_to_the_highest_cell_nearby(tmp_path):
    z = np.full((21, 21), 100.0)
    z[8, 12] = 130.0                                           # 36 m from the point given
    z[2, 2] = 500.0                                            # higher but outside 50 m
    code, _, rep, _ = run(tmp_path, z, centre(10, 10), ["--observer-height-m", "1.75", "--target-height-m", "0",
                                                        "--curvature", "none", "--snap", "highest",
                                                        "--snap-radius-m", "50", "--max-distance-m", "100"])
    o = rep["observer"]
    assert code == 0 and (o["row"], o["col"]) == (8, 12) and o["ground_m"] == 130.0 and o["eye_m"] == 131.75
    assert o["moved_m"] == pytest.approx(math.hypot(20, 20))


def test_the_snap_rule_has_no_default(tmp_path):
    p = dem(tmp_path / "d.tif", np.zeros((5, 5)))
    with pytest.raises(SystemExit):
        vs.main([p, "--observer", "0", "0", "--observer-crs", UTM, "--observer-height-m", "1.75", "--target-height-m",
                 "0", "--curvature", "none", "--max-distance-m", "10", "--out-dir", str(tmp_path / "o")])


def test_nodata_on_the_way_makes_visibility_unknown(tmp_path):
    z = np.full((21, 41), 0.0)
    z[10, 25] = -9999                                          # NoData 50 m east of the observer
    code, v, rep, _ = run(tmp_path, z, centre(10, 20), BASE + ["--max-distance-m", "150"])
    assert v[10, 25] == vs.UNKNOWN and (v[10, 26:36] == vs.UNKNOWN).all()
    # elevations are points at cell centres joined bilinearly, so the surface is unknown within one cell of NoData;
    # a sightline that passes farther away is decided
    assert v[10, 24] == 1 and v[5, 30] == 1
    assert rep["cells"]["unknown"] >= 11 and rep["cells"]["nodata_in_radius"] == 1


def test_a_radius_beyond_the_dem_is_reported(tmp_path):
    z = np.full((21, 21), 0.0)
    code, v, rep, _ = run(tmp_path, z, centre(10, 2), BASE + ["--max-distance-m", "150"])
    c = rep["coverage"]
    assert code == 0 and c["radius_beyond_dem"] is True and c["share_of_circle_on_the_dem"] < 0.8
    assert any("beyond" in f for f in rep["findings"])


def test_the_polygons_have_the_area_of_the_visible_cells(tmp_path):
    import geopandas as gpd
    z = np.full((31, 31), 0.0)
    z[:, 20] = 30.0
    code, _, rep, out = run(tmp_path, z, centre(15, 10), BASE + ["--max-distance-m", "140"])
    g = gpd.read_file(out / "viewshed.gpkg")
    assert str(g.crs).endswith("32654") and g.area.sum() == pytest.approx(rep["visible_km2"] * 1e6)


def test_geographic_dems_and_observers_outside_stop(tmp_path):
    code, _, rep, _ = run(tmp_path, np.zeros((5, 5)), (139.0001, 34.9999), BASE + ["--max-distance-m", "10"],
                          crs="EPSG:4326", res=1 / 3600)
    assert code == 1 and "geographic" in " ".join(rep["errors"])
    code, _, rep, _ = run(tmp_path, np.zeros((5, 5)), (X0 - 500, Y0), BASE + ["--max-distance-m", "10"], name="o2")
    assert code == 1 and "outside" in " ".join(rep["errors"])
