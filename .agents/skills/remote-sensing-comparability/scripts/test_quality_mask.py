"""uvx --with numpy --with rasterio --with pytest pytest -q test_quality_mask.py"""

# Known answers for quality_mask.py on small synthetic QA files, its link to to_reflectance.py, and (with
# GEOAI_REALDATA=1 only) fixed real items of Planetary Computer and Earth Search v1.

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
import quality_mask as q  # noqa: E402
import to_reflectance as t  # noqa: E402

CRS = "EPSG:32654"
S2_PID = "S2B_MSIL2A_20250131T012809_N0511_R074_T54SUE_20250131T050538.SAFE"
S2_ITEM = "S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538"
L9_PID = "LC09_L2SP_110036_20240912_20240913_02_T1"
L5_PID = "LT05_L2SP_107032_19990810_20200907_02_T1"
L7_PID = "LE07_L2SP_110036_20080527_20200912_02_T1"
X0, Y0 = 300000.0, 4000020.0
S2_ALL = ["dark_or_cast_shadow", "cloud_shadow", "water", "unclassified", "cloud_medium_probability",
          "cloud_high_probability", "thin_cirrus", "snow_or_ice"]


def tif(path, data, dtype="uint8", res=20.0, x0=X0, y0=Y0, nodata=None, crs=CRS, count=1):
    data = np.atleast_2d(np.asarray(data))
    profile = {"driver": "GTiff", "height": data.shape[0], "width": data.shape[1], "count": count, "dtype": dtype,
               "crs": crs, "transform": from_origin(x0, y0, res, res)}
    if nodata is not None:
        profile["nodata"] = nodata
    with rasterio.open(path, "w", **profile) as d:
        for b in range(1, count + 1):
            d.write(data.astype(dtype), b)
    return Path(path)


def grid(width, height, res, x0=X0, y0=Y0, crs=CRS):
    return {"crs": crs, "transform": [res, 0.0, x0, 0.0, -res, y0], "width": width, "height": height}


def policy(exclude, keep, name="test"):
    return {"name": name, "exclude": list(exclude), "keep": list(keep), "rationale": "test"}


def s2_spec(target_grid, exclude=("cloud_shadow", "cloud_medium_probability", "cloud_high_probability",
                                  "thin_cirrus"), keep=("dark_or_cast_shadow", "water", "unclassified", "snow_or_ice"),
            **kw):
    s = {"schema_version": 1, "provider": "planetary-computer", "collection": "sentinel-2-l2a", "item_id": S2_ITEM,
         "product_id": S2_PID, "platform": "sentinel-2b", "processing_baseline": "05.11",
         "qa_assets": {"scl": {"asset_id": "SCL", "item_id": S2_ITEM, "product_id": S2_PID}},
         "bands": ["B04"],
         "target": {"item_id": S2_ITEM, "asset_id": "B04", "product_id": S2_PID, "grid": target_grid},
         "same_product_evidence": ["SCL and B04 are assets of the same STAC item, s2:product_uri " + S2_PID],
         "policy": policy(exclude, keep)}
    s.update(kw)
    return s


def landsat_spec(target_grid, platform="landsat-9", pid=L9_PID, bands=("red",), exclude=None, keep=("water", "snow"),
                 **kw):
    if exclude is None:
        exclude = ["dilated_cloud", "cloud", "cloud_shadow", "saturated_used_band"]
        if platform in ("landsat-8", "landsat-9"):
            exclude.append("cirrus")
    parts = pid.split("_")
    item = "_".join(parts[:4] + parts[5:])                 # the STAC item ID drops the processing date
    s = {"schema_version": 1, "provider": "planetary-computer", "collection": "landsat-c2-l2", "item_id": item,
         "product_id": pid, "platform": platform, "processing_baseline": "L2SP",
         "qa_assets": {"qa_pixel": {"asset_id": "qa_pixel", "item_id": item, "product_id": pid},
                       "qa_radsat": {"asset_id": "qa_radsat", "item_id": item, "product_id": pid}},
         "bands": list(bands),
         "target": {"item_id": item, "asset_id": bands[0], "product_id": pid, "grid": target_grid},
         "same_product_evidence": ["QA_PIXEL, QA_RADSAT and the band are assets of the same STAC item"],
         "policy": policy(exclude, keep)}
    s.update(kw)
    return s


def make(tmp_path, spec, qa, name="m", aoi=None, aoi_crs=None, target=None, extra=()):
    """Run quality_mask.main; qa maps a role to a path. Returns the exit code, the mask array and the provenance."""
    sp = tmp_path / f"{name}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    out, prov = tmp_path / f"{name}.tif", tmp_path / f"{name}.json"
    argv = ["--spec", str(sp), "--out", str(out), "--provenance", str(prov)]
    for role, path in qa.items():
        argv += ["--qa", f"{role}={path}"]
    if aoi is not None:
        argv += ["--aoi", str(aoi), "--aoi-crs", aoi_crs or CRS]
    if target is not None:
        argv += ["--target", str(target)]
    code = q.main(argv + list(extra))
    p = json.loads(prov.read_text(encoding="utf-8"), parse_constant=lambda c: pytest.fail(f"non-standard JSON {c}"))
    m = None
    if out.exists():
        with rasterio.open(out) as d:
            m = d.read(1)
            assert d.nodata is None and d.dtypes[0] == "uint8"
    return code, m, p


def errors(p):
    return " ".join(p.get("errors", []))


# Sentinel-2 SCL: decoding

def test_every_scl_class_is_decoded_on_its_own():
    flags, undefined = q.decode_scl(np.arange(12, dtype=np.uint8).reshape(1, 12))
    assert not undefined.any()
    for value, name in q.SCL_CLASSES.items():
        assert flags[name].sum() == 1 and flags[name][0, value], name
    assert np.sum([f.astype(int) for f in flags.values()], axis=0).tolist() == [[1] * 12]


@pytest.mark.parametrize("bad", [12, 15, 255])
def test_a_value_outside_the_scl_classes_is_undefined(bad):
    _, undefined = q.decode_scl(np.array([[4, bad]], dtype=np.uint8))
    assert undefined.tolist() == [[False, True]]


def test_scl_class_counts_and_the_standard_policy(tmp_path):
    scl = tif(tmp_path / "scl.tif", [list(range(12))])
    code, m, p = make(tmp_path, s2_spec(grid(12, 1, 20.0)), {"scl": scl})
    assert code == 0
    assert p["qa_values"]["scl_class_counts"] == {str(v): 1 for v in range(12)}
    # 0 and 1 always out; 3, 8, 9, 10 out by the policy; 2, 4, 5, 6, 7, 11 kept
    assert m.tolist() == [[0, 0, 1, 0, 1, 1, 1, 1, 0, 0, 0, 1]]
    px = p["pixels"]
    assert px["valid"] == 6 and px["invalid"] == 6 and px["inside_aoi"] == 12 and px["outside_aoi"] == 0
    assert px["by_reason"]["no_data"] == 1 and px["by_reason"]["saturated_or_defective"] == 1
    assert px["by_category"] == {"missing": 1, "quality": 5, "purpose": 0}
    assert p["quality_mask_scope"].startswith("one acquisition")


