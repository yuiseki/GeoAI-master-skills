"""Viewshed from one observer on a DEM: which cells within a radius can be seen, with every condition explicit.

    uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with pandas python viewshed.py \
        DEM --observer X Y --observer-crs EPSG:4269 --observer-height-m 1.75 --target-height-m 0 \
        --max-distance-m 10000 --curvature none|earth [--refraction 0.13] --snap highest|none [--snap-radius-m 50] \
        --engine gdal|los --out-dir NEW_DIR

The observer's eye is at the ground elevation of its cell plus --observer-height-m; a target cell is seen when the
line from the eye to its ground plus --target-height-m passes above the terrain. With --snap highest, the observer is
first moved to the highest cell whose centre is within --snap-radius-m of the point given (ties: the nearest);
--snap none keeps the cell that contains the point. --curvature earth lowers the terrain by c d^2 / (2 R) at distance
d (R = 6,371,000 m, c = 1 - --refraction, the refraction coefficient, often 0.13 for visible light); --curvature none
treats the Earth as flat (c = 0).

Engines:
    gdal  gdal_viewshed (GDAL's program, the established implementation; needed on PATH). Its algorithm propagates
          the horizon cell by cell and is not an exact line of sight; its version is recorded.
    los   a line of sight to every cell within the radius, sampled every --los-step-cells cells, the DEM being point
          elevations at cell centres joined bilinearly. Slower; it also marks as unknown the cells whose sightline
          crosses NoData (gdal cannot).

The grid must be projected in metres, north-up, with an areal scale near 1 (as terrain.py checks). Outputs in
NEW_DIR (created; an existing directory is refused): viewshed.tif (uint8: 1 visible, 0 not visible, 254 unknown:
NoData or a sightline through NoData, 255 outside the radius), viewshed.gpkg (the visible area as polygons in the
DEM's CRS), viewshed_area.csv (visible_km2) and viewshed.json (the conditions, the observer before and after the
snap, the counts, the coverage of the circle by the DEM, findings and versions). A DSM (with trees and buildings)
and a DTM (bare ground) give different viewsheds; the report says which was declared (--surface). Exit status 0
when written, 1 on a refusal.
"""
import argparse
import datetime
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import terrain  # noqa: E402

EARTH_R = 6371000.0
VISIBLE, HIDDEN, UNKNOWN, OUTSIDE = 1, 0, 254, 255


class Refused(terrain.Refused):
    pass


def snap_observer(z, valid, transform, x, y, how, radius):
    inv = ~transform
    col, row = inv @ (x, y)
    r, c = int(math.floor(row)), int(math.floor(col))
    if not (0 <= r < z.shape[0] and 0 <= c < z.shape[1]):
        raise Refused([f"the observer ({x:.2f}, {y:.2f}) is outside the DEM"])
    if how == "none":
        if not valid[r, c]:
            raise Refused(["the observer's cell is NoData"])
        return r, c
    res = abs(transform.a)
    k = int(math.ceil(radius / res)) + 1
    best = None
    for rr in range(max(0, r - k), min(z.shape[0], r + k + 1)):
        for cc in range(max(0, c - k), min(z.shape[1], c + k + 1)):
            cx, cy = transform @ (cc + 0.5, rr + 0.5)
            d = math.hypot(cx - x, cy - y)
            if d <= radius and valid[rr, cc]:
                key = (-z[rr, cc], d, rr, cc)
                best = key if best is None or key < best else best
    if best is None:
        raise Refused([f"no valid cell within {radius} m of the observer"])
    return best[2], best[3]


