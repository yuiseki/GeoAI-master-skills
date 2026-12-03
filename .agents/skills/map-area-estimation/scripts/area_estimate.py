"""Area of the classes of a classified map, and its accuracy, from a stratified random sample of reference labels.

    uvx --with numpy --with rasterio --with pyproj python area_estimate.py SPEC.json --out-dir OUT

Two areas are kept apart: mapped_area (the units the map puts in a class, times the unit area) and
error_adjusted_area_estimate (the area of each reference class estimated from the sample; Olofsson et al. 2014,
Eqs. 8-11). Accuracy (overall, user's, producer's, commission and omission errors) is estimated from the error
matrix in proportions of area (Eq. 4), never from the plain sample counts.

The design this version supports, and checks as far as it can: a finite population of equal-area assessment
units; strata that are the map classes (disjoint, covering the population); simple random sampling without
replacement inside each stratum; one hard map class and one hard reference class per unit. Variances include the
finite population correction (1 - n_h / N_h); the forms without it (Eqs. 5-7 and 10 of the article) are reported
beside them as se_without_fpc. Intervals are normal approximations: estimate +- z SE.

SPEC is a JSON file (assets/area-estimate-spec-example.json): the target and purpose, region, period, population
(definition, excluded units), assessment unit (area, unit, area_method with its rationale, CRS), classes, strata
(units and area per map class), map (NoData code, optional GeoTIFF to count the units from), sampling design,
response design, samples (a CSV of unit_id, stratum, reference, optional map_class and inclusion, relative to the
SPEC; or the aggregated counts of a published example), confidence level and provenance. Without samples only the
mapped area is reported.

A variance estimate of 0 says why: census (every stratum involved fully observed: the interval is the point),
no_variation_in_sample (the sample showed no variation; not certainty, no interval), or
ratio_linearization_degenerate (producer's accuracy: the linearized ratio gives the varying strata weight 0; no
interval). Undefined numbers are null with a reason; report.json is standard JSON (no NaN or Infinity).

OUT must not exist: it is created only when the run ends, from a staging folder, so a failed run leaves OUT with
report.json alone (status refused) and no tables.

Exit status: 0 every estimate and its interval written; 3 written, some quantities or intervals null (reasons in
the report); 4 no error-adjusted estimate (no sample, or a stratum with units and no sample unit), the mapped area
is written; 1 refused (the errors say why); 2 a wrong argument.
"""
import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import shutil
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np

FORMULA_VERSION = ("map-area-estimation area_estimate 1: stratified SRSWOR with strata = map classes; Olofsson et "
                   "al. (2014) Eqs. 1-4, 8, 9, 11 and Eqs. 5-7, 10 with the finite population correction")
AREA_UNITS = {"m2": 1.0, "ha": 1e4, "km2": 1e6}
SRSWOR = ("stratified_simple_random_without_replacement", "stratified_srswor")
NON_PROBABILITY = ("convenience", "purposive", "judgement", "judgment", "opportunistic", "haphazard")
AREA_METHODS = ("equal_area_projection", "bounded_scale_error", "stated_by_source")
EQUAL_AREA = ("equal area", "albers", "mollweide", "sinusoidal", "equal earth", "eckert iv", "eckert vi",
              "goode homolosine")
NOTES = [
    "mapped_area is the map's count of units times the unit area; knowing it says nothing about how correct the "
    "map is",
    "the error-adjusted estimates are design-unbiased for the population (the variance estimates too, for strata "
    "with at least 2 sample units) only if the sample was drawn as declared and the reference labels are correct; "
    "the standard errors hold sampling variability only: reference label errors, departures from the design, "
    "nonresponse and misregistration between map and reference are not in them",
    "the intervals are normal approximations; with few sample units, rare classes, or a class seen in few or no "
    "sample units, their coverage can fall well below the nominal level",
    "producer's accuracy is a ratio estimator: consistent, not unbiased, and its variance is a linearization",
]
DIAGNOSTIC_POINTS = 5                                     # per axis: 5 x 5 points over the raster bounds
EQUAL_AREA_TOLERANCE = 1e-6                               # allowed |areal scale - 1| for an equal-area projection
ZERO_REASONS = {
    "no_variation_in_sample": "the variance estimate is 0 because the sample showed no variation in the strata "
                              "that were not fully observed; not a certainty; no normal interval",
    "ratio_linearization_degenerate": "the linearized variance of the ratio is 0 because the strata that vary get "
                                      "weight 0 (producer's accuracy 0 or 1); not a certainty; no normal interval",
}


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


def finite_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def nonnegative_integer(x):
    return finite_number(x) and x >= 0 and x == int(x)


def load_spec(path):
    def constant(name):
        raise Refused([f"{path.name}: {name} is a non-finite number; numbers must be finite"])
    spec = json.loads(path.read_text(encoding="utf-8"), parse_constant=constant)
    bad = []

    def walk(x, where):
        if isinstance(x, float) and not math.isfinite(x):
            bad.append(f"{where}: non-finite number ({x}); numbers must be finite")
        elif isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{where}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{where}.{i}")
    walk(spec, "spec")
    if bad:
        raise Refused(bad)
    return spec