def test_an_undefined_scl_class_stops(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 5, 12]])
    code, m, p = make(tmp_path, s2_spec(grid(3, 1, 20.0)), {"scl": scl})
    assert code == 1 and m is None and "outside the definition" in errors(p)


def test_water_is_kept_or_excluded_only_as_the_policy_says(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[6, 6, 4, 9]])
    keep = s2_spec(grid(4, 1, 20.0))
    _, m1, _ = make(tmp_path, keep, {"scl": scl}, name="keep")
    drop = s2_spec(grid(4, 1, 20.0), exclude=("cloud_shadow", "cloud_medium_probability", "cloud_high_probability",
                                              "thin_cirrus", "water"),
                   keep=("dark_or_cast_shadow", "unclassified", "snow_or_ice"))
    _, m2, p2 = make(tmp_path, drop, {"scl": scl}, name="drop")
    assert m1.tolist() == [[1, 1, 1, 0]] and m2.tolist() == [[0, 0, 1, 0]]
    assert p2["pixels"]["by_category"]["purpose"] == 2


def test_classes_2_and_7_follow_the_policy(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[2, 7, 4, 5]])
    _, m1, _ = make(tmp_path, s2_spec(grid(4, 1, 20.0)), {"scl": scl}, name="keep")
    strict = s2_spec(grid(4, 1, 20.0), exclude=("cloud_shadow", "cloud_medium_probability", "cloud_high_probability",
                                                "thin_cirrus", "dark_or_cast_shadow", "unclassified"),
                     keep=("water", "snow_or_ice"))
    _, m2, p2 = make(tmp_path, strict, {"scl": scl}, name="strict")
    assert m1.tolist() == [[1, 1, 1, 1]] and m2.tolist() == [[0, 0, 1, 1]]
    assert p2["policy"]["exclude"] == sorted(strict["policy"]["exclude"])


@pytest.mark.parametrize("missing", ["water", "dark_or_cast_shadow", "unclassified", "snow_or_ice", "cloud_shadow"])
def test_the_policy_must_decide_each_purpose_and_cloud_class(tmp_path, missing):
    keep = [k for k in ("dark_or_cast_shadow", "water", "unclassified", "snow_or_ice") if k != missing]
    exclude = [k for k in ("cloud_shadow", "cloud_medium_probability", "cloud_high_probability", "thin_cirrus")
               if k != missing]
    scl = tif(tmp_path / "scl.tif", [[4]])
    code, _, p = make(tmp_path, s2_spec(grid(1, 1, 20.0), exclude=exclude, keep=keep), {"scl": scl})
    assert code == 1 and f"whether to exclude {missing}" in errors(p)


@pytest.mark.parametrize("name", ["no_data", "saturated_or_defective"])
def test_no_data_and_defective_cannot_be_kept(tmp_path, name):
    scl = tif(tmp_path / "scl.tif", [[4]])
    spec = s2_spec(grid(1, 1, 20.0), keep=("dark_or_cast_shadow", "water", "unclassified", "snow_or_ice", name))
    code, _, p = make(tmp_path, spec, {"scl": scl})
    assert code == 1 and f"{name} is always excluded" in errors(p)


def test_a_flag_the_product_does_not_have_stops(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4]])
    spec = s2_spec(grid(1, 1, 20.0), keep=("dark_or_cast_shadow", "water", "unclassified", "snow_or_ice", "clear"))
    code, _, p = make(tmp_path, spec, {"scl": scl})
    assert code == 1 and "clear" in errors(p)


# Sentinel-2 SCL: the grid

def test_20_m_scl_onto_a_10_m_grid_by_nearest(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 9], [3, 6]])
    code, m, p = make(tmp_path, s2_spec(grid(4, 4, 10.0)), {"scl": scl})
    assert code == 0
    assert m.tolist() == [[1, 1, 0, 0], [1, 1, 0, 0], [0, 0, 1, 1], [0, 0, 1, 1]]
    r = p["resampling"]
    assert r["applied"] is True and r["method"] == "nearest" and r["factor"] == 2
    assert "not" in r["note"] and p["qa_values"]["scl_class_counts"]["9"] == 4


def test_a_10_m_target_that_starts_inside_a_20_m_pixel(tmp_path):
    # target origin one 10 m pixel right of and below the SCL origin: target (0, 0) is in SCL (0, 0)
    scl = tif(tmp_path / "scl.tif", [[4, 9], [3, 6]])
    code, m, _ = make(tmp_path, s2_spec(grid(3, 3, 10.0, x0=X0 + 10, y0=Y0 - 10)), {"scl": scl})
    assert code == 0 and m.tolist() == [[1, 0, 0], [0, 1, 1], [0, 1, 1]]


@pytest.mark.parametrize("target,word", [
    (grid(4, 4, 10.0, x0=X0 + 5), "half"),                  # half a 10 m pixel off
    (grid(4, 4, 10.0, y0=Y0 - 5), "half"),
    (grid(3, 3, 15.0), "whole number"),                    # 20 / 15 is not an integer
    (grid(4, 4, 40.0), "finer"),                           # coarser than the QA
    (grid(6, 4, 10.0), "outside"),                         # wider than the SCL
    (grid(4, 4, 10.0, x0=X0 - 10), "outside"),
    (grid(4, 4, 10.0, crs="EPSG:32653"), "CRS"),
])
def test_a_grid_that_does_not_nest_in_the_qa_stops(tmp_path, target, word):
    scl = tif(tmp_path / "scl.tif", [[4, 9], [3, 6]])
    code, m, p = make(tmp_path, s2_spec(target), {"scl": scl})
    assert code == 1 and m is None and word in errors(p)


def test_the_target_file_must_have_the_spec_s_grid(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 9], [3, 6]])
    band = tif(tmp_path / "b04.tif", np.full((4, 4), 1500), dtype="uint16", res=10.0, x0=X0 + 10)
    code, _, p = make(tmp_path, s2_spec(grid(4, 4, 10.0)), {"scl": scl}, target=band)
    assert code == 1 and "target file" in errors(p)
    band = tif(tmp_path / "b04.tif", np.full((4, 4), 1500), dtype="uint16", res=10.0)
    code, _, p = make(tmp_path, s2_spec(grid(4, 4, 10.0)), {"scl": scl}, target=band, name="ok")
    assert code == 0 and p["target"]["sha256"] == hashlib.sha256(band.read_bytes()).hexdigest()


