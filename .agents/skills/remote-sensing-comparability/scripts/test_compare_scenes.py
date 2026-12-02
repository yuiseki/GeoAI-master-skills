"""uvx --with numpy --with rasterio --with pytest pytest -q test_compare_scenes.py"""

# Known answers for compare_scenes.py. Every scene is made by the skill's own steps on small synthetic files: DN and
# QA GeoTIFFs, quality_mask.py, then to_reflectance.py with the mask and its provenance. With GEOAI_REALDATA=1 only,
# fixed real items of Planetary Computer and Earth Search v1 go through the same steps.

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import compare_scenes as c  # noqa: E402
import test_quality_mask as tq  # noqa: E402
import test_to_reflectance as tt  # noqa: E402
import to_reflectance as t  # noqa: E402

X0, Y0 = tq.X0, tq.Y0
S2 = {
    "jan31": dict(pid="S2B_MSIL2A_20250131T012809_N0511_R074_T54SUE_20250131T050538.SAFE",
                  item="S2B_MSIL2A_20250131T012809_R074_T54SUE_20250131T050538", platform="sentinel-2b", pb="05.11",
                  tile="S2B_OPER_MSI_L2A_TL_2BPS_20250131T050538_A041284_T54SUE_N05.11",
                  sensing="2025-01-31T01:37:24.939Z", sun=(56.15, 157.33), view={3: 2.68, 7: 2.90, 8: 2.95}),
    "feb10": dict(pid="S2B_MSIL2A_20250210T012819_N0511_R074_T54SUE_20250210T025925.SAFE",
                  item="S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925", platform="sentinel-2b", pb="05.11",
                  tile="S2B_OPER_MSI_L2A_TL_2BPS_20250210T025925_A041427_T54SUE_N05.11",
                  sensing="2025-02-10T01:37:20.000Z", sun=(53.70, 154.80), view={3: 2.70, 7: 2.92, 8: 2.97}),
    "feb10_s2c": dict(pid="S2C_MSIL2A_20250215T012801_N0511_R074_T54SUE_20250215T044555.SAFE",
                      item="S2C_MSIL2A_20250215T012801_R074_T54SUE_20250215T044555", platform="sentinel-2c",
                      pb="05.11", tile="S2C_OPER_MSI_L2A_TL_2CPS_20250215T044555_A002345_T54SUE_N05.11",
                      sensing="2025-02-15T01:37:20.000Z", sun=(52.40, 153.10), view={3: 2.71, 7: 2.93, 8: 2.96}),
    "jul20": dict(pid="S2B_MSIL2A_20250720T012659_N0511_R074_T54SUE_20250720T030000.SAFE",
                  item="S2B_MSIL2A_20250720T012659_R074_T54SUE_20250720T030000", platform="sentinel-2b", pb="05.11",
                  tile="S2B_OPER_MSI_L2A_TL_2BPS_20250720T030000_A043571_T54SUE_N05.11",
                  sensing="2025-07-20T01:37:20.000Z", sun=(22.10, 118.20), view={3: 2.70, 7: 2.92, 8: 2.97}),
    "feb10_n0500": dict(pid="S2B_MSIL2A_20250210T012819_N0500_R074_T54SUE_20250610T000000.SAFE",
                        item="S2B_MSIL2A_20250210T012819_R074_T54SUE_20250610T000000", platform="sentinel-2b",
                        pb="05.00", tile="S2B_OPER_MSI_L2A_TL_2BPS_20250610T000000_A041427_T54SUE_N05.00",
                        sensing="2025-02-10T01:37:20.000Z", sun=(53.70, 154.80), view={3: 2.70, 7: 2.92, 8: 2.97}),
    "orig2021": dict(pid="S2A_MSIL2A_20210206T012831_N0212_R074_T54SUE_20210206T143955.SAFE",
                     item="S2A_MSIL2A_20210206T012831_R074_T54SUE_20210206T143955", platform="sentinel-2a", pb="02.12",
                     tile="S2A_OPER_MSI_L2A_TL_VGS2_20210206T143955_A029308_T54SUE_N02.12",
                     sensing="2021-02-06T01:37:30.000Z", sun=(55.10, 155.00), view={3: 8.10, 7: 8.30, 8: 8.40}),
    "c1_2021": dict(pid="S2A_MSIL2A_20210206T012831_N0500_R074_T54SUE_20230525T120000.SAFE",
                    item="S2A_T54SUE_20210206T012831_L2A", platform="sentinel-2a", pb="05.00",
                    tile="S2A_OPER_MSI_L2A_TL_S2RP_20230525T120000_A029308_T54SUE_N05.00",
                    sensing="2021-02-06T01:37:30.000Z", sun=(55.10, 155.00), view={3: 8.10, 7: 8.30, 8: 8.40}),
}
S2_BANDS = {"B04": 3, "B08": 7, "B8A": 8}
TOL = {"acquisition_interval_days": {"min": 1, "max": 30, "rationale": "test: a short interval"},
       "day_of_year_difference": {"max": 20, "rationale": "test: the same part of winter"},
       "sun_zenith_difference_deg": {"max": 5, "rationale": "test: similar illumination"},
       "view_angle_difference_deg": {"max": 5, "rationale": "test: near nadir"}}
ALIGN = {"method": "test: phase correlation of the NIR band on stable roofs", "measured_shift_pixels": {"x": 0.1,
         "y": -0.05}, "tolerance_pixels": 0.25, "rationale": "test", "evidence": ["test: a measured shift"]}


def s2_meta(d, info):
    (d / "MTD_MSIL2A.xml").write_text(
        f"<Level-2A_User_Product><General_Info><Product_Info><PRODUCT_START_TIME>{info['sensing']}"
        f"</PRODUCT_START_TIME><GENERATION_TIME>2025-01-01T00:00:00Z</GENERATION_TIME><PRODUCT_URI>{info['pid']}"
        f"</PRODUCT_URI><PROCESSING_LEVEL>Level-2A</PROCESSING_LEVEL><PROCESSING_BASELINE>{info['pb']}"
        "</PROCESSING_BASELINE></Product_Info></General_Info></Level-2A_User_Product>", encoding="utf-8")
    views = "".join(f'<Mean_Viewing_Incidence_Angle bandId="{b}"><ZENITH_ANGLE unit="deg">{z}</ZENITH_ANGLE>'
                    f'<AZIMUTH_ANGLE unit="deg">186.0</AZIMUTH_ANGLE></Mean_Viewing_Incidence_Angle>'
                    for b, z in info["view"].items())
    (d / "MTD_TL.xml").write_text(
        f"<Level-2A_Tile_ID><General_Info><TILE_ID>{info['tile']}</TILE_ID><SENSING_TIME>{info['sensing']}"
        "</SENSING_TIME></General_Info><Geometric_Info><Tile_Angles><Mean_Sun_Angle>"
        f"<ZENITH_ANGLE unit=\"deg\">{info['sun'][0]}</ZENITH_ANGLE><AZIMUTH_ANGLE unit=\"deg\">{info['sun'][1]}"
        f"</AZIMUTH_ANGLE></Mean_Sun_Angle><Mean_Viewing_Incidence_Angle_List>{views}"
        "</Mean_Viewing_Incidence_Angle_List></Tile_Angles></Geometric_Info></Level-2A_Tile_ID>", encoding="utf-8")


