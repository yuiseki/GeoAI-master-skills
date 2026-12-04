"""uvx --with numpy --with scipy --with rasterio --with pytest pytest -q test_measure_registration.py"""

# Known answers for measure_registration.py. Synthetic textures are a sum of Gaussian blobs whose integral over each
# pixel's footprint is computed analytically (error function), so a sub-pixel displacement is a different sampling
# of one continuous scene, not a Fourier or interpolation shift of an image. The end-to-end tests make the scenes by
# the skill's own steps (DN, quality mask, reflectance) and bind the report to compare_scenes.py.

import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import compare_scenes as cs  # noqa: E402
import measure_registration as mr  # noqa: E402
import test_compare_scenes as tc  # noqa: E402


class Texture:
    """A continuous scene: f(x, y) = sum a_i exp(-((x - cx_i)^2 + (y - cy_i)^2) / (2 s_i^2)); x along columns, y
    along rows, pixel (r, c) covering [c, c + 1) x [r, r + 1)."""

    def __init__(self, seed, height=200, width=200, density=1 / 54, smin=1.0, smax=3.0, margin=12):
        rng = np.random.default_rng(seed)
        n = int((height + 2 * margin) * (width + 2 * margin) * density)
        self.cx = rng.uniform(-margin, width + margin, n)
        self.cy = rng.uniform(-margin, height + margin, n)
        self.s = rng.uniform(smin, smax, n)
        self.a = rng.uniform(-1, 1, n)
        self.h, self.w = height, width

    def _axis(self, centres, length, d):
        from scipy.special import erf
        e = np.arange(length + 1)[None, :] - d - centres[:, None]
        k = np.sqrt(2) * self.s[:, None]
        return self.s[:, None] * np.sqrt(np.pi / 2) * np.diff(erf(e / k), axis=1)

    def render(self, dx=0.0, dy=0.0, gain=0.05, offset=0.2):
        """Pixel means of the scene with every feature displaced by (+dx columns, +dy rows)."""
        gx = self._axis(self.cx, self.w, dx)
        gy = self._axis(self.cy, self.h, dy)
        return offset + gain * ((self.a[:, None] * gy).T @ gx)


def params(**kw):
    p = dict(window_size=48, window_step=48, search_radius=4, subpixel="parabolic", min_valid_fraction=0.8,
             min_texture_std=0.01, min_peak_ncc=0.5, max_ambiguity_ratio=0.9, min_windows=6, min_quadrants=3,
             max_local_spread=0.5, max_fraction_beyond=0.1, tolerance=0.3)
    p.update(kw)
    return p


def run(ref, mov, **kw):
    return mr.measure(ref, mov, params(**kw))


TEX = Texture(7)
REF = TEX.render()


def test_no_displacement_passes():
    r = run(REF, TEX.render())
    assert r["verdict"] == "pass" and r["accepted"] == 16
    assert abs(r["global"]["dx"]) < 0.01 and abs(r["global"]["dy"]) < 0.01      # +1 and -1 compare other pixel pairs


@pytest.mark.parametrize("dx,dy", [(2, 0), (0, -3), (2, -1), (-1, 3), (-3, -2)])
def test_integer_displacements_and_their_sign(dx, dy):
    r = run(REF, TEX.render(dx, dy))
    g = r["global"]
    assert g["dx"] == pytest.approx(dx, abs=0.05) and g["dy"] == pytest.approx(dy, abs=0.05)
    assert g["correction_dx"] == -g["dx"] and g["correction_dy"] == -g["dy"]
    assert r["verdict"] == "fail"
    for w in r["windows"]:
        if w["accepted"]:
            assert round(w["integer_dx"]) == dx and round(w["integer_dy"]) == dy


P = mr.PRECISION["parabolic"]["allowance_px"]          # the Euclidean allowance of a parabolic window


def errors(r, dx, dy):
    """(largest axis error, Euclidean error) of each accepted window against the known displacement."""
    return [(max(abs(w["dx"] - dx), abs(w["dy"] - dy)), math.hypot(w["dx"] - dx, w["dy"] - dy))
            for w in r["windows"] if w["accepted"]]


@pytest.mark.parametrize("d", [0.25, 0.5, 0.75, -0.25, 1.4])
def test_subpixel_displacements_within_the_validated_bound(d):
    e = errors(run(REF, TEX.render(d, -d / 2)), d, -d / 2)
    assert len(e) == 16 and max(x[1] for x in e) <= P


