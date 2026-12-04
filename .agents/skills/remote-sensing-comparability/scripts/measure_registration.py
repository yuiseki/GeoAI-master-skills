"""Measure the relative misregistration (a translation) between two optical acquisitions on one pixel grid.

    uvx --with numpy --with rasterio python measure_registration.py --spec REGISTRATION.json --out-dir DIR

The two images are one band of two scenes converted to surface reflectance (to_reflectance.py) with quality masks
(quality_mask.py): the same physical quantity and band, the same native resolution, CRS, affine transform and grid.
One grid is not evidence that the ground sits at the same pixels: this script measures where it sits. It does not
correct anything: no image is resampled or written.

Method (METHOD_VERSION): windows on a regular grid over the AOI (size and step from the spec, fixed before
measuring). In each window, the normalized cross-correlation (Pearson's r) between the reference window and the
moving image displaced by every integer shift up to the search radius, over the pixels valid in both at that shift
only (NaN never becomes 0; no FFT, so no wrap-around). A shift needs at least min_valid_fraction of the window's
pixels valid in both. The integer peak is refined by a parabola through the peak and its neighbours along x and y
(separately) when subpixel is "parabolic". A window is rejected (with its reason) when its valid fraction or texture
(standard deviation of the valid reference values) is below the rules, the peak r is below the rule, a second peak
(outside the 3 x 3 around the best) is too close to the best (ambiguity ratio), or the best is on the search border.

Conventions: x along columns (to the right), y along rows (downwards), in pixels. displacement = position of a
feature in the moving image minus its position in the reference image. correction = -displacement (what would move
the moving image onto the reference). In the CRS: dx_m = a dx + b dy, dy_m = d dx + e dy (affine a, b, d, e; for a
north-up grid e < 0, so a positive row displacement is southward).

Every length below is the Euclidean norm of a 2-D vector: |d| = hypot(dx, dy). Verdict, from the accepted windows
(each window's displacement d, the median vector m taken axis by axis, and the window allowance P):
- P is the Euclidean error allowance of one window, from the synthetic validation (PRECISION): the largest
  Euclidean error found there with a margin, for integer or parabolic peaks. It holds only within the validated
  conditions (VALIDATED_CONDITIONS); outside them there is no P and the verdict is abstain. P is an empirical
  allowance on synthetic scenes, not a bound or a confidence interval for any real image.
- U = P + 2 x hypot(se_x, se_y), se = 1.2533 x 1.4826 MAD / sqrt(n) on each axis: an approximate allowance for the
  median vector.
- abstain when fewer accepted windows than min_windows, or they cover fewer AOI quadrants than min_quadrants, or
  the conditions are outside the validated ones.
- fail when |m| - U > tolerance, or the share of windows with |d| - P > tolerance is above
  max_fraction_beyond_tolerance (reliable measurements beyond the tolerance).
- abstain when the tolerance is below P (finer than the method can tell), or any window has |d| - P > tolerance (a
  reliable measurement beyond the tolerance: the median does not make it pass).
- pass when |m| + U <= tolerance, every accepted window has |d| + P <= tolerance, and every window lies within
  max_local_spread_pixels of m (one translation explains them); otherwise abstain.
The verdict holds for the measured windows under the validated conditions; it is not a guarantee over the AOI.

Outputs in DIR (a new folder, made whole at the end): registration_report.json (the record) and windows.csv. Exit
status 0 pass, 3 fail or abstain (report written), 1 refused (registration_report.json with status failed).
"""
import argparse
import csv
import datetime
import json
import math
import os
import shutil
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_scenes as cs  # noqa: E402
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 1
METHOD_NAME = "masked_ncc_full_search"
METHOD_VERSION = ("measure_registration 2: masked normalized cross-correlation over the pixels valid in both, full "
                  "integer search, separable parabolic sub-pixel peak; Euclidean window allowance, every accepted "
                  "window within the tolerance")
