"""Audit whether two optical acquisitions, converted to surface reflectance (to_reflectance.py) with quality masks
(quality_mask.py), may be compared, and write a manifest per acquisition, a check report and a common valid-pixel mask.

    uvx --with numpy --with rasterio python compare_scenes.py compare --spec COMPARISON.json --out-dir DIR
    uvx --with numpy --with rasterio python compare_scenes.py verify --mask-provenance DIR/common_valid_mask.json \
        --reflectance A_red.tif A_nir.tif B_red.tif B_nir.tif

The spec (JSON, schema_version 1; assets/comparison-spec-example.json) names the purpose, the bands, the AOI, the two
scenes (before and after), the analyst's tolerances with their rationale, and evidence (alignment, satellite units,
processing). Each scene lists, per band, the reflectance GeoTIFF, its conversion provenance and the provenance of its
quality mask, and optionally the product metadata (MTD_MSIL2A.xml or MTL.json), the Sentinel-2 granule metadata
(MTD_TL.xml), the STAC item (JSON) and a supplement of fields with their sources. Relative paths are read from the
spec's directory.

Purposes (the run stops when none is given):
- distributor_equivalence: one original product from two distributors or assets; are the reflectances equal?
- processing_difference: one acquisition processed by two versions (the original and a reprocessing); how large is
  the difference the processing makes? It is not a change of the ground.
- temporal_surface_reflectance: two acquisitions at different times; may the reflectances be compared pixel by pixel?

Each check returns pass (there is evidence that the condition holds), fail (the condition is violated) or abstain
(the information or the verification is missing), with the reason, the evidence and the compared values. The overall
verdict is pass only when every check required by the purpose passes; otherwise fail when any fails, else abstain.
There is no score. Checks: provenance (SHA-256 of every file against its provenance, status, one product per scene,
metadata of the same product), radiometry (surface reflectance, converted, lossless; different scale or offset of
the stored values is not a reason to refuse, equal ones are not a reason to accept), bands, sensor (different sensor
families are never comparable here: no harmonization; different satellites of one family need evidence), processing
(processing baseline, Landsat collection, level and surface reflectance algorithm), acquisition_identity (the same
product, the same acquisition, or different acquisitions, as the purpose needs), grid (CRS, transform, size, pixel
size, extent), native_resolution (the CRS must be projected in metres), alignment (evidence that the images line up;
one grid is not that evidence; the script does not measure shifts), acquisition_time, season, sun_angles,
view_angles (against the analyst's tolerances; there are no built-in windows or thresholds), quality_mask (the flags
actually excluded, the QA used, the resampling and the AOI, not the policy name), common_valid_pixels and, for
equivalence, values_equal.

The common valid-pixel mask uses the final valid pixels after the conversion (finite reflectance in every band of a
scene), not the quality mask alone. Inside the AOI every pixel is valid in both, valid before only, valid after only
or invalid in both; outside the AOI is counted apart: total = outside + inside, inside = the four classes. The mask is
uint8 (1 keep, 0 drop, no NoData) on the common grid. It is written as common_valid_mask.tif only when the overall
verdict is pass and a common valid pixel exists; otherwise as common_valid_mask.diagnostic.tif, which is not for
analysis. The report records the SHA-256 of every input and output; the mask provenance records the report's; verify
checks that a mask belongs to the given reflectance files and to a passing report.

Outputs in DIR (which must not hold earlier outputs): manifest_before.json, manifest_after.json, comparability.json,
the mask and its provenance. Exit status 0 when the verdict is pass, 3 when the report was written and the verdict is
fail or abstain, 1 on a refusal (invalid spec or inputs; comparability.json then has status failed). A directory that
already holds any output name (an earlier run, or an input named like an output) is refused before anything is
written.
"""
import argparse
import datetime
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quality_mask as qm  # noqa: E402
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 1
SCENES = ("before", "after")
VERDICTS = ("pass", "fail", "abstain")
PURPOSES = {
    "distributor_equivalence": "one original product from two distributors or assets: are the reflectances equal?",
    "processing_difference": "one acquisition processed by two processing versions: how large is the difference "
                             "the processing makes? Not a change of the ground",
    "temporal_surface_reflectance": "two acquisitions at different times: may their surface reflectances be "
                                    "compared pixel by pixel?",
}
COMMON = ["provenance", "radiometry", "bands", "sensor", "processing", "acquisition_identity", "grid",
          "native_resolution", "quality_mask", "common_valid_pixels"]
REQUIRED = {
    "distributor_equivalence": COMMON + ["values_equal"],
    "processing_difference": COMMON + ["alignment"],
    "temporal_surface_reflectance": COMMON + ["alignment", "acquisition_time", "season", "sun_angles",
                                              "view_angles"],
}
NOT_APPLICABLE = {
    "distributor_equivalence": {
        "alignment": "one product on one grid; values_equal tests the pixels themselves",
        "acquisition_time": "one product: one acquisition", "season": "one product: one acquisition",
        "sun_angles": "one product: one acquisition", "view_angles": "one product: one acquisition"},
    "processing_difference": {
        "acquisition_time": "one acquisition", "season": "one acquisition", "sun_angles": "one acquisition",
        "view_angles": "one acquisition", "values_equal": "the values are expected to differ; see measurements"},
    "temporal_surface_reflectance": {
        "values_equal": "the values may differ; the difference is the later change analysis, not computed here"},
}
SENSOR_FAMILY = {"sentinel-2a": "msi", "sentinel-2b": "msi", "sentinel-2c": "msi", "sentinel-2d": "msi",
                 "landsat-4": "tm", "landsat-5": "tm", "landsat-7": "etm+", "landsat-8": "oli", "landsat-9": "oli"}
S2_NATIVE_M = {"B1": 60, "B2": 10, "B3": 10, "B4": 10, "B5": 20, "B6": 20, "B7": 20, "B8": 10, "B8A": 20, "B9": 60,
               "B11": 20, "B12": 20}
LANDSAT_NATIVE_M = 30
CONVERTED_STATES = ("raw_dn", "offset_applied_dn", "reflectance")
SURFACE_LEVELS = ("L2A", "L2SP", "L2SR")
ANALYSIS = ("common_valid_mask.tif", "common_valid_mask.json")
DIAGNOSTIC = ("common_valid_mask.diagnostic.tif", "common_valid_mask.diagnostic.json")
OUTPUT_NAMES = ("manifest_before.json", "manifest_after.json", "comparability.json") + ANALYSIS + DIAGNOSTIC
STRIP = 512
ANGLE_TOL = 1e-6


METRE_NAMES = ("metre", "meter", "m")


def metre_crs_errors(crs):
    """Reasons the CRS of a file is not a projected CRS in metres (empty when it is). Native resolutions are in
    metres, so a pixel size in degrees, feet or an unknown unit cannot be compared with them."""
    from rasterio.crs import CRS
    from rasterio.errors import CRSError
    if crs is None or not str(crs):
        return ["the file has no CRS: the unit of its pixel size is unknown"]
    try:
        crs = crs if isinstance(crs, CRS) else CRS.from_user_input(crs)
    except CRSError as e:
        return [f"the CRS cannot be read ({e}): the unit of its pixel size is unknown"]
    if not crs.is_projected:
        kind = "geographic (degrees)" if crs.is_geographic else "not projected"
        return [f"the CRS {crs.to_string()[:60]} is {kind}: native resolutions in metres need a projected CRS in "
                "metres; no reprojection is done here"]
    try:
        unit, factor = crs.linear_units_factor
    except CRSError as e:
        return [f"the linear unit of the CRS is unknown ({e})"]
    if str(unit).lower() not in METRE_NAMES or abs(factor - 1.0) > 1e-12:
        return [f"the CRS unit is {unit!r} ({factor} m), not the metre: the pixel size is not in metres"]
    return []


class CompareError(tr.SpecError):
    pass


def check(verdict, reason, evidence=None, values=None):
    if verdict not in VERDICTS:
        raise ValueError(f"verdict {verdict!r} is not one of {VERDICTS}")
    return {"verdict": verdict, "reason": reason, "evidence": list(evidence or []), "values": values or {}}


def overall(checks, purpose):
    """pass only when every required check passes; fail when any fails; else abstain. No averaging."""
    required = REQUIRED[purpose]
    missing = [k for k in required if k not in checks]
    if missing:
        raise CompareError([f"required checks were not run: {missing}"])
    failed = [k for k in required if checks[k]["verdict"] == "fail"]
    abstained = [k for k in required if checks[k]["verdict"] == "abstain"]
    verdict = "fail" if failed else "abstain" if abstained else "pass"
    return {"verdict": verdict, "required": list(required), "failed": failed, "abstained": abstained,
            "rule": "pass only when every required check passes; fail when any fails, else abstain; no score"}


# Reading the inputs into a manifest per scene

def _text(path):
    return Path(path).read_text(encoding="utf-8")


def _file(path):
    return {"path": str(path), "sha256": tr._sha256(path)}


def _time(value):
    """An aware datetime from ISO 8601 text (fractions beyond microseconds are cut), else None."""
    if value is None:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        t = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def parse_s2_product(xml_bytes):
    root = ET.fromstring(xml_bytes)
    want = {"PRODUCT_URI": "product_id", "PROCESSING_BASELINE": "processing_baseline",
            "GENERATION_TIME": "processing_time", "PRODUCT_START_TIME": "datatake_start",
            "PROCESSING_LEVEL": "processing_level", "SPACECRAFT_NAME": "spacecraft"}
    out = {}
    for e in root.iter():
        tag = tr._local(e.tag)
        if tag in want and want[tag] not in out:
            out[want[tag]] = (e.text or "").strip()
    if out.get("processing_level") == "Level-2A":
        out["processing_level"] = "L2A"
    return out


