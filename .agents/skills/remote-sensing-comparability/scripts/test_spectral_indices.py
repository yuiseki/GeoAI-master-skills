"""uvx --with numpy --with rasterio --with pytest pytest -q test_spectral_indices.py"""

# Known answers for spectral_indices.py. Every band is made by the skill's own steps on small synthetic files: DN and
# SCL (or QA_PIXEL) GeoTIFFs, quality_mask.py, then to_reflectance.py with the mask and its provenance. With
# GEOAI_REALDATA=1 only, fixed real items of Planetary Computer go through the same steps.

import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import spectral_indices as si  # noqa: E402
import test_quality_mask as tq  # noqa: E402
import test_to_reflectance as tt  # noqa: E402
import to_reflectance as t  # noqa: E402

X0, Y0 = tq.X0, tq.Y0
S2_PID, S2_ITEM = tq.S2_PID, tq.S2_ITEM
OTHER_PID = "S2B_MSIL2A_20250210T012819_N0511_R074_T54SUE_20250210T025925.SAFE"
OTHER_ITEM = "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925"
NATIVE = {"B03": 10.0, "B04": 10.0, "B08": 10.0, "B8A": 20.0, "B11": 20.0, "B12": 20.0}
NUMBER = {"B03": 2, "B04": 3, "B05": 4, "B08": 7, "B8A": 8, "B11": 11, "B12": 12}
ROLE_S2 = {"green": "B03", "red": "B04", "nir": "B08", "swir1": "B11", "swir2": "B12"}
NEED = {"NDVI": ("nir", "red"), "NDWI": ("green", "nir"), "MNDWI": ("green", "swir1"), "NDBI": ("swir1", "nir"),
        "NDMI": ("nir", "swir1"), "NBR": ("nir", "swir2")}
KNOWN = {"red": 0.2, "green": 0.3, "nir": 0.6, "swir1": 0.4, "swir2": 0.1}
EXPECTED = {"NDVI": 1 / 2, "NDWI": -1 / 3, "MNDWI": -1 / 7, "NDBI": -1 / 5, "NDMI": 1 / 5, "NBR": 5 / 7}
AGG = {"method": "area_mean", "rule": "all_fine_pixels_valid", "rationale": "test: the coarsest native resolution"}


def dn(r):
    """Sentinel-2 PB >= 04.00 DNs of reflectance r (NaN becomes the fill 0)."""
    a = np.asarray(r, float)
    out = np.where(np.isnan(a), 0, np.round(a * 10000) + 1000)
    assert out.min() >= 0 and out.max() < 65536
    return out.astype("uint16")


