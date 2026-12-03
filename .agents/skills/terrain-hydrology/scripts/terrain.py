"""Basic terrain analysis of a DEM: diagnose the grid, reproject it explicitly, slope, aspect, steep share by zone,
and hypsometry (area by elevation band).

    uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio python terrain.py COMMAND ...

Commands:
    diagnose DEM --z-unit m|ft|us_survey_ft --out REPORT.json
        CRS kind and horizontal unit, pixel size in metres, elevation range, NoData, and findings: what would go wrong
        (degrees used as metres, feet as metres, a distorting projection) and what to do.
    prepare DEM --dst-crs EPSG:.. --resolution M --resampling bilinear|cubic|nearest --out DEM_UTM.tif
        Reproject (a geographic DEM, or one in feet) to a projected CRS in metres. The resampling has no default:
        bilinear or cubic for elevation; nearest leaves steps that raise the slope.
    slope DEM --unit degree|percent --z-unit U --out SLOPE.tif
    aspect DEM --z-unit U --out ASPECT.tif
    zonal DEM ZONES --zone-id COL --z-unit U --threshold T --threshold-unit degree|percent --comparison gt|ge --out CSV
        Per zone: cells whose centre is inside, cells with and without a slope, steep cells (slope > or >= T in the
        unit given), their share and area, and the elevation's min, mean and max.
    hypsometry DEM --z-unit U --band-width W [--band-origin 0] [--mask MASK.tif | --zones Z --zone-id COL] --out CSV
        Area by elevation band [origin + k W, origin + (k + 1) W), every band from the lowest to the highest.

Slope and aspect use Horn's (1981) 3 x 3 finite differences, the same as gdaldem's default:
    dz/dx = ((c + 2f + i) - (a + 2d + g)) / (8 dx),  dz/dy = ((a + 2b + c) - (g + 2h + i)) / (8 dy)   (y north)
    slope = atan(sqrt(dz/dx^2 + dz/dy^2)) in degrees, or 100 tan(slope) in percent: 30 degrees is 57.7 %, and
    30 % is 16.7 degrees. Aspect is the downhill direction in degrees clockwise from north (0 north, 90 east);
    flat cells get -1. A cell gets no slope (NaN) when it is NoData, on the raster's border, or next to NoData.

The horizontal grid must be a projected CRS in metres, not rotated, whose areal scale over the raster stays within
--max-scale-error of 1; anything else stops with what to do (prepare). Elevations are converted to metres by
--z-unit, which has no default. Zones use the pixel-centre rule (GDAL rasterize, all_touched false). Every command
writes a JSON report (--report, default OUT.report.json) with the inputs, the choices, the counts and the versions.
Exit status 0 when written, 1 on a refusal. Existing outputs are never overwritten. The DEM is read whole.
"""
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

Z_UNITS = {"m": 1.0, "ft": 0.3048, "us_survey_ft": 1200 / 3937}
FLAT_ASPECT = -1.0


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def to_degrees(value, unit):
    """A slope given in degree or percent, in degrees."""
    return float(value) if unit == "degree" else math.degrees(math.atan(float(value) / 100))


def read_dem(path):
    import rasterio
    with rasterio.open(path) as d:
        z = d.read(1).astype(np.float64)
        valid = np.ones(z.shape, bool) if d.nodata is None else ~np.isclose(z, d.nodata) if not \
            math.isnan(d.nodata) else ~np.isnan(z)
        valid &= np.isfinite(z)
        return z, valid, d.profile, d.crs, d.transform


def grid_problems(crs, transform, shape, max_scale_error):
    """Reasons the grid cannot carry metric slopes and areas, and the worst areal scale departure."""
    from pyproj import CRS, Proj, Transformer
    if crs is None:
        return ["the DEM has no CRS: set it from the source's metadata"], None
    c = CRS.from_user_input(crs)
    if c.is_geographic:
        return [f"the DEM is in a geographic CRS ({c.name}): its cells are in degrees, not metres. Reproject it first: "
                "terrain.py prepare DEM --dst-crs <a UTM zone or national grid> --resolution <m> --resampling "
                "bilinear"], None
    ax = c.axis_info[0] if c.axis_info else None
    if ax is None or not math.isclose(ax.unit_conversion_factor, 1.0):
        return [f"the DEM's horizontal unit is {ax.unit_name if ax else 'unknown'}, not the metre: reproject with "
                "terrain.py prepare"], None
    if transform.b != 0 or transform.d != 0:
        return ["the DEM's grid is rotated: resample it to a north-up grid"], None
    h, w = shape
    to_ll = Transformer.from_crs(c, c.geodetic_crs, always_xy=True)
    proj, worst = Proj(c), 0.0
    for r in (0.5, h / 2, h - 0.5):
        for col in (0.5, w / 2, w - 0.5):
            lon, lat = to_ll.transform(*(transform @ (col, r)))
            worst = max(worst, abs(proj.get_factors(lon, lat).areal_scale - 1))
    if worst > max_scale_error:
        return [f"the CRS's areal scale departs from 1 by up to {worst:.3f} over the DEM (limit {max_scale_error}): "
                "horizontal distances and areas would be off. Reproject to a local projected CRS"], worst
    return [], worst


