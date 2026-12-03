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

Exit status: 0 every estimate and its interval written; 3 written, some quantities null (reasons in the report);
4 no error-adjusted estimate (no sample, or a stratum with units and no sample unit), the mapped area is written;
1 refused (the errors say why); 2 a wrong argument.
"""
import argparse
import csv
import datetime
import hashlib
import json
import math
import os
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


def estimate(counts, units, unit_area, z):
    """counts: q x q sample counts (rows: strata = map classes, columns: reference classes); units: N_h.

    Returns proportions (p), variances with (var_*) and without (var_*_nofpc) the finite population correction,
    NaN where a quantity cannot be estimated, and the reasons."""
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
    out["p"] = p
    if unsampled.any():
        return out
    pk = p.sum(0)
    out["var_p"] = c.sum(0)
    out["var_p_nofpc"] = c0.sum(0)
    zero = []
    for j in range(q):
        if out["var_p"][j] == 0:
            zero.append("census" if census[live].all() else "no_variation_in_sample")
        else:
            zero.append(None)
    out["zero"] = zero
    # accuracy
    out["oa"] = float(np.trace(p))
    out["var_oa"] = float(np.diag(c).sum())
    out["var_oa_nofpc"] = float(np.diag(c0).sum())
    ua = np.where(live & (nh > 0), np.diag(Q), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        cu = np.where(census, 0.0, (1 - f) * np.diag(s2) / nh)
        cu0 = np.diag(s2) / nh
        pa = np.where(pk > 0, np.diag(p) / np.where(pk > 0, pk, 1), np.nan)
    out.update(ua=ua, var_ua=np.where(live, cu, np.nan), var_ua_nofpc=np.where(live, cu0, np.nan), pa=pa)
    vpa, vpa0 = np.full(q, np.nan), np.full(q, np.nan)
    for j in range(q):
        if not pk[j] > 0:
            continue
        P = pa[j]
        t, t0 = 0.0, 0.0
        for i in range(q):
            if not live[i]:
                continue
            g = (1 - P) ** 2 if i == j else P ** 2
            t += g * c[i, j]
            t0 += g * c0[i, j]
        vpa[j], vpa0[j] = t / pk[j] ** 2, t0 / pk[j] ** 2       # Eq. (7) in proportions of area
    out.update(var_pa=vpa, var_pa_nofpc=vpa0)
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
    if method == "bounded_scale_error" and not isinstance(au.get("max_relative_area_error"), (int, float)):
        errors.append("assessment_unit.max_relative_area_error (a number) is required for bounded_scale_error")
    if method == "stated_by_source":
        checks.append({"assumption": "equal-area units", "check": "stated by the source", "result": "not_verified"})
    return crs


def areal_scale(crs, bounds):
    """Largest |areal scale - 1| of the projection over a 5 x 5 grid of points of the raster's extent."""
    from pyproj import Proj, Transformer
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    xs = np.linspace(bounds[0], bounds[2], 5)
    ys = np.linspace(bounds[1], bounds[3], 5)
    X, Y = np.meshgrid(xs, ys)
    lon, lat = t.transform(X.ravel(), Y.ravel())
    fac = Proj(crs).get_factors(np.asarray(lon), np.asarray(lat))
    return float(np.max(np.abs(np.asarray(fac.areal_scale) - 1)))


def count_raster(path, nodata, codes, au, crs, errors, checks, report):
    import rasterio
    from pyproj import CRS
    with rasterio.open(path) as d:
        rcrs, tr, bounds = d.crs, d.transform, d.bounds
        counts = {}
        for _, w in d.block_windows(1):
            v, k = np.unique(d.read(1, window=w), return_counts=True)
            for a, b in zip(v.tolist(), k.tolist()):
                counts[a] = counts.get(a, 0) + b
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
    report["assessment_unit"]["areal_scale_max_deviation"] = dev
    report["assessment_unit"]["areal_scale_check"] = ("pyproj areal scale sampled at 5 x 5 points of the raster "
                                                       "extent (not every pixel)")
    if au["area_method"] == "equal_area_projection" and dev > 1e-6:
        errors.append(f"areal scale deviates by {dev:.3g} over the raster for an equal-area projection")
    if au["area_method"] == "bounded_scale_error":
        bound = au.get("max_relative_area_error")
        if isinstance(bound, (int, float)) and dev > bound:
            errors.append(f"the projection's areal scale deviates by {dev:.3g} over the raster, more than "
                          f"max_relative_area_error {bound}")
        checks.append({"assumption": "equal-area units", "check": f"areal scale within {bound} at sampled points",
                       "result": "passed" if isinstance(bound, (int, float)) and dev <= bound else "failed"})
    nd = None if nodata is None else int(nodata)
    out, nodata_units = {}, 0
    for v, k in counts.items():
        if nd is not None and v == nd:
            nodata_units += k
        elif str(v) not in codes:
            errors.append(f"raster value {v} ({k} pixels) is not a defined class and not the NoData code")
        else:
            out[str(v)] = k
    return out, nodata_units


