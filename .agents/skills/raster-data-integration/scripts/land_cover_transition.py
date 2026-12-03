"""Transitions between two categorical land-cover rasters on one grid: a matrix of pixels and areas, groups of
classes, zones, and the checks that make the two dates comparable.

    uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas \
        python land_cover_transition.py BEFORE.tif AFTER.tif --before-scheme S1.json --after-scheme S2.json \
        --area-unit acre [--crosswalk CW.csv | --same-classes-rationale TEXT] [--group NAME=c1,c2 ...] \
        [--from-group NAME --to-group NAME] [--zones Z.gpkg --zone-id COL] --out-dir NEW_DIR

A scheme file (JSON) names the classification (name, version) and its classes {"code": "label"}. The two dates must
use one scheme (the same name and version and codes); otherwise give --crosswalk (CSV: side before|after, code,
common), which maps both onto common classes, or, for the same name with another version, --same-classes-rationale
(why the classes mean the same; recorded). Nothing is assumed equal by its name alone.

Checks before counting: the same CRS, transform (origin and resolution) and size (no resampling is done: classes
must never be averaged or interpolated), an integer data type, and every value either NoData or a code of its
scheme (a code outside it, such as 31 between 21 and 41, is a sign of interpolation). Pixels are classed as valid on
both dates, NoData before only, after only, or both; total = the four.

Areas: a projected CRS in metres uses the cell area (the report records the areal scale of the projection at the
centre); a geographic CRS uses each row's cell area on the WGS 84 ellipsoid. Units: m2, km2, ha, acre
(international), us_survey_acre, sq_mi. Zones (polygons, with --zone-id) take the pixels whose centres are inside.

Outputs in NEW_DIR (created; an existing one is refused): matrix_pixels.csv and matrix_area.csv (rows before,
columns after, the codes or common classes), transitions.csv (long: [zone,] from, to, pixels, area), with --group
matrix_groups_pixels.csv and matrix_groups_area.csv, and transition.json (the grid, the schemes, the pixel
accounting, the margins of each date over the pixels valid on both, the selected transition, zones, versions).
The matrix's row sums equal the before date's class counts and its column sums the after date's (checked). Exit
status 0 when written, 1 on a refusal.
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

import numpy as np

AREA_UNITS = {"m2": 1.0, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "us_survey_acre": 43560 * (1200 / 3937) ** 2,
              "sq_mi": 1609.344 ** 2}


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def read(path):
    import rasterio
    with rasterio.open(path) as d:
        return d.read(1), d.nodata, d.crs, d.transform, d.dtypes[0]


def cell_areas(crs, transform, shape):
    """Area of each row's cells in m2 (a column vector broadcastable to the grid), and how it was measured."""
    from pyproj import CRS, Geod, Proj, Transformer
    c = CRS.from_user_input(crs)
    h, w = shape
    if c.is_geographic:
        g = Geod(ellps="WGS84")
        dx, dy = transform.a, transform.e
        areas = []
        for r in range(h):
            lon0, lat0 = transform @ (0, r)
            la1 = lat0 + dy
            areas.append(abs(g.polygon_area_perimeter([lon0, lon0 + dx, lon0 + dx, lon0], [la1, la1, lat0, lat0])[0]))
        return np.array(areas)[:, None], {"method": "ellipsoidal (per row)", "ellipsoid": "WGS84"}
    unit = c.axis_info[0].unit_name if c.axis_info else ""
    if unit.lower() not in ("metre", "meter", "m"):
        raise Refused([f"the CRS unit is {unit}: areas need metres or a geographic CRS"])
    cx, cy = transform @ (w / 2, h / 2)
    lon, lat = Transformer.from_crs(c, c.geodetic_crs, always_xy=True).transform(cx, cy)
    scale = Proj(c).get_factors(lon, lat).areal_scale
    return np.full((h, 1), abs(transform.a * transform.e)), {"method": "projected cell area",
                                                             "areal_scale_at_centre": scale}


def load_scheme(path):
    s = json.loads(Path(path).read_text(encoding="utf-8"))
    if not (s.get("name") and s.get("version") and isinstance(s.get("classes"), dict) and s["classes"]):
        raise Refused([f"{path}: a scheme needs name, version and classes {{code: label}}"])
    return s


