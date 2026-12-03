"""uvx --with numpy --with rasterio --with pyproj --with shapely --with geopandas --with pyogrio --with pandas --with pytest pytest -q test_terrain.py"""

# Known answers for terrain.py on planes, steps and small grids whose slope, aspect, steep share and hypsometry are
# known by hand.

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

sys.path.insert(0, str(Path(__file__).parent))
import terrain as tr  # noqa: E402

UTM = "EPSG:32654"
X0, Y0 = 500000.0, 3900000.0


def dem(path, z, res=10.0, crs=UTM, x0=X0, y0=Y0, nodata=-9999.0):
    z = np.asarray(z, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32",
                       crs=crs, transform=from_origin(x0, y0, res, res), nodata=nodata) as d:
        d.write(z, 1)
    return str(path)


def plane(n, gx, gy, res=10.0, base=1000.0):
    """z = base + gx * east + gy * north (metres), on an n x n grid of res-metre cells."""
    cols, rows = np.meshgrid(np.arange(n), np.arange(n))
    return base + gx * (cols + 0.5) * res + gy * -(rows + 0.5) * res


def read(path):
    with rasterio.open(path) as d:
        return d.read(1), d.profile


def zones(tmp, polys, name="zones.geojson"):
    p = tmp / name
    p.write_text(json.dumps({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": UTM}},
                             "features": [{"type": "Feature", "properties": {"zid": k},
                                           "geometry": mapping(g)} for k, g in polys.items()]}), encoding="utf-8")
    return str(p)


def run(args):
    return tr.main([str(a) for a in args])


# Slope and aspect

@pytest.mark.parametrize("deg", [5.0, 16.7, 30.0, 45.0, 60.0])
def test_a_plane_has_its_slope_in_degrees_and_percent(tmp_path, deg):
    g = math.tan(math.radians(deg))
    p = dem(tmp_path / "d.tif", plane(8, g, 0))
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "deg.tif"]) == 0
    assert run(["slope", p, "--unit", "percent", "--z-unit", "m", "--out", tmp_path / "pct.tif"]) == 0
    d, prof = read(tmp_path / "deg.tif")
    q, _ = read(tmp_path / "pct.tif")
    assert prof["dtype"] == "float32" and np.isnan(prof["nodata"])
    assert np.allclose(d[1:-1, 1:-1], deg, atol=1e-3) and np.allclose(q[1:-1, 1:-1], 100 * g, atol=2e-3)
    assert np.isnan(d[0]).all() and np.isnan(d[:, -1]).all()        # no 3 x 3 window at the edge


def test_30_degrees_is_not_30_percent():
    assert tr.to_degrees(30.0, "percent") == pytest.approx(16.6992, abs=1e-4)
    assert tr.to_degrees(30.0, "degree") == 30.0
    assert tr.to_degrees(100.0, "percent") == pytest.approx(45.0)


def test_a_diagonal_plane_and_its_aspect(tmp_path):
    p = dem(tmp_path / "d.tif", plane(8, 0.3, 0.4))           # rises to the north-east, gradient 0.5
    assert run(["slope", p, "--unit", "percent", "--z-unit", "m", "--out", tmp_path / "s.tif"]) == 0
    assert run(["aspect", p, "--z-unit", "m", "--out", tmp_path / "a.tif"]) == 0
    s, _ = read(tmp_path / "s.tif")
    a, _ = read(tmp_path / "a.tif")
    assert np.allclose(s[1:-1, 1:-1], 50.0, rtol=1e-5)
    # the slope faces downhill: south-west, at atan2(-0.3, -0.4) clockwise from north
    assert np.allclose(a[1:-1, 1:-1], (math.degrees(math.atan2(-0.3, -0.4)) + 360) % 360, atol=1e-3)


