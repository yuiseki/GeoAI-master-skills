"""uvx --with numpy --with rasterio --with shapely --with pytest pytest -q test_compare_scenes_crosscheck.py"""

# Cross-checks of the spatial steps of compare_scenes.py against implementations it does not share code with: the
# AOI's pixel-centre rule against shapely's point-in-polygon on the pixel centres, the final valid pixels against
# GDAL's mask band of the reflectance files (read_masks, derived from the NaN NoData), the extent against GDAL's
# bounds, and the refusal of a half-pixel shift against GDAL's warper, which resamples it. The verdict rules are
# checked by independent known answers in test_compare_scenes.py, not here.

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject
from shapely.geometry import Point, shape

sys.path.insert(0, str(Path(__file__).parent))
from test_compare_scenes import X0, Y0, cmp_spec, compare, mask_of, s2_scene, tq  # noqa: E402

H, W = 15, 20
POLY = {"type": "Polygon", "coordinates": [[[X0 + 12, Y0 - 3], [X0 + 180, Y0 - 20], [X0 + 95, Y0 - 70],
                                            [X0 + 150, Y0 - 140], [X0 + 30, Y0 - 120], [X0 + 12, Y0 - 3]]]}


def scenes(tmp_path, seed):
    rng = np.random.default_rng(seed)
    out = []
    for name, key in (("a", "jan31"), ("b", "feb10")):
        scl = np.where(rng.random((H, W)) < 0.25, 9, 4)
        nir = np.where(rng.random((H, W)) < 0.05, 0, 3000)                # DN fill in one band only
        out.append(s2_scene(tmp_path, name, scl, nir=nir, key=key))
    return out


def test_the_aoi_pixel_centre_rule_matches_point_in_polygon(tmp_path):
    a, b = scenes(tmp_path, 3)
    aoi = tmp_path / "aoi.geojson"
    aoi.write_text(json.dumps(POLY), encoding="utf-8")
    code, rep, out = compare(tmp_path, cmp_spec(a, b, aoi={"path": str(aoi), "crs": tq.CRS, "rationale": "x"}))
    poly = shape(POLY)
    inside = np.array([[poly.contains(Point(X0 + 10 * (c + 0.5), Y0 - 10 * (r + 0.5))) for c in range(W)]
                       for r in range(H)])
    assert 0 < inside.sum() < inside.size
    assert rep["pixels"]["inside_aoi"] == int(inside.sum()) and rep["pixels"]["outside_aoi"] == int((~inside).sum())
    m, _ = mask_of(out)
    assert not m[~inside].any()


def test_the_final_valid_pixels_match_gdal_mask_bands(tmp_path):
    a, b = scenes(tmp_path, 7)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    ok = {}
    for role, sc in (("before", a), ("after", b)):
        masks = []
        for k in ("red", "nir"):
            with rasterio.open(sc["bands"][k]["reflectance"]) as d:
                masks.append(d.read_masks(1) > 0)                         # GDAL's view of the valid pixels
        ok[role] = np.logical_and.reduce(masks)
    m, _ = mask_of(out)
    assert np.array_equal(m.astype(bool), ok["before"] & ok["after"])
    px = rep["pixels"]
    assert px["before_only"] == int((ok["before"] & ~ok["after"]).sum())
    assert px["after_only"] == int((~ok["before"] & ok["after"]).sum())
    assert px["both_invalid"] == int((~ok["before"] & ~ok["after"]).sum())


def test_the_extent_equals_gdal_bounds(tmp_path):
    a, b = scenes(tmp_path, 1)
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    with rasterio.open(a["bands"]["red"]["reflectance"]) as d:
        assert rep["checks"]["grid"]["values"]["before/red"]["extent"] == list(d.bounds)


@pytest.mark.parametrize("dx", [5.0, 10.0])
def test_gdal_would_resample_a_shifted_grid_that_the_comparison_refuses(tmp_path, dx):
    a = s2_scene(tmp_path, "a", [[4] * 4] * 4)
    b = s2_scene(tmp_path, "b", [[4] * 4] * 4, key="feb10", x0=X0 + dx)
    with rasterio.open(b["bands"]["red"]["reflectance"]) as s:
        out = np.full((4, 4), -9.0, dtype=np.float32)
        reproject(rasterio.band(s, 1), out, dst_transform=from_origin(X0, Y0, 10, 10), dst_crs=tq.CRS,
                  resampling=Resampling.nearest, dst_nodata=-9.0)
    assert (out != -9.0).any()                                           # GDAL gives values on the other grid
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["grid"]["verdict"] == "fail" and rep["pixels"] is None
