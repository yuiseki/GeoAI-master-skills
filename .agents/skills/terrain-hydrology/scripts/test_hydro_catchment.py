"""uvx --python 3.12 --with pyflwdir --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_hydro_catchment.py"""

# Known answers for the catchment outputs of hydro.py: the two pour-point snap rules, the catchment mask and polygon,
# hypsometry, the longest flow path (its source, length and steps), cycles in flow directions and distances on
# rectangular cells.

import csv
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
import hydro  # noqa: E402

UTM = "EPSG:32654"
X0, Y0 = 500000.0, 3900000.0


def dem(path, z, dx=10.0, dy=10.0):
    z = np.asarray(z, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32",
                       crs=UTM, transform=from_origin(X0, Y0, dx, dy), nodata=-9999) as d:
        d.write(z, 1)
    return str(path)


def points(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "x", "y"])
        w.writerows(rows)
    return str(path)


def cell_xy(r, c, dx=10.0, dy=10.0):
    return X0 + (c + 0.5) * dx, Y0 - (r + 0.5) * dy


def read_points(out):
    return {r["id"]: r for r in csv.DictReader(open(str(out) + ".points.csv"))}


# The snap rules

def upa_grid():
    """A tributary (upstream area 2 km2) meets the main stem (50 km2) two cells below the point."""
    upa = np.full((7, 7), 0.01)
    upa[:, 3] = 50.0                      # main stem, column 3
    upa[2:5, 1] = 2.0                     # tributary, column 1, joining at row 5
    upa[5, 1:3] = 2.0
    upa[5:, 3] = 52.0                     # below the confluence
    return upa


def test_the_two_snap_rules_choose_different_cells():
    upa = upa_grid()
    # a gauge on the tributary at (3, 1): the nearest cell of at least 1 km2 is itself
    assert hydro.snap(upa, 3, 1, 3.0, 1.0)[:2] == (3, 1)
    # the largest upstream area within 3 cells is below the confluence on the main stem
    r, c, d = hydro.snap_max(upa, 3, 1, 3.0)
    assert (r, c) == (5, 3) and d == pytest.approx(math.hypot(2, 2))


def test_ties_of_the_largest_area_go_to_the_nearest():
    upa = np.zeros((5, 5))
    upa[0, 0] = upa[2, 3] = 9.0
    assert hydro.snap_max(upa, 2, 2, 3.0)[:2] == (2, 3)


# Catchments on a plane draining to a corner

def corner_plane(n=5):
    r, c = np.mgrid[:n, :n]
    return 10.0 * r + 10.0 * c + 100.0          # lowest at (0, 0); 10 m cells: every step down is a diagonal


def run_catchment(tmp_path, z, pts, dx=10.0, dy=10.0, extra=None, rule="nearest-above-min"):
    p = dem(tmp_path / "d.tif", z, dx, dy)
    pp = points(tmp_path / "p.csv", pts)
    out = tmp_path / "h.tif"
    hydro.run(p, out, pp, snap_m=1.0, snap_min_km2=0.0, catchment_dir=tmp_path / "c", band_width=20.0,
              snap_rule=rule, **(extra or {}))
    return out, tmp_path / "c"


def test_catchment_mask_polygon_and_hypsometry(tmp_path):
    out, cdir = run_catchment(tmp_path, corner_plane(), [["o", *cell_xy(0, 0)]])
    rec = read_points(out)["o"]
    with rasterio.open(cdir / "o_mask.tif") as d:
        m = d.read(1)
    assert m.dtype == np.uint8 and int(m.sum()) == 25 == int(rec["catchment_cells"])
    import geopandas as gpd
    poly = gpd.read_file(cdir / "o_catchment.gpkg")
    assert len(poly) == 1 and str(poly.crs).endswith("32654")
    assert poly.area.iloc[0] == pytest.approx(2500.0) and float(rec["polygon_km2"]) == pytest.approx(0.0025)
    h = pd.read_csv(cdir / "o_hypsometry.csv")
    assert h["band_min_m"].tolist() == [100, 120, 140, 160, 180]
    assert h["cells"].tolist() == [3, 7, 9, 5, 1] and h["area_m2"].sum() == 2500.0
    assert h["pct_area"].sum() == pytest.approx(100.0)