def test_the_scl_is_read_at_full_resolution_not_from_an_overview(tmp_path):
    # an overview built with averaging makes classes that are not in the data; reading at full resolution never sees it
    rng = np.random.default_rng(3)
    data = rng.choice([4, 9], size=(64, 64)).astype(np.uint8)
    scl = tif(tmp_path / "scl.tif", data)
    with rasterio.open(scl, "r+") as d:
        from rasterio.enums import Resampling
        d.build_overviews([2, 4], Resampling.average)
    code, m, p = make(tmp_path, s2_spec(grid(128, 128, 10.0)), {"scl": scl})
    assert code == 0 and np.array_equal(m, np.repeat(np.repeat(data == 4, 2, 0), 2, 1).astype(np.uint8))
    assert set(p["qa_values"]["scl_class_counts"]) == {"4", "9"}


def test_the_baseline_and_the_product_must_agree(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4]])
    code, _, p = make(tmp_path, s2_spec(grid(1, 1, 20.0), processing_baseline="05.10"), {"scl": scl})
    assert code == 1 and "N0511" in errors(p)
    code, _, p = make(tmp_path, s2_spec(grid(1, 1, 20.0)), {"scl": scl}, name="ok")
    assert code == 0 and "processing baseline" in p["processing_baseline_note"]


# Landsat QA_PIXEL and QA_RADSAT: decoding

def bits_scalar(value, sensor):
    """Independent scalar decoding of one QA_PIXEL value from the product guide tables (string of bits)."""
    s = format(value, "016b")[::-1]                      # s[i] is bit i
    b = {i: s[i] == "1" for i in range(16)}

    def conf(i):
        return int(s[i + 1] + s[i], 2)
    out = {"fill": b[0], "dilated_cloud": b[1], "cloud": b[3], "cloud_shadow": b[4], "snow": b[5], "clear": b[6],
           "water": b[7], "cloud_confidence": conf(8), "cloud_shadow_confidence": conf(10),
           "snow_ice_confidence": conf(12)}
    undefined = conf(10) == 2 or conf(12) == 2
    if sensor == "oli":
        out.update({"cirrus": b[2], "cirrus_confidence": conf(14)})
        undefined = undefined or conf(14) == 2
    else:
        undefined = undefined or b[2] or b[14] or b[15]
    return out, undefined


@pytest.mark.parametrize("sensor", ["tm_etm", "oli"])
def test_every_qa_pixel_value_against_a_scalar_decoding(sensor):
    # all 65,536 bit patterns: the vectorised decoding equals an independent scalar reading of the tables
    v = np.arange(65536, dtype=np.uint16).reshape(256, 256)
    flags, conf, undefined = q.decode_qa_pixel(v, sensor)
    for value in range(0, 65536, 1):
        r, c = divmod(value, 256)
        want, und = bits_scalar(value, sensor)
        assert bool(undefined[r, c]) == und, value
        for k, x in want.items():
            got = conf[k][r, c] if k.endswith("confidence") else flags[k][r, c]
            assert int(got) == int(x), (value, k)


@pytest.mark.parametrize("bit,name", [(0, "fill"), (1, "dilated_cloud"), (2, "cirrus"), (3, "cloud"),
                                      (4, "cloud_shadow"), (5, "snow"), (6, "clear"), (7, "water")])
def test_each_qa_pixel_bit_alone_on_landsat_9(bit, name):
    flags, _, undefined = q.decode_qa_pixel(np.array([[1 << bit]], dtype=np.uint16), "oli")
    assert not undefined.any() and [k for k, f in flags.items() if f.any()] == [name]


def test_cirrus_is_a_bit_on_landsat_8_and_9_and_undefined_on_4_to_7():
    v = np.array([[1 << 2, (1 << 14) | (1 << 15)]], dtype=np.uint16)
    flags, conf, und = q.decode_qa_pixel(v, "oli")
    assert flags["cirrus"].tolist() == [[True, False]] and conf["cirrus_confidence"].tolist() == [[0, 3]]
    assert not und.any()
    flags, conf, und = q.decode_qa_pixel(v, "tm_etm")
    assert "cirrus" not in flags and "cirrus_confidence" not in conf and und.tolist() == [[True, True]]


def test_radsat_bits_are_bands_by_number_and_the_used_bands_differ_by_sensor():
    v = np.array([[1 << 2, 1 << 3, 1 << 9, 1 << 11]], dtype=np.uint16)
    tm = q.decode_qa_radsat(v[:, :3], "tm", used={3})                      # red is band 3 on TM
    assert tm["saturated_used_band"].tolist() == [[True, False, False]]
    assert tm["saturated_unused_band"].tolist() == [[False, True, False]]
    assert tm["dropped_pixel"].tolist() == [[False, False, True]] and not tm["undefined"].any()
    oli = q.decode_qa_radsat(v[:, [0, 1, 3]], "oli", used={4})              # red is band 4 on OLI
    assert oli["saturated_used_band"].tolist() == [[False, True, False]]
    assert oli["saturated_unused_band"].tolist() == [[True, False, False]]
    assert oli["terrain_occlusion"].tolist() == [[False, False, True]]
    assert q.decode_qa_radsat(np.array([[1 << 9]], np.uint16), "oli", used={4})["undefined"].all()
    assert q.decode_qa_radsat(np.array([[1 << 11]], np.uint16), "etm", used={3})["undefined"].all()
    assert q.decode_qa_radsat(np.array([[1 << 8]], np.uint16), "tm", used={3})["undefined"].all()
    etm = q.decode_qa_radsat(np.array([[(1 << 5) | (1 << 8)]], np.uint16), "etm", used={3})
    assert etm["saturated_unused_band"].all() and not etm["undefined"].any()        # 6L and 6H


# Landsat: masks

def l_files(tmp_path, qa, rad=None, res=30.0):
    qa = np.atleast_2d(np.asarray(qa))
    rad = np.zeros(qa.shape, int) if rad is None else np.atleast_2d(np.asarray(rad))
    return {"qa_pixel": tif(tmp_path / "qa_pixel.tif", qa, dtype="uint16", res=res),
            "qa_radsat": tif(tmp_path / "qa_radsat.tif", rad, dtype="uint16", res=res)}


CLEAR = (1 << 6) | (1 << 8) | (1 << 10) | (1 << 12) | (1 << 14)          # clear, every confidence low


def test_several_bits_on_one_pixel_are_one_invalid_pixel_with_several_reasons(tmp_path):
    cloud_and_shadow = (1 << 1) | (1 << 3) | (1 << 4) | (3 << 8)
    files = l_files(tmp_path, [[CLEAR, cloud_and_shadow]])
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[1, 0]]
    px = p["pixels"]
    assert px["invalid"] == 1 and px["more_than_one_reason"] == 1
    assert px["by_reason"] == {"dilated_cloud": 1, "cloud": 1, "cloud_shadow": 1}


