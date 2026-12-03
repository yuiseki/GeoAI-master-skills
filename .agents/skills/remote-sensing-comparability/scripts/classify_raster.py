"""Classify a continuous raster (an index or its change) by an explicit table of thresholds.

    uvx --with numpy --with rasterio python classify_raster.py RASTER --thresholds T.json --value-scale 1000 \
        [--provenance index_change.json] --out-dir NEW_DIR

The table (JSON; assets/thresholds-dnbr-key-benson.json) states its name, source, the quantity it applies to (index,
difference, scale), where it holds and its limits, and the classes in order, each [min, max): min included, max
excluded, null for no bound. Classes must not overlap; a value in a gap or beyond the ends is unclassified, and NaN is
NoData. Thresholds are not physical constants: a table calibrated in one region, vegetation and season does not
carry over without checking, and the source and limits are copied into the output's record.

--value-scale must equal the table's scale (a dNBR of 0.27 is 270 on the x 1000 scale). With --provenance (from
index_change.py), its index, difference and scale must match the table's.

Outputs in NEW_DIR (created): classes.tif (uint8: 1.. the classes in the table's order, 0 unclassified, 255 NoData),
legend.csv (code, name, min, max), classes.json (the table, its SHA-256, the counts per class, the input's SHA-256).
Exit 0 when written, 1 on a refusal.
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

UNCLASSIFIED, NODATA = 0, 255


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def check_table(t):
    errors = []
    for k in ("name", "source", "applies_to", "limits", "classes"):
        if not t.get(k):
            errors.append(f"the threshold table needs {k}")
    if errors:
        return errors
    prev = None
    for c in t["classes"]:
        lo = -math.inf if c.get("min") is None else float(c["min"])
        hi = math.inf if c.get("max") is None else float(c["max"])
        if not c.get("name") or lo >= hi:
            errors.append(f"class {c} needs a name and min < max")
        if prev is not None and lo < prev:
            errors.append(f"class {c.get('name')} overlaps or comes before the previous one (min {lo} < {prev})")
        prev = hi
    if len(t["classes"]) > 250:
        errors.append("at most 250 classes")
    return errors


def classify(v, classes):
    out = np.full(v.shape, UNCLASSIFIED, np.uint8)
    for i, c in enumerate(classes, 1):
        lo = -np.inf if c.get("min") is None else float(c["min"])
        hi = np.inf if c.get("max") is None else float(c["max"])
        out[(v >= lo) & (v < hi)] = i
    out[~np.isfinite(v)] = NODATA
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raster")
    ap.add_argument("--thresholds", required=True)
    ap.add_argument("--value-scale", required=True, type=float, help="the scale of the raster's values (1 or 1000)")
    ap.add_argument("--provenance", help="index_change.json of the raster, to match the table's quantity")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    out = Path(os.path.abspath(a.out_dir))
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        print(f"refused: {out} exists (nothing was written)", file=sys.stderr)
        return 1
    import pandas as pd
    import rasterio
    rep = {"kind": "classification", "status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__}}
    try:
        t = json.loads(Path(a.thresholds).read_text(encoding="utf-8"))
        errors = check_table(t)
        if errors:
            raise Refused(errors)
        at = t["applies_to"]
        if float(at.get("scale", 1)) != a.value_scale:
            raise Refused([f"the raster's scale {a.value_scale} is not the table's {at.get('scale')}: thresholds of "
                           "a x 1000 scale do not apply to unscaled values"])
        if a.provenance:
            p = json.loads(Path(a.provenance).read_text(encoding="utf-8"))
            if p.get("kind") != "index_change" or p.get("status") != "ok":
                raise Refused(["the provenance is not a completed index_change record"])
            if Path(p["outputs"]["index_change"]["path"]).resolve() != Path(a.raster).resolve() and \
                    p["outputs"]["index_change"]["sha256"] != hashlib.sha256(Path(a.raster).read_bytes()).hexdigest():
                raise Refused(["the raster is not the one the provenance recorded"])
            got = {"index": p["index"]["name"], "difference": p["definition"]["difference"],
                   "scale": p["definition"]["scale"]}
            want = {k: at.get(k) for k in ("index", "difference", "scale")}
            if {k: str(v) for k, v in got.items()} != {k: str(int(v) if isinstance(v, float) and v.is_integer() else
                                                            v) for k, v in want.items()}:
                raise Refused([f"the raster is {got}, the table applies to {want}"])
        with rasterio.open(a.raster) as d:
            v = d.read(1).astype(np.float64)
            if d.nodata is not None and not math.isnan(d.nodata):
                v[v == d.nodata] = np.nan
            prof = d.profile
        cl = classify(v, t["classes"])
        prof.update(dtype="uint8", nodata=None, compress="deflate")
        tmp = out / "classes.partial.tif"
        with rasterio.open(tmp, "w", **prof) as d:
            d.write(cl, 1)
            d.update_tags(CLASSES=f"{t['name']}: 1.. classes, 0 unclassified, 255 NoData")
        os.replace(tmp, out / "classes.tif")
        legend = [{"code": i, "name": c["name"], "min": c.get("min"), "max": c.get("max")}
                  for i, c in enumerate(t["classes"], 1)]
        legend += [{"code": UNCLASSIFIED, "name": "unclassified", "min": None, "max": None},
                   {"code": NODATA, "name": "nodata", "min": None, "max": None}]
        pd.DataFrame(legend).to_csv(out / "legend.csv", index=False, encoding="utf-8")
        counts = {r["name"]: int((cl == r["code"]).sum()) for r in legend}
        if sum(counts.values()) != cl.size:
            raise Refused(["pixel accounting failed"])
        rep.update(table={**t, "sha256": hashlib.sha256(Path(a.thresholds).read_bytes()).hexdigest()},
                   rule="[min, max): min included, max excluded; gaps and values beyond the ends are unclassified",
                   counts=counts, input={"path": a.raster, "sha256": hashlib.sha256(Path(a.raster).read_bytes())
                                         .hexdigest()})
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    (out / "classes.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
