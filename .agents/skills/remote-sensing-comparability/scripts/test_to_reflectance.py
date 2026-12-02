"""uvx --with numpy --with rasterio --with pytest pytest -q test_to_reflectance.py"""

# Tests for to_reflectance.py: known answers, refusals, pixel accounting, the grid and the provenance. Small
# GeoTIFFs and metadata are written here; the tests that read real items run only with GEOAI_REALDATA=1.

import hashlib
import json
import math
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
import to_reflectance as t  # noqa: E402

TRANSFORM = from_origin(300000, 4000020, 10, 10)


def tif(path, data, dtype="uint16", nodata=None, crs="EPSG:32654", transform=TRANSFORM, scales=None, offsets=None):
    data = np.asarray(data, dtype=dtype).reshape(1, -1) if np.ndim(data) == 1 else np.asarray(data, dtype=dtype)
    profile = {"driver": "GTiff", "height": data.shape[0], "width": data.shape[1], "count": 1, "dtype": dtype,
               "transform": transform}
    if crs:
        profile["crs"] = crs
    if nodata is not None:
        profile["nodata"] = nodata
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data, 1)
        if scales:
            dst.scales, dst.offsets = scales, offsets
    return path


def s2_spec(**kw):
    s = {"schema_version": 1, "provider": "planetary-computer", "api_version": "stac v1",
         "collection": "sentinel-2-l2a", "item_id": "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538",
         "asset_id": "B04", "product_id": "S2B_MSIL2A_20250131T012809_N0511_R074_T54SUE_20250131T050538.SAFE",
         "platform": "sentinel-2b", "product_level": "L2A", "processing_baseline": "05.11", "band_name": "B04",
         "band_number": 3, "radiometric_state": "raw_dn", "preservation_state": "lossless",
         "quantification_value": 10000, "band_offsets": {"B4": -1000.0}, "scale": 0.0001, "offset": -0.1,
         "fill_values": [0], "coefficient_source": "MTD_MSIL2A.xml of the product",
         "state_evidence": ["same DNs as the Collection 1 COG of the same product (2026-12-02)"], "conflicts": []}
    s.update(kw)
    return s


def landsat_spec(**kw):
    s = {"schema_version": 1, "provider": "planetary-computer", "api_version": "stac v1",
         "collection": "landsat-c2-l2", "item_id": "LC09_L2SP_110036_20240912_02_T1", "asset_id": "red",
         "product_id": "LC09_L2SP_110036_20240912_20240913_02_T1", "platform": "landsat-9",
         "product_level": "L2SP", "processing_baseline": None, "band_name": "red", "band_number": 4,
         "radiometric_state": "raw_dn", "preservation_state": "lossless", "reflectance_mult": 2.75e-05,
         "reflectance_add": -0.2, "scale": 2.75e-05, "offset": -0.2, "fill_values": [0],
         "coefficient_source": "MTL.json REFLECTANCE_MULT_BAND_4 and REFLECTANCE_ADD_BAND_4",
         "state_evidence": ["GeoTIFF without scale tags; STAC raster:bands and MTL agree (2026-12-02)"],
         "conflicts": []}
    s.update(kw)
    return s


def run(tmp_path, data, spec, name="in.tif", **kw):
    src = tmp_path / name
    if not src.exists():
        tif(src, data, **{k: kw.pop(k) for k in list(kw) if k in ("dtype", "nodata", "crs", "scales", "offsets")})
    sp = tmp_path / f"{name}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    out, prov = tmp_path / f"{name}.out.tif", tmp_path / f"{name}.prov.json"
    code = t.main([str(src), "--spec", str(sp), "--out", str(out), "--provenance", str(prov),
                   *sum(([f"--{k}", str(v)] for k, v in kw.items()), [])])
    p = json.loads(prov.read_text(encoding="utf-8"), parse_constant=lambda c: pytest.fail(f"non-standard JSON {c}"))
    values = None
    if out.exists():
        with rasterio.open(out) as d:
            values = d.read(1)
    return code, values, p, out


# Known answers

def test_sentinel2_raw_dn_with_the_offset(tmp_path):
    code, v, p, _ = run(tmp_path, [0, 500, 1000, 1500, 10000], s2_spec())
    assert code == 0
    assert np.isnan(v[0, 0])
    assert v[0, 1:].tolist() == pytest.approx([-0.05, 0.0, 0.05, 0.9], abs=1e-6)
    assert p["pixels"]["negative"] == 1 and p["pixels"]["zero"] == 1 and p["pixels"]["fill"] == 1