def read_samples(spec, base, codes, errors, unverified):
    s = spec["samples"]
    form = s.get("form")
    q = len(codes)
    idx = {c: i for i, c in enumerate(codes)}
    if form == "counts":
        m = np.asarray(s.get("counts"), float)
        if m.shape != (q, q) or (m < 0).any() or (m != np.round(m)).any():
            raise Refused([f"samples.counts must be a {q} x {q} matrix of non-negative integers (rows strata)"])
        if not s.get("rows_are_strata"):
            raise Refused(["samples.rows_are_strata must be true: rows are the map classes (strata), columns the "
                           "reference classes"])
        unverified.append("aggregated counts: duplicate units cannot be checked, nor each unit's inclusion")
        return m, None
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
        if (r.get("inclusion") or "").strip():
            incl.append((uid, idx[h], float(r["inclusion"])))
        m[idx[h], idx[j]] += 1
    if bad:
        raise Refused(bad[:20] + ([f"... {len(bad) - 20} more"] if len(bad) > 20 else []))
    return m, incl


def validate(spec, base, errors, checks, unverified, report):
    for k in ("target.quantity", "target.purpose", "region.name", "period", "population.definition",
              "assessment_unit.area", "assessment_unit.area_unit", "classes", "strata", "provenance"):
        nonempty(spec, k, errors)
    cl = spec.get("confidence_level")
    if not isinstance(cl, (int, float)) or not 0 < cl < 1:
        errors.append("confidence_level is required, a number between 0 and 1")
    au = spec.get("assessment_unit") or {}
    if au.get("area_unit") not in AREA_UNITS:
        errors.append(f"assessment_unit.area_unit must be one of {sorted(AREA_UNITS)}")
    crs = check_crs(au, errors, checks)
    codes = [str(c.get("code")) for c in spec.get("classes") or []]
    if len(set(codes)) != len(codes):
        errors.append("class codes must be unique")
    for c in spec.get("classes") or []:
        if not c.get("definition"):
            errors.append(f"class {c.get('code')}: definition is required")
    strata = {str(s.get("code")): s for s in spec.get("strata") or []}
    if sorted(strata) != sorted(codes):
        errors.append("strata must be exactly the map classes, one stratum per class")
    nodata = (spec.get("map") or {}).get("nodata")
    if nodata is not None and str(nodata) in codes:
        errors.append(f"map.nodata {nodata} is a class code: NoData and areas outside the region are not part of "
                      "the population")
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
        s = strata[code]
        if "units" in s:
            units[code] = s["units"]
    mp = (spec.get("map") or {}).get("raster")
    excluded = sum(int(e.get("units", 0)) for e in (spec.get("population") or {}).get("excluded") or [])
    if mp:
        rc, nod = count_raster((base / mp).resolve(), nodata, codes, au, crs, errors, checks, report)
        report["inputs"]["sha256"][str(mp)] = sha256((base / mp).resolve())
        for code in codes:
            got = rc.get(code, 0)
            if code in units and units[code] != got:
                errors.append(f"stratum {code}: {units[code]} units in the spec, {got} in the raster")
            units[code] = got
        if nod != excluded:
            errors.append(f"the raster has {nod} NoData pixels and population.excluded accounts for {excluded}: "
                          "say what the NoData is and that it is outside the population")
        checks.append({"assumption": "population = the mapped units", "check": "units counted from the raster; "
                       "NoData accounted in population.excluded", "result": "passed" if nod == excluded else "failed"})
    else:
        unverified.append("units per stratum were stated, not counted from a map raster")
    for code in codes:
        u = units.get(code)
        if not isinstance(u, (int, float)) or u < 0 or u != int(u):
            errors.append(f"stratum {code}: units must be a non-negative integer")
            continue
        a = strata[code].get("area")
        if a is None and mp:
            continue                                    # counted from the raster: units x unit area
        if not isinstance(a, (int, float)) or not math.isclose(a, u * unit_area, rel_tol=1e-9, abs_tol=1e-12):
            errors.append(f"stratum {code}: area {a} does not equal units x unit area ({u} x {unit_area})")
    if errors:
        raise Refused(errors)
    report["population"]["excluded_units"] = excluded
    return codes, np.array([units[c] for c in codes], float), unit_area