def horn(z, valid, dx, dy):
    """Gradients (east, north) by Horn's method, and the cell classes: with_slope, edge, next_to_nodata."""
    h, w = z.shape
    zz = np.where(valid, z, np.nan)
    p = np.pad(zz, 1, constant_values=np.nan)
    a, b, c = p[:-2, :-2], p[:-2, 1:-1], p[:-2, 2:]
    d, f = p[1:-1, :-2], p[1:-1, 2:]
    g, hh, i = p[2:, :-2], p[2:, 1:-1], p[2:, 2:]
    gx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * dx)
    gy = ((a + 2 * b + c) - (g + 2 * hh + i)) / (8 * dy)
    border = np.zeros((h, w), bool)
    border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
    win_ok = np.isfinite(gx) & np.isfinite(gy)
    cls = {"nodata": ~valid, "edge": valid & border, "next_to_nodata": valid & ~border & ~win_ok,
           "with_slope": valid & ~border & win_ok}
    gx[~cls["with_slope"]] = np.nan
    gy[~cls["with_slope"]] = np.nan
    return gx, gy, cls


def slope_of(z, valid, transform, z_unit):
    dx, dy = abs(transform.a), abs(transform.e)
    gx, gy, cls = horn(z * Z_UNITS[z_unit], valid, dx, dy)
    return np.degrees(np.arctan(np.hypot(gx, gy))), gx, gy, cls


def _counts(cls):
    c = {k: int(v.sum()) for k, v in cls.items()}
    c["total"] = int(next(iter(cls.values())).size)
    if c["total"] != sum(v for k, v in c.items() if k != "total"):
        raise Refused([f"cell accounting failed: {c}"])
    return c


def _write_raster(path, arr, profile, nodata=np.nan, dtype="float32", tags=None):
    import rasterio
    prof = {k: profile[k] for k in ("crs", "transform", "width", "height")}
    tmp = Path(str(path) + ".partial.tif")
    try:
        with rasterio.open(tmp, "w", driver="GTiff", count=1, dtype=dtype, nodata=nodata, compress="deflate",
                           **prof) as d:
            d.write(arr.astype(dtype), 1)
            if tags:
                d.update_tags(**tags)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _checked(a, rep):
    z, valid, prof, crs, transform = read_dem(a.dem)
    problems, worst = grid_problems(crs, transform, z.shape, a.max_scale_error)
    if problems:
        raise Refused(problems)
    rep["grid"] = {"crs": crs.to_string(), "pixel_m": [abs(transform.a), abs(transform.e)], "shape": list(z.shape),
                   "max_areal_scale_departure": worst}
    rep["z_unit"] = {"unit": a.z_unit, "metres_per_unit": Z_UNITS[a.z_unit]}
    return z, valid, prof, transform


# Commands

