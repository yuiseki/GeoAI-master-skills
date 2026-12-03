"""uvx --with numpy --with rasterio --with pytest pytest -q test_index_change.py"""

# Known answers for index_change.py. Both dates are made by the skill's own steps (DN and SCL files, quality_mask.py,
# to_reflectance.py), compared by compare_scenes.py and turned into indices by spectral_indices.py.

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import index_change as ic  # noqa: E402
import test_compare_scenes as tcs  # noqa: E402
import test_spectral_indices as tsi  # noqa: E402

JAN = {**tcs.S2["jan31"], "view": {**tcs.S2["jan31"]["view"], 12: 3.00}}      # B12 (bandId 12) has a view angle
FEB = {**tcs.S2["feb10"], "view": {**tcs.S2["feb10"]["view"], 12: 3.02}}


def date(tmp, name, info, refl, scl=None):
    sc = tsi.s2_scene(tmp, name, refl, scl=scl, pid=info["pid"], item=info["item"])
    tcs.s2_meta(tmp / name, info)
    return sc


def comparison(tmp, before, after, bands, alignment=True, out="cmp"):
    scene = lambda sc: {"bands": {k: sc[b] for k, b in bands.items()},  # noqa: E731
                        "product_metadata": str(Path(sc[next(iter(bands.values()))]["reflectance"]).parent /
                                                "MTD_MSIL2A.xml"),
                        "granule_metadata": str(Path(sc[next(iter(bands.values()))]["reflectance"]).parent /
                                                "MTD_TL.xml")}
    spec = {"schema_version": 1, "purpose": "temporal_surface_reflectance", "purpose_rationale": "test",
            "bands": list(bands), "aoi": {"whole_grid": True, "rationale": "test"},
            "scenes": {"before": scene(before), "after": scene(after)}, "tolerances": tcs.TOL}
    if alignment:
        spec["alignment"] = tcs.ALIGN
    _, rep, od = tcs.compare(tmp, spec, out=out)
    return str(od / "comparability.json"), rep


def index(tmp, scene, name, out, **kw):
    code, p, idx, _ = tsi.run(tmp, tsi.ispec(scene, name, **kw), out=out)
    assert code == 0, p["errors"]
    return str(tmp / out / "spectral_index.json"), idx


def change(tmp, b, a, cmp, difference="before_minus_after", scale=1, out="chg"):
    od = tmp / out
    code = ic.main(["--before-index", b, "--after-index", a, "--comparison", cmp, "--difference", difference,
                    "--scale", str(scale), "--out-dir", str(od)])
    rep = json.loads((od / "index_change.json").read_text(encoding="utf-8"))
    v = None
    if (od / "index_change.tif").exists():
        with rasterio.open(od / "index_change.tif") as d:
            v = d.read(1)
    return code, rep, v


def ndvi_pair(tmp, scl_after=None, alignment=True):
    before = date(tmp, "b", JAN, {"B04": np.full((4, 4), 0.1), "B08": np.full((4, 4), 0.5)})
    after = date(tmp, "a", FEB, {"B04": np.full((4, 4), 0.2), "B08": np.full((4, 4), 0.4)}, scl=scl_after)
    cmp, rep = comparison(tmp, before, after, {"red": "B04", "nir": "B08"}, alignment=alignment)
    bi, _ = index(tmp, before, "NDVI", "ib")
    ai, _ = index(tmp, after, "NDVI", "ia")
    return bi, ai, cmp, rep


def test_dndvi_with_both_signs(tmp_path):
    bi, ai, cmp, rep = ndvi_pair(tmp_path)
    assert rep["overall"]["verdict"] == "pass"
    code, r, v = change(tmp_path, bi, ai, cmp, "after_minus_before", out="up")
    assert code == 0 and np.allclose(v, 1 / 3 - 2 / 3, atol=1e-6)
    assert r["definition"]["sign"] == "positive where the index rose" and r["pixels"]["valid_both"] == 16
    code, r, v = change(tmp_path, bi, ai, cmp, "before_minus_after", out="down")
    assert code == 0 and np.allclose(v, 1 / 3, atol=1e-6)
    assert r["comparison"]["dates"]["before"]["product_id"] == JAN["pid"]


