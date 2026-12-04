"""The change of one spectral index between two acquisitions (dNDVI, dNBR), only when their comparison passed.

    uvx --with numpy --with rasterio python index_change.py --before-index B/spectral_index.json \
        --after-index A/spectral_index.json --comparison CMP/comparability.json \
        --difference before_minus_after|after_minus_before --scale 1|1000 --out-dir NEW_DIR

The two indices come from spectral_indices.py and the comparison from compare_scenes.py (purpose
temporal_surface_reflectance) of the same reflectance files. Before anything is computed (a failure stops the run,
exit 1, no raster):
- both index provenances are spectral_index records of this schema_version with status ok, their index files match
  their SHA-256 and are one band of float32 with NaN NoData on the grid the provenance records;
- the index is known, its definition version and formula are this skill's, and the index, configuration, output
  grid, aggregation and denominator tolerance are the same on both dates; the two products differ. Indices of
  aggregated bands (two native resolutions) are not handled;
- the comparison is a scene_comparability record of this schema_version with status ok and purpose
  temporal_surface_reflectance; its two manifests exist and match the SHA-256 it records (no manifest, no dates: the
  run stops rather than go on without them);
- each role of the index (red and nir for NDVI) is bound to one band of the comparison through the manifests: the
  before and after reflectance files, their band name and number, the reflectance provenance and the quality mask
  provenance (SHA-256), and the product of each date; the set of SHA-256 alone does not bind roles or dates. The
  acquisition times are known and the before one is earlier;
- the AOI of the comparison and of both indices is one (the whole grid, or one AOI file by SHA-256), and the index
  grid is the comparison grid.
Then the comparison's verdict is recomputed from its required checks; the alignment evidence must come from the
current per-band check (values.coverage) and every measured report must be of a current method version and match its
SHA-256. A comparison that does not pass (fail, or abstain such as no alignment evidence or an earlier alignment
check) writes no raster: status abstain, exit 4. When it passes, the common valid-pixel mask is bound to it (its
provenance: an analysis mask, not a diagnostic one, of this comparison's SHA-256, grid, AOI and reflectance files; the
mask file's SHA-256) or the run stops.

The change is before - after or after - before (--difference, no default), times --scale (1, or 1000 for the
scaled dNBR of Key and Benson). dNBR is conventionally before - after (burned ground is positive); dNDVI is often
after - before; write which. A pixel has a change only inside the AOI, in the common valid mask and where both
indices are valid. The accounting: total = outside the AOI + inside; inside = not in the common mask (a compared
band invalid on a date) + in it; in it = the index invalid before only, after only, on both (the denominator rule)
+ the change computed. The index-only counts (valid on both dates, before only, after only, neither) are kept beside.

Outputs in NEW_DIR (created): index_change.tif (float32, NaN NoData) and index_change.json (definition, sign, scale,
the roles and their files, the dates and products, the comparison, its manifests, the alignment evidence and the
common mask with their SHA-256, the AOI, the grid, the accounting, the value summary, unverified points). The raster
is placed only when the record is complete. Exit 0 when written, 3 written with no valid change pixel, 4 when the
comparison did not pass, 1 on a refusal.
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
import spectral_indices as si  # noqa: E402
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 2
TEMPORAL = "temporal_surface_reflectance"
GRID_KEYS = ("crs", "transform", "width", "height")


class Refused(tr.SpecError):
    pass


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _grid(g):
    return {k: (g or {}).get(k) for k in GRID_KEYS}


def _raster_grid(path):
    import rasterio
    with rasterio.open(path) as d:
        nd = d.nodata
        return _grid(tr._grid(d)), d.count, d.dtypes[0], nd is not None and isinstance(nd, float) and np.isnan(nd)


def check_indices(b, a):
    errors = []
    for name, p in (("before", b), ("after", a)):
        if p.get("kind") != si.KIND or p.get("status") != "ok":
            errors.append(f"the {name} provenance is not a completed spectral index ({p.get('kind')}, "
                          f"{p.get('status')})")
            continue
        if p.get("schema_version") != si.SCHEMA_VERSION:
            errors.append(f"the {name} provenance has schema_version {p.get('schema_version')}, not "
                          f"{si.SCHEMA_VERSION}")
        f = Path(p["outputs"]["index"]["path"])
        if not f.is_file() or tr._sha256(f) != p["outputs"]["index"]["sha256"]:
            errors.append(f"the {name} index file {f} is not the one its provenance recorded (SHA-256)")
            continue
        g, count, dtype, nan = _raster_grid(f)
        if g != _grid(p.get("output_grid")):
            errors.append(f"the {name} index file's grid {g} is not the output grid its provenance records")
        if count != 1 or dtype != "float32" or not nan:
            errors.append(f"the {name} index file is {count} band(s) of {dtype} (NaN NoData {nan}), not one float32 "
                          "band with NaN NoData")
        idx = p.get("index") or {}
        if idx.get("name") not in si.INDICES:
            errors.append(f"the {name} index {idx.get('name')!r} is not one this skill defines")
        else:
            if idx.get("definition_version") != si.DEFINITION_VERSION:
                errors.append(f"the {name} index has definition version {idx.get('definition_version')}, not "
                              f"{si.DEFINITION_VERSION}")
            if idx.get("formula") != si.formula(idx["name"]):
                errors.append(f"the {name} index formula {idx.get('formula')!r} is not {si.formula(idx['name'])!r}")
        if (p.get("aggregation") or {}).get("applied"):
            errors.append(f"the {name} index aggregated bands of two native resolutions: a temporal change of such "
                          "indices is not handled here")
    if errors:
        return errors
    for what, get in (("index", lambda p: p["index"]["name"]),
                      ("definition version", lambda p: p["index"]["definition_version"]),
                      ("configuration", lambda p: p["index"]["configuration"]),
                      ("output grid", lambda p: _grid(p["output_grid"])),
                      ("aggregation", lambda p: {k: p["aggregation"][k] for k in ("applied", "method", "rule",
                                                                                   "factor")}),
                      ("denominator tolerance", lambda p: p["denominator_tolerance"]["value"])):
        if get(b) != get(a):
            errors.append(f"the two indices differ in their {what} ({get(b)} and {get(a)})")
    if b["product_id"] == a["product_id"]:
        errors.append("the two indices are of one product: there is no change between acquisitions")
    return errors


def check_comparison(cmp):
    if cmp.get("kind") != "scene_comparability" or cmp.get("status") != "ok":
        return [f"the comparison is not a completed comparability report ({cmp.get('kind')}, {cmp.get('status')})"]
    if cmp.get("schema_version") != cs.SCHEMA_VERSION:
        return [f"the comparison has schema_version {cmp.get('schema_version')}, not {cs.SCHEMA_VERSION}"]
    if cmp.get("purpose") != TEMPORAL:
        return [f"the comparison's purpose is {cmp.get('purpose')!r}, not {TEMPORAL}"]
    return []


def load_manifests(cmp):
    """The two manifests of the comparison, each matching the SHA-256 the comparison records."""
    man, errors = {}, []
    for side in cs.SCENES:
        rec = (cmp.get("manifests") or {}).get(side) or {}
        p = Path(rec.get("path") or "")
        if not rec.get("path") or not p.is_file():
            errors.append(f"the comparison's {side} manifest {rec.get('path')} does not exist: without it the "
                          "products, dates and band roles cannot be bound")
            continue
        if tr._sha256(p) != rec.get("sha256"):
            errors.append(f"the {side} manifest {p} is not the one the comparison recorded (SHA-256)")
            continue
        m = _load(p)
        if m.get("kind") != "scene_manifest" or m.get("scene") != side:
            errors.append(f"{p} is not the {side} scene manifest")
            continue
        man[side] = m
    return man, errors


def bind(b, a, man):
    """Errors when the comparison is not of these two indices' bands, by date and band role; and the roles."""
    errors, roles = [], {}
    for role in b["bands"]:
        rb, ra = b["bands"][role], a["bands"].get(role)
        if ra is None:
            errors.append(f"the after index has no role {role}")
            continue
        sb = rb["files"]["reflectance"]["sha256"]
        keys = [k for k, x in man["before"]["bands"].items() if x["files"]["reflectance"]["sha256"] == sb]
        if not keys:
            errors.append(f"the before index's {role} reflectance is not a before file of the comparison (another "
                          "file, or the dates swapped)")
            continue
        k = keys[0]
        roles[role] = {"comparison_band": k}
        for side, rec in (("before", rb), ("after", ra)):
            mb = man[side]["bands"][k]
            roles[role][side] = {"band_name": rec["band_name"], "band_number": rec["band_number"],
                                 **{f"{w}_sha256": (rec["files"].get(w) or {}).get("sha256")
                                    for w in ("reflectance", "provenance", "quality_mask_provenance")}}
            if rec["files"]["reflectance"]["sha256"] != mb["files"]["reflectance"]["sha256"]:
                errors.append(f"the {side} index's {role} reflectance is not the comparison's {side} file of the band "
                              f"{k} (another file, another band role, or the dates swapped)")
                continue
            if (rec["band_name"], rec["band_number"]) != (mb["band_name"], mb["band_number"]):
                errors.append(f"the {side} index's {role} is {rec['band_name']} (band number {rec['band_number']}), "
                              f"the comparison's band {k} is {mb['band_name']} (band number {mb['band_number']})")
            if rec["files"]["provenance"]["sha256"] != mb["files"]["provenance"]["sha256"]:
                errors.append(f"the {side} index's {role} reflectance provenance is not the comparison's (SHA-256)")
            if (rec["files"].get("quality_mask_provenance") or {}).get("sha256") != \
                    (mb["files"].get("quality_mask_provenance") or {}).get("sha256"):
                errors.append(f"the {side} index's {role} quality mask provenance is not the comparison's (SHA-256)")
    times = {}
    for side, p in (("before", b), ("after", a)):
        pid = man[side]["identity"]["product_id"]
        if p["product_id"] != pid:
            errors.append(f"the {side} index is of {p['product_id']}, the comparison's {side} scene of {pid}")
        t = (man[side]["fields"].get("acquisition_time") or {}).get("value")
        if not t:
            errors.append(f"the {side} manifest has no acquisition time: the change cannot be dated")
        times[side] = {"product_id": pid, "sensing_time": t}
    if not errors and cs._time(times["before"]["sensing_time"]) >= cs._time(times["after"]["sensing_time"]):
        errors.append("the before acquisition time is not earlier than the after one")
    return errors, roles, times