def convert(d, band_key, dn_path, spec):
    sp = d / f"{band_key}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    code = t.main([str(dn_path), "--spec", str(sp), "--out", str(d / f"{band_key}_refl.tif"), "--provenance",
                   str(d / f"{band_key}_refl.json"), "--mask", str(d / "m.tif"),
                   "--mask-provenance", str(d / "m.json")])
    assert code == 0, json.loads((d / f"{band_key}_refl.json").read_text(encoding="utf-8"))["errors"]
    return {"reflectance": str(d / f"{band_key}_refl.tif"), "provenance": str(d / f"{band_key}_refl.json"),
            "quality_mask_provenance": str(d / "m.json")}


def s2_scene(tmp_path, name, scl, red=None, nir=None, key="jan31", state="raw_dn", names=("B04", "B08"), res=10.0,
             x0=X0, y0=Y0, crs=tq.CRS, exclude=None, keep=None, policy_name="test", metadata=True):
    """A Sentinel-2 scene: DN files, an SCL on the same grid, the quality mask, and the converted bands."""
    d = tmp_path / name
    d.mkdir()
    info = S2[key]
    scl = np.atleast_2d(np.asarray(scl))
    red = np.full(scl.shape, 1500) if red is None else np.atleast_2d(np.asarray(red))
    nir = np.full(scl.shape, 3000) if nir is None else np.atleast_2d(np.asarray(nir))
    h, w = scl.shape
    g = tq.grid(w, h, res, x0=x0, y0=y0, crs=crs)
    offset_dn = 1000 if tuple(map(int, info["pb"].split("."))) >= (4, 0) else 0
    if state == "offset_applied_dn":                     # the distributor already added BOA_ADD_OFFSET
        red, nir = red - offset_dn, nir - offset_dn
    dn = {"red": tq.tif(d / "red_dn.tif", red, dtype="uint16", res=res, x0=x0, y0=y0, crs=crs),
          "nir": tq.tif(d / "nir_dn.tif", nir, dtype="uint16", res=res, x0=x0, y0=y0, crs=crs)}
    sclp = tq.tif(d / "scl.tif", scl, res=res, x0=x0, y0=y0, crs=crs)
    pol = {}
    if exclude is not None:
        pol = {"policy": tq.policy(exclude, keep, name=policy_name)}
    mspec = tq.s2_spec(g, product_id=info["pid"], item_id=info["item"], platform=info["platform"],
                       processing_baseline=info["pb"], bands=list(names),
                       qa_assets={"scl": {"asset_id": "SCL", "item_id": info["item"], "product_id": info["pid"]}},
                       target={"item_id": info["item"], "asset_id": names[0], "product_id": info["pid"], "grid": g},
                       same_product_evidence=[f"SCL and the bands are assets of the STAC item {info['item']}"], **pol)
    if exclude is None:
        mspec["policy"]["name"] = policy_name
    code, _, p = tq.make(d, mspec, {"scl": sclp}, target=dn["red"])
    assert code == 0, p["errors"]
    bands = {}
    for key_, band in zip(("red", "nir"), names):
        number = S2_BANDS[band]
        off = -offset_dn / 10000 if state == "raw_dn" else 0.0
        offsets = {t.s2_band(band): -float(offset_dn)} if offset_dn else {}
        rs = tt.s2_spec(item_id=info["item"], product_id=info["pid"], platform=info["platform"],
                        processing_baseline=info["pb"], band_name=band, band_number=number, asset_id=band,
                        radiometric_state=state, band_offsets=offsets, offset=off)
        bands[key_] = convert(d, key_, dn[key_], rs)
    scene = {"bands": bands}
    if metadata:
        s2_meta(d, info)
        scene.update(product_metadata=str(d / "MTD_MSIL2A.xml"), granule_metadata=str(d / "MTD_TL.xml"))
    return scene


L7_PID, L9_PID = "LE07_L2SP_110036_20080527_20200912_02_T1", "LC09_L2SP_110036_20240912_20240913_02_T1"
CLEAR_TM = (1 << 6) | (1 << 8) | (1 << 10) | (1 << 12)


def mtl(d, pid, platform, date, sun_elev, algorithm):
    obj = {"LANDSAT_METADATA_FILE": {
        "PRODUCT_CONTENTS": {"LANDSAT_PRODUCT_ID": pid, "PROCESSING_LEVEL": "L2SP", "COLLECTION_NUMBER": "02",
                             "COLLECTION_CATEGORY": "T1"},
        "IMAGE_ATTRIBUTES": {"SPACECRAFT_ID": platform.upper().replace("-", "_"), "DATE_ACQUIRED": date,
                             "SCENE_CENTER_TIME": "01:34:35.3419980Z", "SUN_ELEVATION": str(sun_elev),
                             "SUN_AZIMUTH": "143.7", "ROLL_ANGLE": "0.000"},
        "LEVEL2_PROCESSING_RECORD": {"DATE_PRODUCT_GENERATED": "2024-09-13T11:41:11Z",
                                     "PROCESSING_SOFTWARE_VERSION": "LPGS_16.4.0",
                                     "ALGORITHM_SOURCE_SURFACE_REFLECTANCE": algorithm}}}
    (d / "MTL.json").write_text(json.dumps(obj), encoding="utf-8")


