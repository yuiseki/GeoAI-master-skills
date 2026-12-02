"""Compute one normalized-difference spectral index of one optical acquisition from surface reflectance bands that
went through quality_mask.py and to_reflectance.py, and write the index, its final valid-pixel mask and its
provenance.

    uvx --with numpy --with rasterio python spectral_indices.py --spec INDEX_SPEC.json --out-dir DIR

The spec (JSON, schema_version 1; assets/index-spec-example.json) names the index, the configuration, the analyst's
denominator tolerance with its rationale, the AOI, the aggregation rule when the bands have different native
resolutions, and per band role (green, red, nir, swir1, swir2) the reflectance GeoTIFF, its conversion provenance and
the provenance of its quality mask. Relative paths are read from the spec's directory.

Indices (index = (A - B) / (A + B), in float64):
- NDVI = (NIR - Red) / (NIR + Red)
- NDWI = (Green - NIR) / (Green + NIR), the definition of McFeeters (1996); other indices carry the same name
- MNDWI = (Green - SWIR1) / (Green + SWIR1)
- NDBI = (SWIR1 - NIR) / (SWIR1 + NIR)
- NDMI = (NIR - SWIR1) / (NIR + SWIR1)
- NBR = (NIR - SWIR2) / (NIR + SWIR2)

Bands: Sentinel-2 Green B3, Red B4, NIR B8, SWIR1 B11, SWIR2 B12; Landsat 4, 5, 7 green 2, red 3, nir08 4, swir16 5,
swir22 7; Landsat 8, 9 green 3, red 4, nir08 5, swir16 6, swir22 7. The configuration sentinel2_narrow_nir_b8a uses
B8A as NIR instead (another configuration of the index, recorded; B8 and B8A are not exchanged silently).

Inputs are checked before anything is computed, and the run stops on any failure: the conversion's status, the
SHA-256 of every reflectance file against its provenance, one product (and item) for every band, the band name and
number of each role, surface reflectance (not L1C, not Level-1, not surface temperature), a converted lossless state,
a float32 one-band file with NaN NoData and no scale or offset tags (the values are read as they are and never scaled
again), a quality mask applied in the conversion whose provenance is the one given, and the same quality rules (the
flags excluded, the QA files and the AOI of the masks) for every band.

Grids: the CRS of every file must be projected in metres (degrees, feet, an unknown unit and no CRS stop the run).
Bands on one grid are used without resampling. Each file's pixel size must be its band's native resolution (a
20 m band delivered on a 10 m grid is refused: it does not hold 10 m information). With different native
resolutions the output grid is the coarsest one; a finer band must nest in it exactly (one CRS, an integer factor,
an offset of whole fine pixels) and is averaged over each coarse pixel (area mean of the reflectance) before the
index; a block with any invalid fine pixel is invalid. No other resampling, no reprojection, no shift correction.

Denominator: a pixel with |A + B| <= denominator_tolerance is invalid. The tolerance is the analyst's, finite and
above 0, with a rationale; there is no default. Zero denominators and non-zero ones within the tolerance are counted
apart, and apart from the pixels whose inputs were missing. Negative reflectances are not set to 0 and the index is
not clipped to [-1, 1]; both are counted.

Outputs in DIR (which must not hold earlier outputs): spectral_index.tif (float32, NaN NoData), spectral_index_
valid_mask.tif (uint8, 1 valid, 0 excluded, no NoData) and spectral_index.json (the provenance). Exit status 0 when
written with valid pixels, 3 when written with no valid pixel (analysable false), 1 on a refusal (the provenance
then has status failed and no raster is written). An index of one acquisition is not evidence that indices of two
acquisitions may be compared. The value summary (median and percentiles) holds every valid index value in memory
(8 bytes per valid pixel); reading and writing go by strips.
"""
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quality_mask as qm  # noqa: E402
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 1
KIND = "spectral_index"
DEFINITION_VERSION = 1
ROLES = ("green", "red", "nir", "swir1", "swir2")
INDICES = {
    "NDVI": {"a": "nir", "b": "red", "definition": "Normalized Difference Vegetation Index (Rouse et al. 1974)",
             "measures": "the contrast of near-infrared and red reflectance: high for green leaves, which absorb red "
                         "and scatter near infrared",
             "limits": "not the amount of vegetation, biomass or health; saturates over dense canopies; soil, "
                       "water, snow and the view and sun angles change it; unstable where both bands are dark"},
    "NDWI": {"a": "green", "b": "nir", "definition": "Normalized Difference Water Index of McFeeters (1996), green "
                                                     "and near infrared; not Gao's (1996) NDWI of the same name, "
                                                     "which uses 0.86 and 1.24 um",
             "measures": "the contrast of green and near-infrared reflectance: high for open water",
             "limits": "not a water map: shadows, dark roofs and wet soil can look like water; turbid or shallow "
                       "water and vegetation in water lower it"},
    "MNDWI": {"a": "green", "b": "swir1", "definition": "Modified Normalized Difference Water Index (Xu 2006)",
              "measures": "the contrast of green and short-wave infrared (1.6 um) reflectance: high for open water",
              "limits": "not a water map: snow and some dark built surfaces also give high values; on Sentinel-2 it "
                        "is a 20 m quantity"},
    "NDBI": {"a": "swir1", "b": "nir", "definition": "Normalized Difference Built-up Index (Zha et al. 2003)",
             "measures": "the contrast of short-wave infrared (1.6 um) and near-infrared reflectance",
             "limits": "not a classification of built-up land: bare soil, dry vegetation and water also change it; "
                       "it is the negative of NDMI on the same bands and pixels"},
    "NDMI": {"a": "nir", "b": "swir1", "definition": "Normalized Difference Moisture Index as USGS defines it for "
                                                     "Landsat (NIR and SWIR1 near 1.6 um); related to, but not the "
                                                     "same as, Gao's (1996) NDWI of 0.86 and 1.24 um",
             "measures": "the contrast of near-infrared and short-wave infrared (1.6 um) reflectance, related to the "
                         "water content of the vegetation",
             "limits": "not the water content itself; soil, canopy structure and cover change it"},
    "NBR": {"a": "nir", "b": "swir2", "definition": "Normalized Burn Ratio (USGS Landsat NBR; Key and Benson)",
            "measures": "the contrast of near-infrared and short-wave infrared (2.2 um) reflectance, low after fire",
            "limits": "a burn severity needs two dates (dNBR), which this script does not compute; low values are "
                      "not only burns (water, bare soil, built-up land)"},
}
CONFIGURATIONS = {
    "standard": "Sentinel-2 NIR B8 (10 m, 833 nm, wide); Landsat nir08",
    "sentinel2_narrow_nir_b8a": "Sentinel-2 NIR B8A (20 m, 865 nm, narrow) instead of B8; Sentinel-2 only",
}
S2_ROLE = {"green": "B3", "red": "B4", "nir": "B8", "swir1": "B11", "swir2": "B12"}
LANDSAT_ROLE = {"green": "green", "red": "red", "nir": "nir08", "swir1": "swir16", "swir2": "swir22"}
S2_NATIVE_M = {"B1": 60, "B2": 10, "B3": 10, "B4": 10, "B5": 20, "B6": 20, "B7": 20, "B8": 10, "B8A": 20, "B9": 60,
               "B11": 20, "B12": 20}