def test_a_pixel_marked_clear_and_cloud_shadow_is_excluded(tmp_path):
    files = l_files(tmp_path, [[CLEAR, CLEAR | (1 << 4) | (3 << 10)]])
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[1, 0]]
    assert p["qa_values"]["flag_counts"]["clear"] == 2 and p["pixels"]["valid"] == 1


def test_without_the_cloud_shadow_rule_the_same_pixel_would_pass(tmp_path):
    # the policy, not the clear bit, decides: dropping cloud_shadow from the exclusions keeps the pixel
    files = l_files(tmp_path, [[CLEAR | (1 << 4) | (3 << 10)]])
    spec = landsat_spec(grid(1, 1, 30.0), exclude=["dilated_cloud", "cloud", "cirrus", "saturated_used_band"],
                        keep=["water", "snow", "cloud_shadow"])
    _, m, _ = make(tmp_path, spec, files)
    assert m.tolist() == [[1]]


def test_cirrus_cannot_be_named_for_landsat_4_to_7(tmp_path):
    files = l_files(tmp_path, [[CLEAR & ~(1 << 14)]])
    spec = landsat_spec(grid(1, 1, 30.0), platform="landsat-5", pid=L5_PID,
                        exclude=["dilated_cloud", "cloud", "cloud_shadow", "saturated_used_band", "cirrus"])
    code, _, p = make(tmp_path, spec, files)
    assert code == 1 and "cirrus" in errors(p) and "landsat-5" in errors(p)


def test_a_cirrus_bit_on_landsat_5_stops_as_undefined(tmp_path):
    files = l_files(tmp_path, [[(CLEAR & ~(1 << 14)) | (1 << 2)]])
    code, _, p = make(tmp_path, landsat_spec(grid(1, 1, 30.0), platform="landsat-5", pid=L5_PID), files)
    assert code == 1 and "undefined" in errors(p)


def test_only_the_bands_in_use_count_as_saturated(tmp_path):
    l5 = (CLEAR & ~(1 << 14))
    files = l_files(tmp_path, [[l5, l5, l5]], rad=[[1 << 2, 1 << 3, 0]])       # TM band 3 (red), band 4 (nir)
    spec = landsat_spec(grid(3, 1, 30.0), platform="landsat-5", pid=L5_PID, bands=("red",))
    code, m, p = make(tmp_path, spec, files)
    assert code == 0 and m.tolist() == [[0, 1, 1]]
    assert p["qa_values"]["flag_counts"]["saturated_unused_band"] == 1
    assert p["bands"] == [{"name": "red", "number": 3}]
    spec = landsat_spec(grid(3, 1, 30.0), platform="landsat-5", pid=L5_PID, bands=("red", "nir08"))
    _, m, _ = make(tmp_path, spec, files, name="both")
    assert m.tolist() == [[0, 0, 1]]


def test_the_same_band_name_is_a_different_bit_on_landsat_9(tmp_path):
    files = l_files(tmp_path, [[CLEAR, CLEAR]], rad=[[1 << 2, 1 << 3]])        # OLI band 3 (green), band 4 (red)
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0), bands=("red",)), files)
    assert code == 0 and m.tolist() == [[1, 0]] and p["bands"] == [{"name": "red", "number": 4}]


def test_dropped_pixels_and_terrain_occlusion_are_missing_observations(tmp_path):
    l7 = CLEAR & ~(1 << 14)
    files = l_files(tmp_path, [[l7, l7]], rad=[[1 << 9, 0]])
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0), platform="landsat-7", pid=L7_PID), files)
    assert code == 0 and m.tolist() == [[0, 1]] and p["pixels"]["by_category"]["missing"] == 1
    d = tmp_path / "l9"
    d.mkdir()
    files = l_files(d, [[CLEAR, CLEAR]], rad=[[1 << 11, 0]])
    code, m, p = make(d, landsat_spec(grid(2, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[0, 1]] and p["pixels"]["by_reason"] == {"terrain_occlusion": 1}


def test_qa_pixel_fill_is_missing_and_cannot_be_kept(tmp_path):
    files = l_files(tmp_path, [[1, CLEAR]])
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[0, 1]] and p["pixels"]["by_reason"] == {"fill": 1}
    code, _, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0), keep=["water", "snow", "fill"]), files, name="k")
    assert code == 1 and "fill is always excluded" in errors(p)


def test_a_reserved_confidence_stops(tmp_path):
    files = l_files(tmp_path, [[CLEAR & ~(3 << 10) | (2 << 10)]])              # cloud shadow confidence 10
    code, _, p = make(tmp_path, landsat_spec(grid(1, 1, 30.0)), files)
    assert code == 1 and "undefined" in errors(p)


def test_the_policy_may_add_a_confidence_level(tmp_path):
    files = l_files(tmp_path, [[CLEAR, CLEAR & ~(3 << 8) | (2 << 8)]])         # cloud confidence medium
    spec = landsat_spec(grid(2, 1, 30.0), exclude=["dilated_cloud", "cloud", "cloud_shadow", "cirrus",
                                                   "saturated_used_band", "cloud_confidence_medium"])
    code, m, p = make(tmp_path, spec, files)
    assert code == 0 and m.tolist() == [[1, 0]] and p["pixels"]["by_reason"] == {"cloud_confidence_medium": 1}
    _, m, _ = make(tmp_path, landsat_spec(grid(2, 1, 30.0)), files, name="default")
    assert m.tolist() == [[1, 1]]


@pytest.mark.parametrize("change,word", [
    ({"platform": "landsat-6"}, "platform"),
    ({"bands": ["coastal"]}, "coastal"),
    ({"bands": ["lwir11"]}, "temperature"),
    ({"bands": ["nir"]}, "nir"),
])
def test_an_unknown_satellite_or_band_stops(tmp_path, change, word):
    files = l_files(tmp_path, [[CLEAR & ~(1 << 14)]])
    base = landsat_spec(grid(1, 1, 30.0), platform="landsat-5", pid=L5_PID)
    base.update(change)
    code, _, p = make(tmp_path, base, files)
    assert code == 1 and word in errors(p)


def test_the_two_landsat_qa_files_must_share_the_grid(tmp_path):
    files = {"qa_pixel": tif(tmp_path / "a.tif", [[CLEAR]], dtype="uint16", res=30.0),
             "qa_radsat": tif(tmp_path / "b.tif", [[0]], dtype="uint16", res=30.0, x0=X0 + 30)}
    code, _, p = make(tmp_path, landsat_spec(grid(1, 1, 30.0)), files)
    assert code == 1 and "qa_radsat" in errors(p)


