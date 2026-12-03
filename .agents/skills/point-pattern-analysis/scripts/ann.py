"""Average nearest neighbour (ANN) of a point pattern against complete spatial randomness (CSR) in a stated area.

    uvx --with numpy --with scipy --with geopandas --with pyogrio --with pyproj --with shapely --with duckdb \
        --with pandas python ann.py POINTS (--area-polygon P [--keep-inside] | --area-m2 A |
        --area-enclosing-rectangle axis-aligned|minimum-rotated) --coincident keep|merge|stop \
        --distance euclidean|manhattan [--edge-correction none|donnelly] [--where SQL] --out ann.csv

Statistics (Clark and Evans 1954; the same formulas as ArcGIS Pro's Average Nearest Neighbor tool):
    observed mean  D_O = sum(d_i) / n, d_i the distance from point i to its nearest other point
    expected mean  D_E = 0.5 / sqrt(n / A)        (CSR in an unbounded plane at density n / A)
    standard error SE  = 0.26136 / sqrt(n^2 / A)   (0.26136 = sqrt((4 - pi) / (4 pi)))
    ratio          R   = D_O / D_E; z = (D_O - D_E) / SE; p = two-sided normal
With --edge-correction donnelly (Donnelly 1978, for a polygon area of perimeter P):
    D_E = 0.5 sqrt(A / n) + (0.0514 + 0.041 / sqrt(n)) P / n,  SE = sqrt(0.0703 A / n^2 + 0.037 P sqrt(A / n^5))

The area has no default: a polygon layer (its area in the work CRS; with --keep-inside, points outside are dropped
and counted), a value in m2, or the rectangle enclosing the points (axis-aligned or the minimum rotated one; which
one a given program uses must be checked). The result depends strongly on the area: the same points are clustered
in a large area and dispersed in a small one. Points sharing a location are a choice (--coincident): keep them as
separate points (their nearest distance is 0), merge them into one, or stop. Distances are straight lines in a
projected CRS in metres (the points' CRS, or --work-crs); longitude and latitude are refused. CSR is the reference
only: R < 1 is read as clustered and R > 1 as dispersed relative to uniform independent placement, which ignores
where points can be (land, roads, population) and the edge of the area (points near the edge have farther
neighbours; the Donnelly correction addresses this for a polygon area).

Writes OUT (one row: n, observed_mean_m, expected_mean_m, nn_ratio, standard_error_m, z_score, p_value) and
OUT.report.json (counts, area, choices, the pattern word, versions). Exit status 0 when written, 1 on a refusal.
"""
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

SE_CONSTANT = 0.26136


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def nearest(xy, metric):
    from scipy.spatial import cKDTree
    p = 1 if metric == "manhattan" else 2
    d, _ = cKDTree(xy).query(xy, k=2, p=p)
    return d[:, 1]


def stats(d, n, area, edge=None, perimeter=None):
    do = float(np.mean(d))
    if edge == "donnelly":
        de = 0.5 * math.sqrt(area / n) + (0.0514 + 0.041 / math.sqrt(n)) * perimeter / n
        se = math.sqrt(0.0703 * area / n ** 2 + 0.037 * perimeter * math.sqrt(area / n ** 5))
    else:
        de = 0.5 / math.sqrt(n / area)
        se = SE_CONSTANT / math.sqrt(n * n / area)
    z = (do - de) / se
    return {"n": n, "observed_mean_m": do, "expected_mean_m": de, "nn_ratio": do / de, "standard_error_m": se,
            "z_score": z, "p_value": math.erfc(abs(z) / math.sqrt(2))}