def landsat_scene(tmp_path, name, qa, platform="landsat-9", pid=L9_PID, red=None, nir=None, date="2024-09-12",
                  algorithm="LaSRC_1.6.0"):
    d = tmp_path / name
    d.mkdir()
    qa = np.atleast_2d(np.asarray(qa))
    red = np.full(qa.shape, 9000) if red is None else np.atleast_2d(np.asarray(red))
    nir = np.full(qa.shape, 15000) if nir is None else np.atleast_2d(np.asarray(nir))
    h, w = qa.shape
    g = tq.grid(w, h, 30.0)
    dn = {"red": tq.tif(d / "red_dn.tif", red, dtype="uint16", res=30.0),
          "nir": tq.tif(d / "nir_dn.tif", nir, dtype="uint16", res=30.0)}
    files = tq.l_files(d, qa)
    code, _, p = tq.make(d, tq.landsat_spec(g, platform=platform, pid=pid, bands=("red", "nir08")), files,
                         target=dn["red"])
    assert code == 0, p["errors"]
    item = p["item_id"]
    bands = {}
    for key_, band in (("red", "red"), ("nir", "nir08")):
        rs = tt.landsat_spec(item_id=item, product_id=pid, platform=platform, band_name=band, asset_id=band,
                             band_number=t.landsat_band_number(platform, band))
        bands[key_] = convert(d, key_, dn[key_], rs)
    mtl(d, pid, platform, date, 54.07, algorithm)
    stac = {"type": "Feature", "id": item, "properties": {"datetime": f"{date}T01:34:35Z", "platform": platform,
                                                          "view:off_nadir": 0}}
    (d / "item.json").write_text(json.dumps(stac), encoding="utf-8")
    return {"bands": bands, "product_metadata": str(d / "MTL.json"), "stac_item": str(d / "item.json")}


def cmp_spec(before, after, purpose="temporal_surface_reflectance", aoi=None, alignment=True, tolerances=TOL, **kw):
    s = {"schema_version": 1, "purpose": purpose, "purpose_rationale": "test", "bands": ["red", "nir"],
         "aoi": aoi or {"whole_grid": True, "rationale": "test: the whole window"},
         "scenes": {"before": before, "after": after}, "tolerances": json.loads(json.dumps(tolerances))}
    if alignment:
        s["alignment"] = json.loads(json.dumps(ALIGN))
    s.update(kw)
    return s


def compare(tmp_path, spec, out="out"):
    sp = tmp_path / f"{out}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    code = c.main(["compare", "--spec", str(sp), "--out-dir", str(tmp_path / out)])
    rep = json.loads((tmp_path / out / "comparability.json").read_text(encoding="utf-8"),
                     parse_constant=lambda x: pytest.fail(f"non-standard JSON {x}"))
    return code, rep, tmp_path / out


def verdicts(rep):
    return {k: v["verdict"] for k, v in rep["checks"].items()}


def mask_of(out):
    p = out / "common_valid_mask.tif"
    if not p.exists():
        p = out / "common_valid_mask.diagnostic.tif"
    with rasterio.open(p) as d:
        assert d.dtypes[0] == "uint8" and d.nodata is None and d.count == 1
        return d.read(1), p


CLEAR4 = [[4, 4], [4, 4]]


def pair(tmp_path, a="jan31", b="feb10", scl_a=CLEAR4, scl_b=CLEAR4, **kw):
    return s2_scene(tmp_path, "a", scl_a, key=a, **kw), s2_scene(tmp_path, "b", scl_b, key=b, **kw)


# Known answers

def test_same_quantity_processing_and_grid_with_alignment_evidence_passes(tmp_path):
    a, b = pair(tmp_path)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    assert code == 0 and rep["overall"]["verdict"] == "pass", rep["overall"]
    assert set(verdicts(rep).values()) == {"pass"}
    assert rep["pixels"]["both_valid"] == 4 and rep["pixels"]["common_valid_fraction"] == 1.0
    m, path = mask_of(out)
    assert path.name == "common_valid_mask.tif" and m.tolist() == [[1, 1], [1, 1]]
    man = json.loads((out / "manifest_before.json").read_text(encoding="utf-8"))
    assert man["fields"]["acquisition_time"]["value"] == S2["jan31"]["sensing"]
    assert "granule metadata" in man["fields"]["sun_zenith_deg"]["source"]
    assert man["bands"]["red"]["view_zenith_deg"]["value"] == 2.68 and man["unknown"] == []
    assert man["field_conflicts"] == [] and man["fields"]["processing_level"]["value"] == "L2A"
    assert man["bands"]["red"]["native_resolution_m"] == 10 and man["bands"]["red"]["quantity"] == \
        "surface_reflectance"


def test_the_known_common_mask_counts_6_3_5_2_and_the_fractions(tmp_path):
    # inside the AOI (the middle 4 x 4 of a 6 x 4 grid): both 6, before only 3, after only 5, both invalid 2
    cells = ["both"] * 6 + ["before"] * 3 + ["after"] * 5 + ["none"] * 2
    inside_b = np.array([4 if x in ("both", "before") else 9 for x in cells]).reshape(4, 4)
    inside_a = np.array([4 if x in ("both", "after") else 9 for x in cells]).reshape(4, 4)
    edge = np.full((4, 1), 4)                                  # outside the AOI: valid in both, never counted
    scl_b, scl_a = (np.hstack([edge, x, edge]) for x in (inside_b, inside_a))
    a, b = pair(tmp_path, scl_a=scl_b, scl_b=scl_a)
    aoi = tmp_path / "aoi.geojson"
    aoi.write_text(json.dumps({"type": "Polygon", "coordinates": [[[X0 + 10, Y0], [X0 + 50, Y0], [X0 + 50, Y0 - 40],
                                                                   [X0 + 10, Y0 - 40], [X0 + 10, Y0]]]}),
                   encoding="utf-8")
    code, rep, out = compare(tmp_path, cmp_spec(a, b, aoi={"path": str(aoi), "crs": tq.CRS, "rationale": "test"}))
    px = rep["pixels"]
    assert code == 0
    assert (px["total"], px["outside_aoi"], px["inside_aoi"]) == (24, 8, 16)
    assert (px["both_valid"], px["before_only"], px["after_only"], px["both_invalid"]) == (6, 3, 5, 2)
    assert px["common_valid_fraction"] == 0.375
    assert px["before_valid_fraction"] == 0.5625 and px["after_valid_fraction"] == 0.6875
    m, _ = mask_of(out)
    assert m[:, 0].tolist() == [0] * 4 and m[:, 5].tolist() == [0] * 4 and int(m.sum()) == 6


def test_scale_and_offset_differ_but_the_reflectance_is_the_same(tmp_path):
    # one product: a raw-DN asset (offset -0.1) and an offset-applied asset (offset 0), DN smaller by 1000
    a = s2_scene(tmp_path, "a", CLEAR4, red=[[1500, 1700], [1100, 3000]])
    b = s2_scene(tmp_path, "b", CLEAR4, red=[[1500, 1700], [1100, 3000]], state="offset_applied_dn")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, purpose="distributor_equivalence"))
    assert code == 0 and rep["overall"]["verdict"] == "pass", rep["overall"]
    rad = rep["checks"]["radiometry"]
    assert rad["verdict"] == "pass" and rad["values"]["before/red"]["offset"] != rad["values"]["after/red"]["offset"]
    assert any("not a reason to refuse" in e for e in rad["evidence"])
    assert rep["checks"]["values_equal"]["values"]["red"]["max_abs"] == 0
    assert "alignment" not in rep["checks"] and "alignment" in rep["not_applicable"]