def los(z, valid, r0, c0, eye, h_t, maxd, res, cc, step_cells=0.5, chunk=2_000_000):
    """Exact-in-principle line of sight on the bilinear surface through cell centres."""
    h, w = z.shape
    rr, ccs = np.mgrid[:h, :w]
    d = np.hypot(rr - r0, ccs - c0) * res
    out = np.full((h, w), OUTSIDE, np.uint8)
    inside = d <= maxd
    out[inside] = HIDDEN
    out[~valid & inside] = UNKNOWN
    out[r0, c0] = VISIBLE
    zz = np.where(valid, z, np.nan)
    tgt = np.argwhere(inside & valid)
    tgt = tgt[~((tgt[:, 0] == r0) & (tgt[:, 1] == c0))]
    dist = d[tgt[:, 0], tgt[:, 1]]
    order = np.argsort(dist)
    tgt, dist = tgt[order], dist[order]
    k_all = np.maximum(np.ceil(dist / (step_cells * res)).astype(np.int64), 1)
    i = 0
    while i < len(tgt):
        # the targets are sorted by distance: take as many as fit chunk samples at the chunk's farthest target
        size = (np.arange(len(tgt) - i, dtype=np.int64) + 1) * k_all[i:]
        m = max(1, int(np.searchsorted(size, chunk, side="right")))
        sel, ds = tgt[i:i + m], dist[i:i + m]
        k = int(math.ceil(ds.max() / (step_cells * res)))
        kk = np.maximum(np.ceil(ds / (step_cells * res)).astype(int), 1)
        j = np.arange(1, k)[None, :]
        t = np.minimum(j / kk[:, None], 1.0)          # samples past a target are masked by use
        use = j < kk[:, None]
        pr = r0 + t * (sel[:, 0:1] - r0)
        pc = c0 + t * (sel[:, 1:2] - c0)
        r_lo, c_lo = np.floor(pr).astype(int), np.floor(pc).astype(int)
        fr, fc = pr - r_lo, pc - c_lo
        r_hi, c_hi = np.minimum(r_lo + 1, h - 1), np.minimum(c_lo + 1, w - 1)
        zs = (zz[r_lo, c_lo] * (1 - fr) * (1 - fc) + zz[r_lo, c_hi] * (1 - fr) * fc + zz[r_hi, c_lo] * fr * (1 - fc)
              + zz[r_hi, c_hi] * fr * fc)
        # exact grid points: a zero weight must not let a NaN neighbour in
        zs = np.where((fr == 0) & (fc == 0), zz[r_lo, c_lo], zs)
        s = t * ds[:, None]
        with np.errstate(invalid="ignore", divide="ignore"):
            ang = (zs - cc * s * s / (2 * EARTH_R) - eye) / s
        ang = np.where(use, ang, -np.inf)
        nan = use & np.isnan(ang)
        block = np.nanmax(np.where(nan, -np.inf, ang), axis=1)
        zt = z[sel[:, 0], sel[:, 1]] + h_t - cc * ds * ds / (2 * EARTH_R)
        tang = (zt - eye) / ds
        vis = tang >= block
        unk = vis & nan.any(axis=1)
        out[sel[:, 0], sel[:, 1]] = np.where(unk, UNKNOWN, np.where(vis, VISIBLE, HIDDEN))
        i += m
    return out