def s2_scene(base, name, refl, scl=None, pid=S2_PID, item=S2_ITEM, res=None, shift20=(0.0, 0.0), exclude=None,
             keep=None, exclude20=None, keep20=None, with_mask=True, x0=X0, y0=Y0, crs=tq.CRS):
    """Bands of one Sentinel-2 product, converted with quality masks. refl maps a band (B03 ...) to reflectance at
    its resolution (10 m arrays twice the 20 m shape). Returns {band: {reflectance, provenance,
    quality_mask_provenance}}."""
    d = base / name
    d.mkdir()
    res = {**NATIVE, **(res or {})}
    shapes = {b: np.atleast_2d(np.asarray(v)).shape for b, v in refl.items()}
    h20, w20 = next((s[0] // (2 if res[b] == 10 else 1), s[1] // (2 if res[b] == 10 else 1))
                    for b, s in shapes.items())
    scl = np.full((h20, w20), 4) if scl is None else np.atleast_2d(np.asarray(scl))
    groups = {}
    for b in refl:
        groups.setdefault(res[b], []).append(b)
    out = {}
    for r, bands in sorted(groups.items()):
        bx, by = x0, y0
        x0, y0 = (bx + shift20[0], by + shift20[1]) if r == 20 else (bx, by)
        sclp = d / f"scl_{int(r)}.tif"
        if not (r == 20 and shift20 != (0.0, 0.0)) and (d / "scl.tif").exists():
            sclp = d / "scl.tif"
        elif not (r == 20 and shift20 != (0.0, 0.0)):
            sclp = d / "scl.tif"
            tq.tif(sclp, scl, res=20.0, x0=bx, y0=by, crs=crs)
        else:
            tq.tif(sclp, scl, res=20.0, x0=x0, y0=y0, crs=crs)
        dns = {}
        for b in bands:
            dns[b] = tq.tif(d / f"{b}_dn.tif", dn(refl[b]), dtype="uint16", res=r, x0=x0, y0=y0, crs=crs)
        h, w = shapes[bands[0]]
        g = tq.grid(w, h, r, x0=x0, y0=y0, crs=crs)
        x0, y0 = bx, by
        ex, kp = (exclude20, keep20) if r == 20 and exclude20 is not None else (exclude, keep)
        pol = {} if ex is None else {"policy": tq.policy(ex, kp)}
        mspec = tq.s2_spec(g, product_id=pid, item_id=item, bands=list(bands),
                           qa_assets={"scl": {"asset_id": "SCL", "item_id": item, "product_id": pid}},
                           target={"item_id": item, "asset_id": bands[0], "product_id": pid, "grid": g},
                           same_product_evidence=[f"SCL and the bands are assets of the STAC item {item}"], **pol)
        mname = f"mask{int(r)}"
        code, _, p = tq.make(d, mspec, {"scl": sclp}, name=mname, target=dns[bands[0]])
        assert code == 0, p["errors"]
        for b in bands:
            rs = tt.s2_spec(item_id=item, product_id=pid, band_name=b, band_number=NUMBER[b], asset_id=b,
                            band_offsets={t.s2_band(b): -1000.0})
            sp = d / f"{b}.spec.json"
            sp.write_text(json.dumps(rs), encoding="utf-8")
            argv = [str(dns[b]), "--spec", str(sp), "--out", str(d / f"{b}_refl.tif"), "--provenance",
                    str(d / f"{b}_refl.json")]
            if with_mask:
                argv += ["--mask", str(d / f"{mname}.tif"), "--mask-provenance", str(d / f"{mname}.json")]
            code = t.main(argv)
            assert code == 0, json.loads((d / f"{b}_refl.json").read_text(encoding="utf-8"))["errors"]
            out[b] = {"reflectance": str(d / f"{b}_refl.tif"), "provenance": str(d / f"{b}_refl.json")}
            if with_mask:
                out[b]["quality_mask_provenance"] = str(d / f"{mname}.json")
    return out


def known_scene(tmp_path, name="s", h20=2, w20=2, **kw):
    v = {**KNOWN, "nir_narrow": KNOWN["nir"]}
    refl = {"B03": np.full((2 * h20, 2 * w20), v["green"]), "B04": np.full((2 * h20, 2 * w20), v["red"]),
            "B08": np.full((2 * h20, 2 * w20), v["nir"]), "B8A": np.full((h20, w20), v["nir_narrow"]),
            "B11": np.full((h20, w20), v["swir1"]), "B12": np.full((h20, w20), v["swir2"])}
    return s2_scene(tmp_path, name, refl, **kw)


def ispec(scene, index, tol=1e-3, roles=None, configuration=None, aggregation=AGG, aoi=None, **kw):
    base = {**ROLE_S2, "nir": "B8A"} if configuration == "sentinel2_narrow_nir_b8a" else ROLE_S2
    roles = {**base, **(roles or {})}
    s = {"schema_version": 1, "index": index, "rationale": "test",
         "denominator_tolerance": {"value": tol, "rationale": "test: ten quantization steps of the sum"},
         "bands": {role: dict(scene[roles[role]]) for role in NEED.get(index, ("nir", "red"))},
         "aoi": aoi or {"whole_grid": True, "rationale": "test: the whole window"}}
    if configuration is not None:
        s["configuration"] = configuration
    if aggregation is not None:
        s["aggregation"] = dict(aggregation)
    s.update(kw)
    return s


def run(tmp_path, spec, out="out"):
    sp = tmp_path / f"{out}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    od = tmp_path / out
    code = si.main(["--spec", str(sp), "--out-dir", str(od)])
    p = json.loads((od / "spectral_index.json").read_text(encoding="utf-8"),
                   parse_constant=lambda x: pytest.fail(f"non-standard JSON {x}"))
    idx = mask = None
    if (od / "spectral_index.tif").exists():
        with rasterio.open(od / "spectral_index.tif") as d:
            assert d.dtypes[0] == "float32" and np.isnan(d.nodata) and d.count == 1
            assert (d.scales[0], d.offsets[0]) == (1.0, 0.0)
            idx = d.read(1)
        with rasterio.open(od / "spectral_index_valid_mask.tif") as d:
            assert d.dtypes[0] == "uint8" and d.nodata is None and d.count == 1
            mask = d.read(1)
    return code, p, idx, mask


def errors(p):
    return " ".join(p.get("errors", []))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# The definitions

def test_six_indices_and_their_bands_are_defined():
    assert set(si.INDICES) == set(NEED)
    for name, (a, b) in NEED.items():
        assert (si.INDICES[name]["a"], si.INDICES[name]["b"]) == (a, b)
    assert "McFeeters" in si.INDICES["NDWI"]["definition"]
    for name in ("EVI", "SAVI", "NDSI"):
        assert name not in si.INDICES


@pytest.mark.parametrize("platform, expected", [
    ("sentinel-2b", {"green": ("B3", 2), "red": ("B4", 3), "nir": ("B8", 7), "swir1": ("B11", 11),
                     "swir2": ("B12", 12)}),
    ("landsat-5", {"green": ("green", 2), "red": ("red", 3), "nir": ("nir08", 4), "swir1": ("swir16", 5),
                   "swir2": ("swir22", 7)}),
    ("landsat-7", {"green": ("green", 2), "red": ("red", 3), "nir": ("nir08", 4), "swir1": ("swir16", 5),
                   "swir2": ("swir22", 7)}),
    ("landsat-9", {"green": ("green", 3), "red": ("red", 4), "nir": ("nir08", 5), "swir1": ("swir16", 6),
                   "swir2": ("swir22", 7)})])
def test_band_roles_by_sensor(platform, expected):
    for role, band in expected.items():
        assert si.band_for(platform, role, "standard") == band


def test_b8a_is_a_separate_configuration_of_sentinel2_only():
    assert si.band_for("sentinel-2a", "nir", "sentinel2_narrow_nir_b8a") == ("B8A", 8)
    assert si.band_for("sentinel-2a", "red", "sentinel2_narrow_nir_b8a") == ("B4", 3)
    with pytest.raises(si.IndexSpecError):
        si.band_for("landsat-9", "nir", "sentinel2_narrow_nir_b8a")


def test_the_normalized_difference_and_the_denominator_rule():
    a = np.array([0.6, 0.25, 0.25, 0.0, 0.1, -0.02, np.nan])
    b = np.array([0.2, 0.25, 0.25, 0.0, -0.1, 0.1, 0.2])
    tol = np.array([0.001, 0.5, 0.4999, 0.001, 0.001, 0.001, 0.001])
    out = [si.normalized_difference(a[i:i + 1], b[i:i + 1], tol[i]) for i in range(len(a))]
    idx = [o[0][0] for o in out]
    assert idx[0] == pytest.approx(0.5, abs=1e-15)
    assert np.isnan(idx[1]) and out[1][2][0]                  # |A + B| == tolerance: invalid (<=)
    assert idx[2] == 0.0                                      # just above the tolerance: valid
    assert np.isnan(idx[3]) and out[3][1][0]                  # 0 / 0: the zero denominator, flagged apart
    assert np.isnan(idx[4]) and out[4][1][0]                  # a + b == 0 with values that are not 0
    assert idx[5] == pytest.approx(-0.12 / 0.08)              # outside [-1, 1]: kept, not clipped
    assert np.isnan(idx[6]) and not out[6][1][0] and not out[6][2][0]   # an invalid input is not a denominator case
    assert si.normalized_difference(np.array([0.3]), np.array([0.2]), 0.01)[0].dtype == np.float64



@pytest.mark.parametrize("d", [0.01, 0.1, 1.0])
def test_the_index_noise_grows_as_the_denominator_shrinks(d):
    # independent reflectance errors sigma in A and B move the index by about 2 sigma sqrt(A^2 + B^2) / (A + B)^2,
    # sqrt(2) sigma / d where A = B = d / 2: the reason a tolerance is needed beyond the guard against 0
    rng = np.random.default_rng(1)
    sigma = 0.0005
    a = d / 2 + rng.normal(0, sigma, 200000)
    b = d / 2 + rng.normal(0, sigma, 200000)
    idx = si.normalized_difference(a, b, 1e-12)[0]
    q75, q25 = np.nanpercentile(idx, [75, 25])
    assert (q75 - q25) / 1.349 == pytest.approx(np.sqrt(2) * sigma / d, rel=0.05)

@pytest.mark.parametrize("tol", [0, -0.01, float("inf"), float("nan"), "0.01", None])
def test_the_tolerance_must_be_finite_and_positive(tmp_path, tol):
    s = known_scene(tmp_path)
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", tol=tol))
    assert code == 1 and idx is None and "denominator_tolerance" in errors(p)


def test_the_tolerance_needs_a_rationale_and_has_no_default(tmp_path):
    s = known_scene(tmp_path)
    sp = ispec(s, "NDVI")
    sp["denominator_tolerance"]["rationale"] = ""
    code, p, _, _ = run(tmp_path, sp)
    assert code == 1 and "rationale" in errors(p)
    del sp["denominator_tolerance"]
    code, p, _, _ = run(tmp_path, sp, out="o2")
    assert code == 1 and "denominator_tolerance" in errors(p)


# Known answers

@pytest.mark.parametrize("index", sorted(EXPECTED))
def test_known_answers_of_the_six_indices(tmp_path, index):
    s = known_scene(tmp_path)
    code, p, idx, mask = run(tmp_path, ispec(s, index))
    assert code == 0, errors(p)
    coarse = any(r in ("swir1", "swir2") for r in NEED[index])
    assert idx.shape == ((2, 2) if coarse else (4, 4))
    assert np.allclose(idx, EXPECTED[index], atol=1e-6) and mask.all()
    assert p["output_grid"]["resolution_m"] == (20.0 if coarse else 10.0)
    assert p["aggregation"]["applied"] is coarse
    assert p["index"]["name"] == index and p["index"]["formula"].startswith("(")
    assert p["pixels"]["valid"] == idx.size and p["analysable"] is True


def test_ndwi_is_the_mcfeeters_green_and_nir_index(tmp_path):
    s = known_scene(tmp_path)
    code, p, idx, _ = run(tmp_path, ispec(s, "NDWI"))
    assert code == 0 and "McFeeters" in p["index"]["definition"]
    assert {r: b["band_name"] for r, b in p["bands"].items()} == {"green": "B03", "nir": "B08"}


def test_ndmi_and_ndbi_are_opposite_with_the_same_bands_and_valid_pixels(tmp_path):
    rng = np.random.default_rng(7)
    nir = rng.uniform(-0.02, 0.6, (8, 8))
    nir[0, 0] = np.nan
    swir = rng.uniform(-0.02, 0.5, (4, 4))
    nir[2:4, 2:4] = 0.0003
    swir[1, 1] = -0.0002                               # a denominator within the tolerance (0.0001)
    s = s2_scene(tmp_path, "s", {"B08": nir, "B11": swir})
    c1, p1, ndmi, m1 = run(tmp_path, ispec(s, "NDMI"), out="ndmi")
    c2, p2, ndbi, m2 = run(tmp_path, ispec(s, "NDBI"), out="ndbi")
    assert c1 == c2 == 0
    assert np.array_equal(m1, m2) and np.array_equal(np.isnan(ndmi), np.isnan(ndbi))
    assert np.array_equal(ndmi[m1 == 1], -ndbi[m2 == 1])
    assert p1["pixels"] == p2["pixels"]
    assert p1["pixels"]["denominator_invalid"] >= 1 and p1["pixels"]["input_invalid"] >= 1


def accounting_scene(tmp_path, name="s"):
    """4 x 4 at 10 m; the SCL (20 m) marks the top-left 20 m pixel as cloud."""
    red = np.full((4, 4), 0.2)
    nir = np.full((4, 4), 0.6)
    red[0, 2] = np.nan                                   # fill in the red band only
    red[0, 3], nir[0, 3] = 0.0, 0.0                      # both 0: the denominator is 0
    red[1, 2], nir[1, 2] = 0.0004, 0.0004                # 0 < A + B <= tolerance
    red[1, 3], nir[1, 3] = -0.0008, -0.0004              # A + B < -tolerance: negative, kept, -1/3
    red[2, 0], nir[2, 0] = -0.02, 0.1                    # NDVI 1.5
    red[2, 1], nir[2, 1] = 0.1, -0.02                    # NDVI -1.5
    return s2_scene(tmp_path, name, {"B04": red, "B08": nir}, scl=[[9, 4], [4, 4]])


def test_pixel_accounting_and_the_denominator_diagnostics(tmp_path):
    s = accounting_scene(tmp_path)
    code, p, idx, mask = run(tmp_path, ispec(s, "NDVI"))
    assert code == 0, errors(p)
    px = p["pixels"]
    assert (px["total"], px["outside_aoi"], px["inside_aoi"]) == (16, 0, 16)
    assert (px["valid"], px["invalid"], px["input_invalid"], px["denominator_invalid"]) == (9, 7, 5, 2)
    assert px["valid"] + px["invalid"] == px["inside_aoi"] and px["input_invalid"] + px["denominator_invalid"] == 7
    assert px["input_invalid_by_role"] == {"nir": 4, "red": 5}
    dg = p["diagnostics"]
    assert dg["input_valid"]["pixels"] == 11
    assert (dg["input_valid"]["denominator_zero"], dg["input_valid"]["denominator_nonzero_within_tolerance"]) == (1, 1)
    assert dg["input_valid"]["denominator_negative"] == 1 and dg["input_valid"]["negative_reflectance"] == 3
    assert dg["input_valid"]["negative_reflectance_by_role"] == {"nir": 2, "red": 2}
    assert (dg["valid"]["index_below_minus_one"], dg["valid"]["index_above_one"]) == (1, 1)
    assert dg["valid"]["denominator_negative"] == 1
    assert idx[2, 0] == pytest.approx(1.5, abs=1e-5) and idx[2, 1] == pytest.approx(-1.5, abs=1e-5)
    assert idx[1, 3] == pytest.approx(-1 / 3, abs=1e-4)
    assert np.isnan(idx[0, 3]) and np.isnan(idx[1, 2]) and np.isnan(idx[0, 2]) and np.isnan(idx[:2, :2]).all()
    assert np.array_equal(mask == 1, np.isfinite(idx)) and int(mask.sum()) == 9
    v = p["values"]
    assert v["min"] == pytest.approx(-1.5, abs=1e-5) and v["max"] == pytest.approx(1.5, abs=1e-5)
    assert v["median"] == pytest.approx(0.5, abs=1e-6) and v["count"] == 9


def test_both_bands_zero_is_a_zero_denominator_not_missing_data(tmp_path):
    s = s2_scene(tmp_path, "s", {"B04": np.zeros((2, 2)), "B08": np.zeros((2, 2))})
    code, p, idx, mask = run(tmp_path, ispec(s, "NDVI"))
    assert code == 3 and p["analysable"] is False and np.isnan(idx).all() and not mask.any()
    assert p["pixels"]["input_invalid"] == 0 and p["pixels"]["denominator_invalid"] == 4
    assert p["diagnostics"]["input_valid"]["denominator_zero"] == 4


@pytest.mark.parametrize("red, nir, valid", [(0.0004, 0.0005, False), (-0.0006, 0.0004, False),
                                             (0.0008, 0.0004, True), (-0.0009, -0.0004, True)])
def test_small_positive_and_negative_denominators(tmp_path, red, nir, valid):
    s = s2_scene(tmp_path, "s", {"B04": np.full((2, 2), red), "B08": np.full((2, 2), nir)})
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI"))
    assert np.isfinite(idx).all() == valid and p["pixels"]["denominator_invalid"] == (0 if valid else 4)
    if valid:
        assert idx[0, 0] == pytest.approx((nir - red) / (nir + red), rel=1e-4)


def test_the_tolerance_changes_only_the_denominator_rule(tmp_path):
    s = accounting_scene(tmp_path)
    _, p1, i1, _ = run(tmp_path, ispec(s, "NDVI", tol=1e-3), out="a")
    _, p2, i2, _ = run(tmp_path, ispec(s, "NDVI", tol=1e-5), out="b")
    assert p1["pixels"]["input_invalid"] == p2["pixels"]["input_invalid"] == 5
    assert (p1["pixels"]["denominator_invalid"], p2["pixels"]["denominator_invalid"]) == (2, 1)
    assert np.isnan(i1[1, 2]) and i2[1, 2] == pytest.approx(0.0, abs=1e-9)
    assert p2["denominator_tolerance"]["value"] == 1e-5


def test_one_band_invalid_and_both_invalid(tmp_path):
    red = np.full((2, 2), 0.2)
    nir = np.full((2, 2), 0.6)
    red[0, 0] = np.nan
    red[1, 1] = nir[1, 1] = np.nan
    s = s2_scene(tmp_path, "s", {"B04": red, "B08": nir})
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI"))
    assert code == 0 and np.isnan(idx[0, 0]) and np.isnan(idx[1, 1]) and np.isfinite(idx[0, 1])
    assert p["pixels"]["input_invalid"] == 2 and p["pixels"]["input_invalid_by_role"] == {"nir": 1, "red": 2}
    assert p["pixels"]["denominator_invalid"] == 0


def test_invalid_pixels_are_not_computed_as_zero(tmp_path):
    red = np.full((2, 2), 0.2)
    red[0, 0] = np.nan
    s = s2_scene(tmp_path, "s", {"B04": red, "B08": np.full((2, 2), 0.6)})
    _, p, idx, _ = run(tmp_path, ispec(s, "NDVI"))
    assert np.isnan(idx[0, 0]) and p["values"]["max"] == pytest.approx(0.5, abs=1e-6)


def test_all_pixels_invalid_is_not_analysable(tmp_path):
    s = known_scene(tmp_path, scl=[[9, 9], [8, 3]])
    code, p, idx, mask = run(tmp_path, ispec(s, "NDVI"))
    assert code == 3 and p["analysable"] is False and p["pixels"]["valid"] == 0 and not mask.any()
    assert p["values"]["count"] == 0 and p["values"]["median"] is None


def test_the_aoi_is_counted_apart(tmp_path):
    s = accounting_scene(tmp_path)
    aoi = tmp_path / "aoi.geojson"
    x1 = X0 + 20.0
    aoi.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
                   "geometry": {"type": "Polygon", "coordinates": [[[X0, Y0], [x1, Y0], [x1, Y0 - 40],
                                                                    [X0, Y0 - 40], [X0, Y0]]]}}]}), encoding="utf-8")
    code, p, idx, mask = run(tmp_path, ispec(s, "NDVI", aoi={"path": str(aoi), "crs": tq.CRS, "rationale": "test"}))
    px = p["pixels"]
    assert (px["total"], px["outside_aoi"], px["inside_aoi"], px["valid"], px["input_invalid"]) == (16, 8, 8, 4, 4)
    assert np.isnan(idx[:, 2:]).all() and not mask[:, 2:].any() and int(mask.sum()) == 4
    assert p["aoi"]["sha256"] == sha(aoi)