@pytest.mark.parametrize("dx,dy", [(1, 1), (-2, 2), (2, -2), (0.35, 0.35), (-0.6, 0.6), (1.3, -1.3), (0.15, 0.15)])
def test_diagonal_displacements_are_judged_by_their_euclidean_error(dx, dy):
    r = run(REF, TEX.render(dx, dy))
    e = errors(r, dx, dy)
    assert len(e) == 16 and max(x[1] for x in e) <= P
    assert all(x[0] <= x[1] + 1e-12 for x in e)       # the axis error never exceeds the Euclidean one
    if dx == round(dx):
        assert all((w["integer_dx"], w["integer_dy"]) == (dx, dy) for w in r["windows"] if w["accepted"])
    # 0.15 on both axes is 0.21 px: within 0.3 by its larger axis alone, not with the window allowance
    assert r["verdict"] != "pass"


def test_additive_and_multiplicative_radiometric_change():
    for mov in (TEX.render(0.5, 0.25) + 0.08, TEX.render(0.5, 0.25) * 1.4, (TEX.render(0.5, 0.25) - 0.2) * 0.7 + 0.25):
        r = run(REF, mov)
        assert r["global"]["dx"] == pytest.approx(0.5, abs=0.15) and r["global"]["dy"] == pytest.approx(0.25, abs=0.15)


def test_noise():
    rng = np.random.default_rng(3)
    r = run(REF + rng.normal(0, 0.004, REF.shape), TEX.render(0.75, 0) + rng.normal(0, 0.004, REF.shape))
    assert r["global"]["dx"] == pytest.approx(0.75, abs=0.15) and r["accepted"] >= 14


def holes(seed, frac, shape=(200, 200)):
    rng = np.random.default_rng(seed)
    m = np.zeros(shape, bool)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    while m.mean() < frac:
        cy, cx, rad = rng.uniform(0, shape[0]), rng.uniform(0, shape[1]), rng.uniform(3, 8)
        m |= (yy - cy) ** 2 + (xx - cx) ** 2 < rad ** 2
    return m


def test_clouds_are_left_out_not_matched():
    ref, mov = REF.copy(), TEX.render(1.0, 0)
    ref[holes(1, 0.08)] = np.nan
    mov[holes(2, 0.08)] = np.nan
    r = run(ref, mov, min_valid_fraction=0.75)
    assert r["global"]["dx"] == pytest.approx(1.0, abs=0.15) and r["global"]["dy"] == pytest.approx(0, abs=0.15)


def test_the_shape_of_a_mask_is_not_a_feature():
    # the features moved 2 columns; the same cloud holes sit at the same pixels of both. Filling the holes with 0
    # would correlate the hole edges and report 0.
    h = holes(4, 0.15)
    ref, mov = REF.copy(), TEX.render(2, 0)
    ref[h] = np.nan
    mov[h] = np.nan
    r = run(ref, mov, min_valid_fraction=0.6)
    assert r["global"]["dx"] == pytest.approx(2, abs=0.15)
    # a flat surface with the same holes has no texture: nothing to measure
    flat = np.full(REF.shape, 0.2)
    flat[h] = np.nan
    r = run(flat, flat.copy(), min_valid_fraction=0.6)
    assert r["verdict"] == "abstain" and r["accepted"] == 0
    assert all("texture" in w["reason"] for w in r["windows"])


def test_a_local_change_of_the_ground_is_excluded():
    mov = TEX.render()
    mov[48:96, 48:96] = Texture(99).render()[48:96, 48:96]       # one window rebuilt
    r = run(REF, mov)
    w = [x for x in r["windows"] if (x["row"], x["col"]) == (48, 48)][0]
    assert not w["accepted"] and "peak" in w["reason"] and r["accepted"] == 15
    # the window above reaches the rebuilt block through its 4-pixel search margin and reads 0.12 px: within the
    # tolerance by the median, not with its window allowance (0.12 + 0.2 > 0.3), so the verdict does not pass
    above = [x for x in r["windows"] if (x["row"], x["col"]) == (0, 48)][0]
    assert above["magnitude"] > 0.1 and r["windows_not_within_tolerance"] == 1
    assert r["global"]["magnitude"] < 0.01 and r["verdict"] == "abstain"
    assert run(REF, mov, tolerance=0.4)["verdict"] == "pass"


def test_a_uniform_image_cannot_be_measured():
    flat = np.full(REF.shape, 0.2)
    r = run(flat, flat.copy())
    assert r["verdict"] == "abstain" and r["accepted"] == 0