def _aoi_key(rec):
    rec = rec or {}
    return ("whole_grid",) if rec.get("whole_grid") else ("file", rec.get("sha256"))


def check_aoi_and_grid(b, a, cmp):
    errors = []
    keys = {n: _aoi_key(p.get("aoi")) for n, p in (("before index", b), ("after index", a), ("comparison", cmp))}
    if len(set(keys.values())) > 1:
        errors.append(f"the AOI of the comparison and of the indices are not one: {keys}")
    if _grid(b["output_grid"]) != _grid(cmp.get("grid")):
        errors.append(f"the index grid {_grid(b['output_grid'])} is not the comparison grid {_grid(cmp.get('grid'))}")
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


def alignment_evidence(cmp):
    """The comparison's alignment evidence; problems (abstain) and errors (refuse)."""
    vals = ((cmp.get("checks") or {}).get("alignment") or {}).get("values") or {}
    problems, errors = [], []
    if "coverage" not in vals:
        return {"coverage": None}, ["the comparison was made with an earlier alignment check (no per-band coverage): "
                                    "rerun compare_scenes.py"], []
    per = {}
    for k, x in (vals.get("per_band") or {}).items():
        per[k] = {"evidence_kind": x.get("evidence_kind")}
        if x.get("evidence_kind") != "measured_registration_report":
            continue
        per[k].update(method_version=x.get("method_version"), report=x.get("report"),
                      report_sha256=x.get("report_sha256"), verdict=x.get("verdict"))
        if x.get("method_version") not in cs.REGISTRATION_VERSIONS:
            problems.append(f"band {k}: the registration report is of method version {x.get('method_version')!r}, "
                            "not a current one: its verdict is not evidence under the current method")
            continue
        p = Path(x.get("report") or "")
        if not p.is_file() or tr._sha256(p) != x.get("report_sha256"):
            errors.append(f"band {k}: the registration report {p} is not the file the comparison bound (SHA-256)")
    return {"coverage": vals.get("coverage"), "measured_bands": vals.get("measured_bands"),
            "declared_bands": vals.get("declared_bands"), "per_band": per}, problems, errors