# Aggregation from 10 m to 20 m

def test_10_m_is_averaged_to_20_m_before_the_index(tmp_path):
    nir = np.array([[0.2, 0.4], [0.6, 0.8]])                # mean 0.5
    s = s2_scene(tmp_path, "s", {"B08": nir, "B11": [[0.3]]})
    code, p, idx, _ = run(tmp_path, ispec(s, "NDMI"))
    assert code == 0 and idx.shape == (1, 1)
    assert idx[0, 0] == pytest.approx((0.5 - 0.3) / (0.5 + 0.3), abs=1e-6)
    ag = p["aggregation"]
    assert ag["applied"] and ag["method"] == "area_mean" and ag["factor"] == 2
    assert ag["roles"]["nir"]["native_resolution_m"] == 10.0 and ag["roles"]["nir"]["blocks"]["complete"] == 1
    assert ag["roles"]["swir1"]["native_resolution_m"] == 20.0 and ag["roles"]["swir1"]["aggregated"] is False
    assert p["output_grid"]["resolution_m"] == 20.0


def test_the_order_of_aggregation_and_index_matters(tmp_path):
    green = np.array([[0.05, 0.05], [0.05, 0.45]])
    s = s2_scene(tmp_path, "s", {"B03": green, "B11": [[0.1]]})
    code, p, idx, _ = run(tmp_path, ispec(s, "MNDWI"))
    first_mean = (green.mean() - 0.1) / (green.mean() + 0.1)
    index_then_mean = np.mean((green - 0.1) / (green + 0.1))
    assert idx[0, 0] == pytest.approx(first_mean, abs=1e-6)
    assert abs(first_mean - index_then_mean) > 0.05