def cmd_diagnose(a, rep):
    from pyproj import CRS, Geod
    z, valid, prof, crs, transform = read_dem(a.dem)
    findings = []
    out = {"crs": None, "pixel_size_crs_units": [abs(transform.a), abs(transform.e)], "shape": list(z.shape)}
    if crs is None:
        findings.append("no CRS: set it from the source's metadata before anything else")
    else:
        c = CRS.from_user_input(crs)
        unit = c.axis_info[0].unit_name if c.axis_info else "unknown"
        out["crs"] = {"name": c.name, "kind": "geographic" if c.is_geographic else "projected" if c.is_projected
                      else "other", "horizontal_unit": unit}
        cx, cy = transform @ (z.shape[1] / 2, z.shape[0] / 2)
        if c.is_geographic:
            geod = Geod(ellps="GRS80")
            ew = geod.inv(cx, cy, cx + abs(transform.a), cy)[2]
            ns = geod.inv(cx, cy, cx, cy + abs(transform.e))[2]
            out["pixel_size_m"] = {"east_west": ew, "north_south": ns, "at": [cx, cy]}
            out["degree_as_metre_factor"] = ns / abs(transform.e) / 1.0
            findings.append(f"geographic grid: a cell is {ew:.1f} m east-west and {ns:.1f} m north-south here, not "
                            f"{abs(transform.a):.2e}. Using degrees as metres would make every gradient "
                            f"{out['degree_as_metre_factor']:.0f} times too steep (slopes near 90 degrees); "
                            "reproject first with terrain.py prepare (bilinear)")
        else:
            f = c.axis_info[0].unit_conversion_factor
            out["pixel_size_m"] = {"east_west": abs(transform.a) * f, "north_south": abs(transform.e) * f}
            if not math.isclose(f, 1.0):
                findings.append(f"horizontal unit {unit} ({f} m): reproject to metres with terrain.py prepare")
            probs, worst = grid_problems(crs, transform, z.shape, a.max_scale_error)
            out["max_areal_scale_departure"] = worst
            findings += [p for p in probs if "scale" in p]
    zv = z[valid] * Z_UNITS[a.z_unit]
    out["elevation_m"] = {"min": float(zv.min()) if zv.size else None, "max": float(zv.max()) if zv.size else None,
                          "mean": float(zv.mean()) if zv.size else None}
    out["cells"] = {"total": int(z.size), "nodata": int((~valid).sum()), "nodata_share": float((~valid).mean())}
    if zv.size and (zv.max() > 9000 or zv.min() < -500):
        findings.append(f"elevations {zv.min():.0f} to {zv.max():.0f} m with --z-unit {a.z_unit}: outside the range "
                        "of the Earth's land in metres. Check the vertical unit (feet? centimetres?) and a scale tag")
    if out["cells"]["nodata_share"] > 0:
        findings.append(f"{out['cells']['nodata']} NoData cells: cells next to them get no slope; zones that reach "
                        "them lose cells")
    tags = (prof.get("scale"), prof.get("offset"))
    out["vertical_scale_and_offset_tags"] = tags
    out["findings"] = findings
    out["checklist"] = ["horizontal unit (degree, foot, metre) and the CRS", "vertical unit (--z-unit)",
                        "pixel size in metres against the intended resolution", "resampling used to get here "
                        "(nearest makes steps)", "projection distortion (areal scale)", "NoData and border cells",
                        "zone membership rule (pixel centre)", "slope unit (degree or percent) of the threshold"]
    rep.update(out)
    return None


def cmd_prepare(a, rep):
    import rasterio
    from rasterio.warp import Resampling, calculate_default_transform, reproject
    from pyproj import CRS
    if CRS.from_user_input(a.dst_crs).is_geographic:
        raise Refused(["--dst-crs must be projected in metres"])
    with rasterio.open(a.dem) as s:
        t, w, h = calculate_default_transform(s.crs, a.dst_crs, s.width, s.height, *s.bounds, resolution=a.resolution)
        src = s.read(1).astype("float32")
        nd = s.nodata
        dst = np.full((h, w), np.nan, "float32")
        reproject(src, dst, src_transform=s.transform, src_crs=s.crs, dst_transform=t, dst_crs=a.dst_crs,
                  resampling=getattr(Resampling, a.resampling), src_nodata=nd, dst_nodata=np.nan)
        rep["source"] = {"crs": s.crs.to_string(), "pixel": [abs(s.transform.a), abs(s.transform.e)],
                         "shape": [s.height, s.width]}
    problems, worst = grid_problems(CRS.from_user_input(a.dst_crs), t, (h, w), a.max_scale_error)
    if problems:
        raise Refused(problems)
    _write_raster(a.out, dst, {"crs": a.dst_crs, "transform": t, "width": w, "height": h},
                  tags={"PREPARED": f"reprojected from {rep['source']['crs']} with {a.resampling} at {a.resolution} m"})
    rep["prepared"] = {"crs": a.dst_crs, "resolution_m": a.resolution, "resampling": a.resampling, "shape": [h, w],
                       "max_areal_scale_departure": worst, "valid_cells": int(np.isfinite(dst).sum())}
    return None


