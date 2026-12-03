"""Summaries of a raster by zone: the area of each class, or index statistics with a minimum of valid pixels.

    uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with pandas python \
        zonal_summary.py classes RASTER ZONES --zone-id COL --legend legend.csv --area-unit acre --out OUT.csv
    uvx ... python zonal_summary.py stats RASTER ZONES --zone-id COL --min-valid-pixels 10 --out OUT.csv

A pixel belongs to a zone when its centre is inside (GDAL rasterize, all_touched false). Every zone gets rows: a zone
with no pixel centre (smaller than a pixel, or off the raster) is reported as such, never as 0.
- classes: per zone and class (from the legend of classify_raster.py, with unclassified and NoData), pixels and area
  in --area-unit (m2, km2, ha, acre, us_survey_acre); the classes of a zone sum to its pixels.
- stats: per zone, the pixels inside, the valid (finite) ones, and the mean, median, min and max of the valid
  values; below --min-valid-pixels (no default) the statistics are NaN and status is too_few_valid_pixels.
The raster must be in a projected CRS in metres (areas are cell areas). Writes OUT and OUT.report.json; exit 0 when
written, 1 on a refusal.
"""
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

AREA_UNITS = {"m2": 1.0, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "us_survey_acre": 43560 * (1200 / 3937) ** 2}


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def zones_on(path, zone_id, crs, transform, shape):
    import geopandas as gpd
    from rasterio.features import geometry_mask
    z = gpd.read_file(path)
    if z.crs is None:
        raise Refused([f"{path} has no CRS"])
    if zone_id not in z.columns or z[zone_id].isna().any() or z[zone_id].duplicated().any():
        raise Refused([f"--zone-id {zone_id!r} must be a unique, present column of the zones"])
    z = z.to_crs(crs)
    for zid, g in zip(z[zone_id], z.geometry):
        yield zid, geometry_mask([g], out_shape=shape, transform=transform, invert=True, all_touched=False)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    for m in ("classes", "stats"):
        p = sub.add_parser(m)
        p.add_argument("raster")
        p.add_argument("zones")
        p.add_argument("--zone-id", required=True)
        p.add_argument("--out", required=True)
        if m == "classes":
            p.add_argument("--legend", required=True, help="legend.csv of classify_raster.py")
            p.add_argument("--area-unit", required=True, choices=sorted(AREA_UNITS))
        else:
            p.add_argument("--min-valid-pixels", required=True, type=int)
    a = ap.parse_args(argv)
    out = Path(a.out)
    rp = Path(str(out) + ".report.json")
    if out.exists() or rp.exists():
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    import pandas as pd
    import rasterio
    from pyproj import CRS
    rep = {"status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__}}
    try:
        with rasterio.open(a.raster) as d:
            v, crs, transform, nodata = d.read(1), d.crs, d.transform, d.nodata
        c = CRS.from_user_input(crs)
        unit = c.axis_info[0].unit_name if c.axis_info else ""
        if not c.is_projected or unit.lower() not in ("metre", "meter", "m"):
            raise Refused([f"the raster's CRS must be projected in metres (it is {c.name})"])
        cell = abs(transform.a * transform.e)
        rows = []
        if a.mode == "classes":
            legend = pd.read_csv(a.legend)
            names = dict(zip(legend["code"].astype(int), legend["name"]))
            unknown = sorted(set(np.unique(v).tolist()) - set(names))
            if unknown:
                raise Refused([f"codes {unknown[:10]} of the raster are not in the legend"])
            u = AREA_UNITS[a.area_unit]
            for zid, inside in zones_on(a.zones, a.zone_id, crs, transform, v.shape):
                n = int(inside.sum())
                for code, name in names.items():
                    k = int((inside & (v == code)).sum())
                    rows.append({a.zone_id: zid, "class_code": code, "class": name, "pixels": k,
                                 "area": k * cell / u, "zone_pixels": n,
                                 "status": "ok" if n else "no_pixel_centre"})
            df = pd.DataFrame(rows)
            check = df.groupby(a.zone_id)["pixels"].sum()
            if not (check.to_numpy() == df.groupby(a.zone_id)["zone_pixels"].first().to_numpy()).all():
                raise Refused(["the classes of a zone do not sum to its pixels"])
            rep["area"] = {"unit": a.area_unit, "cell_m2": cell}
        else:
            x = v.astype(np.float64)
            if nodata is not None and not math.isnan(nodata):
                x[x == nodata] = np.nan
            for zid, inside in zones_on(a.zones, a.zone_id, crs, transform, v.shape):
                vals = x[inside]
                vals = vals[np.isfinite(vals)]
                n, k = int(inside.sum()), int(vals.size)
                ok = k >= a.min_valid_pixels and k > 0
                rows.append({a.zone_id: zid, "zone_pixels": n, "valid_pixels": k,
                             "mean": float(vals.mean()) if ok else float("nan"),
                             "median": float(np.median(vals)) if ok else float("nan"),
                             "min": float(vals.min()) if ok else float("nan"),
                             "max": float(vals.max()) if ok else float("nan"),
                             "status": "ok" if ok else ("no_pixel_centre" if n == 0 else "too_few_valid_pixels")})
            df = pd.DataFrame(rows)
            rep["rule"] = {"min_valid_pixels": a.min_valid_pixels, "valid": "finite values (NaN NoData excluded)"}
        rep["membership"] = "pixel centre inside the zone (GDAL rasterize, all_touched false)"
        rep["zones"] = {"rows": int(df[a.zone_id].nunique()),
                        "status": df.drop_duplicates(a.zone_id)["status"].value_counts().to_dict()}
        tmp = Path(str(out) + ".partial")
        df.to_csv(tmp, index=False, encoding="utf-8")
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