def test_a_block_with_an_invalid_fine_pixel_is_invalid(tmp_path):
    nir = np.full((4, 4), 0.6)
    nir[0, 0] = np.nan
    s = s2_scene(tmp_path, "s", {"B08": nir, "B11": np.full((2, 2), 0.4)})
    code, p, idx, _ = run(tmp_path, ispec(s, "NDMI"))
    assert np.isnan(idx[0, 0]) and np.isfinite(idx[1:, :]).all() and np.isfinite(idx[0, 1])
    ag = p["aggregation"]["roles"]["nir"]["blocks"]
    assert (ag["complete"], ag["partial"], ag["empty"]) == (3, 1, 0)
    assert p["pixels"]["input_invalid"] == 1 and p["pixels"]["input_invalid_by_role"]["nir"] == 1


def test_mixed_resolutions_need_the_aggregation_rule(tmp_path):
    s = known_scene(tmp_path)
    code, p, _, _ = run(tmp_path, ispec(s, "NDMI", aggregation=None))
    assert code == 1 and "aggregation" in errors(p)
    code, p, _, _ = run(tmp_path, ispec(s, "NDMI", aggregation={**AGG, "rule": "ignore_missing"}), out="o2")
    assert code == 1 and "aggregation" in errors(p)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI", aggregation=None), out="o3")
    assert code == 0 and p["aggregation"]["applied"] is False


def test_a_half_pixel_shift_stops(tmp_path):
    s = s2_scene(tmp_path, "s", {"B08": np.full((4, 4), 0.6), "B11": np.full((2, 2), 0.4)}, shift20=(5.0, 0.0))
    code, p, idx, _ = run(tmp_path, ispec(s, "NDMI"))
    assert code == 1 and idx is None and "grid" in errors(p)