def test_auxiliary_qa_is_recorded_but_not_applied(tmp_path):
    files = l_files(tmp_path, [[CLEAR]])
    files["sr_qa_aerosol"] = tif(tmp_path / "aerosol.tif", [[0b11000010]], dtype="uint8", res=30.0)
    spec = landsat_spec(grid(1, 1, 30.0), auxiliary_qa={"sr_qa_aerosol": {"asset_id": "qa_aerosol",
                                                                          "item_id": L9_PID, "product_id": L9_PID}})
    code, m, p = make(tmp_path, spec, files)
    assert code == 0 and m.tolist() == [[1]]
    aux = p["qa_assets"]["sr_qa_aerosol"]
    assert aux["applied"] is False and aux["sha256"]
    assert p["qa_applied"] == ["qa_pixel", "qa_radsat"]
    assert set(p["qa_not_applied"]) == {"sr_qa_aerosol"}


# The same product

@pytest.mark.parametrize("where", ["qa", "target"])
def test_qa_from_another_acquisition_is_refused_even_on_the_same_grid(tmp_path, where):
    scl = tif(tmp_path / "scl.tif", [[4]])
    other = "S2B_MSIL2A_20250210T012819_N0511_R074_T54SUE_20250210T025925.SAFE"
    spec = s2_spec(grid(1, 1, 20.0))
    if where == "qa":
        spec["qa_assets"]["scl"]["product_id"] = other
    else:
        spec["target"]["product_id"] = other
    code, _, p = make(tmp_path, spec, {"scl": scl})
    assert code == 1 and "same product" in errors(p)


@pytest.mark.parametrize("change", [{"same_product_evidence": []}, {"target": {"item_id": S2_ITEM, "asset_id": "B04",
                                                                              "grid": grid(1, 1, 20.0)}}])
def test_an_unconfirmed_link_between_qa_and_image_stops(tmp_path, change):
    scl = tif(tmp_path / "scl.tif", [[4]])
    spec = s2_spec(grid(1, 1, 20.0))
    spec.update(change)
    code, _, p = make(tmp_path, spec, {"scl": scl})
    assert code == 1 and ("evidence" in errors(p) or "product_id" in errors(p))


# Accounting, AOI, missing QA, nothing valid

def aoi_file(tmp_path, x0, y0, x1, y1):
    p = tmp_path / "aoi.geojson"
    ring = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    feature = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}
    p.write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}), encoding="utf-8")
    return p


def test_the_aoi_splits_the_pixels_and_the_accounting_holds(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 9, 4, 0], [6, 3, 4, 4]])
    aoi = aoi_file(tmp_path, X0, Y0 - 40, X0 + 40, Y0)                        # the left half (pixel centres inside)
    code, m, p = make(tmp_path, s2_spec(grid(4, 2, 20.0)), {"scl": scl}, aoi=aoi)
    assert code == 0 and m.tolist() == [[1, 0, 0, 0], [1, 0, 0, 0]]
    px = p["pixels"]
    assert px["total"] == 8 and px["outside_aoi"] == 4 and px["inside_aoi"] == 4
    assert px["valid"] == 2 and px["invalid"] == 2 and px["valid_fraction_in_aoi"] == 0.5
    assert px["by_reason"] == {"cloud_high_probability": 1, "cloud_shadow": 1}      # the 0 is outside the AOI
    assert p["aoi"]["rule"].startswith("pixel centre")


def test_an_aoi_in_another_crs_stops(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4]])
    aoi = aoi_file(tmp_path, 139, 35, 140, 36)
    code, _, p = make(tmp_path, s2_spec(grid(1, 1, 20.0)), {"scl": scl}, aoi=aoi, aoi_crs="EPSG:4326")
    assert code == 1 and "AOI" in errors(p)


def test_missing_qa_pixels_are_never_valid(tmp_path):
    files = l_files(tmp_path, [[CLEAR, CLEAR, CLEAR]])
    with rasterio.open(files["qa_pixel"], "r+") as d:
        d.write_mask(np.array([[255, 0, 255]], dtype=np.uint8))
    code, m, p = make(tmp_path, landsat_spec(grid(3, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[1, 0, 1]] and p["pixels"]["by_reason"] == {"qa_missing": 1}
    assert p["qa_values"]["missing"] == 1


def test_a_declared_nodata_of_the_qa_is_missing(tmp_path):
    files = l_files(tmp_path, [[CLEAR, CLEAR]])
    files["qa_radsat"] = tif(tmp_path / "rad.tif", [[0, 4095]], dtype="uint16", res=30.0, nodata=4095)
    code, m, p = make(tmp_path, landsat_spec(grid(2, 1, 30.0)), files)
    assert code == 0 and m.tolist() == [[1, 0]] and p["pixels"]["by_reason"] == {"qa_missing": 1}


def test_scl_nodata_0_is_counted_once(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[0, 4]], nodata=0)
    code, m, p = make(tmp_path, s2_spec(grid(2, 1, 20.0)), {"scl": scl})
    assert code == 0 and m.tolist() == [[0, 1]] and p["pixels"]["by_reason"] == {"no_data": 1}
    assert p["pixels"]["more_than_one_reason"] == 0


def test_nothing_valid_is_reported_as_not_analysable(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[9, 8, 0]])
    code, m, p = make(tmp_path, s2_spec(grid(3, 1, 20.0)), {"scl": scl})
    assert code == 0 and m.tolist() == [[0, 0, 0]]
    assert p["pixels"]["valid"] == 0 and p["pixels"]["valid_fraction_in_aoi"] == 0.0
    assert p["analysable"] is False and "no valid pixel" in p["analysable_note"]


def test_an_aoi_with_no_pixel_inside_has_no_fraction(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4]])
    aoi = aoi_file(tmp_path, X0 + 1000, Y0 - 1000, X0 + 1100, Y0 - 900)
    code, _, p = make(tmp_path, s2_spec(grid(1, 1, 20.0)), {"scl": scl}, aoi=aoi)
    assert code == 0 and p["pixels"]["inside_aoi"] == 0 and p["pixels"]["valid_fraction_in_aoi"] is None
    assert p["analysable"] is False


def test_the_provenance_records_inputs_output_and_versions(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 6]])
    code, _, p = make(tmp_path, s2_spec(grid(2, 1, 20.0)), {"scl": scl})
    assert code == 0 and p["status"] == "ok" and p["kind"] == "quality_mask" and p["schema_version"] == 1
    assert p["qa_assets"]["scl"]["sha256"] == hashlib.sha256(scl.read_bytes()).hexdigest()
    assert p["output"]["sha256"] == hashlib.sha256((tmp_path / "m.tif").read_bytes()).hexdigest()
    assert p["output"]["values"] == {"0": "excluded", "1": "kept"} and p["output"]["nodata"] is None
    assert p["grid"]["transform"] == [20.0, 0.0, X0, 0.0, -20.0, Y0]
    assert set(p["versions"]) >= {"python", "numpy", "rasterio", "gdal"}
    assert p["policy"]["always_excluded"] == ["no_data", "qa_missing", "saturated_or_defective"]


