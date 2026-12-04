"""uvx --with numpy --with scipy --with scikit-image --with rasterio --with pytest pytest -q -s test_measure_registration_crosscheck.py"""

# measure_registration.py against what it is not: displacements known analytically (synthetic scenes sampled at
# other positions, not shifted by the method's own arithmetic), and scikit-image 0.26's phase_cross_correlation
# (upsampled DFT of Guizar-Sicairos et al. 2008 without masks; masked normalized cross-correlation of Padfield 2012,
# integer only, with masks). The sweep records the errors behind PRECISION (both norms). With GEOAI_REALDATA=1:
# the fixed Sentinel-2 acquisitions of RS-02 to RS-08 over Tokyo, with every rule fixed below before the first run.

import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import measure_registration as mr  # noqa: E402
from test_measure_registration import Texture, holes, params  # noqa: E402

CONDITIONS = {
    "clean": lambda img, rng: img,
    "additive": lambda img, rng: img + 0.08,
    "multiplicative": lambda img, rng: img * 1.4,
    "noise": lambda img, rng: img + rng.normal(0, 0.004, img.shape),
    "holes": None,                                     # cloud holes (8% of each image, independent), valid >= 0.8
}


def sweep(seeds=(21, 22, 23), n=12, tol=0.3):
    rng = np.random.default_rng(20261204)
    rows = []
    for seed in seeds:
        tex = Texture(seed)
        ref0 = tex.render()
        for _ in range(n):
            d = rng.choice(np.arange(0, 2.0001, 0.05), 2) * rng.choice([-1, 1], 2)
            mov0 = tex.render(*d)
            for name, f in CONDITIONS.items():
                ref, mov = ref0.copy(), mov0.copy()
                if name == "holes":
                    ref[holes(int(rng.integers(1e6)), 0.08)] = np.nan
                    mov[holes(int(rng.integers(1e6)), 0.08)] = np.nan
                else:
                    mov = f(mov, rng)
                r = mr.measure(ref, mov, params(tolerance=tol))
                for w in r["windows"]:
                    e = None if not w["accepted"] else (w["dx"] - d[0], w["dy"] - d[1])
                    rows.append({"condition": name, "true": d, "accepted": w["accepted"],
                                 "axis": None if e is None else max(abs(e[0]), abs(e[1])),
                                 "eucl": None if e is None else math.hypot(*e)})
                g = r["global"]
                rows.append({"condition": name, "true": d, "verdict": r["verdict"], "window": False,
                             "median_eucl": None if g is None else math.hypot(g["dx"] - d[0], g["dy"] - d[1]),
                             "allowance": r["allowance_px"]})
    return rows


def summary(rows):
    out = {}
    for name in CONDITIONS:
        w = [r for r in rows if r["condition"] == name and r.get("window", True)]
        a = np.array([r["axis"] for r in w if r["accepted"]])
        e = np.array([r["eucl"] for r in w if r["accepted"]])
        v = [r for r in rows if r["condition"] == name and r.get("window") is False]
        beyond = [r for r in v if math.hypot(*r["true"]) > 0.3]
        med = [r for r in v if r["median_eucl"] is not None]
        out[name] = {"windows": len(w), "unmeasured_rate": 1 - len(e) / len(w),
                     "axis_rmse": float(np.sqrt((a ** 2).mean())), "axis_max": float(a.max()),
                     "eucl_mean": float(e.mean()), "eucl_median": float(np.median(e)),
                     "eucl_rmse": float(np.sqrt((e ** 2).mean())), "eucl_max": float(e.max()),
                     "median_eucl_max": max(r["median_eucl"] for r in med),
                     "median_beyond_allowance": sum(r["median_eucl"] > r["allowance"] for r in med), "runs": len(v),
                     "false_pass_rate": sum(r["verdict"] == "pass" for r in beyond) / max(len(beyond), 1),
                     "pass_rate_within": sum(r["verdict"] == "pass" for r in v if math.hypot(*r["true"]) <= 0.1)
                     / max(sum(math.hypot(*r["true"]) <= 0.1 for r in v), 1)}
    return out