def test_a_20_m_band_on_a_10_m_grid_is_not_10_m_information(tmp_path):
    s = s2_scene(tmp_path, "s", {"B08": np.full((4, 4), 0.6), "B11": np.full((4, 4), 0.4)}, res={"B11": 10.0})
    code, p, idx, _ = run(tmp_path, ispec(s, "NDMI"))
    assert code == 1 and idx is None and "native" in errors(p)


def test_b8a_as_its_own_configuration(tmp_path):
    s = known_scene(tmp_path)
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", configuration="sentinel2_narrow_nir_b8a"))
    assert code == 0 and idx.shape == (2, 2) and np.allclose(idx, 0.5, atol=1e-6)
    assert p["index"]["configuration"] == "sentinel2_narrow_nir_b8a"
    assert p["bands"]["nir"]["band_name"] == "B8A" and p["aggregation"]["roles"]["red"]["aggregated"] is True
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI", roles={"nir": "B8A"}), out="o2")
    assert code == 1 and "B8A" in errors(p)



def _unknown_unit_crs():
    from rasterio.crs import CRS
    return CRS.from_wkt(CRS.from_epsg(32654).to_wkt().replace('UNIT["metre",1', 'UNIT["unknown",1'))


@pytest.mark.parametrize("crs, word", [("EPSG:4326", "geographic"), ("EPSG:2229", "foot"), (None, "no CRS"),
                                       ("unknown_unit", "unknown"), ("EPSG:32654", None), ("EPSG:2193", None)])
def test_only_projected_crs_in_metres_carry_native_resolutions(crs, word):
    crs = _unknown_unit_crs() if crs == "unknown_unit" else crs
    errs = si.metre_crs_errors(crs)
    assert (errs == []) if word is None else (len(errs) == 1 and word in errs[0])


@pytest.mark.parametrize("crs, x0, y0, word", [("EPSG:4326", 100.0, 40.0, "geographic"),
                                               ("EPSG:2229", X0, Y0, "foot")])
def test_a_grid_in_degrees_or_feet_stops_before_the_native_resolution(tmp_path, crs, x0, y0, word):
    # the pixel size is 10 (and 20) in the file's unit: equal to the native resolution in number, not in metres
    s = s2_scene(tmp_path, "s", {"B04": np.full((4, 4), 0.2), "B08": np.full((4, 4), 0.6)}, x0=x0, y0=y0, crs=crs)
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI"))
    assert code == 1 and idx is None and word in errors(p) and "native resolution of" not in errors(p)

# Refusals: provenance, bands, products, masks

def test_a_band_of_another_acquisition_stops(tmp_path):
    a = known_scene(tmp_path, "a")
    b = known_scene(tmp_path, "b", pid=OTHER_PID, item=OTHER_ITEM)
    sp = ispec(a, "NDVI")
    sp["bands"]["red"] = dict(b["B04"])
    code, p, idx, _ = run(tmp_path, sp)
    assert code == 1 and idx is None and "product" in errors(p)


def test_a_band_in_the_wrong_role_stops(tmp_path):
    s = known_scene(tmp_path)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI", roles={"nir": "B04", "red": "B08"}))
    assert code == 1 and "role" in errors(p)
    code, p, _, _ = run(tmp_path, ispec(s, "NBR", roles={"swir2": "B11"}), out="o2")
    assert code == 1 and "swir2" in errors(p)


def test_a_reflectance_file_changed_after_its_provenance_stops(tmp_path):
    s = known_scene(tmp_path)
    with rasterio.open(s["B04"]["reflectance"], "r+") as d:
        a = d.read(1)
        a[0, 0] = 0.25
        d.write(a, 1)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI"))
    assert code == 1 and "SHA-256" in errors(p)


def test_a_quality_mask_provenance_that_is_not_the_applied_one_stops(tmp_path):
    s = known_scene(tmp_path)
    sp = ispec(s, "NDVI")
    sp["bands"]["red"]["quality_mask_provenance"] = s["B11"]["quality_mask_provenance"]     # the 20 m mask
    code, p, _, _ = run(tmp_path, sp)
    assert code == 1 and "not the one applied in the conversion" in errors(p)


def test_a_conversion_without_a_quality_mask_stops(tmp_path):
    s = s2_scene(tmp_path, "s", {"B04": np.full((2, 2), 0.2), "B08": np.full((2, 2), 0.6)}, with_mask=False)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI"))
    assert code == 1 and "quality_mask_applied" in errors(p) and "not given" in errors(p)


def test_bands_with_different_mask_policies_stop(tmp_path):
    rules = (["cloud_shadow", "cloud_medium_probability", "cloud_high_probability", "thin_cirrus"],
             ["dark_or_cast_shadow", "water", "unclassified", "snow_or_ice"])
    other = (rules[0] + ["water"], ["dark_or_cast_shadow", "unclassified", "snow_or_ice"])
    s = known_scene(tmp_path, exclude=rules[0], keep=rules[1], exclude20=other[0], keep20=other[1])
    code, p, _, _ = run(tmp_path, ispec(s, "NDMI"))
    assert code == 1 and "polic" in errors(p)


def edit_provenance(path, **changes):
    p = json.loads(Path(path).read_text(encoding="utf-8"))
    for k, v in changes.items():
        p[k] = v
    Path(path).write_text(json.dumps(p), encoding="utf-8")


@pytest.mark.parametrize("changes, word", [
    ({"radiometric_state": "unknown"}, "radiometric"),
    ({"preservation_state": "clipped"}, "lossless"),
    ({"status": "failed"}, "status"),
    ({"product_level": "L1C"}, "surface reflectance"),
    ({"band_name": "lwir11", "product_level": "L2SP", "platform": "landsat-9"}, "temperature"),
    ({"band_name": "B05", "band_number": 4}, "B05"),
    ({"formula": None}, "formula"),
])
def test_inputs_that_are_not_converted_surface_reflectance_stop(tmp_path, changes, word):
    s = known_scene(tmp_path)
    edit_provenance(s["B04"]["provenance"], **changes)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI"))
    assert code == 1 and word in errors(p), errors(p)


def test_dn_files_stop_and_reflectance_is_not_scaled_again(tmp_path):
    s = known_scene(tmp_path)
    sp = ispec(s, "NDVI")
    sp["bands"]["red"]["reflectance"] = str(tmp_path / "s" / "B04_dn.tif")
    code, p, _, _ = run(tmp_path, sp)
    assert code == 1 and "float32" in errors(p)
    with rasterio.open(s["B08"]["reflectance"], "r+") as d:
        d.scales, d.offsets = (0.0001,), (-0.1,)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI"), out="o2")
    assert code == 1 and "scale" in errors(p)