def mapping(a, rep):
    """Code -> class key for each side: the codes themselves, or the crosswalk's common classes."""
    sb, sa = load_scheme(a.before_scheme), load_scheme(a.after_scheme)
    rep["schemes"] = {"before": {k: sb[k] for k in ("name", "version")}, "after": {k: sa[k] for k in ("name",
                                                                                                    "version")}}
    if a.crosswalk:
        import pandas as pd
        cw = pd.read_csv(a.crosswalk, dtype={"code": str})
        out = {}
        for side, s in (("before", sb), ("after", sa)):
            sub = cw[cw["side"] == side]
            m = dict(zip(sub["code"], sub["common"]))
            if len(m) != len(sub):
                raise Refused([f"the crosswalk lists a {side} code twice"])
            missing = sorted(set(s["classes"]) - set(m))
            extra = sorted(set(m) - set(s["classes"]))
            if missing or extra:
                raise Refused([f"the crosswalk must map every {side} code of its scheme ({missing} missing, {extra} "
                               "not in the scheme)"])
            out[side] = m
        rep["schemes"]["crosswalk"] = {"path": a.crosswalk, "common_classes": sorted(set(cw["common"]))}
        return out, sb, sa
    if sb["name"] != sa["name"] or set(sb["classes"]) != set(sa["classes"]):
        raise Refused([f"the schemes differ ({sb['name']} {sb['version']} and {sa['name']} {sa['version']}): give a "
                       "--crosswalk to common classes; codes are not compared by their numbers alone"])
    if sb["version"] != sa["version"]:
        if not a.same_classes_rationale:
            raise Refused([f"the scheme versions differ ({sb['version']} and {sa['version']}): a change of the "
                           "producer's method can look like a change of the land. Give --same-classes-rationale (with "
                           "its source) or a --crosswalk"])
        rep["schemes"]["rationale"] = a.same_classes_rationale
    ident = {k: k for k in sb["classes"]}
    return {"before": ident, "after": ident}, sb, sa


