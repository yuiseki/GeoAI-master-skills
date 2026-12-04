"""Classify a continuous raster (an index or its change) by an explicit table of thresholds.

    uvx --with numpy --with rasterio --with pandas python classify_raster.py RASTER --thresholds T.json \
        --value-scale 1000 --provenance index_change.json --out-dir NEW_DIR

The table (JSON; assets/thresholds-dnbr-key-benson.json) states its name, source, the quantity it applies to (index,
difference, scale), where it holds and its limits, and the classes in order, each [min, max): min included, max
excluded, null for no bound, and optionally change (true or false) for the area accounting. Thresholds must be finite
numbers within the quantity's range (an index change of a normalized difference: |t| <= 2 x scale; an index:
|t| <= 1), class names unique, classes ordered without overlap. A value in a gap or beyond the ends is unclassified
(0); NoData (NaN, the file's NoData value, the internal mask) is 255. Thresholds are not physical constants: a table
calibrated in one region, vegetation and season does not carry over without checking, and the source and limits are
copied into the record. The dNBR levels of Key and Benson are burn severity levels of NBR before - after; a table that
applies to another quantity is refused, and they are not a classification of land surface change in general.

--provenance (required) is the record of RASTER: index_change.json (index_change.py) or spectral_index.json
(spectral_indices.py). It must be complete and of the current schema; RASTER must match the SHA-256 it records,
whatever the path (a file rewritten at the same path is refused; a file moved or copied with the same content is
accepted and recorded as moved); its grid must be the recorded grid; its index, definition version, formula, sign
(difference) and scale must be the table's. --value-scale must equal the table's scale. RASTER is one float band
in a projected CRS.

Outputs in NEW_DIR (created): classes.tif (uint8: 1.. the classes in the table's order, 0 unclassified, 255 NoData,
with NoData 255 in the file's metadata), legend.csv (code, name, min, max, change), classes.json (the table and its
SHA-256, the rule, the counts per class, the input, its provenance and their SHA-256, the outputs with their SHA-256
and grid, and the area accounting). The area accounting is in the projected plane (cell area |det| of the affine):
not a ground area unless the projection is equal-area or its areal scale error is bounded and checked. With an
index_change provenance it separates the AOI, outside it, the comparable pixels, the pixels with a computed change,
the classes (change, no change, unclassified) and the unobservable pixels (inside the AOI with no change computed);
unobservable is never no change. Exit 0 when written, 1 on a refusal (classes.json alone, status failed).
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spectral_indices as si  # noqa: E402

UNCLASSIFIED, NODATA = 0, 255
GRID_KEYS = ("crs", "transform", "width", "height")
PROVENANCE = {"index_change": 2, "spectral_index": si.SCHEMA_VERSION}
RULE = "[min, max): min included, max excluded; gaps and values beyond the ends are unclassified (0); NoData 255"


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


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def check_table(t, limit=None):
    errors = []
    for k in ("name", "source", "applies_to", "limits", "classes"):
        if not t.get(k):
            errors.append(f"the threshold table needs {k}")
    if errors:
        return errors
    prev, names = None, set()
    for c in t["classes"]:
        bounds = [c.get("min"), c.get("max")]
        if any(b is not None and not _finite(b) for b in bounds):
            errors.append(f"class {c.get('name')}: thresholds must be finite numbers or null ({bounds})")
            continue
        lo = -math.inf if c.get("min") is None else float(c["min"])
        hi = math.inf if c.get("max") is None else float(c["max"])
        if not c.get("name") or lo >= hi:
            errors.append(f"class {c} needs a name and min < max")
        if c.get("name") in names:
            errors.append(f"class names must be unique ({c.get('name')} twice)")
        names.add(c.get("name"))
        if c.get("name") in ("unclassified", "nodata"):
            errors.append(f"class name {c['name']} is reserved")
        if "change" in c and not isinstance(c["change"], bool):
            errors.append(f"class {c.get('name')}: change must be true or false")
        if limit is not None and any(math.isfinite(b) and abs(b) > limit for b in (lo, hi)):
            errors.append(f"class {c.get('name')}: a threshold beyond the range of the quantity (|t| <= {limit})")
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


def read_provenance(path, raster, raster_sha):
    """The quantity of the raster from its provenance: (record, quantity, recorded grid, moved)."""
    p = json.loads(Path(path).read_text(encoding="utf-8"))
    kind = p.get("kind")
    if kind not in PROVENANCE or p.get("status") != "ok":
        raise Refused([f"the provenance is not a completed index_change or spectral_index record ({kind}, "
                       f"{p.get('status')})"])
    if p.get("schema_version") != PROVENANCE[kind]:
        raise Refused([f"the {kind} provenance has schema_version {p.get('schema_version')}, not {PROVENANCE[kind]}"])
    out = (p.get("outputs") or {}).get("index_change" if kind == "index_change" else "index") or {}
    if out.get("sha256") != raster_sha:
        raise Refused([f"the raster's SHA-256 {raster_sha[:12]} is not the {out.get('sha256', '')[:12]} its "
                       "provenance recorded (the file was changed, or it is another file), whatever its path"])
    idx = p.get("index") or {}
    if idx.get("name") not in si.INDICES or idx.get("definition_version") != si.DEFINITION_VERSION or \
            idx.get("formula") != si.formula(idx["name"]):
        raise Refused([f"the provenance's index definition ({idx.get('name')}, version "
                       f"{idx.get('definition_version')}, {idx.get('formula')}) is not this skill's"])
    if kind == "index_change":
        q = {"index": idx["name"], "difference": p["definition"]["difference"], "scale": p["definition"]["scale"]}
        g = out.get("grid")
    else:
        q = {"index": idx["name"], "difference": None, "scale": 1}
        g = p.get("output_grid")
    q["configuration"] = idx.get("configuration")
    moved = Path(out.get("path") or "").resolve() != Path(raster).resolve()
    return p, q, {k: (g or {}).get(k) for k in GRID_KEYS}, moved, out.get("path")


def _norm(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def check_quantity(q, at, value_scale):
    errors = []
    if float(at.get("scale", 1)) != value_scale:
        errors.append(f"the raster's scale {value_scale} is not the table's {at.get('scale')}: thresholds of a x 1000 "
                      "scale do not apply to unscaled values")
    want = {k: _norm(at.get(k)) for k in ("index", "difference", "scale")}
    got = {k: _norm(q[k]) for k in ("index", "difference", "scale")}
    if got != want:
        errors.append(f"the raster is {got}, the table applies to {want}")
    if at.get("configuration") is not None and at["configuration"] != q["configuration"]:
        errors.append(f"the raster's index configuration {q['configuration']} is not the table's "
                      f"{at['configuration']}")
    return errors


def read_raster(path, recorded_grid):
    import rasterio
    from pyproj import CRS
    from rasterio.enums import MaskFlags
    with rasterio.open(path) as d:
        if d.count != 1 or d.dtypes[0] not in ("float32", "float64"):
            raise Refused([f"the raster is {d.count} band(s) of {d.dtypes[0]}: one float band (an index or its "
                           "change) is classified here"])
        g = {"crs": d.crs.to_string() if d.crs else None, "transform": list(d.transform)[:6], "width": d.width,
             "height": d.height}
        if g != recorded_grid:
            raise Refused([f"the raster's grid {g} is not the grid its provenance recorded {recorded_grid}"])
        if d.crs is None or not CRS.from_user_input(d.crs).is_projected:
            raise Refused(["the raster's CRS must be projected"])
        v = d.read(1).astype(np.float64)
        flags = d.mask_flag_enums[0]
        own = MaskFlags.per_dataset in flags or MaskFlags.alpha in flags
        mk = (d.read_masks(1) == 0) if own else np.zeros(v.shape, bool)
        nd = d.nodata
        prof = d.profile
        t = d.transform
    ndv = (v == nd) if nd is not None and not math.isnan(nd) else np.zeros(v.shape, bool)
    nonfinite = ~np.isfinite(v)
    counts = {"nodata_value": int(ndv.sum()), "internal_mask": int((mk & ~ndv).sum()),
              "nonfinite": int((nonfinite & ~ndv & ~mk).sum())}
    v[ndv | mk] = np.nan
    return v, prof, g, abs(t.a * t.e - t.b * t.d), counts


def accounting(prov, kind, counts, classes, cell):
    """Areas in the projected plane, from the provenance's pixel accounting and the class counts."""
    px = prov.get("pixels") or {}
    m = lambda n: {"pixels": int(n), "m2": n * cell}  # noqa: E731
    change = sum(counts[c["name"]] for c in classes if c.get("change") is True)
    nochange = sum(counts[c["name"]] for c in classes if c.get("change") is False)
    undeclared = sum(counts[c["name"]] for c in classes if "change" not in c)
    if kind == "index_change":
        valid = px["change_valid"]
        if counts["nodata"] != px["total"] - valid:
            raise Refused([f"pixel accounting: {counts['nodata']} NoData pixels, the provenance has "
                           f"{px['total'] - valid} pixels without a computed change"])
        areas = {"aoi": m(px["inside_aoi"]), "outside_aoi": m(px["outside_aoi"]), "comparable": m(px["common_valid"]),
                 "change_computed": m(valid), "classified_change": m(change), "classified_no_change": m(nochange),
                 "classified_without_change_flag": m(undeclared), "unclassified": m(counts["unclassified"]),
                 "unobservable": m(px["inside_aoi"] - valid),
                 "unobservable_not_comparable": m(px["not_common_valid"]),
                 "unobservable_index_invalid": m(px["common_valid"] - valid)}
    else:
        valid = px.get("valid")
        if valid is None or counts["nodata"] != px["total"] - valid:
            raise Refused([f"pixel accounting: {counts['nodata']} NoData pixels, the provenance has "
                           f"{None if valid is None else px['total'] - valid} pixels without a valid index"])
        areas = {"aoi": m(px["inside_aoi"]), "outside_aoi": m(px["outside_aoi"]), "index_valid": m(valid),
                 "classified_change": m(change), "classified_no_change": m(nochange),
                 "classified_without_change_flag": m(undeclared), "unclassified": m(counts["unclassified"]),
                 "unobservable": m(px["inside_aoi"] - valid)}
    return {"kind": "projected_planar_area", "unit": "m2", "cell_area_m2": cell, "areas": areas,
            "note": "areas in the projected plane (pixels x |det| of the affine): not a ground area. A projected CRS "
                    "in metres is not equal-area; a ground area needs an equal-area projection or a bounded and "
                    "checked areal scale error, and an area estimate of the classes needs a probability sample of "
                    "reference labels. Unobservable pixels are not no change; classified areas are of the pixels "
                    "with a computed value, not of the AOI"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raster")
    ap.add_argument("--thresholds", required=True)
    ap.add_argument("--value-scale", required=True, type=float, help="the scale of the raster's values (1 or 1000)")
    ap.add_argument("--provenance", required=True, help="index_change.json or spectral_index.json of the raster")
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
    rep = {"kind": "classification", "schema_version": 2, "status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "rasterio": rasterio.__version__}}
    tmp_tif, tmp_leg = out / "classes.partial.tif", out / "legend.partial.csv"
    try:
        t = json.loads(Path(a.thresholds).read_text(encoding="utf-8"))
        raster_sha = sha256(a.raster)
        prov, q, g, moved, recorded = read_provenance(a.provenance, a.raster, raster_sha)
        scale = float(q["scale"] or 1)
        limit = (2 if q["difference"] else 1) * scale
        errors = check_table(t)
        if errors:
            raise Refused(errors)
        errors = check_quantity(q, t["applies_to"], a.value_scale) or check_table(t, limit)
        if errors:
            raise Refused(errors)
        v, prof, grid, cell, nd_counts = read_raster(a.raster, g)
        cl = classify(v, t["classes"])
        prof.update(dtype="uint8", nodata=NODATA, compress="deflate")
        with rasterio.open(tmp_tif, "w", **prof) as d:
            d.write(cl, 1)
            d.update_tags(CLASSES=f"{t['name']}: 1.. classes, 0 unclassified, 255 NoData")
        legend = [{"code": i, "name": c["name"], "min": c.get("min"), "max": c.get("max"), "change": c.get("change")}
                  for i, c in enumerate(t["classes"], 1)]
        legend += [{"code": UNCLASSIFIED, "name": "unclassified", "min": None, "max": None, "change": None},
                   {"code": NODATA, "name": "nodata", "min": None, "max": None, "change": None}]
        pd.DataFrame(legend).to_csv(tmp_leg, index=False, encoding="utf-8")
        counts = {r["name"]: int((cl == r["code"]).sum()) for r in legend}
        if sum(counts.values()) != cl.size:
            raise Refused(["pixel accounting failed"])
        rep.update(
            table={**t, "sha256": sha256(a.thresholds), "path": str(a.thresholds)},
            classification={"rule": RULE, "quantity": q, "value_scale": a.value_scale,
                            "threshold_range": f"|t| <= {limit}"},
            counts=counts,
            input={"path": str(a.raster), "sha256": raster_sha, "recorded_path": recorded, "moved": moved,
                   "moved_note": "the content (SHA-256) is the recorded one; only the path differs" if moved else None,
                   "provenance": str(a.provenance), "provenance_sha256": sha256(a.provenance),
                   "provenance_kind": prov["kind"], "nodata_pixels": nd_counts, "grid": grid},
            area_accounting=accounting(prov, prov["kind"], counts, t["classes"], cell),
            outputs={"classes": {"path": str(out / "classes.tif"), "sha256": sha256(tmp_tif), "dtype": "uint8",
                                 "nodata": NODATA, "unclassified": UNCLASSIFIED, "grid": grid},
                     "legend": {"path": str(out / "legend.csv"), "sha256": sha256(tmp_leg)}},
            unverified=["the thresholds are the table's; whether they separate the ground's classes here is not "
                        "checked (no field data)", "the classified areas are pixel counts in the projected plane, "
                        "not area estimates"])
        os.replace(tmp_tif, out / "classes.tif")
        os.replace(tmp_leg, out / "legend.csv")
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    if code:
        for p in (tmp_tif, tmp_leg, out / "classes.tif", out / "legend.csv"):
            p.unlink(missing_ok=True)
    (out / "classes.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