def test_sentinel2_before_baseline_04_has_no_offset(tmp_path):
    spec = s2_spec(processing_baseline="02.12", band_offsets={}, offset=0.0, platform="sentinel-2a",
                   product_id="S2A_MSIL2A_20210206T012831_N0212_R074_T54SUE_20210206T143955.SAFE")
    code, v, _, _ = run(tmp_path, [1500], spec)
    assert code == 0 and v[0, 0] == pytest.approx(0.15, abs=1e-6)


def test_a_2021_acquisition_reprocessed_at_05_00_has_the_offset(tmp_path):
    spec = s2_spec(processing_baseline="05.00", platform="sentinel-2a",
                   product_id="S2A_MSIL2A_20210206T012831_N0500_R074_T54SUE_20230611T020634.SAFE")
    code, v, _, _ = run(tmp_path, [1500], spec)
    assert code == 0 and v[0, 0] == pytest.approx(0.05, abs=1e-6)
    # without the offset list a 05.00 product cannot be converted, whatever the acquisition date
    code, _, p, out = run(tmp_path, [1500], dict(spec, band_offsets={}, offset=0.0), name="b.tif")
    assert code != 0 and not out.exists() and "BOA_ADD_OFFSET" in " ".join(p["errors"])


def test_the_acquisition_date_does_not_change_the_conversion(tmp_path):
    a = s2_spec()
    b = s2_spec(item_id="S2B_MSIL2A_20190131T012809_R074_T54SUE_20250131T050538",
                product_id="S2B_MSIL2A_20190131T012809_N0511_R074_T54SUE_20250131T050538.SAFE")
    _, va, _, _ = run(tmp_path, [700, 1500, 4000], a, name="a.tif")
    _, vb, _, _ = run(tmp_path, [700, 1500, 4000], b, name="b.tif")
    assert np.array_equal(va, vb)


S2_XML = """<?xml version="1.0" encoding="UTF-8"?>
<n1:Level-2A_User_Product xmlns:n1="https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-2A.xsd">
<n1:General_Info>
<Product_Info><PRODUCT_URI>{uri}</PRODUCT_URI><PROCESSING_BASELINE>{pb}</PROCESSING_BASELINE></Product_Info>
<Product_Image_Characteristics>
<QUANTIFICATION_VALUES_LIST><BOA_QUANTIFICATION_VALUE unit="none">{q}</BOA_QUANTIFICATION_VALUE></QUANTIFICATION_VALUES_LIST>
<BOA_ADD_OFFSET_VALUES_LIST>{offsets}</BOA_ADD_OFFSET_VALUES_LIST>
<Spectral_Information_List>
<Spectral_Information bandId="3" physicalBand="B4"/><Spectral_Information bandId="7" physicalBand="B8"/>
<Spectral_Information bandId="8" physicalBand="B8A"/>
</Spectral_Information_List>
</Product_Image_Characteristics>
</n1:General_Info>
</n1:Level-2A_User_Product>"""


def s2_xml(tmp_path, uri=None, pb="05.11", q="10000", offsets=None):
    offsets = offsets if offsets is not None else {"3": -1000, "7": -500, "8": -1000}
    body = "".join(f'<BOA_ADD_OFFSET band_id="{k}">{v}</BOA_ADD_OFFSET>' for k, v in offsets.items())
    p = tmp_path / "MTD_MSIL2A.xml"
    p.write_text(S2_XML.format(uri=uri or s2_spec()["product_id"], pb=pb, q=q, offsets=body), encoding="utf-8")
    return p


def test_band_offsets_are_read_per_band(tmp_path):
    xml = s2_xml(tmp_path)
    meta = t.parse_s2_metadata(xml.read_bytes())
    assert meta["band_offsets"] == {"B4": -1000.0, "B8": -500.0, "B8A": -1000.0}
    spec = s2_spec(band_name="B08", band_number=7, asset_id="B08", band_offsets={"B8": -500.0}, offset=-0.05)
    code, v, p, _ = run(tmp_path, [1500], spec, metadata=xml)
    assert code == 0 and v[0, 0] == pytest.approx(0.1, abs=1e-6)       # a fixed -1000 would give 0.05
    assert p["metadata_checked"] is True
    # a spec that writes -1000 for B8 disagrees with the product
    code, _, p, out = run(tmp_path, [1500], dict(spec, band_offsets={"B8": -1000.0}, offset=-0.1), name="c.tif",
                          metadata=xml)
    assert code != 0 and not out.exists()


def test_offset_applied_dn_is_divided_only(tmp_path):
    spec = s2_spec(radiometric_state="offset_applied_dn", offset=0.0,
                   state_evidence=["1000 below the raw DNs of the same product at every pixel above DN 1001"])
    code, v, _, _ = run(tmp_path, [500], spec)
    assert code == 0 and v[0, 0] == pytest.approx(0.05, abs=1e-6)
    # applying the offset again to an offset-applied asset is refused
    code, _, p, out = run(tmp_path, [500], dict(spec, offset=-0.1), name="d.tif")
    assert code != 0 and not out.exists() and "offset" in " ".join(p["errors"])