def parse_s2_granule(xml_bytes):
    """TILE_ID, SENSING_TIME, the mean sun angles and the mean viewing incidence angles per band_id."""
    root = ET.fromstring(xml_bytes)
    out = {"view": {}}
    for e in root.iter():
        tag = tr._local(e.tag)
        if tag == "TILE_ID" and "tile_id" not in out:
            out["tile_id"] = (e.text or "").strip()
        elif tag == "SENSING_TIME" and "acquisition_time" not in out:
            out["acquisition_time"] = (e.text or "").strip()
        elif tag == "Mean_Sun_Angle":
            for c in e:
                if tr._local(c.tag) == "ZENITH_ANGLE":
                    out["sun_zenith_deg"] = float(c.text)
                elif tr._local(c.tag) == "AZIMUTH_ANGLE":
                    out["sun_azimuth_deg"] = float(c.text)
        elif tag == "Mean_Viewing_Incidence_Angle" and e.get("bandId") is not None:
            v = {}
            for c in e:
                if tr._local(c.tag) == "ZENITH_ANGLE":
                    v["zenith"] = float(c.text)
                elif tr._local(c.tag) == "AZIMUTH_ANGLE":
                    v["azimuth"] = float(c.text)
            out["view"][int(e.get("bandId"))] = v
    return out


def parse_mtl(obj):
    m = obj["LANDSAT_METADATA_FILE"]
    pc, ia = m.get("PRODUCT_CONTENTS", {}), m.get("IMAGE_ATTRIBUTES", {})
    l2 = m.get("LEVEL2_PROCESSING_RECORD", {})
    out = {"product_id": pc.get("LANDSAT_PRODUCT_ID"), "processing_level": pc.get("PROCESSING_LEVEL"),
           "collection_number": pc.get("COLLECTION_NUMBER"), "collection_category": pc.get("COLLECTION_CATEGORY"),
           "processing_time": l2.get("DATE_PRODUCT_GENERATED"),
           "processing_software": l2.get("PROCESSING_SOFTWARE_VERSION"),
           "sr_algorithm": l2.get("ALGORITHM_SOURCE_SURFACE_REFLECTANCE"),
           "spacecraft": ia.get("SPACECRAFT_ID"), "sensor_id": ia.get("SENSOR_ID")}
    if ia.get("DATE_ACQUIRED") and ia.get("SCENE_CENTER_TIME"):
        out["acquisition_time"] = f"{ia['DATE_ACQUIRED']}T{ia['SCENE_CENTER_TIME'].strip(chr(34))}"
    if ia.get("SUN_ELEVATION") is not None:
        out["sun_zenith_deg"] = 90.0 - float(ia["SUN_ELEVATION"])
    if ia.get("SUN_AZIMUTH") is not None:
        out["sun_azimuth_deg"] = float(ia["SUN_AZIMUTH"])
    if ia.get("ROLL_ANGLE") is not None:
        out["roll_angle_deg"] = float(ia["ROLL_ANGLE"])
    return out


def acquisition_key(product_id):
    """(platform, sensing time or date, orbit or path/row, tile) from a product ID; None when it is not one."""
    pid = str(product_id)
    m = re.match(r"^(S2[A-D])_MSIL2A_(\d{8}T\d{6})_N\d{4}_R(\d{3})_T(\w{5})_\d{8}T\d{6}", pid)
    if m:
        return m.group(1), m.group(2), m.group(3), m.group(4)
    m = re.match(r"^(L[CETO]\d{2})_L2S[PR]_(\d{6})_(\d{8})_\d{8}_\d{2}_(T1|T2|RT)$", pid)
    if m:
        return m.group(1), m.group(3), m.group(2), None
    return None


def granule_link(product_id, tile_id, sensing_time, stac_granule_id=None):
    """Whether the granule metadata belongs to the product, and how that was decided. With the STAC item's granule
    ID the TILE_ID must equal it. Without it, the satellite, the tile, the processing baseline and the sensing date
    must agree; the processing time in the TILE_ID is not compared (in the PB 02.12 product of 2021-02-06 it is one
    second after the one in the product ID)."""
    if stac_granule_id:
        return tile_id == stac_granule_id, f"TILE_ID {tile_id} against the STAC item's granule ID {stac_granule_id}"
    m = re.match(r"^(S2[A-D])_MSIL2A_(\d{8})T\d{6}_N(\d{2})(\d{2})_R\d{3}_T(\w{5})_(\d{8}T\d{6})", str(product_id))
    t = re.match(r"^(S2[A-D])_\w+?_(\d{8}T\d{6})_A\d+_T(\w{5})_N(\d{2})\.(\d{2})$", str(tile_id))
    st = _time(sensing_time)
    if not (m and t and st):
        return False, f"TILE_ID {tile_id} or SENSING_TIME {sensing_time} cannot be read"
    ok = (m.group(1), m.group(5), m.group(3), m.group(4), m.group(2)) == \
        (t.group(1), t.group(3), t.group(4), t.group(5), st.strftime("%Y%m%d"))
    return ok, (f"satellite, tile, baseline and sensing date of TILE_ID {tile_id} against the product ID; "
                f"processing times {t.group(2)} (granule) and {m.group(6)} (product) not compared")


class Fields:
    """Candidate values of scene fields from several sources; the first source in priority order is used and
    disagreements are recorded."""

    def __init__(self):
        self.cand = {}

    def add(self, name, value, source, note=None):
        if value is None or value == "":
            return
        self.cand.setdefault(name, []).append({"value": value, "source": source, **({"note": note} if note else {})})

    def resolve(self):
        fields, conflicts = {}, []
        for name, cs in self.cand.items():
            fields[name] = cs[0]
            for other in cs[1:]:
                if not _same_value(name, cs[0]["value"], other["value"]):
                    conflicts.append({"field": name, "used": cs[0], "other": other})
        return fields, conflicts


def _same_value(name, a, b):
    if name.endswith("_time") or name.endswith("datetime"):
        ta, tb = _time(a), _time(b)
        return ta is not None and ta == tb
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= ANGLE_TOL
    return str(a) == str(b)


def native_resolution(platform, band_name):
    p = str(platform).lower()
    if p in tr.S2_PLATFORMS:
        try:
            return S2_NATIVE_M.get(tr.s2_band(band_name))
        except tr.SpecError:
            return None
    if p in tr.LANDSAT_SENSOR:
        return LANDSAT_NATIVE_M
    return None


def _mask_summary(mp):
    pol = mp.get("policy") or {}
    res = mp.get("resampling") or {}
    aoi = mp.get("aoi")
    return {"kind": mp.get("kind"), "status": mp.get("status"), "product_id": mp.get("product_id"),
            "processing_baseline": mp.get("processing_baseline"), "policy_name": pol.get("name"),
            "excluded": sorted(pol.get("excluded") or []), "always_excluded": sorted(pol.get("always_excluded") or []),
            "kept": sorted(pol.get("keep") or []), "qa_applied": sorted(mp.get("qa_applied") or []),
            "qa_not_applied": sorted(mp.get("qa_not_applied") or []),
            "resampling": {k: res.get(k) for k in ("applied", "method", "factor", "qa_resolution",
                                                   "target_resolution")},
            "aoi": None if not aoi else {"sha256": aoi.get("sha256"), "rule": aoi.get("rule")},
            "bands": mp.get("bands"), "grid": mp.get("grid"), "output_sha256": (mp.get("output") or {}).get("sha256"),
            "same_product_evidence": (mp.get("same_product") or {}).get("evidence")}


