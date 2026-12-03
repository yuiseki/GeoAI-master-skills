"""Composite three or more optical acquisitions of one satellite, sensor and processing into a per-pixel temporal
median of surface reflectance, and write how many valid observations of which period every pixel rests on.

    uvx --with numpy --with rasterio python temporal_composite.py --spec COMPOSITE_SPEC.json --out-dir NEW_DIR

The spec (JSON, schema_version 1; assets/composite-spec-example.json) states the purpose and its rationale, the
period (UTC, start included, end excluded), the AOI, the satellite and the sensor, the bands, the observations (per
band the reflectance GeoTIFF from to_reflectance.py, its provenance and the provenance of its quality mask, and the
product metadata), the comparability reports of compare_scenes.py for every pair of observations, the minimum number
of valid observations with its rationale, the method and the memory budget with its rationale. Relative paths are
read from the spec's directory.

Before any pixel is read, the run stops on any failure: fewer than three observations; a sensing time that is not
read from the product metadata (a STAC datetime is defined by the distributor and is not used); an observation
outside the period; two observations of one acquisition (one product from two distributors, or an original and its
reprocessing: nothing is chosen silently); another satellite, sensor or processing; bands of different native
resolutions; and, for every pair, the checks of compare_scenes.py on the files as they are now (provenance and
SHA-256, radiometry, bands, sensor, processing, acquisition identity, grid, native resolution in a metre CRS, quality
mask rules). Every pair must have a temporal_surface_reflectance comparison whose purpose, required checks, files per
role (scene and band), manifests (product and sensing time), bands and AOI are those of the composite; the same set
of SHA-256 in other roles is refused. When a comparison does not pass (fail, or abstain such as no alignment
evidence), nothing is composited (status not_comparable). Requiring every pair to pass is this version's
conservative rule, not a condition of compositing in general.

Per pixel p and band b, with T(p) the observations whose reflectance is finite in every band at p (the final valid
pixels after the conversion, not the quality mask alone): C_b(p) = median {R_b(t, p) : t in T(p)}, the mean of the
two middle values when |T(p)| is even, computed in float64. One set T(p) serves every band. Pixels are not limited
to the observations valid everywhere. Negative values and values above 1 are kept, and invalid pixels never become 0.
Where |T(p)| is below the minimum, the composite is NaN. The band medians may come from different acquisitions: the
composite is not an observation at any time, and its spectrum may never have been observed.

Outputs in NEW_DIR (created by the run; an existing directory is refused): composite_<band>.tif (float32, NaN
NoData), valid_observation_count.tif, first_valid_observation.tif, last_valid_observation.tif (uint16; observation
numbers 1.. in order of sensing time, 0 none; 65535 NoData outside the AOI), temporal_span_days.tif (float32; 0 for
one observation, NaN for none and outside the AOI), composite_valid_mask.tif (uint8, 1 at or above the minimum, 0
elsewhere, no NoData) and composite.json (the provenance). Exit status 0 when written with valid composite pixels, 3
when written with none (analysable false), 4 when a comparison does not pass (no raster), 1 on a refusal (no
raster). Pixels are read and computed in blocks whose arrays fit the memory budget (the interpreter is not counted);
when even one pixel does not fit, the run stops.
"""
import argparse
import datetime
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_scenes as cs  # noqa: E402
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 1
KIND = "temporal_composite"
TEMPORAL = "temporal_surface_reflectance"
MIN_OBSERVATIONS = 3
OUTSIDE_AOI = 65535
GDAL_CACHE_BYTES = 16 * 2 ** 20
STATISTIC, EVEN_RULE = "median", "mean_of_the_two_middle_values"
PAIR_CHECKS = ("provenance", "radiometry", "bands", "sensor", "processing", "acquisition_identity", "grid",
               "native_resolution", "quality_mask")
TIME_SOURCES = ("granule metadata", "product metadata")
FILES = ("reflectance", "provenance", "quality_mask_provenance")
NOT_AN_OBSERVATION = ("the composite is not an observation at any time: each band's value is the median of several "
                      "acquisitions, the bands of one pixel may come from different acquisitions, and the spectrum "
                      "may never have been observed")


class CompositeError(tr.SpecError):
    pass


def output_names(bands):
    return [f"composite_{b}.tif" for b in bands] + [
        "valid_observation_count.tif", "first_valid_observation.tif", "last_valid_observation.tif",
        "temporal_span_days.tif", "composite_valid_mask.tif", "composite.json"]


# The spec

def _utc(text):
    """An aware UTC datetime from ISO 8601 text with an explicit zone, else None."""
    if not isinstance(text, str) or not (text.endswith("Z") or text[-6:-5] in "+-" and text[-3:-2] == ":"):
        return None
    t = cs._time(text)
    return t.astimezone(datetime.timezone.utc) if t else None


def _stated(x):
    return isinstance(x, str) and bool(x.strip())