def test_an_unknown_index_or_configuration_stops(tmp_path):
    s = known_scene(tmp_path)
    code, p, _, _ = run(tmp_path, ispec(s, "EVI"))
    assert code == 1 and "EVI" in errors(p)
    code, p, _, _ = run(tmp_path, ispec(s, "NDVI", configuration="wide_nir"), out="o2")
    assert code == 1 and "configuration" in errors(p)


def test_missing_or_extra_roles_stop(tmp_path):
    s = known_scene(tmp_path)
    sp = ispec(s, "NDVI")
    del sp["bands"]["red"]
    code, p, _, _ = run(tmp_path, sp)
    assert code == 1 and "red" in errors(p)
    sp = ispec(s, "NDVI")
    sp["bands"]["swir1"] = dict(s["B11"])
    code, p, _, _ = run(tmp_path, sp, out="o2")
    assert code == 1 and "swir1" in errors(p)


# Outputs and their provenance

def test_the_provenance_records_inputs_outputs_and_rules(tmp_path):
    s = known_scene(tmp_path)
    code, p, idx, mask = run(tmp_path, ispec(s, "NBR"))
    assert code == 0 and p["kind"] == "spectral_index" and p["status"] == "ok"
    out = tmp_path / "out"
    assert p["outputs"]["index"]["sha256"] == sha(out / "spectral_index.tif")
    assert p["outputs"]["valid_mask"]["sha256"] == sha(out / "spectral_index_valid_mask.tif")
    roles = {x["role"]: x["sha256"] for x in p["inputs"]}
    for role, band in (("nir", "B08"), ("swir2", "B12")):
        assert roles[f"{role}/reflectance"] == sha(s[band]["reflectance"])
        assert roles[f"{role}/provenance"] == sha(s[band]["provenance"])
        assert roles[f"{role}/quality_mask_provenance"] == sha(s[band]["quality_mask_provenance"])
        b = p["bands"][role]
        assert b["product_id"] == S2_PID and b["platform"] == "sentinel-2b" and b["native_resolution_m"] in (10, 20)
    assert p["product_id"] == S2_PID and p["index"]["definition_version"]
    assert p["quality_mask"]["policy"]["excluded"]
    assert p["denominator_tolerance"]["rationale"] and p["versions"]["numpy"] == np.__version__
    assert p["output_grid"]["crs"] == tq.CRS and p["output_grid"]["width"] == 2
    assert p["interpretation"]["measures"] and p["interpretation"]["limits"]
    assert "comparison" in p["single_acquisition"]["note"]
    with rasterio.open(out / "spectral_index.tif") as d:
        assert d.tags()["SPECTRAL_INDEX"] == "NBR"


def test_an_existing_output_is_not_overwritten(tmp_path):
    s = known_scene(tmp_path)
    od = tmp_path / "out"
    od.mkdir()
    (od / "spectral_index.tif").write_bytes(b"earlier")
    sp = tmp_path / "x.json"
    sp.write_text(json.dumps(ispec(s, "NDVI")), encoding="utf-8")
    code = si.main(["--spec", str(sp), "--out-dir", str(od)])
    assert code == 1 and (od / "spectral_index.tif").read_bytes() == b"earlier"
    assert not (od / "spectral_index.json").exists()


def test_a_refusal_leaves_the_inputs_and_no_index(tmp_path):
    s = known_scene(tmp_path)
    before = {k: sha(v) for b in s.values() for k, v in b.items()}
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", tol=0))
    assert code == 1 and p["status"] == "failed" and idx is None
    assert not (tmp_path / "out" / "spectral_index_valid_mask.tif").exists()
    assert {k: sha(v) for b in s.values() for k, v in b.items()} == before


def test_the_example_spec_is_complete():
    spec = json.loads((Path(__file__).parent.parent / "assets" / "index-spec-example.json").read_text(encoding="utf-8"))
    assert si.check_spec(spec) == ("NDMI", "standard")
    assert set(spec["bands"]) == {si.INDICES["NDMI"]["a"], si.INDICES["NDMI"]["b"]}
    assert spec["denominator_tolerance"]["rationale"] and spec["aggregation"]["rationale"]


# Landsat

def landsat_scene(tmp_path, name, platform="landsat-9", pid=tq.L9_PID, values=None, qa=None):
    d = tmp_path / name
    d.mkdir()
    values = values or {"green": 10000, "red": 9000, "nir08": 20000, "swir16": 15000, "swir22": 11000}
    names = list(values)
    qa = np.full((2, 2), tq.CLEAR if platform in ("landsat-8", "landsat-9") else (1 << 6) | (1 << 8) | (1 << 10)
                 | (1 << 12)) if qa is None else np.asarray(qa)
    dns = {b: tq.tif(d / f"{b}_dn.tif", np.broadcast_to(np.asarray(v), qa.shape), dtype="uint16", res=30.0)
           for b, v in values.items()}
    files = tq.l_files(d, qa)
    g = tq.grid(qa.shape[1], qa.shape[0], 30.0)
    code, _, p = tq.make(d, tq.landsat_spec(g, platform=platform, pid=pid, bands=tuple(names)), files,
                         target=dns[names[0]])
    assert code == 0, p["errors"]
    out = {}
    for b in names:
        rs = tt.landsat_spec(item_id=p["item_id"], product_id=pid, platform=platform, band_name=b, asset_id=b,
                             band_number=t.landsat_band_number(platform, b))
        sp = d / f"{b}.spec.json"
        sp.write_text(json.dumps(rs), encoding="utf-8")
        code = t.main([str(dns[b]), "--spec", str(sp), "--out", str(d / f"{b}_refl.tif"), "--provenance",
                       str(d / f"{b}_refl.json"), "--mask", str(d / "m.tif"), "--mask-provenance", str(d / "m.json")])
        assert code == 0
        out[b] = {"reflectance": str(d / f"{b}_refl.tif"), "provenance": str(d / f"{b}_refl.json"),
                  "quality_mask_provenance": str(d / "m.json")}
    return out


ROLE_L = {"green": "green", "red": "red", "nir": "nir08", "swir1": "swir16", "swir2": "swir22"}


def _refl(path):
    with rasterio.open(path) as d:
        return d.read(1).astype(np.float64)


@pytest.mark.parametrize("platform, pid", [("landsat-9", tq.L9_PID), ("landsat-7", tq.L7_PID)])
def test_landsat_six_indices_with_the_sensor_s_band_numbers(tmp_path, platform, pid):
    s = landsat_scene(tmp_path, "l", platform=platform, pid=pid)
    numbers = {"landsat-9": {"green": 3, "red": 4, "nir": 5, "swir1": 6, "swir2": 7},
               "landsat-7": {"green": 2, "red": 3, "nir": 4, "swir1": 5, "swir2": 7}}[platform]
    for index, (ra, rb) in NEED.items():
        sp = ispec(s, index, roles=ROLE_L, aggregation=None)
        code, p, idx, _ = run(tmp_path, sp, out=index)
        assert code == 0, errors(p)
        a, b = _refl(s[ROLE_L[ra]]["reflectance"]), _refl(s[ROLE_L[rb]]["reflectance"])
        assert np.allclose(idx, ((a - b) / (a + b)).astype(np.float32), atol=1e-7)
        assert p["bands"][ra]["band_number"] == numbers[ra] and p["bands"][rb]["band_number"] == numbers[rb]
        assert p["output_grid"]["resolution_m"] == 30.0 and p["aggregation"]["applied"] is False