def build_manifest(role, scene, base, band_keys):
    """The manifest of one scene, and the reflectance paths per band. Missing files and keys stop the run."""
    import rasterio
    if not isinstance(scene, dict) or not isinstance(scene.get("bands"), dict):
        raise CompareError([f"scene {role} has no bands"])
    missing = [k for k in band_keys if k not in scene["bands"]]
    if missing:
        raise CompareError([f"scene {role} lacks the bands {missing}"])
    path = lambda p: (base / p) if p and not Path(p).is_absolute() else (Path(p) if p else None)  # noqa: E731
    bands, refl, issues = {}, {}, []
    for key in band_keys:
        b = scene["bands"][key]
        rp, pp, mpp = path(b.get("reflectance")), path(b.get("provenance")), path(b.get("quality_mask_provenance"))
        for what, p in (("reflectance", rp), ("provenance", pp)):
            if p is None or not p.is_file():
                raise CompareError([f"scene {role}, band {key}: the {what} file {p} does not exist"])
        if mpp is not None and not mpp.is_file():
            raise CompareError([f"scene {role}, band {key}: the quality mask provenance {mpp} does not exist"])
        prov = json.loads(_text(pp))
        mprov = json.loads(_text(mpp)) if mpp else None
        with rasterio.open(rp) as src:
            grid = tr._grid(src)
            crs_problems = metre_crs_errors(src.crs)
            filed = {"dtype": src.dtypes[0], "count": src.count, "nodata": None if src.nodata is None else
                     ("NaN" if isinstance(src.nodata, float) and math.isnan(src.nodata) else src.nodata),
                     "scale_tags": [src.scales[0], src.offsets[0]]}
        coef = prov.get("coefficients") or {}
        level = prov.get("product_level")
        platform = str(prov.get("platform")).lower()
        res = (abs(grid["transform"][0]), abs(grid["transform"][4]))
        qmrec = prov.get("quality_mask") or {}
        bands[key] = {
            "band_name": prov.get("band_name"), "band_number": prov.get("band_number"),
            "asset_id": prov.get("asset_id"), "platform": platform, "product_id": prov.get("product_id"),
            "item_id": prov.get("item_id"), "provider": prov.get("provider"), "api_version": prov.get("api_version"),
            "collection": prov.get("collection"), "product_level": level,
            "processing_baseline": prov.get("processing_baseline"),
            "quantity": "surface_reflectance" if level in SURFACE_LEVELS else None,
            "unit": "1 (dimensionless reflectance factor)" if level in SURFACE_LEVELS else None,
            "conversion_status": prov.get("status"), "radiometric_state": prov.get("radiometric_state"),
            "preservation_state": prov.get("preservation_state"), "scale": coef.get("scale"),
            "offset": coef.get("offset"), "formula": prov.get("formula"), "coefficient_source": coef.get("source"),
            "state_evidence": prov.get("state_evidence"),
            "native_resolution_m": native_resolution(platform, prov.get("band_name")),
            "output_resolution_m": list(res), "grid": grid, "file": filed, "crs_unit_problems": crs_problems,
            "files": {"reflectance": _file(rp), "provenance": _file(pp),
                      "quality_mask_provenance": _file(mpp) if mpp else None},
            "recorded": {"output_sha256": (prov.get("output") or {}).get("sha256"), "grid": prov.get("grid"),
                         "quality_mask_provenance_sha256": qmrec.get("provenance_sha256")},
            "quality_mask_applied": prov.get("quality_mask_applied") is True,
            "quality_mask": _mask_summary(mprov) if mprov else None,
            "pixels": {k: (prov.get("pixels") or {}).get(k) for k in ("total", "valid", "invalid")},
            "view_zenith_deg": None, "view_azimuth_deg": None}
        refl[key] = rp
    first = bands[band_keys[0]]
    platform = first["platform"]
    f = Fields()
    for key in ("processing_baseline", "product_level"):
        f.add(key if key != "product_level" else "processing_level", first[key], f"conversion provenance "
              f"({first['files']['provenance']['path']})")
    sources = {}
    s2 = platform in tr.S2_PLATFORMS
    meta = path(scene.get("product_metadata"))
    if meta is not None:
        sources["product_metadata"] = _file(meta)
        src = f"product metadata ({meta.name}, sha256 {sources['product_metadata']['sha256'][:12]})"
        if s2:
            pm = parse_s2_product(meta.read_bytes())
            if pm.get("product_id") != first["product_id"]:
                issues.append(f"the product metadata is of {pm.get('product_id')}, the bands of {first['product_id']}")
            for k in ("processing_baseline", "processing_time", "processing_level", "datatake_start", "spacecraft"):
                f.add(k, pm.get(k), src)
        else:
            mt = parse_mtl(json.loads(_text(meta)))
            if mt.get("product_id") != first["product_id"]:
                issues.append(f"the MTL is of {mt.get('product_id')}, the bands of {first['product_id']}")
            for k in ("acquisition_time", "processing_time", "processing_level", "collection_number",
                      "collection_category", "processing_software", "sr_algorithm", "spacecraft", "sensor_id",
                      "sun_zenith_deg", "sun_azimuth_deg", "roll_angle_deg"):
                f.add(k, mt.get(k), src, "90 - SUN_ELEVATION" if k == "sun_zenith_deg" else None)
    gran = path(scene.get("granule_metadata"))
    if gran is not None:
        sources["granule_metadata"] = _file(gran)
        src = f"granule metadata ({gran.name}, sha256 {sources['granule_metadata']['sha256'][:12]})"
        gm = parse_s2_granule(gran.read_bytes())
        item_path = path(scene.get("stac_item"))
        props = (json.loads(_text(item_path)).get("properties") or {}) if item_path and item_path.is_file() else {}
        ok, how = granule_link(first["product_id"], gm.get("tile_id"), gm.get("acquisition_time"),
                               props.get("s2:granule_id") or props.get("s2:tile_id"))
        sources["granule_metadata"]["link"] = how
        if not ok:
            issues.append(f"the granule metadata (TILE_ID {gm.get('tile_id')}) is not of {first['product_id']} "
                          f"({how})")
        for k in ("acquisition_time", "sun_zenith_deg", "sun_azimuth_deg", "tile_id"):
            f.add(k, gm.get(k), src)
        for key, b in bands.items():
            v = gm["view"].get(b["band_number"]) if isinstance(b["band_number"], int) else None
            if v:
                b["view_zenith_deg"] = {"value": v.get("zenith"), "source": src + f", bandId {b['band_number']}"}
                b["view_azimuth_deg"] = {"value": v.get("azimuth"), "source": src + f", bandId {b['band_number']}"}
    item = path(scene.get("stac_item"))
    if item is not None:
        sources["stac_item"] = _file(item)
        it = json.loads(_text(item))
        p = it.get("properties") or {}
        src = f"STAC item {it.get('id')} ({item.name}, sha256 {sources['stac_item']['sha256'][:12]})"
        if it.get("id") != first["item_id"]:
            issues.append(f"the STAC item is {it.get('id')}, the bands are of the item {first['item_id']}")
        if s2 and p.get("s2:product_uri") not in (None, first["product_id"]):
            issues.append(f"the STAC item names the product {p.get('s2:product_uri')}, the bands {first['product_id']}")
        f.add("stac_datetime", p.get("datetime"), src + " properties.datetime (defined by the distributor)")
        f.add("stac_created", p.get("created"), src + " properties.created (the item, not the product)")
        f.add("processing_baseline", p.get("s2:processing_baseline"), src)
        f.add("sun_zenith_deg", p.get("s2:mean_solar_zenith"), src)
        f.add("sun_azimuth_deg", p.get("s2:mean_solar_azimuth"), src)
        if p.get("view:sun_elevation") is not None:
            f.add("sun_zenith_deg", 90.0 - float(p["view:sun_elevation"]), src, "90 - view:sun_elevation")
        f.add("sun_azimuth_deg", p.get("view:sun_azimuth"), src)
        f.add("off_nadir_deg", p.get("view:off_nadir"), src)
        f.add("view_incidence_angle_deg", p.get("view:incidence_angle"), src + " (scene mean)")
        f.add("collection_number", p.get("landsat:collection_number"), src)
        f.add("collection_category", p.get("landsat:collection_category"), src)
        f.add("processing_level", p.get("landsat:correction"), src)
        f.add("cloud_cover_percent", p.get("eo:cloud_cover"), src + " (whole scene, not the AOI)")
    for name, entry in (scene.get("supplement") or {}).items():
        if not (isinstance(entry, dict) and "value" in entry and entry.get("source") and entry.get("evidence")):
            raise CompareError([f"scene {role}: the supplement {name} needs value, source and evidence"])
        if name in ("view_zenith_deg", "view_azimuth_deg") and isinstance(entry["value"], dict):
            for key, v in entry["value"].items():
                if key in bands and bands[key][name] is None:
                    bands[key][name] = {"value": v, "source": f"supplement: {entry['source']}",
                                        "evidence": entry["evidence"]}
            continue
        f.add(name, entry["value"], f"supplement: {entry['source']}", entry["evidence"])
    fields, conflicts = f.resolve()
    wanted = ["acquisition_time", "processing_time", "processing_level", "sun_zenith_deg", "sun_azimuth_deg"]
    wanted += (["processing_baseline", "tile_id"] if s2 else ["collection_number", "sr_algorithm", "off_nadir_deg"])
    unknown = sorted(k for k in wanted if k not in fields)
    unknown += sorted(f"{k}.view_zenith_deg" for k, b in bands.items() if b["view_zenith_deg"] is None and s2)
    manifest = {
        "kind": "scene_manifest", "schema_version": SCHEMA_VERSION, "scene": role,
        "identity": {k: first[k] for k in ("provider", "api_version", "collection", "item_id", "product_id")},
        "asset_ids": {k: b["asset_id"] for k, b in bands.items()},
        "platform": platform, "sensor_family": SENSOR_FAMILY.get(platform),
        "acquisition_key": acquisition_key(first["product_id"]),
        "bands": bands, "fields": fields, "field_conflicts": conflicts, "unknown": unknown,
        "metadata_sources": sources, "identity_issues": issues,
        "note": "a field is filled only from a named source; unknown fields stay unknown (no guess). Angles are "
                "means over the tile or scene, not per pixel of the AOI"}
    return manifest, refl


# The checks

def _bands(manifests):
    return [(role, key, b) for role in SCENES for key, b in manifests[role]["bands"].items()]


def check_provenance(m):
    problems, done = [], []
    for role, key, b in _bands(m):
        tag = f"{role}/{key}"
        if b["conversion_status"] != "ok":
            problems.append(f"{tag}: the conversion status is {b['conversion_status']!r}")
        if b["files"]["reflectance"]["sha256"] != b["recorded"]["output_sha256"]:
            problems.append(f"{tag}: the reflectance file's SHA-256 is not the output recorded in its provenance")
        if b["recorded"]["grid"] != b["grid"]:
            problems.append(f"{tag}: the file's grid is not the grid in its provenance")
        q = b["files"]["quality_mask_provenance"]
        if q is not None:
            if q["sha256"] != b["recorded"]["quality_mask_provenance_sha256"]:
                problems.append(f"{tag}: the quality mask provenance's SHA-256 is not the one the conversion recorded")
            s = b["quality_mask"]
            if s["status"] != "ok" or s["kind"] != "quality_mask":
                problems.append(f"{tag}: the quality mask provenance is {s['kind']!r} with status {s['status']!r}")
            if s["product_id"] != b["product_id"]:
                problems.append(f"{tag}: the quality mask is of {s['product_id']}, the band of {b['product_id']}")
        done.append(tag)
    for role in SCENES:
        ids = {(b["product_id"], b["item_id"], b["provider"], b["collection"], b["platform"])
               for b in m[role]["bands"].values()}
        if len(ids) > 1:
            problems.append(f"{role}: the bands come from more than one product or item: {sorted(ids)}")
        problems += [f"{role}: {x}" for x in m[role]["identity_issues"]]
    ev = ["SHA-256 of every reflectance file against the output in its provenance",
          "SHA-256 of every quality mask provenance against the one the conversion recorded",
          "conversion and mask status", "one product per scene", "metadata and STAC item of the same product"]
    vals = {f"{r}/{k}": {"reflectance_sha256": b["files"]["reflectance"]["sha256"],
                         "recorded_sha256": b["recorded"]["output_sha256"]} for r, k, b in _bands(m)}
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", f"every file matches its provenance ({len(done)} bands)", ev, vals)