def test_a_periodic_pattern_is_ambiguous():
    yy, xx = np.mgrid[:200, :200]
    per = 0.2 + 0.05 * np.sin(2 * np.pi * xx / 3) * np.sin(2 * np.pi * yy / 3)
    r = run(per, np.roll(per, 1, axis=1))
    assert r["verdict"] == "abstain" and r["accepted"] == 0
    assert any("ambigu" in w["reason"] for w in r["windows"])


def test_too_few_valid_pixels():
    ref = REF.copy()
    ref[holes(5, 0.5)] = np.nan
    r = run(ref, TEX.render())
    assert r["verdict"] == "abstain" and r["accepted"] < 6
    assert any(w["reason"].startswith("valid fraction") for w in r["windows"] if not w["accepted"])


def test_a_displacement_beyond_the_search_radius_is_not_measured():
    r = run(REF, TEX.render(7, 0))
    assert r["verdict"] == "abstain"
    assert all(not w["accepted"] for w in r["windows"])
    assert any("search" in w["reason"] for w in r["windows"])


def split(left, right, cut=100):
    a, b = TEX.render(*left), TEX.render(*right)
    out = a.copy()
    out[:, cut:] = b[:, cut:]
    return out


def test_different_displacements_on_the_left_and_the_right():
    r = run(REF, split((0, 0), (1.5, 0), cut=96))
    assert r["verdict"] == "fail" and r["single_translation_explains"] is False


def test_a_global_median_of_zero_with_large_local_displacements_is_not_aligned():
    tl, br = TEX.render(1.5, 0), TEX.render(-1.5, 0)
    mov = TEX.render()
    mov[:96, :96] = tl[:96, :96]
    mov[96:, 96:] = br[96:, 96:]
    r = run(REF, mov)
    assert abs(r["global"]["dx"]) < 0.2 and r["verdict"] == "fail"
    assert r["spread"]["max_deviation_from_median"] > 1.0 and r["single_translation_explains"] is False


# The verdict rules on windows of known displacement (decide works on the accepted window records)

def fake(disps, size=48, grid=4):
    """Accepted window records on a grid x grid layout of size-pixel windows, with the given (dx, dy)."""
    pos = [(r * size, c * size) for r in range(grid) for c in range(grid)]
    return [{"row": r, "col": c, "dx": float(dx), "dy": float(dy), "accepted": True}
            for (r, c), (dx, dy) in zip(pos, disps)]


def decide(disps, **kw):
    p = params(**kw)
    return mr.decide(fake(disps), p, centre=(96, 96))


def test_errors_on_both_axes_add_up_in_the_euclidean_norm():
    ok = decide([(0.07, 0.07)] * 16)           # 0.099 px: 0.099 + 0.2 within 0.3
    bad = decide([(0.075, 0.075)] * 16)        # 0.075 on each axis but 0.106 px: 0.306 is beyond 0.3
    assert ok["verdict"] == "pass" and bad["verdict"] == "abstain"
    assert bad["global"]["magnitude"] == pytest.approx(math.hypot(0.075, 0.075))
    assert "window" in " ".join(bad["reasons"])


def test_the_allowance_of_the_median_combines_both_axes():
    rng = np.random.default_rng(5)
    d = rng.normal(0, 0.03, (16, 2))
    r = decide([tuple(x) for x in d], tolerance=1.0, max_local_spread=1.0)
    se = [1.2533 * 1.4826 * float(np.median(np.abs(d[:, i] - np.median(d[:, i])))) / 4 for i in (0, 1)]
    assert r["allowance_px"] == pytest.approx(P + 2 * math.hypot(*se))


def test_a_median_near_zero_does_not_hide_a_window_beyond_the_tolerance():
    # one window reliably beyond (0.7 - 0.2 > 0.3); one in sixteen is under max_fraction_beyond, and the spread rule
    # is loose here: only the window rule stops the pass
    r = decide([(0.0, 0.01)] * 15 + [(0.7, 0.0)], max_local_spread=1.0)
    assert abs(r["global"]["dx"]) < 0.01 and r["windows_beyond_tolerance"] == 1 and r["verdict"] == "abstain"
    assert "reliable local misregistration" in " ".join(r["reasons"])
    # a window not reliably beyond, but not within with its allowance (0.2 + 0.2 > 0.3)
    r = decide([(0.0, 0.01)] * 15 + [(0.2, 0.0)])
    assert r["windows_beyond_tolerance"] == 0 and r["windows_not_within_tolerance"] == 1
    assert r["verdict"] == "abstain"