def test_landsat_known_answers_keep_negative_and_above_one(tmp_path):
    code, v, p, _ = run(tmp_path, [0, 1000, 10000, 20000, 50000], landsat_spec())
    assert code == 0 and np.isnan(v[0, 0])
    assert v[0, 1:].tolist() == pytest.approx([-0.1725, 0.075, 0.35, 1.175], abs=1e-6)
    assert p["pixels"]["negative"] == 1 and p["pixels"]["above_one"] == 1 and p["pixels"]["valid"] == 4


def test_landsat_band_numbers_differ_by_sensor(tmp_path):
    assert t.landsat_band_number("landsat-5", "red") == 3 and t.landsat_band_number("landsat-9", "red") == 4
    assert t.landsat_band_number("landsat-7", "nir08") == 4 and t.landsat_band_number("landsat-8", "nir08") == 5
    code, _, p, _ = run(tmp_path, [9000], landsat_spec(band_number=3))
    assert code != 0 and "band" in " ".join(p["errors"])
    spec5 = landsat_spec(platform="landsat-5", product_id="LT05_L2SP_107032_19990810_20200907_02_T1",
                         item_id="LT05_L2SP_107032_19990810_02_T1", band_number=3)
    assert run(tmp_path, [9000], spec5, name="l5.tif")[0] == 0


def test_reflectance_assets_keep_a_valid_zero(tmp_path):
    spec = s2_spec(radiometric_state="reflectance", scale=1.0, offset=0.0, fill_values=[],
                   reflectance_units_verified=True)
    code, v, p, _ = run(tmp_path, [0.0, 0.25, -0.01], spec, dtype="float32")
    assert code == 0 and v[0].tolist() == pytest.approx([0.0, 0.25, -0.01], abs=1e-7)
    assert p["pixels"]["zero"] == 1 and p["pixels"]["valid"] == 3


def test_a_cog_and_a_jp2_of_one_item_take_their_own_specs(tmp_path):
    raw = [1500, 2600, 1100]
    shifted = [500, 1600, 100]
    _, a, _, _ = run(tmp_path, raw, s2_spec(asset_id="red-jp2"), name="jp2.tif")
    _, b, _, _ = run(tmp_path, shifted, s2_spec(asset_id="red", radiometric_state="offset_applied_dn", offset=0.0),
                     name="cog.tif")
    assert np.allclose(a, b, atol=1e-7)


# Accounting, grid and provenance

def test_every_pixel_is_valid_or_invalid_and_overlaps_are_counted_apart(tmp_path):
    mask = tif(tmp_path / "mask.tif", [1, 1, 0, 0, 1], dtype="uint8")
    code, v, p, _ = run(tmp_path, [0, 65535, 0, 3000, 4000], s2_spec(), nodata=65535, mask=mask)
    px = p["pixels"]
    assert px["total"] == 5 and px["valid"] + px["invalid"] == px["total"]
    assert px["fill"] == 2 and px["nodata"] == 1 and px["external_mask"] == 2
    assert px["invalid"] == 4 and px["more_than_one_reason"] == 1      # pixel 3 is fill and masked
    assert p["quality_mask_applied"] is False


