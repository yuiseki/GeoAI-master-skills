"""Summaries of a raster by zone: the planar area of each class, or index statistics, with a minimum of valid pixels.

    uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas python \
        zonal_summary.py classes RASTER ZONES --zone-id COL --provenance classes.json --legend legend.csv \
        --area-unit acre --min-valid-pixels 10 --out OUT.csv
    uvx ... python zonal_summary.py stats RASTER ZONES --zone-id COL --provenance index_change.json \
        --min-valid-pixels 10 --out OUT.csv

The raster is bound to its provenance by SHA-256 (classes: classes.json of classify_raster.py, whose legend must be the
given legend by SHA-256 and whose NoData code must be the file's; stats: index_change.json or spectral_index.json) and
its grid must be the recorded one. Zones need a CRS, a unique non-null id, and valid, non-empty Polygon or
MultiPolygon geometries. A pixel belongs to a zone when its centre is inside (GDAL rasterize, all_touched false). Every
zone gets rows: a zone with no pixel centre (smaller than a pixel, or off the raster) is reported as such, never as 0.
Zones may overlap; the overlap (pixels in more than one zone, the overlapping pairs) is reported, and the zone areas
must then not be summed into a total (none is written).
- classes: per zone and class (from the legend, with unclassified and NoData; the internal mask counts as NoData),
  pixels and planar area in --area-unit (m2, km2, ha, acre, us_survey_acre); the classes of a zone sum to its pixels;
  valid pixels (not NoData) and their fraction; below --min-valid-pixels status is too_few_valid_pixels.
- stats: per zone, the pixels inside, the valid (finite, not NoData, not masked) ones and their fraction, and the mean,
  median, min and max of the valid values; below --min-valid-pixels (no default) the statistics are NaN and status is
  too_few_valid_pixels.
The raster must be in a projected CRS in metres. The cell area is |det| of the affine (rotated or sheared grids
included), an area in the projected plane: a CRS in metres is not equal-area, so it is not a ground area; a ground area
needs an equal-area projection or a bounded and checked areal scale error, and an estimate of the class areas needs a
probability sample of reference labels. Writes OUT and OUT.report.json; exit 0 when written, 1 on a refusal (the
report alone).
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

AREA_UNITS = {"m2": 1.0, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "us_survey_acre": 43560 * (1200 / 3937) ** 2}
GRID_KEYS = ("crs", "transform", "width", "height")
OUTPUT_KEY = {"classification": "classes", "index_change": "index_change", "spectral_index": "index"}
AREA_NOTE = ("pixels x |det| of the affine: an area in the projected plane, not a ground area (a CRS in metres is not "
             "equal-area); the class areas are map counts, not estimates of the classes' areas")


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def provenance(path, raster, mode):
    p = json.loads(Path(path).read_text(encoding="utf-8"))
    kinds = ("classification",) if mode == "classes" else ("index_change", "spectral_index")
    if p.get("kind") not in kinds or p.get("status") != "ok":
        raise Refused([f"the provenance is not a completed {' or '.join(kinds)} record ({p.get('kind')}, "
                       f"{p.get('status')})"])
    out = (p.get("outputs") or {}).get(OUTPUT_KEY[p["kind"]]) or {}
    s = sha256(raster)
    if out.get("sha256") != s:
        raise Refused([f"the raster's SHA-256 {s[:12]} is not the one its provenance recorded "
                       f"({str(out.get('sha256'))[:12]}), whatever its path"])
    g = out.get("grid") if p["kind"] != "spectral_index" else p.get("output_grid")
    return p, out, s, {k: (g or {}).get(k) for k in GRID_KEYS}


def read_zones(path, zone_id, crs):
    import geopandas as gpd
    z = gpd.read_file(path)
    if z.crs is None:
        raise Refused([f"{path} has no CRS"])
    if zone_id not in z.columns or z[zone_id].isna().any() or z[zone_id].duplicated().any():
        raise Refused([f"--zone-id {zone_id!r} must be a unique, present, non-null column of the zones"])
    bad_type = [str(i) for i, g in zip(z[zone_id], z.geometry)
                if g is None or g.is_empty or g.geom_type not in ("Polygon", "MultiPolygon")]
    if bad_type:
        raise Refused([f"zones {bad_type[:10]} are not non-empty Polygon or MultiPolygon geometries"])
    invalid = [str(i) for i, g in zip(z[zone_id], z.geometry) if not g.is_valid]
    if invalid:
        raise Refused([f"zones {invalid[:10]} are not valid geometries (self-intersection, ring order): repair them "
                       "first and say how"])
    return z.to_crs(crs)


def memberships(z, zone_id, transform, shape):
    from rasterio.features import geometry_mask
    return [(zid, geometry_mask([g], out_shape=shape, transform=transform, invert=True, all_touched=False))
            for zid, g in zip(z[zone_id], z.geometry)]


def overlap(z, zone_id, members, shape):
    count = np.zeros(shape, np.int32)
    for _, m in members:
        count += m
    pairs = []
    geoms = list(zip(z[zone_id], z.geometry))
    idx = z.sindex
    for i, (a, g) in enumerate(geoms):
        for j in idx.query(g, predicate="intersects"):
            if j > i and g.intersection(geoms[j][1]).area > 0:
                pairs.append([str(a), str(geoms[j][0])])
    return {"pixels_in_more_than_one_zone": int((count > 1).sum()), "overlapping_pairs": pairs,
            "note": "zones overlap: do not sum the zones' pixels or areas into a total" if pairs or (count > 1).any()
            else "no two zones share area or a pixel centre"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    for m in ("classes", "stats"):
        p = sub.add_parser(m)
        p.add_argument("raster")
        p.add_argument("zones")
        p.add_argument("--zone-id", required=True)
        p.add_argument("--provenance", required=True)
        p.add_argument("--min-valid-pixels", required=True, type=int)
        p.add_argument("--out", required=True)
        if m == "classes":
            p.add_argument("--legend", required=True, help="legend.csv of classify_raster.py")
            p.add_argument("--area-unit", required=True, choices=sorted(AREA_UNITS))
    a = ap.parse_args(argv)
    out = Path(a.out)
    rp = Path(str(out) + ".report.json")
    if out.exists() or rp.exists():
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    import pandas as pd
    import rasterio
    from pyproj import CRS
    from rasterio.enums import MaskFlags
    rep = {"kind": "zonal_summary", "schema_version": 2, "status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__}}
    tmp = Path(str(out) + ".partial")
    try:
        prov, pout, rsha, pgrid = provenance(a.provenance, a.raster, a.mode)
        with rasterio.open(a.raster) as d:
            v, crs, transform, nodata = d.read(1), d.crs, d.transform, d.nodata
            g = {"crs": d.crs.to_string() if d.crs else None, "transform": list(d.transform)[:6], "width": d.width,
                 "height": d.height}
            flags = d.mask_flag_enums[0]
            own = MaskFlags.per_dataset in flags or MaskFlags.alpha in flags
            masked = (d.read_masks(1) == 0) if own else np.zeros(v.shape, bool)
        if g != pgrid:
            raise Refused([f"the raster's grid {g} is not the grid its provenance recorded {pgrid}"])
        c = CRS.from_user_input(crs) if crs else None
        unit = c.axis_info[0].unit_name if c is not None and c.axis_info else ""
        if c is None or not c.is_projected or unit.lower() not in ("metre", "meter", "m"):
            raise Refused([f"the raster's CRS must be projected in metres (it is {c.name if c else None})"])
        cell = abs(transform.a * transform.e - transform.b * transform.d)
        z = read_zones(a.zones, a.zone_id, crs)
        members = memberships(z, a.zone_id, transform, v.shape)
        rows = []
        rep["input"] = {"raster": str(a.raster), "sha256": rsha, "provenance": str(a.provenance),
                        "provenance_sha256": sha256(a.provenance), "provenance_kind": prov["kind"],
                        "zones": str(a.zones), "zones_sha256": sha256(a.zones), "grid": g,
                        "internal_mask_pixels": int(masked.sum())}
        if a.mode == "classes":
            legend_rec = (prov.get("outputs") or {}).get("legend") or {}
            if legend_rec.get("sha256") != sha256(a.legend):
                raise Refused(["the legend is not the legend of the classification (SHA-256)"])
            nd = pout.get("nodata")
            if nodata is None or nd is None or float(nodata) != float(nd):
                raise Refused([f"the raster's NoData {nodata} is not the classification's NoData code {nd}"])
            legend = pd.read_csv(a.legend)
            names = dict(zip(legend["code"].astype(int), legend["name"]))
            if int(nd) not in names:
                raise Refused([f"the NoData code {nd} is not in the legend"])
            v = np.where(masked, int(nd), v)
            unknown = sorted(set(np.unique(v).tolist()) - set(names))
            if unknown:
                raise Refused([f"codes {unknown[:10]} of the raster are not in the legend"])
            u = AREA_UNITS[a.area_unit]
            for zid, inside in members:
                n = int(inside.sum())
                k = int((inside & (v != int(nd))).sum())
                status = "no_pixel_centre" if n == 0 else ("ok" if k >= a.min_valid_pixels and k > 0 else
                                                           "too_few_valid_pixels")
                for code, name in names.items():
                    p_ = int((inside & (v == code)).sum())
                    rows.append({a.zone_id: zid, "class_code": code, "class": name, "pixels": p_,
                                 "planar_area": p_ * cell / u, "zone_pixels": n, "valid_pixels": k,
                                 "valid_fraction": k / n if n else float("nan"), "status": status})
            df = pd.DataFrame(rows)
            check = df.groupby(a.zone_id, sort=False)["pixels"].sum()
            if not (check.to_numpy() == df.groupby(a.zone_id, sort=False)["zone_pixels"].first().to_numpy()).all():
                raise Refused(["the classes of a zone do not sum to its pixels"])
            rep["area"] = {"kind": "projected_planar_area", "unit": a.area_unit, "cell_m2": cell, "note": AREA_NOTE}
            rep["rule"] = {"min_valid_pixels": a.min_valid_pixels, "valid": "not the NoData code and not masked"}
        else:
            x = v.astype(np.float64)
            if nodata is not None and not math.isnan(nodata):
                x[x == nodata] = np.nan
            x[masked] = np.nan
            for zid, inside in members:
                vals = x[inside]
                vals = vals[np.isfinite(vals)]
                n, k = int(inside.sum()), int(vals.size)
                ok = k >= a.min_valid_pixels and k > 0
                rows.append({a.zone_id: zid, "zone_pixels": n, "valid_pixels": k,
                             "valid_fraction": k / n if n else float("nan"),
                             "mean": float(vals.mean()) if ok else float("nan"),
                             "median": float(np.median(vals)) if ok else float("nan"),
                             "min": float(vals.min()) if ok else float("nan"),
                             "max": float(vals.max()) if ok else float("nan"),
                             "status": "ok" if ok else ("no_pixel_centre" if n == 0 else "too_few_valid_pixels")})
            df = pd.DataFrame(rows)
            rep["rule"] = {"min_valid_pixels": a.min_valid_pixels,
                           "valid": "finite values (NaN, the NoData value and the internal mask excluded)"}
        rep["membership"] = "pixel centre inside the zone (GDAL rasterize, all_touched false)"
        rep["zones"] = {"rows": int(df[a.zone_id].nunique()),
                        "status": df.drop_duplicates(a.zone_id)["status"].value_counts().to_dict(),
                        "overlap": overlap(z, a.zone_id, members, v.shape)}
        df.to_csv(tmp, index=False, encoding="utf-8")
        rep["output"] = {"path": str(out), "sha256": sha256(tmp)}
        os.replace(tmp, out)
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    if code:
        tmp.unlink(missing_ok=True)
    rp.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