def test_equal_coefficients_do_not_make_different_values_equivalent(tmp_path):
    a = s2_scene(tmp_path, "a", CLEAR4, red=[[1500, 1700], [1100, 3000]])
    b = s2_scene(tmp_path, "b", CLEAR4, red=[[1500, 1701], [1100, 3000]])
    code, rep, out = compare(tmp_path, cmp_spec(a, b, purpose="distributor_equivalence"))
    assert code == 3 and rep["checks"]["values_equal"]["verdict"] == "fail"
    assert rep["checks"]["values_equal"]["values"]["red"]["differing_pixels"] == 1
    assert mask_of(out)[1].name == "common_valid_mask.diagnostic.tif"


def test_unharmonized_sensor_families_are_not_comparable(tmp_path):
    a = landsat_scene(tmp_path, "l7", [[CLEAR_TM] * 2] * 2, platform="landsat-7", pid=L7_PID, date="2008-05-27",
                      algorithm="LEDAPS_3.4.0")
    b = landsat_scene(tmp_path, "l9", [[tq.CLEAR] * 2] * 2)
    code, rep, out = compare(tmp_path, cmp_spec(a, b, tolerances={}))
    v = verdicts(rep)
    assert code == 3 and v["sensor"] == "fail" and v["bands"] == "fail" and v["grid"] == "pass"
    man = json.loads((out / "manifest_before.json").read_text(encoding="utf-8"))
    assert man["fields"]["sr_algorithm"]["value"] == "LEDAPS_3.4.0" and man["unknown"] == []
    assert man["fields"]["sun_zenith_deg"]["note"] == "90 - SUN_ELEVATION"
    assert rep["overall"]["verdict"] == "fail" and "harmonized" in rep["checks"]["sensor"]["reason"]


def test_sentinel2_and_landsat_are_not_comparable(tmp_path):
    a = s2_scene(tmp_path, "s2", CLEAR4)
    b = landsat_scene(tmp_path, "l9", [[tq.CLEAR] * 2] * 2)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    v = verdicts(rep)
    assert code == 3 and v["sensor"] == "fail" and v["grid"] == "fail" and v["common_valid_pixels"] == "abstain"
    assert rep["pixels"] is None and not list(out.glob("*.tif"))


def test_two_satellites_of_one_family_need_evidence(tmp_path):
    a, b = pair(tmp_path, b="feb10_s2c")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["sensor"]["verdict"] == "abstain" and rep["overall"]["verdict"] == "abstain"
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, platform_difference_evidence=["test: a cross-calibration"]),
                           out="out2")
    assert rep["checks"]["sensor"]["verdict"] == "pass"


def test_a_different_processing_baseline_alone_fails(tmp_path):
    a, b = pair(tmp_path, b="feb10_n0500")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    v = verdicts(rep)
    assert code == 3 and v["processing"] == "fail" and rep["overall"]["failed"] == ["processing"]
    assert any("SCL" in e for e in rep["checks"]["processing"]["evidence"])
    assert any("may differ in meaning" in e for e in rep["checks"]["quality_mask"]["evidence"])


def test_a_measured_processing_difference_turns_the_fail_into_abstain_not_pass(tmp_path):
    a, b = pair(tmp_path, b="feb10_n0500")
    o = s2_scene(tmp_path, "o", CLEAR4, key="feb10")
    _, measured, _ = compare(tmp_path, cmp_spec(o, b, purpose="processing_difference"), out="pd")
    assert measured["checks"]["processing"]["verdict"] == "pass"
    ev = {"report": str(tmp_path / "pd" / "comparability.json"), "rationale": "test"}
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, processing_difference_evidence=ev))
    assert rep["checks"]["processing"]["verdict"] == "abstain" and rep["overall"]["verdict"] == "abstain"


def test_one_grid_without_alignment_evidence_abstains(tmp_path):
    a, b = pair(tmp_path)
    code, rep, out = compare(tmp_path, cmp_spec(a, b, alignment=False))
    v = verdicts(rep)
    assert code == 3 and v["grid"] == "pass" and v["alignment"] == "abstain"
    assert rep["overall"] == {**rep["overall"], "verdict": "abstain", "abstained": ["alignment"]}
    m, path = mask_of(out)
    assert path.name == "common_valid_mask.diagnostic.tif" and m.sum() == 4
    mp = json.loads((out / "common_valid_mask.diagnostic.json").read_text(encoding="utf-8"))
    assert mp["use"] == "diagnostic_only"


def test_a_measured_shift_above_the_tolerance_fails(tmp_path):
    a, b = pair(tmp_path)
    al = dict(ALIGN, measured_shift_pixels={"x": 0.4, "y": 0.3})
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, alignment=False) | {"alignment": al})
    assert rep["checks"]["alignment"]["verdict"] == "fail"


def test_a_half_pixel_shifted_grid_fails_and_no_mask_is_made(tmp_path):
    a = s2_scene(tmp_path, "a", CLEAR4)
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10", x0=X0 + 5)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    assert code == 3 and rep["checks"]["grid"]["verdict"] == "fail" and "transform" in rep["checks"]["grid"]["reason"]
    assert rep["pixels"] is None and not list(out.glob("*.tif"))


def test_a_different_native_resolution_fails(tmp_path):
    a = s2_scene(tmp_path, "a", CLEAR4)
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10", names=("B04", "B8A"))
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    v = verdicts(rep)
    assert v["native_resolution"] == "fail" and v["bands"] == "fail"


def test_a_band_on_a_grid_finer_than_its_native_resolution_abstains(tmp_path):
    a, b = pair(tmp_path, names=("B04", "B8A"))
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    nr = rep["checks"]["native_resolution"]
    assert nr["verdict"] == "abstain" and "no recorded resampling" in nr["reason"]


def test_a_different_season_and_sun_fail(tmp_path):
    a, b = pair(tmp_path, b="jul20")
    tol = dict(TOL, acquisition_interval_days={"min": 1, "max": 365, "rationale": "test"})
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, tolerances=tol))
    v = verdicts(rep)
    assert v["season"] == "fail" and v["sun_angles"] == "fail" and v["acquisition_time"] == "pass"
    assert rep["checks"]["season"]["values"]["day_of_year_difference"] == 170


def test_the_same_month_is_not_a_season_rule(tmp_path):
    # 2025-01-31 and 2025-02-10 lie in different months but 10 days apart; no built-in month rule decides
    a, b = pair(tmp_path)
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, tolerances={k: v for k, v in TOL.items()
                                                                 if k != "day_of_year_difference"}))
    assert rep["checks"]["season"]["verdict"] == "abstain"