LANDSAT_NATIVE_M = 30
SURFACE_LEVELS = ("L2A", "L2SP", "L2SR")
CONVERTED_STATES = ("raw_dn", "offset_applied_dn", "reflectance")
AGG_METHOD, AGG_RULE = "area_mean", "all_fine_pixels_valid"
OUTPUTS = ("spectral_index.tif", "spectral_index_valid_mask.tif", "spectral_index.json")
STRIP = 256
RES_TOL = 1e-9


class IndexSpecError(tr.SpecError):
    pass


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


# Definitions

def band_for(platform, role, configuration="standard"):
    """(band name, band number) that a role means on a platform, as to_reflectance.py records them."""
    p = str(platform).lower()
    if configuration not in CONFIGURATIONS:
        raise IndexSpecError([f"configuration {configuration!r} is not one of {sorted(CONFIGURATIONS)}"])
    if role not in ROLES:
        raise IndexSpecError([f"role {role!r} is not one of {ROLES}"])
    if p in tr.S2_PLATFORMS:
        name = "B8A" if configuration == "sentinel2_narrow_nir_b8a" and role == "nir" else S2_ROLE[role]
        return name, tr.S2_BAND_ID[name]
    if p in tr.LANDSAT_SENSOR:
        if configuration != "standard":
            raise IndexSpecError([f"configuration {configuration} is for Sentinel-2, not {p}"])
        name = LANDSAT_ROLE[role]
        return name, tr.landsat_band_number(p, name)
    raise IndexSpecError([f"unknown platform {platform!r}"])


def native_resolution(platform, band_name):
    p = str(platform).lower()
    if p in tr.S2_PLATFORMS:
        try:
            return float(S2_NATIVE_M[tr.s2_band(band_name)])
        except (tr.SpecError, KeyError):
            return None
    if p in tr.LANDSAT_SENSOR:
        return float(LANDSAT_NATIVE_M)
    return None