def test_a_local_shift_in_one_window_of_a_real_scene():
    mov = TEX.render()
    mov[48:96, 48:96] = TEX.render(0.7, 0)[48:96, 48:96]
    r = run(REF, mov, max_local_spread=1.0)
    assert abs(r["global"]["dx"]) < 0.05 and r["windows_beyond_tolerance"] == 1 and r["verdict"] == "abstain"


def test_the_pass_boundary_of_the_tolerance():
    m = math.hypot(0.06, 0.08)
    assert decide([(0.06, 0.08)] * 16, tolerance=m + P)["verdict"] == "pass"
    assert decide([(0.06, 0.08)] * 16, tolerance=m + P - 1e-9)["verdict"] == "abstain"


def test_the_fail_boundary_of_the_tolerance():
    m = math.hypot(0.36, 0.48)
    assert decide([(0.36, 0.48)] * 16, tolerance=m - P + 1e-9)["verdict"] == "abstain"
    assert decide([(0.36, 0.48)] * 16, tolerance=m - P - 1e-9)["verdict"] == "fail"


def test_unvalidated_precision_conditions_abstain():
    for kw in (dict(window_size=32, window_step=32), dict(min_valid_fraction=0.7),
               dict(subpixel="none", window_size=32, window_step=32)):
        r = run(REF, TEX.render(3, 0), tolerance=0.5, **kw)        # a 3-pixel shift, plainly beyond 0.5
        assert r["precision_px"] is None and r["verdict"] == "abstain", kw
        assert "not validated" in " ".join(r["reasons"]) and "not validated" in r["precision_basis"]


def test_tied_peaks_are_ambiguous_and_a_flat_peak_has_no_vertex():
    surf = np.full((9, 9), 0.1)
    surf[4, 2] = surf[4, 6] = 0.9                       # two equal, separated maxima
    assert mr.second_peak(surf, 4, 2) == pytest.approx(0.9)
    surf[4, 1:8] = 0.9                                  # a flat ridge: no other local maximum ...
    assert mr.second_peak(surf, 4, 4) is None
    assert mr.parabola(0.9, 0.9, 0.9) is None           # ... and no curved vertex
    assert mr.parabola(0.9, 0.9, 0.5) == pytest.approx(-0.5)


def test_a_pattern_with_two_equal_matches_is_not_measured():
    yy, xx = np.mgrid[:200, :200]
    per = 0.2 + 0.05 * np.sin(2 * np.pi * xx / 4) + 0.03 * np.sin(2 * np.pi * yy / 7.3)
    r = run(per, np.roll(per, 1, axis=1))                # matches at +1 and -3 columns, equally good
    assert r["accepted"] == 0 and r["verdict"] == "abstain"
    assert all("ambigu" in w["reason"] for w in r["windows"])


def test_a_ridge_without_a_peak_is_not_measured():
    yy = np.mgrid[:200, :200][0]
    ridge = 0.2 + 0.05 * np.sin(2 * np.pi * yy / 23.0) + 0.02 * np.sin(2 * np.pi * yy / 9.1)    # no texture along x
    r = run(ridge, ridge.copy())
    assert r["accepted"] == 0 and r["verdict"] == "abstain"


def test_a_tolerance_finer_than_the_precision_abstains():
    r = run(REF, TEX.render(), tolerance=0.1)
    assert r["verdict"] == "abstain" and "precision" in " ".join(r["reasons"])


def test_integer_mode_claims_its_euclidean_allowance():
    # an integer peak is up to half a pixel off on each axis: 0.71 px on the diagonal, 0.9 with the margin
    Pi = mr.PRECISION["none"]["allowance_px"]
    assert Pi >= math.sqrt(0.5)
    r = run(REF, TEX.render(0.25, 0), subpixel="none", tolerance=1.0)
    assert r["precision_px"] == Pi and r["global"]["dx"] == 0 and r["verdict"] == "pass"
    assert run(REF, TEX.render(0.25, 0), subpixel="none", tolerance=0.5)["verdict"] == "abstain"
    assert run(REF, TEX.render(3, 0), subpixel="none", tolerance=1.0)["verdict"] == "fail"


