"""The change of one spectral index between two acquisitions (dNDVI, dNBR), only when their comparison passed.

    uvx --with numpy --with rasterio python index_change.py --before-index B/spectral_index.json \
        --after-index A/spectral_index.json --comparison CMP/comparability.json \
        --difference before_minus_after|after_minus_before --scale 1|1000 --out-dir NEW_DIR

The two indices come from spectral_indices.py and the comparison from compare_scenes.py (purpose
temporal_surface_reflectance) of the same reflectance files. Before anything is computed:
- both index provenances are complete (status ok) and their index files match their SHA-256;
- the index, its definition version and configuration, the output grid, the aggregation and the denominator tolerance
  are the same on both dates, and the two products differ;
- every reflectance file of the before index is the comparison's before file of one band, and the after index's file
  of the same role is the comparison's after file of that band (dates and band roles, not only the set of SHA-256);
- the comparison's verdict is recomputed from its required checks.
A comparison that does not pass (fail, or abstain such as no alignment evidence) writes no raster: status abstain,
exit 4. A comparison of bands of two resolutions (Sentinel-2 B8 at 10 m with B12 at 20 m) fails its grid check; a
dNBR with B8A and B12 (both 20 m) can pass.

The change is before - after or after - before (--difference, no default), times --scale (1, or 1000 for the
scaled dNBR of Key and Benson). dNBR is conventionally before - after (burned ground is positive); dNDVI is often
after - before; write which. A pixel has a change only where both indices are valid; the accounting separates the
pixels valid on both dates, before only, after only and neither.

Outputs in NEW_DIR (created): index_change.tif (float32, NaN NoData) and index_change.json (definition, sign, scale,
the dates and products, the comparison and its SHA-256, the inputs' SHA-256, the accounting, the value summary,
unverified points). Exit 0 when written, 4 when the comparison did not pass, 1 on a refusal.
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_scenes as cs  # noqa: E402
import to_reflectance as tr  # noqa: E402

TEMPORAL = "temporal_surface_reflectance"


class Refused(tr.SpecError):
    pass


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def check_indices(b, a):
    errors = []
    for name, p in (("before", b), ("after", a)):
        if p.get("kind") != "spectral_index" or p.get("status") != "ok":
            errors.append(f"the {name} provenance is not a completed spectral index ({p.get('kind')}, "
                          f"{p.get('status')})")
            continue
        f = Path(p["outputs"]["index"]["path"])
        if not f.is_file() or tr._sha256(f) != p["outputs"]["index"]["sha256"]:
            errors.append(f"the {name} index file {f} is not the one its provenance recorded (SHA-256)")
    if errors:
        return errors
    for what, get in (("index", lambda p: p["index"]["name"]),
                      ("definition version", lambda p: p["index"]["definition_version"]),
                      ("configuration", lambda p: p["index"]["configuration"]),
                      ("output grid", lambda p: {k: p["output_grid"][k] for k in ("crs", "transform", "width",
                                                                                   "height")}),
                      ("aggregation", lambda p: {k: p["aggregation"][k] for k in ("applied", "method", "rule",
                                                                                   "factor")}),
                      ("denominator tolerance", lambda p: p["denominator_tolerance"]["value"])):
        if get(b) != get(a):
            errors.append(f"the two indices differ in their {what} ({get(b)} and {get(a)})")
    if b["product_id"] == a["product_id"]:
        errors.append("the two indices are of one product: there is no change between acquisitions")
    return errors


def _verdict(rep):
    req = cs.REQUIRED[TEMPORAL]
    v = {k: (rep.get("checks", {}).get(k) or {}).get("verdict") for k in req}
    failed = [k for k in req if v[k] == "fail"]
    abstained = [k for k in req if v[k] not in ("pass", "fail")]
    verdict = "fail" if failed else "abstain" if abstained else "pass"
    if verdict == "pass" and (rep.get("overall") or {}).get("verdict") != "pass":
        verdict = "abstain"
    return verdict, failed, abstained


def bind(b, a, cmp):
    """Errors when the comparison is not of these two indices' reflectance files, by date and band role."""
    errors = []
    if cmp.get("kind") != "scene_comparability" or cmp.get("status") != "ok":
        return [f"the comparison is not a completed comparability report ({cmp.get('kind')}, {cmp.get('status')})"]
    if cmp.get("purpose") != TEMPORAL:
        return [f"the comparison's purpose is {cmp.get('purpose')!r}, not {TEMPORAL}"]
    roles = {x["role"]: x["sha256"] for x in cmp.get("inputs", []) if x.get("role", "").endswith("/reflectance")}
    by_sha = {}
    for role, sha in roles.items():
        side, band, _ = role.split("/")
        by_sha.setdefault(sha, []).append((side, band))
    refl = lambda p: {x["role"].split("/")[0]: x["sha256"] for x in p["inputs"]  # noqa: E731
                      if x["role"].endswith("/reflectance")}
    rb, ra = refl(b), refl(a)
    for role, sha in rb.items():
        hits = [band for side, band in by_sha.get(sha, []) if side == "before"]
        if not hits:
            errors.append(f"the before index's {role} reflectance is not a before file of the comparison (another "
                          "file, or the dates swapped)")
            continue
        want = roles.get(f"after/{hits[0]}/reflectance")
        if ra.get(role) != want:
            errors.append(f"the after index's {role} reflectance is not the comparison's after file of the band "
                          f"{hits[0]} (another file, another band role, or the dates swapped)")
    return errors