def run(a, out_dir, rep):
    import pandas as pd
    b, nb, cb, tb, db = read(a.before)
    f, na, ca, ta, da = read(a.after)
    problems = []
    if cb != ca or tb != ta or b.shape != f.shape:
        problems.append(f"the grids differ (CRS {cb} and {ca}, transform {tuple(tb)[:6]} and {tuple(ta)[:6]}, size "
                        f"{b.shape} and {f.shape}): resample one categorical raster onto the other's grid with nearest "
                        "neighbour first, deliberately, and record it; this script does not resample")
    for name, d in (("before", db), ("after", da)):
        if not np.issubdtype(np.dtype(d), np.integer):
            problems.append(f"the {name} raster is {d}, not an integer type: class codes may have been interpolated")
    if problems:
        raise Refused(problems)
    maps, sb, sa = mapping(a, rep)
    vb = (b != nb) if nb is not None else np.ones(b.shape, bool)
    va = (f != na) if na is not None else np.ones(f.shape, bool)
    for name, arr, valid, s in (("before", b, vb, sb), ("after", f, va, sa)):
        codes = set(map(str, np.unique(arr[valid]).tolist()))
        unknown = sorted(codes - set(s["classes"]), key=lambda x: int(x))
        if unknown:
            raise Refused([f"the {name} raster has codes {unknown[:10]} that its scheme ({s['name']} {s['version']}) "
                           "does not define: resampled or interpolated classes, or another scheme"])
    both = vb & va
    px = {"total": int(b.size), "valid_both": int(both.sum()), "nodata_before_only": int((~vb & va).sum()),
          "nodata_after_only": int((vb & ~va).sum()), "nodata_both": int((~vb & ~va).sum())}
    if px["total"] != px["valid_both"] + px["nodata_before_only"] + px["nodata_after_only"] + px["nodata_both"]:
        raise Refused(["pixel accounting failed"])
    rep["pixels"] = px
    area_rows, area_info = cell_areas(cb, tb, b.shape)
    area = np.broadcast_to(area_rows, b.shape)
    unit = AREA_UNITS[a.area_unit]
    rep["area"] = {**area_info, "unit": a.area_unit, "m2_per_unit": unit}
    rep["grid"] = {"crs": str(cb), "transform": list(tb)[:6], "shape": list(b.shape)}
    kb = np.vectorize(lambda v: maps["before"].get(str(v), ""))(b)
    ka = np.vectorize(lambda v: maps["after"].get(str(v), ""))(f)
    zones = [(None, np.ones(b.shape, bool))]
    if a.zones:
        import geopandas as gpd
        from rasterio.features import geometry_mask
        z = gpd.read_file(a.zones)
        if a.zone_id not in z.columns or z[a.zone_id].duplicated().any():
            raise Refused([f"--zone-id {a.zone_id!r} must be a unique column of the zones"])
        z = z.to_crs(cb)
        zones = [(zid, geometry_mask([g], out_shape=b.shape, transform=tb, invert=True, all_touched=False))
                 for zid, g in zip(z[a.zone_id], z.geometry)]
        rep["zones"] = {}
    rows = []
    for zid, inside in zones:
        sel = both & inside
        df = pd.DataFrame({"from": kb[sel], "to": ka[sel], "area": area[sel]})
        agg = df.groupby(["from", "to"], sort=True).agg(pixels=("area", "size"), area=("area", "sum")).reset_index()
        agg["area"] = agg["area"] / unit
        if zid is not None:
            agg.insert(0, a.zone_id, zid)
            rep["zones"][str(zid)] = {"pixels_inside": int(inside.sum()), "valid_both": int(sel.sum()),
                                      "nodata_before": int((inside & ~vb).sum()),
                                      "nodata_after": int((inside & ~va).sum())}
        rows.append(agg)
    long = pd.concat(rows, ignore_index=True)
    allsel = both if not a.zones else both & np.logical_or.reduce([m for _, m in zones])
    dfa = pd.DataFrame({"from": kb[allsel], "to": ka[allsel], "area": area[allsel] / unit})
    mp = pd.crosstab(dfa["from"], dfa["to"])
    ma = pd.crosstab(dfa["from"], dfa["to"], values=dfa["area"], aggfunc="sum").fillna(0.0)
    mb = pd.Series(kb[allsel]).value_counts().sort_index()
    mf = pd.Series(ka[allsel]).value_counts().sort_index()
    if {str(k): int(v) for k, v in mp.sum(axis=1).items()} != {str(k): int(v) for k, v in mb.items()} or \
            {str(k): int(v) for k, v in mp.sum(axis=0).items()} != {str(k): int(v) for k, v in mf.items()}:
        raise Refused(["the matrix's margins are not the class counts of each date"])
    rep["margins"] = {"before": {str(k): int(v) for k, v in mb.items()}, "after": {str(k): int(v) for k, v in
                                                                                   mf.items()},
                      "rule": "class counts over the pixels valid on both dates (inside the zones, if any)"}
    mp.to_csv(out_dir / "matrix_pixels.csv", encoding="utf-8")
    ma.to_csv(out_dir / "matrix_area.csv", encoding="utf-8")
    long.to_csv(out_dir / "transitions.csv", index=False, encoding="utf-8")
    if a.group:
        groups = {}
        for g in a.group:
            name, _, codes = g.partition("=")
            groups[name] = [c.strip() for c in codes.split(",") if c.strip()]
        keys = set(maps["before"].values()) | set(maps["after"].values())
        seen = {}
        for name, cs in groups.items():
            for c in cs:
                if c not in keys:
                    raise Refused([f"group {name}: {c} is not a class of the schemes (or the crosswalk)"])
                if c in seen:
                    raise Refused([f"class {c} is in groups {seen[c]} and {name}: groups must not overlap"])
                seen[c] = name
        gb = dfa["from"].map(lambda k: seen.get(k, "(other)"))
        ga = dfa["to"].map(lambda k: seen.get(k, "(other)"))
        pd.crosstab(gb, ga).to_csv(out_dir / "matrix_groups_pixels.csv", encoding="utf-8")
        pd.crosstab(gb, ga, values=dfa["area"], aggfunc="sum").fillna(0.0).to_csv(
            out_dir / "matrix_groups_area.csv", encoding="utf-8")
        rep["groups"] = groups
        if a.from_group and a.to_group:
            if a.from_group not in groups or a.to_group not in groups:
                raise Refused(["--from-group and --to-group must name groups given with --group"])
            hit = (gb == a.from_group) & (ga == a.to_group)
            rep["selected"] = {"from": a.from_group, "to": a.to_group, "pixels": int(hit.sum()),
                               "area": float(dfa["area"][hit].sum()), "area_unit": a.area_unit}
    return long


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("--before-scheme", required=True)
    ap.add_argument("--after-scheme", required=True)
    ap.add_argument("--area-unit", required=True, choices=sorted(AREA_UNITS))
    ap.add_argument("--crosswalk", help="CSV: side (before|after), code, common")
    ap.add_argument("--same-classes-rationale", help="why two versions of one scheme have the same classes")
    ap.add_argument("--group", action="append", help="NAME=code1,code2 (repeat); groups must not overlap")
    ap.add_argument("--from-group")
    ap.add_argument("--to-group")
    ap.add_argument("--zones")
    ap.add_argument("--zone-id")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    out = Path(os.path.abspath(a.out_dir))
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        print(f"refused: {out} exists (nothing was written)", file=sys.stderr)
        return 1
    import pandas
    import rasterio
    rep = {"status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__,
                        "gdal": rasterio.__gdal_version__, "pandas": pandas.__version__}}
    try:
        run(a, out, rep)
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    (out / "transition.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
