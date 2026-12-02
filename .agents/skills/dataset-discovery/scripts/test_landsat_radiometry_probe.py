"""uvx --with numpy --with rasterio --with pytest pytest -q test_landsat_radiometry_probe.py"""

# Tests for landsat_radiometry_probe.py on small arrays written here (no network). The test that reads the real STAC
# items runs only with GEOAI_REALDATA=1.

import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import landsat_radiometry_probe as p  # noqa: E402


def test_dn_to_reflectance_and_kelvin_by_the_usgs_examples():
    # USGS FAQ: DN 18,639 gives reflectance 0.313; DN 44,947 gives 302.6 K
    assert p.sr_reflectance(np.array([18639]))[0] == pytest.approx(0.3125725)
    assert p.st_kelvin(np.array([44947]))[0] == pytest.approx(302.6, abs=0.05)
    # the guides' "valid range" 7273-43636 is reflectance 0 to 1
    lo, hi = p.sr_reflectance(np.array([7273, 43636]))
    assert lo == pytest.approx(0.0, abs=1e-5) and hi == pytest.approx(1.0, abs=1e-4)


def test_leaving_out_the_scale_or_the_offset_misses_the_value():
    dn = np.array([18639])
    right = p.sr_reflectance(dn)[0]
    assert abs(dn[0] * p.SR_SCALE - right) > 0.19          # scale only: 0.2 too high
    assert abs(dn[0] + p.SR_OFFSET - right) > 1000          # offset only: still DN-sized


def test_fill_is_not_converted():
    r = p.sr_reflectance(np.array([0, 7273]))
    assert np.isnan(r[0]) and not np.isnan(r[1])
    assert np.isnan(p.st_kelvin(np.array([0]))[0])


def test_qa_pixel_bits_differ_between_tm_etm_and_oli():
    qa = np.array([1 << 2])                                  # bit 2 alone
    assert p.decode_qa_pixel(qa, "oli")["cirrus"][0]
    assert "cirrus" not in p.decode_qa_pixel(qa, "tm_etm")    # unused on Landsat 4-7
    both = p.decode_qa_pixel(np.array([0b11 << 14]), "oli")
    assert both["cirrus_confidence"][0] == 3
    assert "cirrus_confidence" not in p.decode_qa_pixel(np.array([0]), "tm_etm")
    clear = p.decode_qa_pixel(np.array([5440]), "tm_etm")      # clear, low confidences (Landsat 4-7 guide)
    assert clear["clear"][0] and not clear["cloud"][0] and clear["cloud_confidence"][0] == 1


def test_qa_radsat_bits_follow_the_sensor():
    assert p.saturated_bands(np.array([1 << 8]), "etm") == {"6H": [True]}
    assert p.saturated_bands(np.array([1 << 8]), "oli") == {"9": [True]}
    assert p.radsat_flags(np.array([1 << 9]), "tm")["dropped_pixel"][0]
    assert "dropped_pixel" not in p.radsat_flags(np.array([0]), "oli")
    assert p.radsat_flags(np.array([1 << 11]), "oli")["terrain_occlusion"][0]
    assert "terrain_occlusion" not in p.radsat_flags(np.array([0]), "tm")


def test_band_numbers_by_asset_name():
    assert p.band_number("landsat-5", "nir08") == 4 and p.band_number("landsat-8", "nir08") == 5
    assert p.band_number("landsat-7", "swir22") == 7 and p.band_number("landsat-9", "swir22") == 7
    assert p.band_number("landsat-9", "coastal") == 1
    with pytest.raises(SystemExit):
        p.band_number("landsat-5", "coastal")                 # TM has no coastal band


def test_reasons_count_every_pixel_and_overlaps():
    # 7 pixels: clear, fill, cloud, cloud+shadow, red saturated, clear water, dilated cloud only (clear bit off)
    qa = np.array([5440, 1, 5440 | 8, 5440 | 8 | 16, 5440, 5440 | 128, (5440 & ~64) | 2])
    rad = np.array([0, 0, 0, 0, 1 << 2, 0, 0])
    red = np.array([9000, 0, 9000, 9000, 9000, 7000, 9000])
    nir = np.array([12000, 0, 12000, 12000, 12000, 6000, 12000])
    r = p.reasons(qa, rad, {"red": red, "nir08": nir}, "landsat-5")
    assert r["pixels"] == 7
    assert r["by_reason"]["qa_fill"] == 1 and r["by_reason"]["dn_fill"] == 1
    assert r["by_reason"]["cloud"] == 3 and r["by_reason"]["cloud_shadow"] == 1     # dilated cloud counts as cloud
    assert r["by_reason"]["saturated_used_band"] == 1
    assert r["invalid"] == 5 and r["valid"] == 2 and r["valid"] + r["invalid"] == r["pixels"]
    assert r["more_than_one_reason"] == 2                     # fill (qa and dn), cloud and shadow
    assert r["water"] == 1
    # the sum over reasons counts overlaps twice; the invalid count does not
    assert sum(r["by_reason"].values()) > r["invalid"]


def test_saturation_of_an_unused_band_is_counted_apart():
    qa = np.array([5440, 5440])
    rad = np.array([1 << 0, 0])                               # band 1 (blue on TM) saturated
    red = np.array([9000, 9000])
    r = p.reasons(qa, rad, {"red": red, "nir08": red}, "landsat-5")
    assert r["by_reason"]["saturated_used_band"] == 0 and r["saturated_unused_band"] == 1 and r["valid"] == 2


def test_ndvi_scale_cancels_but_the_offset_does_not():
    v = p.ndvi_variants(np.array([10000]), np.array([20000]))
    assert v["dn"][0] == pytest.approx(1 / 3)
    assert v["scale_only"][0] == pytest.approx(1 / 3)
    assert v["scale_and_offset"][0] == pytest.approx(11 / 17)


def test_fill_has_a_zero_denominator_only_before_the_offset():
    # DN 0 (fill) in both bands: the DN and scale-only NDVI are 0/0, but with the offset the fill turns into a
    # reflectance of -0.2 in both bands and gives a finite NDVI of 0, so fill must be masked before converting
    v = p.ndvi_variants(np.array([0, 9000]), np.array([0, 12000]))
    s = p.ndvi_summary(v)
    assert s["pixels"] == 2
    assert s["zero_denominator"] == {"dn": 1, "scale_only": 1, "scale_and_offset": 0}
    assert v["scale_and_offset"][0] == pytest.approx(0.0)


@pytest.mark.skipif(os.environ.get("GEOAI_REALDATA") != "1", reason="reads Planetary Computer; set GEOAI_REALDATA=1")
def test_real_landsat9_stores_level2_dns_with_the_usgs_scale():
    it = p.describe("LC09_L2SP_110036_20240912_02_T1", ["red", "qa_pixel"])
    red = it["assets"]["red"]
    assert red["raster_bands"]["scale"] == pytest.approx(2.75e-05) and red["raster_bands"]["offset"] == -0.2
    assert red["geotiff"]["dtype"] == "uint16" and red["geotiff"]["scales"] == [1.0]