def test_the_spec_examples_pass_the_checks():
    here = Path(__file__).parent.parent / "assets"
    for name, roles in (("mask-spec-example-sentinel2.json", ("scl",)),
                        ("mask-spec-example-landsat.json", ("qa_pixel", "qa_radsat"))):
        spec = json.loads((here / name).read_text(encoding="utf-8"))
        errors, _ = q.check_spec(spec, {r: Path(f"{r}.tif") for r in roles})
        assert errors == [], (name, errors)


# Output safety

@pytest.mark.parametrize("target", ["qa", "spec", "provenance"])
def test_the_mask_may_not_overwrite_an_input(tmp_path, target):
    scl = tif(tmp_path / "scl.tif", [[4]])
    sp = tmp_path / "spec.json"
    sp.write_text(json.dumps(s2_spec(grid(1, 1, 20.0))), encoding="utf-8")
    paths = {"qa": scl, "spec": sp, "provenance": tmp_path / "p.json"}
    before = {k: v.read_bytes() for k, v in paths.items() if v.exists()}
    code = q.main(["--spec", str(sp), "--qa", f"scl={scl}", "--out", str(paths[target]),
                   "--provenance", str(tmp_path / "p.json")])
    assert code != 0 and {k: paths[k].read_bytes() for k in before} == before


def test_a_failed_commit_leaves_the_earlier_mask_and_provenance(tmp_path, monkeypatch):
    scl = tif(tmp_path / "scl.tif", [[4, 9]])
    code, _, _ = make(tmp_path, s2_spec(grid(2, 1, 20.0)), {"scl": scl})
    old = ((tmp_path / "m.tif").read_bytes(), (tmp_path / "m.json").read_bytes())
    real = os.replace

    def boom(a, b):
        if Path(b) == tmp_path / "m.tif":
            raise OSError("rename failed")
        return real(a, b)

    monkeypatch.setattr(t.os, "replace", boom)
    scl2 = tif(tmp_path / "scl2.tif", [[9, 9]])
    sp = tmp_path / "m.spec.json"
    code = q.main(["--spec", str(sp), "--qa", f"scl={scl2}", "--out", str(tmp_path / "m.tif"),
                   "--provenance", str(tmp_path / "m.json")])
    assert code == 1 and ((tmp_path / "m.tif").read_bytes(), (tmp_path / "m.json").read_bytes()) == old
    assert not list(tmp_path.glob("*.partial*"))
    assert json.loads((tmp_path / "m.failed.json").read_text(encoding="utf-8"))["status"] == "failed"


# The link to to_reflectance.py

def refl_spec(**kw):
    from test_to_reflectance import landsat_spec as ls, s2_spec as ss
    return (ls if kw.pop("landsat", False) else ss)(**kw)


def convert(tmp_path, band, spec, mask, mask_prov=None, name="r"):
    sp = tmp_path / f"{name}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    out, prov = tmp_path / f"{name}.tif", tmp_path / f"{name}.json"
    argv = [str(band), "--spec", str(sp), "--out", str(out), "--provenance", str(prov), "--mask", str(mask)]
    if mask_prov is not None:
        argv += ["--mask-provenance", str(mask_prov)]
    code = t.main(argv)
    return code, json.loads(prov.read_text(encoding="utf-8")), out


def s2_pair(tmp_path):
    scl = tif(tmp_path / "scl.tif", [[4, 9], [3, 6]])
    band = tif(tmp_path / "b04.tif", [[1500, 0, 1700, 1800], [1500, 1600, 1700, 1800],   # DN 0 at a QA-kept pixel
                                      [1500, 1600, 1700, 1800], [1500, 1600, 1700, 1800]], dtype="uint16", res=10.0)
    code, _, _ = make(tmp_path, s2_spec(grid(4, 4, 10.0)), {"scl": scl}, target=band)
    assert code == 0
    return band, tmp_path / "m.tif", tmp_path / "m.json"


def test_a_checked_quality_mask_is_recorded_as_applied(tmp_path):
    band, mask, mprov = s2_pair(tmp_path)
    code, p, out = convert(tmp_path, band, refl_spec(), mask, mprov)
    assert code == 0 and p["quality_mask_applied"] is True
    qm = p["quality_mask"]
    assert qm["valid_by_qa"] == 8 and p["pixels"]["valid"] == 7        # the DN fill inside a QA-valid pixel
    assert qm["provenance_sha256"] == hashlib.sha256(mprov.read_bytes()).hexdigest()
    assert qm["policy"]["name"] == "test" and p["pixels"]["valid"] + p["pixels"]["invalid"] == p["pixels"]["total"]


def test_a_mask_without_its_provenance_is_not_a_quality_mask(tmp_path):
    band, mask, _ = s2_pair(tmp_path)
    code, p, _ = convert(tmp_path, band, refl_spec(), mask)
    assert code == 0 and p["quality_mask_applied"] is False and p["quality_mask"] is None
    assert p["external_mask"]["applied"] is True


def test_a_provenance_without_the_mask_stops(tmp_path):
    band, _, mprov = s2_pair(tmp_path)
    sp = tmp_path / "x.spec.json"
    sp.write_text(json.dumps(refl_spec()), encoding="utf-8")
    code = t.main([str(band), "--spec", str(sp), "--out", str(tmp_path / "x.tif"), "--provenance",
                   str(tmp_path / "x.json"), "--mask-provenance", str(mprov)])
    assert code != 0 and not (tmp_path / "x.tif").exists()


def test_an_edited_mask_does_not_match_its_provenance(tmp_path):
    band, mask, mprov = s2_pair(tmp_path)
    with rasterio.open(mask, "r+") as d:
        a = d.read(1)
        a[0, 0] = 1 - a[0, 0]
        d.write(a, 1)
    code, p, out = convert(tmp_path, band, refl_spec(), mask, mprov)
    assert code == 1 and not out.exists() and "SHA-256" in " ".join(p["errors"])


@pytest.mark.parametrize("edit,word", [
    (lambda m: m.update(product_id="S2B_MSIL2A_20250210T012819_N0511_R074_T54SUE_20250210T025925.SAFE"), "product"),
    (lambda m: m.update(status="failed"), "status"),
    (lambda m: m.update(bands=[{"name": "B08", "number": 7}]), "band"),
    (lambda m: m["grid"].update(transform=[10.0, 0.0, X0 + 10, 0.0, -10.0, Y0]), "grid"),
    (lambda m: m["same_product"].update(evidence=[]), "evidence"),
    (lambda m: m.update(kind="something else"), "kind"),
])
def test_a_quality_mask_for_another_product_band_or_grid_is_refused(tmp_path, edit, word):
    band, mask, mprov = s2_pair(tmp_path)
    m = json.loads(mprov.read_text(encoding="utf-8"))
    edit(m)
    mprov.write_text(json.dumps(m), encoding="utf-8")
    code, p, out = convert(tmp_path, band, refl_spec(), mask, mprov)
    assert code == 1 and not out.exists() and word in " ".join(p["errors"])