def test_missing_time_and_angles_abstain_and_are_listed_as_unknown(tmp_path):
    a, b = pair(tmp_path, metadata=False)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    v = verdicts(rep)
    assert all(v[k] == "abstain" for k in ("acquisition_time", "season", "sun_angles", "view_angles"))
    man = json.loads((out / "manifest_after.json").read_text(encoding="utf-8"))
    assert "acquisition_time" in man["unknown"] and "sun_zenith_deg" in man["unknown"]
    assert "acquisition_time" not in man["fields"]


def test_a_supplement_needs_its_source_and_fills_only_what_it_names(tmp_path):
    a, b = pair(tmp_path, metadata=False)
    for s, info in ((a, S2["jan31"]), (b, S2["feb10"])):
        s["supplement"] = {"acquisition_time": {"value": info["sensing"], "source": "test: MTD_TL.xml read by hand",
                                                "evidence": "test"}}
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["acquisition_time"]["verdict"] == "pass"
    assert rep["checks"]["sun_angles"]["verdict"] == "abstain"
    a["supplement"]["acquisition_time"].pop("evidence")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b), out="out2")
    assert code == 1 and rep["status"] == "failed"


def test_same_policy_name_with_different_rules_fails(tmp_path):
    std = (["cloud_shadow", "cloud_medium_probability", "cloud_high_probability", "thin_cirrus"],
           ["dark_or_cast_shadow", "water", "unclassified", "snow_or_ice"])
    a = s2_scene(tmp_path, "a", CLEAR4, exclude=std[0], keep=std[1], policy_name="clouds")
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10", exclude=std[0] + ["water"], keep=std[1][:1] + std[1][2:],
                 policy_name="clouds")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    qmc = rep["checks"]["quality_mask"]
    assert qmc["verdict"] == "fail" and "policy names are the same" in qmc["reason"]


def test_an_edited_reflectance_file_fails_the_provenance_check(tmp_path):
    a, b = pair(tmp_path)
    with rasterio.open(b["bands"]["red"]["reflectance"], "r+") as d:
        x = d.read(1)
        x[0, 0] = 0.5
        d.write(x, 1)
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["provenance"]["verdict"] == "fail" and "SHA-256" in rep["checks"]["provenance"]["reason"]
    assert rep["overall"]["verdict"] == "fail"


def test_an_edited_mask_provenance_fails_the_provenance_check(tmp_path):
    a, b = pair(tmp_path)
    p = Path(b["bands"]["red"]["quality_mask_provenance"])
    m = json.loads(p.read_text(encoding="utf-8"))
    m["policy"]["excluded"] = []
    p.write_text(json.dumps(m), encoding="utf-8")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["provenance"]["verdict"] == "fail"


def test_bands_of_one_scene_from_two_products_fail(tmp_path):
    a, b = pair(tmp_path)
    other = s2_scene(tmp_path, "c", CLEAR4, key="feb10_s2c")
    a["bands"]["nir"] = other["bands"]["nir"]
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["provenance"]["verdict"] == "fail" and "more than one product" in \
        rep["checks"]["provenance"]["reason"]


def test_metadata_of_another_product_fails(tmp_path):
    a, b = pair(tmp_path)
    a["granule_metadata"] = b["granule_metadata"]
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["provenance"]["verdict"] == "fail" and "granule" in rep["checks"]["provenance"]["reason"]


def test_the_granule_link_ignores_the_processing_second_but_not_the_date():
    # the PB 02.12 product of 2021-02-06 (Planetary Computer): the TILE_ID is one second after the product ID
    pid = "S2A_MSIL2A_20210206T012831_N0212_R074_T54SUE_20210206T143955.SAFE"
    tile = "S2A_OPER_MSI_L2A_TL_ESRI_20210206T143956_A029386_T54SUE_N02.12"
    assert c.granule_link(pid, tile, "2021-02-06T01:37:21.683971Z")[0] is True
    assert c.granule_link(pid, tile, "2021-02-16T01:37:21Z")[0] is False
    assert c.granule_link(pid, tile.replace("N02.12", "N05.00"), "2021-02-06T01:37:21Z")[0] is False
    assert c.granule_link(pid, tile, "2021-02-06T01:37:21Z", stac_granule_id=tile.replace("143956", "143955"))[0] \
        is False


def test_original_and_reprocessed_versions_of_one_acquisition(tmp_path):
    a = s2_scene(tmp_path, "o", CLEAR4, key="orig2021", red=[[1500, 1600], [1700, 1800]])
    b = s2_scene(tmp_path, "r", CLEAR4, key="c1_2021", red=[[2510, 2600], [2700, 2800]])     # +1000 offset, +10
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, purpose="processing_difference", alignment=False))
    v = verdicts(rep)
    assert v["acquisition_identity"] == "pass" and v["processing"] == "pass" and v["alignment"] == "abstain"
    d = rep["measurements"]["processing_difference"]["per_band"]["red"]
    assert d["n"] == 4 and abs(d["mean"] - 0.00025) < 1e-6 and abs(d["max_abs"] - 0.001) < 1e-6
    code, rep, _ = compare(tmp_path, cmp_spec(a, b), out="as_time")
    assert rep["checks"]["acquisition_identity"]["verdict"] == "fail" and rep["checks"]["processing"]["verdict"] == \
        "fail"


def test_equal_valid_fractions_need_not_overlap(tmp_path):
    a, b = pair(tmp_path, scl_a=[[4, 9], [4, 9]], scl_b=[[9, 4], [9, 4]])
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    px = rep["pixels"]
    assert px["before_valid_fraction"] == px["after_valid_fraction"] == 0.5
    assert px["both_valid"] == 0 and rep["analysable"] is False
    assert rep["checks"]["common_valid_pixels"]["verdict"] == "fail" and rep["overall"]["verdict"] == "fail"
    m, path = mask_of(out)
    assert path.name.endswith("diagnostic.tif") and m.sum() == 0


def test_partial_overlap_of_equal_fractions(tmp_path):
    a, b = pair(tmp_path, scl_a=[[4, 4], [9, 9]], scl_b=[[4, 9], [4, 9]])
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    px = rep["pixels"]
    assert px["before_valid_fraction"] == px["after_valid_fraction"] == 0.5 and px["common_valid_fraction"] == 0.25