def test_landsat_fill_and_cloud_shadow_are_input_invalid(tmp_path):
    qa = np.full((2, 2), tq.CLEAR)
    qa[0, 0] = 1                                          # fill
    qa[1, 1] = tq.CLEAR | (1 << 4)                        # cloud shadow (the clear bit as well)
    s = landsat_scene(tmp_path, "l", values={"red": [[0, 9000], [9000, 9000]], "nir08": 20000}, qa=qa)
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", roles=ROLE_L, aggregation=None))
    assert code == 0 and p["pixels"]["input_invalid"] == 2 and np.isnan(idx[0, 0]) and np.isnan(idx[1, 1])
    assert p["pixels"]["valid"] == 2


# Real data (GEOAI_REALDATA=1): fixed items of RS-02 to RS-06

REAL = os.environ.get("GEOAI_REALDATA") == "1"
real = pytest.mark.skipif(not REAL, reason="reads Planetary Computer; set GEOAI_REALDATA=1")
S2_BANDS10, S2_BANDS20 = ("B03", "B04", "B08"), ("B8A", "B11", "B12")


def _s2_real(tmp_path, item_id, name, bounds=tq.CITY):
    """The six reflectance bands of a Planetary Computer Sentinel-2 item, two quality masks (10 m and 20 m) from
    the one SCL, and the conversion of each band."""
    coll = "sentinel-2-l2a"
    it = tq._json(f"{tq.PC}/{coll}/items/{item_id}")
    tok = tq._token(coll)
    d = tmp_path / name
    d.mkdir()
    with tq.urllib.request.urlopen(it["assets"]["product-metadata"]["href"] + tok, timeout=60) as r:
        (d / "product.xml").write_bytes(r.read())
    tq._window(it["assets"]["SCL"]["href"] + tok, bounds, d / "scl.tif")
    pid, pb = it["properties"]["s2:product_uri"], it["properties"]["s2:processing_baseline"]
    platform = it["properties"]["platform"].lower()
    meta = t.parse_s2_metadata((d / "product.xml").read_bytes())
    out = {}
    for group, mname in ((S2_BANDS10, "mask10"), (S2_BANDS20, "mask20")):
        grids = {}
        for b in group:
            _, grids[b] = tq._window(it["assets"][b]["href"] + tok, bounds, d / f"{b}_dn.tif")
        g = grids[group[0]]
        mspec = tq.s2_spec(g, provider="planetary-computer", collection=coll, item_id=item_id, product_id=pid,
                           platform=platform, processing_baseline=pb, bands=list(group),
                           qa_assets={"scl": {"asset_id": "SCL", "item_id": item_id, "product_id": pid}},
                           target={"item_id": item_id, "asset_id": group[0], "product_id": pid, "grid": g},
                           same_product_evidence=[f"{list(group)} and SCL are assets of the STAC item {item_id}, "
                                                  f"s2:product_uri {pid}"])
        code, _, p = tq.make(d, mspec, {"scl": d / "scl.tif"}, name=mname, target=d / f"{group[0]}_dn.tif",
                             extra=["--metadata", str(d / "product.xml")])
        assert code == 0, p["errors"]
        for b in group:
            off = meta["band_offsets"].get(t.s2_band(b), 0.0)
            rs = tt.s2_spec(provider="planetary-computer", collection=coll, item_id=item_id, product_id=pid,
                            platform=platform, processing_baseline=pb, band_name=b, band_number=NUMBER[b],
                            asset_id=b, band_offsets={t.s2_band(b): off} if off else {}, offset=off / 10000,
                            quantification_value=meta["quantification_value"])
            sp = d / f"{b}.spec.json"
            sp.write_text(json.dumps(rs), encoding="utf-8")
            code = t.main([str(d / f"{b}_dn.tif"), "--spec", str(sp), "--metadata", str(d / "product.xml"), "--out",
                           str(d / f"{b}_refl.tif"), "--provenance", str(d / f"{b}_refl.json"), "--mask",
                           str(d / f"{mname}.tif"), "--mask-provenance", str(d / f"{mname}.json")])
            assert code == 0, json.loads((d / f"{b}_refl.json").read_text(encoding="utf-8"))["errors"]
            out[b] = {"reflectance": str(d / f"{b}_refl.tif"), "provenance": str(d / f"{b}_refl.json"),
                      "quality_mask_provenance": str(d / f"{mname}.json")}
    return out


def _landsat_real(tmp_path, item, platform, xy, name, keep=("water", "snow"), exclude=None):
    names = ("green", "red", "nir08", "swir16", "swir22")
    code, _, p, pid, mtlp = tq._landsat_real(tmp_path, item, platform, xy, names, name, keep=keep, exclude=exclude)
    assert code == 0, p["errors"]
    it = tq._json(f"{tq.PC}/landsat-c2-l2/items/{item}")
    tok = tq._token("landsat-c2-l2")
    bounds = (xy[0], xy[1], xy[0] + 1200, xy[1] + 1200)
    out = {}
    for b in names:
        dnp = tmp_path / f"{name}_{b}_dn.tif"
        tq._window(it["assets"][b]["href"] + tok, bounds, dnp)
        rs = tt.landsat_spec(item_id=item, product_id=pid, platform=platform, band_name=b, asset_id=b,
                             band_number=t.landsat_band_number(platform, b))
        sp = tmp_path / f"{name}_{b}.spec.json"
        sp.write_text(json.dumps(rs), encoding="utf-8")
        code = t.main([str(dnp), "--spec", str(sp), "--metadata", str(mtlp), "--out",
                       str(tmp_path / f"{name}_{b}_refl.tif"), "--provenance", str(tmp_path / f"{name}_{b}_refl.json"),
                       "--mask", str(tmp_path / f"{name}.tif"), "--mask-provenance", str(tmp_path / f"{name}.json")])
        assert code == 0
        out[b] = {"reflectance": str(tmp_path / f"{name}_{b}_refl.tif"),
                  "provenance": str(tmp_path / f"{name}_{b}_refl.json"),
                  "quality_mask_provenance": str(tmp_path / f"{name}.json")}
    return out, p