def check_radiometry(m):
    problems, vals = [], {}
    for role, key, b in _bands(m):
        tag = f"{role}/{key}"
        vals[tag] = {k: b[k] for k in ("quantity", "unit", "radiometric_state", "preservation_state", "scale",
                                       "offset", "formula")}
        if b["quantity"] != "surface_reflectance":
            problems.append(f"{tag}: the product level {b['product_level']} is not surface reflectance")
        if b["radiometric_state"] not in CONVERTED_STATES:
            problems.append(f"{tag}: the radiometric state {b['radiometric_state']!r} was not converted")
        if b["preservation_state"] != "lossless":
            problems.append(f"{tag}: the preservation state is {b['preservation_state']!r}")
        if not b["formula"] or not b["coefficient_source"]:
            problems.append(f"{tag}: the provenance records no formula or coefficient source")
        fl = b["file"]
        if fl["dtype"] != "float32" or fl["nodata"] != "NaN" or fl["count"] != 1 or fl["scale_tags"] != [1.0, 0.0]:
            problems.append(f"{tag}: the file is not a one-band float32 reflectance with NaN NoData and no scale "
                            f"tags ({fl})")
    notes = []
    for key in m["before"]["bands"]:
        a, b = m["before"]["bands"][key], m["after"]["bands"][key]
        if (a["scale"], a["offset"]) != (b["scale"], b["offset"]):
            notes.append(f"{key}: the stored values were converted with different coefficients ({a['scale']}, "
                         f"{a['offset']}) and ({b['scale']}, {b['offset']}); after the conversion both are surface "
                         "reflectance, so this is not a reason to refuse")
    ev = ["the quantity, the unit, the conversion and the preservation state of every band",
          "equal coefficients of the stored values are not evidence of comparability; the other checks decide"] + notes
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "every band is surface reflectance (dimensionless), converted and lossless", ev, vals)


def _band_identity(b):
    fam = SENSOR_FAMILY.get(b["platform"])
    name = b["band_name"]
    if b["platform"] in tr.S2_PLATFORMS:
        try:
            name = tr.s2_band(name)
        except tr.SpecError:
            pass
    return fam, name, b["band_number"]


def check_bands(m):
    problems, vals = [], {}
    for key in m["before"]["bands"]:
        a, b = (_band_identity(m[r]["bands"][key]) for r in SCENES)
        vals[key] = {"before": list(a), "after": list(b)}
        if a != b:
            problems.append(f"{key}: {a[1]} (band {a[2]}, {a[0]}) and {b[1]} (band {b[2]}, {b[0]}) are not the same "
                            "spectral band")
    if problems:
        return check("fail", "; ".join(problems), ["sensor family, band name and band number"], vals)
    return check("pass", "the same bands of the same sensor family", ["sensor family, band name and band number"], vals)


def check_sensor(m, spec):
    pa, pb = m["before"]["platform"], m["after"]["platform"]
    fa, fb = SENSOR_FAMILY.get(pa), SENSOR_FAMILY.get(pb)
    vals = {"before": {"platform": pa, "family": fa}, "after": {"platform": pb, "family": fb}}
    if fa is None or fb is None:
        return check("fail", f"unknown platform {pa if fa is None else pb}", [], vals)
    if fa != fb:
        return check("fail", f"different sensor families ({fa} and {fb}): their reflectances differ in spectral "
                             "response and calibration and are not harmonized; this version does not compare them",
                     ["harmonization between sensors is not implemented"], vals)
    if pa == pb:
        return check("pass", f"one satellite ({pa})", [], vals)
    ev = spec.get("platform_difference_evidence")
    if isinstance(ev, list) and ev and all(isinstance(e, str) and e.strip() for e in ev):
        return check("pass", f"two satellites of one family ({pa}, {pb}) with evidence on their difference", ev, vals)
    return check("abstain", f"two satellites of one family ({pa}, {pb}): their difference is not assumed to be "
                            "zero; give platform_difference_evidence", [], vals)


def _processing_key(man):
    f = man["fields"]
    if man["platform"] in tr.S2_PLATFORMS:
        pb = man["bands"][next(iter(man["bands"]))]["processing_baseline"]
        return {"processing_baseline": pb}
    return {"collection_number": (f.get("collection_number") or {}).get("value"),
            "processing_level": (f.get("processing_level") or {}).get("value"),
            "sr_algorithm": (f.get("sr_algorithm") or {}).get("value")}


def check_processing(m, spec, purpose):
    ka, kb = _processing_key(m["before"]), _processing_key(m["after"])
    vals = {"before": ka, "after": kb}
    s2 = m["before"]["platform"] in tr.S2_PLATFORMS
    note = ("the SCL classes and the reflectance depend on the processing baseline; equal offsets do not make two "
            "baselines equal" if s2 else "the surface reflectance depends on the atmospheric correction algorithm "
                                         "and its version")
    if None in ka.values() or None in kb.values():
        return check("abstain", f"the processing is not fully known ({vals})", [note], vals)
    same = ka == kb
    if purpose == "processing_difference":
        if same:
            return check("fail", "the processing is the same: there is no processing difference to measure", [note],
                         vals)
        return check("pass", f"two processing versions of one acquisition, as the purpose needs ({ka} and {kb})",
                     [note], vals)
    if same:
        return check("pass", f"the same processing ({ka})", [note], vals)
    if purpose == "distributor_equivalence":
        return check("fail", f"different processing ({ka} and {kb}): not one product", [note], vals)
    ev = spec.get("processing_difference_evidence")
    if isinstance(ev, dict) and ev.get("report") and ev.get("rationale"):
        rep = ev["_loaded"]
        pair = sorted(json.dumps(x, sort_keys=True) for x in (ka, kb))
        rpair = sorted(json.dumps(x, sort_keys=True) for x in (rep.get("checks", {}).get("processing", {})
                                                               .get("values", {}) or {}).values())
        if rep.get("purpose") == "processing_difference" and rpair == pair:
            return check("abstain", f"different processing ({ka} and {kb}); the processing difference was measured "
                                    "on one acquisition (the cited report), but this script does not correct it or "
                                    "decide that it is small enough", [note, f"report {ev['report']} sha256 "
                                                                             f"{ev['_sha256']}"], vals)
        return check("fail", "the cited processing difference report is not a processing_difference comparison of "
                             f"these two versions ({rpair} against {pair})", [note], vals)
    return check("fail", f"different processing ({ka} and {kb}) and no measurement of the difference; it is not "
                         "corrected here", [note], vals)


def check_acquisition_identity(m, purpose):
    pa, pb = (m[r]["identity"]["product_id"] for r in SCENES)
    ka, kb = (m[r]["acquisition_key"] for r in SCENES)
    vals = {"before": {"product_id": pa, "acquisition": ka}, "after": {"product_id": pb, "acquisition": kb}}
    if purpose == "distributor_equivalence":
        if pa == pb:
            return check("pass", "one original product", [], vals)
        return check("fail", "different products: this is not a comparison of distributors", [], vals)
    if ka is None or kb is None:
        return check("abstain", "the acquisition cannot be read from the product ID", [], vals)
    if purpose == "processing_difference":
        if pa == pb:
            return check("fail", "the same product: there is no processing difference", [], vals)
        if ka != kb:
            return check("fail", "not one acquisition: a processing difference is measured on one acquisition", [],
                         vals)
        return check("pass", "one acquisition, two products", [], vals)
    if ka == kb:
        return check("fail", "one acquisition: this compares processing or distribution, not time", [], vals)
    return check("pass", "two acquisitions", [], vals)


def _extent(g):
    a, _, c, _, e, f = g["transform"]
    xs, ys = (c, c + a * g["width"]), (f, f + e * g["height"])
    return [min(xs), min(ys), max(xs), max(ys)]


def check_grid(m):
    grids = {f"{r}/{k}": b["grid"] for r, k, b in _bands(m)}
    ref_key = next(iter(grids))
    ref = grids[ref_key]
    problems = []
    for k, g in grids.items():
        diffs = [p for p in ("crs", "transform", "width", "height") if g[p] != ref[p]]
        if diffs:
            problems.append(f"{k} differs from {ref_key} in {diffs}")
    vals = {k: {"crs": g["crs"], "transform": g["transform"], "width": g["width"], "height": g["height"],
                "pixel_size": [abs(g["transform"][0]), abs(g["transform"][4])], "extent": _extent(g)}
            for k, g in grids.items()}
    ev = ["CRS, affine transform, width and height of every band of both scenes",
          "one grid is not evidence that the ground is at the same pixels (see alignment)"]
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "one grid (CRS, transform, size, pixel size, extent)", ev, vals)


def check_native_resolution(m):
    problems, unknown, resampled, vals = [], [], [], {}
    units = [f"{r}/{k}: {x}" for r, k, b in _bands(m) for x in b["crs_unit_problems"]]
    if units:
        return check("fail", "; ".join(units), ["native resolutions are in metres: the grid must be a projected CRS "
                                                "in metres before pixel sizes are compared with them"],
                     {f"{r}/{k}": b["grid"]["crs"] for r, k, b in _bands(m)})
    for key in m["before"]["bands"]:
        a, b = (m[r]["bands"][key] for r in SCENES)
        vals[key] = {r: {"native_m": m[r]["bands"][key]["native_resolution_m"],
                         "output_m": m[r]["bands"][key]["output_resolution_m"],
                         "quality_mask_resampling": (m[r]["bands"][key]["quality_mask"] or {}).get("resampling")}
                     for r in SCENES}
        if a["native_resolution_m"] is None or b["native_resolution_m"] is None:
            unknown.append(key)
        elif a["native_resolution_m"] != b["native_resolution_m"]:
            problems.append(f"{key}: native resolution {a['native_resolution_m']} m and {b['native_resolution_m']} m")
        for r, x in (("before", a), ("after", b)):
            if x["native_resolution_m"] is not None and any(abs(o - x["native_resolution_m"]) > 1e-9
                                                            for o in x["output_resolution_m"]):
                resampled.append(f"{r}/{key}: native {x['native_resolution_m']} m on a {x['output_resolution_m']} m "
                                 "grid with no recorded resampling")
    if problems:
        return check("fail", "; ".join(problems), [], vals)
    if unknown or resampled:
        return check("abstain", "; ".join([f"native resolution unknown for {unknown}"] * bool(unknown) + resampled),
                     ["the conversion keeps the input grid; a band resampled before it has no provenance of the "
                      "method"], vals)
    return check("pass", "the same native resolution, on its own grid", [], vals)