def test_the_validated_subpixel_allowance_and_false_passes():
    s = summary(sweep())
    print(json.dumps(s, indent=1))
    v = mr.PRECISION["parabolic"]
    assert max(x["eucl_max"] for x in s.values()) == pytest.approx(v["observed_max_euclidean_px"], abs=5e-4)
    assert max(x["axis_max"] for x in s.values()) == pytest.approx(v["observed_max_axis_px"], abs=5e-4)
    for name, x in s.items():
        assert x["axis_max"] <= x["eucl_max"] <= v["allowance_px"], name
        assert x["median_beyond_allowance"] == 0, name    # the median vector within its allowance U in every run
        assert x["false_pass_rate"] == 0, name


def test_integer_peaks_are_within_half_a_pixel():
    tex = Texture(31)
    ref = tex.render()
    axis, eucl = [], []
    for d in np.arange(-2, 2.01, 0.125):
        r = mr.measure(ref, tex.render(d, -d), params(subpixel="none", tolerance=1.0))
        axis += [max(abs(w["dx"] - d), abs(w["dy"] + d)) for w in r["windows"] if w["accepted"]]
        eucl += [math.hypot(w["dx"] - d, w["dy"] + d) for w in r["windows"] if w["accepted"]]
    print(json.dumps({"integer_windows": len(axis), "axis_max": max(axis), "eucl_max": max(eucl)}))
    assert len(axis) > 400 and max(axis) <= 0.5 + 1e-9
    v = mr.PRECISION["none"]
    assert max(eucl) == pytest.approx(v["observed_max_euclidean_px"], abs=5e-4) and max(eucl) <= v["allowance_px"]


def test_against_scikit_image_without_masks():
    # unmasked: the upsampled DFT (sub-pixel). It returns the shift that registers the moving image with the
    # reference: the correction, minus the displacement. The FFT sees each 48-pixel crop as periodic: given as they
    # are, the crop edges match best at no shift. With the mean removed and a Hann taper (common preprocessing, not
    # done inside the function) it finds the known displacement. upsample_factor=100 alone gives 1/100 steps, not
    # accuracy.
    from skimage.registration import phase_cross_correlation
    tex = Texture(41)
    ref = tex.render()
    hann = np.outer(np.hanning(48), np.hanning(48))
    taper = lambda x: (x - x.mean()) * hann  # noqa: E731
    rows, raw = [], []
    for d in ((0.3, -0.6), (1.25, 0.5), (-1.7, 1.1)):
        mov = tex.render(*d)
        r = mr.measure(ref, mov, params())
        for w in r["windows"]:
            if not w["accepted"]:
                continue
            a = ref[w["row"]:w["row"] + 48, w["col"]:w["col"] + 48]
            b = mov[w["row"]:w["row"] + 48, w["col"]:w["col"] + 48]
            s, _, _ = phase_cross_correlation(taper(a), taper(b), upsample_factor=100)
            s0, _, _ = phase_cross_correlation(a, b, upsample_factor=100)
            rows.append((w["dx"] + s[1], w["dy"] + s[0], -s[1] - d[0], -s[0] - d[1]))
            raw.append(max(abs(-s0[1] - d[0]), abs(-s0[0] - d[1])))
    rows = np.array(rows)
    print(json.dumps({"windows": len(rows), "ours_minus_skimage_tapered_max": float(np.abs(rows[:, :2]).max()),
                      "skimage_tapered_error_max": float(np.abs(rows[:, 2:]).max()),
                      "skimage_untapered_error_max": float(max(raw))}))
    assert len(rows) == 48
    assert np.abs(rows[:, :2]).max() < 0.2           # the two methods agree to a fraction of a pixel ...
    assert np.abs(rows[:, 2:]).max() < 0.15          # ... and the tapered DFT finds the known displacement
    assert max(raw) > 0.5                            # untapered crops: the edges pull the peak towards no shift