def run(a, out, rep):
    import rasterio
    b, af, cmp = _load(a.before_index), _load(a.after_index), _load(a.comparison)
    errors = check_indices(b, af)
    if errors:
        raise Refused(errors)
    errors = bind(b, af, cmp)
    if errors:
        raise Refused(errors)
    verdict, failed, abstained = _verdict(cmp)
    times = {}
    for side in cs.SCENES:
        mr = (cmp.get("manifests") or {}).get(side) or {}
        mp = Path(mr.get("path") or "")
        if mp.is_file() and tr._sha256(mp) == mr.get("sha256"):
            m = _load(mp)
            times[side] = {"product_id": m["identity"]["product_id"],
                           "sensing_time": (m["fields"].get("acquisition_time") or {}).get("value")}
    rep.update(index={k: b["index"][k] for k in ("name", "definition_version", "configuration", "formula")},
               comparison={"path": a.comparison, "sha256": tr._sha256(a.comparison), "verdict": verdict,
                           "failed": failed, "abstained": abstained, "dates": times},
               inputs={"before_index": {"path": a.before_index, "sha256": tr._sha256(a.before_index),
                                        "product_id": b["product_id"]},
                       "after_index": {"path": a.after_index, "sha256": tr._sha256(a.after_index),
                                       "product_id": af["product_id"]}})
    if verdict != "pass":
        rep["status"] = "abstain"
        rep["errors"] = [f"the comparison is {verdict} (failed {failed}, abstained {abstained}): no change is "
                         "computed"]
        return 4
    with rasterio.open(b["outputs"]["index"]["path"]) as d:
        vb, prof = d.read(1).astype(np.float64), d.profile
    with rasterio.open(af["outputs"]["index"]["path"]) as d:
        va = d.read(1).astype(np.float64)
    fb, fa = np.isfinite(vb), np.isfinite(va)
    both = fb & fa
    diff = (vb - va) if a.difference == "before_minus_after" else (va - vb)
    diff = np.where(both, diff * a.scale, np.nan)
    px = {"total": int(vb.size), "valid_both": int(both.sum()), "valid_before_only": int((fb & ~fa).sum()),
          "valid_after_only": int((~fb & fa).sum()), "valid_neither": int((~fb & ~fa).sum())}
    if sum(v for k, v in px.items() if k != "total") != px["total"]:
        raise Refused(["pixel accounting failed"])
    tmp = out / "index_change.partial.tif"
    prof.update(dtype="float32", nodata=np.nan, compress="deflate")
    with rasterio.open(tmp, "w", **prof) as d:
        d.write(diff.astype("float32"), 1)
        d.update_tags(INDEX_CHANGE=f"{b['index']['name']} {a.difference} x {a.scale}")
    os.replace(tmp, out / "index_change.tif")
    v = diff[both]
    name = b["index"]["name"]
    rep.update(definition={"value": f"({'before - after' if a.difference == 'before_minus_after' else 'after - before'}"
                                    f") x {a.scale} of {name}",
                           "difference": a.difference, "scale": a.scale,
                           "common_name": f"d{name}" + (" (scaled x 1000)" if a.scale == 1000 else ""),
                           "sign": "positive where the index fell" if a.difference == "before_minus_after" else
                                   "positive where the index rose"},
               pixels=px, values={"min": float(v.min()) if v.size else None, "max": float(v.max()) if v.size else None,
                                  "mean": float(v.mean()) if v.size else None},
               outputs={"index_change": {"path": str(out / "index_change.tif"),
                                         "sha256": tr._sha256(out / "index_change.tif"), "dtype": "float32",
                                         "nodata": "NaN"}},
               analysable=px["valid_both"] > 0,
               unverified=["the index change is a change of reflectance, not of the ground: a dNBR is not a burn "
                           "severity until it is related to field data (CBI)",
                           "alignment rests on the comparison's evidence",
                           "phenology, sun angle and soil moisture between the dates also change the index"])
    return 0 if px["valid_both"] else 3


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before-index", required=True, help="spectral_index.json of the earlier acquisition")
    ap.add_argument("--after-index", required=True, help="spectral_index.json of the later acquisition")
    ap.add_argument("--comparison", required=True, help="comparability.json of the two acquisitions")
    ap.add_argument("--difference", required=True, choices=("before_minus_after", "after_minus_before"))
    ap.add_argument("--scale", required=True, type=int, choices=(1, 1000))
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    out = Path(os.path.abspath(a.out_dir))
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        print(f"refused: {out} exists (nothing was written)", file=sys.stderr)
        return 1
    rep = {"kind": "index_change", "schema_version": 1, "status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": tr._versions()}
    try:
        code = run(a, out, rep)
    except tr.SpecError as e:
        rep.update(status="failed", errors=e.args[0] if isinstance(e.args[0], list) else [str(e)])
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    tr._put_json(out / "index_change.json", rep)
    if code in (1, 4):
        print(("abstained:\n- " if code == 4 else "refused:\n- ") + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