# version 1 judged by a per-axis bound and the median alone; its reports are not evidence here
REGISTRATION_VERSIONS = ("measure_registration 2: masked normalized cross-correlation over the pixels valid in "
                         "both, full integer search, separable parabolic sub-pixel peak; Euclidean window allowance, "
                         "every accepted window within the tolerance",)


def _aoi_key(spec, base):
    aoi = spec.get("aoi") or {}
    if aoi.get("whole_grid"):
        return {"whole_grid": True}
    p = Path(aoi["path"]) if Path(aoi["path"]).is_absolute() else base / aoi["path"]
    return {"whole_grid": False, "sha256": tr._sha256(p) if p.is_file() else None}


def check_alignment(spec, manifests=None, base=Path(".")):
    """The alignment evidence: registration reports of measure_registration.py (measured, one per band, each bound to
    these images by SHA-256, roles, band name and number, the reflectance and quality mask provenances, grid, AOI and
    method version), or the analyst's declared shift (kept for compatibility, marked as declared, not measured here).
    values.coverage says which: measured_all_bands, measured_with_declared_bands (some bands rest on
    other_bands_rationale, a declaration) or declared_by_analyst; values.per_band says it per compared band."""
    a = spec.get("alignment")
    ev = ["one grid does not show that the ground is at the same pixels"]
    if isinstance(a, dict) and (a.get("registration_report") or a.get("registration_reports") is not None):
        return _measured_alignment(a, spec, manifests, base, ev)
    ev.append("declared evidence: this script checks the declared shift against the tolerance; it does not measure")
    declared = {"coverage": "declared_by_analyst", "declared_bands": list(spec.get("bands") or []),
                "per_band": {k: {"evidence_kind": "declared_by_analyst"} for k in spec.get("bands") or []}}
    if not isinstance(a, dict):
        return check("abstain", "no evidence that the images are aligned: a pixel-by-pixel comparison over time "
                                "cannot be judged", ev, {"evidence_kind": None, "coverage": None, "per_band": {}})
    shift, tol = a.get("measured_shift_pixels") or {}, a.get("tolerance_pixels")
    ok = (a.get("method") and a.get("rationale") and isinstance(a.get("evidence"), list) and a["evidence"]
          and all(tr._finite_number(shift.get(k)) for k in ("x", "y")) and tr._finite_number(tol) and tol > 0)
    if not ok:
        return check("abstain", "the alignment evidence lacks a method, a measured shift (x, y in pixels), a "
                                "tolerance, a rationale or its evidence", ev,
                     {"alignment": a, "evidence_kind": "declared_by_analyst", **declared})
    size = math.hypot(shift["x"], shift["y"])
    vals = {"method": a["method"], "shift_pixels": shift, "shift_size_pixels": size, "tolerance_pixels": tol,
            "rationale": a["rationale"], "evidence_kind": "declared_by_analyst", **declared}
    if size > tol:
        return check("fail", f"declared shift {size:.3f} pixels exceeds the tolerance {tol} (declared by the analyst, "
                             "not measured by this skill)", ev + a["evidence"], vals)
    return check("pass", f"declared shift {size:.3f} pixels within the tolerance {tol} (declared by the analyst, not "
                         "measured by this skill)", ev + a["evidence"], vals)


def _report_items(a):
    if a.get("registration_report") and a.get("registration_reports") is not None:
        raise CompareError(["alignment: give registration_reports (one per band) or registration_report, not both"])
    if a.get("registration_report"):
        return [{"path": a["registration_report"], "sha256": a.get("registration_report_sha256")}]
    r = a.get("registration_reports")
    if not (isinstance(r, list) and r and all(isinstance(x, dict) and x.get("path") for x in r)):
        raise CompareError(["alignment.registration_reports must list {path, sha256} of each band's registration "
                            "report"])
    return r


def _bind_report(item, spec, manifests, base):
    """One registration report bound to this comparison: (band key, the report, its path and SHA-256). A report
    that is not of these images, roles, band, provenances and grid stops the run."""
    p = Path(item["path"])
    p = p if p.is_absolute() else base / p
    if not p.is_file():
        raise CompareError([f"the registration report {p} does not exist"])
    sha = tr._sha256(p)
    if item.get("sha256") != sha:
        raise CompareError([f"the registration report's SHA-256 {sha[:12]} is not the SHA-256 the spec names "
                            f"({str(item.get('sha256'))[:12]}) for {p.name}"])
    rep = json.loads(_text(p))
    if rep.get("kind") != "registration_report" or rep.get("status") != "ok":
        raise CompareError([f"{p} is not a completed registration report"])
    ins = rep.get("inputs") or {}
    measured = (ins.get("reference") or {}).get("band_name")
    keys = [k for k in spec["bands"] if manifests["before"]["bands"][k]["band_name"] == measured]
    if not keys:
        raise CompareError([f"the registration report measured band {measured}, which is not among the compared "
                            "bands"])
    key = keys[0]
    for role, rrole in (("before", "reference"), ("after", "moving")):
        b = manifests[role]["bands"][key]
        r = ins.get(rrole) or {}
        if r.get("sha256") != b["files"]["reflectance"]["sha256"] or r.get("product_id") != b["product_id"]:
            other = manifests["after" if role == "before" else "before"]["bands"][key]
            how = (" (before and after are swapped)" if r.get("sha256") == other["files"]["reflectance"]["sha256"]
                   else "")
            raise CompareError([f"the registration report's {rrole} ({r.get('product_id')}, "
                                f"{str(r.get('sha256'))[:12]}) is not the {role} image of this comparison "
                                f"({b['product_id']}, {b['files']['reflectance']['sha256'][:12]}){how}"])
        if r.get("band_name") != b["band_name"]:
            raise CompareError([f"the registration report's {rrole} band {r.get('band_name')} is not {b['band_name']}"])
        if r.get("band_number") != b["band_number"]:
            raise CompareError([f"the registration report's {rrole} band number {r.get('band_number')} is not "
                                f"{b['band_number']} of {b['band_name']}"])
        if r.get("provenance_sha256") != b["files"]["provenance"]["sha256"]:
            raise CompareError([f"the registration report's {rrole} reflectance provenance is not the {role} "
                                f"provenance of band {key} (SHA-256)"])
        qmp = (b["files"]["quality_mask_provenance"] or {}).get("sha256")
        if r.get("quality_mask_provenance_sha256") != qmp:
            raise CompareError([f"the registration report's {rrole} quality mask provenance is not the {role} one of "
                                f"band {key} (SHA-256)"])
    if rep.get("grid") != manifests["before"]["bands"][key]["grid"]:
        raise CompareError(["the registration report's grid (CRS, transform, size) is not the grid of this "
                            "comparison: a measurement at another resolution or extent"])
    return key, rep, p, sha


def _measured_alignment(a, spec, manifests, base, ev):
    tol = a.get("tolerance_pixels")
    if not (tr._finite_number(tol) and tol > 0 and a.get("rationale")):
        raise CompareError(["alignment needs tolerance_pixels (> 0) and a rationale for this comparison"])
    per_band, problems, verdicts = {}, [], {}
    ck = _aoi_key(spec, base)
    for item in _report_items(a):
        key, rep, p, sha = _bind_report(item, spec, manifests, base)
        if key in per_band:
            raise CompareError([f"two registration reports for band {key}: give one per band"])
        rt = (rep.get("tolerance") or {}).get("pixels")
        version = (rep.get("method") or {}).get("version")
        per_band[key] = {"evidence_kind": "measured_registration_report", "band_name": manifests["before"]["bands"][key]
                         ["band_name"], "band_number": manifests["before"]["bands"][key]["band_number"],
                         "report": str(p), "report_sha256": sha, "method_version": version,
                         "verdict": rep.get("verdict"), "reasons": rep.get("reasons"), "global": rep.get("global"),
                         "max_window_magnitude": rep.get("max_window_magnitude"),
                         "precision_px": rep.get("precision_px"), "accepted_windows": rep.get("accepted_windows"),
                         "report_tolerance_pixels": rt}
        ev.append(f"registration report {p.name} (SHA-256 {sha[:12]}) for band {key}, bound to the before and after "
                  "images by SHA-256, product, band name and number, provenances and grid")
        if version not in REGISTRATION_VERSIONS:
            problems.append(f"band {key}: the report's method version {version!r} is not one this check knows")
        rk = rep.get("aoi") or {}
        if not (rk.get("whole_grid") is True and ck["whole_grid"]) and not (
                rk.get("whole_grid") is False and not ck["whole_grid"] and rk.get("sha256") == ck["sha256"]):
            problems.append(f"band {key}: the report measured another AOI than this comparison's")
        if not tr._finite_number(rt) or rt > tol:
            problems.append(f"band {key}: the report was judged against {rt} pixels, looser than this comparison's "
                            f"{tol}")
        verdicts[key] = rep.get("verdict")
    unmeasured = [k for k in spec["bands"] if k not in per_band]
    rationale = a.get("other_bands_rationale")
    for k in unmeasured:
        per_band[k] = ({"evidence_kind": "declared_by_analyst", "rationale": rationale} if rationale else
                       {"evidence_kind": "not_measured"})
    if unmeasured and not rationale:
        problems.append(f"the bands {unmeasured} have no registration report; they need their own measurement or "
                        "other_bands_rationale (a declaration, not a measurement)")
    measured = [k for k in spec["bands"] if k not in unmeasured]
    vals = {"evidence_kind": "measured_registration_report",
            "coverage": "measured_all_bands" if not unmeasured else "measured_with_declared_bands",
            "measured_bands": measured, "declared_bands": unmeasured if rationale else [],
            "per_band": {k: per_band[k] for k in spec["bands"]}, "method_versions": sorted({
                per_band[k]["method_version"] for k in measured}, key=str),
            "tolerance_pixels": tol, "rationale": a["rationale"], "other_bands_rationale": rationale}
    if problems:
        return check("abstain", "; ".join(problems), ev, vals)
    failed = [k for k in measured if verdicts[k] == "fail"]
    undecided = [k for k in measured if verdicts[k] != "pass" and k not in failed]
    declared = (f"; the bands {unmeasured} rest on other_bands_rationale (declared by the analyst, not measured)"
                if unmeasured else "")
    if failed:
        return check("fail", "measured misregistration beyond the tolerance: " + "; ".join(
            f"{k}: " + "; ".join(per_band[k]["reasons"] or []) for k in failed), ev, vals)
    if undecided:
        return check("abstain", "the measurement abstained: " + "; ".join(
            f"{k}: " + "; ".join(per_band[k]["reasons"] or []) for k in undecided), ev, vals)
    return check("pass", "measured: " + ", ".join(
        f"{k} median {per_band[k]['global']['magnitude']:.3f} px" for k in measured) + ", every accepted window "
        "within the tolerance with the window allowance (the measured windows, not every pixel of the AOI)"
        + declared, ev, vals)