def test_against_scikit_image_with_masks():
    # masked: Padfield's masked normalized cross-correlation, integer only (upsample_factor is not used)
    from skimage.registration import phase_cross_correlation
    tex = Texture(42)
    ref, mov = tex.render(), tex.render(2, -1)
    h = holes(7, 0.1)
    ref[h] = np.nan
    mov[holes(8, 0.1)] = np.nan
    r = mr.measure(ref, mov, params(min_valid_fraction=0.75, subpixel="none", tolerance=0.5))
    agree = 0
    for w in r["windows"]:
        if not w["accepted"]:
            continue
        sl = (slice(w["row"], w["row"] + 48), slice(w["col"], w["col"] + 48))
        a, b = ref[sl], mov[sl]
        s, _, _ = phase_cross_correlation(np.nan_to_num(a), np.nan_to_num(b), reference_mask=np.isfinite(a),
                                          moving_mask=np.isfinite(b), upsample_factor=100, overlap_ratio=0.3)
        assert np.allclose(s, np.round(s))                  # integer only with masks, whatever upsample_factor
        agree += (w["integer_dx"], w["integer_dy"]) == (-int(s[1]), -int(s[0]))
    print(json.dumps({"accepted": r["accepted"], "agree_with_masked_skimage": agree}))
    assert r["accepted"] >= 12 and agree == r["accepted"]


# Real data (GEOAI_REALDATA=1). Everything below was fixed on 2026-12-04 before the first run, and kept unchanged
# for version 2 of the verdict rules (RS-10-fix).
REAL = os.environ.get("GEOAI_REALDATA") == "1"
REAL_RULES = {
    "band": "nir (B08, 10 m)",
    "measurement_region": {"window_size_pixels": 48, "window_step_pixels": 48,
                           "selection_rule": "a regular grid of 48-pixel windows from the AOI corner, every 48 "
                                             "pixels (16 windows in the 2 km window), fixed before measuring",
                           "stable_features_rationale": "central Tokyo: roads, roofs and paved ground dominate; water, "
                                                        "clouds and flat areas are left to the texture, validity and "
                                                        "peak rules; real change between the dates is not excluded "
                                                        "beforehand",
                           "decided_before_measurement": True},
    "method": {"name": mr.METHOD_NAME, "subpixel": "parabolic", "search_radius_pixels": 4},
    "acceptance": {
        "min_valid_fraction": {"value": 0.8, "rationale": "the validated condition of the sub-pixel bound"},
        "min_texture_std": {"value": 0.01, "rationale": "below this NIR spread a window is water or a flat surface"},
        "min_peak_ncc": {"value": 0.5, "rationale": "a match explaining a quarter of the variance at least"},
        "max_ambiguity_ratio": {"value": 0.9, "rationale": "a second peak this high leaves the match undecided"},
        "min_windows": {"value": 6, "rationale": "a median over at least six windows"},
        "min_quadrants": {"value": 3, "rationale": "windows over most of the 2 km window, not one corner"},
        "max_local_spread_pixels": {"value": 0.5, "rationale": "one translation within half a pixel"},
        "max_fraction_beyond_tolerance": {"value": 0.1, "rationale": "one window in ten may be real change"}},
    "tolerance": {"pixels": 0.3, "rationale": "a third of a pixel: with the 0.15-pixel bound this rules out the "
                                              "half-pixel shifts that make edge-shaped false change; the choice of "
                                              "this test, not a general rule"},
}
PAIRS = [  # (name, reference key, moving key, purpose of the comparison)
    ("distributor_control_2025-01-31", "pc_jan31", "es_jan31", "distributor_equivalence"),
    ("original_vs_reprocessed_2021-02-06", "orig2021", "c1_2021", "processing_difference"),
    ("2025-01-31_vs_02-10", "pc_jan31", "feb10", "temporal_surface_reflectance"),
    ("2025-01-21_vs_01-31_cloudy", "jan21", "pc_jan31", "temporal_surface_reflectance"),
    ("2025-01-21_vs_02-10", "jan21", "feb10", "temporal_surface_reflectance"),
]