def spec_errors(spec):
    """Errors of the spec's structure (the files are checked later)."""
    e = []
    if spec.get("schema_version") != SCHEMA_VERSION:
        e.append(f"schema_version {spec.get('schema_version')} is not {SCHEMA_VERSION}")
    if not (_stated(spec.get("purpose")) and _stated(spec.get("purpose_rationale"))):
        e.append("purpose and purpose_rationale must be stated")
    per = spec.get("period")
    if not isinstance(per, dict):
        e.append("period must be stated: {start, end, rationale} in UTC, start included, end excluded")
    else:
        s, t = _utc(per.get("start")), _utc(per.get("end"))
        if s is None or t is None:
            e.append("period start and end must be ISO 8601 times in UTC with an explicit zone (Z or +00:00)")
        elif not s < t:
            e.append(f"period start {per.get('start')} is not before its end {per.get('end')}")
        if not _stated(per.get("rationale")):
            e.append("period needs a rationale")
    aoi = spec.get("aoi")
    if not isinstance(aoi, dict) or not ((aoi.get("whole_grid") is True and _stated(aoi.get("rationale")))
                                         or (aoi.get("path") and aoi.get("crs"))):
        e.append("aoi must be stated: {whole_grid: true, rationale} or {path, crs} of GeoJSON polygons")
    platform = spec.get("platform")
    if platform not in cs.SENSOR_FAMILY:
        e.append(f"platform {platform!r} must be one satellite of {sorted(cs.SENSOR_FAMILY)}")
    elif spec.get("sensor") != cs.SENSOR_FAMILY[platform]:
        e.append(f"sensor {spec.get('sensor')!r} must be the sensor of {platform} ({cs.SENSOR_FAMILY[platform]})")
    bands = spec.get("bands")
    if not (isinstance(bands, list) and bands and all(_stated(b) for b in bands) and len(set(bands)) == len(bands)):
        e.append("bands must list the bands by the names the observations use")
    obs = spec.get("observations")
    if not (isinstance(obs, list) and len(obs) >= MIN_OBSERVATIONS):
        e.append("observations must list at least three acquisitions")
    if not (isinstance(spec.get("comparisons"), list) and all(_stated(c) for c in spec["comparisons"])):
        e.append("comparisons must list the comparability reports (compare_scenes.py) of every pair")
    mv = spec.get("minimum_valid_observations")
    if not isinstance(mv, dict):
        e.append("minimum_valid_observations must be stated: {value, rationale}; there is no default")
    else:
        v = mv.get("value")
        if not isinstance(v, int) or isinstance(v, bool):
            e.append(f"minimum_valid_observations {v!r} must be an integer")
        elif v < 1:
            e.append(f"minimum_valid_observations {v} must be at least 1")
        elif isinstance(obs, list) and v > len(obs):
            e.append(f"minimum_valid_observations {v} is more than the {len(obs)} observations")
        if not _stated(mv.get("rationale")):
            e.append("minimum_valid_observations needs a rationale")
    m = spec.get("method")
    if not isinstance(m, dict):
        e.append("method must be stated: {statistic: median, even_count_rule: mean_of_the_two_middle_values, "
                 "rationale}")
    else:
        if m.get("statistic") != STATISTIC or m.get("even_count_rule") != EVEN_RULE:
            e.append(f"method: only the median with the {EVEN_RULE} rule is implemented (not "
                     f"{m.get('statistic')!r}, {m.get('even_count_rule')!r})")
        if not _stated(m.get("rationale")):
            e.append("method needs a rationale")
    b = spec.get("memory_budget_bytes")
    if not (isinstance(b, dict) and isinstance(b.get("value"), int) and not isinstance(b.get("value"), bool)
            and b["value"] > 0 and _stated(b.get("rationale"))):
        e.append("memory_budget_bytes must be stated: {value (bytes, an integer above 0), rationale}")
    return e


# Identity of acquisitions

def acquisition_identity(product_id):
    """The acquisition a product ID records (satellite, datatake time or date, orbit or path/row, tile); the same for
    one product from two distributors and for an original and its reprocessing. None when it cannot be read."""
    return cs.acquisition_key(product_id)


def duplicates(labelled_keys):
    """Groups of labels that share one acquisition (keys that are None are not grouped here)."""
    seen = {}
    for label, key in labelled_keys:
        if key is not None:
            seen.setdefault(tuple(key), []).append(label)
    return [v for v in seen.values() if len(v) > 1]


# The temporal median

def median_block(stack, valid):
    """stack: float64 (observations, bands, rows, cols) in order of sensing time; valid: bool (observations, rows,
    cols), True where every band is finite. The stack is overwritten (invalid values become NaN, then it is sorted
    along the observations). Returns the median per band, the count and the first and last valid observation
    numbers (1-based; 0 when none)."""
    n = stack.shape[0]
    count = valid.sum(axis=0, dtype=np.int64)
    has = count > 0
    first = np.where(has, np.argmax(valid, axis=0) + 1, 0)
    last = np.where(has, n - np.argmax(valid[::-1], axis=0), 0)
    np.copyto(stack, np.nan, where=~valid[:, None, :, :])
    stack.sort(axis=0)                                      # NaN last; the valid values first, in order
    lo = np.maximum(count - 1, 0) // 2
    hi = count // 2
    med = np.take_along_axis(stack, lo[None, None], axis=0)[0]
    med += np.take_along_axis(stack, hi[None, None], axis=0)[0]
    med /= 2                                                # (x + x) / 2 is x; even counts: the mean of the two
    med[:, ~has] = np.nan
    return {"median": med, "count": count, "first": first, "last": last}


def span_days(first, last, days):
    """Days from the first to the last valid observation; 0 for one, NaN for none. days: offsets of the
    observations in days, in order."""
    days = np.asarray(days, dtype=np.float64)
    f, la = np.maximum(first - 1, 0), np.maximum(last - 1, 0)
    return np.where(first > 0, days[la] - days[f], np.nan)