def _tolerance(spec, name, keys=("max",)):
    t = (spec.get("tolerances") or {}).get(name)
    if not isinstance(t, dict) or not t.get("rationale") or not any(tr._finite_number(t.get(k)) for k in keys):
        return None
    return t


def _field(man, name):
    return (man["fields"].get(name) or {}).get("value")


def check_acquisition_time(m, spec):
    ta, tb = (_time(_field(m[r], "acquisition_time")) for r in SCENES)
    vals = {r: m[r]["fields"].get("acquisition_time") for r in SCENES}
    if ta is None or tb is None:
        return check("abstain", "the acquisition time is unknown (product or granule metadata, or a supplement with "
                                "its source)", [], vals)
    days = (tb - ta).total_seconds() / 86400
    vals["interval_days"] = days
    if days <= 0:
        return check("fail", f"'before' is not earlier than 'after' ({ta.isoformat()} and {tb.isoformat()})", [], vals)
    t = _tolerance(spec, "acquisition_interval_days", ("min", "max"))
    if t is None:
        return check("abstain", f"{days:.2f} days apart; no tolerated interval with a rationale in the spec", [], vals)
    vals["tolerance"] = t
    if (tr._finite_number(t.get("min")) and days < t["min"]) or (tr._finite_number(t.get("max")) and days > t["max"]):
        return check("fail", f"{days:.2f} days apart, outside the tolerated interval", [t["rationale"]], vals)
    return check("pass", f"{days:.2f} days apart, within the tolerated interval", [t["rationale"]], vals)


def _doy_difference(a, b):
    d = abs(a.timetuple().tm_yday - b.timetuple().tm_yday)
    return min(d, 365 - d)


def check_season(m, spec):
    ta, tb = (_time(_field(m[r], "acquisition_time")) for r in SCENES)
    if ta is None or tb is None:
        return check("abstain", "the acquisition time is unknown", [])
    vals = {"day_of_year": {"before": ta.timetuple().tm_yday, "after": tb.timetuple().tm_yday}}
    doy = _tolerance(spec, "day_of_year_difference")
    periods = (spec.get("tolerances") or {}).get("periods")
    ev = ["a date window does not show that the phenology or the surface state is the same"]
    if doy is None and not (isinstance(periods, dict) and periods.get("rationale")):
        return check("abstain", "no season tolerance or analysis periods with a rationale in the spec", ev, vals)
    problems = []
    if doy is not None:
        d = _doy_difference(ta, tb)
        vals["day_of_year_difference"] = d
        ev.append(doy["rationale"])
        if d > doy["max"]:
            problems.append(f"the days of year differ by {d}, above {doy['max']}")
    if isinstance(periods, dict) and periods.get("rationale"):
        ev.append(periods["rationale"])
        for r, t in (("before", ta), ("after", tb)):
            p = periods.get(r)
            lo, hi = (_time(x) for x in (p or [None, None]))
            if lo is None or hi is None:
                problems.append(f"no period for {r}")
            elif not lo <= t <= hi + datetime.timedelta(days=1):
                problems.append(f"{r} ({t.date()}) is outside its period {p}")
        vals["periods"] = periods
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "within the stated season tolerance", ev, vals)


def _angle_diff(a, b, circular=False):
    d = abs(a - b)
    return min(d, 360 - d) if circular else d


def check_sun_angles(m, spec):
    vals = {r: {k: m[r]["fields"].get(k) for k in ("sun_zenith_deg", "sun_azimuth_deg")} for r in SCENES}
    za, zb = (_field(m[r], "sun_zenith_deg") for r in SCENES)
    if za is None or zb is None:
        return check("abstain", "the sun zenith angle is unknown", [], vals)
    tz = _tolerance(spec, "sun_zenith_difference_deg")
    if tz is None:
        return check("abstain", "no tolerated sun zenith difference with a rationale in the spec", [], vals)
    problems, ev = [], [tz["rationale"], "angles are tile or scene means; no BRDF correction"]
    dz = _angle_diff(za, zb)
    vals["sun_zenith_difference_deg"] = dz
    if dz > tz["max"]:
        problems.append(f"sun zenith differs by {dz:.2f} degrees, above {tz['max']}")
    ta = _tolerance(spec, "sun_azimuth_difference_deg")
    if ta is not None:
        aa, ab = (_field(m[r], "sun_azimuth_deg") for r in SCENES)
        if aa is None or ab is None:
            return check("abstain", "a sun azimuth tolerance is given but the azimuth is unknown", ev, vals)
        da = _angle_diff(aa, ab, circular=True)
        vals["sun_azimuth_difference_deg"] = da
        ev.append(ta["rationale"])
        if da > ta["max"]:
            problems.append(f"sun azimuth differs by {da:.2f} degrees, above {ta['max']}")
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "the sun angles differ within the stated tolerance", ev, vals)


def check_view_angles(m, spec):
    t = _tolerance(spec, "view_angle_difference_deg")
    s2 = m["before"]["platform"] in tr.S2_PLATFORMS and m["after"]["platform"] in tr.S2_PLATFORMS
    vals, problems, unknown = {}, [], []
    if s2:
        for key in m["before"]["bands"]:
            a, b = (m[r]["bands"][key]["view_zenith_deg"] for r in SCENES)
            vals[key] = {"before": a, "after": b}
            if a is None or b is None:
                unknown.append(key)
            elif t is not None and _angle_diff(a["value"], b["value"]) > t["max"]:
                problems.append(f"{key}: view zenith differs by {_angle_diff(a['value'], b['value']):.2f} degrees")
    else:
        a, b = (m[r]["fields"].get("off_nadir_deg") for r in SCENES)
        vals["off_nadir_deg"] = {"before": a, "after": b}
        if a is None or b is None:
            unknown.append("off_nadir_deg")
        elif t is not None and _angle_diff(a["value"], b["value"]) > t["max"]:
            problems.append(f"off-nadir angle differs by {_angle_diff(a['value'], b['value']):.2f} degrees")
    ev = ["view angles are means over the tile per band (Sentinel-2) or the scene's off-nadir angle (Landsat), not "
          "per pixel; no BRDF correction"]
    if unknown:
        return check("abstain", f"the view angle is unknown for {unknown}", ev, vals)
    if t is None:
        return check("abstain", "no tolerated view angle difference with a rationale in the spec", ev, vals)
    ev.append(t["rationale"])
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "the view angles differ within the stated tolerance", ev, vals)


def check_quality_mask(m):
    problems, notes, vals = [], [], {}
    for role, key, b in _bands(m):
        if not b["quality_mask_applied"] or b["quality_mask"] is None:
            problems.append(f"{role}/{key}: no checked quality mask was applied in the conversion (or its "
                            "provenance is not given)")
    if problems:
        return check("fail", "; ".join(problems), [], vals)
    for key in m["before"]["bands"]:
        a, b = (m[r]["bands"][key]["quality_mask"] for r in SCENES)
        vals[key] = {"before": a, "after": b}
        for what in ("excluded", "always_excluded", "qa_applied", "resampling", "aoi"):
            if a[what] != b[what]:
                problems.append(f"{key}: the masks differ in {what} ({a[what]} and {b[what]})"
                                + (" although the policy names are the same" if what == "excluded" and
                                   a["policy_name"] == b["policy_name"] else ""))
        if a["processing_baseline"] != b["processing_baseline"]:
            notes.append(f"{key}: the same rules on products of processing {a['processing_baseline']} and "
                         f"{b['processing_baseline']}: the classes behind the flags may differ in meaning")
    ev = ["compared: the flags actually excluded, the flags always excluded, the QA applied, the resampling and the "
          "AOI of the mask; the policy name alone is not compared"] + notes
    if problems:
        return check("fail", "; ".join(problems), ev, vals)
    return check("pass", "the masks exclude the same flags from the same QA with the same resampling and AOI", ev,
                 vals)


def check_common_valid(pixels, spec):
    if pixels is None:
        return check("abstain", "the pixels were not counted: the scenes are not on one grid", [])
    vals = {k: pixels[k] for k in ("both_valid", "inside_aoi", "common_valid_fraction")}
    if pixels["both_valid"] == 0:
        return check("fail", "no pixel is valid in both scenes inside the AOI: not analysable", [], vals)
    c = spec.get("minimum_common_valid_fraction")
    if isinstance(c, dict):
        if not (tr._finite_number(c.get("value")) and c.get("rationale")):
            raise CompareError(["minimum_common_valid_fraction needs a value and a rationale"])
        if pixels["common_valid_fraction"] < c["value"]:
            return check("fail", f"common valid fraction {pixels['common_valid_fraction']:.4f} is below the purpose's "
                                 f"criterion {c['value']}", [c["rationale"]], vals)
        return check("pass", f"{pixels['both_valid']} common valid pixels, at or above the purpose's criterion",
                     [c["rationale"]], vals)
    return check("pass", f"{pixels['both_valid']} common valid pixels (no fraction criterion was set; none is "
                         "built in)", [], vals)


