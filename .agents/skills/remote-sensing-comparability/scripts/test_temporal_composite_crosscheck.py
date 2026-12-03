"""uvx --with numpy --with rasterio --with xarray --with pytest pytest -q test_temporal_composite_crosscheck.py"""

# temporal_composite.py against xarray's median and count along time, on the same valid pixels and the same rule for
# an even count (the mean of the two middle values). Also what xarray does with missing values when it is given the
# bands with their own gaps.

import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
import xarray as xr

sys.path.insert(0, str(Path(__file__).parent))
import temporal_composite as tc  # noqa: E402
import test_quality_mask as tq  # noqa: E402
from test_temporal_composite import build_five, read  # noqa: E402


@pytest.fixture(scope="module")
def five(tmp_path_factory):
    return build_five(tmp_path_factory.mktemp("five"))


def _stack(paths):
    """(time, band, y, x) float64 of the reflectance files as written, NaN where missing."""
    return np.stack([np.stack([rasterio.open(p).read(1).astype(np.float64) for p in row]) for row in paths])


def test_the_composite_equals_xarray_on_the_same_valid_observations(five):
    obs = five["obs"]
    order = [o["given_as"] - 1 for o in five["rec"]["observations"]]
    paths = [[obs[i][1]["bands"][b]["reflectance"] for b in ("red", "nir")] for i in order]
    s = _stack(paths)
    valid = np.isfinite(s).all(axis=1)
    inside = np.zeros(s.shape[2:], bool)
    inside[0, :6] = True
    valid &= inside[None]
    s[~np.broadcast_to(valid[:, None], s.shape)] = np.nan       # one valid set for every band
    da = xr.DataArray(s, dims=("time", "band", "y", "x"))
    med = da.median("time", skipna=True).values
    cnt = da.isel(band=0).count("time").values
    count, _ = read(five["out"], "valid_observation_count.tif")
    assert np.array_equal(np.where(inside, cnt, tc.OUTSIDE_AOI), count)
    ok = inside & (cnt >= 3)
    for b, name in enumerate(("red", "nir")):
        ours, _ = read(five["out"], f"composite_{name}.tif")
        want = np.where(ok, med[b], np.nan).astype(np.float32)
        np.testing.assert_array_equal(ours, want)


def test_xarray_given_each_band_with_its_own_gaps_uses_another_set_per_band(five):
    obs = five["obs"]
    order = [o["given_as"] - 1 for o in five["rec"]["observations"]]
    s = _stack([[obs[i][1]["bands"][b]["reflectance"] for b in ("red", "nir")] for i in order])
    per_band = xr.DataArray(s, dims=("time", "band", "y", "x")).median("time", skipna=True).values
    ours, _ = read(five["out"], "composite_red.tif")
    # p5: the NIR of observation 2 is a fill; xarray keeps its red (0.9), the composite drops the observation
    assert per_band[0, 0, 5] == pytest.approx((0.3 + 0.4) / 2, abs=1e-6)
    assert ours[0, 5] == pytest.approx(0.3, abs=1e-6)


def test_xarray_without_skipna_gives_nan_where_any_value_is_missing():
    a = xr.DataArray(np.array([0.1, np.nan, 0.3]), dims="time")
    assert np.isnan(a.median("time", skipna=False)) and float(a.median("time", skipna=True)) == 0.2


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_random_blocks_against_xarray_and_numpy(tmp_path, seed):
    n, nb, h, w = 6, 3, 23, 31                     # even and odd counts, all-invalid pixels
    rng = np.random.default_rng(seed)
    data = rng.normal(0.2, 0.3, (n, nb, h, w)).astype(np.float32)        # negative values and values above 1
    data[rng.random((n, nb, h, w)) < 0.15] = np.nan                       # band gaps
    data[:, :, rng.random((h, w)) < 0.05] = np.nan                       # pixels with no observation
    paths = [[tq.tif(tmp_path / f"o{i}b{b}.tif", data[i, b], dtype="float32", res=10.0, nodata=float("nan"))
              for b in range(nb)] for i in range(n)]
    srcs = [[rasterio.open(p) for p in row] for row in paths]
    try:
        out, _ = tc.process_block(srcs, rasterio.windows.Window(0, 0, w, h), np.ones((h, w), bool),
                                   np.arange(n) * 3.0, 1)
    finally:
        for row in srcs:
            for s in row:
                s.close()
    s = data.astype(np.float64)
    valid = np.isfinite(s).all(axis=1)
    s[~np.broadcast_to(valid[:, None], s.shape)] = np.nan
    med = xr.DataArray(s, dims=("time", "band", "y", "x")).median("time", skipna=True).values
    with np.errstate(all="ignore"), pytest.warns(RuntimeWarning):
        npmed = np.nanmedian(s, axis=0)
    np.testing.assert_array_equal(out["composite"], med.astype(np.float32))
    np.testing.assert_array_equal(med, npmed)
    assert np.array_equal(out["count"], valid.sum(axis=0))
    assert (valid.sum(axis=0) % 2 == 0).any() and (valid.sum(axis=0) == 0).any()
    first = np.where(valid.any(0), valid.argmax(0) + 1, 0)
    assert np.array_equal(out["first"], first)
