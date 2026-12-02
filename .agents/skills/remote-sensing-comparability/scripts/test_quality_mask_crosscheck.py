"""uvx --with numpy --with rasterio --with pytest pytest -q test_quality_mask_crosscheck.py"""

# Cross-checks of quality_mask.py against an implementation it does not share code with: GDAL's warper
# (rasterio.warp.reproject, Resampling.nearest) puts the SCL on the target grid, and the classes it gives are
# compared with the mask and the class counts of quality_mask.py. The bit decoding is checked separately, by an
# independent scalar reading of the tables over all 65,536 values (test_quality_mask.py), not here.

import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject

sys.path.insert(0, str(Path(__file__).parent))
from test_quality_mask import X0, Y0, grid, make, s2_spec, tif  # noqa: E402

KEEP = ("dark_or_cast_shadow", "water", "unclassified", "snow_or_ice")
KEPT_CLASSES = [2, 4, 5, 6, 7, 11]


def gdal_nearest(src_path, target):
    a, _, c, _, e, f = target["transform"]
    out = np.full((target["height"], target["width"]), 255, dtype=np.uint8)
    with rasterio.open(src_path) as s:
        reproject(rasterio.band(s, 1), out, dst_transform=from_origin(c, f, a, -e), dst_crs=target["crs"],
                  resampling=Resampling.nearest)
    return out


@pytest.mark.parametrize("qa_res,res,dx,dy,w,h", [
    (20.0, 10.0, 0, 0, 120, 100),        # 20 m SCL on a 10 m grid, same origin
    (20.0, 10.0, 30, 50, 97, 71),        # starts inside a 20 m pixel, odd size
    (60.0, 20.0, 40, 20, 50, 40),        # 60 m on a 20 m grid
    (20.0, 20.0, 60, 100, 40, 30),       # same resolution: a window
])
def test_nearest_matches_gdal_warp(tmp_path, qa_res, res, dx, dy, w, h):
    rng = np.random.default_rng(11)
    data = rng.integers(0, 12, size=(70, 80)).astype(np.uint8)
    scl = tif(tmp_path / "scl.tif", data, res=qa_res)
    target = grid(w, h, res, x0=X0 + dx, y0=Y0 - dy)
    code, m, p = make(tmp_path, s2_spec(target, keep=KEEP), {"scl": scl})
    assert code == 0
    g = gdal_nearest(scl, target)
    assert (g != 255).all()                                       # GDAL filled every target pixel
    assert np.array_equal(m, np.isin(g, KEPT_CLASSES).astype(np.uint8))
    want = {str(v): int(c) for v, c in zip(*np.unique(g, return_counts=True))}
    assert p["qa_values"]["scl_class_counts"] == want


def test_gdal_would_resample_a_half_pixel_shift_that_quality_mask_refuses(tmp_path):
    # the refusal is a choice, not a limit of the tools: GDAL returns an answer for a grid shifted by 5 m
    data = np.arange(16, dtype=np.uint8).reshape(4, 4) % 12
    scl = tif(tmp_path / "scl.tif", data)
    target = grid(4, 4, 10.0, x0=X0 + 5, y0=Y0 - 5)
    g = gdal_nearest(scl, target)
    assert (g != 255).all()
    code, m, p = make(tmp_path, s2_spec(target, keep=KEEP), {"scl": scl})
    assert code == 1 and m is None


def test_the_class_counts_equal_a_bincount_at_full_resolution(tmp_path):
    rng = np.random.default_rng(5)
    data = rng.integers(0, 12, size=(33, 41)).astype(np.uint8)
    scl = tif(tmp_path / "scl.tif", data)
    code, _, p = make(tmp_path, s2_spec(grid(41, 33, 20.0), keep=KEEP), {"scl": scl})
    assert code == 0
    assert p["qa_values"]["scl_class_counts"] == {str(v): int(c) for v, c in enumerate(np.bincount(data.ravel()))
                                                  if c}
    kept = int(np.isin(data, KEPT_CLASSES).sum())
    assert p["pixels"]["valid"] == kept and p["pixels"]["invalid"] == data.size - kept