def test_a_missing_band_pixel_makes_the_scene_invalid_there(tmp_path):
    a = s2_scene(tmp_path, "a", CLEAR4, nir=[[3000, 0], [3000, 3000]])          # NIR fill at (0, 1)
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10")
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    px = rep["pixels"]
    assert px["after_only"] == 1 and px["both_valid"] == 3
    assert px["band_invalid_in_aoi"]["before"] == {"red": 0, "nir": 1}
    assert mask_of(out)[0].tolist() == [[1, 0], [1, 1]]


def test_the_final_valid_pixels_come_from_the_reflectance_not_the_qa_mask(tmp_path):
    a = s2_scene(tmp_path, "a", CLEAR4, red=[[0, 1500], [1500, 1500]])          # DN fill where the QA keeps
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10")
    qa = json.loads(Path(a["bands"]["red"]["quality_mask_provenance"]).read_text(encoding="utf-8"))
    assert qa["pixels"]["valid"] == 4
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["pixels"]["both_valid"] == 3 and rep["pixels"]["after_only"] == 1


def test_a_quality_mask_that_was_not_applied_fails(tmp_path):
    a, b = pair(tmp_path)
    b["bands"]["red"].pop("quality_mask_provenance")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["checks"]["quality_mask"]["verdict"] == "fail"


def test_no_common_valid_pixel_is_not_analysable(tmp_path):
    a, b = pair(tmp_path, scl_b=[[9, 9], [9, 9]])
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    assert rep["analysable"] is False and rep["checks"]["common_valid_pixels"]["verdict"] == "fail"


def test_a_purpose_criterion_on_the_common_fraction(tmp_path):
    a, b = pair(tmp_path, scl_b=[[4, 9], [9, 9]])
    crit = {"value": 0.5, "rationale": "test: the purpose needs half of the AOI"}
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, minimum_common_valid_fraction=crit))
    assert rep["checks"]["common_valid_pixels"]["verdict"] == "fail"
    code, rep, _ = compare(tmp_path, cmp_spec(a, b), out="o2")
    assert rep["checks"]["common_valid_pixels"]["verdict"] == "pass"


def test_before_must_be_earlier_than_after(tmp_path):
    a, b = pair(tmp_path)
    code, rep, _ = compare(tmp_path, cmp_spec(b, a))
    assert rep["checks"]["acquisition_time"]["verdict"] == "fail"


# The verdict rule

@pytest.mark.parametrize("vs,want", [
    (["pass", "pass"], "pass"), (["pass", "abstain"], "abstain"), (["fail", "abstain"], "fail"),
    (["abstain", "abstain"], "abstain"), (["pass", "fail"], "fail")])
def test_the_overall_verdict_is_not_a_score(vs, want):
    req = c.REQUIRED["distributor_equivalence"]
    checks = {k: c.check("pass", "x") for k in req}
    checks[req[0]], checks[req[1]] = (c.check(v, "x") for v in vs)
    assert c.overall(checks, "distributor_equivalence")["verdict"] == want


def test_a_missing_required_check_stops():
    with pytest.raises(c.CompareError):
        c.overall({}, "temporal_surface_reflectance")


# Refusals and the binding of the outputs

def test_no_purpose_stops(tmp_path):
    a, b = pair(tmp_path)
    s = cmp_spec(a, b)
    s.pop("purpose")
    code, rep, out = compare(tmp_path, s)
    assert code == 1 and rep["status"] == "failed" and "purpose" in " ".join(rep["errors"])
    assert not list(out.glob("*.tif")) and not (out / "manifest_before.json").exists()


def test_an_unstated_aoi_stops(tmp_path):
    a, b = pair(tmp_path)
    s = cmp_spec(a, b)
    s.pop("aoi")
    code, rep, _ = compare(tmp_path, s)
    assert code == 1 and "aoi" in " ".join(rep["errors"])


def test_earlier_outputs_are_not_overwritten(tmp_path):
    a, b = pair(tmp_path)
    compare(tmp_path, cmp_spec(a, b))
    before = (tmp_path / "out" / "comparability.json").read_bytes()
    sp = tmp_path / "again.json"
    sp.write_text(json.dumps(cmp_spec(a, b)), encoding="utf-8")
    assert c.main(["compare", "--spec", str(sp), "--out-dir", str(tmp_path / "out")]) == 1
    assert (tmp_path / "out" / "comparability.json").read_bytes() == before


def test_an_input_named_like_an_output_is_refused_and_kept(tmp_path):
    a, b = pair(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    item = out / "comparability.json"
    item.write_text(json.dumps({"id": S2["jan31"]["item"], "properties": {}}), encoding="utf-8")
    a["stac_item"] = str(item)
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps(cmp_spec(a, b)), encoding="utf-8")
    kept = item.read_bytes()
    assert c.main(["compare", "--spec", str(sp), "--out-dir", str(out)]) == 1
    assert item.read_bytes() == kept and not list(out.glob("*.tif"))


def test_the_mask_is_bound_to_its_inputs_and_to_a_passing_report(tmp_path):
    a, b = pair(tmp_path)
    code, rep, out = compare(tmp_path, cmp_spec(a, b))
    files = [a["bands"][k]["reflectance"] for k in ("red", "nir")] + [b["bands"][k]["reflectance"] for k in
                                                                      ("red", "nir")]
    mp = out / "common_valid_mask.json"
    assert c.binding_errors(mp, files) == []
    assert c.main(["verify", "--mask-provenance", str(mp), "--reflectance", *files]) == 0
    other = s2_scene(tmp_path, "z", CLEAR4, key="feb10_s2c", nir=[[3100, 3000], [3000, 3000]])
    assert c.binding_errors(mp, files[:3] + [other["bands"]["nir"]["reflectance"]])
    assert c.binding_errors(mp, files[:3])                      # every compared file, not a subset
    assert rep["outputs"]["mask"]["sha256"] == json.loads(mp.read_text(encoding="utf-8"))["output"]["sha256"]
    assert {x["role"] for x in rep["inputs"]} >= {"before/red/reflectance", "after/nir/quality_mask_provenance",
                                                  "before/granule_metadata", "spec"}


def test_a_diagnostic_mask_does_not_verify(tmp_path):
    a, b = pair(tmp_path)
    code, rep, out = compare(tmp_path, cmp_spec(a, b, alignment=False))
    files = [s["bands"][k]["reflectance"] for s in (a, b) for k in ("red", "nir")]
    errs = c.binding_errors(out / "common_valid_mask.diagnostic.json", files)
    assert any("not for analysis" in e for e in errs)


def test_the_example_spec_in_assets_is_complete():
    s = json.loads((Path(__file__).parent.parent / "assets" / "comparison-spec-example.json").read_text(
        encoding="utf-8"))
    assert s["purpose"] in c.PURPOSES and set(s["scenes"]) == set(c.SCENES)
    assert all(v.get("rationale") for v in s["tolerances"].values())
    assert all(set(sc["bands"]) == set(s["bands"]) for sc in s["scenes"].values())