def test_a_scaled_dnbr_with_the_narrow_nir(tmp_path):
    before = date(tmp_path, "b", JAN, {"B8A": np.full((2, 2), 0.5), "B12": np.full((2, 2), 0.1)})
    after = date(tmp_path, "a", FEB, {"B8A": np.full((2, 2), 0.3), "B12": np.full((2, 2), 0.3)})
    cmp, rep = comparison(tmp_path, before, after, {"nir": "B8A", "swir2": "B12"})
    assert rep["overall"]["verdict"] == "pass"
    bi, _ = index(tmp_path, before, "NBR", "ib", configuration="sentinel2_narrow_nir_b8a")
    ai, _ = index(tmp_path, after, "NBR", "ia", configuration="sentinel2_narrow_nir_b8a")
    code, r, v = change(tmp_path, bi, ai, cmp, "before_minus_after", 1000)
    # NBR before (0.5 - 0.1) / 0.6 = 2/3, after 0: dNBR x 1000 = 666.7
    assert code == 0 and np.allclose(v, 1000 * 2 / 3, atol=1e-3) and r["definition"]["common_name"] == \
        "dNBR (scaled x 1000)"


def test_a_comparison_without_alignment_evidence_abstains(tmp_path):
    bi, ai, cmp, rep = ndvi_pair(tmp_path, alignment=False)
    assert rep["overall"]["verdict"] == "abstain"
    code, r, v = change(tmp_path, bi, ai, cmp)
    assert code == 4 and r["status"] == "abstain" and v is None and r["comparison"]["abstained"] == ["alignment"]
    assert not (tmp_path / "chg" / "index_change.tif").exists()


def test_swapped_dates_and_another_comparison_stop(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    code, r, _ = change(tmp_path, ai, bi, cmp, out="swap")
    assert code == 1 and "dates swapped" in " ".join(r["errors"])
    # a comparison of other files (the same dates made again, other reflectance files)
    other = tmp_path / "other"
    other.mkdir()
    b2 = date(other, "b", JAN, {"B04": np.full((4, 4), 0.11), "B08": np.full((4, 4), 0.5)})
    a2 = date(other, "a", FEB, {"B04": np.full((4, 4), 0.2), "B08": np.full((4, 4), 0.41)})
    cmp2, _ = comparison(other, b2, a2, {"red": "B04", "nir": "B08"})
    code, r, _ = change(tmp_path, bi, ai, cmp2, out="other_change")
    assert code == 1 and "not a before file" in " ".join(r["errors"])


def test_band_roles_swapped_in_the_comparison_stop(tmp_path):
    before = date(tmp_path, "b", JAN, {"B04": np.full((4, 4), 0.1), "B08": np.full((4, 4), 0.5)})
    after = date(tmp_path, "a", FEB, {"B04": np.full((4, 4), 0.2), "B08": np.full((4, 4), 0.4)})
    # the comparison put the after date's NIR under "red" and its red under "nir"
    sc_after = {"B04": after["B08"], "B08": after["B04"]}
    cmp, rep = comparison(tmp_path, before, sc_after, {"red": "B04", "nir": "B08"})
    bi, _ = index(tmp_path, before, "NDVI", "ib")
    ai, _ = index(tmp_path, after, "NDVI", "ia")
    code, r, _ = change(tmp_path, bi, ai, cmp)
    assert code == 1 and "band role" in " ".join(r["errors"])


def test_different_indices_or_tolerances_stop(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    after = json.loads(Path(ai).read_text(encoding="utf-8"))
    code, p, _, _ = tsi.run(tmp_path, {**json.loads(json.dumps(after["spec"])), "denominator_tolerance": {
        "value": 0.01, "rationale": "test: another tolerance"}}, out="ia2")
    assert code == 0
    code, r, _ = change(tmp_path, bi, str(tmp_path / "ia2" / "spectral_index.json"), cmp, out="tol")
    assert code == 1 and "denominator tolerance" in " ".join(r["errors"])


def test_pixels_valid_on_one_date_only_are_counted(tmp_path):
    scl = np.full((2, 2), 4)
    scl[0, 0] = 9                                               # a cloud over 4 of the 16 10 m pixels after
    bi, ai, cmp, _ = ndvi_pair(tmp_path, scl_after=scl)
    code, r, v = change(tmp_path, bi, ai, cmp)
    p = r["pixels"]
    assert code == 0 and (p["valid_both"], p["valid_before_only"], p["valid_after_only"]) == (12, 4, 0)
    assert np.isnan(v[:2, :2]).all() and np.isfinite(v[2:, :]).all()


def test_the_sign_and_scale_have_no_default(tmp_path):
    with pytest.raises(SystemExit):
        ic.main(["--before-index", "b", "--after-index", "a", "--comparison", "c", "--scale", "1", "--out-dir",
                 str(tmp_path / "o")])
    with pytest.raises(SystemExit):
        ic.main(["--before-index", "b", "--after-index", "a", "--comparison", "c", "--difference",
                 "before_minus_after", "--out-dir", str(tmp_path / "o")])