def run(a, rep):
    import duckdb
    import geopandas as gpd
    import pandas as pd
    from pyproj import CRS
    pts = gpd.read_file(a.points)
    if pts.crs is None:
        raise Refused([f"{a.points} has no CRS"])
    crs = CRS.from_user_input(a.work_crs) if a.work_crs else CRS.from_user_input(pts.crs)
    unit = crs.axis_info[0].unit_name if crs.axis_info else ""
    if not crs.is_projected or unit.lower() not in ("metre", "meter", "m"):
        raise Refused([f"distances need a projected CRS in metres, not {crs.to_string()} ({unit}): give --work-crs "
                       "(a UTM zone or national grid for the area)"])
    pts = pts.to_crs(crs).reset_index(drop=True)
    acc = {"input": len(pts), "excluded_by_filter": 0, "no_geometry": 0, "outside_area": 0}
    if a.where:
        con = duckdb.connect()
        attrs = pd.DataFrame(pts.drop(columns=pts.geometry.name))
        attrs["__row"] = np.arange(len(attrs))
        con.register("t", attrs)
        try:
            keep = con.sql(f"select __row from t where {a.where}").fetchnumpy()["__row"]
        except duckdb.Error as e:
            raise Refused([f"--where {a.where!r} is not a valid DuckDB condition: {e}"])
        acc["excluded_by_filter"] = len(pts) - len(keep)
        pts = pts.iloc[np.sort(keep)]
    nog = pts.geometry.isna() | pts.geometry.is_empty
    acc["no_geometry"] = int(nog.sum())
    pts = pts[~nog]
    if not (pts.geometry.geom_type == "Point").all():
        raise Refused(["the points must be single points"])
    area_rec = {}
    perimeter = None
    if a.area_polygon:
        poly = gpd.read_file(a.area_polygon).to_crs(crs)
        u = poly.union_all()
        if a.keep_inside:
            inside = pts.geometry.within(u)
            acc["outside_area"] = int((~inside).sum())
            pts = pts[inside]
        else:
            acc["outside_area_kept"] = int((~pts.geometry.within(u)).sum())
        area, perimeter = float(u.area), float(u.length)
        area_rec = {"source": "polygon", "path": a.area_polygon, "perimeter_m": perimeter}
    elif a.area_m2:
        area = float(a.area_m2)
        area_rec = {"source": "value"}
    else:
        from shapely.geometry import MultiPoint
        mp = MultiPoint(list(pts.geometry))
        rect = mp.envelope if a.area_enclosing_rectangle == "axis-aligned" else mp.minimum_rotated_rectangle
        area = float(rect.area)
        area_rec = {"source": f"{a.area_enclosing_rectangle} enclosing rectangle"}
    if a.edge_correction == "donnelly" and perimeter is None:
        raise Refused(["the Donnelly correction needs --area-polygon (its perimeter)"])
    xy = np.column_stack([pts.geometry.x.to_numpy(), pts.geometry.y.to_numpy()])
    uniq, counts = np.unique(xy, axis=0, return_counts=True)
    acc["coincident_points"] = int(counts[counts > 1].sum())
    acc["coincident_locations"] = int((counts > 1).sum())
    if acc["coincident_points"] and a.coincident == "stop":
        raise Refused([f"{acc['coincident_points']} points share {acc['coincident_locations']} locations: choose "
                       "--coincident keep (separate points at distance 0) or merge (one point per location)"])
    if a.coincident == "merge":
        xy = uniq
    acc["used"] = int(len(xy))
    if acc["used"] < 2:
        raise Refused([f"{acc['used']} points: at least two are needed for a nearest neighbour"])
    if area <= 0:
        raise Refused(["the area is not positive"])
    total = acc["excluded_by_filter"] + acc["no_geometry"] + acc["outside_area"] + len(pts)
    if total != acc["input"]:
        raise Refused([f"point accounting failed: {acc}"])
    d = nearest(xy, a.distance)
    res = stats(d, len(xy), area, a.edge_correction, perimeter)
    area_rec.update(m2=area, km2=area / 1e6)
    rep.update(points=acc, area=area_rec, crs=crs.to_string(), distance=a.distance, coincident=a.coincident,
               edge_correction={"method": a.edge_correction, "perimeter_m": perimeter},
               pattern="clustered" if res["z_score"] < -1.96 else "dispersed" if res["z_score"] > 1.96 else
               "not distinguishable from CSR at the 5% level (two-sided)",
               nearest_distance_m={"min": float(d.min()), "median": float(np.median(d)), "max": float(d.max()),
                                   "zeros": int((d == 0).sum())},
               reference="complete spatial randomness in the stated area (Clark and Evans 1954); ArcGIS Pro's "
                         "Average Nearest Neighbor uses the same formulas", **res)
    return pd.DataFrame([res])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("points")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--area-polygon", help="polygons whose area (union) is the study area")
    g.add_argument("--area-m2", type=float, help="the study area in m2")
    g.add_argument("--area-enclosing-rectangle", choices=("axis-aligned", "minimum-rotated"))
    ap.add_argument("--keep-inside", action="store_true", help="drop (and count) points outside --area-polygon")
    ap.add_argument("--coincident", required=True, choices=("keep", "merge", "stop"))
    ap.add_argument("--distance", required=True, choices=("euclidean", "manhattan"))
    ap.add_argument("--edge-correction", choices=("none", "donnelly"), default="none")
    ap.add_argument("--where", help="DuckDB SQL condition on the point attributes")
    ap.add_argument("--work-crs", help="projected CRS in metres when the points are not in one")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    rp = Path(str(out) + ".report.json")
    if out.exists() or rp.exists():
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    import geopandas
    import scipy
    rep = {"status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "scipy": scipy.__version__,
                        "geopandas": geopandas.__version__}}
    try:
        res = run(a, rep)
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