def test_the_conversion_still_removes_fill_nodata_and_its_own_mask(tmp_path):
    band, mask, mprov = s2_pair(tmp_path)
    with rasterio.open(band, "r+") as d:
        d.write_mask(np.array([[0, 255, 255, 255]] + [[255] * 4] * 3, dtype=np.uint8))   # (0, 0) is QA-kept
    code, p, _ = convert(tmp_path, band, refl_spec(), mask, mprov)
    px = p["pixels"]
    assert code == 0 and px["internal_mask"] == 1 and px["fill"] == 1 and px["external_mask"] == 8
    assert px["valid"] == 6 and px["valid"] + px["invalid"] == px["total"] == 16
    assert p["quality_mask"]["valid_by_qa"] == 8


def test_landsat_qa_fill_and_dn_fill_are_separate_steps(tmp_path):
    # pixel 0: QA_PIXEL fill and DN 0; pixel 1: QA clear but DN 0; pixel 2: clear and a DN
    files = l_files(tmp_path, [[1, CLEAR, CLEAR]])
    band = tif(tmp_path / "red.tif", [[0, 0, 9000]], dtype="uint16", res=30.0)
    code, m, mp = make(tmp_path, landsat_spec(grid(3, 1, 30.0)), files, target=band)
    assert code == 0 and m.tolist() == [[0, 1, 1]] and mp["pixels"]["valid"] == 2
    code, p, _ = convert(tmp_path, band, refl_spec(landsat=True), tmp_path / "m.tif", tmp_path / "m.json")
    px = p["pixels"]
    assert code == 0 and p["quality_mask_applied"] is True
    assert px["fill"] == 2 and px["external_mask"] == 1 and px["more_than_one_reason"] == 1 and px["valid"] == 1
    assert p["quality_mask"]["valid_by_qa"] == 2


# Real data (GEOAI_REALDATA=1): fixed items of RS-02 and RS-03

REAL = os.environ.get("GEOAI_REALDATA") == "1"
PC = "https://planetarycomputer.microsoft.com/api/stac/v1/collections"
ES = "https://earth-search.aws.element84.com/v1/collections"
CITY = (388000, 3933000, 390000, 3935000)      # EPSG:32654, Tokyo (S2 tile 54SUE): clouds, cirrus, water
real = pytest.mark.skipif(not REAL, reason="reads Planetary Computer and Earth Search; set GEOAI_REALDATA=1")


def _json(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read())


def _token(coll):
    return "?" + _json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{coll}")["token"]


def _window(href, bounds, path):
    from rasterio.windows import from_bounds
    with rasterio.open(href) as s:
        w = from_bounds(*bounds, transform=s.transform)
        assert abs(w.col_off - round(w.col_off)) < 1e-6 and abs(w.row_off - round(w.row_off)) < 1e-6
        w = w.round_offsets().round_lengths()
        data = s.read(1, window=w)                    # a window at full resolution: never an overview
        prof = {"driver": "GTiff", "height": data.shape[0], "width": data.shape[1], "count": 1,
                "dtype": s.dtypes[0], "crs": s.crs, "transform": s.window_transform(w), "nodata": s.nodata}
    with rasterio.open(path, "w", **prof) as d:
        d.write(data, 1)
    with rasterio.open(path) as d:
        return data, t._grid(d)


def _s2_real(tmp_path, api, coll, item_id, band, scl, meta_asset, name, exclude=None, keep=None):
    it = _json(f"{api}/{coll}/items/{item_id}")
    tok = _token(coll) if api == PC else ""
    _, g = _window(it["assets"][band]["href"] + tok, CITY, tmp_path / f"{name}_band.tif")
    _window(it["assets"][scl]["href"] + tok, CITY, tmp_path / f"{name}_scl.tif")
    pid, pb = it["properties"]["s2:product_uri"], it["properties"]["s2:processing_baseline"]
    spec = s2_spec(g, provider="planetary-computer" if api == PC else "earth-search", collection=coll,
                   item_id=item_id, product_id=pid, platform=it["properties"]["platform"].lower(),
                   processing_baseline=pb, bands=[band if band.startswith("B") else "B04"],
                   qa_assets={"scl": {"asset_id": scl, "item_id": item_id, "product_id": pid}},
                   target={"item_id": item_id, "asset_id": band, "product_id": pid, "grid": g},
                   same_product_evidence=[f"{band} and {scl} are assets of the STAC item {item_id} ({api}), "
                                          f"s2:product_uri {pid}"])
    if exclude is not None:
        spec["policy"] = policy(exclude, keep, name="custom")
    meta = tmp_path / f"{name}.xml"
    with urllib.request.urlopen(it["assets"][meta_asset]["href"] + tok, timeout=60) as r:
        meta.write_bytes(r.read())
    code, m, p = make(tmp_path, spec, {"scl": tmp_path / f"{name}_scl.tif"}, name=name,
                      target=tmp_path / f"{name}_band.tif", extra=["--metadata", str(meta)])
    return code, m, p, spec, meta


@real
def test_real_sentinel2_scl_mask_and_conversion(tmp_path):
    code, m, p, spec, meta = _s2_real(tmp_path, PC, "sentinel-2-l2a", S2_ITEM, "B04", "SCL", "product-metadata", "pc")
    assert code == 0 and p["resampling"]["factor"] == 2 and p["pixels"]["total"] == 200 * 200
    counts = {int(k): v for k, v in p["qa_values"]["scl_class_counts"].items()}
    # the 2,000 m window read at 20 m (2026-12-02): {4: 33, 5: 7457, 6: 2414, 8: 2, 10: 94}, four 10 m pixels each
    assert counts == {4: 132, 5: 29828, 6: 9656, 8: 8, 10: 376}
    assert p["pixels"]["valid"] == 40000 - 8 - 376
    rs = refl_spec(provider="planetary-computer", item_id=S2_ITEM)
    code, r, _ = convert(tmp_path, tmp_path / "pc_band.tif", rs, tmp_path / "pc.tif", tmp_path / "pc.json")
    assert code == 0 and r["quality_mask_applied"] is True and r["pixels"]["valid"] == p["pixels"]["valid"]