def clean(x):
    """Standard JSON: numpy to Python, NaN and Infinity to null."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def estimate(counts, units, unit_area, z):
    """counts: q x q sample counts (rows: strata = map classes, columns: reference classes); units: N_h.

    Returns proportions (p, NaN rows for strata with units and no sample unit), variances with (var_*) and without
    (var_*_nofpc) the finite population correction, NaN where a quantity cannot be estimated, and why a variance
    estimate is 0 (zero, zero_oa, zero_ua, zero_pa)."""
    n = np.asarray(counts, float)
    N = np.asarray(units, float)
    q = len(N)
    nh = n.sum(1)
    A = float(N.sum() * unit_area)
    W = N / N.sum()
    live = N > 0                                            # strata with units in the population
    unsampled = live & (nh == 0)
    out = {"W": W, "nh": nh, "A": A, "unsampled": [int(h) for h in np.flatnonzero(unsampled)]}
    with np.errstate(invalid="ignore", divide="ignore"):
        Q = np.where(nh[:, None] > 0, n / nh[:, None], 0.0)
        f = np.where(live, nh / np.where(live, N, 1), 0.0)
        census = live & (nh == N)
        s2 = np.where(nh[:, None] >= 2, nh[:, None] / (nh[:, None] - 1) * Q * (1 - Q), np.nan)
        # per stratum and class: W^2 (1 - f) s^2 / n; a census adds 0, a stratum without units adds 0
        c = np.where(census[:, None] | ~live[:, None], 0.0, W[:, None] ** 2 * (1 - f[:, None]) * s2 / nh[:, None])
        c0 = np.where(~live[:, None], 0.0, W[:, None] ** 2 * s2 / nh[:, None])
    gaps = [int(h) for h in np.flatnonzero(live & (nh == 1) & ~census)]
    out.update(Q=Q, f=f, census=census, s2=s2, single=gaps)
    p = W[:, None] * Q
    p[unsampled] = np.nan                                   # not estimable, not 0
    out["p"] = p
    if unsampled.any():
        return out
    varying = live & ~census

    def why(cs, ws=None):
        """Why a variance estimate of 0: census, no variation, or a weight of 0 from the linearization."""
        if not varying.any():
            return "census"
        ws = np.ones(q) if ws is None else ws
        if any(cs[i] > 0 and ws[i] == 0 for i in np.flatnonzero(varying)):
            return "ratio_linearization_degenerate"
        return "no_variation_in_sample"
    pk = p.sum(0)
    out["var_p"] = c.sum(0)
    out["var_p_nofpc"] = c0.sum(0)
    out["zero"] = [why(c[:, j]) if out["var_p"][j] == 0 else None for j in range(q)]
    # accuracy
    out["oa"] = float(np.trace(p))
    out["var_oa"] = float(np.diag(c).sum())
    out["var_oa_nofpc"] = float(np.diag(c0).sum())
    out["zero_oa"] = why(np.diag(c)) if out["var_oa"] == 0 else None
    ua = np.where(live & (nh > 0), np.diag(Q), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        cu = np.where(census, 0.0, (1 - f) * np.diag(s2) / nh)
        cu0 = np.diag(s2) / nh
        pa = np.where(pk > 0, np.diag(p) / np.where(pk > 0, pk, 1), np.nan)
    out.update(ua=ua, var_ua=np.where(live, cu, np.nan), var_ua_nofpc=np.where(live, cu0, np.nan), pa=pa)
    out["zero_ua"] = [("census" if census[i] else "no_variation_in_sample") if live[i] and cu[i] == 0 else None
                      for i in range(q)]
    vpa, vpa0, zpa = np.full(q, np.nan), np.full(q, np.nan), [None] * q
    for j in range(q):
        if not pk[j] > 0:
            continue
        P = pa[j]
        g = np.array([(1 - P) ** 2 if i == j else P ** 2 for i in range(q)])
        t = sum(g[i] * c[i, j] for i in range(q) if live[i])
        t0 = sum(g[i] * c0[i, j] for i in range(q) if live[i])
        vpa[j], vpa0[j] = t / pk[j] ** 2, t0 / pk[j] ** 2       # Eq. (7) in proportions of area
        if vpa[j] == 0:
            zpa[j] = why(c[:, j], g)
    out.update(var_pa=vpa, var_pa_nofpc=vpa0, zero_pa=zpa)
    return out


def nonempty(d, dotted, errors):
    cur = d
    for k in dotted.split("."):
        cur = cur.get(k) if isinstance(cur, dict) else None
    if cur in (None, "", [], {}):
        errors.append(f"{dotted} is required (say it in the spec)")
    return cur


def check_crs(au, errors, checks):
    """The assessment unit's CRS and area method; returns the pyproj CRS or None."""
    method = au.get("area_method")
    if method not in AREA_METHODS:
        errors.append(f"assessment_unit.area_method must be one of {AREA_METHODS} (got {method!r}): a projected CRS "
                      "in metres is not by itself an equal-area one")
        return None
    if not au.get("rationale"):
        errors.append("assessment_unit.rationale is required: why the unit area is the area on the ground")
    if method == "bounded_scale_error":
        b = au.get("max_relative_area_error")
        if not (finite_number(b) and 0 <= b < 1):
            errors.append(f"assessment_unit.max_relative_area_error must be a finite number in [0, 1) for "
                          f"bounded_scale_error (got {b!r}): the largest |areal scale - 1| the analyst accepts")
    crs = None
    if au.get("crs"):
        from pyproj import CRS
        crs = CRS.from_user_input(au["crs"])
        if crs.is_geographic:
            errors.append(f"assessment_unit.crs {au['crs']} is geographic: cells in degrees are not equal areas "
                          "(project to an equal-area CRS first)")
            return None
        if method == "equal_area_projection":
            m = (crs.coordinate_operation.method_name if crs.coordinate_operation else "") or ""
            if not any(k in m.lower() for k in EQUAL_AREA):
                errors.append(f"assessment_unit.crs {au['crs']} ({m}) is not an equal-area projection; use one, or "
                              "area_method bounded_scale_error with max_relative_area_error")
            else:
                checks.append({"assumption": "equal-area units", "check": f"projection method {m}", "result": "passed"})
    elif method in ("equal_area_projection", "bounded_scale_error"):
        errors.append(f"assessment_unit.crs is required for area_method {method}")
    if method == "stated_by_source":
        checks.append({"assumption": "equal-area units", "check": "stated by the source", "result": "not_verified"})
    return crs