def cmd_slope(a, rep):
    z, valid, prof, transform = _checked(a, rep)
    s, _, _, cls = slope_of(z, valid, transform, a.z_unit)
    out = s if a.unit == "degree" else 100 * np.tan(np.radians(s))
    _write_raster(a.out, out, prof, tags={"SLOPE_UNIT": a.unit, "METHOD": "Horn 1981"})
    rep["slope"] = {"unit": a.unit, "method": "Horn (1981) 3 x 3", "min": float(np.nanmin(out)) if np.isfinite(
        out).any() else None, "max": float(np.nanmax(out)) if np.isfinite(out).any() else None}
    rep["cells"] = _counts(cls)
    return None


def cmd_aspect(a, rep):
    z, valid, prof, transform = _checked(a, rep)
    _, gx, gy, cls = slope_of(z, valid, transform, a.z_unit)
    asp = (np.degrees(np.arctan2(-gx, -gy)) + 360) % 360
    flat = cls["with_slope"] & (gx == 0) & (gy == 0)
    asp[flat] = FLAT_ASPECT
    _write_raster(a.out, asp, prof, tags={"ASPECT": "downhill, degrees clockwise from north; -1 flat"})
    rep["aspect"] = {"definition": "downhill direction, degrees clockwise from north (0 N, 90 E); flat -1",
                     "flat_cells": int(flat.sum())}
    rep["cells"] = _counts(cls)
    return None


def _zones(a, crs, transform, shape):
    import geopandas as gpd
    from rasterio.features import geometry_mask
    from shapely.geometry import box
    zs = gpd.read_file(a.zones)
    if zs.crs is None:
        raise Refused([f"{a.zones} has no CRS"])
    if a.zone_id not in zs.columns or zs[a.zone_id].duplicated().any():
        raise Refused([f"the zone id {a.zone_id!r} must be a unique column of the zones"])
    zs = zs.to_crs(crs)
    h, w = shape
    ext = box(*(transform @ (0, h)), *(transform @ (w, 0)))
    for zid, g in zip(zs[a.zone_id], zs.geometry):
        inside = geometry_mask([g], out_shape=shape, transform=transform, invert=True, all_touched=False) \
            if g.intersects(ext) else np.zeros(shape, bool)
        yield zid, g, inside, (g.intersection(ext).area / g.area if g.area > 0 else float("nan"))


def cmd_zonal(a, rep):
    import pandas as pd
    z, valid, prof, transform = _checked(a, rep)
    s, _, _, cls = slope_of(z, valid, transform, a.z_unit)
    t = to_degrees(a.threshold, a.threshold_unit)
    steep = (s > t) if a.comparison == "gt" else (s >= t)
    cell = abs(transform.a * transform.e)
    rows, zrep = [], {}
    for zid, g, inside, share in _zones(a, prof["crs"], transform, z.shape):
        n_in = int(inside.sum())
        has = inside & cls["with_slope"]
        n_s, n_st = int(has.sum()), int((has & steep).sum())
        zv = z[inside & valid] * Z_UNITS[a.z_unit]
        rows.append({a.zone_id: zid, "cells_in_zone": n_in, "cells_with_slope": n_s,
                     "cells_without_slope": n_in - n_s, "steep_cells": n_st,
                     "pct_steep": 100 * n_st / n_s if n_s else float("nan"), "steep_area_m2": n_st * cell,
                     "elev_min_m": float(zv.min()) if zv.size else float("nan"),
                     "elev_mean_m": float(zv.mean()) if zv.size else float("nan"),
                     "elev_max_m": float(zv.max()) if zv.size else float("nan")})
        zrep[str(zid)] = {"share_of_zone_on_the_dem": share, "nodata_cells": int((inside & ~valid).sum())}
    rep["threshold"] = {"value": a.threshold, "unit": a.threshold_unit, "degrees": t, "comparison": a.comparison,
                        "rule": f"slope {'>' if a.comparison == 'gt' else '>='} {t:.4f} degrees"}
    rep["zones"] = zrep
    rep["rule"] = {"membership": "pixel centre inside the zone (GDAL rasterize, all_touched false)",
                   "share": "steep cells / cells with a slope in the zone; cells without a slope are counted apart",
                   "cell_area_m2": cell}
    rep["cells"] = _counts(cls)
    return pd.DataFrame(rows)


