"""uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb --with pytest pytest -q test_vector_ops.py"""

# Known answers for vector_ops.py on small synthetic layers in UTM 54N (metres) and in longitude/latitude.

import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, str(Path(__file__).parent))
import vector_ops as vo  # noqa: E402

UTM = "EPSG:32654"
X0, Y0 = 500000.0, 3900000.0


def layer(path, rows, crs=UTM):
    gdf = gpd.GeoDataFrame([{k: v for k, v in r.items() if k != "geometry"} for r in rows],
                           geometry=[r["geometry"] for r in rows], crs=crs)
    gdf.to_file(path, driver="GPKG" if str(path).endswith(".gpkg") else "GeoJSON")
    return str(path)


def sq(x, y, w, h=None):
    return box(X0 + x, Y0 + y, X0 + x + w, Y0 + y + (h if h is not None else w))


def run(args):
    code = vo.main([str(a) for a in args])
    return code


def report(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


@pytest.fixture
def zones(tmp_path):
    # three 1000 m squares side by side; zone C has no point
    return layer(tmp_path / "zones.gpkg", [{"name": "A", "geometry": sq(0, 0, 1000)},
                                           {"name": "B", "geometry": sq(1000, 0, 1000)},
                                           {"name": "C", "geometry": sq(2000, 0, 1000)}])


@pytest.fixture
def points(tmp_path):
    return layer(tmp_path / "points.gpkg", [
        {"pid": 1, "open": "Y", "geometry": Point(X0 + 100, Y0 + 100)},      # A
        {"pid": 2, "open": "Y", "geometry": Point(X0 + 500, Y0 + 900)},      # A
        {"pid": 3, "open": "N", "geometry": Point(X0 + 1500, Y0 + 500)},     # B, filtered out by open = 'Y'
        {"pid": 4, "open": "Y", "geometry": Point(X0 + 1000, Y0 + 500)},     # on the A|B boundary
        {"pid": 5, "open": "Y", "geometry": Point(X0 + 5000, Y0 + 500)},     # outside every zone
        {"pid": 6, "open": "Y", "geometry": Point(X0 + 1200, Y0 + 300)}])    # B


# count-points

def test_every_zone_gets_a_row_and_nothing_is_dropped_silently(tmp_path, zones, points):
    out, rep = tmp_path / "c.csv", tmp_path / "c.json"
    code = run(["count-points", zones, points, "--zone-id", "name", "--predicate", "covers",
                "--multiple", "first-by-zone-id", "--out", out, "--report", rep])
    assert code == 0
    df = pd.read_csv(out)
    assert df.to_dict("records") == [{"name": "A", "count": 3}, {"name": "B", "count": 2}, {"name": "C", "count": 0}]
    r = report(rep)
    assert r["points"]["input"] == 6 and r["points"]["outside_all_zones"] == 1
    assert r["points"]["in_several_zones"] == 1 and r["points"]["counted"] == 5
    assert r["points"]["input"] == r["points"]["counted"] + r["points"]["outside_all_zones"] + \
        r["points"]["excluded_by_filter"] + r["points"]["outside_region"]


def test_the_boundary_rule_must_be_chosen(tmp_path, zones, points):
    rep = tmp_path / "c.json"
    # a point on a shared boundary is in two zones under covers: the run stops unless told what to do
    code = run(["count-points", zones, points, "--zone-id", "name", "--predicate", "covers", "--out",
                tmp_path / "c.csv", "--report", rep])
    assert code == 1 and "several zones" in " ".join(report(rep)["errors"])
    # contains: the boundary is not inside, so the point is outside every zone and reported
    code = run(["count-points", zones, points, "--zone-id", "name", "--predicate", "contains", "--out",
                tmp_path / "d.csv", "--report", tmp_path / "d.json"])
    r = report(tmp_path / "d.json")
    assert code == 0 and r["points"]["outside_all_zones"] == 2 and r["points"]["on_a_zone_boundary"] == 1
    assert pd.read_csv(tmp_path / "d.csv")["count"].tolist() == [2, 2, 0]


def test_a_filter_on_attributes_is_recorded(tmp_path, zones, points):
    code = run(["count-points", zones, points, "--zone-id", "name", "--predicate", "contains",
                "--where", "open = 'Y'", "--out", tmp_path / "c.csv", "--report", tmp_path / "c.json"])
    r = report(tmp_path / "c.json")
    assert code == 0 and r["points"]["excluded_by_filter"] == 1 and r["filter"]["where"] == "open = 'Y'"
    assert pd.read_csv(tmp_path / "c.csv")["count"].tolist() == [2, 1, 0]


def test_a_region_and_the_remainder_row(tmp_path, zones, points):
    region = layer(tmp_path / "region.gpkg", [{"geometry": sq(0, 0, 4000)}])
    code = run(["count-points", zones, points, "--zone-id", "name", "--predicate", "contains", "--region", region,
                "--remainder-label", "UNINCORPORATED", "--out", tmp_path / "c.csv", "--report", tmp_path / "c.json"])
    r = report(tmp_path / "c.json")
    df = pd.read_csv(tmp_path / "c.csv")
    # the boundary point (pid 4) is inside the region but in no zone's interior; pid 5 is outside the region
    assert code == 0 and df.to_dict("records")[-1] == {"name": "UNINCORPORATED", "count": 1}
    assert r["points"]["outside_region"] == 1 and df["count"].sum() == 5


def test_duplicate_ids_are_found(tmp_path, zones):
    pts = layer(tmp_path / "dup.gpkg", [{"pid": 1, "geometry": Point(X0 + 10, Y0 + 10)},
                                        {"pid": 1, "geometry": Point(X0 + 10, Y0 + 10)},
                                        {"pid": 2, "geometry": Point(X0 + 20, Y0 + 20)}])
    args = ["count-points", zones, pts, "--zone-id", "name", "--predicate", "contains", "--point-id", "pid"]
    assert run(args + ["--out", tmp_path / "a.csv", "--report", tmp_path / "a.json"]) == 1
    assert "duplicate" in " ".join(report(tmp_path / "a.json")["errors"])
    assert run(args + ["--duplicate-ids", "keep-first", "--out", tmp_path / "b.csv", "--report",
                       tmp_path / "b.json"]) == 0
    assert pd.read_csv(tmp_path / "b.csv")["count"].tolist() == [2, 0, 0]
    assert report(tmp_path / "b.json")["points"]["duplicate_ids_dropped"] == 1
    # without an id column, records at one location are separate records and all count
    assert run(["count-points", zones, pts, "--zone-id", "name", "--predicate", "contains", "--out",
                tmp_path / "c.csv", "--report", tmp_path / "c.json"]) == 0
    assert pd.read_csv(tmp_path / "c.csv")["count"].tolist() == [3, 0, 0]


def test_duplicate_zone_ids_stop(tmp_path, points):
    z = layer(tmp_path / "z.gpkg", [{"name": "A", "geometry": sq(0, 0, 1000)}, {"name": "A", "geometry":
                                                                                  sq(1000, 0, 1000)}])
    assert run(["count-points", z, points, "--zone-id", "name", "--predicate", "contains", "--out",
                tmp_path / "c.csv", "--report", tmp_path / "c.json"]) == 1
    assert "zone id" in " ".join(report(tmp_path / "c.json")["errors"])


# CRS and units

def test_longitude_latitude_needs_a_metre_crs_for_distances_and_areas(tmp_path):
    z = layer(tmp_path / "ll.gpkg", [{"name": "A", "geometry": box(139.0, 35.0, 139.01, 35.01)}], crs="EPSG:4326")
    code = run(["area-by", z, "--by", "name", "--area-unit", "m2", "--area-method", "projected", "--overlaps",
                "union", "--out", tmp_path / "a.csv", "--report", tmp_path / "a.json"])
    assert code == 1 and "metre" in " ".join(report(tmp_path / "a.json")["errors"])
    code = run(["area-by", z, "--by", "name", "--area-unit", "m2", "--area-method", "projected", "--overlaps",
                "union", "--work-crs", UTM, "--out", tmp_path / "b.csv", "--report", tmp_path / "b.json"])
    a = pd.read_csv(tmp_path / "b.csv")["area"].iloc[0]
    code2 = run(["area-by", z, "--by", "name", "--area-unit", "m2", "--area-method", "ellipsoidal", "--overlaps",
                 "union", "--out", tmp_path / "c.csv", "--report", tmp_path / "c.json"])
    e = pd.read_csv(tmp_path / "c.csv")["area"].iloc[0]
    assert code == 0 and code2 == 0
    # 0.01 x 0.01 degrees at 35 N: about 1112 m x 911 m; the UTM area is within its scale distortion
    assert e == pytest.approx(1012900, rel=0.01) and a == pytest.approx(e, rel=0.002)


@pytest.mark.parametrize("unit, m2", [("m2", 1.0), ("km2", 1e6), ("ha", 1e4), ("acre", 4046.8564224),
                                      ("us_survey_acre", 4046.872609874252)])
def test_area_units(tmp_path, unit, m2):
    z = layer(tmp_path / "z.gpkg", [{"name": "A", "geometry": sq(0, 0, 1000)}])
    assert run(["area-by", z, "--by", "name", "--area-unit", unit, "--area-method", "projected", "--overlaps",
                "union", "--out", tmp_path / "a.csv", "--report", tmp_path / "a.json"]) == 0
    assert pd.read_csv(tmp_path / "a.csv")["area"].iloc[0] == pytest.approx(1e6 / m2, rel=1e-12)


def test_acre_and_us_survey_acre_differ():
    assert vo.AREA_UNITS["us_survey_acre"] != vo.AREA_UNITS["acre"]
    assert vo.LENGTH_UNITS["us_survey_ft"] == pytest.approx(1200 / 3937, rel=1e-15)
    assert vo.LENGTH_UNITS["ft"] == 0.3048 and vo.LENGTH_UNITS["mi"] == 1609.344


def test_the_area_method_and_the_overlap_rule_have_no_default(tmp_path):
    z = layer(tmp_path / "z.gpkg", [{"name": "A", "geometry": sq(0, 0, 1000)}])
    with pytest.raises(SystemExit):
        vo.main(["area-by", z, "--by", "name", "--area-unit", "m2", "--out", str(tmp_path / "a.csv")])


# area-by, clip, dissolve, intersect

def test_area_by_attribute_inside_a_mask_with_overlaps(tmp_path):
    own = layer(tmp_path / "own.gpkg", [{"agency": "X", "geometry": sq(0, 0, 1000)},
                                        {"agency": "X", "geometry": sq(500, 0, 1000)},   # overlaps the first
                                        {"agency": "Y", "geometry": sq(2000, 0, 1000)},
                                        {"agency": "Z", "geometry": sq(9000, 0, 100)}])   # outside the mask
    mask = layer(tmp_path / "mask.gpkg", [{"geometry": sq(0, 0, 2500, 1000)}])
    base = ["area-by", own, "--by", "agency", "--clip", mask, "--area-unit", "km2", "--area-method", "projected"]
    assert run(base + ["--overlaps", "union", "--out", tmp_path / "u.csv", "--report", tmp_path / "u.json"]) == 0
    u = dict(pd.read_csv(tmp_path / "u.csv").values)
    assert u == pytest.approx({"X": 1.5, "Y": 0.5})          # Z has no land inside the mask: no row
    r = report(tmp_path / "u.json")
    assert r["overlap_area"]["X"] == pytest.approx(0.5) and r["rows"]["outside_clip"] == 1
    assert run(base + ["--overlaps", "sum", "--out", tmp_path / "s.csv", "--report", tmp_path / "s.json"]) == 0
    assert dict(pd.read_csv(tmp_path / "s.csv").values)["X"] == pytest.approx(2.0)


def test_clip_dissolve_and_intersect(tmp_path):
    a = layer(tmp_path / "a.gpkg", [{"k": "p", "geometry": sq(0, 0, 1000)}, {"k": "p", "geometry": sq(1000, 0, 1000)},
                                    {"k": "q", "geometry": sq(0, 1000, 1000)}])
    m = layer(tmp_path / "m.gpkg", [{"geometry": sq(500, 0, 1000, 2000)}])
    assert run(["clip", a, m, "--out", tmp_path / "c.gpkg", "--report", tmp_path / "c.json"]) == 0
    c = gpd.read_file(tmp_path / "c.gpkg")
    assert len(c) == 3 and c.area.sum() == pytest.approx(1.5e6)
    assert run(["dissolve", a, "--by", "k", "--out", tmp_path / "d.gpkg", "--report", tmp_path / "d.json"]) == 0
    d = gpd.read_file(tmp_path / "d.gpkg").set_index("k")
    assert len(d) == 2 and d.area["p"] == pytest.approx(2e6) and d.geometry["p"].geom_type == "Polygon"
    b = layer(tmp_path / "b.gpkg", [{"zone": "z1", "geometry": sq(500, 500, 1000)}])
    assert run(["intersect", a, b, "--out", tmp_path / "i.gpkg", "--report", tmp_path / "i.json"]) == 0
    i = gpd.read_file(tmp_path / "i.gpkg")
    assert sorted(i.columns) == ["geometry", "k", "zone"] and i.area.sum() == pytest.approx(0.75e6)


def test_invalid_geometry_stops_unless_repair_is_chosen_and_recorded(tmp_path):
    bow = Polygon([(X0, Y0), (X0 + 1000, Y0 + 1000), (X0 + 1000, Y0), (X0, Y0 + 1000), (X0, Y0)])
    z = layer(tmp_path / "bow.gpkg", [{"name": "A", "geometry": bow}])
    base = ["area-by", z, "--by", "name", "--area-unit", "m2", "--area-method", "projected", "--overlaps", "union"]
    assert run(base + ["--out", tmp_path / "a.csv", "--report", tmp_path / "a.json"]) == 1
    assert "invalid" in " ".join(report(tmp_path / "a.json")["errors"])
    assert run(base + ["--invalid", "make-valid", "--out", tmp_path / "b.csv", "--report", tmp_path / "b.json"]) == 0
    r = report(tmp_path / "b.json")
    fix = r["invalid_geometries"]["repaired"][0]
    assert fix["area_before_m2"] == pytest.approx(0.0) and fix["area_after_m2"] == pytest.approx(5e5)
    assert pd.read_csv(tmp_path / "b.csv")["area"].iloc[0] == pytest.approx(5e5)


# buffer, coverage, distance, select

def test_overlapping_buffers_are_not_counted_twice(tmp_path):
    zone = layer(tmp_path / "z.gpkg", [{"gid": "t1", "geometry": sq(0, 0, 4000)}])
    parks = layer(tmp_path / "p.gpkg", [{"geometry": Point(X0 + 1000, Y0 + 2000).buffer(1e-3)},
                                        {"geometry": Point(X0 + 1500, Y0 + 2000).buffer(1e-3)}])
    assert run(["coverage", zone, parks, "--zone-id", "gid", "--buffer", "500", "--distance-unit", "m",
                "--area-method", "projected", "--out", tmp_path / "c.csv", "--report", tmp_path / "c.json"]) == 0
    pct = pd.read_csv(tmp_path / "c.csv")["pct_covered"].iloc[0]
    # two discs of radius 500 whose centres are 500 m apart: union = 2 pi r^2 - lens
    r, d = 500.0, 500.0
    lens = 2 * r * r * math.acos(d / (2 * r)) - 0.5 * d * math.sqrt(4 * r * r - d * d)
    union = 2 * math.pi * r * r - lens
    assert pct == pytest.approx(100 * union / 16e6, rel=2e-3)          # buffer polygons approximate circles
    assert report(tmp_path / "c.json")["cover"]["sum_of_buffers_m2"] > report(tmp_path / "c.json")["cover"]["union_m2"]


def test_coverage_counts_cover_from_outside_the_zone_and_zones_without_cover(tmp_path):
    zones = layer(tmp_path / "z.gpkg", [{"gid": "near", "geometry": sq(0, 0, 1000)},
                                        {"gid": "far", "geometry": sq(10000, 0, 1000)}])
    park = layer(tmp_path / "p.gpkg", [{"geometry": sq(-200, 0, 100, 1000)}])   # outside, 100 m west of 'near'
    assert run(["coverage", zones, park, "--zone-id", "gid", "--buffer", "300", "--distance-unit", "m",
                "--area-method", "projected", "--out", tmp_path / "c.csv", "--report", tmp_path / "c.json"]) == 0
    c = dict(pd.read_csv(tmp_path / "c.csv")[["gid", "pct_covered"]].values)
    assert c["near"] == pytest.approx(20.0, rel=1e-6) and c["far"] == 0.0


@pytest.mark.parametrize("unit, d", [("m", 152.4), ("ft", 500.0), ("us_survey_ft", 152.4 * 3937 / 1200)])
def test_distance_in_the_unit_asked(tmp_path, unit, d):
    a = layer(tmp_path / "a.gpkg", [{"id": "x", "geometry": sq(0, 0, 100)}])
    line = layer(tmp_path / "l.gpkg", [{"geometry": LineString([(X0 + 252.4, Y0 - 500), (X0 + 252.4, Y0 + 500)])}])
    assert run(["distance", a, line, "--a-id", "id", "--distance-unit", unit, "--out", tmp_path / "d.csv",
                "--report", tmp_path / "d.json"]) == 0
    assert pd.read_csv(tmp_path / "d.csv")["distance"].iloc[0] == pytest.approx(d, rel=1e-9)


def test_select_by_centroid_and_distance_lists_each_feature_once(tmp_path):
    parcels = layer(tmp_path / "parcels.gpkg", [
        {"pid": "in_near", "geometry": sq(0, 0, 100)},
        {"pid": "in_far", "geometry": sq(0, 800, 100)},
        {"pid": "straddle_out", "geometry": sq(950, 0, 100)},     # centroid at x = 1000, outside the town
        {"pid": "straddle_in", "geometry": sq(850, 300, 200)},    # crosses the edge, centroid at x = 950 inside
        {"pid": "in_near2", "geometry": sq(100, 0, 100)}])
    town = layer(tmp_path / "town.gpkg", [{"geometry": sq(0, 0, 999, 1000)}])
    faults = layer(tmp_path / "faults.gpkg", [{"geometry": LineString([(X0 + 50, Y0 - 300), (X0 + 50, Y0 - 50)])},
                                              {"geometry": LineString([(X0 + 60, Y0 - 300), (X0 + 60, Y0 - 60)])}])
    assert run(["select", parcels, "--a-id", "pid", "--inside", town, "--inside-by", "centroid", "--near", faults,
                "--within-distance", "500", "--distance-unit", "ft", "--out", tmp_path / "s.csv", "--report",
                tmp_path / "s.json"]) == 0
    s = pd.read_csv(tmp_path / "s.csv")["pid"].tolist()
    assert s == ["in_near", "in_near2"]                     # two faults near one parcel: listed once
    r = report(tmp_path / "s.json")
    assert r["rows"]["input"] == 5 and r["rows"]["inside"] == 4 and r["rows"]["selected"] == 2


def test_buffer_union_and_separate(tmp_path):
    p = layer(tmp_path / "p.gpkg", [{"geometry": Point(X0, Y0)}, {"geometry": Point(X0 + 100, Y0)}])
    assert run(["buffer", p, "--distance", "100", "--distance-unit", "m", "--dissolve", "--out", tmp_path / "b.gpkg",
                "--report", tmp_path / "b.json"]) == 0
    b = gpd.read_file(tmp_path / "b.gpkg")
    assert len(b) == 1 and b.area.iloc[0] < 2 * math.pi * 100 ** 2
    assert run(["buffer", p, "--distance", "100", "--distance-unit", "m", "--out", tmp_path / "c.gpkg", "--report",
                tmp_path / "c.json"]) == 0
    assert len(gpd.read_file(tmp_path / "c.gpkg")) == 2


def test_existing_outputs_are_not_overwritten(tmp_path, zones, points):
    out = tmp_path / "c.csv"
    out.write_text("keep", encoding="utf-8")
    assert run(["count-points", zones, points, "--zone-id", "name", "--predicate", "contains", "--out", out,
                "--report", tmp_path / "c.json"]) == 1
    assert out.read_text(encoding="utf-8") == "keep"


def test_the_help_names_every_command():
    text = vo.build_parser().format_help()
    for cmd in ("count-points", "clip", "intersect", "dissolve", "buffer", "distance", "select", "area-by", "coverage"):
        assert cmd in text
