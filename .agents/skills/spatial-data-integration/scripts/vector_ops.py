"""Basic vector operations with explicit units, predicates and overlap rules, and a JSON report of every row.

    uvx --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb python vector_ops.py COMMAND ...

Commands (each writes --out and a JSON report, --report, default OUT.report.json):
    count-points ZONES POINTS --zone-id COL --predicate contains|covers   points per zone, every zone a row
    clip INPUT MASK                     the parts of INPUT inside MASK (the union of its polygons)
    intersect A B                       the pieces where A and B overlap, with the attributes of both
    dissolve INPUT --by COL             one geometry per value of COL (null values kept as their own group)
    buffer INPUT --distance D --distance-unit U [--dissolve]
    distance A B --a-id COL --distance-unit U      the shortest distance from each A feature to any B feature
    select A --a-id COL [--inside P --inside-by centroid|representative_point|within|intersects]
             [--near B --within-distance D --distance-unit U]    the A features that meet every condition, once each
    area-by INPUT --by COL --area-unit U --area-method projected|ellipsoidal --overlaps union|sum [--clip MASK]
    coverage ZONES COVER --zone-id COL --buffer D --distance-unit U --area-method M
                                        the share of each zone within D of COVER (union of buffers: no double count)

Units are explicit: distance m, km, ft (international, 0.3048 m), us_survey_ft (1200/3937 m), mi; area m2, km2, ha,
acre (international, 4046.8564224 m2), us_survey_acre (4046.8726 m2), sq_mi. Distances, buffers and projected areas
are computed in one work CRS that must be projected in metres: the CRS of the first input, or --work-crs (a UTM zone
or a national grid for the area). Longitude and latitude are never used as metres; a CRS in feet is refused (give
its metre twin as --work-crs). --area-method ellipsoidal measures areas on the WGS 84 ellipsoid (pyproj.Geod)
instead; the report records the areal scale of the projection at the centre for the projected method.

Checks: inputs without a CRS, null or empty geometries in polygons layers, duplicate zone ids, points that are not
points, and invalid geometries stop the run. --invalid make-valid repairs them (shapely.make_valid, keeping the parts
of the layer's dimension) and records each repair with its area before and after. count-points accounts for every
point: input = excluded_by_filter + duplicate_ids_dropped + no_geometry + outside_region + outside_all_zones +
counted; a point in several zones (on a shared boundary under covers, or in overlapping zones) stops the run unless
--multiple says what to do. --where filters points with a DuckDB SQL condition on their attributes.

Exit status 0 when the output was written, 1 on a refusal (the report then has status failed and the reasons).
Existing --out and --report files are never overwritten.
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

LENGTH_UNITS = {"m": 1.0, "km": 1000.0, "ft": 0.3048, "us_survey_ft": 1200 / 3937, "mi": 1609.344}
AREA_UNITS = {"m2": 1.0, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "us_survey_acre": 43560 * (1200 / 3937) ** 2,
              "sq_mi": 1609.344 ** 2}
PREDICATES = {"contains": "the point is in the zone's interior; a point on the boundary is in no zone",
              "covers": "the point is in the interior or on the boundary; a point on a shared boundary is in both"}
METRE_NAMES = ("metre", "meter", "m")


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


# Reading and checking

def read_layer(path, layer=None):
    import geopandas as gpd
    p = Path(path)
    if not p.exists():
        raise Refused([f"{path} does not exist"])
    gdf = gpd.read_parquet(p) if p.suffix.lower() == ".parquet" else gpd.read_file(p, layer=layer)
    if gdf.crs is None:
        raise Refused([f"{path} has no CRS: set it from the data's documentation first (the units of its coordinates "
                       "are unknown)"])
    return gdf.reset_index(drop=True)


def crs_problem(crs):
    from pyproj import CRS
    crs = CRS.from_user_input(crs)
    if not crs.is_projected:
        return (f"the CRS {crs.to_string()} is not projected (degrees): give --work-crs, a projected CRS in metres for "
                "the area (a UTM zone, a national grid)")
    unit = crs.axis_info[0].unit_name if crs.axis_info else None
    if str(unit).lower() not in METRE_NAMES:
        return (f"the CRS {crs.to_string()} is in {unit}, not metres: give --work-crs, the metre version of the "
                "projection or a UTM zone")
    return None


def work_crs(layers, arg):
    from pyproj import CRS
    crs = CRS.from_user_input(arg) if arg else CRS.from_user_input(layers[0].crs)
    problem = crs_problem(crs)
    if problem:
        raise Refused([problem])
    return crs


def scale_at_centre(gdf, crs):
    """The areal and meridian scale factors of the work CRS at the centre of the data."""
    from pyproj import CRS, Proj, Transformer
    minx, miny, maxx, maxy = gdf.total_bounds
    lon, lat = Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True).transform((minx + maxx) / 2,
                                                                                       (miny + maxy) / 2)
    f = Proj(crs).get_factors(lon, lat)
    return {"lon": lon, "lat": lat, "areal_scale": f.areal_scale, "meridional_scale": f.meridional_scale,
            "parallel_scale": f.parallel_scale}


def check_geometries(gdf, label, mode, rep, kind="polygon"):
    """Stop on null, empty or invalid geometries, or repair invalid ones (recorded) when mode is make-valid."""
    import shapely
    null = gdf.geometry.isna() | gdf.geometry.is_empty
    if null.any() and kind == "polygon":
        raise Refused([f"{label}: {int(null.sum())} rows have no geometry (rows {list(gdf.index[null][:5])}): drop "
                       "or fix them before the operation, so that the result does not lose them silently"])
    geoms = gdf.geometry
    bad = ~null & ~geoms.is_valid
    if not bad.any():
        return gdf
    reasons = [f"row {i}: {shapely.is_valid_reason(geoms[i])}" for i in gdf.index[bad][:5]]
    if mode != "make-valid":
        raise Refused([f"{label}: {int(bad.sum())} invalid geometries ({reasons}); fix them, or pass --invalid "
                       "make-valid to repair them with shapely.make_valid (the repairs and their area changes are "
                       "recorded)"])
    dim = {"polygon": 2, "line": 1, "point": 0}[kind]
    rec = rep.setdefault("invalid_geometries", {"rule": "shapely.make_valid, keeping the parts of the layer's "
                                                        "dimension", "repaired": []})
    gdf = gdf.copy()
    for i in gdf.index[bad]:
        before = geoms[i]
        fixed = shapely.make_valid(before)
        parts = [g for g in shapely.get_parts(fixed) if shapely.get_dimensions(g) == dim]
        after = shapely.union_all(parts) if parts else None
        rec["repaired"].append({"layer": label, "row": int(i), "reason": shapely.is_valid_reason(before),
                                "area_before_m2": float(before.area), "area_after_m2": float(after.area) if after
                                else 0.0})
        gdf.loc[i, gdf.geometry.name] = after
    return gdf


def _length(x, unit):
    return float(x) * LENGTH_UNITS[unit]


def _area(gdf, method):
    """Areas in m2 by the projected (planar in the work CRS) or the ellipsoidal (WGS 84) method."""
    import numpy as np
    if method == "projected":
        return gdf.geometry.area.to_numpy(dtype=float)
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    ll = gdf.to_crs(4326)
    return np.array([abs(geod.geometry_area_perimeter(g)[0]) if g is not None and not g.is_empty else 0.0
                     for g in ll.geometry])


def _union(gdf):
    import shapely
    return shapely.union_all(gdf.geometry.to_numpy())


def _unique_ids(gdf, col, label):
    if col not in gdf.columns:
        raise Refused([f"{label} has no column {col!r} (columns: {[c for c in gdf.columns if c != 'geometry']})"])
    dup = gdf[col][gdf[col].duplicated(keep=False)]
    if len(dup) or gdf[col].isna().any():
        raise Refused([f"{label}: the zone id {col!r} must be unique and present (duplicated: "
                       f"{sorted(map(str, set(dup)))[:5]}, missing: {int(gdf[col].isna().sum())})"])


# Commands

def cmd_count_points(a, rep):
    import duckdb
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    zones, pts = read_layer(a.zones, a.zones_layer), read_layer(a.points, a.points_layer)
    rep["inputs"] = {"zones": {"path": a.zones, "rows": len(zones), "crs": str(zones.crs)},
                     "points": {"path": a.points, "rows": len(pts), "crs": str(pts.crs)}}
    _unique_ids(zones, a.zone_id, "zones")
    zones = check_geometries(zones, "zones", a.invalid, rep)
    if pts.crs != zones.crs:
        pts = pts.to_crs(zones.crs)
    acc = dict.fromkeys(("input", "excluded_by_filter", "duplicate_ids_dropped", "no_geometry", "outside_region",
                         "outside_all_zones", "counted", "in_several_zones", "on_a_zone_boundary"), 0)
    acc["input"] = len(pts)
    pts["__row"] = np.arange(len(pts))
    if a.where:
        attrs = pd.DataFrame(pts.drop(columns=pts.geometry.name))
        con = duckdb.connect()
        con.register("t", attrs)
        try:
            keep = set(con.sql(f"select __row from t where {a.where}").fetchnumpy()["__row"].tolist())
        except duckdb.Error as e:
            raise Refused([f"--where {a.where!r} is not a valid DuckDB condition on the point attributes: {e}"])
        acc["excluded_by_filter"] = int(len(pts) - len(keep))
        pts = pts[pts["__row"].isin(keep)]
        rep["filter"] = {"where": a.where, "kept": len(keep), "engine": "DuckDB SQL on the attribute table"}
    if a.point_id:
        if a.point_id not in pts.columns:
            raise Refused([f"points have no column {a.point_id!r}"])
        dup = pts[a.point_id].duplicated(keep="first")
        if dup.any() and a.duplicate_ids == "stop":
            raise Refused([f"{int(dup.sum())} points repeat an id of {a.point_id!r} (e.g. "
                           f"{sorted(map(str, set(pts[a.point_id][dup])))[:5]}): pass --duplicate-ids keep-first to "
                           "count each id once, or keep-all to count every record"])
        if a.duplicate_ids == "keep-first":
            acc["duplicate_ids_dropped"] = int(dup.sum())
            pts = pts[~dup]
    nog = pts.geometry.isna() | pts.geometry.is_empty
    acc["no_geometry"] = int(nog.sum())
    pts = pts[~nog]
    if not (pts.geometry.geom_type == "Point").all():
        raise Refused([f"points must be single points (found {sorted(set(pts.geometry.geom_type))})"])
    pred = "within" if a.predicate == "contains" else "intersects"
    if a.region:
        region = read_layer(a.region, None).to_crs(zones.crs)
        region = check_geometries(region, "region", a.invalid, rep)
        ru = _union(region)
        inside = pts.geometry.within(ru) if a.predicate == "contains" else pts.geometry.intersects(ru)
        acc["outside_region"] = int((~inside).sum())
        pts = pts[inside]
        rep["region"] = {"path": a.region, "rule": a.predicate}
    j = gpd.sjoin(pts[["__row", pts.geometry.name]], zones[[a.zone_id, zones.geometry.name]], how="left",
                  predicate=pred)
    touch = gpd.sjoin(pts[["__row", pts.geometry.name]], zones[[zones.geometry.name]], how="inner",
                      predicate="touches")
    acc["on_a_zone_boundary"] = int(touch["__row"].nunique())
    hits = j.dropna(subset=[a.zone_id])
    per = hits.groupby("__row")[a.zone_id].apply(list)
    several = per[per.map(len) > 1]
    acc["in_several_zones"] = int(len(several))
    if len(several) and a.multiple == "stop":
        raise Refused([f"{len(several)} points are in several zones (on a shared boundary under covers, or in "
                       f"overlapping zones; e.g. rows {list(several.index[:5])} in {list(several.iloc[:3])}): choose "
                       "--multiple first-by-zone-id or count-in-each, or --predicate contains"])
    if a.multiple == "first-by-zone-id":
        per = per.map(lambda zs: [sorted(zs, key=str)[0]])
    acc["outside_all_zones"] = int(len(pts) - len(per))
    acc["counted"] = int(len(per))
    counts = pd.Series([z for zs in per for z in zs]).value_counts()
    out = pd.DataFrame({a.zone_id: zones[a.zone_id], a.count_name: [int(counts.get(z, 0)) for z in zones[a.zone_id]]})
    if a.remainder_label:
        if not a.region:
            raise Refused(["--remainder-label needs --region: the remainder is the region outside every zone"])
        if a.remainder_label in set(map(str, zones[a.zone_id])):
            raise Refused([f"--remainder-label {a.remainder_label!r} is also a zone id"])
        out.loc[len(out)] = [a.remainder_label, acc["outside_all_zones"]]
    total = sum(acc[k] for k in ("excluded_by_filter", "duplicate_ids_dropped", "no_geometry", "outside_region",
                                 "outside_all_zones", "counted"))
    if total != acc["input"]:
        raise Refused([f"point accounting failed: {acc}"])
    rep["points"] = acc
    rep["rule"] = {"predicate": a.predicate, "meaning": PREDICATES[a.predicate], "multiple": a.multiple,
                   "duplicate_ids": a.duplicate_ids if a.point_id else "no id column: every record counts"}
    rep["zones"] = {"rows": len(zones), "with_zero": int((out[a.count_name][:len(zones)] == 0).sum())}
    return out


def cmd_clip(a, rep):
    import geopandas as gpd
    gdf, mask = read_layer(a.input, a.layer), read_layer(a.mask, None)
    gdf = check_geometries(gdf, "input", a.invalid, rep, _kind(gdf))
    mask = check_geometries(mask.to_crs(gdf.crs), "mask", a.invalid, rep)
    out = gpd.clip(gdf, _union(mask), keep_geom_type=True)
    rep["rows"] = {"input": len(gdf), "output": len(out), "dropped_outside_mask": len(gdf) - len(out)}
    return out


def _kind(gdf):
    t = set(gdf.geometry.dropna().geom_type)
    return "polygon" if t <= {"Polygon", "MultiPolygon"} else "line" if t <= {"LineString", "MultiLineString"} \
        else "point"


def cmd_intersect(a, rep):
    import geopandas as gpd
    A, B = read_layer(a.a, None), read_layer(a.b, None)
    A = check_geometries(A, "A", a.invalid, rep)
    B = check_geometries(B.to_crs(A.crs), "B", a.invalid, rep)
    out = gpd.overlay(A, B, how="intersection", keep_geom_type=True)
    rep["rows"] = {"a": len(A), "b": len(B), "pieces": len(out)}
    return out


def cmd_dissolve(a, rep):
    gdf = read_layer(a.input, a.layer)
    gdf = check_geometries(gdf, "input", a.invalid, rep, _kind(gdf))
    if a.by not in gdf.columns:
        raise Refused([f"no column {a.by!r}"])
    out = gdf[[a.by, gdf.geometry.name]].dissolve(by=a.by, as_index=False, dropna=False)
    rep["rows"] = {"input": len(gdf), "groups": len(out), "null_group_rows": int(gdf[a.by].isna().sum())}
    return out


def cmd_buffer(a, rep):
    gdf = read_layer(a.input, a.layer)
    crs = work_crs([gdf], a.work_crs)
    gdf = check_geometries(gdf.to_crs(crs), "input", a.invalid, rep, _kind(gdf))
    d = _length(a.distance, a.distance_unit)
    out = gdf.copy()
    out[out.geometry.name] = gdf.geometry.buffer(d, quad_segs=a.quad_segs)
    if a.dissolve:
        import geopandas as gpd
        out = gpd.GeoDataFrame(geometry=[_union(out)], crs=crs)
    rep["buffer"] = {"distance": a.distance, "unit": a.distance_unit, "metres": d, "quad_segs": a.quad_segs,
                     "dissolved": a.dissolve, "work_crs": crs.to_string(), "scale": scale_at_centre(gdf, crs)}
    rep["rows"] = {"input": len(gdf), "output": len(out)}
    return out


def cmd_distance(a, rep):
    import pandas as pd
    import shapely
    A, B = read_layer(a.a, None), read_layer(a.b, None)
    crs = work_crs([A], a.work_crs)
    A = check_geometries(A.to_crs(crs), "A", a.invalid, rep, _kind(A))
    B = check_geometries(B.to_crs(crs), "B", a.invalid, rep, _kind(B))
    if a.a_id not in A.columns:
        raise Refused([f"A has no column {a.a_id!r}"])
    tree = shapely.STRtree(B.geometry.to_numpy())
    (ia, ib), dist = tree.query_nearest(A.geometry.to_numpy(), return_distance=True, all_matches=False)
    d = pd.Series(dist, index=ia).groupby(level=0).min()
    out = pd.DataFrame({a.a_id: A[a.a_id], "distance": [d.get(i, float("nan")) / LENGTH_UNITS[a.distance_unit]
                                                        for i in range(len(A))]})
    rep["distance"] = {"unit": a.distance_unit, "meaning": "shortest straight-line distance between the geometries "
                       "(0 when they touch or overlap) in the work CRS", "work_crs": crs.to_string(),
                       "scale": scale_at_centre(A, crs)}
    rep["rows"] = {"a": len(A), "b": len(B)}
    return out


def cmd_select(a, rep):
    import numpy as np
    import pandas as pd
    A = read_layer(a.a, None)
    crs = work_crs([A], a.work_crs) if a.near else A.crs
    A = check_geometries(A.to_crs(crs), "A", a.invalid, rep, _kind(A))
    if a.a_id not in A.columns:
        raise Refused([f"A has no column {a.a_id!r}"])
    keep = np.ones(len(A), bool)
    rows = {"input": len(A)}
    if a.inside:
        P = check_geometries(read_layer(a.inside, None).to_crs(crs), "inside", a.invalid, rep)
        u = _union(P)
        g = {"centroid": A.geometry.centroid, "representative_point": A.geometry.representative_point()}.get(
            a.inside_by, A.geometry)
        ok = g.intersects(u) if a.inside_by == "intersects" else g.within(u)
        keep &= ok.to_numpy()
        rows["inside"] = int(keep.sum())
        rep["inside"] = {"path": a.inside, "by": a.inside_by}
    if a.near:
        if a.within_distance is None or not a.distance_unit:
            raise Refused(["--near needs --within-distance and --distance-unit"])
        B = check_geometries(read_layer(a.near, None).to_crs(crs), "near", a.invalid, rep, "line")
        d = _length(a.within_distance, a.distance_unit)
        u = _union(B)
        near = A.geometry.dwithin(u, d).to_numpy()
        keep &= near
        rep["near"] = {"path": a.near, "within": a.within_distance, "unit": a.distance_unit, "metres": d,
                       "work_crs": crs.to_string(), "scale": scale_at_centre(A, crs)}
    out = pd.DataFrame({a.a_id: A[a.a_id][keep]})
    rows["selected"] = int(keep.sum())
    rows["selected_unique_ids"] = int(out[a.a_id].nunique())
    rep["rows"] = rows
    return out


def cmd_area_by(a, rep):
    import pandas as pd
    gdf = read_layer(a.input, a.layer)
    crs = work_crs([gdf], a.work_crs) if a.area_method == "projected" else gdf.crs
    gdf = check_geometries(gdf.to_crs(crs), "input", a.invalid, rep)
    if a.by not in gdf.columns:
        raise Refused([f"no column {a.by!r}"])
    rows = {"input": len(gdf), "null_group": int(gdf[a.by].isna().sum())}
    if rows["null_group"]:
        raise Refused([f"{rows['null_group']} rows have no {a.by!r}: their area would have no group"])
    if a.clip:
        import geopandas as gpd
        mask = check_geometries(read_layer(a.clip, None).to_crs(crs), "clip", a.invalid, rep)
        clipped = gpd.clip(gdf, _union(mask), keep_geom_type=True)
        rows["outside_clip"] = len(gdf) - len(clipped)
        gdf = clipped
    unit = AREA_UNITS[a.area_unit]
    res, overlap = [], {}
    for key, grp in gdf.groupby(a.by, sort=True):
        s = float(_area(grp, a.area_method).sum())
        import geopandas as gpd
        u = float(_area(gpd.GeoDataFrame(geometry=[_union(grp)], crs=grp.crs), a.area_method)[0])
        overlap[str(key)] = (s - u) / unit
        res.append({a.by: key, "area": (u if a.overlaps == "union" else s) / unit})
    out = pd.DataFrame(res, columns=[a.by, "area"])
    rep["rows"] = rows
    rep["area"] = {"unit": a.area_unit, "m2_per_unit": unit, "method": a.area_method, "overlaps": a.overlaps,
                   "crs": str(crs)}
    rep["overlap_area"] = overlap
    if a.area_method == "projected":
        rep["area"]["scale"] = scale_at_centre(gdf, crs) if len(gdf) else None
    return out


def cmd_coverage(a, rep):
    import geopandas as gpd
    import pandas as pd
    zones, cover = read_layer(a.zones, None), read_layer(a.cover, None)
    crs = work_crs([zones], a.work_crs)
    _unique_ids(zones, a.zone_id, "zones")
    zones = check_geometries(zones.to_crs(crs), "zones", a.invalid, rep)
    cover = check_geometries(cover.to_crs(crs), "cover", a.invalid, rep, _kind(cover))
    d = _length(a.buffer, a.distance_unit)
    buffers = cover.geometry.buffer(d, quad_segs=a.quad_segs) if d > 0 else cover.geometry
    u = _union(gpd.GeoDataFrame(geometry=buffers, crs=crs))
    za = _area(zones, a.area_method)
    inter = gpd.GeoDataFrame(geometry=zones.geometry.intersection(u), crs=crs)
    ca = _area(inter, a.area_method)
    out = pd.DataFrame({a.zone_id: zones[a.zone_id], "zone_area_m2": za, "covered_m2": ca,
                        "pct_covered": [100 * c / z if z > 0 else float("nan") for c, z in zip(ca, za)]})
    rep["cover"] = {"path": a.cover, "features": len(cover), "buffer": a.buffer, "unit": a.distance_unit,
                    "metres": d, "quad_segs": a.quad_segs,
                    "sum_of_buffers_m2": float(_area(gpd.GeoDataFrame(geometry=buffers, crs=crs),
                                                     a.area_method).sum()),
                    "union_m2": float(_area(gpd.GeoDataFrame(geometry=[u], crs=crs), a.area_method)[0]),
                    "rule": "the union of the buffered cover features, so overlaps count once; cover outside a zone "
                            "counts when its buffer reaches into the zone"}
    rep["area"] = {"method": a.area_method, "work_crs": crs.to_string(), "scale": scale_at_centre(zones, crs)}
    return out


# The command line

def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p, out_help="output (CSV for tables, GPKG for geometries)"):
        p.add_argument("--out", required=True, help=out_help)
        p.add_argument("--report", help="JSON report (default OUT.report.json)")
        p.add_argument("--work-crs",
                       help="projected CRS in metres for distances and areas (default: the first input's)")
        p.add_argument("--invalid", choices=("stop", "make-valid"), default="stop",
                       help="invalid geometries stop the run (default) or are repaired and recorded")
        p.add_argument("--layer", help="layer of a multi-layer file (first input)")
        return p

    p = common(sub.add_parser("count-points", help="points per zone; every zone a row, every point accounted for"))
    p.add_argument("zones")
    p.add_argument("points")
    p.add_argument("--zone-id", required=True)
    p.add_argument("--predicate", required=True, choices=sorted(PREDICATES),
                   help="contains: interior only; covers: interior or boundary")
    p.add_argument("--multiple", choices=("stop", "first-by-zone-id", "count-in-each"), default="stop",
                   help="a point in several zones: stop (default), the zone with the smallest id, or every zone")
    p.add_argument("--point-id", help="a column that identifies a point record (to find duplicates)")
    p.add_argument("--duplicate-ids", choices=("stop", "keep-first", "keep-all"), default="stop")
    p.add_argument("--where", help="DuckDB SQL condition on the point attributes, such as \"dateclosed is null\"")
    p.add_argument("--region", help="polygons outside which points are not counted (reported as outside_region)")
    p.add_argument("--remainder-label", help="a row for points in --region but in no zone")
    p.add_argument("--count-name", default="count")
    p.add_argument("--zones-layer")
    p.add_argument("--points-layer")
    p = common(sub.add_parser("clip", help="the parts of INPUT inside MASK"))
    p.add_argument("input")
    p.add_argument("mask")
    p = common(sub.add_parser("intersect", help="pieces where A and B overlap, attributes of both"))
    p.add_argument("a")
    p.add_argument("b")
    p = common(sub.add_parser("dissolve", help="one geometry per value of --by"))
    p.add_argument("input")
    p.add_argument("--by", required=True)
    p = common(sub.add_parser("buffer", help="buffer by a distance in an explicit unit"))
    p.add_argument("input")
    p.add_argument("--distance", type=float, required=True)
    p.add_argument("--distance-unit", required=True, choices=sorted(LENGTH_UNITS))
    p.add_argument("--dissolve", action="store_true", help="one geometry: the union of the buffers")
    p.add_argument("--quad-segs", type=int, default=64, help="segments per quarter circle (64: area within 0.01%%)")
    p = common(sub.add_parser("distance", help="shortest distance from each A feature to any B feature"))
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--a-id", required=True)
    p.add_argument("--distance-unit", required=True, choices=sorted(LENGTH_UNITS))
    p = common(sub.add_parser("select", help="A features inside a polygon layer and/or near another layer"))
    p.add_argument("a")
    p.add_argument("--a-id", required=True)
    p.add_argument("--inside")
    p.add_argument("--inside-by", choices=("centroid", "representative_point", "within", "intersects"),
                   default="within", help="which part of A must be inside: its centroid, a point surely on it, all of "
                                          "it (within) or any of it (intersects)")
    p.add_argument("--near")
    p.add_argument("--within-distance", type=float)
    p.add_argument("--distance-unit", choices=sorted(LENGTH_UNITS))
    p = common(sub.add_parser("area-by", help="area per attribute value, optionally inside a mask"))
    p.add_argument("input")
    p.add_argument("--by", required=True)
    p.add_argument("--clip")
    p.add_argument("--area-unit", required=True, choices=sorted(AREA_UNITS))
    p.add_argument("--area-method", required=True, choices=("projected", "ellipsoidal"))
    p.add_argument("--overlaps", required=True, choices=("union", "sum"),
                   help="union: overlapping polygons of one value count once; sum: every polygon counts")
    p = common(sub.add_parser("coverage", help="share of each zone within a distance of a cover layer"))
    p.add_argument("zones")
    p.add_argument("cover")
    p.add_argument("--zone-id", required=True)
    p.add_argument("--buffer", type=float, required=True)
    p.add_argument("--distance-unit", required=True, choices=sorted(LENGTH_UNITS))
    p.add_argument("--area-method", required=True, choices=("projected", "ellipsoidal"))
    p.add_argument("--quad-segs", type=int, default=64)
    return ap


COMMANDS = {"count-points": cmd_count_points, "clip": cmd_clip, "intersect": cmd_intersect, "dissolve": cmd_dissolve,
            "buffer": cmd_buffer, "distance": cmd_distance, "select": cmd_select, "area-by": cmd_area_by,
            "coverage": cmd_coverage}


def _versions():
    import geopandas
    import pyproj
    import shapely
    return {"python": sys.version.split()[0], "geopandas": geopandas.__version__, "shapely": shapely.__version__,
            "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str}


def _write(out, path):
    tmp = Path(str(path) + ".partial" + Path(path).suffix)
    try:
        if hasattr(out, "geometry") and getattr(out, "crs", None) is not None:
            out.to_file(tmp, driver="GPKG" if str(path).endswith(".gpkg") else "GeoJSON")
        else:
            out.to_csv(tmp, index=False, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def main(argv=None):
    a = build_parser().parse_args(argv)
    out = Path(a.out)
    rep_path = Path(a.report) if a.report else Path(str(out) + ".report.json")
    there = [str(p) for p in (out, rep_path) if p.exists()]
    if there:
        print(f"refused: {there} exist; choose new output paths (nothing was written)", file=sys.stderr)
        return 1
    rep = {"command": a.command, "args": {k: v for k, v in vars(a).items() if k != "command"}, "status": "ok",
           "errors": [], "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    try:
        rep["versions"] = _versions()
        res = COMMANDS[a.command](a, rep)
        _write(res, out)
        rep["output"] = {"path": str(out), "rows": len(res)}
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure must look like a failure, with its reason
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    rep_path.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    else:
        print(json.dumps({"status": "ok", "output": str(out), "rows": rep["output"]["rows"]}))
    return code


if __name__ == "__main__":
    sys.exit(main())