def test_windows_in_one_corner_do_not_cover_the_area():
    ref = REF.copy()                                   # only the top-left corner of the AOI can be measured
    ref[100:, :] = np.nan
    ref[:, 100:] = np.nan
    # 48-pixel windows (validated conditions, so only the quadrant rule can stop the pass): 4 in one quadrant
    r = mr.measure(ref, TEX.render(), params(min_windows=4, tolerance=1.0))
    assert r["accepted"] == 4 and r["precision_px"] is not None
    assert r["verdict"] == "abstain" and r["quadrants"] == 1 and "quadrants" in " ".join(r["reasons"])


def test_the_window_count_condition():
    r = run(REF, TEX.render(), min_windows=17)
    assert r["verdict"] == "abstain" and "windows" in " ".join(r["reasons"])


def test_the_tolerance_decides():
    r = run(REF, TEX.render(0.25, 0), tolerance=0.6)
    assert r["verdict"] == "pass"
    r = run(REF, TEX.render(0.25, 0), tolerance=0.3)
    assert r["verdict"] == "abstain"                 # 0.25 + 0.2 does not fit in 0.3, and 0.25 is not beyond it


# End to end: scenes made by the skill's own steps

def dn(refl):
    return np.clip(np.round(refl * 10000 + 1000), 1, 65535).astype(int)


def scene(tmp, name, refl, key="jan31", clouds=None):
    scl = np.full(refl.shape, 4)
    if clouds is not None:
        scl[clouds] = 9
    return tc.s2_scene(tmp, name, scl, red=dn(refl * 0.5), nir=dn(refl), key=key)


ACCEPT = {k: {"value": v, "rationale": "test"} for k, v in dict(
    min_valid_fraction=0.8, min_texture_std=0.01, min_peak_ncc=0.5, max_ambiguity_ratio=0.9, min_windows=6,
    min_quadrants=3, max_local_spread_pixels=0.5, max_fraction_beyond_tolerance=0.1).items()}


def reg_spec(ref, mov, band="nir", **kw):
    s = {"schema_version": 1, "purpose": "test", "purpose_rationale": "test", "band": band,
         "scenes": {"reference": ref, "moving": mov},
         "aoi": {"whole_grid": True, "rationale": "test: the whole window"},
         "measurement_region": {"window_size_pixels": 48, "window_step_pixels": 48,
                                "selection_rule": "a regular grid of windows over the AOI, fixed before measuring",
                                "stable_features_rationale": "test: a synthetic static scene",
                                "decided_before_measurement": True},
         "method": {"name": mr.METHOD_NAME, "subpixel": "parabolic", "search_radius_pixels": 4},
         "acceptance": json.loads(json.dumps(ACCEPT)),
         "tolerance": {"pixels": 0.3, "rationale": "test"}}
    for k, v in kw.items():
        s[k] = v
    return s


def measure(tmp, spec, out="reg"):
    sp = tmp / f"{out}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    code = mr.main(["--spec", str(sp), "--out-dir", str(tmp / out)])
    rep = json.loads((tmp / out / "registration_report.json").read_text(encoding="utf-8"),
                     parse_constant=lambda x: pytest.fail(f"non-standard JSON {x}"))
    return code, rep, tmp / out