def areal_scale(crs, bounds):
    """|areal scale - 1| of the projection at DIAGNOSTIC_POINTS x DIAGNOSTIC_POINTS points of the raster's bounds
    (corners and edges included): a diagnostic, not the largest deviation over the whole extent."""
    from pyproj import Proj, Transformer
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    xs = np.linspace(bounds[0], bounds[2], DIAGNOSTIC_POINTS)
    ys = np.linspace(bounds[1], bounds[3], DIAGNOSTIC_POINTS)
    X, Y = np.meshgrid(xs, ys)
    lon, lat = t.transform(X.ravel(), Y.ravel())
    fac = Proj(crs).get_factors(np.asarray(lon), np.asarray(lat))
    dev = np.abs(np.asarray(fac.areal_scale, float) - 1)
    if not np.isfinite(dev).all():
        raise Refused(["the areal scale of the projection is not finite at some points of the raster"])
    return float(dev.max())


def count_raster(path, nodata, codes, au, crs, errors, checks, report):
    """Units per class code, and the excluded pixels: the NoData value, the internal mask, both counted once."""
    import rasterio
    from pyproj import CRS
    from rasterio.enums import MaskFlags
    with rasterio.open(path) as d:
        if d.count != 1:
            raise Refused([f"the map raster has {d.count} bands; a class map has one band"])
        rcrs, tr, bounds, rnd, dtype = d.crs, d.transform, d.bounds, d.nodata, np.dtype(d.dtypes[0])
        flags = d.mask_flag_enums[0]
        own_mask = MaskFlags.per_dataset in flags or MaskFlags.alpha in flags
        if nodata is None and rnd is not None:
            raise Refused([f"the map raster declares NoData {rnd} and map.nodata is null: say the NoData code"])
        if nodata is not None:
            try:
                snd = float(nodata)
            except (TypeError, ValueError):
                raise Refused([f"map.nodata {nodata!r} is not a number"]) from None
            if rnd is None or not math.isfinite(snd) or float(rnd) != snd:
                raise Refused([f"map.nodata {nodata!r} differs from the raster's NoData {rnd!r}; the spec and the file "
                               "must agree"])
        integer = np.issubdtype(dtype, np.integer)
        counts, nonfinite, fraction = {}, 0, 0
        px = {"total": 0, "nodata_value": 0, "masked": 0, "nodata_value_and_masked": 0}
        for _, w in d.block_windows(1):
            v = d.read(1, window=w)
            px["total"] += v.size
            if not integer:
                bad = ~np.isfinite(v)
                nonfinite += int(bad.sum())
                fraction += int((~bad & (v != np.round(np.where(bad, 0, v)))).sum())
            nd = (v == rnd) if rnd is not None else np.zeros(v.shape, bool)
            mk = (d.read_masks(1, window=w) == 0) if own_mask else np.zeros(v.shape, bool)
            px["nodata_value"] += int(nd.sum())
            px["masked"] += int(mk.sum())
            px["nodata_value_and_masked"] += int((nd & mk).sum())
            keep = v[~(nd | mk)]
            if not integer:
                keep = keep[np.isfinite(keep)]
            for a, b in zip(*np.unique(keep, return_counts=True)):
                counts[a.item()] = counts.get(a.item(), 0) + int(b)
    if not integer:
        msg = f"the map raster stores {dtype}; class codes must be an integer data type"
        if nonfinite:
            msg += f" ({nonfinite} non-finite values)"
        if fraction:
            msg += f" ({fraction} values that are not integer codes)"
        raise Refused([msg])
    if rcrs is None:
        raise Refused([f"{path} has no CRS"])
    rc = CRS.from_user_input(rcrs)
    if rc.is_geographic:
        raise Refused([f"the map raster is in a geographic CRS ({rc.name}): pixel counts are not areas; project it "
                       "to an equal-area CRS"])
    if crs is not None and not rc.equals(crs):
        raise Refused([f"the map raster's CRS ({rc.name}) is not assessment_unit.crs ({crs.name})"])
    unit = rc.axis_info[0].unit_name.lower() if rc.axis_info else ""
    if unit not in ("metre", "meter", "m"):
        raise Refused([f"the map raster's CRS is in {unit!r}, not metres"])
    cell = abs(tr.a * tr.e)
    stated = au["area"] * AREA_UNITS[au["area_unit"]]
    if not math.isclose(cell, stated, rel_tol=1e-9) or tr.b or tr.d:
        errors.append(f"the raster's cell area {cell} m2 (rotation {tr.b}, {tr.d}) is not assessment_unit.area "
                      f"{stated} m2")
    dev = areal_scale(rc, bounds)
    allowed = EQUAL_AREA_TOLERANCE if au["area_method"] == "equal_area_projection" else \
        au.get("max_relative_area_error")
    report["assessment_unit"]["areal_scale_diagnostic"] = {
        "points": DIAGNOSTIC_POINTS ** 2,
        "layout": f"{DIAGNOSTIC_POINTS} x {DIAGNOSTIC_POINTS} grid evenly spaced over the raster bounds, corners and "
                  "edges included",
        "observed_max_abs_deviation": dev, "allowed_deviation": allowed, "whole_extent_bound_proven": False,
        "note": "pyproj areal scale at the diagnostic points only; the largest deviation over the whole extent is "
                "not proven"}
    if au["area_method"] in ("equal_area_projection", "bounded_scale_error"):
        ok = allowed is not None and dev <= allowed
        if not ok:
            errors.append(f"the projection's areal scale deviates by {dev:.3g} at the diagnostic points, more than "
                          f"the allowed {allowed}")
        checks.append({"assumption": "equal-area units",
                       "check": f"|areal scale - 1| <= {allowed} at {DIAGNOSTIC_POINTS ** 2} diagnostic points "
                                "(not proven over the whole extent)",
                       "result": "passed_at_diagnostic_points" if ok else "failed"})
    out = {}
    for v, k in counts.items():
        if str(v) not in codes:
            errors.append(f"raster value {v} ({k} pixels) is not a defined class and not the NoData code")
        else:
            out[str(v)] = k
    px["excluded"] = px["nodata_value"] + px["masked"] - px["nodata_value_and_masked"]
    return out, px