def test_the_grid_is_kept_and_the_output_has_no_scale(tmp_path):
    code, _, p, out = run(tmp_path, np.full((3, 4), 2000), s2_spec())
    with rasterio.open(tmp_path / "in.tif") as a, rasterio.open(out) as b:
        assert a.crs == b.crs and a.transform == b.transform and (a.width, a.height) == (b.width, b.height)
        assert b.dtypes[0] == "float32" and math.isnan(b.nodata)
        assert b.scales == (1.0,) and b.offsets == (0.0,)
    assert p["output"]["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert p["input"]["sha256"] == hashlib.sha256((tmp_path / "in.tif").read_bytes()).hexdigest()
    for k in ("formula", "versions", "radiometric_state", "preservation_state", "coefficients", "run_at"):
        assert k in p


def test_all_invalid_gives_null_statistics_not_nan(tmp_path):
    code, _, p, _ = run(tmp_path, [0, 0], s2_spec())
    assert code == 0 and p["pixels"]["valid"] == 0
    assert p["reflectance"] == {"min": None, "max": None, "mean": None}


def test_a_window_by_window_run_matches_the_whole(tmp_path):
    data = (np.arange(600 * 700) % 9000 + 1).reshape(600, 700)
    _, v, p, _ = run(tmp_path, data, s2_spec())
    assert np.allclose(v, data * 0.0001 - 0.1, atol=1e-6) and p["pixels"]["valid"] == 600 * 700


# Refusals: no analysable GeoTIFF, a provenance that says why, the input untouched

@pytest.mark.parametrize("change,word", [
    ({"band_offsets": {}, "offset": 0.0}, "BOA_ADD_OFFSET"),
    ({"quantification_value": None}, "quantification"),
    ({"quantification_value": 0}, "quantification"),
    ({"quantification_value": -10000}, "quantification"),
    ({"quantification_value": float("inf")}, "quantification"),
    ({"scale": float("nan")}, "finite"),
    ({"platform": "sentinel-3a"}, "platform"),
    ({"band_number": 7}, "band"),
    ({"band_name": "B10", "band_number": 10}, "B10"),
    ({"product_level": "L1C"}, "L1C"),
    ({"radiometric_state": "unknown"}, "unknown"),
    ({"radiometric_state": "conflict"}, "conflict"),
    ({"preservation_state": "clipped"}, "clipped"),
    ({"preservation_state": "unknown"}, "preservation"),
    ({"conflicts": [{"description": "STAC offset -0.1 on shifted values"}]}, "unresolved"),
    ({"schema_version": 2}, "schema"),
])
def test_refusals_sentinel2(tmp_path, change, word):
    src = tif(tmp_path / "in.tif", [1500, 2000])
    before = src.read_bytes()
    code, _, p, out = run(tmp_path, None, s2_spec(**change))
    assert code != 0 and not out.exists() and p["status"] == "failed"
    assert word.lower() in " ".join(p["errors"]).lower()
    assert src.read_bytes() == before


@pytest.mark.parametrize("change,word", [
    ({"platform": "landsat-10"}, "platform"),
    ({"band_name": "lwir11", "band_number": 10}, "surface temperature"),
    ({"product_level": "L1TP"}, "Level-1"),
    ({"band_name": "coastal", "platform": "landsat-5", "band_number": 1,
      "product_id": "LT05_L2SP_107032_19990810_20200907_02_T1"}, "coastal"),
    ({"reflectance_add": None}, "REFLECTANCE_ADD"),
    ({"offset": -0.1}, "offset"),
])
def test_refusals_landsat(tmp_path, change, word):
    tif(tmp_path / "in.tif", [9000])
    code, _, p, out = run(tmp_path, None, landsat_spec(**change))
    assert code != 0 and not out.exists() and word.lower() in " ".join(p["errors"]).lower()


def test_a_resolved_conflict_is_recorded_and_allowed(tmp_path):
    c = [{"description": "STAC raster:bands offset -0.1 on values already shifted",
          "resolution": "pixel comparison with the raw DNs of the same product decides offset_applied_dn",
          "evidence": "dataset card earth-search/sentinel-2-l2a, 2026-12-02"}]
    spec = s2_spec(radiometric_state="offset_applied_dn", offset=0.0, conflicts=c)
    code, _, p, _ = run(tmp_path, [500], spec)
    assert code == 0 and p["conflicts"] == c


def test_metadata_that_names_another_product_stops(tmp_path):
    xml = s2_xml(tmp_path, uri="S2B_MSIL2A_20250210T012819_N0511_R074_T54SUE_20250210T025925.SAFE")
    code, _, p, out = run(tmp_path, [1500], s2_spec(), metadata=xml)
    assert code != 0 and not out.exists() and "product" in " ".join(p["errors"])
    mtl = tmp_path / "MTL.json"
    mtl.write_text(json.dumps({"LANDSAT_METADATA_FILE": {
        "PRODUCT_CONTENTS": {"LANDSAT_PRODUCT_ID": "LC08_L2SP_110036_20240904_20240906_02_T1", "PROCESSING_LEVEL": "L2SP"},
        "IMAGE_ATTRIBUTES": {"SPACECRAFT_ID": "LANDSAT_8"},
        "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS": {"REFLECTANCE_MULT_BAND_4": "2.75e-05", "REFLECTANCE_ADD_BAND_4": "-0.2"}}}))
    code, _, p, _ = run(tmp_path, [9000], landsat_spec(), name="l.tif", metadata=mtl)
    assert code != 0 and "product" in " ".join(p["errors"])


def test_landsat_mtl_coefficients_are_checked(tmp_path):
    mtl = tmp_path / "MTL.json"
    mtl.write_text(json.dumps({"LANDSAT_METADATA_FILE": {
        "PRODUCT_CONTENTS": {"LANDSAT_PRODUCT_ID": landsat_spec()["product_id"], "PROCESSING_LEVEL": "L2SP"},
        "IMAGE_ATTRIBUTES": {"SPACECRAFT_ID": "LANDSAT_9"},
        "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS": {"REFLECTANCE_MULT_BAND_4": "2.75e-05", "REFLECTANCE_ADD_BAND_4": "-0.2"}}}))
    assert run(tmp_path, [9000], landsat_spec(), metadata=mtl)[0] == 0
    code, _, p, _ = run(tmp_path, [9000], landsat_spec(reflectance_add=-0.1, offset=-0.1), name="x.tif", metadata=mtl)
    assert code != 0 and "REFLECTANCE_ADD" in " ".join(p["errors"])


def test_the_file_must_agree_with_the_spec(tmp_path):
    # Collection 1 style tags (0.0001, -0.1) on a file described as offset-applied
    code, _, p, out = run(tmp_path, [1500], s2_spec(radiometric_state="offset_applied_dn", offset=0.0),
                          scales=(0.0001,), offsets=(-0.1,))
    assert code != 0 and not out.exists() and "tag" in " ".join(p["errors"])
    # the same tags agree with a raw_dn spec
    assert run(tmp_path, [1500], s2_spec(), name="ok.tif", scales=(0.0001,), offsets=(-0.1,))[0] == 0
    # floating point values described as DNs
    code, _, p, _ = run(tmp_path, [0.15], s2_spec(), name="f.tif", dtype="float32")
    assert code != 0 and "integer" in " ".join(p["errors"])


def test_no_crs_stops(tmp_path):
    code, _, p, out = run(tmp_path, [1500], s2_spec(), crs=None)
    assert code != 0 and not out.exists() and "CRS" in " ".join(p["errors"])


def test_a_mask_on_another_grid_stops(tmp_path):
    mask = tif(tmp_path / "mask.tif", [1, 1], dtype="uint8", transform=from_origin(300010, 4000020, 10, 10))
    code, _, p, out = run(tmp_path, [1500, 2000], s2_spec(), mask=mask)
    assert code != 0 and not out.exists() and "grid" in " ".join(p["errors"])


def test_output_on_the_input_stops_and_keeps_the_input(tmp_path):
    src = tif(tmp_path / "in.tif", [1500])
    before = src.read_bytes()
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps(s2_spec()))
    code = t.main([str(src), "--spec", str(sp), "--out", str(src), "--provenance", str(tmp_path / "p.json")])
    assert code != 0 and src.read_bytes() == before