def cmd_hypsometry(a, rep):
    import pandas as pd
    z, valid, prof, transform = _checked(a, rep)
    zm = z * Z_UNITS[a.z_unit]
    cell = abs(transform.a * transform.e)
    sets = []
    if a.mask:
        import rasterio
        with rasterio.open(a.mask) as m:
            if (m.crs, m.transform, m.shape) != (prof["crs"], transform, z.shape):
                raise Refused(["the mask must be on the DEM's grid (CRS, transform, shape)"])
            sets.append((None, (m.read(1) == 1) & valid))
    elif a.zones:
        for zid, _, inside, _ in _zones(a, prof["crs"], transform, z.shape):
            sets.append((zid, inside & valid))
    else:
        sets.append((None, valid))
    rows = []
    for zid, sel in sets:
        v = zm[sel]
        if not v.size:
            continue
        k = np.floor((v - a.band_origin) / a.band_width).astype(np.int64)
        lo, hi = int(k.min()), int(k.max())
        cnt = np.bincount(k - lo, minlength=hi - lo + 1)
        for j, c in enumerate(cnt):
            b0 = a.band_origin + (lo + j) * a.band_width
            rows.append({**({a.zone_id: zid} if zid is not None else {}), "band_min_m": b0,
                         "band_max_m": b0 + a.band_width, "cells": int(c), "area_m2": int(c) * cell,
                         "pct_area": 100 * int(c) / v.size})
        if int(cnt.sum()) != v.size:
            raise Refused(["hypsometry accounting failed"])
    rep["bands"] = {"width_m": a.band_width, "origin_m": a.band_origin, "rule": "[min, max): a cell at a band's upper "
                    "edge belongs to the next band", "cell_area_m2": cell}
    return pd.DataFrame(rows)


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p, needs_z=True):
        p.add_argument("dem")
        if needs_z:
            p.add_argument("--z-unit", required=True, choices=sorted(Z_UNITS), help="unit of the elevations")
        p.add_argument("--out", required=True)
        p.add_argument("--report", help="JSON report (default OUT.report.json)")
        p.add_argument("--max-scale-error", type=float, default=0.02,
                       help="largest allowed departure of the projection's areal scale from 1")
        return p

    common(sub.add_parser("diagnose", help="what the grid and the elevations are, and what would go wrong"))
    p = common(sub.add_parser("prepare", help="reproject to a projected CRS in metres"), needs_z=False)
    p.add_argument("--dst-crs", required=True)
    p.add_argument("--resolution", type=float, required=True, help="cell size in metres")
    p.add_argument("--resampling", required=True, choices=("bilinear", "cubic", "nearest"))
    p = common(sub.add_parser("slope", help="slope in degrees or percent (Horn)"))
    p.add_argument("--unit", required=True, choices=("degree", "percent"))
    common(sub.add_parser("aspect", help="downhill direction, degrees clockwise from north"))
    p = common(sub.add_parser("zonal", help="steep share and elevation by zone (pixel centre)"))
    p.add_argument("zones")
    p.add_argument("--zone-id", required=True)
    p.add_argument("--threshold", type=float, required=True)
    p.add_argument("--threshold-unit", required=True, choices=("degree", "percent"))
    p.add_argument("--comparison", required=True, choices=("gt", "ge"), help="gt: steeper than; ge: at least")
    p = common(sub.add_parser("hypsometry", help="area by elevation band"))
    p.add_argument("--band-width", type=float, required=True, help="metres")
    p.add_argument("--band-origin", type=float, default=0.0, help="a band edge, in metres (default 0)")
    p.add_argument("--mask", help="a raster on the DEM's grid: cells equal to 1 are inside")
    p.add_argument("--zones")
    p.add_argument("--zone-id")
    return ap


COMMANDS = {"diagnose": cmd_diagnose, "prepare": cmd_prepare, "slope": cmd_slope, "aspect": cmd_aspect,
            "zonal": cmd_zonal, "hypsometry": cmd_hypsometry}


def main(argv=None):
    a = build_parser().parse_args(argv)
    out = Path(a.out)
    rp = Path(a.report) if a.report else (out if a.command == "diagnose" else Path(str(out) + ".report.json"))
    if out.exists() or (rp != out and rp.exists()):
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    import pyproj
    import rasterio
    rep = {"command": a.command, "args": {k: v for k, v in vars(a).items() if k != "command"}, "status": "ok",
           "errors": [], "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__,
                        "gdal": rasterio.__gdal_version__, "pyproj": pyproj.__version__}}
    try:
        res = COMMANDS[a.command](a, rep)
        if res is not None:
            tmp = Path(str(out) + ".partial")
            res.to_csv(tmp, index=False, encoding="utf-8")
            os.replace(tmp, out)
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    rp.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