def read_samples(spec, base, codes, errors, unverified):
    s = spec["samples"]
    form = s.get("form")
    q = len(codes)
    idx = {c: i for i, c in enumerate(codes)}
    if form == "counts":
        raw = s.get("counts")
        try:
            m = np.asarray(raw, float)
        except (TypeError, ValueError):
            raise Refused([f"samples.counts must be a {q} x {q} matrix of non-negative integers"]) from None
        if m.shape == (q, q) and not np.isfinite(m).all():
            raise Refused(["samples.counts holds non-finite numbers"])
        if m.shape != (q, q) or (m < 0).any() or (m != np.round(m)).any():
            raise Refused([f"samples.counts must be a {q} x {q} matrix of non-negative integers (rows strata)"])
        if not s.get("rows_are_strata"):
            raise Refused(["samples.rows_are_strata must be true: rows are the map classes (strata), columns the "
                           "reference classes"])
        unverified.append("aggregated counts: duplicate units cannot be checked, nor each unit's inclusion, nor "
                          "whether the units belong to the population (unit_id) and have the stated map class")
        return m, None, 0
    if form != "units":
        raise Refused(["samples.form must be 'units' (a CSV, one row per sample unit) or 'counts'"])
    path = (base / s["path"]).resolve()
    cols = {"unit_id": "unit_id", "stratum": "stratum", "reference": "reference", **s.get("columns", {})}
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    m = np.zeros((q, q))
    seen, bad = set(), []
    incl = []
    for r in rows:
        uid = (r.get(cols["unit_id"]) or "").strip()
        h, j = (r.get(cols["stratum"]) or "").strip(), (r.get(cols["reference"]) or "").strip()
        if not uid:
            bad.append("a sample row has no unit_id")
            continue
        if uid in seen:
            bad.append(f"duplicate sample unit {uid}: SRSWOR selects a unit at most once")
        seen.add(uid)
        if h not in idx:
            bad.append(f"unit {uid}: stratum {h!r} is not a stratum (map class)")
            continue
        if not j:
            bad.append(f"unit {uid}: reference label missing; this version does not adjust for nonresponse "
                       "(record it under sampling_design.deviations and remove the unit only with a design reason)")
            continue
        if j not in idx:
            bad.append(f"unit {uid}: reference {j!r} is not a defined class")
            continue
        mc = (r.get("map_class") or "").strip()
        if mc and mc != h:
            bad.append(f"unit {uid}: map class {mc} differs from its stratum {h}; strata must be the map classes")
        raw = (r.get("inclusion") or "").strip()
        if raw:
            try:
                pr = float(raw)
            except ValueError:
                pr = float("nan")
            if not (math.isfinite(pr) and 0 < pr <= 1):
                bad.append(f"unit {uid}: inclusion must be a number in (0, 1] (got {raw!r})")
            else:
                incl.append((uid, idx[h], pr))
        m[idx[h], idx[j]] += 1
    if bad:
        raise Refused(bad[:20] + ([f"... {len(bad) - 20} more"] if len(bad) > 20 else []))
    unverified.append("sample unit_ids are not checked against the population: whether each unit exists in the "
                      "mapped population (and not among the excluded units) is not verified")
    unverified.append("the sample's map class (stratum) is not checked against the map raster at each unit")
    return m, incl, len(rows)