def test_the_longest_flow_path_on_the_plane(tmp_path):
    out, cdir = run_catchment(tmp_path, corner_plane(), [["o", *cell_xy(0, 0)]])
    rec = read_points(out)["o"]
    # from the far corner (4, 4): four diagonal steps of 10 sqrt(2) m
    assert (int(rec["source_row"]), int(rec["source_col"])) == (4, 4)
    assert float(rec["longest_flow_path_km"]) == pytest.approx(4 * math.hypot(10, 10) / 1000, rel=1e-9)
    assert (float(rec["source_x"]), float(rec["source_y"])) == cell_xy(4, 4)
    import geopandas as gpd
    line = gpd.read_file(cdir / "o_longest_flow_path.gpkg").geometry.iloc[0]
    assert line.length == pytest.approx(4 * math.hypot(10, 10)) and list(line.coords)[0] == cell_xy(4, 4)
    assert list(line.coords)[-1] == cell_xy(0, 0)


@pytest.mark.parametrize("z, length", [
    ([[100], [101], [102], [103]], 3 * 20.0),                 # a column draining north: three 20 m steps
    ([[100, 101, 102, 103, 104]], 4 * 10.0),                  # a row draining west: four 10 m steps
    ([[100, 101], [102, 103]], math.hypot(10, 20)),           # the diagonal is steepest: 3 / 22.4 > 2 / 20, 1 / 10
])
def test_steps_on_rectangular_cells(tmp_path, z, length):
    out, _ = run_catchment(tmp_path, np.array(z, float), [["o", *cell_xy(0, 0, 10, 20)]], dx=10.0, dy=20.0)
    assert float(read_points(out)["o"]["longest_flow_path_km"]) == pytest.approx(length / 1000, rel=1e-12)


def test_the_path_follows_the_flow_directions():
    d8 = np.array([[0, 16, 16], [64, 32, 32], [64, 32, 32]], dtype=np.uint8)
    valid = np.ones((3, 3), bool)
    ds = hydro.downstream_index(d8, valid)
    assert hydro.cycle_problems(ds, valid, d8) == []
    length, _ = hydro.flow_lengths(ds, np.ones(9, bool), 0, 10.0, 10.0, (3, 3))
    assert length.reshape(3, 3)[2, 2] == pytest.approx(2 * math.hypot(10, 10))
    path = hydro.trace(ds, 8, 0)
    assert path == [8, 4, 0]


def test_a_cycle_in_flow_directions_is_found():
    d8 = np.array([[1, 16, 0]], dtype=np.uint8)          # cell 0 east, cell 1 west: a loop
    valid = np.ones((1, 3), bool)
    probs = hydro.cycle_problems(hydro.downstream_index(d8, valid), valid, d8)
    assert probs and "cycle" in probs[0]


def test_a_catchment_cut_by_the_edge_is_flagged(tmp_path):
    out, _ = run_catchment(tmp_path, corner_plane(), [["o", *cell_xy(0, 0)]])
    assert int(read_points(out)["o"]["edge_cells"]) > 0


def test_the_snap_rule_is_recorded_and_the_default_is_unchanged(tmp_path):
    out, _ = run_catchment(tmp_path, corner_plane(7), [["o", *cell_xy(3, 3)]])
    assert read_points(out)["o"]["snap_rule"] == "nearest-above-min"
    import inspect
    assert inspect.signature(hydro.run).parameters["snap_rule"].default == "nearest-above-min"


def test_the_max_rule_end_to_end_moves_downstream(tmp_path):
    # on the corner plane (0, 3) and (3, 0) each drain 10 cells, 3 cells from (3, 3); (3, 3) itself drains 4. The tie
    # of area and distance goes to the first cell in row order
    p = dem(tmp_path / "d.tif", corner_plane(7))
    pp = points(tmp_path / "p.csv", [["o", *cell_xy(3, 3)]])
    res = {}
    for rule in ("nearest-above-min", "max-upstream-within-radius"):
        out = tmp_path / f"{rule}.tif"
        hydro.run(p, out, pp, snap_m=30.0, snap_min_km2=0.0, snap_rule=rule)
        res[rule] = read_points(out)["o"]
    assert (int(res["nearest-above-min"]["row"]), int(res["nearest-above-min"]["col"])) == (3, 3)
    m = res["max-upstream-within-radius"]
    assert (int(m["row"]), int(m["col"])) == (0, 3) and float(m["snap_m"]) == pytest.approx(30.0)
    assert (int(m["catchment_cells"]), int(res["nearest-above-min"]["catchment_cells"])) == (10, 4)