VALIDATED_CONDITIONS = {
    "window_size_min": 48, "valid_fraction_min": 0.8,
    "source": "test_measure_registration_crosscheck.py (synthetic scenes: Gaussian blobs of 1 to 3 pixels "
              "integrated over each pixel analytically; displacements 0 to 2 pixels in steps of 0.05 on both axes; "
              "additive and multiplicative radiometric change; noise; random cloud holes; search radius 4)",
    "not_validated": "real images, other textures (sharper edges, aliasing), larger noise, real change, rotation "
                     "or scale differences, smaller windows or lower valid fractions"}
MARGIN_RULE = "the largest Euclidean error of the validation x 1.25, rounded up to 0.05 pixel"
PRECISION = {  # per window, from the synthetic validation (2,625 parabolic windows, 528 integer windows)
    "parabolic": {"allowance_px": 0.2, "norm": "euclidean", "rule": MARGIN_RULE,
                  "observed_max_euclidean_px": 0.142, "observed_rmse_euclidean_px": 0.047,
                  "observed_max_axis_px": 0.141, "observed_rmse_axis_px": 0.042},
    "none": {"allowance_px": 0.9, "norm": "euclidean", "rule": MARGIN_RULE,
             "observed_max_euclidean_px": 0.707, "observed_max_axis_px": 0.5}}
ACCEPTANCE = ("min_valid_fraction", "min_texture_std", "min_peak_ncc", "max_ambiguity_ratio", "min_windows",
              "min_quadrants", "max_local_spread_pixels", "max_fraction_beyond_tolerance")
REPORT, WINDOWS = "registration_report.json", "windows.csv"