def validate(spec, base, errors, checks, unverified, report):
    for k in ("target.quantity", "target.purpose", "region.name", "period", "population.definition",
              "assessment_unit.area_unit", "classes", "strata", "provenance"):
        nonempty(spec, k, errors)
    cl = spec.get("confidence_level")
    if not finite_number(cl) or not 0 < cl < 1:
        errors.append("confidence_level is required, a number between 0 and 1")
    au = spec.get("assessment_unit") or {}
    if not (finite_number(au.get("area")) and au["area"] > 0):
        errors.append(f"assessment_unit.area must be a finite number above 0 (got {au.get('area')!r})")
    if au.get("area_unit") not in AREA_UNITS:
        errors.append(f"assessment_unit.area_unit must be one of {sorted(AREA_UNITS)}")
    crs = check_crs(au, errors, checks)
    if au.get("area_method") in ("bounded_scale_error", "stated_by_source"):
        unverified.append("the units are treated as equal areas within an approximation "
                          f"({au.get('area_method')}); the area error of that approximation is not in the sampling "
                          "variance")
    codes = [str(c.get("code")) for c in spec.get("classes") or []]
    if len(set(codes)) != len(codes):
        errors.append("class codes must be unique")
    for c in spec.get("classes") or []:
        if not c.get("definition"):
            errors.append(f"class {c.get('code')}: definition is required")
    slist = spec.get("strata") or []
    scodes = [str(x.get("code")) for x in slist]
    if len(set(scodes)) != len(scodes):
        errors.append(f"duplicate stratum codes {sorted({c for c in scodes if scodes.count(c) > 1})}: one definition "
                      "per stratum")
    strata = {str(x.get("code")): x for x in slist}
    if sorted(set(scodes)) != sorted(codes):
        errors.append("strata must be exactly the map classes, one stratum per class")
    nodata = (spec.get("map") or {}).get("nodata")
    if nodata is not None and str(nodata) in codes:
        errors.append(f"map.nodata {nodata} is a class code: NoData and areas outside the region are not part of "
                      "the population")
    exl = (spec.get("population") or {}).get("excluded") or []
    for e in exl:
        if not nonnegative_integer(e.get("units")):
            errors.append(f"population.excluded units must be non-negative integers (got {e.get('units')!r} for "
                          f"{e.get('what')!r})")
    sd = spec.get("sampling_design")
    if "samples" in spec:
        if not isinstance(sd, dict):
            errors.append("sampling_design is required with samples")
        else:
            t = sd.get("type")
            if t in NON_PROBABILITY or sd.get("probability_sample") is not True:
                errors.append(f"sampling_design: a probability sample is required (type {t!r}, probability_sample "
                              f"{sd.get('probability_sample')!r}); no error-adjusted estimate from a non-probability "
                              "sample")
            elif t not in SRSWOR:
                errors.append(f"sampling_design.type {t!r} is not supported by this version (only {SRSWOR[0]}; "
                              "cluster, systematic and unequal-probability designs need other estimators)")
            if sd.get("strata_are_map_classes") is not True:
                errors.append("sampling_design.strata_are_map_classes must be true: this version needs the strata "
                              "to be the map classes; other strata need another estimator")
            for k in ("selection_record", "rationale"):
                if not sd.get(k):
                    errors.append(f"sampling_design.{k} is required (how the units were drawn, and why this design)")
        rd = spec.get("response_design")
        if not isinstance(rd, dict):
            errors.append("response_design is required with samples")
        else:
            for k in ("reference_source", "labeling_protocol", "agreement_rule", "independence_evidence",
                      "why_more_accurate"):
                if not rd.get(k):
                    errors.append(f"response_design.{k} is required")
            if rd.get("independent_of_training") is not True:
                errors.append("response_design.independent_of_training must be true: reference labels used to train "
                              "or tune the map are not independent")
            if rd.get("is_another_map_product") is not False:
                errors.append("response_design.is_another_map_product must be false: another map product is not a "
                              "reference classification, however good")
    if errors:
        raise Refused(errors)
    unit_area = float(au["area"])
    units = {}
    for code in codes:
        if "units" in strata[code]:
            units[code] = strata[code]["units"]
    mp = (spec.get("map") or {}).get("raster")
    excluded = int(sum(e["units"] for e in exl))
    if mp:
        rc, px = count_raster((base / mp).resolve(), nodata, codes, au, crs, errors, checks, report)
        report["inputs"]["sha256"][str(mp)] = sha256((base / mp).resolve())
        for code in codes:
            got = rc.get(code, 0)
            if code in units and units[code] != got:
                errors.append(f"stratum {code}: {units[code]} units in the spec, {got} in the raster")
            units[code] = got
        if px["excluded"] != excluded:
            errors.append(f"the raster has {px['excluded']} excluded pixels (NoData value {px['nodata_value']}, "
                          f"masked {px['masked']}, both {px['nodata_value_and_masked']}, each counted once) and "
                          f"population.excluded accounts for {excluded}: say what they are; a pixel excluded for two "
                          "reasons counts once")
        pop = sum(rc.values())
        if px["total"] != pop + px["excluded"]:
            errors.append(f"internal check: raster pixels {px['total']} != population units {pop} + excluded "
                          f"{px['excluded']}")
        report["population"]["raster_pixels"] = {
            "total": px["total"], "population_units": pop, "excluded_units": px["excluded"],
            "nodata_value": px["nodata_value"], "masked": px["masked"],
            "nodata_value_and_masked": px["nodata_value_and_masked"]}
        checks.append({"assumption": "population = the mapped units",
                       "check": "raster pixels = population units + excluded units (NoData value or internal mask, "
                                "each pixel once)",
                       "result": "passed" if px["excluded"] == excluded else "failed"})
    else:
        unverified.append("units per stratum were stated, not counted from a map raster")
        if au.get("area_method") == "bounded_scale_error":
            checks.append({"assumption": "equal-area units", "check": "a stated max_relative_area_error; no raster "
                           "to diagnose the projection's areal scale", "result": "not_verified"})
    for code in codes:
        u = units.get(code)
        if not nonnegative_integer(u):
            errors.append(f"stratum {code}: units must be a non-negative integer")
            continue
        a = strata[code].get("area")
        if a is None and mp:
            continue                                    # counted from the raster: units x unit area
        if not finite_number(a) or not math.isclose(a, u * unit_area, rel_tol=1e-9, abs_tol=1e-12):
            errors.append(f"stratum {code}: area {a} does not equal units x unit area ({u} x {unit_area})")
    if not errors and sum(units.values()) == 0:
        errors.append("the population has no units (every stratum has 0 units)")
    if errors:
        raise Refused(errors)
    report["population"]["excluded_units"] = excluded
    return codes, np.array([units[c] for c in codes], float), unit_area