def bytes_per_pixel(n_obs, n_bands):
    """Bytes of the arrays one pixel of a block needs at the peak: the float64 stack of every observation and band,
    the valid flags, the read buffer, the sort, the medians and their temporaries, the counts, the observation
    numbers, the span, the outputs and the accounting."""
    return 8 * n_obs * n_bands + 2 * n_obs + 40 * n_bands + 256


def plan_blocks(width, height, n_obs, n_bands, budget, shape=None):
    per = bytes_per_pixel(n_obs, n_bands)
    pixels = (budget - GDAL_CACHE_BYTES) // per
    if pixels < 1:
        raise CompositeError([f"the memory budget of {budget} bytes cannot hold the GDAL cache ({GDAL_CACHE_BYTES} "
                              f"bytes) and the arrays of one pixel ({per} bytes for {n_obs} observations and "
                              f"{n_bands} bands); nothing is approximated to fit"])
    if shape is not None:
        rows, cols = min(int(shape[0]), height), min(int(shape[1]), width)
        if rows < 1 or cols < 1 or rows * cols > pixels:
            raise CompositeError([f"the block shape {list(shape)} needs {rows * cols * per} bytes of arrays, above "
                                  f"the memory budget ({pixels} pixels of {per} bytes after the GDAL cache)"])
    else:
        cols = min(width, pixels)
        rows = max(1, min(height, pixels // cols))
    return rows, cols, {"budget_bytes": budget, "gdal_cache_bytes": GDAL_CACHE_BYTES, "bytes_per_pixel": per,
                        "bytes_per_pixel_formula": "8 x observations x bands + 2 x observations + 40 x bands + 256",
                        "block_shape": [rows, cols], "estimated_bytes_per_block": GDAL_CACHE_BYTES + rows * cols * per,
                        "not_counted": "the Python interpreter, the imported libraries and GDAL's own state"}


def process_block(srcs, window, inside, days, minimum):
    """Read one window of every observation and band, and compute the composite and the accounting of the window.
    srcs: per observation (in order of sensing time) the open band files."""
    n, nb = len(srcs), len(srcs[0])
    h, w = int(window.height), int(window.width)
    stack = np.empty((n, nb, h, w), dtype=np.float64)
    valid = np.empty((n, h, w), dtype=bool)
    band_invalid = np.zeros((n, nb), dtype=np.int64)
    for i, bands in enumerate(srcs):
        valid[i] = True
        for b, src in enumerate(bands):
            stack[i, b] = src.read(1, window=window)
            fin = np.isfinite(stack[i, b])
            band_invalid[i, b] = int(np.count_nonzero(inside & ~fin))
            valid[i] &= fin
    valid &= inside[None]
    per_obs = valid.sum(axis=(1, 2), dtype=np.int64)
    r = median_block(stack, valid)
    del stack
    count = r["count"]
    ok = inside & (count >= minimum)
    comp = r["median"].astype(np.float32)
    comp[:, ~ok] = np.nan
    span = span_days(r["first"], r["last"], days)
    seen = inside & (count > 0)
    pairs = (r["first"] * (n + 1) + r["last"])
    out = {
        "composite": comp,
        "count": np.where(inside, count, OUTSIDE_AOI).astype(np.uint16),
        "first": np.where(inside, r["first"], OUTSIDE_AOI).astype(np.uint16),
        "last": np.where(inside, r["last"], OUTSIDE_AOI).astype(np.uint16),
        "span": np.where(inside, span, np.nan).astype(np.float32),
        "mask": ok.astype(np.uint8)}
    stats = {"pixels": int(inside.size), "inside": int(np.count_nonzero(inside)),
             "histogram": np.bincount(count[inside], minlength=n + 1)[:n + 1],
             "per_observation": per_obs, "band_invalid": band_invalid,
             "pairs": np.bincount(pairs[seen], minlength=(n + 1) ** 2),
             "pairs_valid": np.bincount(pairs[ok], minlength=(n + 1) ** 2),
             "zero": int(np.count_nonzero(inside & (count == 0))),
             "below": int(np.count_nonzero(inside & (count > 0) & (count < minimum))), "at_or_above": int(
                 np.count_nonzero(ok))}
    vals = []
    for b in range(nb):
        v = comp[b][ok].astype(np.float64)
        vals.append({"n": int(v.size), "min": float(v.min()) if v.size else None,
                     "max": float(v.max()) if v.size else None, "negative": int(np.count_nonzero(v < 0)),
                     "above_one": int(np.count_nonzero(v > 1))})
    stats["values"] = vals
    return out, stats


# Reading and checking the observations

def _manifests(spec, base):
    mans, refl = [], []
    for i, scene in enumerate(spec["observations"]):
        m, r = cs.build_manifest(f"observation {i + 1} (as given)", scene, base, spec["bands"])
        mans.append(m)
        refl.append(r)
    return mans, refl


def _record(m, bands):
    t = m["fields"].get("acquisition_time") or {}
    return {"product_id": m["identity"]["product_id"], "item_id": m["identity"]["item_id"],
            "provider": m["identity"]["provider"], "collection": m["identity"]["collection"],
            "platform": m["platform"], "sensor": m["sensor_family"], "processing": cs._processing_key(m),
            "acquisition_key": m["acquisition_key"], "sensing_time": t.get("value"),
            "sensing_time_source": t.get("source"),
            "stac_datetime": (m["fields"].get("stac_datetime") or {}).get("value"),
            "files": {b: {w: (m["bands"][b]["files"][w] or {}).get("sha256") for w in FILES} for b in bands},
            "paths": {b: {w: (m["bands"][b]["files"][w] or {}).get("path") for w in FILES} for b in bands}}


def identity_errors(spec, mans, recs, ctx):
    errors = []
    for i, r in enumerate(recs):
        src = r["sensing_time_source"] or ""
        if r["sensing_time"] is None or cs._time(r["sensing_time"]) is None or not src.startswith(TIME_SOURCES):
            errors.append(f"{r['product_id']}: the sensing time is not read from the product metadata (source "
                          f"{src or 'none'}); a STAC datetime is defined by the distributor and is not used")
        if r["acquisition_key"] is None:
            errors.append(f"{r['product_id']}: the acquisition cannot be read from the product ID, so duplicates "
                          "cannot be ruled out")
    found = duplicates([(r["product_id"] + f" ({r['provider']}, item {r['item_id']})", r["acquisition_key"])
                        for r in recs])
    ctx["duplicates"] = {"rule": "one acquisition (satellite, datatake time, relative orbit, tile; Landsat: "
                                 "satellite, date, path/row) from the product ID: one product from two distributors "
                                 "and an original and its reprocessing are one acquisition", "found": found}
    for g in found:
        errors.append(f"the same acquisition appears more than once: {g}; one acquisition is one observation, and "
                      "none of them is chosen here")
    per = spec["period"]
    start, end = _utc(per["start"]), _utc(per["end"])
    for r in recs:
        t = cs._time(r["sensing_time"])
        if t is not None and not (start <= t < end):
            errors.append(f"{r['product_id']}: sensed at {r['sensing_time']}, outside the period [{per['start']}, "
                          f"{per['end']})")
    for r in recs:
        if r["platform"] != spec["platform"]:
            errors.append(f"{r['product_id']}: platform {r['platform']}, not {spec['platform']}")
        if r["sensor"] != spec["sensor"]:
            errors.append(f"{r['product_id']}: sensor {r['sensor']}, not {spec['sensor']}")
    procs = {json.dumps(r["processing"], sort_keys=True) for r in recs}
    if len(procs) > 1 or any(v is None for r in recs for v in r["processing"].values()):
        errors.append(f"the processing must be one and known: {sorted(procs)}")
    natives = {b: mans[0]["bands"][b]["native_resolution_m"] for b in spec["bands"]}
    if None in natives.values() or len(set(natives.values())) > 1:
        errors.append(f"the bands must share one known native resolution (no resampling here): {natives}")
    return errors


def pair_audit(mans, order):
    """compare_scenes.py's checks for every pair of observations, on the files as they are now."""
    problems, done = [], []
    for a in range(len(order)):
        for b in range(a + 1, len(order)):
            m = {"before": mans[order[a]], "after": mans[order[b]]}
            checks = {"provenance": cs.check_provenance(m), "radiometry": cs.check_radiometry(m),
                      "bands": cs.check_bands(m), "sensor": cs.check_sensor(m, {}),
                      "processing": cs.check_processing(m, {}, TEMPORAL),
                      "acquisition_identity": cs.check_acquisition_identity(m, TEMPORAL),
                      "grid": cs.check_grid(m), "native_resolution": cs.check_native_resolution(m),
                      "quality_mask": cs.check_quality_mask(m)}
            for k in PAIR_CHECKS:
                if checks[k]["verdict"] != "pass":
                    problems.append(f"observations {a + 1} and {b + 1}: {k} {checks[k]['verdict']}: "
                                    f"{checks[k]['reason']}")
            done.append([a + 1, b + 1])
    return problems, done


# The comparisons

def _aoi_record(aoi, base):
    if aoi.get("whole_grid"):
        return {"whole_grid": True, "rationale": aoi.get("rationale")}
    p = Path(aoi["path"]) if Path(aoi["path"]).is_absolute() else base / aoi["path"]
    if not p.is_file():
        raise CompositeError([f"the AOI {p} does not exist"])
    return {**cs._file(p), "crs": aoi["crs"], "rationale": aoi.get("rationale"),
            "rule": "pixel centre inside the polygon (GDAL rasterize, all_touched false)"}


def _same_aoi(a, b):
    if not a or not b:
        return False
    if a.get("whole_grid") or b.get("whole_grid"):
        return bool(a.get("whole_grid")) and bool(b.get("whole_grid"))
    from rasterio.crs import CRS
    return a.get("sha256") == b.get("sha256") and CRS.from_user_input(a["crs"]) == CRS.from_user_input(b["crs"])


def binding_problems(roles, manifests, before, after, bands):
    """Problems when a comparison's files per role (scene/band/file) and its manifests (product, sensing time) are
    not those of the two observations. The same set of SHA-256 in other roles is a problem."""
    problems = []
    for side, o in (("before", before), ("after", after)):
        for b in bands:
            for w in FILES:
                got, want = roles.get(f"{side}/{b}/{w}"), o["files"][b][w]
                if got != want:
                    problems.append(f"the comparison's {side} {b} {w} is not the {b} {w} of observation "
                                    f"{o['number']} (another file or another band role)")
        man = manifests.get(side) or {}
        if man.get("product_id") != o["product_id"]:
            problems.append(f"the comparison's {side} manifest is of the product {man.get('product_id')}, not "
                            f"{o['product_id']}")
        ta, tb = cs._time(man.get("acquisition_time")), cs._time(o["sensing_time"])
        if ta is None or ta != tb:
            problems.append(f"the comparison's {side} sensing time {man.get('acquisition_time')} is not "
                            f"{o['sensing_time']} of observation {o['number']}")
    return problems


def _verdict(report):
    required = cs.REQUIRED[TEMPORAL]
    checks = report.get("checks") or {}
    v = {k: (checks.get(k) or {}).get("verdict") for k in required}
    failed = [k for k in required if v[k] == "fail"]
    abstained = [k for k in required if v[k] != "fail" and v[k] != "pass"]
    verdict = "fail" if failed else "abstain" if abstained else "pass"
    if verdict == "pass" and (report.get("overall") or {}).get("verdict") != "pass":
        verdict = (report.get("overall") or {}).get("verdict") or "abstain"
    return verdict, failed, abstained


def bind_comparisons(spec, base, obs, bands, aoi_rec):
    """Every pair of observations must have one temporal comparison of exactly these files in these roles."""
    errors, pairs = [], {}
    by_set = {}
    for o in obs:
        by_set.setdefault(frozenset(o["files"][b]["reflectance"] for b in bands), []).append(o)
    for c in spec["comparisons"]:
        p = Path(c) if Path(c).is_absolute() else base / c
        if not p.is_file():
            errors.append(f"the comparison {p} does not exist")
            continue
        rep = json.loads(cs._text(p))
        tag = f"comparison {p}"
        if rep.get("kind") != "scene_comparability" or rep.get("status") != "ok" or \
                rep.get("schema_version") != cs.SCHEMA_VERSION:
            errors.append(f"{tag} is not a completed comparability report (kind {rep.get('kind')!r}, status "
                          f"{rep.get('status')!r})")
            continue
        if rep.get("purpose") != TEMPORAL:
            errors.append(f"{tag} has the purpose {rep.get('purpose')!r}, not {TEMPORAL}")
            continue
        if (rep.get("overall") or {}).get("required") != cs.REQUIRED[TEMPORAL]:
            errors.append(f"{tag} required other checks ({(rep.get('overall') or {}).get('required')})")
            continue
        roles = {x["role"]: x["sha256"] for x in rep.get("inputs", []) if x.get("role", "").count("/") == 2}
        sides = {}
        for side in cs.SCENES:
            key = frozenset(v for k, v in roles.items() if k.startswith(side + "/") and k.endswith("/reflectance"))
            sides[side] = by_set.get(key, [None])[0]
        if None in sides.values():
            errors.append(f"{tag} is not of these observations (its reflectance files differ)")
            continue
        if set((rep.get("spec") or {}).get("bands") or []) != set(bands):
            errors.append(f"{tag} compared the bands {(rep.get('spec') or {}).get('bands')}, not {bands}")
            continue
        if not _same_aoi(rep.get("aoi"), aoi_rec):
            errors.append(f"{tag} was made over another AOI ({rep.get('aoi')}) than the composite's ({aoi_rec})")
            continue
        manifests = {}
        for side in cs.SCENES:
            mr = (rep.get("manifests") or {}).get(side) or {}
            mp = Path(mr.get("path") or "")
            if not mp.is_file() or tr._sha256(mp) != mr.get("sha256"):
                errors.append(f"{tag}: the {side} manifest {mp} is not the one the report recorded (SHA-256)")
                continue
            man = json.loads(cs._text(mp))
            manifests[side] = {"product_id": man["identity"]["product_id"],
                               "acquisition_time": (man["fields"].get("acquisition_time") or {}).get("value")}
        bad = binding_problems(roles, manifests, sides["before"], sides["after"], bands)
        if bad:
            errors += [f"{tag}: {x}" for x in bad]
            continue
        pair = (sides["before"]["number"], sides["after"]["number"])
        if pair[0] >= pair[1]:
            errors.append(f"{tag}: its before (observation {pair[0]}) is not earlier than its after ({pair[1]})")
            continue
        if pair in pairs:
            errors.append(f"{tag}: the pair {list(pair)} has more than one comparison")
            continue
        verdict, failed, abstained = _verdict(rep)
        pairs[pair] = {"pair": list(pair), "report": str(p), "sha256": tr._sha256(p), "verdict": verdict,
                       "reported_verdict": (rep.get("overall") or {}).get("verdict"), "failed": failed,
                       "abstained": abstained}
    n = len(obs)
    missing = [[i, j] for i in range(1, n + 1) for j in range(i + 1, n + 1) if (i, j) not in pairs]
    if missing:
        errors.append(f"no temporal comparison for the pairs {missing}: every pair of observations needs one")
    return errors, [pairs[k] for k in sorted(pairs)]


# The run

def _histogram_median(hist, keys):
    total = int(sum(hist))
    if total == 0:
        return None
    lo, hi = (total - 1) // 2, total // 2
    acc, vals = 0, {}
    for k, c in zip(keys, hist):
        for target in (lo, hi):
            if target not in vals and acc <= target < acc + c:
                vals[target] = k
        acc += c
    return (vals[lo] + vals[hi]) / 2


def _span_summary(pair_hist, n, days):
    spans = {}
    for code, c in enumerate(pair_hist):
        if c:
            f, la = divmod(code, n + 1)
            d = round(float(days[la - 1] - days[f - 1]), 6)
            spans[d] = spans.get(d, 0) + int(c)
    keys = sorted(spans)
    return {"histogram": {str(k): spans[k] for k in keys}, "pixels": sum(spans.values()),
            "min": keys[0] if keys else None, "max": keys[-1] if keys else None,
            "median": _histogram_median([spans[k] for k in keys], keys)}


def compose(spec, base, out_dir, block_shape, ctx, temps):
    import rasterio
    from affine import Affine
    from rasterio.features import geometry_mask
    from rasterio.windows import Window
    bands = spec["bands"]
    mans, refl = _manifests(spec, base)
    recs = [_record(m, bands) for m in mans]
    order = sorted(range(len(recs)), key=lambda i: (cs._time(recs[i]["sensing_time"]) or datetime.datetime.max.
                                                    replace(tzinfo=datetime.timezone.utc), recs[i]["product_id"]))
    obs = []
    for num, i in enumerate(order, 1):
        obs.append({"number": num, "given_as": i + 1, **recs[i]})
    ctx["observations"] = [{**o, "files_sha256": o["files"]} for o in obs]
    for o in ctx["observations"]:
        del o["files"]
    errors = identity_errors(spec, mans, recs, ctx)
    audit, done = pair_audit(mans, order)
    errors += audit
    if errors:
        raise CompositeError(errors)
    ctx["audit"] = {"pairs": done, "checks": list(PAIR_CHECKS), "verdict": "pass",
                    "note": "compare_scenes.py's checks on the files as they are at the composite"}
    aoi_rec = _aoi_record(spec["aoi"], base)
    ctx["aoi"] = aoi_rec
    errors, pairs = bind_comparisons(spec, base, obs, bands, aoi_rec)
    ctx["comparisons"] = {"rule": "every pair of observations has a temporal_surface_reflectance comparison of "
                                  "these files in these roles, and every one passes (this version's conservative "
                                  "rule)", "pairs": pairs}
    if errors:
        raise CompositeError(errors)
    if any(p["verdict"] != "pass" for p in pairs):
        return "not_comparable"
    grid = mans[0]["bands"][bands[0]]["grid"]
    width, height = grid["width"], grid["height"]
    n, nb = len(obs), len(bands)
    rows, cols, memory = plan_blocks(width, height, n, nb, spec["memory_budget_bytes"]["value"], block_shape)
    memory["budget_rationale"] = spec["memory_budget_bytes"]["rationale"]
    ctx["memory"] = memory
    t0 = cs._time(obs[0]["sensing_time"])
    days = np.array([(cs._time(o["sensing_time"]) - t0).total_seconds() / 86400 for o in obs])
    minimum = spec["minimum_valid_observations"]["value"]
    transform = Affine(*grid["transform"])
    geoms = None if spec["aoi"].get("whole_grid") else cs.qm._aoi_geometries(Path(aoi_rec["path"]))
    names = output_names(bands)
    tiled = {"tiled": True, "blockxsize": 256, "blockysize": 256} if width >= 256 and height >= 256 else {}
    base_prof = {"driver": "GTiff", "count": 1, "crs": grid["crs"], "transform": transform, "width": width,
                 "height": height, "compress": "deflate", **tiled}
    kinds = {**{f"composite_{b}.tif": ("float32", float("nan")) for b in bands},
             "valid_observation_count.tif": ("uint16", OUTSIDE_AOI), "first_valid_observation.tif": ("uint16",
                                                                                                      OUTSIDE_AOI),
             "last_valid_observation.tif": ("uint16", OUTSIDE_AOI), "temporal_span_days.tif": ("float32",
                                                                                              float("nan")),
             "composite_valid_mask.tif": ("uint8", None)}
    for name in names[:-1]:
        fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=f".{name}.", suffix=".partial.tif")
        os.close(fd)
        temps[name] = Path(tmp)
    acc = {"pixels": 0, "inside": 0, "zero": 0, "below": 0, "at_or_above": 0,
           "histogram": np.zeros(n + 1, np.int64), "per_observation": np.zeros(n, np.int64),
           "band_invalid": np.zeros((n, nb), np.int64), "pairs": np.zeros((n + 1) ** 2, np.int64),
           "pairs_valid": np.zeros((n + 1) ** 2, np.int64)}
    values = [{"n": 0, "min": None, "max": None, "negative": 0, "above_one": 0} for _ in bands]
    blocks = 0
    with rasterio.Env(GDAL_CACHEMAX=GDAL_CACHE_BYTES):
        srcs = [[rasterio.open(refl[i][b]) for b in bands] for i in order]
        dsts = {}
        try:
            for name in names[:-1]:
                dt, nd = kinds[name]
                dsts[name] = rasterio.open(temps[name], "w", **base_prof, dtype=dt, nodata=nd)
            for r0 in range(0, height, rows):
                for c0 in range(0, width, cols):
                    win = Window(c0, r0, min(cols, width - c0), min(rows, height - r0))
                    h, w = int(win.height), int(win.width)
                    inside = np.ones((h, w), bool) if geoms is None else geometry_mask(
                        geoms, out_shape=(h, w), invert=True, all_touched=False,
                        transform=transform @ Affine.translation(c0, r0))
                    out, st = process_block(srcs, win, inside, days, minimum)
                    for b, name in enumerate(names[:nb]):
                        dsts[name].write(out["composite"][b], 1, window=win)
                    for key, name in zip(("count", "first", "last", "span", "mask"), names[nb:-1]):
                        dsts[name].write(out[key], 1, window=win)
                    for k in ("pixels", "inside", "zero", "below", "at_or_above"):
                        acc[k] += st[k]
                    for k in ("histogram", "per_observation", "band_invalid", "pairs", "pairs_valid"):
                        acc[k] += st[k]
                    for v, s in zip(values, st["values"]):
                        v["n"] += s["n"]
                        v["negative"] += s["negative"]
                        v["above_one"] += s["above_one"]
                        if s["n"]:
                            v["min"] = s["min"] if v["min"] is None else min(v["min"], s["min"])
                            v["max"] = s["max"] if v["max"] is None else max(v["max"], s["max"])
                    blocks += 1
            for name in names[nb:-1]:
                dsts[name].update_tags(TEMPORAL_COMPOSITE="per-pixel record of a temporal median composite")
            for name in names[:nb]:
                dsts[name].update_tags(TEMPORAL_COMPOSITE="temporal median of surface reflectance; " +
                                       NOT_AN_OBSERVATION)
        finally:
            for d in dsts.values():
                d.close()
            for ss in srcs:
                for s in ss:
                    s.close()
    memory["blocks"] = blocks
    inside = acc["inside"]
    sum_counts = int(sum(k * c for k, c in enumerate(acc["histogram"])))
    if not (acc["pixels"] == width * height and inside == acc["zero"] + acc["below"] + acc["at_or_above"]
            and int(acc["histogram"].sum()) == inside and sum_counts == int(acc["per_observation"].sum())
            and int(acc["histogram"][1:].sum()) == int(acc["pairs"].sum())):
        raise CompositeError([f"pixel accounting failed: {acc}"])
    frac = (lambda x: x / inside if inside else None)  # noqa: E731
    ctx["pixels"] = {"total": acc["pixels"], "outside_aoi": acc["pixels"] - inside, "inside_aoi": inside,
                     "zero_observations": acc["zero"], "below_minimum": acc["below"],
                     "at_or_above_minimum": acc["at_or_above"], "composite_valid_fraction": frac(acc["at_or_above"]),
                     "rule": "total = outside_aoi + inside_aoi; inside_aoi = zero_observations + below_minimum + "
                             "at_or_above_minimum"}
    hist = [int(x) for x in acc["histogram"]]
    ctx["observation_counts"] = {
        "histogram": {str(k): c for k, c in enumerate(hist)}, "min": min((k for k, c in enumerate(hist) if c),
                                                                          default=None),
        "max": max((k for k, c in enumerate(hist) if c), default=None),
        "median": _histogram_median(hist, list(range(n + 1))), "sum_of_counts": sum_counts,
        "valid_pixel_observation_pairs": int(acc["per_observation"].sum()),
        "note": "pixels inside the AOI; a count is of independent acquisitions, not of statistically independent "
                "samples"}
    ctx["per_observation"] = [
        {"number": o["number"], "product_id": o["product_id"], "valid_in_aoi": int(acc["per_observation"][i]),
         "valid_fraction": frac(int(acc["per_observation"][i])),
         "band_invalid_in_aoi": dict(zip(bands, (int(x) for x in acc["band_invalid"][i])))}
        for i, o in enumerate(obs)]
    ctx["temporal_span_days"] = {"pixels_with_an_observation": _span_summary(acc["pairs"], n, days),
                                 "composite_valid_pixels": _span_summary(acc["pairs_valid"], n, days),
                                 "definition": "days from the first to the last valid observation of the pixel; "
                                               "a span does not show that the observations spread over it"}
    ctx["values"] = {b: {**v, "note": "at the composite valid pixels; negative values and values above 1 are kept"}
                     for b, v in zip(bands, values)}
    ctx["grid"] = grid
    ctx["bands"] = [{"name": b, "band_name": mans[0]["bands"][b]["band_name"],
                     "band_number": mans[0]["bands"][b]["band_number"],
                     "native_resolution_m": mans[0]["bands"][b]["native_resolution_m"]} for b in bands]
    ctx["quality_mask"] = {b: mans[0]["bands"][b]["quality_mask"] for b in bands}
    ctx["analysable"] = acc["at_or_above"] > 0
    return "ok"


def _record_base(spec, run_at):
    return {"kind": KIND, "schema_version": SCHEMA_VERSION, "run_at": run_at, "versions": tr._versions(),
            "spec": tr._jsonable(spec) if isinstance(spec, dict) else None}


NOT_APPLICABLE = [
    "observations of different satellites, sensors or processing, and harmonized products",
    "bands of different native resolutions (Sentinel-2 10 m with 20 m), reprojection and resampling",
    "a pair without a passing temporal comparison (an unmeasured alignment abstains)",
    "medoid, maximum-NDVI and best-available-pixel composites, composites of spectral indices",
    "smoothing, gap filling, phenology, change detection, land cover, area estimates",
    "choosing or searching acquisitions: the analyst lists them before the composite"]
UNVERIFIED = [
    "the alignment of the images comes from the comparisons' evidence; this script measures no shift",
    "a comparability report is bound by its SHA-256 and its content; it is not signed, and an edited report that "
    "stays consistent is not detected",
    "the quality masks are the producer's classification; residual clouds and shadows are not checked",
    "a minimum number of valid observations does not make the composite accurate or representative in time",
    "the count is of independent acquisitions, not of statistically independent samples",
    "the band medians can combine different acquisitions: the spectrum of a pixel may never have been observed",
    "the median of the reflectances and the median of an index of each acquisition differ in general",
    "BRDF, sun and view angle effects between the acquisitions are not corrected"]


def run(spec_path, out_dir, block_shape, run_at):
    spec_path = Path(spec_path)
    spec = json.loads(cs._text(spec_path))
    base = spec_path.parent
    errors = spec_errors(spec)
    if errors:
        raise CompositeError(errors)
    ctx, temps = {}, {}
    try:
        status = compose(spec, base, out_dir, block_shape, ctx, temps)
    except BaseException:
        for t in temps.values():
            Path(t).unlink(missing_ok=True)
        raise
    finally:
        run.ctx = ctx
    rec = {**_record_base(spec, run_at), "status": status, "errors": [], "not_an_observation": NOT_AN_OBSERVATION,
           "purpose": spec["purpose"], "purpose_rationale": spec["purpose_rationale"],
           "period": {**spec["period"], "rule": "UTC; start included, end excluded; sensing time from the product "
                                                "metadata"},
           "platform": spec["platform"], "sensor": spec["sensor"], **ctx,
           "method": {**spec["method"], "definition": "C_b(p) = median {R_b(t, p) : t in T(p)}; T(p) = the "
                                                      "observations finite in every band at p (one set for every "
                                                      "band); float64; float32 output; no clipping",
                      "even_count": "the mean of the two middle values"},
           "minimum_valid_observations": spec["minimum_valid_observations"],
           "not_applicable": NOT_APPLICABLE, "unverified": UNVERIFIED}
    if status == "not_comparable":
        bad = [p for p in ctx["comparisons"]["pairs"] if p["verdict"] != "pass"]
        rec["errors"] = [f"observations {p['pair']}: the comparison is {p['verdict']} (failed {p['failed']}, "
                         f"abstained {p['abstained']}); nothing is composited" for p in bad]
        return rec, {}
    outs = {}
    meaning = {"valid_observation_count.tif": "valid observations per pixel (uint16; 65535 outside the AOI)",
               "first_valid_observation.tif": "number of the first valid observation (0 none; 65535 outside)",
               "last_valid_observation.tif": "number of the last valid observation (0 none; 65535 outside)",
               "temporal_span_days.tif": "days from the first to the last valid observation (0 for one; NaN none "
                                         "or outside)",
               "composite_valid_mask.tif": "1 where the count is at or above the minimum inside the AOI; 0 elsewhere"}
    for name, t in temps.items():
        outs[name] = {"path": str(Path(out_dir) / name), "sha256": tr._sha256(t),
                      "meaning": meaning.get(name, "temporal median of the band's surface reflectance (float32, NaN "
                                                   "NoData)")}
    rec["outputs"] = outs
    rec["analysable"] = ctx["analysable"]
    return rec, temps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out-dir", required=True, help="a new directory; an existing one is refused")
    ap.add_argument("--block-shape", nargs=2, type=int, metavar=("ROWS", "COLS"),
                    help="the block of pixels per read (must fit the memory budget); by default the largest that "
                         "fits")
    a = ap.parse_args(argv)
    out_dir = Path(os.path.abspath(a.out_dir))
    try:
        out_dir.parent.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir()
    except FileExistsError:
        print(f"{out_dir} exists; the composite is written to a new directory (nothing was written)", file=sys.stderr)
        return 1
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    spec = None
    run.ctx = {}
    placed = []
    try:
        spec = json.loads(cs._text(a.spec))
        rec, temps = run(a.spec, out_dir, a.block_shape, run_at)
        for name, t in temps.items():
            os.replace(t, out_dir / name)
            placed.append(out_dir / name)
        tr._put_json(out_dir / "composite.json", rec)
        print(json.dumps({"status": rec["status"], "pixels": rec.get("pixels"),
                          "observations": len(rec.get("observations") or [])}, allow_nan=False))
        if rec["status"] == "not_comparable":
            print("not composited:\n- " + "\n- ".join(rec["errors"]), file=sys.stderr)
            return 4
        return 0 if rec["analysable"] else 3
    except Exception as e:
        for p in placed:
            p.unlink(missing_ok=True)
        reasons = e.args[0] if isinstance(e, tr.SpecError) and isinstance(e.args[0], list) else \
            [f"{type(e).__name__}: {e}"]
        record = {**_record_base(spec, run_at), "status": "failed", "errors": reasons,
                  **{k: v for k, v in tr._jsonable(getattr(run, "ctx", {})).items()
                     if k in ("observations", "duplicates", "audit", "aoi", "comparisons", "memory")}}
        try:
            tr._put_json(out_dir / "composite.json", record)
        except Exception as w:
            print(f"could not write the failure record: {type(w).__name__}: {w}", file=sys.stderr)
        print("refused:\n- " + "\n- ".join(reasons), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