def bind_mask(cmp, cmp_sha):
    """The common valid-pixel mask of a passing comparison: (path, record) or (None, errors)."""
    errors = []
    mo = (cmp.get("outputs") or {}).get("mask") or {}
    mpp = (cmp.get("outputs") or {}).get("mask_provenance")
    if not mo or not mpp:
        return None, ["the comparison has no common valid-pixel mask"]
    if mo.get("use") != "analysis":
        return None, [f"the comparison's mask is {mo.get('use')} (diagnostic): it is not for analysis"]
    mpp = Path(mpp)
    if not mpp.is_file():
        return None, [f"the mask provenance {mpp} does not exist"]
    mp = _load(mpp)
    if mp.get("kind") != "common_valid_mask" or mp.get("status") != "ok":
        return None, [f"{mpp} is not a completed common valid mask provenance"]
    if mp.get("use") != "analysis":
        errors.append(f"the mask provenance says use {mp.get('use')!r}: a diagnostic mask is not used for analysis")
    if (mp.get("comparability_report") or {}).get("sha256") != cmp_sha:
        errors.append("the mask provenance is of another comparability report (SHA-256)")
    mask = Path((mp.get("output") or {}).get("path") or "")
    if not mask.is_file() or tr._sha256(mask) != (mp.get("output") or {}).get("sha256") or \
            mo.get("sha256") != (mp.get("output") or {}).get("sha256"):
        errors.append(f"the common valid mask {mask} is not the file its provenance and the comparison recorded "
                      "(SHA-256)")
    if _grid(mp.get("grid")) != _grid(cmp.get("grid")) or _aoi_key(mp.get("aoi")) != _aoi_key(cmp.get("aoi")):
        errors.append("the mask provenance's grid or AOI is not the comparison's")
    want = sorted((x["role"], x["sha256"]) for x in cmp.get("inputs", []) if x["role"].endswith("/reflectance"))
    got = sorted((x["role"], x["sha256"]) for x in mp.get("reflectance_inputs", []))
    if want != got:
        errors.append("the mask provenance's reflectance files and roles are not the comparison's")
    if errors:
        return None, errors
    return mask, {"path": str(mask), "sha256": mp["output"]["sha256"], "provenance": str(mpp),
                  "provenance_sha256": tr._sha256(mpp), "use": mp["use"]}