@pytest.mark.parametrize("crs, x0, y0, word", [("EPSG:4326", 100.0, 40.0, "geographic"),
                                               ("EPSG:2229", X0, Y0, "foot")])
def test_a_grid_in_degrees_or_feet_fails_the_native_resolution(tmp_path, crs, x0, y0, word):
    # 10 units per pixel equals B04's native 10 m in number only; the check must not pass it
    a = s2_scene(tmp_path, "a", CLEAR4, x0=x0, y0=y0, crs=crs)
    b = s2_scene(tmp_path, "b", CLEAR4, key="feb10", x0=x0, y0=y0, crs=crs)
    code, rep, _ = compare(tmp_path, cmp_spec(a, b))
    nr = rep["checks"]["native_resolution"]
    assert nr["verdict"] == "fail" and word in nr["reason"] and rep["overall"]["verdict"] == "fail"


@pytest.mark.parametrize("crs, word", [("EPSG:4326", "geographic"), ("EPSG:2229", "foot"), (None, "no CRS"),
                                       ("unknown_unit", "unknown"), ("EPSG:32654", None)])
def test_the_metre_crs_check(crs, word):
    if crs == "unknown_unit":                         # a projected CRS whose linear unit is not named (factor 1)
        from rasterio.crs import CRS
        crs = CRS.from_wkt(CRS.from_epsg(32654).to_wkt().replace('UNIT["metre",1', 'UNIT["unknown",1'))
    errs = c.metre_crs_errors(crs)
    assert (errs == []) if word is None else (len(errs) == 1 and word in errs[0])

# Real data (GEOAI_REALDATA=1): fixed items of RS-02 to RS-05

REAL = os.environ.get("GEOAI_REALDATA") == "1"
real = pytest.mark.skipif(not REAL, reason="reads Planetary Computer and Earth Search; set GEOAI_REALDATA=1")
REAL_TOL = {"acquisition_interval_days": {"min": 1, "max": 40, "rationale": "winter scenes of one season"},
            "day_of_year_difference": {"max": 30, "rationale": "the same winter, before the spring green-up"},
            "sun_zenith_difference_deg": {"max": 6, "rationale": "winter sun near 55 degrees; a few degrees"},
            "view_angle_difference_deg": {"max": 2, "rationale": "the same relative orbit"}}


def _s2_real_scene(tmp_path, api, coll, item_id, names, scl, meta_assets, name, bounds=tq.CITY):
    it = tq._json(f"{api}/{coll}/items/{item_id}")
    tok = tq._token(coll) if api == tq.PC else ""
    d = tmp_path / name
    d.mkdir()
    (d / "item.json").write_text(json.dumps(it), encoding="utf-8")
    dn = {}
    for key, asset in zip(("red", "nir"), names):
        _, g = tq._window(it["assets"][asset]["href"] + tok, bounds, d / f"{key}_dn.tif")
        dn[key] = d / f"{key}_dn.tif"
    tq._window(it["assets"][scl]["href"] + tok, bounds, d / "scl.tif")
    for role, asset in zip(("product", "granule"), meta_assets):
        with tq.urllib.request.urlopen(it["assets"][asset]["href"] + tok, timeout=60) as r:
            (d / f"{role}.xml").write_bytes(r.read())
    pid, pb = it["properties"]["s2:product_uri"], it["properties"]["s2:processing_baseline"]
    platform = it["properties"]["platform"].lower()
    s2names = ["B04", "B08"]
    mspec = tq.s2_spec(g, provider="planetary-computer" if api == tq.PC else "earth-search", collection=coll,
                       item_id=item_id, product_id=pid, platform=platform, processing_baseline=pb, bands=s2names,
                       qa_assets={"scl": {"asset_id": scl, "item_id": item_id, "product_id": pid}},
                       target={"item_id": item_id, "asset_id": names[0], "product_id": pid, "grid": g},
                       same_product_evidence=[f"{names} and {scl} are assets of the STAC item {item_id} ({api}), "
                                              f"s2:product_uri {pid}"])
    code, _, p = tq.make(d, mspec, {"scl": d / "scl.tif"}, target=dn["red"], extra=["--metadata",
                                                                                    str(d / "product.xml")])
    assert code == 0, p["errors"]
    meta = t.parse_s2_metadata((d / "product.xml").read_bytes())
    bands = {}
    for key, asset, band in zip(("red", "nir"), names, s2names):
        off = meta["band_offsets"].get(t.s2_band(band), 0.0)
        rs = tt.s2_spec(provider=mspec["provider"], collection=coll, item_id=item_id, product_id=pid, platform=platform,
                        processing_baseline=pb, band_name=band, band_number=S2_BANDS[band], asset_id=asset,
                        band_offsets={t.s2_band(band): off} if off else {}, offset=off / 10000,
                        quantification_value=meta["quantification_value"])
        sp = d / f"{key}.spec.json"
        sp.write_text(json.dumps(rs), encoding="utf-8")
        code = t.main([str(dn[key]), "--spec", str(sp), "--metadata", str(d / "product.xml"), "--out",
                       str(d / f"{key}_refl.tif"), "--provenance", str(d / f"{key}_refl.json"), "--mask",
                       str(d / "m.tif"), "--mask-provenance", str(d / "m.json")])
        assert code == 0, json.loads((d / f"{key}_refl.json").read_text(encoding="utf-8"))["errors"]
        bands[key] = {"reflectance": str(d / f"{key}_refl.tif"), "provenance": str(d / f"{key}_refl.json"),
                      "quality_mask_provenance": str(d / "m.json")}
    return {"bands": bands, "product_metadata": str(d / "product.xml"), "granule_metadata": str(d / "granule.xml"),
            "stac_item": str(d / "item.json")}


PC_META, ES_META = ("product-metadata", "granule-metadata"), ("product_metadata", "granule_metadata")


def _report(rep):
    """What the real-data run found, printed for the record (pytest -s)."""
    print(json.dumps({"purpose": rep["purpose"], "overall": rep["overall"]["verdict"], "checks": verdicts(rep),
                      "pixels": {k: (rep["pixels"] or {}).get(k) for k in (
                          "inside_aoi", "both_valid", "before_only", "after_only", "both_invalid",
                          "before_valid_fraction", "after_valid_fraction", "common_valid_fraction")},
                      "measurements": rep["measurements"]}, indent=1))