def test_a_failure_leaves_an_existing_output_untouched_and_no_partial_file(tmp_path):
    old = tif(tmp_path / "in.tif.out.tif", [7], dtype="uint8")
    before = old.read_bytes()
    tif(tmp_path / "in.tif", [1500])
    code, _, _, _ = run(tmp_path, None, s2_spec(radiometric_state="unknown"))
    assert code != 0 and old.read_bytes() == before
    assert not list(tmp_path.glob("*.partial*"))


def test_baselines_compare_as_numbers():
    assert t.parse_baseline("05.11") == (5, 11) and t.parse_baseline("04.00") >= (4, 0)
    assert t.parse_baseline("10.00") > t.parse_baseline("04.00")      # a string comparison would say otherwise
    with pytest.raises(t.SpecError):
        t.parse_baseline("5.x")


# Real items (Planetary Computer and Earth Search v1, fixed in the dataset references; 2026-12-02)

REAL = os.environ.get("GEOAI_REALDATA") == "1"
PC = "https://planetarycomputer.microsoft.com/api/stac/v1/collections"
ES = "https://earth-search.aws.element84.com/v1/collections"


def _json(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read())


def _pc_token(coll):
    return _json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{coll}")["token"]


def _window(href, bounds, path):
    from rasterio.windows import from_bounds
    with rasterio.open(href) as s:
        w = from_bounds(*bounds, transform=s.transform).round_offsets().round_lengths()
        data = s.read(1, window=w)
        prof = {"driver": "GTiff", "height": data.shape[0], "width": data.shape[1], "count": 1,
                "dtype": s.dtypes[0], "crs": s.crs, "transform": s.window_transform(w), "nodata": s.nodata}
        scales, offsets = s.scales, s.offsets
    with rasterio.open(path, "w", **prof) as d:
        d.write(data, 1)
        if scales != (1.0,) or offsets != (0.0,):
            d.scales, d.offsets = scales, offsets
    return data


def _get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


WATER = (395700, 3929100, 396100, 3929500)   # Tokyo Bay, EPSG:32654 (S2 tile 54SUE)