def fmt(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    od = Path(a.out_dir)
    if (od / "report.json").exists():
        print(f"refused: {od / 'report.json'} exists (nothing was written)", file=sys.stderr)
        return 1
    od.mkdir(parents=True, exist_ok=True)
    spec_path = Path(a.spec).resolve()
    report = {"status": None, "errors": [], "formula_version": FORMULA_VERSION,
              "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "inputs": {"spec": str(spec_path), "sha256": {spec_path.name: sha256(spec_path)}},
              "versions": {"python": sys.version.split()[0], "numpy": np.__version__},
              "assessment_unit": {}, "population": {}, "assumption_checks": [], "unverified": [], "notes": NOTES}
    checks, unverified = report["assumption_checks"], report["unverified"]
    code = 1
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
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
        area_unit = au["area_unit"]
        z = NormalDist().inv_cdf(1 - (1 - spec["confidence_level"]) / 2)
        report.update(confidence_level=spec["confidence_level"], z=z, area_unit=area_unit)
        mapped = units * unit_area
        rows = [{"class": c, "name": names[c], "mapped_area": float(m)} for c, m in zip(codes, mapped)]
        report["areas"] = rows
        report["mapped_area_total"] = float(mapped.sum())
        if "samples" not in spec:
            report["status"] = "mapped_area_only"
            report["not_estimable"] = ["no probability sample of reference labels: the error-adjusted area, its "
                                       "interval and the accuracy are not estimated"]
            write_csv(od / "areas.csv", rows)
            code = 4
            return code
        report["sampling_design"] = spec["sampling_design"]
        report["response_design"] = spec["response_design"]
        sp = spec["samples"]
        if sp.get("path"):
            report["inputs"]["sha256"][sp["path"]] = sha256((base / sp["path"]).resolve())
        counts, incl = read_samples(spec, base, codes, [], unverified)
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
            checks.append({"assumption": "SRSWOR within strata", "check": "every unit's inclusion = n_h / N_h",
                           "result": "passed"})
        checks.append({"assumption": "probability sample, SRSWOR within map-class strata",
                       "check": "declared in sampling_design with a selection record", "result": "recorded"})
        checks.append({"assumption": "reference labels independent and more accurate than the map",
                       "check": "declared in response_design with evidence", "result": "recorded"})
        r = estimate(counts, units, unit_area, z)
        report["strata"] = [{"code": c, "units": int(N), "sample_units": int(n), "weight": float(w),
                             "sampling_fraction": float(f), "census": bool(cs)}
                            for c, N, n, w, f, cs in zip(codes, units, nh, r["W"], r["f"], r["census"])]
        share = counts.sum(0) / counts.sum() if counts.sum() else np.full(len(codes), np.nan)
        report["error_matrix_counts"] = {
            "rows": "map class (stratum)", "columns": "reference class", "classes": codes,
            "matrix": counts.astype(int).tolist(),
            "sample_reference_share": {c: fmt(s) for c, s in zip(codes, share)},
            "note": "sample counts; their shares are not estimates of the population (strata are sampled at "
                    "different rates)"}
        report["error_matrix_area_proportions"] = {
            "rows": "map class", "columns": "reference class", "classes": codes, "matrix": r["p"].tolist(),
            "cell": "p_hj = W_h n_hj / n_h (Eq. 4)"}
        write_matrix(od / "matrix_counts.csv", codes, counts.astype(int))
        if r["unsampled"]:
            report["status"] = "not_estimable"
            report["not_estimable"] = [f"stratum {codes[h]} has {int(units[h])} units and no sample unit: the "
                                       "proportions of its area by reference class cannot be estimated (it is not "
                                       "0); no error-adjusted area or accuracy" for h in r["unsampled"]]
            for row in rows:
                row["error_adjusted_area_estimate"] = None
            write_csv(od / "areas.csv", rows)
            code = 4
            return code
        p = r["p"]
        if not (math.isclose(p.sum(), 1, abs_tol=1e-9) and np.allclose(p.sum(1), r["W"], atol=1e-12)):
            raise Refused(["internal check: the area proportions do not sum to 1 or to the strata weights"])
        write_matrix(od / "matrix_proportions.csv", codes, p)
        A = r["A"]
        gaps = [f"stratum {codes[h]} has 1 sample unit of {int(units[h])}: its within-stratum variance cannot be "
                "estimated" for h in r["single"]]
        report["not_estimable"] = list(gaps)
        for j, row in enumerate(rows):
            est = A * p[:, j].sum()
            v, v0 = r["var_p"][j], r["var_p_nofpc"][j]
            se = None if math.isnan(v) else A * math.sqrt(v)
            row.update(error_adjusted_area_estimate=float(est), reference_sample_units=int(counts[:, j].sum()),
                       se=se, se_without_fpc=None if math.isnan(v0) else A * math.sqrt(v0),
                       zero_variance_reason=None if math.isnan(v) else r["zero"][j],
                       ci_lower=None, ci_upper=None, interval_outside_possible_area=None, not_estimable=None)
            if se is None:
                row["not_estimable"] = "; ".join(gaps)
            elif r["zero"][j] == "no_variation_in_sample":
                row["not_estimable"] = ("variance estimate 0 because every sample unit of each stratum is in, or "
                                        "every one out of, this class; not a certainty; no normal interval")
            else:
                lo, hi = est - z * se, est + z * se
                row.update(ci_lower=lo, ci_upper=hi, interval_outside_possible_area=bool(lo < 0 or hi > A))
        total = sum(row["error_adjusted_area_estimate"] for row in rows)
        if not math.isclose(total, A, rel_tol=1e-9):
            raise Refused([f"internal check: the estimated areas sum to {total}, not {A}"])
        report["error_adjusted_area_total"] = total
        report["accuracy"] = accuracy(r, codes, z)
        write_csv(od / "areas.csv", rows)
        write_csv(od / "accuracy.csv", [{"measure": "overall", "class": "", **report["accuracy"]["overall"]}] +
                  [{"measure": "users", **u} for u in report["accuracy"]["users"]] +
                  [{"measure": "producers", **u} for u in report["accuracy"]["producers"]])
        nulls = any(row["ci_lower"] is None for row in rows) or any(
            u["estimate"] is None or u["se"] is None for u in report["accuracy"]["users"] +
            report["accuracy"]["producers"] + [report["accuracy"]["overall"]])
        report["status"] = "estimated_with_gaps" if nulls else "estimated"
        code = 3 if nulls else 0
    except Refused as e:
        report.update(status="refused", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a refusal, never as a result
        report.update(status="refused", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    finally:
        (od / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str),
                                        encoding="utf-8")
    if code == 1:
        print("refused:\n- " + "\n- ".join(report["errors"]), file=sys.stderr)
    return code


def accuracy(r, codes, z):
    def item(est, v, v0, reason=None):
        se = None if v is None or math.isnan(v) else math.sqrt(v)
        d = {"estimate": fmt(est), "se": se, "se_without_fpc": None if v0 is None or math.isnan(v0) else
             math.sqrt(v0), "ci_lower": None, "ci_upper": None, "reason": reason}
        if d["estimate"] is not None and se is not None:
            d["ci_lower"], d["ci_upper"] = est - z * se, est + z * se
        elif d["estimate"] is not None and reason is None:
            d["reason"] = "variance not estimable (a stratum with 1 sample unit)"
        return d
    o = item(r["oa"], r["var_oa"], r["var_oa_nofpc"])
    users, prods = [], []
    for j, c in enumerate(codes):
        if r["W"][j] == 0:
            u = item(None, None, None, "class not mapped (stratum without units): user's accuracy undefined")
        else:
            u = item(r["ua"][j], r["var_ua"][j], r["var_ua_nofpc"][j])
        u.update({"class": c, "commission_error": None if u["estimate"] is None else 1 - u["estimate"],
                  "meaning": "P(reference = class | map = class)"})
        users.append(u)
        if math.isnan(r["pa"][j]):
            pr = item(None, None, None, "class not observed in the reference sample: estimated area 0, so "
                                        "producer's accuracy is undefined")
        else:
            pr = item(r["pa"][j], r["var_pa"][j], r["var_pa_nofpc"][j])
        pr.update({"class": c, "omission_error": None if pr["estimate"] is None else 1 - pr["estimate"],
                   "meaning": "P(map = class | reference = class)",
                   "variance_method": "linearized ratio (Eq. 7 with the finite population correction)"})
        prods.append(pr)
    return {"overall": {**o, "meaning": "sum of the diagonal of the area-proportion matrix"}, "users": users,
            "producers": prods, "orientation": "rows map classes, columns reference classes"}


def write_csv(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    tmp = Path(str(path) + ".partial")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def write_matrix(path, codes, m):
    write_csv(path, [{"map_class": c, **{f"reference_{k}": v for k, v in zip(codes, row)}}
                     for c, row in zip(codes, np.asarray(m).tolist())])


if __name__ == "__main__":
    sys.exit(main())
