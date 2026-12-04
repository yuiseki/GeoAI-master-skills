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

JAN = {**tcs.S2["jan31"], "view": {**tcs.S2["jan31"]["view"], 2: 3.10, 12: 3.00}}  # B03 (bandId 2), B12 (12)
FEB = {**tcs.S2["feb10"], "view": {**tcs.S2["feb10"]["view"], 2: 3.12, 12: 3.02}}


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


# RS-11: the audit of the inputs (provenance, roles, manifests, the common valid mask, the AOI, the alignment evidence)

def edit_json(path, fn):
    p = Path(path)
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d), encoding="utf-8")


def rebind(cmp):
    """After editing comparability.json, write its new SHA-256 into the mask provenance (the edit is the test's)."""
    c = json.loads(Path(cmp).read_text(encoding="utf-8"))
    edit_json(c["outputs"]["mask_provenance"],
              lambda m: m["comparability_report"].update(sha256=ic.tr._sha256(cmp)))


def three_band_pair(tmp, green_after=None):
    g = np.full((4, 4), 0.08)
    before = date(tmp, "b", JAN, {"B03": g, "B04": np.full((4, 4), 0.1), "B08": np.full((4, 4), 0.5)})
    after = date(tmp, "a", FEB, {"B03": g if green_after is None else green_after, "B04": np.full((4, 4), 0.2),
                                 "B08": np.full((4, 4), 0.4)})
    cmp, rep = comparison(tmp, before, after, {"green": "B03", "red": "B04", "nir": "B08"})
    bi, _ = index(tmp, before, "NDVI", "ib")
    ai, _ = index(tmp, after, "NDVI", "ia")
    return bi, ai, cmp, rep


def test_the_common_valid_mask_is_applied(tmp_path):
    # the compared green band is missing at one after pixel: the NDVI is valid on both dates there, the comparison is
    # not; no change is computed at that pixel
    g = np.full((4, 4), 0.08)
    g[0, 0] = np.nan
    bi, ai, cmp, rep = three_band_pair(tmp_path, green_after=g)
    assert rep["overall"]["verdict"] == "pass" and rep["pixels"]["both_valid"] == 15
    code, r, v = change(tmp_path, bi, ai, cmp, "after_minus_before")
    p = r["pixels"]
    assert code == 0 and np.isnan(v[0, 0]) and np.isfinite(v).sum() == 15
    assert (p["inside_aoi"], p["not_common_valid"], p["common_valid"], p["change_valid"]) == (16, 1, 15, 15)
    assert p["valid_both"] == 16 and r["common_valid_mask"]["sha256"] == rep["outputs"]["mask"]["sha256"]


def test_a_diagnostic_or_edited_mask_stops(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    c = json.loads(Path(cmp).read_text(encoding="utf-8"))
    mp = c["outputs"]["mask_provenance"]
    edit_json(mp, lambda m: m.update(use="diagnostic_only"))
    code, r, v = change(tmp_path, bi, ai, cmp, out="diag")
    assert code == 1 and v is None and "diagnostic" in " ".join(r["errors"])
    edit_json(mp, lambda m: m.update(use="analysis"))
    edit_json(cmp, lambda d: d["outputs"]["mask"].update(use="diagnostic_only"))    # the comparison says diagnostic
    rebind(cmp)
    code, r, _ = change(tmp_path, bi, ai, cmp, out="diag_cmp")
    assert code == 1 and "diagnostic" in " ".join(r["errors"])
    edit_json(cmp, lambda d: d["outputs"]["mask"].update(use="analysis"))
    rebind(cmp)
    with rasterio.open(c["outputs"]["mask"]["path"], "r+") as d:
        d.write(np.zeros((1, 4, 4), "uint8"))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="edited")
    assert code == 1 and "mask" in " ".join(r["errors"]) and "SHA-256" in " ".join(r["errors"])


def test_missing_or_edited_manifests_stop(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    c = json.loads(Path(cmp).read_text(encoding="utf-8"))
    mb = Path(c["manifests"]["before"]["path"])
    saved = mb.read_bytes()
    edit_json(mb, lambda m: m["fields"].pop("acquisition_time"))
    code, r, v = change(tmp_path, bi, ai, cmp, out="edited")
    assert code == 1 and v is None and "is not the one the comparison recorded" in " ".join(r["errors"])
    mb.unlink()
    code, r, _ = change(tmp_path, bi, ai, cmp, out="missing")
    assert code == 1 and "manifest" in " ".join(r["errors"]) and "does not exist" in " ".join(r["errors"])
    mb.write_bytes(saved)
    # a manifest without the acquisition time, its new SHA-256 written into the comparison: no date, no change
    edit_json(mb, lambda m: m["fields"].pop("acquisition_time"))
    edit_json(cmp, lambda d: d["manifests"]["before"].update(sha256=ic.tr._sha256(mb)))
    rebind(cmp)
    code, r, _ = change(tmp_path, bi, ai, cmp, out="no_time")
    assert code == 1 and "acquisition time" in " ".join(r["errors"])


def test_the_band_number_and_the_provenances_of_each_role_are_bound(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    edit_json(bi, lambda p: p["bands"]["red"].update(band_number=7))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="number")
    assert code == 1 and "band number" in " ".join(r["errors"])
    edit_json(bi, lambda p: p["bands"]["red"].update(band_number=3))
    edit_json(ai, lambda p: p["bands"]["nir"]["files"]["quality_mask_provenance"].update(sha256="0" * 64))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="mask_prov")
    assert code == 1 and "quality mask provenance" in " ".join(r["errors"])