def _s2(tmp_path, api, coll, item, asset, meta_asset, name, **kw):
    it = _json(f"{api}/{coll}/items/{item}")
    tok = ("?" + _pc_token(coll)) if api == PC else ""
    data = _window(it["assets"][asset]["href"] + tok, WATER, tmp_path / name)
    meta = tmp_path / f"{name}.xml"
    meta.write_bytes(_get(it["assets"][meta_asset]["href"] + tok))
    m = t.parse_s2_metadata(meta.read_bytes())
    band = kw.pop("band", "B4")
    off = m["band_offsets"].get(band, 0.0)
    spec = s2_spec(provider="planetary-computer" if api == PC else "earth-search", collection=coll, item_id=item,
                   asset_id=asset, product_id=m["product_uri"], processing_baseline=m["processing_baseline"],
                   band_offsets={band: off} if band in m["band_offsets"] else {},
                   quantification_value=m["quantification_value"], offset=off / m["quantification_value"],
                   platform=it["properties"]["platform"].lower(), **kw)
    code, v, p, _ = run(tmp_path, None, spec, name=name, metadata=meta)
    return data, code, v, p


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer and Earth Search; set GEOAI_REALDATA=1")
def test_real_sentinel2_before_and_after_baseline_04_and_reprocessed(tmp_path):
    d, code, v, p = _s2(tmp_path, PC, "sentinel-2-l2a", "S2A_MSIL2A_20210206T012831_R074_T54SUE_20210206T143955",
                        "B04", "product-metadata", "pb0212.tif")
    assert code == 0 and p["coefficients"]["offset"] == 0.0
    assert np.allclose(v, d / 10000.0, atol=1e-6)
    d, code, v, p = _s2(tmp_path, PC, "sentinel-2-l2a", "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538",
                        "B04", "product-metadata", "pb0511.tif")
    assert code == 0 and np.allclose(v, (d - 1000.0) / 10000.0, atol=1e-6)
    d, code, v, p = _s2(tmp_path, ES, "sentinel-2-c1-l2a", "S2A_T54SUE_20210206T012831_L2A", "red",
                        "product_metadata", "c1_0500.tif")
    assert code == 0 and p["processing_baseline"] == "05.00" and np.allclose(v, (d - 1000.0) / 10000.0, atol=1e-6)


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer and Earth Search; set GEOAI_REALDATA=1")
def test_real_same_product_from_two_distributors_gives_the_same_reflectance(tmp_path):
    _, c1, a, _ = _s2(tmp_path, PC, "sentinel-2-l2a", "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538",
                      "B04", "product-metadata", "pc.tif")
    _, c2, b, _ = _s2(tmp_path, ES, "sentinel-2-c1-l2a", "S2B_T54SUE_20250131T013157_L2A", "red",
                      "product_metadata", "es_c1.tif")
    assert c1 == 0 and c2 == 0 and np.array_equal(a, b)


@pytest.mark.skipif(not REAL, reason="reads Earth Search; set GEOAI_REALDATA=1")
def test_real_clipped_earth_search_asset_is_refused(tmp_path):
    it = _json(f"{ES}/sentinel-2-l2a/items/S2B_54SUE_20250131_0_L2A")
    _window(it["assets"]["red"]["href"], WATER, tmp_path / "es.tif")
    spec = s2_spec(provider="earth-search", collection="sentinel-2-l2a", item_id=it["id"], asset_id="red",
                   radiometric_state="offset_applied_dn", preservation_state="clipped", offset=0.0)
    code, _, p, out = run(tmp_path, None, spec, name="es.tif")
    assert code != 0 and not out.exists() and "clipped" in " ".join(p["errors"])


@pytest.mark.skipif(not REAL, reason="reads Planetary Computer; set GEOAI_REALDATA=1")
@pytest.mark.parametrize("item,platform,band_number", [("LT05_L2SP_107032_19990810_02_T1", "landsat-5", 3),
                                                      ("LC09_L2SP_110036_20240912_02_T1", "landsat-9", 4)])
def test_real_landsat(tmp_path, item, platform, band_number):
    it = _json(f"{PC}/landsat-c2-l2/items/{item}")
    tok = "?" + _pc_token("landsat-c2-l2")
    with rasterio.open(it["assets"]["red"]["href"] + tok) as s:
        x0, y0 = s.transform.c + 3000 * 30, s.transform.f - 3000 * 30
    d = _window(it["assets"]["red"]["href"] + tok, (x0, y0 - 1200, x0 + 1200, y0), tmp_path / "l.tif")
    mtl = tmp_path / "MTL.json"
    mtl.write_bytes(_get(it["assets"]["mtl.json"]["href"] + tok))
    m = t.parse_landsat_mtl(json.loads(mtl.read_text()))
    spec = landsat_spec(item_id=item, product_id=m["product_id"], platform=platform, band_number=band_number,
                        reflectance_mult=m["mult"][band_number], reflectance_add=m["add"][band_number])
    code, v, p, _ = run(tmp_path, None, spec, name="l.tif", metadata=mtl)
    assert code == 0
    ok = d != 0
    assert np.allclose(v[ok], d[ok] * 2.75e-05 - 0.2, atol=1e-6) and np.isnan(v[~ok]).all()