@pytest.fixture(scope="module")
def scenes(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("scenes")
    noise = np.random.default_rng(11).normal(0, 0.002, REF.shape)       # another acquisition: not the same file
    return {"jan31": scene(tmp, "a", REF, "jan31"), "feb10": scene(tmp, "b", TEX.render() + noise, "feb10"),
            "feb10_shifted": scene(tmp, "c", TEX.render(1, 0), "feb10"), "tmp": tmp}


def test_a_report_end_to_end(tmp_path, scenes):
    code, rep, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    assert code == 0 and rep["verdict"] == "pass" and rep["status"] == "ok"
    assert rep["inputs"]["reference"]["product_id"] == tc.S2["jan31"]["pid"]
    assert rep["inputs"]["moving"]["product_id"] == tc.S2["feb10"]["pid"]
    assert rep["inputs"]["reference"]["band_name"] == "B08" and len(rep["inputs"]["reference"]["sha256"]) == 64
    assert rep["conventions"]["displacement"].startswith("moving minus reference")
    rows = list(csv.DictReader(open(out / "windows.csv", encoding="utf-8")))
    assert len(rows) == 16 and {"row", "col", "valid_fraction", "texture_std", "peak_ncc", "ambiguity_ratio",
                                "at_search_border", "accepted", "reason"} <= set(rows[0])
    code, rep, _ = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10_shifted"]), out="shifted")
    g = rep["global"]
    assert code == 3 and rep["verdict"] == "fail" and g["dx"] == pytest.approx(1, abs=0.15)
    assert g["dx_m"] == pytest.approx(10 * g["dx"]) and g["dy_m"] == pytest.approx(-10 * g["dy"], abs=1e-9)
    assert rep["grid_identical"] is True                 # one grid, and still a measured displacement


def test_the_same_image_in_both_roles_stops(tmp_path, scenes):
    code, rep, _ = measure(tmp_path, reg_spec(scenes["jan31"], scenes["jan31"]))
    assert code == 1 and "same" in " ".join(rep["errors"])


def test_a_missing_acceptance_rule_stops(tmp_path, scenes):
    s = reg_spec(scenes["jan31"], scenes["feb10"])
    del s["acceptance"]["min_windows"]
    code, rep, _ = measure(tmp_path, s)
    assert code == 1 and "min_windows" in " ".join(rep["errors"])
    s = reg_spec(scenes["jan31"], scenes["feb10"])
    s["acceptance"]["min_peak_ncc"] = {"value": 0.5}                   # a value with no rationale
    code, rep, _ = measure(tmp_path, s, out="no_rationale")
    assert code == 1 and "min_peak_ncc" in " ".join(rep["errors"])
    s = reg_spec(scenes["jan31"], scenes["feb10"])
    s["measurement_region"]["decided_before_measurement"] = False
    code, rep, _ = measure(tmp_path, s, out="late")
    assert code == 1 and "before" in " ".join(rep["errors"])


def test_a_different_grid_stops(tmp_path, scenes):
    other = tc.s2_scene(tmp_path, "o", np.full((200, 200), 4), red=dn(REF), nir=dn(REF), key="feb10", x0=tc.X0 + 5)
    code, rep, _ = measure(tmp_path, reg_spec(scenes["jan31"], other))
    assert code == 1 and "grid" in " ".join(rep["errors"])


def test_an_existing_output_is_refused(tmp_path, scenes):
    (tmp_path / "reg").mkdir()
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps(reg_spec(scenes["jan31"], scenes["feb10"])), encoding="utf-8")
    assert mr.main(["--spec", str(sp), "--out-dir", str(tmp_path / "reg")]) == 1
    assert list((tmp_path / "reg").iterdir()) == []


# Binding to compare_scenes.py

def comparison(tmp, scenes, before, after, report_dir, bands=("nir",), **align):
    a = {"registration_report": str(report_dir / "registration_report.json"),
         "registration_report_sha256": cs.tr._sha256(report_dir / "registration_report.json"),
         "tolerance_pixels": 0.3, "rationale": "test"}
    a.update(align)
    spec = tc.cmp_spec(scenes[before], scenes[after], alignment=False)
    spec["bands"] = list(bands)
    spec["alignment"] = a
    return tc.compare(tmp, spec, out=f"cmp_{len(list(tmp.iterdir()))}")


def test_a_passing_measurement_is_bound_as_measured_evidence(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    code, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out)
    al = rep["checks"]["alignment"]
    assert al["verdict"] == "pass" and al["values"]["evidence_kind"] == "measured_registration_report"
    assert code == 0 and rep["overall"]["verdict"] == "pass"


def test_a_failing_measurement_fails_the_alignment(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10_shifted"]))
    _, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10_shifted", out)
    assert rep["checks"]["alignment"]["verdict"] == "fail"


def test_an_abstaining_measurement_abstains(tmp_path, scenes):
    s = reg_spec(scenes["jan31"], scenes["feb10"])
    s["acceptance"]["min_windows"] = {"value": 17, "rationale": "test: more windows than the grid holds"}
    _, rep0, out = measure(tmp_path, s)
    assert rep0["verdict"] == "abstain"
    _, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out)
    assert rep["checks"]["alignment"]["verdict"] == "abstain"


def test_the_report_is_bound_by_its_sha256_roles_and_images(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    code, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out, registration_report_sha256="0" * 64)
    assert code == 1 and "SHA-256" in " ".join(rep["errors"])
    code, rep, _ = comparison(tmp_path, scenes, "feb10", "jan31", out)               # before and after swapped
    assert code == 1 and "before" in " ".join(rep["errors"])
    code, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10_shifted", out)       # another moving image
    assert code == 1 and "after" in " ".join(rep["errors"])