@pytest.mark.parametrize("gx, gy, want", [(1, 0, 270.0), (-1, 0, 90.0), (0, 1, 180.0), (0, -1, 0.0)])
def test_aspect_points_downhill_clockwise_from_north(tmp_path, gx, gy, want):
    p = dem(tmp_path / "d.tif", plane(6, gx, gy))
    assert run(["aspect", p, "--z-unit", "m", "--out", tmp_path / "a.tif"]) == 0
    a, _ = read(tmp_path / "a.tif")
    assert np.allclose(a[1:-1, 1:-1] % 360, want, atol=1e-6)


def test_flat_ground_has_no_aspect(tmp_path):
    p = dem(tmp_path / "d.tif", np.full((5, 5), 100.0))
    assert run(["aspect", p, "--z-unit", "m", "--out", tmp_path / "a.tif"]) == 0
    a, _ = read(tmp_path / "a.tif")
    assert (a[1:-1, 1:-1] == tr.FLAT_ASPECT).all()


def test_elevations_in_feet(tmp_path):
    g = math.tan(math.radians(30))
    p = dem(tmp_path / "d.tif", plane(6, g, 0) / 0.3048)          # the same ground, elevations written in feet
    assert run(["slope", p, "--unit", "degree", "--z-unit", "ft", "--out", tmp_path / "s.tif"]) == 0
    s, _ = read(tmp_path / "s.tif")
    assert np.allclose(s[1:-1, 1:-1], 30.0, atol=1e-3)
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "wrong.tif"]) == 0
    w, _ = read(tmp_path / "wrong.tif")
    assert np.nanmean(w) > 60                                      # the mistake the unit prevents


def test_nodata_neighbours_leave_no_slope(tmp_path):
    z = plane(6, 0.1, 0)
    z[2, 2] = -9999
    p = dem(tmp_path / "d.tif", z)
    rep = tmp_path / "s.json"
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "s.tif", "--report", rep]) == 0
    s, _ = read(tmp_path / "s.tif")
    assert np.isnan(s[1:4, 1:4]).all() and np.isfinite(s[4, 4])
    r = json.loads(rep.read_text(encoding="utf-8"))
    c = r["cells"]
    assert c["total"] == 36 and c["nodata"] == 1 and c["edge"] == 20 and c["next_to_nodata"] == 8
    # exclusive: the NoData cell, valid cells on the border, valid interior cells next to NoData, and the rest
    assert c["with_slope"] == 7 and c["total"] == c["with_slope"] + c["nodata"] + c["edge"] + c["next_to_nodata"]


# The grid

