"""uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance_crosscheck.py"""

# Cross-checks of to_reflectance.py against an implementation it does not share code with: GDAL's VRT
# ComplexSource, which scales a source band (ScaleRatio, ScaleOffset) and skips its NODATA value. The exact
# rational checks at the end are an independent hand computation, not an external implementation.

import json
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
import to_reflectance as t  # noqa: E402

TRANSFORM = from_origin(399960, 4000020, 10, 10)


def write(path, data, dtype="uint16", scales=None, offsets=None):
    with rasterio.open(path, "w", driver="GTiff", height=data.shape[0], width=data.shape[1], count=1, dtype=dtype,
                       crs="EPSG:32654", transform=TRANSFORM) as d:
        d.write(data.astype(dtype), 1)
        if scales:
            d.scales, d.offsets = scales, offsets
    return path


def gdal_vrt(path, src, scale, offset, fill):
    with rasterio.open(src) as s:
        gt = s.transform.to_gdal()
        w, h, srs = s.width, s.height, s.crs.to_wkt()
    path.write_text(f"""<VRTDataset rasterXSize="{w}" rasterYSize="{h}">
  <SRS>{srs.replace('&', '&amp;').replace('<', '&lt;')}</SRS>
  <GeoTransform>{', '.join(repr(float(x)) for x in gt)}</GeoTransform>
  <VRTRasterBand dataType="Float64" band="1">
    <NoDataValue>nan</NoDataValue>
    <ComplexSource>
      <SourceFilename relativeToVRT="0">{src}</SourceFilename>
      <SourceBand>1</SourceBand>
      <ScaleOffset>{offset!r}</ScaleOffset>
      <ScaleRatio>{scale!r}</ScaleRatio>
      <NODATA>{fill}</NODATA>
    </ComplexSource>
  </VRTRasterBand>
</VRTDataset>""", encoding="utf-8")
    with rasterio.open(path) as v:
        return v.read(1)


def spec_file(tmp_path, **kw):
    from test_to_reflectance import landsat_spec, s2_spec
    spec = (landsat_spec if kw.pop("landsat", False) else s2_spec)(**kw)
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(spec), encoding="utf-8")
    return p, spec


def ours(tmp_path, src, spec_path):
    out = tmp_path / "out.tif"
    assert t.main([str(src), "--spec", str(spec_path), "--out", str(out), "--provenance", str(tmp_path / "p.json")]) == 0
    with rasterio.open(out) as d:
        return d.read(1)


def test_rasterio_does_not_apply_the_scale_tags_by_itself(tmp_path):
    # the comparison is only fair if neither side scales implicitly
    src = write(tmp_path / "c1.tif", np.array([[1500, 0]]), scales=(0.0001,), offsets=(-0.1,))
    with rasterio.open(src) as s:
        assert s.read(1).tolist() == [[1500, 0]] and s.scales == (0.0001,)


@pytest.mark.parametrize("landsat", [False, True])
def test_matches_gdal_vrt_scaling_pixel_by_pixel(tmp_path, landsat):
    rng = np.random.default_rng(7)
    dn = rng.integers(0, 65536, size=(300, 257))
    dn[::17, ::13] = 0                                              # fill
    src = write(tmp_path / "in.tif", dn)
    spec_path, spec = spec_file(tmp_path, landsat=landsat)
    a = ours(tmp_path, src, spec_path)
    g = gdal_vrt(tmp_path / "ref.vrt", src, spec["scale"], spec["offset"], 0)
    assert np.array_equal(np.isnan(a), np.isnan(g)) and np.isnan(a).sum() == (dn == 0).sum()
    ok = ~np.isnan(g)
    assert np.allclose(a[ok], g[ok].astype(np.float32), rtol=0, atol=0)   # same float32 after rounding
    # and in float64, before the output's rounding
    f64 = t.convert_array(dn, spec["scale"], spec["offset"], dn == 0)
    assert np.allclose(f64[ok], g[ok], rtol=1e-15, atol=1e-15)
    assert (g[ok] < 0).any() and (g[ok] > 1).any()                    # both ends kept by both


def test_known_answers_against_exact_fractions():
    # independent hand computation (exact rationals), not an external implementation
    cases = [(500, Fraction(1, 10000), Fraction(-1000, 10000), Fraction(-5, 100)),
             (1500, Fraction(1, 10000), Fraction(0), Fraction(15, 100)),
             (1000, Fraction("0.0000275"), Fraction("-0.2"), Fraction("-0.1725")),
             (50000, Fraction("0.0000275"), Fraction("-0.2"), Fraction("1.175"))]
    for dn, scale, offset, expected in cases:
        assert dn * scale + offset == expected
        got = t.convert_array(np.array([dn]), float(scale), float(offset), np.array([False]))[0]
        assert abs(Fraction(got) - expected) < Fraction(1, 10 ** 15)