@pytest.mark.parametrize("state", ["unknown", "conflict"])
def test_an_undecided_state_stops_even_when_the_coefficients_would_pass(tmp_path, state):
    # offset 0 passes the coefficient check of every non-raw state; only the state itself can stop the run
    code, _, p, out = run(tmp_path, [500], s2_spec(radiometric_state=state, offset=0.0))
    assert code != 0 and not out.exists()
    assert any(e.startswith(f"radiometric_state is {state}") for e in p["errors"])


def test_the_example_specs_pass_the_checks():
    here = Path(__file__).parent.parent / "assets"
    for name in ("spec-example-sentinel2.json", "spec-example-landsat.json"):
        errors, _ = t.check_spec(json.loads((here / name).read_text(encoding="utf-8")))
        assert errors == [], (name, errors)


# RS-04-fix regressions (2026-12-02): each failed on 74f6504

def test_the_file_s_own_mask_band_removes_pixels_before_converting(tmp_path):
    src = tmp_path / "in.tif"
    tif(src, [1500, 2500, 0, 3000])
    with rasterio.open(src, "r+") as d:
        d.write_mask(np.array([[255, 0, 0, 255]], dtype=np.uint8))     # pixels 1 and 2 masked inside the file
    code, v, p, _ = run(tmp_path, None, s2_spec())
    assert code == 0 and np.isnan(v[0, 1]) and np.isnan(v[0, 2]) and v[0, 3] == pytest.approx(0.2, abs=1e-6)
    px = p["pixels"]
    assert px["internal_mask"] == 2 and px["fill"] == 1 and px["more_than_one_reason"] == 1
    assert px["invalid"] == 2 and px["valid"] == 2 and px["valid"] + px["invalid"] == px["total"]


def test_a_nodata_value_is_not_counted_again_as_an_internal_mask(tmp_path):
    code, _, p, _ = run(tmp_path, [65535, 1500], s2_spec(), nodata=65535)
    assert code == 0 and p["pixels"]["nodata"] == 1 and p["pixels"]["internal_mask"] == 0


@pytest.mark.parametrize("values,dtype,word", [
    ([1, 2], "uint8", "0 and 1"),
    ([1.0, float("nan")], "float32", "finite"),
    ([1.0, float("inf")], "float32", "finite"),
    ([1, 1], "uint8-2bands", "one band"),
    ([1, 255], "uint8-nodata", "missing"),
])
def test_the_external_mask_must_be_one_band_of_0_and_1(tmp_path, values, dtype, word):
    m = tmp_path / "mask.tif"
    if dtype == "uint8-2bands":
        with rasterio.open(m, "w", driver="GTiff", height=1, width=2, count=2, dtype="uint8", crs="EPSG:32654",
                           transform=TRANSFORM) as d:
            d.write(np.ones((2, 1, 2), dtype=np.uint8))
    elif dtype == "uint8-nodata":
        tif(m, values, dtype="uint8", nodata=255)
    else:
        tif(m, values, dtype=dtype)
    code, _, p, out = run(tmp_path, [1500, 2500], s2_spec(), mask=m)
    assert code != 0 and not out.exists() and word in " ".join(p["errors"])


def test_an_external_mask_is_recorded_as_applied_but_not_as_a_quality_mask(tmp_path):
    m = tif(tmp_path / "mask.tif", [1, 0], dtype="uint8")
    code, _, p, _ = run(tmp_path, [1500, 2500], s2_spec(), mask=m)
    assert code == 0 and p["quality_mask_applied"] is False
    assert p["external_mask"]["applied"] is True and p["external_mask"]["sha256"] == hashlib.sha256(m.read_bytes()).hexdigest()
    assert "not a quality mask" in p["external_mask"]["role"]
    _, _, p2, _ = run(tmp_path, [1500, 2500], s2_spec(), name="nomask.tif")
    assert p2["external_mask"] == {"applied": False}


def test_the_product_fill_must_be_in_the_spec(tmp_path):
    code, _, p, out = run(tmp_path, [0, 1500], s2_spec(fill_values=[]))
    assert code != 0 and not out.exists() and "fill" in " ".join(p["errors"])
    code, _, p, _ = run(tmp_path, [0, 9000], landsat_spec(fill_values=[]), name="l.tif")
    assert code != 0 and "fill" in " ".join(p["errors"])