@real
def test_real_one_product_from_planetary_computer_and_earth_search_is_equivalent(tmp_path):
    a = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", PC_META, "pc")
    b = _s2_real_scene(tmp_path, tq.ES, "sentinel-2-c1-l2a", "S2B_T54SUE_20250131T013157_L2A", ("red", "nir"), "scl",
                       ES_META, "es")
    code, rep, out = compare(tmp_path, cmp_spec(a, b, purpose="distributor_equivalence", alignment=False))
    _report(rep)
    assert code == 0 and rep["overall"]["verdict"] == "pass"
    assert rep["pixels"]["both_valid"] == 39616 and rep["checks"]["values_equal"]["values"]["red"]["max_abs"] == 0
    ma, mb = (json.loads((out / f"manifest_{r}.json").read_text(encoding="utf-8")) for r in c.SCENES)
    assert ma["fields"]["stac_datetime"]["value"] != mb["fields"]["stac_datetime"]["value"]   # distributor-defined
    assert ma["fields"]["acquisition_time"]["value"] == mb["fields"]["acquisition_time"]["value"]


@real
def test_real_original_and_reprocessed_versions_measure_the_processing(tmp_path):
    a = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", "S2A_MSIL2A_20210206T012831_R074_T54SUE_20210206T143955",
                       ("B04", "B08"), "SCL", PC_META, "orig")
    b = _s2_real_scene(tmp_path, tq.ES, "sentinel-2-c1-l2a", "S2A_T54SUE_20210206T012831_L2A", ("red", "nir"), "scl",
                       ES_META, "c1")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, purpose="processing_difference", alignment=False))
    _report(rep)
    v = verdicts(rep)
    assert v["processing"] == "pass" and v["acquisition_identity"] == "pass" and v["alignment"] == "abstain"
    assert rep["overall"]["verdict"] == "abstain"
    # the clouds and shadows of the original that the reprocessing does not have (RS-05: 296 pixels)
    px = rep["pixels"]
    assert (px["both_valid"], px["before_only"], px["after_only"]) == (39704, 0, 296)
    assert rep["measurements"]["processing_difference"]["per_band"]["red"]["n"] == 39704
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, tolerances=REAL_TOL), out="as_time")
    assert rep["checks"]["processing"]["verdict"] == "fail" and rep["overall"]["verdict"] == "fail"


@real
def test_real_two_dates_of_one_sensor_and_processing(tmp_path):
    a = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", PC_META, "jan31")
    b = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925",
                       ("B04", "B08"), "SCL", PC_META, "feb10")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, alignment=False, tolerances=REAL_TOL))
    _report(rep)
    v = verdicts(rep)
    assert all(v[k] == "pass" for k in ("provenance", "radiometry", "bands", "sensor", "processing", "grid",
                                        "native_resolution", "quality_mask", "acquisition_time", "season",
                                        "sun_angles", "view_angles", "common_valid_pixels"))
    assert v["alignment"] == "abstain" and rep["overall"]["verdict"] == "abstain"
    assert rep["pixels"]["both_valid"] == 39220


@real
def test_real_clouds_reduce_the_common_valid_pixels(tmp_path):
    a = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", "S2B_MSIL2A_20250121T012859_R074_T54SUE_20250121T080743",
                       ("B04", "B08"), "SCL", PC_META, "jan21")
    b = _s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", PC_META, "jan31")
    code, rep, _ = compare(tmp_path, cmp_spec(a, b, alignment=False, tolerances=REAL_TOL))
    _report(rep)
    px = rep["pixels"]
    assert (px["both_valid"], px["before_only"], px["after_only"], px["both_invalid"]) == (5120, 40, 34496, 344)
    assert rep["overall"]["abstained"] == ["alignment"]
    assert px["both_valid"] + px["before_only"] + px["after_only"] + px["both_invalid"] == px["inside_aoi"] == 40000


@real
def test_real_landsat7_and_landsat9_are_not_compared_unharmonized(tmp_path):
    out = {}
    for name, item, platform in (("l7", "LE07_L2SP_110036_20080527_02_T1", "landsat-7"),
                                 ("l9", "LC09_L2SP_110036_20240912_02_T1", "landsat-9")):
        code, _, p, pid, mtlp = tq._landsat_real(tmp_path, item, platform, (569775, 3873855), ("red", "nir08"), name)
        assert code == 0
        it = tq._json(f"{tq.PC}/landsat-c2-l2/items/{item}")
        tok = tq._token("landsat-c2-l2")
        tq._window(it["assets"]["nir08"]["href"] + tok, (569775, 3873855, 569775 + 1200, 3873855 + 1200),
                   tmp_path / f"{name}_nir_dn.tif")
        (tmp_path / f"{name}_item.json").write_text(json.dumps(it), encoding="utf-8")
        bands = {}
        for key, band, dn in (("red", "red", tmp_path / f"{name}_band.tif"), ("nir", "nir08",
                                                                               tmp_path / f"{name}_nir_dn.tif")):
            rs = tt.landsat_spec(item_id=item, product_id=pid, platform=platform, band_name=band, asset_id=band,
                                 band_number=t.landsat_band_number(platform, band))
            sp = tmp_path / f"{name}_{key}.spec.json"
            sp.write_text(json.dumps(rs), encoding="utf-8")
            code = t.main([str(dn), "--spec", str(sp), "--metadata", str(mtlp), "--out",
                           str(tmp_path / f"{name}_{key}_refl.tif"), "--provenance",
                           str(tmp_path / f"{name}_{key}_refl.json"), "--mask", str(tmp_path / f"{name}.tif"),
                           "--mask-provenance", str(tmp_path / f"{name}.json")])
            assert code == 0
            bands[key] = {"reflectance": str(tmp_path / f"{name}_{key}_refl.tif"),
                          "provenance": str(tmp_path / f"{name}_{key}_refl.json"),
                          "quality_mask_provenance": str(tmp_path / f"{name}.json")}
        out[name] = {"bands": bands, "product_metadata": str(mtlp), "stac_item": str(tmp_path / f"{name}_item.json")}
    tol = dict(REAL_TOL, acquisition_interval_days={"min": 1, "max": 10000, "rationale": "a long series"})
    code, rep, _ = compare(tmp_path, cmp_spec(out["l7"], out["l9"], tolerances=tol, alignment=False))
    _report(rep)
    v = verdicts(rep)
    assert v["sensor"] == "fail" and v["bands"] == "fail" and v["grid"] == "pass" and rep["overall"]["verdict"] == \
        "fail"
    assert rep["checks"]["processing"]["values"]["before"]["sr_algorithm"].startswith("LEDAPS")
    assert json.loads((tmp_path / "out" / "manifest_before.json").read_text(encoding="utf-8"))["unknown"] == []
    px = rep["pixels"]
    assert (px["both_valid"], px["before_only"], px["after_only"], px["both_invalid"]) == (874, 363, 256, 107)