def check_values_equal(stats, pixels, spec):
    if pixels is None or stats is None:
        return check("abstain", "the pixels were not compared: the scenes are not on one grid", [])
    if pixels["both_valid"] == 0:
        return check("abstain", "no common valid pixel to compare", [])
    t = spec.get("equivalence_tolerance")
    tol = 0.0
    ev = ["exact equality of the float32 reflectance at every common valid pixel"]
    if isinstance(t, dict):
        if not (tr._finite_number(t.get("max_abs_difference")) and t.get("rationale")):
            raise CompareError(["equivalence_tolerance needs max_abs_difference and a rationale"])
        tol, ev = t["max_abs_difference"], [t["rationale"]]
    bad = {k: s for k, s in stats.items() if s["max_abs"] > tol}
    if bad:
        return check("fail", f"the reflectances differ in {sorted(bad)} (max |difference| "
                             f"{max(s['max_abs'] for s in bad.values()):.3g}, tolerance {tol})", ev, stats)
    return check("pass", f"the reflectances agree at every common valid pixel (tolerance {tol})", ev, stats)


# Pixels

def count_pixels(paths, grid, aoi_geoms, out_tmp):
    """paths: {scene: [reflectance paths]} on grid. Writes the uint8 mask to out_tmp and returns the accounting and
    per-band difference statistics (after - before) at the common valid pixels."""
    import rasterio
    from affine import Affine
    from rasterio.features import geometry_mask
    from rasterio.windows import Window
    width, height = grid["width"], grid["height"]
    transform = Affine(*grid["transform"])
    keys = list(range(len(paths["before"])))
    c = dict.fromkeys(("total", "outside_aoi", "inside_aoi", "both_valid", "before_only", "after_only",
                       "both_invalid"), 0)
    band_invalid = {r: [0] * len(keys) for r in SCENES}
    acc = [{"n": 0, "sum": 0.0, "sumsq": 0.0, "max_abs": 0.0, "differing": 0} for _ in keys]
    srcs = {r: [rasterio.open(p) for p in paths[r]] for r in SCENES}
    profile = {"driver": "GTiff", "dtype": "uint8", "count": 1, "crs": grid["crs"], "transform": transform,
               "width": width, "height": height, "compress": "deflate"}
    try:
        with rasterio.open(out_tmp, "w", **profile) as dst:
            for r0 in range(0, height, STRIP):
                h = min(STRIP, height - r0)
                w = Window(0, r0, width, h)
                inside = np.ones((h, width), bool)
                if aoi_geoms is not None:
                    inside = geometry_mask(aoi_geoms, out_shape=(h, width), invert=True, all_touched=False,
                                           transform=transform @ Affine.translation(0, r0))
                data = {r: [s.read(1, window=w).astype(np.float64) for s in srcs[r]] for r in SCENES}
                ok = {}
                for r in SCENES:
                    fin = [np.isfinite(a) for a in data[r]]
                    for i, f in enumerate(fin):
                        band_invalid[r][i] += int((inside & ~f).sum())
                    ok[r] = np.logical_and.reduce(fin)
                both = ok["before"] & ok["after"] & inside
                c["total"] += inside.size
                c["inside_aoi"] += int(inside.sum())
                c["outside_aoi"] += int((~inside).sum())
                c["both_valid"] += int(both.sum())
                c["before_only"] += int((inside & ok["before"] & ~ok["after"]).sum())
                c["after_only"] += int((inside & ~ok["before"] & ok["after"]).sum())
                c["both_invalid"] += int((inside & ~ok["before"] & ~ok["after"]).sum())
                for i in keys:
                    d = (data["after"][i] - data["before"][i])[both]
                    a = acc[i]
                    a["n"] += d.size
                    a["sum"] += float(d.sum())
                    a["sumsq"] += float((d * d).sum())
                    if d.size:
                        a["max_abs"] = max(a["max_abs"], float(np.abs(d).max()))
                    a["differing"] += int((d != 0).sum())
                dst.write(both.astype(np.uint8), 1, window=w)
    finally:
        for r in SCENES:
            for s in srcs[r]:
                s.close()
    inside = c["inside_aoi"]
    if c["total"] != c["outside_aoi"] + inside or inside != (c["both_valid"] + c["before_only"] + c["after_only"]
                                                             + c["both_invalid"]) or c["total"] != width * height:
        Path(out_tmp).unlink(missing_ok=True)
        raise CompareError([f"pixel accounting failed: {c}"])
    frac = (lambda n: n / inside if inside else None)  # noqa: E731
    c["before_valid_fraction"] = frac(c["both_valid"] + c["before_only"])
    c["after_valid_fraction"] = frac(c["both_valid"] + c["after_only"])
    c["common_valid_fraction"] = frac(c["both_valid"])
    c["band_invalid_in_aoi"] = band_invalid
    stats = [{"n": a["n"], "mean": a["sum"] / a["n"] if a["n"] else None,
              "rmse": math.sqrt(a["sumsq"] / a["n"]) if a["n"] else None, "max_abs": a["max_abs"],
              "differing_pixels": a["differing"]} for a in acc]
    return c, stats


# The run

def _load_spec(spec, base):
    errors = []
    if spec.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version {spec.get('schema_version')} is not {SCHEMA_VERSION}")
    purpose = spec.get("purpose")
    if purpose not in PURPOSES:
        errors.append(f"purpose {purpose!r} is not stated or not one of {sorted(PURPOSES)}: the comparison's purpose "
                      "decides the checks")
    if not spec.get("purpose_rationale"):
        errors.append("purpose_rationale is empty")
    bands = spec.get("bands")
    if not (isinstance(bands, list) and bands and all(isinstance(b, str) for b in bands) and len(set(bands)) ==
            len(bands)):
        errors.append("bands must list the compared bands by the names the scenes use")
    scenes = spec.get("scenes")
    if not (isinstance(scenes, dict) and set(scenes) == set(SCENES)):
        errors.append(f"scenes must be exactly {SCENES}")
    aoi = spec.get("aoi")
    if not isinstance(aoi, dict) or not ((aoi.get("whole_grid") is True and aoi.get("rationale"))
                                         or (aoi.get("path") and aoi.get("crs"))):
        errors.append("aoi must be stated: {whole_grid: true, rationale} or {path, crs} of GeoJSON polygons")
    ev = spec.get("processing_difference_evidence")
    if isinstance(ev, dict) and ev.get("report"):
        p = Path(ev["report"]) if Path(ev["report"]).is_absolute() else base / ev["report"]
        if not p.is_file():
            errors.append(f"the processing difference report {p} does not exist")
        else:
            ev["_loaded"], ev["_sha256"] = json.loads(_text(p)), tr._sha256(p)
    if errors:
        raise CompareError(errors)
    return purpose


def run_compare(spec_path, out_dir):
    """Everything up to the temporary files; returns the records and the temporary paths."""
    from rasterio.crs import CRS
    spec_path = Path(spec_path)
    base = spec_path.parent
    spec = json.loads(_text(spec_path))
    purpose = _load_spec(spec, base)
    manifests, refl = {}, {}
    for role in SCENES:
        manifests[role], refl[role] = build_manifest(role, spec["scenes"][role], base, spec["bands"])
    checks = {"provenance": check_provenance(manifests), "radiometry": check_radiometry(manifests),
              "bands": check_bands(manifests), "sensor": check_sensor(manifests, spec),
              "processing": check_processing(manifests, spec, purpose),
              "acquisition_identity": check_acquisition_identity(manifests, purpose),
              "grid": check_grid(manifests), "native_resolution": check_native_resolution(manifests),
              "quality_mask": check_quality_mask(manifests)}
    if "alignment" in REQUIRED[purpose]:
        checks["alignment"] = check_alignment(spec, manifests, base)
    if purpose == "temporal_surface_reflectance":
        checks.update(acquisition_time=check_acquisition_time(manifests, spec), season=check_season(manifests, spec),
                      sun_angles=check_sun_angles(manifests, spec), view_angles=check_view_angles(manifests, spec))
    aoi = spec["aoi"]
    aoi_rec = {"whole_grid": True, "rationale": aoi.get("rationale")} if aoi.get("whole_grid") else None
    pixels = stats = mask_tmp = None
    grid = manifests["before"]["bands"][spec["bands"][0]]["grid"]
    geoms = None
    if not aoi.get("whole_grid"):
        ap = Path(aoi["path"]) if Path(aoi["path"]).is_absolute() else base / aoi["path"]
        if not ap.is_file():
            raise CompareError([f"the AOI {ap} does not exist"])
        if CRS.from_user_input(aoi["crs"]) != CRS.from_user_input(grid["crs"]):
            raise CompareError([f"the AOI CRS {aoi['crs']} is not the grid CRS {grid['crs']}"])
        geoms = qm._aoi_geometries(ap)
        aoi_rec = {**_file(ap), "crs": aoi["crs"], "rationale": aoi.get("rationale"),
                   "rule": "pixel centre inside the polygon (GDAL rasterize, all_touched false)"}
    tmp_names = {}
    if checks["grid"]["verdict"] == "pass":
        mask_tmp = Path(out_dir) / "common_valid_mask.partial.tif"
        pixels, stats_list = count_pixels({r: [refl[r][k] for k in spec["bands"]] for r in SCENES}, grid, geoms,
                                          mask_tmp)
        stats = dict(zip(spec["bands"], stats_list))
        tmp_names["mask"] = mask_tmp
        pixels["band_invalid_in_aoi"] = {r: dict(zip(spec["bands"], v)) for r, v in
                                         pixels["band_invalid_in_aoi"].items()}
    checks["common_valid_pixels"] = check_common_valid(pixels, spec)
    if purpose == "distributor_equivalence":
        checks["values_equal"] = check_values_equal(stats, pixels, spec)
    verdict = overall(checks, purpose)
    analysable = bool(pixels and pixels["both_valid"] > 0)
    use = "analysis" if verdict["verdict"] == "pass" and analysable else "diagnostic_only"
    measurements = {}
    if stats is not None and purpose == "processing_difference":
        measurements["processing_difference"] = {
            "per_band": stats, "definition": "after - before reflectance at the common valid pixels",
            "note": "the size of the difference the processing makes on this acquisition and AOI; not a change of "
                    "the ground, and not a correction"}
    if stats is not None and purpose == "distributor_equivalence":
        measurements["equivalence"] = {"per_band": stats, "definition": "after - before at the common valid pixels"}
    unverified = [
        ("the alignment rests on a registration report of measure_registration.py (measured on its windows and "
         "band; not a proven bound over the AOI)" if ((spec.get("alignment") or {}).get("registration_report") or
                                                      (spec.get("alignment") or {}).get("registration_reports")) else
         "the alignment is the analyst's declared evidence; this script does not measure shifts"),
        "sun and view angles are means over the tile or scene, not per pixel of the AOI; no BRDF correction",
        "no harmonization between sensors or satellites",
        "the quality masks are the producer's classification; whether they match the ground is not checked",
        "phenology and the state of the surface (snow, flooding, harvest) are not checked; a date window does not "
        "show them equal"]
    if purpose == "temporal_surface_reflectance":
        unverified.append("the reflectance difference is not computed: change detection is a later step")
    unverified += [f"{k}: {c['reason']}" for k, c in checks.items() if c["verdict"] == "abstain"]
    return {"spec": spec, "spec_path": spec_path, "purpose": purpose, "manifests": manifests, "checks": checks,
            "overall": verdict, "pixels": pixels, "analysable": analysable, "use": use, "aoi": aoi_rec,
            "measurements": measurements, "unverified": unverified, "mask_tmp": mask_tmp, "grid": grid,
            "refl": refl}