def _record(label, p):
    """What the real-data run found, printed for the record (pytest -s)."""
    print(json.dumps({"case": label, "index": p["index"]["name"], "grid_m": p["output_grid"]["resolution_m"],
                      "pixels": {k: p["pixels"][k] for k in ("inside_aoi", "valid", "input_invalid",
                                                             "denominator_invalid")},
                      "diagnostics": p["diagnostics"], "values": p["values"],
                      "aggregation": p["aggregation"].get("roles")}, indent=1))


@real
def test_real_sentinel2_ndvi_and_ndwi_at_10_m(tmp_path):
    s = _s2_real(tmp_path, tq.S2_ITEM, "jan31")
    res = {}
    for index in ("NDVI", "NDWI"):
        code, p, idx, _ = run(tmp_path, ispec(s, index, tol=1e-3), out=index)
        _record(f"S2 2025-01-31 Tokyo {index}", p)
        assert code == 0 and p["output_grid"]["resolution_m"] == 10.0 and idx.shape == (200, 200)
        res[index] = p
    # the SCL (RS-05): 8 pixels of class 8 (cloud medium) and 376 of class 10 (thin cirrus) at 10 m are excluded
    assert res["NDVI"]["pixels"]["input_invalid"] == 384 == res["NDWI"]["pixels"]["input_invalid"]
    assert res["NDVI"]["pixels"]["valid"] + res["NDVI"]["pixels"]["denominator_invalid"] == 40000 - 384
    # 41 pixels with a negative NIR reflectance give NDVI below -1 and NDWI above 1 (kept, not clipped)
    assert res["NDVI"]["diagnostics"]["valid"]["index_below_minus_one"] == 41
    assert res["NDWI"]["diagnostics"]["valid"]["index_above_one"] == 41


@real
def test_real_sentinel2_swir_indices_on_the_20_m_grid(tmp_path):
    s = _s2_real(tmp_path, tq.S2_ITEM, "jan31")
    out = {}
    for index in ("MNDWI", "NDBI", "NDMI", "NBR"):
        code, p, idx, m = run(tmp_path, ispec(s, index, tol=1e-3), out=index)
        _record(f"S2 2025-01-31 Tokyo {index}", p)
        assert code == 0 and p["output_grid"]["resolution_m"] == 20.0 and idx.shape == (100, 100)
        assert p["aggregation"]["applied"] is True
        out[index] = (p, idx, m)
    # NDMI and NDBI: the same bands and the same valid pixels give opposite values
    (pm, im, mm), (pb, ib, mb) = out["NDMI"], out["NDBI"]
    assert np.array_equal(mm, mb) and np.array_equal(im[mm == 1], -ib[mb == 1]) and pm["pixels"] == pb["pixels"]
    # the 10 m mask comes from the same 20 m SCL, so every 10 m block of a valid 20 m pixel is complete
    nir = pm["aggregation"]["roles"]["nir"]["blocks"]
    assert nir["partial"] == 0 and nir["complete"] + nir["empty"] == 10000
    assert (pm["pixels"]["valid"], pm["pixels"]["input_invalid"], nir["empty"]) == (9904, 96, 96)


@real
def test_real_landsat9_six_indices_in_kyoto_with_cloud_shadow(tmp_path):
    s, mp = _landsat_real(tmp_path, "LC09_L2SP_110036_20240912_02_T1", "landsat-9", (569775, 3873855), "kyoto")
    assert mp["pixels"]["valid"] == 1130
    for index in NEED:
        code, p, idx, _ = run(tmp_path, ispec(s, index, roles=ROLE_L, tol=1e-3, aggregation=None), out=index)
        _record(f"L9 2024-09-12 Kyoto {index}", p)
        assert code == 0 and p["pixels"]["input_invalid"] == 1600 - 1130
        assert p["bands"]["nir"]["band_number"] == 5 if "nir" in NEED[index] else True


@real
def test_real_landsat7_fill_window(tmp_path):
    s, mp = _landsat_real(tmp_path, "LE07_L2SP_110036_20080527_02_T1", "landsat-7", (569775, 3873855), "kyoto7")
    code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", roles=ROLE_L, tol=1e-3, aggregation=None))
    _record("L7 2008-05-27 Kyoto NDVI", p)
    assert code == 0 and p["pixels"]["input_invalid"] == 1600 - mp["pixels"]["valid"] == 363
    assert p["bands"]["nir"]["band_number"] == 4 and p["bands"]["red"]["band_number"] == 3


@real
@pytest.mark.parametrize("item, platform", [("LC09_L2SP_110036_20240912_02_T1", "landsat-9"),
                                            ("LC08_L2SP_110036_20240904_02_T1", "landsat-8")])
def test_real_landsat_water_denominator_sensitivity(tmp_path, item, platform):
    """Lake Biwa (RS-03: the NDVI with the offset scattered over -99 to 108). The same pixels, several
    tolerances: what each excludes, and the range and median of what is left. No tolerance is chosen here."""
    s, mp = _landsat_real(tmp_path, item, platform, (597255, 3906825), "biwa")
    assert mp["pixels"]["valid"] == 1600
    rows = []
    for tol in (1e-9, 1e-4, 5e-4, 1e-3, 2e-3, 5e-3, 1e-2, 5e-2):
        code, p, idx, _ = run(tmp_path, ispec(s, "NDVI", roles=ROLE_L, tol=tol, aggregation=None), out=f"t{tol}")
        assert p["pixels"]["input_invalid"] == 0
        rows.append({"tolerance": tol, "excluded": p["pixels"]["denominator_invalid"],
                     "valid": p["pixels"]["valid"], "min": p["values"]["min"], "max": p["values"]["max"],
                     "median": p["values"]["median"], "p05": p["values"]["p05"], "p95": p["values"]["p95"],
                     "outside_minus_one_one": p["diagnostics"]["valid"]["index_below_minus_one"]
                     + p["diagnostics"]["valid"]["index_above_one"],
                     "negative_denominator": p["diagnostics"]["input_valid"]["denominator_negative"],
                     "negative_reflectance": p["diagnostics"]["input_valid"]["negative_reflectance"]})
    print(json.dumps({"case": f"{item} Lake Biwa NDVI tolerance sensitivity", "rows": rows}, indent=1))
    excluded = [r["excluded"] for r in rows]
    assert excluded == sorted(excluded) and excluded[-1] > excluded[0]
    # 2026-12-03: RS-03's -99 is Landsat 8's minimum and its 108 Landsat 9's maximum
    assert excluded == {"landsat-9": [0, 34, 148, 471, 1518, 1600, 1600, 1600],
                        "landsat-8": [0, 23, 104, 230, 503, 950, 1304, 1600]}[platform]
    assert (round(rows[0]["min"], 2), round(rows[0]["max"], 2)) == {"landsat-9": (-84.33, 107.8),
                                                                    "landsat-8": (-99.0, 53.62)}[platform]
    spread = [r["max"] - r["min"] for r in rows if r["valid"]]
    assert spread == sorted(spread, reverse=True)