def aoi_inside(cmp, shape, grid):
    aoi = cmp.get("aoi") or {}
    if aoi.get("whole_grid"):
        return np.ones(shape, bool)
    from affine import Affine
    from rasterio.features import geometry_mask
    p = Path(aoi.get("path") or "")
    if not p.is_file() or tr._sha256(p) != aoi.get("sha256"):
        raise Refused([f"the comparison's AOI {p} is not the file it recorded (SHA-256)"])
    return geometry_mask(cs.qm._aoi_geometries(p), out_shape=shape, transform=Affine(*grid["transform"]),
                         invert=True, all_touched=False)


def run(a, out, rep):
    import rasterio
    cmp_path = Path(a.comparison)
    b, af, cmp = _load(a.before_index), _load(a.after_index), _load(cmp_path)
    for errors in (check_indices(b, af), check_comparison(cmp)):
        if errors:
            raise Refused(errors)
    man, errors = load_manifests(cmp)
    if errors:
        raise Refused(errors)
    errors, roles, times = bind(b, af, man)
    errors += check_aoi_and_grid(b, af, cmp)
    if errors:
        raise Refused(errors)
    verdict, failed, abstained = _verdict(cmp)
    evidence, problems, errors = alignment_evidence(cmp)
    if errors:
        raise Refused(errors)
    cmp_sha = tr._sha256(cmp_path)
    rep.update(index={k: b["index"][k] for k in ("name", "definition_version", "configuration", "formula")},
               roles=roles, aoi=cmp.get("aoi"), alignment_evidence=evidence,
               comparison={"path": str(cmp_path), "sha256": cmp_sha, "verdict": verdict, "failed": failed,
                           "abstained": abstained, "dates": times, "manifests": cmp["manifests"]},
               inputs={"before_index": {"path": a.before_index, "sha256": tr._sha256(a.before_index),
                                        "product_id": b["product_id"], "index_sha256": b["outputs"]["index"]["sha256"]},
                       "after_index": {"path": a.after_index, "sha256": tr._sha256(a.after_index),
                                       "product_id": af["product_id"],
                                       "index_sha256": af["outputs"]["index"]["sha256"]}})
    if verdict != "pass" or problems:
        rep["status"] = "abstain"
        rep["errors"] = ([f"the comparison is {verdict} (failed {failed}, abstained {abstained}): no change is "
                          "computed"] if verdict != "pass" else []) + problems
        return 4
    mask_path, mrec = bind_mask(cmp, cmp_sha)
    if mask_path is None:
        raise Refused(mrec)
    rep["common_valid_mask"] = mrec
    grid = _grid(cmp["grid"])
    with rasterio.open(b["outputs"]["index"]["path"]) as d:
        vb, prof = d.read(1).astype(np.float64), d.profile
    with rasterio.open(af["outputs"]["index"]["path"]) as d:
        va = d.read(1).astype(np.float64)
    with rasterio.open(mask_path) as d:
        m = d.read(1)
        if d.dtypes[0] != "uint8" or _grid(tr._grid(d)) != grid or not set(np.unique(m).tolist()) <= {0, 1}:
            raise Refused(["the common valid mask is not uint8 0 and 1 on the comparison grid"])
    inside = aoi_inside(cmp, vb.shape, grid)
    common = m == 1
    fb, fa = np.isfinite(vb), np.isfinite(va)
    if (common & ~inside).any() or ((fb | fa) & ~inside).any():
        raise Refused(["the common mask or an index has valid pixels outside the comparison's AOI"])
    ok = inside & common & fb & fa
    px = {"total": int(vb.size), "outside_aoi": int((~inside).sum()), "inside_aoi": int(inside.sum()),
          "not_common_valid": int((inside & ~common).sum()), "common_valid": int((inside & common).sum()),
          "index_invalid_before_only": int((common & ~fb & fa).sum()),
          "index_invalid_after_only": int((common & fb & ~fa).sum()),
          "index_invalid_both": int((common & ~fb & ~fa).sum()), "change_valid": int(ok.sum()),
          "valid_both": int((inside & fb & fa).sum()), "valid_before_only": int((inside & fb & ~fa).sum()),
          "valid_after_only": int((inside & ~fb & fa).sum()), "valid_neither": int((inside & ~fb & ~fa).sum()),
          "index_valid_both_outside_common_mask": int((inside & ~common & fb & fa).sum())}
    sums = [px["total"] == px["outside_aoi"] + px["inside_aoi"],
            px["inside_aoi"] == px["not_common_valid"] + px["common_valid"],
            px["common_valid"] == px["index_invalid_before_only"] + px["index_invalid_after_only"]
            + px["index_invalid_both"] + px["change_valid"],
            px["inside_aoi"] == px["valid_both"] + px["valid_before_only"] + px["valid_after_only"] + px["valid_neither"]]
    if not all(sums):
        raise Refused([f"pixel accounting failed: {px}"])
    diff = (vb - va) if a.difference == "before_minus_after" else (va - vb)
    diff = np.where(ok, diff * a.scale, np.nan)
    tmp = out / "index_change.partial.tif"
    prof.update(dtype="float32", nodata=np.nan, compress="deflate")
    with rasterio.open(tmp, "w", **prof) as d:
        d.write(diff.astype("float32"), 1)
        d.update_tags(INDEX_CHANGE=f"{b['index']['name']} {a.difference} x {a.scale}")
    v = diff[ok]
    name = b["index"]["name"]
    declared = evidence.get("coverage") != "measured_all_bands"
    rep.update(definition={"value": f"({'before - after' if a.difference == 'before_minus_after' else 'after - before'}"
                                    f") x {a.scale} of {name}",
                           "difference": a.difference, "scale": a.scale,
                           "common_name": f"d{name}" + (" (scaled x 1000)" if a.scale == 1000 else ""),
                           "sign": "positive where the index fell" if a.difference == "before_minus_after" else
                                   "positive where the index rose"},
               pixels=px,
               pixels_note="change_valid: inside the AOI, in the comparison's common valid mask and valid on both "
                           "dates; not_common_valid: a compared band invalid on a date (quality mask, fill); "
                           "index_invalid_*: excluded by the index's denominator rule; valid_*: the indices alone",
               values={"min": float(v.min()) if v.size else None, "max": float(v.max()) if v.size else None,
                       "mean": float(v.mean()) if v.size else None},
               outputs={"index_change": {"path": str(out / "index_change.tif"), "sha256": tr._sha256(tmp),
                                         "dtype": "float32", "nodata": "NaN", "grid": grid}},
               analysable=px["change_valid"] > 0,
               unverified=["the index change is a change of reflectance, not of the ground: a dNBR is not a burn "
                           "severity until it is related to field data (CBI)",
                           ("the alignment of some bands is declared by the analyst, not measured"
                            if declared else "the alignment was measured on windows of each band; it is not a "
                                             "guarantee over every pixel of the AOI"),
                           "phenology, vegetation state, soil moisture, sun angle and residual cloud or shadow "
                           "between the dates also change the index"])
    os.replace(tmp, out / "index_change.tif")
    return 0 if px["change_valid"] else 3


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
    rep = {"kind": "index_change", "schema_version": SCHEMA_VERSION, "status": "ok", "errors": [], "args": vars(a),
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
    if code in (1, 4):
        for p in (out / "index_change.partial.tif", out / "index_change.tif"):
            p.unlink(missing_ok=True)
        rep.pop("outputs", None)
    tr._put_json(out / "index_change.json", rep)
    if code in (1, 4):
        print(("abstained:\n- " if code == 4 else "refused:\n- ") + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