class RegistrationError(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def ncc_surface(ref, mov, r0, c0, size, radius, min_pairs):
    """r between ref[r0:r0+size, c0:c0+size] and mov displaced by (dy, dx), over the pixels valid in both."""
    h, w = mov.shape
    a = ref[r0:r0 + size, c0:c0 + size]
    va = np.isfinite(a)
    out = np.full((2 * radius + 1, 2 * radius + 1), np.nan)
    pairs = np.zeros(out.shape, int)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            rs, c_s = r0 + dy, c0 + dx
            b = np.full((size, size), np.nan)
            y0, y1, x0, x1 = max(rs, 0), min(rs + size, h), max(c_s, 0), min(c_s + size, w)
            if y1 > y0 and x1 > x0:
                b[y0 - rs:y1 - rs, x0 - c_s:x1 - c_s] = mov[y0:y1, x0:x1]
            v = va & np.isfinite(b)
            k = int(v.sum())
            pairs[dy + radius, dx + radius] = k
            if k < min_pairs:
                continue
            x, y = a[v] - a[v].mean(), b[v] - b[v].mean()
            den = math.sqrt(float((x * x).sum()) * float((y * y).sum()))
            if den > 0:
                out[dy + radius, dx + radius] = float((x * y).sum()) / den
    return out, pairs


def parabola(m, z, p):
    """Vertex offset of the parabola through (-1, m), (0, z), (1, p); None if it is not a maximum."""
    den = m - 2 * z + p
    if not (math.isfinite(m) and math.isfinite(p)) or den >= 0:
        return None
    return 0.5 * (m - p) / den


def second_peak(surf, iy, ix):
    """The highest local maximum other than the best: a value above each of its finite 8 neighbours. The shoulder
    of the main peak is not a second peak; a repeated pattern makes one."""
    h, w = surf.shape
    best = None
    for y in range(h):
        for x in range(w):
            v = surf[y, x]
            if (y, x) == (iy, ix) or not math.isfinite(v):
                continue
            nb = [surf[j, i] for j in range(max(y - 1, 0), min(y + 2, h)) for i in range(max(x - 1, 0), min(x + 2, w))
                  if (j, i) != (y, x) and math.isfinite(surf[j, i])]
            if all(v > n for n in nb) and (best is None or v > best):
                best = float(v)
    return best


def precision(p):
    """The Euclidean allowance P of one window and its basis; None outside the validated conditions."""
    v, kind = VALIDATED_CONDITIONS, ("integer" if p["subpixel"] == "none" else "parabolic")
    if p["window_size"] < v["window_size_min"] or p["min_valid_fraction"] < v["valid_fraction_min"]:
        return None, (f"{kind} peaks outside the validated conditions (window >= {v['window_size_min']}, valid "
                      f"fraction >= {v['valid_fraction_min']}): precision not validated, none assumed")
    e = PRECISION[p["subpixel"]]
    return e["allowance_px"], (f"{kind} peaks within the validated conditions: the largest Euclidean error on the "
                               f"synthetic validation ({e['observed_max_euclidean_px']} px) x 1.25, rounded up; an "
                               "empirical allowance, not a bound for real images")


def window(ref, mov, r0, c0, p):
    s, rad = p["window_size"], p["search_radius"]
    a = ref[r0:r0 + s, c0:c0 + s]
    va = np.isfinite(a)
    rec = {"row": r0, "col": c0, "size": s, "valid_pixels": int(va.sum()), "valid_fraction": float(va.mean()),
           "texture_std": None, "texture_gradient": None, "peak_ncc": None, "second_peak_ncc": None,
           "ambiguity_ratio": None, "integer_dx": None, "integer_dy": None, "dx": None, "dy": None, "magnitude": None,
           "at_search_border": None, "accepted": False, "reason": ""}
    if va.any():
        rec["texture_std"] = float(np.std(a[va]))
        gx, gy = np.abs(np.diff(a, axis=1)), np.abs(np.diff(a, axis=0))
        g = np.concatenate([gx[np.isfinite(gx)], gy[np.isfinite(gy)]])
        rec["texture_gradient"] = float(g.mean()) if g.size else None
    if rec["valid_fraction"] < p["min_valid_fraction"]:
        rec["reason"] = f"valid fraction {rec['valid_fraction']:.3f} below {p['min_valid_fraction']}"
        return rec
    if not rec["texture_std"] or rec["texture_std"] < p["min_texture_std"]:
        rec["reason"] = f"texture: standard deviation {rec['texture_std']} below {p['min_texture_std']}"
        return rec
    surf, _ = ncc_surface(ref, mov, r0, c0, s, rad, int(math.ceil(p["min_valid_fraction"] * s * s)))
    if not np.isfinite(surf).any():
        rec["reason"] = "no shift has enough pixels valid in both (or a flat moving window)"
        return rec
    iy, ix = np.unravel_index(int(np.nanargmax(surf)), surf.shape)
    best = float(surf[iy, ix])
    second = second_peak(surf, iy, ix)
    rec.update(peak_ncc=best, second_peak_ncc=second, integer_dx=int(ix - rad), integer_dy=int(iy - rad),
               at_search_border=bool(ix in (0, 2 * rad) or iy in (0, 2 * rad)))
    if best > 0 and second is not None:
        rec["ambiguity_ratio"] = max(second, 0.0) / best
    if best < p["min_peak_ncc"]:
        rec["reason"] = f"peak NCC {best:.3f} below {p['min_peak_ncc']}"
        return rec
    if rec["ambiguity_ratio"] is not None and rec["ambiguity_ratio"] > p["max_ambiguity_ratio"]:
        rec["reason"] = f"ambiguous: a second peak at {rec['ambiguity_ratio']:.3f} of the best"
        return rec
    if rec["at_search_border"]:
        rec["reason"] = "the best shift is on the search border: the displacement may be beyond the search radius"
        return rec
    dx, dy = float(rec["integer_dx"]), float(rec["integer_dy"])
    if p["subpixel"] == "parabolic":
        ox = parabola(surf[iy, ix - 1], best, surf[iy, ix + 1])
        oy = parabola(surf[iy - 1, ix], best, surf[iy + 1, ix])
        if ox is None or oy is None:
            rec["reason"] = "no sub-pixel peak (a neighbouring shift lacks valid pixels or the peak is not curved)"
            return rec
        dx, dy = dx + ox, dy + oy
    rec.update(dx=dx, dy=dy, magnitude=math.hypot(dx, dy), accepted=True, reason="accepted")
    return rec


def measure(ref, mov, p, aoi=None, exclude=None):
    """The windows, the summary and the verdict for two arrays (NaN invalid) on one grid."""
    ref = np.asarray(ref, float).copy()
    mov = np.asarray(mov, float)
    inside = np.ones(ref.shape, bool) if aoi is None else np.asarray(aoi, bool).copy()
    if exclude is not None:
        inside &= ~np.asarray(exclude, bool)
    ref[~inside] = np.nan
    s, step = p["window_size"], p["window_step"]
    rows, cols = np.nonzero(inside)
    if rows.size == 0:
        raise RegistrationError(["the AOI holds no pixel"])
    r_lo, r_hi, c_lo, c_hi = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
    centre = ((r_lo + r_hi) / 2, (c_lo + c_hi) / 2)
    recs = [window(ref, mov, r0, c0, p) for r0 in range(r_lo, r_hi - s + 1, step)
            for c0 in range(c_lo, c_hi - s + 1, step)]
    return {"windows": recs, **decide([w for w in recs if w["accepted"]], p, centre)}


def decide(acc, p, centre):
    """The summary and the verdict from the accepted window records (row, col, dx, dy); centre is the AOI centre."""
    s = p["window_size"]
    P, basis = precision(p)
    T = p["tolerance"]
    out = {"accepted": len(acc), "precision_px": P, "precision_norm": "euclidean", "precision_basis": basis,
           "reasons": [], "global": None, "spread": None, "quadrants": 0, "single_translation_explains": None,
           "allowance_px": None, "windows_beyond_tolerance": None, "windows_not_within_tolerance": None,
           "max_window_magnitude": None}
    if acc:
        dx = np.array([w["dx"] for w in acc])
        dy = np.array([w["dy"] for w in acc])
        mdx, mdy = float(np.median(dx)), float(np.median(dy))
        sd = [1.4826 * float(np.median(np.abs(v - m))) for v, m in ((dx, mdx), (dy, mdy))]
        se = [1.2533 * x / math.sqrt(len(acc)) for x in sd]
        dev = np.hypot(dx - mdx, dy - mdy)
        mag = np.hypot(dx, dy)
        out["global"] = {"dx": mdx, "dy": mdy, "correction_dx": -mdx, "correction_dy": -mdy,
                         "magnitude": math.hypot(mdx, mdy), "statistic": "median of the accepted windows, axis by axis"}
        out["spread"] = {"robust_sd_x": sd[0], "robust_sd_y": sd[1], "se_median_x": se[0], "se_median_y": se[1],
                         "se_median": math.hypot(se[0], se[1]), "max_deviation_from_median": float(dev.max()),
                         "range_dx": [float(dx.min()), float(dx.max())], "range_dy": [float(dy.min()), float(dy.max())]}
        out["single_translation_explains"] = bool(dev.max() <= p["max_local_spread"])
        out["max_window_magnitude"] = float(mag.max())
        quads = {(w["row"] + s / 2 >= centre[0], w["col"] + s / 2 >= centre[1]) for w in acc}
        out["quadrants"] = len(quads)
        if P is not None:
            out["allowance_px"] = P + 2 * math.hypot(se[0], se[1])
            out["windows_beyond_tolerance"] = int((mag - P > T).sum())
            out["windows_not_within_tolerance"] = int((mag + P > T).sum())
    reasons = out["reasons"]
    if len(acc) < p["min_windows"]:
        reasons.append(f"{len(acc)} accepted windows, fewer than min_windows {p['min_windows']}")
        verdict = "abstain"
    elif out["quadrants"] < p["min_quadrants"]:
        reasons.append(f"accepted windows in {out['quadrants']} AOI quadrants, fewer than min_quadrants "
                       f"{p['min_quadrants']}")
        verdict = "abstain"
    elif P is None:
        reasons.append(f"{basis}; the median {out['global']['magnitude']:.3f} px is reported, not judged")
        verdict = "abstain"
    else:
        g, U, n = out["global"], out["allowance_px"], len(acc)
        beyond, not_within = out["windows_beyond_tolerance"], out["windows_not_within_tolerance"]
        if g["magnitude"] - U > T or beyond / n > p["max_fraction_beyond"]:
            reasons.append(f"misregistration beyond the tolerance {T}: median {g['magnitude']:.3f} px (allowance "
                           f"{U:.3f}), {beyond} of {n} windows beyond it")
            verdict = "fail"
        elif T < P:
            reasons.append(f"the tolerance {T} px is finer than the precision {P} px of the method")
            verdict = "abstain"
        elif beyond:
            reasons.append(f"{beyond} of {n} windows beyond the tolerance {T} (|d| - {P} > {T}): a reliable local "
                           "misregistration or change; the median does not make the windows pass")
            verdict = "abstain"
        elif g["magnitude"] + U <= T and not not_within and out["single_translation_explains"]:
            reasons.append(f"median {g['magnitude']:.3f} px plus allowance {U:.3f} within the tolerance {T}; every "
                           f"window within it with its allowance {P} (largest {out['max_window_magnitude']:.3f} px); "
                           f"every window within {p['max_local_spread']} px of the median")
            verdict = "pass"
        else:
            if not_within:
                reasons.append(f"{not_within} of {n} windows do not fit in the tolerance {T} with the window "
                               f"allowance {P} (largest {out['max_window_magnitude']:.3f} px), and are not reliably "
                               "beyond it")
            if not out["single_translation_explains"]:
                reasons.append(f"windows lie up to {out['spread']['max_deviation_from_median']:.3f} px from the "
                               f"median, more than max_local_spread_pixels {p['max_local_spread']}: one translation "
                               "does not explain them")
            if g["magnitude"] + U > T:
                reasons.append(f"median {g['magnitude']:.3f} px plus allowance {U:.3f} does not fit in the "
                               f"tolerance {T}, and is not reliably beyond it")
            verdict = "abstain"
    out["verdict"] = verdict
    return out


# The spec, the inputs and the report

def _number(x, integer=False):
    ok = isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    return ok and (not integer or x == int(x))


def read_spec(spec, base):
    errors = []
    if spec.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    for k in ("purpose", "purpose_rationale", "band"):
        if not spec.get(k):
            errors.append(f"{k} is required")
    scenes = spec.get("scenes")
    if not (isinstance(scenes, dict) and set(scenes) == {"reference", "moving"}):
        errors.append("scenes must be exactly reference and moving")
    aoi = spec.get("aoi")
    if not isinstance(aoi, dict) or not ((aoi.get("whole_grid") is True and aoi.get("rationale"))
                                         or (aoi.get("path") and aoi.get("crs"))):
        errors.append("aoi must be stated: {whole_grid: true, rationale} or {path, crs} of GeoJSON polygons")
    reg = spec.get("measurement_region") or {}
    for k in ("window_size_pixels", "window_step_pixels"):
        if not (_number(reg.get(k), True) and reg[k] >= 1):
            errors.append(f"measurement_region.{k} must be a positive integer")
    for k in ("selection_rule", "stable_features_rationale"):
        if not reg.get(k):
            errors.append(f"measurement_region.{k} is required (how the windows were chosen, why the features are "
                          "stable)")
    if reg.get("decided_before_measurement") is not True:
        errors.append("measurement_region.decided_before_measurement must be true: windows chosen after seeing the "
                      "estimates are not a measurement")
    m = spec.get("method") or {}
    if m.get("name") != METHOD_NAME:
        errors.append(f"method.name must be {METHOD_NAME}")
    if m.get("subpixel") not in ("none", "parabolic"):
        errors.append("method.subpixel must be none or parabolic")
    if not (_number(m.get("search_radius_pixels"), True) and m["search_radius_pixels"] >= 1):
        errors.append("method.search_radius_pixels must be a positive integer (the largest displacement searched)")
    acc = spec.get("acceptance") or {}
    for k in ACCEPTANCE:
        e = acc.get(k)
        integer = k in ("min_windows", "min_quadrants")
        if not (isinstance(e, dict) and _number(e.get("value"), integer) and e.get("rationale")):
            errors.append(f"acceptance.{k} needs a value and a rationale (there is no default)")
    tol = spec.get("tolerance") or {}
    if not (_number(tol.get("pixels")) and tol["pixels"] > 0 and tol.get("rationale")):
        errors.append("tolerance needs pixels (> 0) and a rationale: the misregistration the analysis can accept")
    if errors:
        raise RegistrationError(errors)
    v = {k: acc[k]["value"] for k in ACCEPTANCE}
    if not (0 < v["min_valid_fraction"] <= 1 and 0 <= v["max_ambiguity_ratio"] <= 1 and 1 <= v["min_quadrants"] <= 4
            and v["min_windows"] >= 1 and 0 <= v["max_fraction_beyond_tolerance"] <= 1):
        raise RegistrationError(["acceptance values out of range (fractions in [0, 1], quadrants 1 to 4)"])
    return {"window_size": int(reg["window_size_pixels"]), "window_step": int(reg["window_step_pixels"]),
            "search_radius": int(m["search_radius_pixels"]), "subpixel": m["subpixel"],
            "min_valid_fraction": v["min_valid_fraction"], "min_texture_std": v["min_texture_std"],
            "min_peak_ncc": v["min_peak_ncc"], "max_ambiguity_ratio": v["max_ambiguity_ratio"],
            "min_windows": int(v["min_windows"]), "min_quadrants": int(v["min_quadrants"]),
            "max_local_spread": v["max_local_spread_pixels"],
            "max_fraction_beyond": v["max_fraction_beyond_tolerance"], "tolerance": tol["pixels"]}


def inputs(spec, base):
    """Manifests of the two scenes (the skill's own checks), refusing anything but one band on one grid."""
    band = spec["band"]
    man = {}
    for role, key in (("before", "reference"), ("after", "moving")):
        sc = spec["scenes"][key]
        if not isinstance(sc, dict) or not isinstance(sc.get("bands"), dict) or band not in sc["bands"]:
            raise RegistrationError([f"scene {key} has no band {band!r}"])
        man[role], _ = cs.build_manifest(role, {**sc, "bands": {band: sc["bands"][band]}}, base, [band])
    a, b = (man[r]["bands"][band] for r in ("before", "after"))
    if a["files"]["reflectance"]["sha256"] == b["files"]["reflectance"]["sha256"]:
        raise RegistrationError([f"the same image (SHA-256 {a['files']['reflectance']['sha256'][:12]}) is given as "
                                 "reference and moving"])
    checks = {"provenance": cs.check_provenance(man), "radiometry": cs.check_radiometry(man),
              "bands": cs.check_bands(man), "sensor": cs.check_sensor(man, spec), "grid": cs.check_grid(man),
              "native_resolution": cs.check_native_resolution(man), "quality_mask": cs.check_quality_mask(man)}
    bad = [f"{k} {c['verdict']}: {c['reason']}" for k, c in checks.items() if c["verdict"] != "pass"]
    if bad:
        raise RegistrationError(["the two images are not one band on one grid with checked provenance (the scope "
                                 "of this version): " + "; ".join(bad)])
    return man, checks, a, b


def read_band(path):
    import rasterio
    with rasterio.open(path) as d:
        return d.read(1).astype(float)


def aoi_mask(spec, base, grid, shape):
    aoi = spec["aoi"]
    if aoi.get("whole_grid"):
        return None, {"whole_grid": True, "rationale": aoi.get("rationale")}
    from rasterio.crs import CRS
    from rasterio.features import geometry_mask
    from rasterio.transform import Affine
    p = Path(aoi["path"]) if Path(aoi["path"]).is_absolute() else base / aoi["path"]
    if not p.is_file():
        raise RegistrationError([f"the AOI {p} does not exist"])
    if CRS.from_user_input(aoi["crs"]) != CRS.from_user_input(grid["crs"]):
        raise RegistrationError([f"the AOI CRS {aoi['crs']} is not the grid CRS {grid['crs']}"])
    geoms = cs.qm._aoi_geometries(p)
    m = geometry_mask(geoms, out_shape=shape, transform=Affine(*grid["transform"][:6]), invert=True)
    return m, {"whole_grid": False, "path": str(p), "sha256": tr._sha256(p), "crs": aoi["crs"],
               "rule": "pixel centre inside the polygon (GDAL rasterize, all_touched false)"}


def exclusion(spec, base, grid, shape):
    e = (spec.get("measurement_region") or {}).get("exclude_mask")
    if not e:
        return None, None
    import rasterio
    p = Path(e["path"]) if Path(e["path"]).is_absolute() else base / e["path"]
    if not e.get("rationale") or not p.is_file():
        raise RegistrationError(["measurement_region.exclude_mask needs an existing path and a rationale"])
    with rasterio.open(p) as d:
        g = tr._grid(d)
        v = d.read(1)
    if g != grid or not set(np.unique(v).tolist()) <= {0, 1}:
        raise RegistrationError(["the exclude mask must be 0 and 1 on the images' grid"])
    return v.astype(bool), {"path": str(p), "sha256": tr._sha256(p), "rationale": e["rationale"]}


def run(spec_path):
    spec_path = Path(spec_path).resolve()
    base = spec_path.parent
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    p = read_spec(spec, base)
    man, checks, a, b = inputs(spec, base)
    grid = a["grid"]
    ref, mov = read_band(a["files"]["reflectance"]["path"]), read_band(b["files"]["reflectance"]["path"])
    aoi, aoi_rec = aoi_mask(spec, base, grid, ref.shape)
    exc, exc_rec = exclusion(spec, base, grid, ref.shape)
    r = measure(ref, mov, p, aoi=aoi, exclude=exc)
    t = grid["transform"]
    if r["global"]:
        g = r["global"]
        g.update(dx_m=t[0] * g["dx"] + t[1] * g["dy"], dy_m=t[3] * g["dx"] + t[4] * g["dy"],
                 correction_dx_m=-(t[0] * g["dx"] + t[1] * g["dy"]),
                 correction_dy_m=-(t[3] * g["dx"] + t[4] * g["dy"]))

    def ident(m, bb):
        return {"product_id": bb["product_id"], "item_id": bb["item_id"], "provider": bb["provider"],
                "collection": bb["collection"], "platform": bb["platform"], "band_name": bb["band_name"],
                "band_number": bb["band_number"], "quantity": bb["quantity"],
                "reflectance": bb["files"]["reflectance"]["path"], "sha256": bb["files"]["reflectance"]["sha256"],
                "provenance_sha256": bb["files"]["provenance"]["sha256"],
                "quality_mask_provenance_sha256": (bb["files"]["quality_mask_provenance"] or {}).get("sha256"),
                "quality_mask": bb["quality_mask"], "acquisition_time": cs._field(m, "acquisition_time")}
    rep = {
        "kind": "registration_report", "schema_version": SCHEMA_VERSION, "status": "ok",
        "purpose": spec["purpose"], "purpose_rationale": spec["purpose_rationale"],
        "spec": {"path": str(spec_path), "sha256": tr._sha256(spec_path)},
        "inputs": {"reference": ident(man["before"], a), "moving": ident(man["after"], b),
                   "checks": {k: c["verdict"] for k, c in checks.items()}},
        "band": spec["band"], "grid": grid, "grid_identical": True,
        "aoi": aoi_rec, "measurement_region": {**spec["measurement_region"], "exclude_mask": exc_rec},
        "method": {"name": METHOD_NAME, "version": METHOD_VERSION, "subpixel": p["subpixel"],
                   "search_radius_pixels": p["search_radius"], "window_size_pixels": p["window_size"],
                   "window_step_pixels": p["window_step"],
                   "validation": {"conditions": VALIDATED_CONDITIONS, "precision": PRECISION}},
        "acceptance": spec["acceptance"], "tolerance": spec["tolerance"],
        "conventions": {
            "displacement": "moving minus reference: where a feature of the reference image appears in the moving "
                            "image; x columns (right +), y rows (down +), pixels",
            "correction": "minus the displacement: what would move the moving image onto the reference (no image "
                          "is moved here)",
            "projected": "dx_m = a dx + b dy, dy_m = d dx + e dy with the grid's affine (e < 0 north-up: +y rows is "
                         "southward)"},
        "verdict": r["verdict"], "reasons": r["reasons"], "global": r["global"], "spread": r["spread"],
        "single_translation_explains": r["single_translation_explains"], "accepted_windows": r["accepted"],
        "windows_total": len(r["windows"]), "quadrants": r["quadrants"], "precision_px": r["precision_px"],
        "precision_norm": r["precision_norm"], "precision_basis": r["precision_basis"],
        "allowance_px": r["allowance_px"], "windows_beyond_tolerance": r["windows_beyond_tolerance"],
        "windows_not_within_tolerance": r["windows_not_within_tolerance"],
        "max_window_magnitude": r["max_window_magnitude"], "windows": r["windows"],
        "scope": "the verdict is about the measured windows under the validated conditions; it is not a guarantee "
                 "over the whole AOI (unmeasured or rejected windows may hold other displacements)",
        "unverified": [
            "whether the features in the accepted windows are stable between the dates (stated in the spec; real "
            "change that keeps a high correlation is not detected)",
            "the window allowance was found on synthetic scenes only: an empirical allowance, not a mathematical "
            "bound or a confidence interval for this image; the spread between real windows is a different quantity",
            "rotation, scale, affine or local non-linear distortion is not modelled; a translation that does not "
            "explain the windows is reported, not corrected",
            "the evidence is for this band; other bands need their own measurement or a stated reason",
            "the absolute geolocation of either image is not checked"],
        "versions": {"python": sys.version.split()[0], "numpy": np.__version__}}
    return rep


def write(out_dir, rep):
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    stage = out_dir.parent / f".{out_dir.name}.partial-{os.getpid()}"
    stage.mkdir()
    try:
        (stage / REPORT).write_text(json.dumps(clean(rep), ensure_ascii=False, indent=1, allow_nan=False),
                                    encoding="utf-8")
        if rep.get("windows"):
            keys = list(rep["windows"][0])
            with open(stage / WINDOWS, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=keys)
                w.writeheader()
                w.writerows(clean(rep["windows"]))
        os.rename(stage, out_dir)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def clean(x):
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out-dir", required=True, help="a new folder (it must not exist)")
    a = ap.parse_args(argv)
    out = Path(a.out_dir).absolute()
    if os.path.lexists(out):
        print(f"refused: {out} exists; the output must be a new folder (nothing was written)", file=sys.stderr)
        return 1
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        rep = run(a.spec)
        code = 0 if rep["verdict"] == "pass" else 3
    except (RegistrationError, cs.CompareError) as e:
        rep, code = {"kind": "registration_report", "status": "failed", "errors": e.errors}, 1
    except Exception as e:  # noqa: BLE001  any other failure is a refusal, never a measurement
        rep, code = {"kind": "registration_report", "status": "failed", "errors": [f"{type(e).__name__}: {e}"]}, 1
    rep["run_at"] = run_at
    write(out, rep)
    if code == 1:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