def test_a_reflectance_asset_must_not_list_0_as_fill(tmp_path):
    spec = s2_spec(radiometric_state="reflectance", scale=1.0, offset=0.0, fill_values=[0],
                   reflectance_units_verified=True)
    code, _, p, out = run(tmp_path, [0.0, 0.2], spec, dtype="float32")
    assert code != 0 and not out.exists() and "valid reflectance" in " ".join(p["errors"])


def _paths(tmp_path):
    src = tif(tmp_path / "in.tif", [1500])
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(s2_spec()), encoding="utf-8")
    return src, spec


@pytest.mark.parametrize("target", ["input", "spec", "mask", "metadata", "provenance"])
def test_the_output_may_not_be_any_other_path(tmp_path, target):
    src, spec = _paths(tmp_path)
    mask = tif(tmp_path / "mask.tif", [1], dtype="uint8")
    meta = s2_xml(tmp_path)
    paths = {"input": src, "spec": spec, "mask": mask, "metadata": meta, "provenance": tmp_path / "p.json"}
    before = {k: v.read_bytes() for k, v in paths.items() if v.exists()}
    code = t.main([str(src), "--spec", str(spec), "--mask", str(mask), "--metadata", str(meta),
                   "--out", str(paths[target]), "--provenance", str(tmp_path / "p.json")])
    assert code != 0
    assert {k: v.read_bytes() for k, v in paths.items() if v.exists() and k in before} == before


@pytest.mark.parametrize("target", ["input", "spec"])
def test_the_provenance_may_not_be_an_input(tmp_path, target):
    src, spec = _paths(tmp_path)
    before = {src: src.read_bytes(), spec: spec.read_bytes()}
    p = {"input": src, "spec": spec}[target]
    code = t.main([str(src), "--spec", str(spec), "--out", str(tmp_path / "o.tif"), "--provenance", str(p)])
    assert code != 0 and all(k.read_bytes() == v for k, v in before.items()) and not (tmp_path / "o.tif").exists()


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_a_link_to_the_input_is_the_input(tmp_path, link):
    src, spec = _paths(tmp_path)
    before = src.read_bytes()
    alias = tmp_path / "alias.tif"
    (os.symlink if link == "symlink" else os.link)(src, alias)
    code = t.main([str(src), "--spec", str(spec), "--out", str(alias), "--provenance", str(tmp_path / "p.json")])
    assert code != 0 and src.read_bytes() == before
    code = t.main([str(alias), "--spec", str(spec), "--out", str(tmp_path / "o.tif"), "--provenance", str(src)])
    assert code != 0 and src.read_bytes() == before


def test_a_failed_provenance_write_leaves_no_output_and_keeps_old_files(tmp_path, monkeypatch):
    src, spec = _paths(tmp_path)
    out, prov = tmp_path / "o.tif", tmp_path / "p.json"
    real = t._write_json

    def boom(path, obj):
        if Path(path).name.startswith("p.json"):
            raise OSError("disk full")
        return real(path, obj)

    monkeypatch.setattr(t, "_write_json", boom)
    code = t.main([str(src), "--spec", str(spec), "--out", str(out), "--provenance", str(prov)])
    assert code != 0 and not out.exists() and not list(tmp_path.glob("*.partial*"))
    # an earlier pair stays as it was
    monkeypatch.setattr(t, "_write_json", real)
    assert t.main([str(src), "--spec", str(spec), "--out", str(out), "--provenance", str(prov)]) == 0
    old = (out.read_bytes(), prov.read_bytes())
    monkeypatch.setattr(t, "_write_json", boom)
    assert t.main([str(src), "--spec", str(spec), "--out", str(out), "--provenance", str(prov)]) != 0
    assert (out.read_bytes(), prov.read_bytes()) == old


def test_a_failed_output_rename_restores_the_old_provenance(tmp_path, monkeypatch):
    src, spec = _paths(tmp_path)
    out, prov = tmp_path / "o.tif", tmp_path / "p.json"
    assert t.main([str(src), "--spec", str(spec), "--out", str(out), "--provenance", str(prov)]) == 0
    old = (out.read_bytes(), prov.read_bytes())
    real = os.replace

    def boom(a, b):
        if Path(b) == out:
            raise OSError("rename failed")
        return real(a, b)

    monkeypatch.setattr(t.os, "replace", boom)
    assert t.main([str(src), "--spec", str(spec), "--out", str(out), "--provenance", str(prov)]) != 0
    assert (out.read_bytes(), prov.read_bytes()) == old
    assert not list(tmp_path.glob("*.partial*"))
    assert json.loads((tmp_path / "p.failed.json").read_text())["status"] == "failed"