def test_kind_schema_and_definition_versions_are_checked(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    edit_json(ai, lambda p: p.update(schema_version=9))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="schema")
    assert code == 1 and "schema_version" in " ".join(r["errors"])
    edit_json(ai, lambda p: p.update(schema_version=1))
    edit_json(bi, lambda p: p["index"].update(definition_version=0))
    edit_json(ai, lambda p: p["index"].update(definition_version=0))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="definition")
    assert code == 1 and "definition version" in " ".join(r["errors"])


def test_the_raster_must_be_the_grid_and_type_its_provenance_says(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    edit_json(ai, lambda p: p["output_grid"].update(width=5))
    edit_json(bi, lambda p: p["output_grid"].update(width=5))
    code, r, _ = change(tmp_path, bi, ai, cmp, out="grid")
    assert code == 1 and "is not the output grid its provenance records" in " ".join(r["errors"])


def aoi_file(tmp, cols):
    """A polygon over the first `cols` 10 m columns of the 4 x 4 test grid, in its CRS."""
    x0, y0 = tsi.X0, tsi.Y0
    g = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {
        "type": "Polygon", "coordinates": [[[x0, y0], [x0 + 10 * cols, y0], [x0 + 10 * cols, y0 - 40], [x0, y0 - 40],
                                            [x0, y0]]]}}]}
    p = tmp / f"aoi_{cols}.geojson"
    p.write_text(json.dumps(g), encoding="utf-8")
    return str(p)


def test_the_aoi_of_the_comparison_and_the_indices_must_be_one(tmp_path):
    before = date(tmp_path, "b", JAN, {"B04": np.full((4, 4), 0.1), "B08": np.full((4, 4), 0.5)})
    after = date(tmp_path, "a", FEB, {"B04": np.full((4, 4), 0.2), "B08": np.full((4, 4), 0.4)})
    aoi = {"path": aoi_file(tmp_path, 3), "crs": tsi.tq.CRS, "rationale": "test: three columns"}
    scene = lambda sc: {"bands": {"red": sc["B04"], "nir": sc["B08"]},  # noqa: E731
                        "product_metadata": str(Path(sc["B04"]["reflectance"]).parent / "MTD_MSIL2A.xml"),
                        "granule_metadata": str(Path(sc["B04"]["reflectance"]).parent / "MTD_TL.xml")}
    spec = {"schema_version": 1, "purpose": "temporal_surface_reflectance", "purpose_rationale": "test",
            "bands": ["red", "nir"], "aoi": aoi, "scenes": {"before": scene(before), "after": scene(after)},
            "tolerances": tcs.TOL, "alignment": tcs.ALIGN}
    _, rep, od = tcs.compare(tmp_path, spec, out="cmp")
    cmp = str(od / "comparability.json")
    assert rep["overall"]["verdict"] == "pass"
    bw, _ = index(tmp_path, before, "NDVI", "ibw")                          # whole grid: another AOI
    aw, _ = index(tmp_path, after, "NDVI", "iaw")
    code, r, _ = change(tmp_path, bw, aw, cmp, out="whole")
    assert code == 1 and "AOI of the comparison and of the indices are not one" in " ".join(r["errors"])
    bi, _ = index(tmp_path, before, "NDVI", "ib", aoi=aoi)
    ai, _ = index(tmp_path, after, "NDVI", "ia", aoi=aoi)
    code, r, v = change(tmp_path, bi, ai, cmp, "after_minus_before", out="same")
    p = r["pixels"]
    assert code == 0 and (p["total"], p["outside_aoi"], p["inside_aoi"], p["change_valid"]) == (16, 4, 12, 12)
    assert np.isnan(v[:, 3]).all() and np.isfinite(v[:, :3]).all()


def test_an_earlier_alignment_check_or_an_old_measured_version_abstains(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    edit_json(cmp, lambda d: d["checks"]["alignment"]["values"].pop("coverage"))
    rebind(cmp)
    code, r, v = change(tmp_path, bi, ai, cmp, out="earlier")
    assert code == 4 and v is None and "earlier" in " ".join(r["errors"])
    old = "measure_registration 1: masked normalized cross-correlation over the pixels valid in both, full integer " \
          "search, separable parabolic sub-pixel peak"

    def v1(d):
        al = d["checks"]["alignment"]["values"]
        al.update(coverage="measured_all_bands", evidence_kind="measured_registration_report",
                  per_band={k: {"evidence_kind": "measured_registration_report", "method_version": old,
                                "report": "r.json", "report_sha256": "0" * 64} for k in ("red", "nir")})
    edit_json(cmp, v1)
    rebind(cmp)
    code, r, _ = change(tmp_path, bi, ai, cmp, out="v1")
    assert code == 4 and "version" in " ".join(r["errors"])


def test_the_record_traces_the_inputs(tmp_path):
    bi, ai, cmp, _ = ndvi_pair(tmp_path)
    code, r, _ = change(tmp_path, bi, ai, cmp, "after_minus_before")
    assert code == 0 and r["schema_version"] == 2
    assert r["comparison"]["dates"]["before"]["sensing_time"] and r["comparison"]["dates"]["after"]["sensing_time"]
    assert r["alignment_evidence"]["coverage"] == "declared_by_analyst"
    assert set(r["roles"]) == {"red", "nir"} and r["roles"]["nir"]["before"]["band_name"] == "B08"
    assert r["outputs"]["index_change"]["grid"]["width"] == 4 and r["aoi"]["whole_grid"] is True