def normalized_difference(a, b, tolerance):
    """(A - B) / (A + B) in float64. Returns the index (NaN where an input is not finite or |A + B| <= tolerance),
    the zero-denominator pixels and the pixels with a non-zero denominator within the tolerance (both among the
    pixels whose inputs are finite)."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    finite = np.isfinite(a) & np.isfinite(b)
    den = np.where(finite, a + b, np.nan)
    zero = finite & (den == 0)
    within = finite & (den != 0) & (np.abs(den) <= tolerance)
    ok = finite & (np.abs(den) > tolerance)
    idx = np.full(a.shape, np.nan)
    idx[ok] = (a[ok] - b[ok]) / den[ok]
    return idx, zero, within


def aggregate_mean(fine, k):
    """The area mean of each k x k block of fine (float64), NaN where any fine pixel of the block is not finite;
    and the number of finite fine pixels per block."""
    fine = np.asarray(fine, dtype=np.float64)
    h, w = fine.shape[0] // k, fine.shape[1] // k
    blocks = fine[:h * k, :w * k].reshape(h, k, w, k)
    fin = np.isfinite(blocks)
    n = fin.sum(axis=(1, 3))
    s = np.where(fin, blocks, 0.0).sum(axis=(1, 3))
    return np.where(n == k * k, s / (k * k), np.nan), n


# The spec

def _text(path):
    return Path(path).read_text(encoding="utf-8")


def _file(path):
    return {"path": str(path), "sha256": tr._sha256(path)}


def _path(base, p):
    if not p:
        return None
    p = Path(p)
    return p if p.is_absolute() else base / p


def check_spec(spec):
    errors = []
    if not isinstance(spec, dict):
        raise IndexSpecError(["the spec is not a JSON object"])
    if spec.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version {spec.get('schema_version')} is not {SCHEMA_VERSION}")
    index = spec.get("index")
    if index not in INDICES:
        errors.append(f"index {index!r} is not one of {sorted(INDICES)} (others, such as EVI and SAVI, are not "
                      "implemented)")
    conf = spec.get("configuration", "standard")
    if conf not in CONFIGURATIONS:
        errors.append(f"configuration {conf!r} is not one of {sorted(CONFIGURATIONS)}")
    tol = spec.get("denominator_tolerance")
    if not isinstance(tol, dict):
        errors.append("denominator_tolerance {value, rationale} is required: there is no default")
    else:
        v = tol.get("value")
        if not (tr._finite_number(v) and v > 0):
            errors.append(f"denominator_tolerance value {v!r} must be a finite number above 0")
        if not (isinstance(tol.get("rationale"), str) and tol["rationale"].strip()):
            errors.append("denominator_tolerance needs a rationale (quantization, rounding, the uncertainty of the "
                          "atmospheric correction, the purpose)")
    bands = spec.get("bands")
    if index in INDICES:
        need = {INDICES[index]["a"], INDICES[index]["b"]}
        if not isinstance(bands, dict):
            errors.append(f"bands must map the roles {sorted(need)} to their files")
        else:
            if need - set(bands):
                errors.append(f"bands lacks the roles {sorted(need - set(bands))} that {index} needs")
            if set(bands) - need:
                errors.append(f"bands has the roles {sorted(set(bands) - need)} that {index} does not use")
    aoi = spec.get("aoi")
    if not isinstance(aoi, dict) or not ((aoi.get("whole_grid") is True and aoi.get("rationale"))
                                         or (aoi.get("path") and aoi.get("crs"))):
        errors.append("aoi must be stated: {whole_grid: true, rationale} or {path, crs} of GeoJSON polygons")
    agg = spec.get("aggregation")
    if agg is not None and not (isinstance(agg, dict) and agg.get("method") == AGG_METHOD and
                                agg.get("rule") == AGG_RULE and agg.get("rationale")):
        errors.append(f"aggregation must be {{method: {AGG_METHOD}, rule: {AGG_RULE}, rationale}}: the area mean of "
                      "the reflectance with every fine pixel valid is the only aggregation implemented")
    if errors:
        raise IndexSpecError(errors)
    return index, conf


def _mask_rules(mp):
    pol = mp.get("policy") or {}
    aoi = mp.get("aoi")
    return {"excluded": sorted(pol.get("excluded") or []), "always_excluded": sorted(pol.get("always_excluded") or []),
            "kept": sorted(pol.get("keep") or []), "qa_applied": sorted(mp.get("qa_applied") or []),
            "qa_files": sorted((r or {}).get("sha256") or "" for r in (mp.get("qa_assets") or {}).values()),
            "aoi": None if not aoi else {"sha256": aoi.get("sha256"), "rule": aoi.get("rule")}}


def load_band(role, entry, base, configuration):
    """The record of one role and the errors found in it."""
    import rasterio
    errors = []
    tag = f"role {role}"
    if not isinstance(entry, dict):
        return None, [f"{tag}: give reflectance, provenance and quality_mask_provenance"]
    rp, pp = _path(base, entry.get("reflectance")), _path(base, entry.get("provenance"))
    mpp = _path(base, entry.get("quality_mask_provenance"))
    for what, p in (("reflectance", rp), ("provenance", pp)):
        if p is None or not p.is_file():
            return None, [f"{tag}: the {what} file {p} does not exist"]
    prov = json.loads(_text(pp))
    with rasterio.open(rp) as src:
        grid = tr._grid(src)
        nodata = src.nodata
        crs_problems = metre_crs_errors(src.crs)
        filed = {"dtype": src.dtypes[0], "count": src.count,
                 "nodata": "NaN" if isinstance(nodata, float) and math.isnan(nodata) else nodata,
                 "scale_offset_tags": [src.scales[0], src.offsets[0]], "rotation": [src.transform.b,
                                                                                    src.transform.d]}
    platform = str(prov.get("platform")).lower()
    name, number = prov.get("band_name"), prov.get("band_number")
    rec = {"band_name": name, "band_number": number, "platform": platform, "product_id": prov.get("product_id"),
           "item_id": prov.get("item_id"), "provider": prov.get("provider"), "collection": prov.get("collection"),
           "asset_id": prov.get("asset_id"), "product_level": prov.get("product_level"),
           "processing_baseline": prov.get("processing_baseline"), "radiometric_state": prov.get("radiometric_state"),
           "preservation_state": prov.get("preservation_state"), "formula": prov.get("formula"),
           "coefficients": prov.get("coefficients"), "conversion_status": prov.get("status"),
           "native_resolution_m": native_resolution(platform, name), "file_resolution_m": abs(grid["transform"][0]),
           "grid": grid, "file": filed, "crs_in_metres": not crs_problems,
           "files": {"reflectance": _file(rp), "provenance": _file(pp),
                     "quality_mask_provenance": _file(mpp) if mpp is not None and mpp.is_file() else None},
           "quality_mask_applied": prov.get("quality_mask_applied") is True}
    if prov.get("status") != "ok":
        errors.append(f"{tag}: the conversion status is {prov.get('status')!r}, not ok")
    if rec["files"]["reflectance"]["sha256"] != (prov.get("output") or {}).get("sha256"):
        errors.append(f"{tag}: the reflectance file's SHA-256 is not the output recorded in its provenance (changed, "
                      "or another file)")
    if prov.get("grid") != grid:
        errors.append(f"{tag}: the file's grid is not the grid in its provenance")
    if str(name).lower() in tr.LANDSAT_ST:
        errors.append(f"{tag}: {name} is surface temperature, not surface reflectance")
    if rec["product_level"] not in SURFACE_LEVELS:
        errors.append(f"{tag}: the product level {rec['product_level']!r} is not surface reflectance "
                      f"({SURFACE_LEVELS}); L1C and Level-1 are not handled")
    if rec["radiometric_state"] not in CONVERTED_STATES:
        errors.append(f"{tag}: the radiometric state {rec['radiometric_state']!r} was not converted to reflectance")
    if rec["preservation_state"] != "lossless":
        errors.append(f"{tag}: the preservation state {rec['preservation_state']!r} is not lossless")
    if not rec["formula"] or not (rec["coefficients"] or {}).get("source"):
        errors.append(f"{tag}: the provenance records no conversion formula or coefficient source")
    if filed["dtype"] != "float32" or filed["count"] != 1 or filed["nodata"] != "NaN":
        errors.append(f"{tag}: the file is {filed['dtype']} with {filed['count']} band(s) and NoData "
                      f"{filed['nodata']}, not one band of float32 reflectance with NaN NoData (DNs are not "
                      "accepted)")
    if filed["scale_offset_tags"] != [1.0, 0.0]:
        errors.append(f"{tag}: the file carries scale and offset tags {filed['scale_offset_tags']}; converted "
                      "reflectance has none, and it is never scaled again")
    if filed["rotation"] != [0.0, 0.0]:
        errors.append(f"{tag}: the grid is rotated")
    # the band and its role
    try:
        want = band_for(platform, role, configuration)
        got = (tr.s2_band(name) if platform in tr.S2_PLATFORMS else name, number)
        if got != want:
            errors.append(f"{tag}: the band is {name} (number {number}) of {platform}; the role {role} is {want[0]} "
                          f"(number {want[1]}) in the configuration {configuration}")
        rec["expected_band"] = {"name": want[0], "number": want[1]}
    except tr.SpecError as e:
        errors += [f"{tag}: {x}" for x in (e.args[0] if isinstance(e.args[0], list) else [str(e)])]
    if crs_problems:
        errors += [f"{tag}: {x}" for x in crs_problems]
    elif rec["native_resolution_m"] is None:
        errors.append(f"{tag}: the native resolution of {name} on {platform} is not known")
    elif abs(rec["file_resolution_m"] - rec["native_resolution_m"]) > RES_TOL or \
            abs(abs(grid["transform"][4]) - rec["native_resolution_m"]) > RES_TOL:
        errors.append(f"{tag}: the file's pixel ({rec['file_resolution_m']} m) is not the native resolution of "
                      f"{name} ({rec['native_resolution_m']} m); a band resampled to a finer grid does not hold "
                      "finer information, and other resolutions are not handled")
    # the quality mask applied in the conversion
    qrec = prov.get("quality_mask") or {}
    if not rec["quality_mask_applied"]:
        errors.append(f"{tag}: no checked quality mask was applied in the conversion (quality_mask_applied is not "
                      "true)")
    if mpp is None or not mpp.is_file():
        errors.append(f"{tag}: the quality mask provenance is not given or does not exist")
        rec["quality_mask"] = None
    else:
        mp = json.loads(_text(mpp))
        if rec["files"]["quality_mask_provenance"]["sha256"] != qrec.get("provenance_sha256"):
            errors.append(f"{tag}: the quality mask provenance given is not the one applied in the conversion "
                          "(SHA-256)")
        if mp.get("kind") != "quality_mask" or mp.get("status") != "ok":
            errors.append(f"{tag}: the quality mask provenance is {mp.get('kind')!r} with status {mp.get('status')!r}")
        if mp.get("product_id") != rec["product_id"]:
            errors.append(f"{tag}: the quality mask is of {mp.get('product_id')}, the band of {rec['product_id']}")
        applied = (prov.get("external_mask") or {}).get("sha256")
        if (mp.get("output") or {}).get("sha256") != applied:
            errors.append(f"{tag}: the quality mask in its provenance is not the mask file the conversion applied "
                          "(SHA-256)")
        rec["quality_mask"] = {"policy_name": (mp.get("policy") or {}).get("name"),
                               "policy_rationale": (mp.get("policy") or {}).get("rationale"),
                               "rules": _mask_rules(mp), "resampling": mp.get("resampling"),
                               "processing_baseline": mp.get("processing_baseline"),
                               "valid_by_qa": (mp.get("pixels") or {}).get("valid")}
    return {**rec, "_path": rp}, errors


def check_bands(recs):
    errors = []
    ids = {(r["product_id"], r["item_id"], r["provider"], r["collection"], r["platform"],
            r["processing_baseline"]) for r in recs.values()}
    if len(ids) > 1:
        errors.append(f"the bands come from more than one product, item or processing: {sorted(map(str, ids))}; "
                      "an index is computed from the bands of one acquisition and one product")
    rules = {json.dumps(r["quality_mask"]["rules"], sort_keys=True) for r in recs.values() if r["quality_mask"]}
    if len(rules) > 1:
        errors.append("the quality masks of the bands differ in their rules (the flags excluded or kept, the QA files "
                      f"or the AOI): the policies must be the same for every band ({sorted(rules)})")
    return errors


def output_grid(recs, aggregation):
    """The output grid (the coarsest native resolution) and, per role, how its file maps onto it."""
    errors = []
    crs = {r["grid"]["crs"] for r in recs.values()}
    if len(crs) > 1:
        raise IndexSpecError([f"the bands are in different CRS {sorted(map(str, crs))}: no reprojection"])
    coarse = max(r["native_resolution_m"] for r in recs.values())
    coarse_grids = {json.dumps(r["grid"], sort_keys=True) for r in recs.values() if r["native_resolution_m"] == coarse}
    if len(coarse_grids) > 1:
        raise IndexSpecError([f"the {coarse} m bands are on different grids: no resampling or shift correction"])
    g = json.loads(next(iter(coarse_grids)))
    a, _, x0, _, e, y0 = g["transform"]
    plan = {}
    for role, r in recs.items():
        fg = r["grid"]
        fa, _, fx0, _, fe, fy0 = fg["transform"]
        if r["native_resolution_m"] == coarse:
            plan[role] = {"factor": 1, "col_off": 0, "row_off": 0}
            continue
        k = a / fa
        col, row = (x0 - fx0) / fa, (fy0 - y0) / abs(fe)
        if abs(k - round(k)) > 1e-9 or abs(abs(e) / abs(fe) - k) > 1e-9 or round(k) < 2:
            errors.append(f"role {role}: the {fa} m grid does not nest in the {a} m output grid by an integer factor")
            continue
        if abs(col - round(col)) > 1e-6 or abs(row - round(row)) > 1e-6:
            errors.append(f"role {role}: the {fa} m grid is offset from the {a} m output grid by ({col:g}, {row:g}) "
                          "fine pixels, not whole pixels (a half-pixel shift is not corrected)")
            continue
        k, col, row = int(round(k)), int(round(col)), int(round(row))
        if col < 0 or row < 0 or col + k * g["width"] > fg["width"] or row + k * g["height"] > fg["height"]:
            errors.append(f"role {role}: the {fa} m grid does not cover the {a} m output grid")
            continue
        plan[role] = {"factor": k, "col_off": col, "row_off": row}
    if any(p["factor"] > 1 for p in plan.values()) and aggregation is None:
        errors.append(f"the bands have native resolutions {sorted({r['native_resolution_m'] for r in recs.values()})}"
                      f" m: give aggregation {{method: {AGG_METHOD}, rule: {AGG_RULE}, rationale}}; there is no "
                      "implicit resampling")
    if errors:
        raise IndexSpecError(errors)
    return g, plan, coarse


# Computing

def compute(spec, recs, grid, plan, geoms, index_tmp, mask_tmp):
    import rasterio
    from affine import Affine
    from rasterio.features import geometry_mask
    from rasterio.windows import Window
    ia, ib = INDICES[spec["index"]]["a"], INDICES[spec["index"]]["b"]
    tol = float(spec["denominator_tolerance"]["value"])
    width, height = grid["width"], grid["height"]
    transform = Affine(*grid["transform"])
    roles = (ia, ib)
    c = dict.fromkeys(("total", "outside_aoi", "inside_aoi", "valid", "invalid", "input_invalid",
                       "denominator_invalid"), 0)
    by_role = dict.fromkeys(roles, 0)
    blocks = {r: {"complete": 0, "partial": 0, "empty": 0} for r in roles if plan[r]["factor"] > 1}
    dg_in = dict.fromkeys(("pixels", "denominator_zero", "denominator_nonzero_within_tolerance",
                           "denominator_negative", "negative_reflectance"), 0)
    dg_in["negative_reflectance_by_role"] = dict.fromkeys(roles, 0)
    dg_ok = dict.fromkeys(("pixels", "denominator_negative", "negative_reflectance", "index_below_minus_one",
                           "index_above_one"), 0)
    values = []
    srcs = {r: rasterio.open(recs[r]["_path"]) for r in roles}
    prof = {"driver": "GTiff", "count": 1, "crs": grid["crs"], "transform": transform, "width": width,
            "height": height, "compress": "deflate"}
    try:
        with rasterio.open(index_tmp, "w", dtype="float32", nodata=float("nan"), **prof) as di, \
                rasterio.open(mask_tmp, "w", dtype="uint8", **prof) as dm:
            for r0 in range(0, height, STRIP):
                h = min(STRIP, height - r0)
                inside = np.ones((h, width), bool)
                if geoms is not None:
                    inside = geometry_mask(geoms, out_shape=(h, width), invert=True, all_touched=False,
                                           transform=transform @ Affine.translation(0, r0))
                data = {}
                for r in roles:
                    p = plan[r]
                    k = p["factor"]
                    w = Window(p["col_off"], p["row_off"] + r0 * k, width * k, h * k)
                    v = srcs[r].read(1, window=w).astype(np.float64)
                    if k > 1:
                        v, n = aggregate_mean(v, k)
                        blocks[r]["complete"] += int((inside & (n == k * k)).sum())
                        blocks[r]["partial"] += int((inside & (n > 0) & (n < k * k)).sum())
                        blocks[r]["empty"] += int((inside & (n == 0)).sum())
                    data[r] = v
                A, B = data[ia], data[ib]
                fin = np.isfinite(A) & np.isfinite(B)
                idx, zero, within = normalized_difference(A, B, tol)
                idx[~inside] = np.nan
                ok = inside & np.isfinite(idx)
                inp = inside & fin
                c["total"] += inside.size
                c["inside_aoi"] += int(inside.sum())
                c["outside_aoi"] += int((~inside).sum())
                c["valid"] += int(ok.sum())
                c["invalid"] += int((inside & ~ok).sum())
                c["input_invalid"] += int((inside & ~fin).sum())
                c["denominator_invalid"] += int((inside & (zero | within)).sum())
                for r in roles:
                    by_role[r] += int((inside & ~np.isfinite(data[r])).sum())
                with np.errstate(invalid="ignore"):
                    neg_den = (A + B) < 0
                    neg = {r: data[r] < 0 for r in roles}
                any_neg = neg[ia] | neg[ib]
                dg_in["pixels"] += int(inp.sum())
                dg_in["denominator_zero"] += int((inside & zero).sum())
                dg_in["denominator_nonzero_within_tolerance"] += int((inside & within).sum())
                dg_in["denominator_negative"] += int((inp & neg_den).sum())
                dg_in["negative_reflectance"] += int((inp & any_neg).sum())
                for r in roles:
                    dg_in["negative_reflectance_by_role"][r] += int((inp & neg[r]).sum())
                dg_ok["pixels"] += int(ok.sum())
                dg_ok["denominator_negative"] += int((ok & neg_den).sum())
                dg_ok["negative_reflectance"] += int((ok & any_neg).sum())
                with np.errstate(invalid="ignore"):
                    dg_ok["index_below_minus_one"] += int((ok & (idx < -1)).sum())
                    dg_ok["index_above_one"] += int((ok & (idx > 1)).sum())
                values.append(idx[ok])
                win = Window(0, r0, width, h)
                di.write(idx.astype(np.float32), 1, window=win)
                dm.write(ok.astype(np.uint8), 1, window=win)
            di.scales, di.offsets = (1.0,), (0.0,)
            di.update_tags(SPECTRAL_INDEX=spec["index"], SPECTRAL_INDEX_FORMULA=formula(spec["index"]),
                           SPECTRAL_INDEX_CONFIGURATION=spec.get("configuration", "standard"),
                           SPECTRAL_INDEX_DEFINITION_VERSION=str(DEFINITION_VERSION))
            dm.update_tags(VALUES="1 valid index, 0 excluded (outside the AOI, missing input, or the denominator)")
    finally:
        for s in srcs.values():
            s.close()
    ok_sum = c["valid"] + c["invalid"] == c["inside_aoi"] and c["total"] == c["outside_aoi"] + c["inside_aoi"] \
        and c["invalid"] == c["input_invalid"] + c["denominator_invalid"] and c["total"] == width * height \
        and c["denominator_invalid"] == dg_in["denominator_zero"] + dg_in["denominator_nonzero_within_tolerance"] \
        and dg_in["pixels"] == c["valid"] + c["denominator_invalid"]
    if not ok_sum:
        raise IndexSpecError([f"pixel accounting failed: {c}, {dg_in}"])
    c["input_invalid_by_role"] = by_role
    c["valid_fraction_in_aoi"] = c["valid"] / c["inside_aoi"] if c["inside_aoi"] else None
    v = np.concatenate(values) if values else np.zeros(0)
    if v.size:
        q = np.percentile(v, [1, 5, 50, 95, 99])
        stats = {"count": int(v.size), "min": float(v.min()), "max": float(v.max()), "mean": float(v.mean()),
                 "median": float(q[2]), "p01": float(q[0]), "p05": float(q[1]), "p95": float(q[3]), "p99": float(q[4])}
    else:
        stats = {"count": 0, **dict.fromkeys(("min", "max", "mean", "median", "p01", "p05", "p95", "p99"))}
    stats["note"] = "of the valid pixels, from the float64 values before they are stored as float32"
    return c, {"input_valid": dg_in, "valid": dg_ok}, stats, blocks


def formula(index):
    d = INDICES[index]
    return f"({d['a']} - {d['b']}) / ({d['a']} + {d['b']})"


# The run

def run(spec_path, out_dir):
    from rasterio.crs import CRS
    spec_path = Path(spec_path)
    base = spec_path.parent
    spec = json.loads(_text(spec_path))
    index, conf = check_spec(spec)
    recs, errors = {}, []
    for role in (INDICES[index]["a"], INDICES[index]["b"]):
        rec, errs = load_band(role, spec["bands"][role], base, conf)
        errors += errs
        if rec is not None:
            recs[role] = rec
    if len(recs) < 2:
        raise IndexSpecError(errors)
    errors += check_bands(recs)
    if all(r["native_resolution_m"] and r["crs_in_metres"] for r in recs.values()):
        try:
            grid, plan, coarse = output_grid(recs, spec.get("aggregation"))
        except IndexSpecError as e:
            errors += e.args[0]
    if errors:
        raise IndexSpecError(errors)
    aoi = spec["aoi"]
    geoms = None
    aoi_rec = {"whole_grid": True, "rationale": aoi.get("rationale")}
    if not aoi.get("whole_grid"):
        ap = _path(base, aoi["path"])
        if not ap.is_file():
            raise IndexSpecError([f"the AOI {ap} does not exist"])
        if CRS.from_user_input(aoi["crs"]) != CRS.from_user_input(grid["crs"]):
            raise IndexSpecError([f"the AOI CRS {aoi['crs']} is not the grid CRS {grid['crs']}"])
        geoms = qm._aoi_geometries(ap)
        aoi_rec = {**_file(ap), "crs": aoi["crs"], "rationale": aoi.get("rationale"),
                   "rule": "pixel centre inside the polygon (GDAL rasterize, all_touched false), on the output grid"}
    out_dir = Path(out_dir)
    index_tmp = out_dir / "spectral_index.partial.tif"
    mask_tmp = out_dir / "spectral_index_valid_mask.partial.tif"
    pixels, diagnostics, values, blocks = compute(spec, recs, grid, plan, geoms, index_tmp, mask_tmp)
    return {"spec": spec, "spec_path": spec_path, "index": index, "configuration": conf, "recs": recs,
            "grid": grid, "plan": plan, "coarse": coarse, "aoi": aoi_rec, "pixels": pixels,
            "diagnostics": diagnostics, "values": values, "blocks": blocks, "index_tmp": index_tmp,
            "mask_tmp": mask_tmp}


def record(res, out_dir, run_at):
    d = INDICES[res["index"]]
    recs = res["recs"]
    first = recs[d["a"]]
    tol = res["spec"]["denominator_tolerance"]
    applied = any(p["factor"] > 1 for p in res["plan"].values())
    inputs = [{"role": "spec", **_file(res["spec_path"])}]
    for role, r in recs.items():
        for what, f in r["files"].items():
            if f:
                inputs.append({"role": f"{role}/{what}", **f})
    if res["aoi"].get("path"):
        inputs.append({"role": "aoi", "path": res["aoi"]["path"], "sha256": res["aoi"]["sha256"]})
    bands = {role: {k: v for k, v in r.items() if not k.startswith("_") and k != "quality_mask"}
             for role, r in recs.items()}
    for role in bands:
        bands[role]["aggregated"] = res["plan"][role]["factor"] > 1
    out_dir = Path(out_dir)
    return {
        "kind": KIND, "schema_version": SCHEMA_VERSION, "status": "ok", "errors": [],
        "index": {"name": res["index"], "definition": d["definition"], "definition_version": DEFINITION_VERSION,
                  "formula": formula(res["index"]), "numerator": f"{d['a']} - {d['b']}",
                  "denominator": f"{d['a']} + {d['b']}", "configuration": res["configuration"],
                  "configuration_meaning": CONFIGURATIONS[res["configuration"]], "arithmetic": "float64",
                  "rationale": res["spec"].get("rationale")},
        "product_id": first["product_id"], "item_id": first["item_id"], "platform": first["platform"],
        "provider": first["provider"], "collection": first["collection"],
        "processing_baseline": first["processing_baseline"], "product_level": first["product_level"],
        "bands": bands,
        "quality_mask": {"policy": {"name": first["quality_mask"]["policy_name"],
                                    "rationale": first["quality_mask"]["policy_rationale"],
                                    **first["quality_mask"]["rules"]},
                         "per_role": {role: {"resampling": r["quality_mask"]["resampling"],
                                             "valid_by_qa": r["quality_mask"]["valid_by_qa"]}
                                      for role, r in recs.items()},
                         "note": "every band's mask excludes the same flags from the same QA files; the masks are "
                                 "the producer's classification, not checked against the ground"},
        "output_grid": {**res["grid"], "resolution_m": abs(res["grid"]["transform"][0]),
                        "rule": "the coarsest native resolution of the bands used"},
        "aggregation": {"applied": applied, "method": AGG_METHOD if applied else "none",
                        "rule": AGG_RULE if applied else None, "factor": max(p["factor"] for p in res["plan"].values()),
                        "rationale": (res["spec"].get("aggregation") or {}).get("rationale"),
                        "order": "the reflectance is averaged over each output pixel first, then the index is "
                                 "computed; the mean of a fine index is not the same quantity",
                        "roles": {role: {"native_resolution_m": recs[role]["native_resolution_m"],
                                         "aggregated": p["factor"] > 1, "factor": p["factor"],
                                         "offset_fine_pixels": [p["col_off"], p["row_off"]],
                                         **({"blocks": res["blocks"][role],
                                             "blocks_note": "output pixels inside the AOI: complete (every fine "
                                                            "pixel valid), partial and empty; only complete blocks "
                                                            "are averaged"} if role in res["blocks"] else {})}
                                  for role, p in res["plan"].items()}},
        "denominator_tolerance": {"value": tol["value"], "rationale": tol["rationale"],
                                  "rule": "invalid where |A + B| <= value; a floating-point guard against division "
                                          "by zero alone would be |A + B| == 0"},
        "aoi": res["aoi"], "pixels": res["pixels"], "diagnostics": res["diagnostics"],
        "diagnostics_note": "input_valid: inside the AOI with every input valid; valid: the final valid pixels. "
                            "Negative reflectances are kept (not set to 0) and the index is not clipped to [-1, 1]",
        "values": res["values"], "analysable": res["pixels"]["valid"] > 0,
        "analysable_note": None if res["pixels"]["valid"] > 0 else "no valid index inside the AOI",
        "interpretation": {"measures": d["measures"], "limits": d["limits"],
                           "note": "an index value is a property of the reflectance, not of the ground; agreement "
                                   "with land cover is not checked, and no threshold or classification accuracy is "
                                   "implied"},
        "single_acquisition": {
            "note": "an index of one acquisition; computing it for two dates is not evidence that a comparison of "
                    "the two is valid",
            "a later comparison must match": ["a comparability verdict (compare_scenes.py) of the same reflectance "
                                              "files", "the reflectance file of each role and date",
                                              "the index, its definition version and configuration",
                                              "the output grid and the aggregation rule",
                                              "the denominator tolerance", "the final valid pixels"]},
        "inputs": inputs,
        "outputs": {"index": {"path": str(out_dir / OUTPUTS[0]), "sha256": tr._sha256(res["index_tmp"]),
                              "dtype": "float32", "nodata": "NaN"},
                    "valid_mask": {"path": str(out_dir / OUTPUTS[1]), "sha256": tr._sha256(res["mask_tmp"]),
                                   "dtype": "uint8", "values": {"0": "excluded", "1": "valid index"},
                                   "nodata": None}},
        "unverified": ["the alignment of the bands within the product is the producer's",
                       "the quality masks are the producer's classification",
                       "agreement of the index with land cover or field data",
                       "the uncertainty of the atmospheric correction behind the tolerance"],
        "run_at": run_at, "versions": tr._versions(), "spec": tr._jsonable(res["spec"])}


def write_outputs(res, out_dir, run_at):
    out_dir = Path(out_dir)
    rec = record(res, out_dir, run_at)
    prov = out_dir / OUTPUTS[2]
    ptmp = prov.with_name(prov.name + ".partial")
    temps = [(ptmp, prov), (res["index_tmp"], out_dir / OUTPUTS[0]), (res["mask_tmp"], out_dir / OUTPUTS[1])]
    placed = []
    try:
        tr._write_json(ptmp, rec)
        for tmp, final in temps:
            os.replace(tmp, final)
            placed.append(final)
        return rec
    except BaseException:
        for tmp, _ in temps:
            Path(tmp).unlink(missing_ok=True)
        for p in placed:
            p.unlink(missing_ok=True)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    spec_path = Path(os.path.abspath(a.spec))
    out_dir = Path(os.path.abspath(a.out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    names = list(OUTPUTS) + ["spectral_index.partial.tif", "spectral_index_valid_mask.partial.tif",
                             "spectral_index.json.partial"]
    there = [n for n in names if (out_dir / n).exists()]
    if there:
        print(f"{out_dir} already holds {there}; choose an empty directory (nothing was written)", file=sys.stderr)
        return 1
    spec = None
    try:
        spec = json.loads(_text(spec_path))
        res = run(spec_path, out_dir)
        rec = write_outputs(res, out_dir, run_at)
        print(json.dumps({"index": rec["index"]["name"], "pixels": {k: rec["pixels"][k] for k in (
            "inside_aoi", "valid", "input_invalid", "denominator_invalid")}, "analysable": rec["analysable"]},
                         allow_nan=False))
        return 0 if rec["analysable"] else 3
    except Exception as e:
        for n in ("spectral_index.partial.tif", "spectral_index_valid_mask.partial.tif"):
            (out_dir / n).unlink(missing_ok=True)
        reasons = e.args[0] if isinstance(e, tr.SpecError) and isinstance(e.args[0], list) else \
            [f"{type(e).__name__}: {e}"]
        failed = {"kind": KIND, "schema_version": SCHEMA_VERSION, "status": "failed", "errors": reasons,
                  "outputs": None, "run_at": run_at, "versions": tr._versions(),
                  "spec": tr._jsonable(spec) if isinstance(spec, dict) else None}
        try:
            tr._put_json(out_dir / OUTPUTS[2], failed)
        except Exception as w:
            print(f"could not write the failure record: {type(w).__name__}: {w}", file=sys.stderr)
        print("refused:\n- " + "\n- ".join(reasons), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