def test_a_refused_report_or_an_unmeasured_band_stops(tmp_path, scenes):
    d = tmp_path / "refused"
    d.mkdir()
    (d / "registration_report.json").write_text(json.dumps({"kind": "registration_report", "status": "failed",
                                                            "errors": ["test"]}), encoding="utf-8")
    code, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", d)
    assert code == 1 and "not a completed registration report" in " ".join(rep["errors"])
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))       # B08 measured, B04 compared
    code, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out, bands=("red",))
    assert code == 1 and "not among the compared bands" in " ".join(rep["errors"])


def test_evidence_for_another_band_needs_a_reason(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    _, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out, bands=("red", "nir"))
    assert rep["checks"]["alignment"]["verdict"] == "abstain" and "red" in rep["checks"]["alignment"]["reason"]
    _, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out, bands=("red", "nir"),
                           other_bands_rationale="test: B04 and B08 share one focal plane and one grid")
    assert rep["checks"]["alignment"]["verdict"] == "pass"


def test_a_comparison_needing_a_finer_tolerance_does_not_use_the_report(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    _, rep, _ = comparison(tmp_path, scenes, "jan31", "feb10", out, tolerance_pixels=0.2)
    assert rep["checks"]["alignment"]["verdict"] == "abstain"


def test_another_aoi_or_method_version_abstains(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    rp = out / "registration_report.json"
    rep = json.loads(rp.read_text(encoding="utf-8"))
    rep["method"]["version"] = "an older version"
    old = tmp_path / "old"
    old.mkdir()
    (old / "registration_report.json").write_text(json.dumps(rep), encoding="utf-8")
    _, c, _ = comparison(tmp_path, scenes, "jan31", "feb10", old)
    assert c["checks"]["alignment"]["verdict"] == "abstain" and "version" in c["checks"]["alignment"]["reason"]
    # a report of version 1 was judged by the per-axis bound and the median alone: not evidence for this version
    rep["method"]["version"] = V1
    (old / "registration_report.json").write_text(json.dumps(rep), encoding="utf-8")
    _, c, _ = comparison(tmp_path, scenes, "jan31", "feb10", old)
    assert c["checks"]["alignment"]["verdict"] == "abstain" and "version" in c["checks"]["alignment"]["reason"]
    rep = json.loads(rp.read_text(encoding="utf-8"))
    rep["aoi"] = {"whole_grid": False, "path": "elsewhere.geojson", "sha256": "1" * 64}
    other = tmp_path / "other_aoi"
    other.mkdir()
    (other / "registration_report.json").write_text(json.dumps(rep), encoding="utf-8")
    _, c, _ = comparison(tmp_path, scenes, "jan31", "feb10", other)
    assert c["checks"]["alignment"]["verdict"] == "abstain" and "AOI" in c["checks"]["alignment"]["reason"]


V1 = ("measure_registration 1: masked normalized cross-correlation over the pixels valid in both, full integer "
      "search, separable parabolic sub-pixel peak")


def test_another_resolution_is_refused(tmp_path, scenes):
    _, _, out = measure(tmp_path, reg_spec(scenes["jan31"], scenes["feb10"]))
    rep = json.loads((out / "registration_report.json").read_text(encoding="utf-8"))
    rep["grid"]["transform"][0] = 20.0
    d = tmp_path / "res"
    d.mkdir()
    (d / "registration_report.json").write_text(json.dumps(rep), encoding="utf-8")
    code, c, _ = comparison(tmp_path, scenes, "jan31", "feb10", d)
    assert code == 1 and "grid" in " ".join(c["errors"])


def reports(tmp, scenes, before, after, bands=("nir", "red")):
    """One measured report per band: [{path, sha256}] for alignment.registration_reports."""
    out = []
    for band in bands:
        spec = reg_spec(scenes[before], scenes[after], band=band)
        if band == "red":                    # the synthetic red is half the NIR: half its spread
            spec["acceptance"]["min_texture_std"] = {"value": 0.004, "rationale": "test: half of the NIR rule"}
        _, _, d = measure(tmp, spec, out=f"reg_{band}_{before}_{after}")
        out.append({"path": str(d / "registration_report.json"),
                    "sha256": cs.tr._sha256(d / "registration_report.json")})
    return out


def multi(tmp, scenes, before, after, regs, bands=("red", "nir"), **extra):
    spec = tc.cmp_spec(scenes[before], scenes[after], alignment=False)
    spec["bands"] = list(bands)
    spec["alignment"] = {"registration_reports": regs, "tolerance_pixels": 0.3, "rationale": "test", **extra}
    return tc.compare(tmp, spec, out=f"cmp_{len(list(tmp.iterdir()))}")


def test_every_compared_band_measured_is_recorded_per_band(tmp_path, scenes):
    regs = reports(tmp_path, scenes, "jan31", "feb10")
    code, rep, _ = multi(tmp_path, scenes, "jan31", "feb10", regs)
    al = rep["checks"]["alignment"]
    assert code == 0 and al["verdict"] == "pass" and al["values"]["coverage"] == "measured_all_bands"
    pb = al["values"]["per_band"]
    assert set(pb) == {"red", "nir"} and all(x["evidence_kind"] == "measured_registration_report" for x in pb.values())
    assert {pb["red"]["band_name"], pb["nir"]["band_name"]} == {"B04", "B08"}
    assert pb["nir"]["report_sha256"] == regs[0]["sha256"] and pb["nir"]["method_version"] in cs.REGISTRATION_VERSIONS
    assert al["values"]["declared_bands"] == []


def test_an_unmeasured_band_is_never_recorded_as_measured(tmp_path, scenes):
    regs = reports(tmp_path, scenes, "jan31", "feb10", bands=("nir",))
    _, rep, _ = multi(tmp_path, scenes, "jan31", "feb10", regs)
    assert rep["checks"]["alignment"]["verdict"] == "abstain"
    assert rep["checks"]["alignment"]["values"]["per_band"]["red"]["evidence_kind"] == "not_measured"
    _, rep, _ = multi(tmp_path, scenes, "jan31", "feb10", regs, other_bands_rationale="test: one focal plane")
    v = rep["checks"]["alignment"]["values"]
    assert rep["checks"]["alignment"]["verdict"] == "pass" and v["coverage"] == "measured_with_declared_bands"
    assert v["per_band"]["red"]["evidence_kind"] == "declared_by_analyst" and v["declared_bands"] == ["red"]
    assert "declared" in rep["checks"]["alignment"]["reason"]


def test_two_reports_for_one_band_stop(tmp_path, scenes):
    regs = reports(tmp_path, scenes, "jan31", "feb10", bands=("nir",))
    code, rep, _ = multi(tmp_path, scenes, "jan31", "feb10", regs + regs)
    assert code == 1 and "two registration reports" in " ".join(rep["errors"])


@pytest.mark.parametrize("field,value,word", [("band_number", 99, "band number"),
                                              ("provenance_sha256", "0" * 64, "provenance"),
                                              ("quality_mask_provenance_sha256", "0" * 64, "quality mask")])
def test_a_report_of_another_band_number_or_provenance_stops(tmp_path, scenes, field, value, word):
    regs = reports(tmp_path, scenes, "jan31", "feb10")
    p = Path(regs[0]["path"])
    rep = json.loads(p.read_text(encoding="utf-8"))
    rep["inputs"]["moving"][field] = value
    d = tmp_path / "edited"
    d.mkdir()
    (d / "registration_report.json").write_text(json.dumps(rep), encoding="utf-8")
    regs[0] = {"path": str(d / "registration_report.json"), "sha256": cs.tr._sha256(d / "registration_report.json")}
    code, c, _ = multi(tmp_path, scenes, "jan31", "feb10", regs)
    assert code == 1 and word in " ".join(c["errors"])


def test_a_failing_band_fails_the_alignment(tmp_path, scenes):
    regs = reports(tmp_path, scenes, "jan31", "feb10_shifted")
    _, rep, _ = multi(tmp_path, scenes, "jan31", "feb10_shifted", regs)
    assert rep["checks"]["alignment"]["verdict"] == "fail"
    assert rep["checks"]["alignment"]["values"]["per_band"]["nir"]["verdict"] == "fail"


def test_declared_evidence_is_kept_and_marked_as_declared(tmp_path, scenes):
    spec = tc.cmp_spec(scenes["jan31"], scenes["feb10"])
    code, rep, _ = tc.compare(tmp_path, spec)
    al = rep["checks"]["alignment"]
    assert al["verdict"] == "pass" and al["values"]["evidence_kind"] == "declared_by_analyst"
    assert "not measured by this skill" in al["reason"] and al["values"]["coverage"] == "declared_by_analyst"
    assert all(x["evidence_kind"] == "declared_by_analyst" for x in al["values"]["per_band"].values())


def test_the_example_spec_in_assets_is_complete():
    s = json.loads((Path(__file__).parent.parent / "assets" / "registration-spec-example.json").read_text(
        encoding="utf-8"))
    p = mr.read_spec(s, Path("."))
    assert p["tolerance"] == 0.3 and p["subpixel"] == "parabolic" and p["window_size"] == 48
