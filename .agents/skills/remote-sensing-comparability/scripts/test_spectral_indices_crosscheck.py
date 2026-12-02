"""uvx --with numpy --with rasterio --with xarray --with dea-tools --with pytest pytest -q test_spectral_indices_crosscheck.py"""

# Cross-checks of spectral_indices.py against independent implementations: the index recipes of Geoscience
# Australia's DEA Tools (dea_tools.bandindices.calculate_indices) and GDAL's average resampling (rasterio.warp). The
# formulas must agree; the invalidation policies differ and the tests record how.

import sys
import warnings
from pathlib import Path

import numpy as np
import pytest
import rasterio
import xarray as xr
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject

sys.path.insert(0, str(Path(__file__).parent))
import spectral_indices as si  # noqa: E402
import test_spectral_indices as ts  # noqa: E402

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from dea_tools.bandindices import calculate_indices  # noqa: E402

# DEA Tools' aliases for its Sentinel-2 collection (ga_s2_3): nbart_nir_1 is B8, nbart_swir_2 is B11 (its swir1),
# nbart_swir_3 is B12 (its swir2)
DEA_S2 = {"green": "nbart_green", "red": "nbart_red", "nir": "nbart_nir_1", "swir1": "nbart_swir_2",
          "swir2": "nbart_swir_3"}


def dea(values, index, normalise=False):
    ds = xr.Dataset({DEA_S2[r]: (("y", "x"), np.asarray(v, dtype=np.float64)) for r, v in values.items()})
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        out = calculate_indices(ds, index=index, collection="ga_s2_3", normalise=normalise, verbose=False)
    return out[index].values


def bands(n=400, seed=3):
    rng = np.random.default_rng(seed)
    return {r: rng.uniform(0.01, 0.7, (1, n)) for r in si.ROLES}


@pytest.mark.parametrize("index", sorted(si.INDICES))
def test_the_formulas_agree_with_dea_tools(index):
    v = bands()
    a, b = si.INDICES[index]["a"], si.INDICES[index]["b"]
    ours, _, _ = si.normalized_difference(v[a], v[b], 1e-12)
    theirs = dea(v, index)
    assert np.allclose(ours, theirs, rtol=0, atol=1e-14)


def test_ndwi_of_dea_tools_is_mcfeeters_too():
    v = bands()
    green_minus_nir = si.normalized_difference(v["green"], v["nir"], 1e-12)[0]
    nir_minus_swir = si.normalized_difference(v["nir"], v["swir1"], 1e-12)[0]
    assert np.allclose(dea(v, "NDWI"), green_minus_nir, atol=1e-14)
    # the NIR and SWIR1 (1.6 um) index is NDMI here; Gao's (1996) NDWI uses 0.86 and 1.24 um and is not the same
    assert not np.allclose(dea(v, "NDWI"), nir_minus_swir, atol=1e-3)


def test_the_invalidation_policies_differ_from_dea_tools():
    # zero denominator (0/0 and x/0), a denominator within the tolerance, a negative reflectance
    v = {"nir": np.array([[0.0, 0.1, 0.0004, 0.1, 0.6]]), "red": np.array([[0.0, -0.1, 0.0004, -0.02, 0.2]])}
    ours, zero, within = si.normalized_difference(v["nir"], v["red"], 1e-3)
    theirs = dea(v, "NDVI")
    assert np.isnan(theirs[0, 0]) and np.isinf(theirs[0, 1])       # DEA Tools: NaN and an infinity
    assert np.isnan(ours[0, :2]).all() and zero[0, :2].all()       # here: invalid, counted as a zero denominator
    assert theirs[0, 2] == 0.0 and np.isnan(ours[0, 2]) and within[0, 2]
    assert ours[0, 3] == pytest.approx(theirs[0, 3]) == pytest.approx(1.5)   # neither clips to [-1, 1]
    assert ours[0, 4] == theirs[0, 4] == pytest.approx(0.5)


def test_dea_tools_normalise_on_offset_dns_is_not_the_reflectance_index():
    # DEA's normalise divides by 10,000 and adds no offset: right for its own collections, wrong for Sentinel-2 DNs
    # of processing baseline 04.00 and later (BOA_ADD_OFFSET -1000), where the offset does not cancel
    refl = {"nir": np.array([[0.30]]), "red": np.array([[0.05]])}
    dns = {k: v * 10000 + 1000 for k, v in refl.items()}
    right = si.normalized_difference(refl["nir"], refl["red"], 1e-6)[0][0, 0]
    assert dea(dns, "NDVI", normalise=True)[0, 0] == pytest.approx((4000 - 1500) / (4000 + 1500))
    assert right == pytest.approx(0.25 / 0.35) and abs(right - dea(dns, "NDVI", normalise=True)[0, 0]) > 0.2


def gdal_average(fine, k, x0=300000.0, y0=4000020.0, res=10.0):
    h, w = fine.shape[0] // k, fine.shape[1] // k
    out = np.full((h, w), np.nan, dtype=np.float64)
    reproject(fine.astype(np.float64), out, src_transform=Affine(res, 0, x0, 0, -res, y0), src_crs="EPSG:32654",
              dst_transform=Affine(res * k, 0, x0, 0, -res * k, y0), dst_crs="EPSG:32654",
              resampling=Resampling.average, src_nodata=np.nan, dst_nodata=np.nan)
    return out


@pytest.mark.parametrize("k", [2, 3, 6])
def test_the_area_mean_agrees_with_gdal_average(k):
    rng = np.random.default_rng(k)
    fine = rng.uniform(-0.05, 0.8, (6 * k, 4 * k))
    ours, n = si.aggregate_mean(fine, k)
    assert (n == k * k).all()
    assert np.allclose(ours, gdal_average(fine, k), rtol=0, atol=1e-12)


def test_gdal_averages_what_is_left_and_this_script_does_not():
    fine = np.full((4, 4), 0.4)
    fine[0, 0] = np.nan
    fine[0, 1] = 0.8
    ours, n = si.aggregate_mean(fine, 2)
    theirs = gdal_average(fine, 2)
    assert n[0, 0] == 3 and np.isnan(ours[0, 0])
    assert theirs[0, 0] == pytest.approx((0.8 + 0.4 + 0.4) / 3)     # GDAL: the mean of the valid fine pixels
    assert np.allclose(ours[1:, :], theirs[1:, :]) and np.allclose(ours[0, 1], theirs[0, 1])


def test_the_script_s_20_m_index_is_dea_on_gdal_averaged_reflectance(tmp_path):
    rng = np.random.default_rng(11)
    green = rng.uniform(0.02, 0.4, (8, 8))
    swir = rng.uniform(0.05, 0.5, (4, 4))
    s = ts.s2_scene(tmp_path, "s", {"B03": green, "B11": swir})
    code, p, idx, _ = ts.run(tmp_path, ts.ispec(s, "MNDWI"))
    assert code == 0
    with rasterio.open(s["B03"]["reflectance"]) as d:
        g10 = d.read(1).astype(np.float64)
    with rasterio.open(s["B11"]["reflectance"]) as d:
        s20 = d.read(1).astype(np.float64)
    expected = dea({"green": gdal_average(g10, 2), "swir1": s20}, "MNDWI")
    assert np.allclose(idx, expected.astype(np.float32), rtol=0, atol=1e-7)
    # the mean of a 10 m index is another quantity
    fine_index = dea({"green": g10, "swir1": np.kron(s20, np.ones((2, 2)))}, "MNDWI")
    assert np.abs(gdal_average(fine_index, 2) - expected).max() > 1e-4