def test_a_geographic_dem_is_refused_and_prepare_reprojects_it(tmp_path):
    # 1 arc-second cells at 35 N: about 25 m east-west and 31 m north-south
    lat = np.arange(60)[:, None] * np.ones((1, 60))
    z = 500.0 + (59 - lat) * 30.83 * math.tan(math.radians(20))      # 20 degrees rising to the north
    p = dem(tmp_path / "ll.tif", z, res=1 / 3600, crs="EPSG:4326", x0=139.0, y0=35.0 + 60 / 3600)
    rep = tmp_path / "s.json"
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "s.tif", "--report", rep]) == 1
    assert "geographic" in " ".join(json.loads(rep.read_text(encoding="utf-8"))["errors"])
    assert run(["prepare", p, "--dst-crs", UTM, "--resolution", "10", "--resampling", "bilinear", "--out",
                tmp_path / "utm.tif"]) == 0
    assert run(["slope", tmp_path / "utm.tif", "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "s2.tif"]) == 0
    s, _ = read(tmp_path / "s2.tif")
    assert np.nanmedian(s) == pytest.approx(20.0, abs=0.3)


def test_the_resampling_must_be_chosen(tmp_path):
    p = dem(tmp_path / "d.tif", plane(5, 0.1, 0))
    with pytest.raises(SystemExit):
        tr.main(["prepare", p, "--dst-crs", UTM, "--resolution", "10", "--out", str(tmp_path / "o.tif")])


def test_web_mercator_far_from_the_equator_is_refused(tmp_path):
    p = dem(tmp_path / "wm.tif", plane(5, 0.1, 0), crs="EPSG:3857", x0=15500000.0, y0=8400000.0)   # about 60 N
    rep = tmp_path / "s.json"
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", tmp_path / "s.tif", "--report", rep]) == 1
    assert "scale" in " ".join(json.loads(rep.read_text(encoding="utf-8"))["errors"])


def test_diagnose_names_the_units(tmp_path):
    p = dem(tmp_path / "ll.tif", np.full((10, 10), 1500.0), res=1 / 3600, crs="EPSG:4269", x0=-111.8, y0=40.7)
    rep = tmp_path / "d.json"
    assert run(["diagnose", p, "--z-unit", "m", "--out", rep]) == 0
    r = json.loads(rep.read_text(encoding="utf-8"))
    assert r["crs"]["kind"] == "geographic" and r["crs"]["horizontal_unit"] == "degree"
    assert r["pixel_size_m"]["east_west"] == pytest.approx(23.5, abs=0.3)
    assert r["pixel_size_m"]["north_south"] == pytest.approx(30.85, abs=0.1)
    assert any("prepare" in x for x in r["findings"])
    # slope taken with degrees as horizontal metres: how far off it would be
    assert r["degree_as_metre_factor"] > 1e4


# Zones: steep share and elevation

def test_steep_share_by_zone_with_the_centre_rule(tmp_path):
    # left half 20 degrees, right half 40 degrees, rising to the east
    z = np.zeros((12, 12))
    for c in range(12):
        z[:, c] = (c * 10 * math.tan(math.radians(20))) if c < 6 else (60 * math.tan(math.radians(20)) +
                                                                       (c - 6) * 10 * math.tan(math.radians(40)))
    p = dem(tmp_path / "d.tif", z)
    zz = zones(tmp_path, {"west": box(X0 + 10, Y0 - 110, X0 + 50, Y0 - 10), "east": box(X0 + 70, Y0 - 110, X0 + 110,
                                                                                         Y0 - 10)})
    base = ["zonal", p, zz, "--zone-id", "zid", "--z-unit", "m", "--threshold", "30", "--comparison", "gt"]
    assert run(base + ["--threshold-unit", "degree", "--out", tmp_path / "deg.csv"]) == 0
    assert run(base + ["--threshold-unit", "percent", "--out", tmp_path / "pct.csv"]) == 0
    import pandas as pd
    deg = pd.read_csv(tmp_path / "deg.csv").set_index("zid")
    pct = pd.read_csv(tmp_path / "pct.csv").set_index("zid")
    assert deg.loc["west", "pct_steep"] == 0.0 and deg.loc["east", "pct_steep"] == 100.0
    # 20 degrees is 36.4 %, steeper than 30 %
    assert pct.loc["west", "pct_steep"] == 100.0 and pct.loc["east", "pct_steep"] == 100.0
    assert deg.loc["west", "cells_in_zone"] == 40 and deg.loc["west", "cells_with_slope"] == 40
    assert deg.loc["east", "steep_area_m2"] == 4000.0


def test_the_threshold_comparison_and_unit_have_no_default(tmp_path):
    p = dem(tmp_path / "d.tif", plane(5, 0.1, 0))
    zz = zones(tmp_path, {"a": box(X0, Y0 - 50, X0 + 50, Y0)})
    with pytest.raises(SystemExit):
        tr.main(["zonal", p, zz, "--zone-id", "zid", "--z-unit", "m", "--threshold", "30", "--out",
                 str(tmp_path / "o.csv")])


def test_a_cell_at_the_threshold_is_steep_only_with_ge(tmp_path):
    p = dem(tmp_path / "d.tif", plane(6, 1.0, 0))             # exactly 45 degrees (100 %)
    zz = zones(tmp_path, {"a": box(X0 + 10, Y0 - 50, X0 + 50, Y0 - 10)})
    import pandas as pd
    for comp, want in (("gt", 0.0), ("ge", 100.0)):
        assert run(["zonal", p, zz, "--zone-id", "zid", "--z-unit", "m", "--threshold", "45", "--threshold-unit",
                    "degree", "--comparison", comp, "--out", tmp_path / f"{comp}.csv"]) == 0
        assert pd.read_csv(tmp_path / f"{comp}.csv")["pct_steep"].iloc[0] == want


def test_cells_without_slope_and_zones_beyond_the_dem_are_reported(tmp_path):
    p = dem(tmp_path / "d.tif", plane(6, 1.0, 0))
    zz = zones(tmp_path, {"edge": box(X0, Y0 - 60, X0 + 30, Y0), "beyond": box(X0 + 1000, Y0 - 60, X0 + 1030, Y0)})
    rep = tmp_path / "z.json"
    assert run(["zonal", p, zz, "--zone-id", "zid", "--z-unit", "m", "--threshold", "10", "--threshold-unit",
                "degree", "--comparison", "ge", "--out", tmp_path / "z.csv", "--report", rep]) == 0
    import pandas as pd
    t = pd.read_csv(tmp_path / "z.csv").set_index("zid")
    assert t.loc["edge", "cells_in_zone"] == 18 and t.loc["edge", "cells_without_slope"] == 10
    assert t.loc["edge", "pct_steep"] == 100.0           # 8 steep of 8 with a slope, not 8 of 18
    assert t.loc["beyond", "cells_in_zone"] == 0 and np.isnan(t.loc["beyond", "pct_steep"])
    r = json.loads(rep.read_text(encoding="utf-8"))
    assert r["zones"]["beyond"]["share_of_zone_on_the_dem"] == 0.0 and r["zones"]["edge"]["share_of_zone_on_the_dem"] \
        == pytest.approx(1.0)


# Hypsometry

def test_hypsometry_bands_cover_the_range_and_sum_to_the_area(tmp_path):
    z = np.array([[1510, 1590, 1600, 1650], [1699.9, 1700, 1801, 1899], [np.nan, 1550, 1555, 1560]], dtype=float)
    z = np.where(np.isnan(z), -9999, z)
    p = dem(tmp_path / "d.tif", z)
    assert run(["hypsometry", p, "--z-unit", "m", "--band-width", "100", "--out", tmp_path / "h.csv"]) == 0
    import pandas as pd
    h = pd.read_csv(tmp_path / "h.csv")
    assert h["band_min_m"].tolist() == [1500, 1600, 1700, 1800]
    assert h["band_max_m"].tolist() == [1600, 1700, 1800, 1900]
    assert h["cells"].tolist() == [5, 3, 1, 2] and h["area_m2"].sum() == 1100.0
    assert h["pct_area"].sum() == pytest.approx(100.0) and h["pct_area"].iloc[0] == pytest.approx(500 / 11)


def test_hypsometry_inside_a_mask(tmp_path):
    p = dem(tmp_path / "d.tif", np.array([[100, 250], [150, 399]], dtype=float))
    m = dem(tmp_path / "m.tif", np.array([[1, 1], [0, 1]], dtype=float))
    assert run(["hypsometry", p, "--z-unit", "m", "--band-width", "100", "--mask", m, "--out", tmp_path / "h.csv"]) == 0
    import pandas as pd
    h = pd.read_csv(tmp_path / "h.csv")
    assert h["cells"].tolist() == [1, 1, 1] and h["band_min_m"].tolist() == [100, 200, 300]


def test_existing_outputs_are_not_overwritten(tmp_path):
    p = dem(tmp_path / "d.tif", plane(5, 0.1, 0))
    o = tmp_path / "s.tif"
    o.write_bytes(b"keep")
    assert run(["slope", p, "--unit", "degree", "--z-unit", "m", "--out", o]) == 1 and o.read_bytes() == b"keep"