def _inputs(res):
    files = [{"role": "spec", **_file(res["spec_path"])}]
    for role in SCENES:
        man = res["manifests"][role]
        for key, b in man["bands"].items():
            for what, rec in b["files"].items():
                if rec:
                    files.append({"role": f"{role}/{key}/{what}", **rec})
        for what, rec in man["metadata_sources"].items():
            files.append({"role": f"{role}/{what}", **rec})
    if res["aoi"] and res["aoi"].get("path"):
        files.append({"role": "aoi", "path": res["aoi"]["path"], "sha256": res["aoi"]["sha256"]})
    return files


def write_outputs(res, out_dir, run_at):
    """Write every output through temporary files, then rename: manifests, report, mask provenance, mask."""
    out_dir = Path(out_dir)
    names = ANALYSIS if res["use"] == "analysis" else DIAGNOSTIC
    placed, temps = [], []
    try:
        mask_path = out_dir / names[0]
        mask_prov = out_dir / names[1]
        mask_sha = None
        if res["mask_tmp"] is not None:
            import rasterio
            with rasterio.open(res["mask_tmp"], "r+") as d:
                d.update_tags(COMPARABILITY_USE=res["use"], COMPARISON_PURPOSE=res["purpose"])
            mask_sha = tr._sha256(res["mask_tmp"])
        man_recs = {}
        for role in SCENES:
            p = out_dir / f"manifest_{role}.json"
            tmp = p.with_name(p.name + ".partial")
            tr._write_json(tmp, {**res["manifests"][role], "run_at": run_at})
            temps.append((tmp, p))
            man_recs[role] = {"path": str(p), "sha256": tr._sha256(tmp)}
        report = {
            "kind": "scene_comparability", "schema_version": SCHEMA_VERSION, "status": "ok", "errors": [],
            "purpose": res["purpose"], "purpose_meaning": PURPOSES[res["purpose"]],
            "purpose_rationale": res["spec"].get("purpose_rationale"), "overall": res["overall"],
            "checks": res["checks"], "not_applicable": NOT_APPLICABLE[res["purpose"]],
            "pixels": res["pixels"], "analysable": res["analysable"],
            "analysable_note": None if res["analysable"] else "no pixel is valid in both scenes inside the AOI (or "
                                                              "the pixels could not be counted)",
            "aoi": res["aoi"], "grid": res["grid"] if res["pixels"] is not None else None,
            "measurements": res["measurements"], "unverified": res["unverified"],
            "inputs": _inputs(res), "manifests": man_recs,
            "outputs": {"mask": None if mask_sha is None else {"path": str(mask_path), "sha256": mask_sha,
                                                               "use": res["use"]},
                        "mask_provenance": None if mask_sha is None else str(mask_prov)},
            "run_at": run_at, "versions": tr._versions(), "spec": tr._jsonable(
                {k: v for k, v in res["spec"].items() if k != "processing_difference_evidence"} | (
                    {"processing_difference_evidence": {k: v for k, v in res["spec"]["processing_difference_evidence"]
                                                        .items() if not k.startswith("_")}}
                    if isinstance(res["spec"].get("processing_difference_evidence"), dict) else {}))}
        rp = out_dir / "comparability.json"
        rtmp = rp.with_name(rp.name + ".partial")
        tr._write_json(rtmp, report)
        temps.append((rtmp, rp))
        if mask_sha is not None:
            mp = {"kind": "common_valid_mask", "schema_version": SCHEMA_VERSION, "status": "ok",
                  "use": res["use"],
                  "use_note": ("for analysis: the comparison passed every required check" if res["use"] == "analysis"
                               else "diagnostic only: the comparison did not pass (or no common valid pixel); do "
                                    "not use it to analyse the pair"),
                  "purpose": res["purpose"], "overall_verdict": res["overall"]["verdict"],
                  "comparability_report": {"path": str(rp), "sha256": tr._sha256(rtmp)},
                  "reflectance_inputs": [x for x in report["inputs"] if x["role"].endswith("/reflectance")],
                  "grid": res["grid"], "aoi": res["aoi"], "pixels": res["pixels"],
                  "rule": "1 where every compared band of both scenes is finite reflectance (the final valid pixels "
                          "after the conversion) and the pixel centre is in the AOI; 0 elsewhere",
                  "output": {"path": str(mask_path), "sha256": mask_sha, "dtype": "uint8",
                             "values": {"0": "excluded", "1": "valid in both scenes"}, "nodata": None},
                  "run_at": run_at, "versions": tr._versions()}
            ptmp = mask_prov.with_name(mask_prov.name + ".partial")
            tr._write_json(ptmp, mp)
            temps.append((ptmp, mask_prov))
            temps.append((res["mask_tmp"], mask_path))
        for tmp, final in temps:
            os.replace(tmp, final)
            placed.append(final)
        return report
    except BaseException:
        for tmp, _ in temps:
            Path(tmp).unlink(missing_ok=True)
        if res["mask_tmp"] is not None:
            Path(res["mask_tmp"]).unlink(missing_ok=True)
        for p in placed:
            p.unlink(missing_ok=True)
        raise


def binding_errors(mask_provenance, reflectance=(), mask=None):
    """Errors when a common valid mask does not belong to these reflectance files and a passing report."""
    errors = []
    mp_path = Path(mask_provenance)
    mp = json.loads(_text(mp_path))
    if mp.get("kind") != "common_valid_mask":
        return [f"{mp_path} is not a common valid mask provenance"]
    mask = Path(mask) if mask else Path(mp["output"]["path"])
    if not mask.is_file() or tr._sha256(mask) != mp["output"]["sha256"]:
        errors.append(f"the mask {mask} is not the file in its provenance (SHA-256)")
    rep = Path(mp["comparability_report"]["path"])
    if not rep.is_file() or tr._sha256(rep) != mp["comparability_report"]["sha256"]:
        errors.append(f"the comparability report {rep} is not the one the mask was written with (SHA-256)")
    else:
        r = json.loads(_text(rep))
        if r.get("overall", {}).get("verdict") != "pass" or mp.get("use") != "analysis":
            errors.append(f"the comparison's verdict is {r.get('overall', {}).get('verdict')}: the mask is "
                          f"{mp.get('use')}, not for analysis")
    want = sorted(x["sha256"] for x in mp.get("reflectance_inputs", []))
    got = sorted(tr._sha256(p) for p in reflectance)
    if want != got:
        errors.append("the given reflectance files are not the ones the comparison was made for (SHA-256)")
    return errors


def _compare_main(a):
    spec_path = Path(os.path.abspath(a.spec))
    out_dir = Path(os.path.abspath(a.out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    outputs = [out_dir / n for n in OUTPUT_NAMES]
    there = [p.name for p in outputs if p.exists() or p.with_name(p.name + ".partial").exists()]
    if there:
        print(f"{out_dir} already holds outputs {there}; choose an empty directory (nothing was written)",
              file=sys.stderr)
        return 1
    spec = None
    try:
        spec = json.loads(_text(spec_path))
        res = run_compare(spec_path, out_dir)
        report = write_outputs(res, out_dir, run_at)
        print(json.dumps({"overall": report["overall"]["verdict"], "failed": report["overall"]["failed"],
                          "abstained": report["overall"]["abstained"], "pixels": {
                              k: (report["pixels"] or {}).get(k) for k in ("inside_aoi", "both_valid",
                                                                           "common_valid_fraction")}},
                         allow_nan=False))
        return 0 if report["overall"]["verdict"] == "pass" else 3
    except Exception as e:
        (out_dir / "common_valid_mask.partial.tif").unlink(missing_ok=True)
        reasons = e.args[0] if isinstance(e, tr.SpecError) and isinstance(e.args[0], list) else \
            [f"{type(e).__name__}: {e}"]
        record = {"kind": "scene_comparability", "schema_version": SCHEMA_VERSION, "status": "failed",
                  "errors": reasons, "overall": None, "run_at": run_at, "versions": tr._versions(),
                  "spec": tr._jsonable(spec) if isinstance(spec, dict) else None}
        try:
            tr._put_json(out_dir / "comparability.json", record)
        except Exception as w:
            print(f"could not write the failure record: {type(w).__name__}: {w}", file=sys.stderr)
        print("refused:\n- " + "\n- ".join(reasons), file=sys.stderr)
        return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compare", help="check two scenes and write the manifests, the report and the mask")
    c.add_argument("--spec", required=True)
    c.add_argument("--out-dir", required=True)
    v = sub.add_parser("verify", help="check that a common valid mask belongs to reflectance files and a pass")
    v.add_argument("--mask-provenance", required=True)
    v.add_argument("--mask")
    v.add_argument("--reflectance", nargs="+", required=True)
    a = ap.parse_args(argv)
    if a.command == "compare":
        return _compare_main(a)
    errors = binding_errors(a.mask_provenance, a.reflectance, a.mask)
    if errors:
        print("not bound:\n- " + "\n- ".join(errors), file=sys.stderr)
        return 1
    print("bound: the mask, the passing report and the reflectance files belong together")
    return 0


if __name__ == "__main__":
    sys.exit(main())