def fmt(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else float(x)


def interval(est, se, zero, z):
    """(lower, upper, reason): a point only for a census; no interval for any other variance estimate of 0."""
    if est is None:
        return None, None, None
    if se is None:
        return None, None, "variance not estimable (a stratum with 1 sample unit that is not a census)"
    if se == 0 and zero != "census":
        return None, None, ZERO_REASONS[zero or "no_variation_in_sample"]
    return est - z * se, est + z * se, None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--out-dir", required=True, help="a new folder (it must not exist)")
    a = ap.parse_args(argv)
    od = Path(a.out_dir).absolute()
    if os.path.lexists(od):
        print(f"refused: {od} exists; the output must be a new folder (nothing was written)", file=sys.stderr)
        return 1
    spec_path = Path(a.spec).resolve()
    report = {"status": None, "errors": [], "formula_version": FORMULA_VERSION,
              "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "inputs": {"spec": str(spec_path), "sha256": {}},
              "versions": {"python": sys.version.split()[0], "numpy": np.__version__},
              "assessment_unit": {}, "population": {}, "assumption_checks": [], "unverified": [], "notes": NOTES}
    checks, unverified = report["assumption_checks"], report["unverified"]
    files = {}                                          # name -> rows, written only when the run ends
    code = 1
    try:
        report["inputs"]["sha256"][spec_path.name] = sha256(spec_path)
        code = run(spec_path, report, checks, unverified, files)
    except Refused as e:
        report.update(status="refused", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a refusal, never as a result
        report.update(status="refused", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    if code == 1:
        files = {}                                      # a refusal leaves no table that could pass for a result
    publish(od, report, files)
    if code == 1:
        print("refused:\n- " + "\n- ".join(report["errors"]), file=sys.stderr)
    return code


def run(spec_path, report, checks, unverified, files):
    spec = load_spec(spec_path)
    base = spec_path.parent
    codes, units, unit_area = validate(spec, base, [], checks, unverified, report)
    for mod in ("pyproj", "rasterio"):
        if mod in sys.modules:
            report["versions"][mod] = sys.modules[mod].__version__
    au = spec["assessment_unit"]
    report["assessment_unit"].update({k: au.get(k) for k in ("type", "area", "area_unit", "area_method", "crs",
                                                             "rationale", "max_relative_area_error")})
    report["population"].update(definition=spec["population"]["definition"],
                                excluded=spec["population"].get("excluded", []), units=int(units.sum()))
    report["target"], report["region"], report["period"] = spec["target"], spec["region"], spec["period"]
    report["classes"] = spec["classes"]
    names = {str(c["code"]): c.get("name") for c in spec["classes"]}
    z = NormalDist().inv_cdf(1 - (1 - spec["confidence_level"]) / 2)
    report.update(confidence_level=spec["confidence_level"], z=z, area_unit=au["area_unit"])
    mapped = units * unit_area
    rows = [{"class": c, "name": names[c], "mapped_area": float(m)} for c, m in zip(codes, mapped)]
    report["areas"] = rows
    report["mapped_area_total"] = float(mapped.sum())
    if "samples" not in spec:
        report["status"] = "mapped_area_only"
        report["not_estimable"] = ["no probability sample of reference labels: the error-adjusted area, its "
                                   "interval and the accuracy are not estimated"]
        files["areas.csv"] = rows
        return 4
    report["sampling_design"] = spec["sampling_design"]
    report["response_design"] = spec["response_design"]
    sp = spec["samples"]
    if sp.get("path"):
        report["inputs"]["sha256"][sp["path"]] = sha256((base / sp["path"]).resolve())
    counts, incl, n_rows = read_samples(spec, base, codes, [], unverified)
    nh = counts.sum(1)
    over = [f"stratum {c}: {int(n)} sample units, more sample units than its {int(N)} units"
            for c, n, N in zip(codes, nh, units) if n > N]
    if over:
        raise Refused(over)
    if incl:
        wrong = [uid for uid, h, p in incl if not math.isclose(p, nh[h] / units[h], rel_tol=1e-6)]
        if wrong:
            raise Refused([f"inclusion probabilities of {len(wrong)} units (e.g. {wrong[0]}) are not n_h / N_h of "
                           "their stratum: the sample is not SRSWOR within these strata, or the counts differ"])
        whole = len(incl) == n_rows
        checks.append({"assumption": "SRSWOR within strata",
                       "check": f"{len(incl)} of {n_rows} units have an inclusion probability; each given one "
                                "equals n_h / N_h",
                       "result": "passed" if whole else "partial"})
        if not whole:
            unverified.append(f"inclusion probabilities of {n_rows - len(incl)} of {n_rows} sample units are not "
                              "given and not checked")
    checks.append({"assumption": "probability sample, SRSWOR within map-class strata",
                   "check": "declared in sampling_design with a selection record", "result": "recorded"})
    checks.append({"assumption": "reference labels independent and more accurate than the map",
                   "check": "declared in response_design with evidence", "result": "recorded"})
    r = estimate(counts, units, unit_area, z)
    live = units > 0
    status = ["no_units" if not lv else ("unsampled" if h in r["unsampled"] else "estimated")
              for h, lv in enumerate(live)]
    report["strata"] = [{"code": c, "units": int(N), "sample_units": int(n), "weight": float(w),
                         "sampling_fraction": float(f), "census": bool(cs), "status": st}
                        for c, N, n, w, f, cs, st in zip(codes, units, nh, r["W"], r["f"], r["census"], status)]
    share = counts.sum(0) / counts.sum() if counts.sum() else np.full(len(codes), np.nan)
    report["error_matrix_counts"] = {
        "rows": "map class (stratum)", "columns": "reference class", "classes": codes,
        "matrix": counts.astype(int).tolist(),
        "sample_reference_share": {c: fmt(s) for c, s in zip(codes, share)},
        "note": "sample counts; their shares are not estimates of the population (strata are sampled at "
                "different rates)"}
    report["error_matrix_area_proportions"] = {
        "rows": "map class", "columns": "reference class", "classes": codes, "matrix": r["p"].tolist(),
        "row_status": status, "estimable": not r["unsampled"],
        "cell": "p_hj = W_h n_hj / n_h (Eq. 4); null for a stratum with units and no sample unit (not estimable), "
                "0 for a stratum without units (W_h = 0)"}
    files["matrix_counts.csv"] = matrix_rows(codes, counts.astype(int))
    if r["unsampled"]:
        report["status"] = "not_estimable"
        report["not_estimable"] = [f"stratum {codes[h]} has {int(units[h])} units and no sample unit: the "
                                   "proportions of its area by reference class cannot be estimated (it is not "
                                   "0); no error-adjusted area or accuracy" for h in r["unsampled"]]
        for row in rows:
            row["error_adjusted_area_estimate"] = None
        files["areas.csv"] = rows
        return 4
    p = r["p"]
    if not (math.isclose(p.sum(), 1, abs_tol=1e-9) and np.allclose(p.sum(1), r["W"], atol=1e-12)):
        raise Refused(["internal check: the area proportions do not sum to 1 or to the strata weights"])
    files["matrix_proportions.csv"] = matrix_rows(codes, p)
    A = r["A"]
    gaps = [f"stratum {codes[h]} has 1 sample unit of {int(units[h])}: its within-stratum variance cannot be "
            "estimated" for h in r["single"]]
    report["not_estimable"] = list(gaps)
    for j, row in enumerate(rows):
        est = A * p[:, j].sum()
        v, v0 = r["var_p"][j], r["var_p_nofpc"][j]
        se = None if math.isnan(v) else A * math.sqrt(v)
        lo, hi, why = interval(est, se, r["zero"][j], report["z"])
        row.update(error_adjusted_area_estimate=float(est), reference_sample_units=int(counts[:, j].sum()),
                   se=se, se_without_fpc=None if math.isnan(v0) else A * math.sqrt(v0),
                   zero_variance_reason=None if math.isnan(v) else r["zero"][j], ci_lower=lo, ci_upper=hi,
                   interval_outside_possible_area=None if lo is None else bool(lo < 0 or hi > A),
                   not_estimable=("; ".join(gaps) if se is None else why))
    total = sum(row["error_adjusted_area_estimate"] for row in rows)
    if not math.isclose(total, A, rel_tol=1e-9):
        raise Refused([f"internal check: the estimated areas sum to {total}, not {A}"])
    report["error_adjusted_area_total"] = total
    report["accuracy"] = accuracy(r, codes, report["z"])
    files["areas.csv"] = rows
    files["accuracy.csv"] = ([{"measure": "overall", "class": "", **report["accuracy"]["overall"]}] +
                             [{"measure": "users", **u} for u in report["accuracy"]["users"]] +
                             [{"measure": "producers", **u} for u in report["accuracy"]["producers"]])
    items = report["accuracy"]["users"] + report["accuracy"]["producers"] + [report["accuracy"]["overall"]]
    nulls = any(row["ci_lower"] is None for row in rows) or any(u["ci_lower"] is None for u in items)
    report["status"] = "estimated_with_gaps" if nulls else "estimated"
    return 3 if nulls else 0


def accuracy(r, codes, z):
    def item(est, v, v0, zero=None, reason=None):
        est = fmt(est)
        se = None if v is None or not math.isfinite(v) else math.sqrt(v)
        lo, hi, why = interval(est, se, zero, z)
        return {"estimate": est, "se": se,
                "se_without_fpc": None if v0 is None or not math.isfinite(v0) else math.sqrt(v0),
                "zero_variance_reason": zero if se == 0 else None, "ci_lower": lo, "ci_upper": hi,
                "reason": reason or why}
    o = item(r["oa"], r["var_oa"], r["var_oa_nofpc"], r["zero_oa"])
    users, prods = [], []
    for j, c in enumerate(codes):
        if r["W"][j] == 0:
            u = item(None, None, None, reason="class not mapped (stratum without units): user's accuracy undefined")
        else:
            u = item(r["ua"][j], r["var_ua"][j], r["var_ua_nofpc"][j], r["zero_ua"][j])
        u.update({"class": c, "commission_error": None if u["estimate"] is None else 1 - u["estimate"],
                  "meaning": "P(reference = class | map = class)"})
        users.append(u)
        if math.isnan(r["pa"][j]):
            pr = item(None, None, None, reason="class not observed in the reference sample: estimated area 0, so "
                                               "producer's accuracy is undefined")
        else:
            pr = item(r["pa"][j], r["var_pa"][j], r["var_pa_nofpc"][j], r["zero_pa"][j])
        pr.update({"class": c, "omission_error": None if pr["estimate"] is None else 1 - pr["estimate"],
                   "meaning": "P(map = class | reference = class)",
                   "variance_method": "linearized ratio (Eq. 7 with the finite population correction)"})
        prods.append(pr)
    return {"overall": {**o, "meaning": "sum of the diagonal of the area-proportion matrix"}, "users": users,
            "producers": prods, "orientation": "rows map classes, columns reference classes"}


def matrix_rows(codes, m):
    return [{"map_class": c, **{f"reference_{k}": v for k, v in zip(codes, row)}}
            for c, row in zip(codes, np.asarray(m, float).tolist())]


def write_csv(path, rows):
    rows = clean(rows)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def publish(od, report, files):
    """Write into a staging folder beside OUT, then rename it to OUT: OUT appears whole or not at all."""
    od.parent.mkdir(parents=True, exist_ok=True)
    stage = od.parent / f".{od.name}.partial-{os.getpid()}"
    stage.mkdir()
    try:
        for name, rows in files.items():
            write_csv(stage / name, rows)
        (stage / "report.json").write_text(json.dumps(clean(report), ensure_ascii=False, indent=1, default=str,
                                                      allow_nan=False), encoding="utf-8")
        os.rename(stage, od)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__ == "__main__":
    sys.exit(main())