def gdal_engine(dem_path, x, y, h_o, h_t, maxd, cc, shape, valid, d_inside, transform):
    exe = shutil.which("gdal_viewshed")
    if exe is None:
        raise Refused(["gdal_viewshed is not on PATH: install GDAL's programs, or use --engine los"])
    import rasterio
    with tempfile.TemporaryDirectory() as td:
        o = Path(td) / "v.tif"
        cmd = [exe, "-ox", repr(x), "-oy", repr(y), "-oz", repr(h_o), "-tz", repr(h_t), "-md", repr(maxd),
               "-cc", repr(cc), "-vv", str(VISIBLE), "-iv", str(HIDDEN), "-ov", str(OUTSIDE), str(dem_path), str(o)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise Refused([f"gdal_viewshed failed: {r.stderr.strip()[-300:]}"])
        with rasterio.open(o) as d:
            part = d.read(1).astype(np.uint8)
            # gdal_viewshed writes the window around the radius: place it on the DEM's grid by its transform
            with rasterio.open(dem_path) as src:
                c_off, r_off = (~src.transform) @ (d.transform.c, d.transform.f)
            if not (math.isclose(d.transform.a, transform.a) and math.isclose(d.transform.e, transform.e)):
                raise Refused(["gdal_viewshed changed the cell size"])
        r_off, c_off = int(round(r_off)), int(round(c_off))
        out = np.full(shape, OUTSIDE, np.uint8)
        h, w = part.shape
        r1, c1 = max(r_off, 0), max(c_off, 0)
        r2, c2 = min(r_off + h, shape[0]), min(c_off + w, shape[1])
        out[r1:r2, c1:c2] = part[r1 - r_off:r2 - r_off, c1 - c_off:c2 - c_off]
    ver = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.strip()
    out[~d_inside] = OUTSIDE
    out[d_inside & ~valid] = UNKNOWN
    return out, {"program": exe, "version": ver, "command": " ".join(cmd[1:-2]) + " DEM OUT"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dem")
    ap.add_argument("--observer", nargs=2, type=float, required=True, metavar=("X", "Y"),
                    help="the point (x y, or longitude latitude in a geographic --observer-crs)")
    ap.add_argument("--observer-crs", required=True, help="CRS of --observer, such as EPSG:4269 or the DEM's")
    ap.add_argument("--observer-height-m", type=float, required=True, help="eye above the ground (m)")
    ap.add_argument("--target-height-m", type=float, required=True, help="target above the ground (m; 0 = ground)")
    ap.add_argument("--max-distance-m", type=float, required=True)
    ap.add_argument("--curvature", required=True, choices=("none", "earth"))
    ap.add_argument("--refraction", type=float, default=0.0, help="refraction coefficient k with --curvature earth")
    ap.add_argument("--snap", required=True, choices=("highest", "none"))
    ap.add_argument("--snap-radius-m", type=float, default=0.0)
    ap.add_argument("--engine", required=True, choices=("gdal", "los"))
    ap.add_argument("--los-step-cells", type=float, default=0.5)
    ap.add_argument("--surface", choices=("dtm", "dsm", "unknown"), default="unknown",
                    help="what the DEM models: bare ground (dtm) or the top of trees and buildings (dsm)")
    ap.add_argument("--z-unit", default="m", choices=sorted(terrain.Z_UNITS))
    ap.add_argument("--max-scale-error", type=float, default=0.02)
    ap.add_argument("--out-dir", required=True, help="a new directory")
    a = ap.parse_args(argv)
    out = Path(os.path.abspath(a.out_dir))
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        print(f"refused: {out} exists (nothing was written)", file=sys.stderr)
        return 1
    import pyproj
    import rasterio
    rep = {"status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__,
                        "gdal": rasterio.__gdal_version__, "pyproj": pyproj.__version__}}
    try:
        if a.snap == "highest" and a.snap_radius_m <= 0:
            raise Refused(["--snap highest needs --snap-radius-m above 0"])
        if a.curvature == "none" and a.refraction:
            raise Refused(["--refraction applies only with --curvature earth"])
        z, valid, prof, crs, transform = terrain.read_dem(a.dem)
        problems, worst = terrain.grid_problems(crs, transform, z.shape, a.max_scale_error)
        if problems:
            raise Refused(problems)
        z = z * terrain.Z_UNITS[a.z_unit]
        x, y = pyproj.Transformer.from_crs(a.observer_crs, crs, always_xy=True).transform(*a.observer)
        r0, c0 = snap_observer(z, valid, transform, x, y, a.snap, a.snap_radius_m)
        ox, oy = transform @ (c0 + 0.5, r0 + 0.5)
        res = abs(transform.a)
        if not math.isclose(res, abs(transform.e)):
            raise Refused(["the cells must be square for the viewshed"])
        cc = (1 - a.refraction) if a.curvature == "earth" else 0.0
        eye = z[r0, c0] + a.observer_height_m
        rr, ccs = np.mgrid[:z.shape[0], :z.shape[1]]
        d_inside = np.hypot(rr - r0, ccs - c0) * res <= a.max_distance_m
        if a.engine == "los":
            v = los(z, valid, r0, c0, eye, a.target_height_m, a.max_distance_m, res, cc, a.los_step_cells)
            rep["engine"] = {"name": "los", "step_cells": a.los_step_cells,
                             "surface_model": "point elevations at cell centres, bilinear between them"}
        else:
            v, info = gdal_engine(a.dem, ox, oy, a.observer_height_m, a.target_height_m, a.max_distance_m, cc,
                                  z.shape, valid, d_inside, transform)
            rep["engine"] = {"name": "gdal", **info}
        cell = res * res
        circle = math.pi * a.max_distance_m ** 2
        on = int(d_inside.sum()) * cell
        counts = {"visible": int((v == VISIBLE).sum()), "hidden": int((v == HIDDEN).sum()),
                  "unknown": int((v == UNKNOWN).sum()), "outside": int((v == OUTSIDE).sum()),
                  "nodata_in_radius": int((d_inside & ~valid).sum())}
        if sum(counts[k] for k in ("visible", "hidden", "unknown", "outside")) != v.size:
            raise Refused(["cell accounting failed"])
        findings = []
        cover = {"share_of_circle_on_the_dem": min(1.0, on / circle), "radius_beyond_dem": on < 0.98 * circle,
                 "cells_in_radius": int(d_inside.sum())}
        if cover["radius_beyond_dem"]:
            findings.append(f"the radius reaches beyond the DEM: only {100 * on / circle:.1f}% of the circle is on it; "
                            "the visible area is a lower bound")
        if counts["unknown"]:
            findings.append(f"{counts['unknown']} cells are unknown (NoData, or a sightline through NoData"
                            f"{'' if a.engine == 'los' else '; gdal marks only the NoData cells'})")
        if a.surface != "dtm":
            findings.append("the DEM is not declared bare ground: trees and buildings in a DSM block views, and the "
                            "targets are their tops, not the ground")
        _write(out, v, prof, transform, crs, cell)
        visible_km2 = counts["visible"] * cell / 1e6
        import pandas as pd
        pd.DataFrame({"visible_km2": [visible_km2]}).to_csv(out / "viewshed_area.csv", index=False)
        rep.update(observer={"given": list(a.observer), "given_crs": a.observer_crs, "in_dem_crs": [x, y],
                             "snap": a.snap, "snap_radius_m": a.snap_radius_m, "row": r0, "col": c0,
                             "x": ox, "y": oy, "moved_m": math.hypot(ox - x, oy - y), "ground_m": float(z[r0, c0]),
                             "eye_m": float(eye)},
                   conditions={"observer_height_m": a.observer_height_m, "target_height_m": a.target_height_m,
                               "max_distance_m": a.max_distance_m, "curvature": a.curvature,
                               "refraction": a.refraction, "curvature_coefficient": cc, "earth_radius_m": EARTH_R,
                               "surface": a.surface},
                   grid={"crs": crs.to_string(), "cell_m": res, "max_areal_scale_departure": worst},
                   cells=counts, coverage=cover, visible_km2=visible_km2, findings=findings)
        code = 0
    except terrain.Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    (out / "viewshed.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    else:
        print(json.dumps({"visible_km2": rep["visible_km2"], "cells": rep["cells"]}))
    return code


def _write(out, v, prof, transform, crs, cell):
    import geopandas as gpd
    import rasterio
    from rasterio.features import shapes
    from shapely.geometry import shape
    with rasterio.open(out / "viewshed.tif", "w", driver="GTiff", width=v.shape[1], height=v.shape[0], count=1,
                       dtype="uint8", crs=crs, transform=transform, compress="deflate") as d:
        d.write(v, 1)
        d.update_tags(VALUES="1 visible, 0 not visible, 254 unknown, 255 outside the radius")
    polys = [shape(g) for g, val in shapes(v, mask=v == VISIBLE, transform=transform) if val == VISIBLE]
    gdf = gpd.GeoDataFrame({"visible": [1] * len(polys)}, geometry=polys, crs=crs)
    if abs(gdf.area.sum() - (v == VISIBLE).sum() * cell) > 1e-6 * max(1.0, gdf.area.sum()):
        raise Refused(["the polygons' area is not the visible cells' area"])
    gdf.to_file(out / "viewshed.gpkg", driver="GPKG")


if __name__ == "__main__":
    sys.exit(main())