@real
def test_real_sentinel2_original_and_reprocessed_scl_differ(tmp_path):
    # the same acquisition, 2021-02-06: Planetary Computer's original (PB 02.12) and Earth Search's Collection 1
    # (PB 05.00). The decoding is the same; the classes the processor gave are not.
    strict = (["cloud_shadow", "cloud_medium_probability", "cloud_high_probability", "thin_cirrus",
               "dark_or_cast_shadow", "unclassified"], ["water", "snow_or_ice"])
    c1, _, a, _, _ = _s2_real(tmp_path, PC, "sentinel-2-l2a", "S2A_MSIL2A_20210206T012831_R074_T54SUE_20210206T143955",
                              "B04", "SCL", "product-metadata", "orig", *strict)
    c2, _, b, _, _ = _s2_real(tmp_path, ES, "sentinel-2-c1-l2a", "S2A_T54SUE_20210206T012831_L2A", "red", "scl",
                              "product_metadata", "c1", *strict)
    assert c1 == 0 and c2 == 0
    ca = {int(k): v // 4 for k, v in a["qa_values"]["scl_class_counts"].items()}
    cb = {int(k): v // 4 for k, v in b["qa_values"]["scl_class_counts"].items()}
    assert ca == {2: 962, 3: 28, 4: 8, 5: 5956, 6: 2502, 7: 498, 8: 44, 9: 2}
    assert cb == {4: 6, 5: 7472, 6: 2522}
    assert a["processing_baseline"] == "02.12" and b["processing_baseline"] == "05.00"
    assert a["pixels"]["valid"] < b["pixels"]["valid"]
    # the original's mask is not applied to the reprocessed band, although both are on the same grid
    rs = refl_spec(provider="earth-search", collection="sentinel-2-c1-l2a", item_id="S2A_T54SUE_20210206T012831_L2A",
                   asset_id="red", band_name="B04", product_id=b["product_id"], platform="sentinel-2a",
                   processing_baseline="05.00")
    code, r, out = convert(tmp_path, tmp_path / "c1_band.tif", rs, tmp_path / "orig.tif", tmp_path / "orig.json")
    assert code == 1 and not out.exists() and "product" in " ".join(r["errors"])


def _landsat_real(tmp_path, item, platform, xy, bands, name, keep=("water", "snow"), exclude=None):
    it = _json(f"{PC}/landsat-c2-l2/items/{item}")
    tok = _token("landsat-c2-l2")
    x, y = xy
    bounds = (x, y, x + 1200, y + 1200)
    _, g = _window(it["assets"][bands[0]]["href"] + tok, bounds, tmp_path / f"{name}_band.tif")
    for a in ("qa_pixel", "qa_radsat"):
        _window(it["assets"][a]["href"] + tok, bounds, tmp_path / f"{name}_{a}.tif")
    mtl = tmp_path / f"{name}_MTL.json"
    with urllib.request.urlopen(it["assets"]["mtl.json"]["href"] + tok, timeout=60) as r:
        mtl.write_bytes(r.read())
    pid = t.parse_landsat_mtl(json.loads(mtl.read_text(encoding="utf-8")))["product_id"]
    spec = landsat_spec(g, platform=platform, pid=pid, bands=bands, keep=keep, exclude=exclude, item_id=item,
                        same_product_evidence=[f"QA_PIXEL, QA_RADSAT and {bands[0]} are assets of the STAC item "
                                               f"{item}; MTL.json names the product {pid}"])
    for role in ("qa_pixel", "qa_radsat"):
        spec["qa_assets"][role]["item_id"] = item
    spec["target"]["item_id"] = item
    files = {a: tmp_path / f"{name}_{a}.tif" for a in ("qa_pixel", "qa_radsat")}
    code, m, p = make(tmp_path, spec, files, name=name, target=tmp_path / f"{name}_band.tif",
                      extra=["--metadata", str(mtl)])
    return code, m, p, pid, mtl


@real
def test_real_landsat7_slc_off_gap_from_mask_to_reflectance(tmp_path):
    # the Hira forest window (EPSG:32653): 478 of 1,600 pixels are SLC-off fill in QA_PIXEL and in the DNs
    code, m, p, pid, mtl = _landsat_real(tmp_path, "LE07_L2SP_110036_20080527_02_T1", "landsat-7", (581865, 3901125),
                                         ("red",), "l7")
    assert code == 0 and p["pixels"]["by_reason"] == {"fill": 478} and p["pixels"]["valid"] == 1122
    rs = refl_spec(landsat=True, item_id="LE07_L2SP_110036_20080527_02_T1", product_id=pid, platform="landsat-7",
                   band_number=3, reflectance_mult=2.75e-05, reflectance_add=-0.2)
    sp = tmp_path / "r.spec.json"
    sp.write_text(json.dumps(rs), encoding="utf-8")
    code = t.main([str(tmp_path / "l7_band.tif"), "--spec", str(sp), "--metadata", str(mtl), "--out",
                   str(tmp_path / "r.tif"), "--provenance", str(tmp_path / "r.json"),
                   "--mask", str(tmp_path / "l7.tif"),
                   "--mask-provenance", str(tmp_path / "l7.json")])
    r = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    px = r["pixels"]
    assert code == 0 and r["quality_mask_applied"] is True
    assert px["fill"] == 478 and px["external_mask"] == 478 and px["more_than_one_reason"] == 478
    assert px["valid"] == 1122 and px["valid"] + px["invalid"] == px["total"] == 1600


@real
def test_real_landsat9_cloud_shadow_and_the_clear_bit(tmp_path):
    # Kyoto window: 1,569 pixels have the clear bit, but 439 carry cloud shadow (some of them also clear)
    code, m, p, _, _ = _landsat_real(tmp_path, "LC09_L2SP_110036_20240912_02_T1", "landsat-9", (569775, 3873855),
                                     ("red", "nir08", "swir16"), "kyoto")
    fc = p["qa_values"]["flag_counts"]
    assert code == 0 and fc["clear"] == 1569 and p["pixels"]["by_reason"]["cloud_shadow"] == 439
    assert p["pixels"]["valid"] == 1130


@real
def test_real_landsat9_water_is_kept_or_excluded_by_the_policy(tmp_path):
    code, m, p, _, _ = _landsat_real(tmp_path, "LC09_L2SP_110036_20240912_02_T1", "landsat-9", (597255, 3906825),
                                     ("red", "nir08"), "biwa")
    assert code == 0 and p["qa_values"]["flag_counts"]["water"] == 1600 and p["pixels"]["valid"] == 1600
    code, m, p, _, _ = _landsat_real(tmp_path, "LC09_L2SP_110036_20240912_02_T1", "landsat-9", (597255, 3906825),
                                     ("red", "nir08"), "biwa_land", keep=("snow",),
                                     exclude=["dilated_cloud", "cloud", "cloud_shadow", "cirrus",
                                              "saturated_used_band", "water"])
    assert code == 0 and p["pixels"]["valid"] == 0 and p["analysable"] is False
