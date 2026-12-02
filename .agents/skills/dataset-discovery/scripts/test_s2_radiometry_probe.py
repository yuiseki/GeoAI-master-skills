"""uvx --with numpy --with rasterio --with pytest pytest -q test_s2_radiometry_probe.py"""

# Tests for s2_radiometry_probe.py on small arrays and XML written here (no network). The test that reads the real
# STAC items runs only with GEOAI_REALDATA=1.

import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import s2_radiometry_probe as p  # noqa: E402


def test_compare_counts_every_pixel_and_finds_a_shift_of_1000():
    # 0 is NoData, 900 is below the offset; 2500 was lost in b for another reason
    raw = np.array([[1000, 1500, 0, 2500], [2000, 900, 3000, 1200]], dtype=np.uint16)
    shifted = np.array([[1, 500, 0, 0], [1000, 0, 2000, 200]], dtype=np.uint16)   # 900 - 1000 < 0 was stored as 0
    r = p.compare_dn(raw, shifted)
    assert r["pixels"] == 8
    assert r["both_valid"] + r["only_a_invalid"] + r["only_b_invalid"] + r["both_invalid"] == 8
    assert r["both_valid"] == 5 and r["only_b_invalid"] == 2 and r["both_invalid"] == 1
    # 1000 - 1 = 999 is not a shift of exactly 1000
    assert r["share_diff_eq_1000"] == pytest.approx(4 / 5)
    # of the two pixels b lost, only the one below 1000 in a can be the shift pushing it under 0
    assert r["only_b_invalid_a_below_1000"] == 1


def test_compare_reflectance_under_stated_offsets():
    a = np.array([[1500, 2500]], dtype=np.uint16)
    b = np.array([[500, 1500]], dtype=np.uint16)
    r = p.compare_dn(a, b, offset_a=-1000, offset_b=0)
    assert r["reflectance_rmse"] == pytest.approx(0.0)
    r = p.compare_dn(a, b, offset_a=0, offset_b=-1000)
    # a read without its offset and b with one too many: 0.2 apart, and b goes negative
    assert r["reflectance_rmse"] == pytest.approx(0.2)
    assert r["share_negative_b"] == pytest.approx(0.5)


def test_scl_stats_flag_values_outside_the_definition():
    a = np.array([[0, 4, 4], [12, 9, 255]], dtype=np.uint8)
    s = p.scl_stats(a)
    assert s["counts"] == {0: 1, 4: 2, 9: 1, 12: 1, 255: 1}
    assert s["outside_definition"] == 2 and s["pixels"] == 6


def test_nearest_decimation_takes_the_centre_pixel_of_each_block():
    full = np.arange(36, dtype=np.uint8).reshape(6, 6)
    small = p.decimate_nearest(full, 3)
    assert small.shape == (2, 2)
    assert small[0, 0] == full[1, 1] and small[1, 1] == full[4, 4]


def test_agreement_is_the_share_of_equal_pixels():
    assert p.agreement(np.array([1, 2, 3, 4]), np.array([1, 2, 0, 4])) == pytest.approx(0.75)
    with pytest.raises(SystemExit):
        p.agreement(np.zeros(3), np.zeros(4))


XML = """<?xml version="1.0" encoding="UTF-8"?>
<n1:Level-2A_User_Product xmlns:n1="https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-2A.xsd">
<n1:General_Info>
<Product_Info><PRODUCT_URI>S2B_MSIL2A_X.SAFE</PRODUCT_URI><PROCESSING_BASELINE>05.11</PROCESSING_BASELINE></Product_Info>
<Product_Image_Characteristics>
<QUANTIFICATION_VALUES_LIST><BOA_QUANTIFICATION_VALUE unit="none">10000</BOA_QUANTIFICATION_VALUE></QUANTIFICATION_VALUES_LIST>
<BOA_ADD_OFFSET_VALUES_LIST>
<BOA_ADD_OFFSET band_id="0">-1000</BOA_ADD_OFFSET><BOA_ADD_OFFSET band_id="3">-1000</BOA_ADD_OFFSET>
<BOA_ADD_OFFSET band_id="8">-1000</BOA_ADD_OFFSET>
</BOA_ADD_OFFSET_VALUES_LIST>
<Spectral_Information_List>
<Spectral_Information bandId="0" physicalBand="B1"/><Spectral_Information bandId="3" physicalBand="B4"/>
<Spectral_Information bandId="8" physicalBand="B8A"/>
</Spectral_Information_List>
</Product_Image_Characteristics>
</n1:General_Info>
</n1:Level-2A_User_Product>"""


def test_metadata_xml_maps_band_ids_to_band_names_and_offsets():
    m = p.parse_l2a_metadata(XML.encode())
    assert m["processing_baseline"] == "05.11" and m["product_uri"] == "S2B_MSIL2A_X.SAFE"
    assert m["boa_quantification_value"] == 10000.0
    assert m["boa_add_offset_by_band"] == {"B1": -1000.0, "B4": -1000.0, "B8A": -1000.0}


def test_metadata_xml_without_the_offset_list_says_so():
    old = XML.replace("BOA_ADD_OFFSET_VALUES_LIST", "OTHER_LIST").replace("<BOA_ADD_OFFSET ", "<X ").replace(
        "</BOA_ADD_OFFSET>", "</X>")
    m = p.parse_l2a_metadata(old.encode())
    assert m["boa_add_offset_by_band"] == {}


def test_only_image_assets_are_opened_as_rasters():
    assert p.is_raster({"type": "image/tiff; application=geotiff; profile=cloud-optimized"})
    assert p.is_raster({"type": "image/jp2"})
    assert not p.is_raster({"type": "application/json"}) and not p.is_raster({"type": "application/xml"})
    assert not p.is_raster({})


def test_s3_hrefs_are_reported_not_read():
    assert p.http_href("s3://sentinel-s2-l2a/tiles/x.jp2") is None
    assert p.http_href("https://example.org/x.tif") == "https://example.org/x.tif"


@pytest.mark.skipif(os.environ.get("GEOAI_REALDATA") != "1", reason="reads the STAC APIs; set GEOAI_REALDATA=1")
def test_real_same_product_from_two_collections_differs_by_exactly_1000():
    # Earth Search v1: sentinel-2-l2a S2B_54SUE_20250131_0_L2A and sentinel-2-c1-l2a S2B_T54SUE_20250131T013157_L2A
    # share s2:product_uri; the red band over Tokyo Bay differs by 1000 in every pixel valid in both (2026-12-02)
    a = p.read_window(p.ES, "sentinel-2-c1-l2a", "S2B_T54SUE_20250131T013157_L2A", "red",
                      32654, (395700, 3929100, 396100, 3929500))
    b = p.read_window(p.ES, "sentinel-2-l2a", "S2B_54SUE_20250131_0_L2A", "red", 32654, (395700, 3929100, 396100, 3929500))
    r = p.compare_dn(a["data"], b["data"])
    assert r["both_valid"] == 1600 and r["share_diff_eq_1000"] == 1.0
    # the Planetary Computer copy of the same product holds the same DNs as Collection 1
    c = p.read_window(p.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538", "B04",
                      32654, (395700, 3929100, 396100, 3929500))
    assert p.compare_dn(c["data"], a["data"])["share_diff_eq_0"] == 1.0