def real_spec(ref, mov, band):
    return {"schema_version": 1, "purpose": "RS-10 real data check", "purpose_rationale": "fixed acquisitions of RS-02 to "
            "RS-08", "band": band, "scenes": {"reference": ref, "moving": mov},
            "aoi": {"whole_grid": True, "rationale": "the 2 km window of RS-06"},
            **json.loads(json.dumps({k: REAL_RULES[k] for k in ("measurement_region", "method", "acceptance",
                                                                 "tolerance")}))}


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer and Earth Search; set GEOAI_REALDATA=1")
def test_real_tokyo_pairs(tmp_path):
    import test_compare_scenes as tcs
    import test_quality_mask as tq
    items = {"pc_jan31": (tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", tcs.PC_META),
             "es_jan31": (tq.ES, "sentinel-2-c1-l2a", "S2B_T54SUE_20250131T013157_L2A", ("red", "nir"), "scl",
                          tcs.ES_META),
             "orig2021": (tq.PC, "sentinel-2-l2a", "S2A_MSIL2A_20210206T012831_R074_T54SUE_20210206T143955",
                          ("B04", "B08"), "SCL", tcs.PC_META),
             "c1_2021": (tq.ES, "sentinel-2-c1-l2a", "S2A_T54SUE_20210206T012831_L2A", ("red", "nir"), "scl",
                         tcs.ES_META),
             "jan21": (tq.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250121T012859_R074_T54SUE_20250121T080743",
                       ("B04", "B08"), "SCL", tcs.PC_META),
             "feb10": (tq.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925",
                       ("B04", "B08"), "SCL", tcs.PC_META)}
    sc = {k: tcs._s2_real_scene(tmp_path, *v, k) for k, v in items.items()}
    out, reports = {}, {}
    for name, a, b, purpose in PAIRS:
        res = {}
        for band in ("nir", "red"):
            sp = tmp_path / f"{name}_{band}.json"
            sp.write_text(json.dumps(real_spec(sc[a], sc[b], band)), encoding="utf-8")
            code = mr.main(["--spec", str(sp), "--out-dir", str(tmp_path / f"reg_{name}_{band}")])
            rp = tmp_path / f"reg_{name}_{band}" / "registration_report.json"
            rep = json.loads(rp.read_text(encoding="utf-8"))
            if purpose == "distributor_equivalence":
                # the two distributors' converted files are byte for byte the same image: refused as one image in
                # two roles (its displacement is 0 by identity, not by measurement)
                assert code == 1 and "same image" in " ".join(rep["errors"])
                res[band] = {"refused": rep["errors"]}
                continue
            assert code in (0, 3) and rep["status"] == "ok", rep.get("errors")
            reports[(name, band)] = rp
            res[band] = {"verdict": rep["verdict"], "accepted": rep["accepted_windows"], "quadrants": rep["quadrants"],
                         "global": {k: round(v, 4) for k, v in (rep["global"] or {}).items() if isinstance(v, float)},
                         "spread": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in
                                    (rep["spread"] or {}).items()},
                         "precision_px": rep["precision_px"], "allowance_px": rep["allowance_px"],
                         "max_window_magnitude": rep["max_window_magnitude"],
                         "windows_beyond_tolerance": rep["windows_beyond_tolerance"],
                         "windows_not_within_tolerance": rep["windows_not_within_tolerance"],
                         "reasons": rep["reasons"],
                         "rejected": sorted({w["reason"].split(":")[0].split(" below")[0] for w in rep["windows"]
                                             if not w["accepted"]})}
        out[name] = res
    # the comparisons, with the measured evidence; reruns only for passing pairs
    reruns = {}
    for name, a, b, purpose in PAIRS:
        if purpose == "distributor_equivalence" or out[name]["nir"].get("verdict") != "pass":
            continue
        nir, red = reports[(name, "nir")], reports[(name, "red")]
        align = {"registration_report": str(nir), "registration_report_sha256": mr.tr._sha256(nir),
                 "tolerance_pixels": 0.3, "rationale": REAL_RULES["tolerance"]["rationale"]}
        if out[name]["red"].get("verdict") == "pass":
            align["other_bands_rationale"] = (f"B04 measured separately with the same rules: report "
                                              f"{mr.tr._sha256(red)[:12]}, verdict pass")
        spec = tcs.cmp_spec(sc[a], sc[b], purpose=purpose, alignment=False, tolerances=tcs.REAL_TOL)
        spec["alignment"] = align
        code, rep, od = tcs.compare(tmp_path, spec, out=f"cmp_{name}")
        reruns[name] = {"overall": rep["overall"]["verdict"], "alignment": rep["checks"]["alignment"]["verdict"],
                        "alignment_reason": rep["checks"]["alignment"]["reason"], "comparability": str(od)}
    # index_change only for a passing temporal comparison; the composite only when all three pairs pass (RS-08)
    downstream = {}
    t = reruns.get("2025-01-31_vs_02-10")
    if t and t["overall"] == "pass":
        import index_change as ic
        import test_spectral_indices as tsi
        ndvi = {}
        for k in ("pc_jan31", "feb10"):
            spec = {"schema_version": 1, "index": "NDVI", "rationale": "RS-10 real data check",
                    "denominator_tolerance": {"value": 0.01, "rationale": "about 100 quantization steps of the sum"},
                    "bands": {"red": sc[k]["bands"]["red"], "nir": sc[k]["bands"]["nir"]},
                    "aoi": {"whole_grid": True, "rationale": "the 2 km window of RS-06"}}
            code, prov, _, _ = tsi.run(tmp_path, spec, out=f"ndvi_{k}")
            assert code == 0, prov["errors"]
            ndvi[k] = str(tmp_path / f"ndvi_{k}" / "spectral_index.json")
        code = ic.main(["--before-index", ndvi["pc_jan31"], "--after-index", ndvi["feb10"], "--comparison",
                        str(Path(t["comparability"]) / "comparability.json"), "--difference", "after_minus_before",
                        "--scale", "1", "--out-dir", str(tmp_path / "dndvi")])
        chg = json.loads((tmp_path / "dndvi" / "index_change.json").read_text(encoding="utf-8"))
        downstream["index_change"] = {"exit": code, "status": chg["status"], "pixels": chg.get("pixels"),
                                      "values": chg.get("values") or chg.get("summary")}
    trio = ["2025-01-21_vs_01-31_cloudy", "2025-01-21_vs_02-10", "2025-01-31_vs_02-10"]
    if all((reruns.get(n) or {}).get("overall") == "pass" for n in trio):
        import test_temporal_composite as ttc
        obs = [("jan21", sc["jan21"]), ("jan31", sc["pc_jan31"]), ("feb10", sc["feb10"])]
        reps = [str(Path(reruns[n]["comparability"]) / "comparability.json") for n in trio]
        spec = ttc.comp_spec(obs, reps, {"whole_grid": True, "rationale": "the 2 km window of RS-06"}, minimum=2,
                             start="2025-01-15T00:00:00Z", end="2025-02-15T00:00:00Z")
        code, rec, _ = ttc.run(tmp_path, spec)
        downstream["temporal_composite"] = {"exit": code, "status": rec["status"]}
    else:
        downstream["temporal_composite"] = "not run: not every pair of the three passes"
    print(json.dumps({"rules": "fixed before the run (REAL_RULES)", "pairs": out, "comparisons": reruns,
                      "downstream": downstream}, ensure_ascii=False, indent=1, default=str))
    assert all(out[n][b]["verdict"] in ("pass", "fail", "abstain") for n, *_ in PAIRS[1:] for b in ("nir", "red"))
    # what the runs found, kept as a regression check, not as a target. Version 1 (2026-12-04) judged the original
    # against the reprocessed nir as fail (2 of 16 windows beyond 0.3 with a 0.15 per-axis bound); version 2, with the
    # same rules and the 0.2 Euclidean window allowance, finds 1 of 16 reliably beyond (under one in ten) and the
    # median 0.375 not reliably beyond: abstain. The windows and the tolerance were not changed to keep a verdict.
    v = {n: (out[n]["nir"]["verdict"], out[n]["red"]["verdict"]) for n, *_ in PAIRS[1:]}
    assert v == {"original_vs_reprocessed_2021-02-06": ("abstain", "fail"), "2025-01-31_vs_02-10": ("pass", "pass"),
                 "2025-01-21_vs_01-31_cloudy": ("abstain", "abstain"), "2025-01-21_vs_02-10": ("abstain", "abstain")}
    o = out["original_vs_reprocessed_2021-02-06"]["nir"]
    assert o["global"]["dx"] == pytest.approx(-0.372, abs=0.01) and o["global"]["dy"] == pytest.approx(-0.048, abs=0.01)
    assert o["windows_beyond_tolerance"] == 1
    t = out["2025-01-31_vs_02-10"]
    assert all(t[b]["max_window_magnitude"] + 0.2 <= 0.3 and t[b]["windows_not_within_tolerance"] == 0
               for b in ("nir", "red"))
    assert reruns["2025-01-31_vs_02-10"]["overall"] == "pass" and downstream["index_change"]["exit"] == 0
    assert downstream["index_change"]["pixels"]["valid_both"] == 39181
