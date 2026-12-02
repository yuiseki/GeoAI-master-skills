"""Convert one band of an optical satellite product from its stored values to surface reflectance, after checking a
conversion spec written by the analyst against the product's metadata and the file, and write the provenance.

    uvx --with numpy --with rasterio python to_reflectance.py IN.tif --spec SPEC.json --out OUT.tif \
        --provenance PROV.json [--metadata MTD_MSIL2A.xml|MTL.json] [--mask VALID.tif [--mask-provenance MASK.json]]

Products: Sentinel-2 L2A, and Landsat 4, 5, 7, 8, 9 Collection 2 Level-2 surface reflectance bands. Not L1C, not
Landsat Level-1, not surface temperature.

The spec (JSON, schema_version 1; assets/spec-example-*.json) states what the file is: the provider and the asset,
the product, the band, the radiometric state of the stored values (raw_dn, offset_applied_dn, reflectance; unknown and
conflict stop the run), whether the values are preserved (lossless; clipped and unknown stop the run), the normalized
coefficients (reflectance = value * scale + offset), the fill values, where the coefficients come from, the evidence
for the state, and any metadata conflict with how it was resolved (an unresolved one stops the run). The script does
not decide the state; it checks that the spec is consistent:

- Sentinel-2: scale = 1 / BOA_QUANTIFICATION_VALUE; offset = BOA_ADD_OFFSET of the band / that value for raw_dn, 0 for
  offset_applied_dn. From processing baseline 04.00 (compared as numbers) the band's offset must be given; before it
  the band has none. The acquisition date plays no part.
- Landsat: scale and offset equal REFLECTANCE_MULT_BAND_n and REFLECTANCE_ADD_BAND_n of the band, whose number
  depends on the sensor (red is band 3 on TM and ETM+, band 4 on OLI).
- With --metadata, the product ID, the processing baseline or level, and the coefficients must equal the spec.
- The file must have a CRS and one band; DN states need an integer type, reflectance a float type; scale or offset
  tags in the file must equal the spec.

Fill values, the file's NoData, non-finite values, pixels outside the file's own mask band (GDAL per-dataset mask or
alpha, read with read_masks) and pixels where the optional external mask is 0 are invalid before converting; every
pixel is valid or invalid. DN specs must list the product's fill 0 in fill_values; reflectance specs must not (0 is a
valid reflectance). The external mask must be one band of 0 (drop) and 1 (keep) on the input's grid, finite, with no
missing pixel; it is recorded as applied with its SHA-256, and it is not a quality mask (quality_mask_applied: false).
With --mask-provenance, the provenance of a mask made by quality_mask.py, the mask is a quality mask only when its
SHA-256, a successful run, the product, the platform, the grid, the band and the recorded evidence that the QA and
the image come from one product all agree; then quality_mask_applied is true and the provenance keeps the policy and
the count of pixels the QA kept apart from the count left after the conversion. Anything else stops the run.

Valid values are converted in float64 and written as float32 with NaN as NoData, on the input's grid (no reprojection
or resampling), with no scale or offset tags. Negative reflectance and reflectance above 1 are kept and counted, never
clipped or dropped. The file is processed in strips of rows, so its size is limited by disk, not memory.

The provenance JSON records the input and output (SHA-256), the spec, the coefficients and formula, the states and
their evidence, the conflicts and resolutions, the grid, the pixel accounting, reflectance minimum, maximum and mean
(null when no pixel is valid), the run time, the library versions, and quality_mask_applied.

The output and the provenance may not be the same file as the input, the spec, the metadata, the mask or each other
(symlinks and hardlinks included). Both are written to temporary files and renamed, the provenance first, so an
output never stands without its provenance; if either step fails, the earlier output and provenance stay as they were.
On failure the provenance has status "failed" and the reasons; when an earlier output and provenance already exist,
the failure goes to PROV.failed.json beside them instead. Exit status 1 on a refusal, 2 when the provenance path
overlaps another path (nothing is written).

A converted value is surface reflectance as the product defines it. It does not say that the atmospheric correction
is good, that clouds are removed, that two images can be compared, or that an index from it is stable.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import platform as _platform
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

SCHEMA_VERSION = 1
STATES = ("raw_dn", "offset_applied_dn", "reflectance", "unknown", "conflict")
PRESERVATION = ("lossless", "clipped", "unknown")
REQUIRED = ("schema_version", "provider", "api_version", "collection", "item_id", "asset_id", "product_id", "platform",
            "product_level", "processing_baseline", "band_name", "band_number", "radiometric_state",
            "preservation_state", "scale", "offset", "fill_values", "coefficient_source", "state_evidence")
S2_PLATFORMS = ("sentinel-2a", "sentinel-2b", "sentinel-2c", "sentinel-2d")
S2_BAND_ID = {"B1": 0, "B2": 1, "B3": 2, "B4": 3, "B5": 4, "B6": 5, "B7": 6, "B8": 7, "B8A": 8, "B9": 9, "B10": 10,
              "B11": 11, "B12": 12}
LANDSAT_SENSOR = {"landsat-4": "tm", "landsat-5": "tm", "landsat-7": "etm", "landsat-8": "oli", "landsat-9": "oli"}
LANDSAT_PREFIX = {"landsat-4": "LT04", "landsat-5": "LT05", "landsat-7": "LE07", "landsat-8": "LC08", "landsat-9": "LC09"}
LANDSAT_SR = {
    "tm": {"blue": 1, "green": 2, "red": 3, "nir08": 4, "swir16": 5, "swir22": 7},
    "etm": {"blue": 1, "green": 2, "red": 3, "nir08": 4, "swir16": 5, "swir22": 7},
    "oli": {"coastal": 1, "blue": 2, "green": 3, "red": 4, "nir08": 5, "swir16": 6, "swir22": 7},
}
LANDSAT_ST = {"lwir", "lwir11", "st_b6", "st_b10", "temperature"}
TOL = 1e-12
STRIP = 512


class SpecError(Exception):
    pass


def _finite_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _close(a, b):
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def parse_baseline(text):
    m = re.fullmatch(r"\s*(\d+)\.(\d+)\s*", str(text))
    if not m:
        raise SpecError(f"processing baseline {text!r} is not of the form NN.NN")
    return int(m.group(1)), int(m.group(2))


def s2_band(name):
    m = re.fullmatch(r"B0*(\d+)(A?)", str(name).upper())
    if not m:
        raise SpecError(f"band {name!r} is not a Sentinel-2 band name")
    return f"B{int(m.group(1))}{m.group(2)}"


def landsat_band_number(platform, band):
    if platform not in LANDSAT_SENSOR:
        raise SpecError(f"unknown platform {platform!r}: one of {sorted(LANDSAT_SENSOR)}")
    if str(band).lower() in LANDSAT_ST:
        raise SpecError(f"{band} is surface temperature, not surface reflectance")
    table = LANDSAT_SR[LANDSAT_SENSOR[platform]]
    if band not in table:
        raise SpecError(f"{band} is not a surface reflectance band of {platform}: {sorted(table)}")
    return table[band]


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_s2_metadata(xml_bytes):
    """PRODUCT_URI, PROCESSING_BASELINE, BOA_QUANTIFICATION_VALUE and BOA_ADD_OFFSET per band (by band_id, named
    through Spectral_Information) from the product metadata (MTD_MSIL2A.xml)."""
    root = ET.fromstring(xml_bytes)
    out = {"product_uri": None, "processing_baseline": None, "quantification_value": None, "band_offsets": {}}
    names, offsets = {}, {}
    for e in root.iter():
        tag = _local(e.tag)
        if tag == "PRODUCT_URI":
            out["product_uri"] = (e.text or "").strip()
        elif tag == "PROCESSING_BASELINE":
            out["processing_baseline"] = (e.text or "").strip()
        elif tag == "BOA_QUANTIFICATION_VALUE":
            out["quantification_value"] = float(e.text)
        elif tag == "BOA_ADD_OFFSET":
            offsets[int(e.get("band_id"))] = float(e.text)
        elif tag == "Spectral_Information" and e.get("bandId") is not None:
            names[int(e.get("bandId"))] = e.get("physicalBand")
    by_id = {v: k for k, v in S2_BAND_ID.items()}
    for i, v in offsets.items():
        name = names.get(i, by_id.get(i))
        if name is None or S2_BAND_ID.get(name) != i:
            raise SpecError(f"band_id {i} is named {name!r} in the metadata, not the band with that id")
        out["band_offsets"][name] = v
    return out


def parse_landsat_mtl(obj):
    m = obj["LANDSAT_METADATA_FILE"]
    pc, ia = m.get("PRODUCT_CONTENTS", {}), m.get("IMAGE_ATTRIBUTES", {})
    sr = m.get("LEVEL2_SURFACE_REFLECTANCE_PARAMETERS", {})
    mult = {int(k.rsplit("_", 1)[1]): float(v) for k, v in sr.items() if k.startswith("REFLECTANCE_MULT_BAND_")}
    add = {int(k.rsplit("_", 1)[1]): float(v) for k, v in sr.items() if k.startswith("REFLECTANCE_ADD_BAND_")}
    sc = ia.get("SPACECRAFT_ID", "")
    return {"product_id": pc.get("LANDSAT_PRODUCT_ID"), "processing_level": pc.get("PROCESSING_LEVEL"),
            "platform": sc.lower().replace("_", "-") if sc else None, "mult": mult, "add": add}


def check_spec(spec, metadata=None):
    """The spec's errors (a list; empty when it can be used) and the coefficients it implies."""
    errors = []
    missing = [k for k in REQUIRED if k not in spec]
    if missing:
        return [f"the spec lacks {missing}"], None
    if spec["schema_version"] != SCHEMA_VERSION:
        errors.append(f"schema_version {spec['schema_version']} is not {SCHEMA_VERSION}")
    state, keep = spec["radiometric_state"], spec["preservation_state"]
    if state not in STATES:
        errors.append(f"radiometric_state {state!r} is not one of {STATES}")
    elif state in ("unknown", "conflict"):
        errors.append(f"radiometric_state is {state}: decide it from the evidence (dataset card rules) before "
                      "converting")
    if keep not in PRESERVATION:
        errors.append(f"preservation_state {keep!r} is not one of {PRESERVATION}")
    elif keep == "clipped":
        errors.append("preservation_state is clipped: values were lost in distribution (e.g. DN <= 1000 stored as 1); "
                      "use an asset that keeps the product's DNs")
    elif keep == "unknown":
        errors.append("preservation_state is unknown: show that no values were lost before converting")
    for c in spec.get("conflicts") or []:
        if not (isinstance(c, dict) and c.get("resolution") and c.get("evidence")):
            errors.append(f"unresolved conflict {c!r}: give its resolution and evidence")
    if not spec["state_evidence"]:
        errors.append("state_evidence is empty")
    if not spec["coefficient_source"]:
        errors.append("coefficient_source is empty")
    if not (_finite_number(spec["scale"]) and _finite_number(spec["offset"])):
        errors.append(f"scale {spec['scale']} and offset {spec['offset']} must be finite numbers")
    if not isinstance(spec["fill_values"], list) or not all(_finite_number(v) for v in spec["fill_values"]):
        errors.append("fill_values must be a list of numbers")
    elif state in ("raw_dn", "offset_applied_dn") and 0 not in spec["fill_values"]:
        errors.append("fill_values must include 0, the product's fill (NoData) DN for Sentinel-2 L2A and Landsat "
                      "Collection 2 surface reflectance; a missing fill would be converted as if it were measured")
    elif state == "reflectance" and 0 in spec["fill_values"]:
        errors.append("fill_values must not include 0 for a reflectance asset: 0 is a valid reflectance; mark "
                      "missing pixels with the file's NoData or a mask")
    plat =str(spec["platform"]).lower()
    if plat in S2_PLATFORMS:
        errors += _check_s2(spec, plat, metadata)
    elif plat.startswith("landsat"):
        errors += _check_landsat(spec, plat, metadata)
    else:
        errors.append(f"unknown platform {spec['platform']!r}: Sentinel-2 ({S2_PLATFORMS}) or Landsat "
                      f"({sorted(LANDSAT_SENSOR)})")
    return errors, {"scale": spec["scale"], "offset": spec["offset"]}


def _check_s2(spec, plat, metadata):
    errors = []
    if spec["product_level"] != "L2A":
        errors.append(f"product level {spec['product_level']} is not L2A (L1C and others are not handled)")
    try:
        band = s2_band(spec["band_name"])
    except SpecError as e:
        return errors + [str(e)]
    if band == "B10" or band not in S2_BAND_ID:
        return errors + [f"{band} is not in L2A (B10 is L1C only)"]
    if spec["band_number"] != S2_BAND_ID[band]:
        errors.append(f"band number {spec['band_number']} is not the band_id {S2_BAND_ID[band]} of {band}")
    pid = str(spec["product_id"])
    if not pid.upper().startswith(plat.replace("sentinel-2", "S2").upper()):
        errors.append(f"product {pid} is not from {plat}")
    q = spec.get("quantification_value")
    if not _finite_number(q) or q <= 0:
        return errors + [f"quantification value {q!r} must be a finite number above 0"]
    if spec["radiometric_state"] == "reflectance":
        if not spec.get("reflectance_units_verified"):
            errors.append("a reflectance asset needs reflectance_units_verified: true (unit and scale checked)")
        expected = (1.0, 0.0)
    else:
        try:
            pb = parse_baseline(spec["processing_baseline"])
        except SpecError as e:
            return errors + [str(e)]
        m = re.search(r"_N(\d{2})(\d{2})_", pid)
        if m and (int(m.group(1)), int(m.group(2))) != pb:
            errors.append(f"product {pid} names baseline N{m.group(1)}{m.group(2)}, the spec {spec['processing_baseline']}")
        offsets = {s2_band(k): v for k, v in (spec.get("band_offsets") or {}).items()}
        if pb >= (4, 0) and band not in offsets:
            return errors + [f"BOA_ADD_OFFSET for {band} is required from processing baseline 04.00 "
                             f"(this product: {spec['processing_baseline']}); read it from the product metadata"]
        off = offsets.get(band, 0.0)
        if not _finite_number(off):
            return errors + [f"BOA_ADD_OFFSET {off!r} is not a finite number"]
        if pb < (4, 0) and off != 0:
            errors.append(f"baseline {spec['processing_baseline']} has no BOA_ADD_OFFSET, the spec gives {off}")
        expected = (1.0 / q, off / q if spec["radiometric_state"] == "raw_dn" else 0.0)
    errors += _compare(spec, expected, "1 / BOA_QUANTIFICATION_VALUE", "BOA_ADD_OFFSET / BOA_QUANTIFICATION_VALUE "
                       "for raw_dn, 0 for offset_applied_dn and reflectance")
    if metadata is not None:
        meta = parse_s2_metadata(metadata)
        if meta["product_uri"] != pid:
            errors.append(f"the metadata is of product {meta['product_uri']}, the spec names {pid}")
        if meta["processing_baseline"] != spec["processing_baseline"]:
            errors.append(f"the metadata has baseline {meta['processing_baseline']}, the spec {spec['processing_baseline']}")
        if meta["quantification_value"] != q:
            errors.append(f"the metadata has BOA_QUANTIFICATION_VALUE {meta['quantification_value']}, the spec {q}")
        spec_off = {s2_band(k): v for k, v in (spec.get("band_offsets") or {}).items()}.get(band)
        if meta["band_offsets"].get(band) != spec_off:
            errors.append(f"the metadata has BOA_ADD_OFFSET {meta['band_offsets'].get(band)} for {band}, "
                          f"the spec {spec_off}")
    return errors


def _check_landsat(spec, plat, metadata):
    errors = []
    if not str(spec["product_level"]).upper().startswith("L2"):
        errors.append(f"product level {spec['product_level']} is not Level-2 (Level-1 is not handled)")
    try:
        number = landsat_band_number(plat, spec["band_name"])
    except SpecError as e:
        return errors + [str(e)]
    if spec["band_number"] != number:
        errors.append(f"band number {spec['band_number']} is not {number}, the number of {spec['band_name']} on {plat}")
    pid = str(spec["product_id"])
    if not pid.startswith(LANDSAT_PREFIX[plat]):
        errors.append(f"product {pid} is not from {plat} ({LANDSAT_PREFIX[plat]})")
    if spec["radiometric_state"] == "offset_applied_dn":
        errors.append("offset_applied_dn is a Sentinel-2 state; Landsat assets are raw_dn or reflectance")
    mult, add = spec.get("reflectance_mult"), spec.get("reflectance_add")
    if not _finite_number(mult):
        return errors + [f"REFLECTANCE_MULT_BAND_{number} {mult!r} is missing or not finite"]
    if not _finite_number(add):
        return errors + [f"REFLECTANCE_ADD_BAND_{number} {add!r} is missing or not finite"]
    if spec["radiometric_state"] == "reflectance":
        if not spec.get("reflectance_units_verified"):
            errors.append("a reflectance asset needs reflectance_units_verified: true (unit and scale checked)")
        expected = (1.0, 0.0)
    else:
        expected = (mult, add)
    errors += _compare(spec, expected, f"REFLECTANCE_MULT_BAND_{number}", f"REFLECTANCE_ADD_BAND_{number}")
    if metadata is not None:
        meta = parse_landsat_mtl(json.loads(metadata))
        if meta["product_id"] != pid:
            errors.append(f"the MTL is of product {meta['product_id']}, the spec names {pid}")
        if meta["processing_level"] != spec["product_level"]:
            errors.append(f"the MTL has level {meta['processing_level']}, the spec {spec['product_level']}")
        if meta["platform"] != plat:
            errors.append(f"the MTL is from {meta['platform']}, the spec says {plat}")
        if meta["mult"].get(number) != mult:
            errors.append(f"the MTL has REFLECTANCE_MULT_BAND_{number} {meta['mult'].get(number)}, the spec {mult}")
        if meta["add"].get(number) != add:
            errors.append(f"the MTL has REFLECTANCE_ADD_BAND_{number} {meta['add'].get(number)}, the spec {add}")
    return errors


def _compare(spec, expected, scale_from, offset_from):
    errors = []
    if _finite_number(spec["scale"]) and not _close(spec["scale"], expected[0]):
        errors.append(f"scale {spec['scale']} does not follow from {scale_from} ({expected[0]})")
    if _finite_number(spec["offset"]) and not _close(spec["offset"], expected[1]):
        errors.append(f"offset {spec['offset']} does not follow from {offset_from} ({expected[1]}) for "
                      f"{spec['radiometric_state']}")
    return errors


def invalid_reasons(values, fill_values, nodata, mask=None, internal=None):
    """Boolean arrays, one per reason a pixel is invalid (they may overlap). internal: the file's own mask band
    (GDAL per-dataset mask or alpha; 0 = invalid); mask: the external valid-pixel mask (0 = invalid)."""
    v = np.asarray(values)
    reasons = {"fill": np.isin(v, fill_values) if fill_values else np.zeros(v.shape, bool)}
    if nodata is None:
        reasons["nodata"] = np.zeros(v.shape, bool)
    elif isinstance(nodata, float) and math.isnan(nodata):
        reasons["nodata"] = np.isnan(v) if v.dtype.kind == "f" else np.zeros(v.shape, bool)
    else:
        reasons["nodata"] = v == nodata
    reasons["nonfinite"] = ~np.isfinite(v) if v.dtype.kind == "f" else np.zeros(v.shape, bool)
    reasons["internal_mask"] = np.zeros(v.shape, bool) if internal is None else (np.asarray(internal) == 0)
    reasons["external_mask"] = np.zeros(v.shape, bool) if mask is None else (np.asarray(mask) == 0)
    return reasons


def _internal_mask_kind(src):
    """'per_dataset' or 'alpha' when the file carries its own mask band, else None (NoData is counted apart)."""
    from rasterio.enums import MaskFlags
    flags = src.mask_flag_enums[0]
    if MaskFlags.per_dataset in flags:
        return "per_dataset"
    if MaskFlags.alpha in flags:
        return "alpha"
    return None


def check_external_mask(path, grid):
    """The external mask's errors: one band, finite, only 0 and 1, no missing pixels, the input's grid."""
    import rasterio
    from rasterio.enums import MaskFlags
    from rasterio.windows import Window
    errors = []
    with rasterio.open(path) as m:
        if _grid(m) != grid:
            errors.append(f"the mask's grid {_grid(m)} is not the input's grid {grid}")
        if m.count != 1:
            return errors + [f"the mask has {m.count} bands; give one band of 0 (drop) and 1 (keep)"]
        if errors:
            return errors
        is_float = np.dtype(m.dtypes[0]).kind == "f"
        has_missing = MaskFlags.all_valid not in m.mask_flag_enums[0]
        nonfinite = other = missing = 0
        for row in range(0, m.height, STRIP):
            w = Window(0, row, m.width, min(STRIP, m.height - row))
            a = m.read(1, window=w)
            fin = np.isfinite(a) if is_float else np.ones(a.shape, bool)
            nonfinite += int((~fin).sum())
            other += int((fin & (a != 0) & (a != 1)).sum())
            if has_missing:
                missing += int((m.read_masks(1, window=w) == 0).sum())
        if nonfinite:
            errors.append(f"the mask has {nonfinite} values that are not finite; it must hold only 0 and 1")
        if other:
            errors.append(f"the mask has {other} values other than 0 and 1; it must hold only 0 and 1")
        if missing:
            errors.append(f"the mask has {missing} missing pixels (its NoData or its own mask band); a mask "
                          "must say 0 or 1 for every pixel")
    return errors


def convert_array(values, scale, offset, invalid):
    """value * scale + offset in float64 where valid, NaN elsewhere."""
    out = np.full(np.shape(values), np.nan, dtype=np.float64)
    ok = ~invalid
    out[ok] = np.asarray(values, dtype=np.float64)[ok] * scale + offset
    return out


def _jsonable(obj):
    """obj with non-finite floats as strings, so that the provenance stays standard JSON."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    return obj


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _versions():
    import rasterio
    return {"python": _platform.python_version(), "numpy": np.__version__, "rasterio": rasterio.__version__,
            "gdal": rasterio.__gdal_version__}


def _grid(src):
    return {"crs": src.crs.to_string() if src.crs else None, "transform": list(src.transform)[:6],
            "width": src.width, "height": src.height}


def check_quality_mask(qm, spec, grid, mask_path):
    """Errors when the provenance qm of a quality mask (quality_mask.py) does not belong to this conversion: the
    mask file's SHA-256, a successful run, the product, the grid, the band, and the recorded link between the QA and
    the image."""
    errors = []
    if not isinstance(qm, dict):
        return ["the mask provenance is not a JSON object"]
    if qm.get("kind") != "quality_mask" or qm.get("schema_version") != 1:
        errors.append(f"the mask provenance kind {qm.get('kind')!r} (schema {qm.get('schema_version')}) is not a "
                      "quality_mask of schema 1")
    if qm.get("status") != "ok":
        errors.append(f"the quality mask run has status {qm.get('status')!r}, not ok")
    out = qm.get("output") or {}
    if out.get("sha256") != _sha256(mask_path):
        errors.append("the mask file's SHA-256 is not the one in its provenance: the mask was changed or is another "
                      "file")
    if qm.get("product_id") != spec.get("product_id") or (qm.get("target") or {}).get("product_id") != \
            spec.get("product_id"):
        errors.append(f"the quality mask is for product {qm.get('product_id')}, the spec converts "
                      f"{spec.get('product_id')}: a mask is not applied to another acquisition or processing version")
    if str(qm.get("platform")).lower() != str(spec.get("platform")).lower():
        errors.append(f"the quality mask is for {qm.get('platform')}, the spec says {spec.get('platform')}")
    if qm.get("grid") != grid:
        errors.append(f"the quality mask's grid {qm.get('grid')} is not the input's grid {grid}")
    names = []
    for b in qm.get("bands") or []:
        try:
            names.append((s2_band(b["name"]) if str(spec.get("platform")).lower() in S2_PLATFORMS else b["name"],
                          b["number"]))
        except (SpecError, KeyError, TypeError):
            names.append((None, None))
    want = s2_band(spec["band_name"]) if str(spec.get("platform")).lower() in S2_PLATFORMS else spec["band_name"]
    if not any(n == want and num == spec.get("band_number") for n, num in names):
        errors.append(f"band {spec['band_name']} (number {spec.get('band_number')}) is not among the bands the quality "
                      f"mask was made for {qm.get('bands')}")
    ev = (qm.get("same_product") or {}).get("evidence")
    if not (isinstance(ev, list) and ev and all(isinstance(e, str) and e.strip() for e in ev)):
        errors.append("the quality mask records no evidence that its QA and the image come from one product")
    return errors


def convert(inp, spec, out, mask_path=None, metadata=None, mask_provenance=None):
    """Check and convert into a temporary file beside out. Returns (temporary path, provenance with status ok) and
    leaves the rename to the caller, so that the output and its provenance are committed together; or raises
    SpecError with every reason found, leaving nothing behind."""
    import rasterio
    from rasterio.windows import Window
    inp, out = Path(inp), Path(out)
    errors, coef = check_spec(spec, metadata)
    with rasterio.open(inp) as src:
        if src.count != 1:
            errors.append(f"{inp.name} has {src.count} bands; give one band")
        if src.crs is None:
            errors.append(f"{inp.name} has no CRS")
        kind = np.dtype(src.dtypes[0]).kind
        if spec.get("radiometric_state") in ("raw_dn", "offset_applied_dn") and kind not in "ui":
            errors.append(f"{inp.name} holds {src.dtypes[0]}, not integer DNs as the spec says")
        if spec.get("radiometric_state") == "reflectance" and kind != "f":
            errors.append(f"{inp.name} holds {src.dtypes[0]}, not floating point reflectance as the spec says")
        tags = (src.scales[0], src.offsets[0])
        if coef and tags != (1.0, 0.0) and not (_close(tags[0], coef["scale"]) and _close(tags[1], coef["offset"])):
            errors.append(f"the file's scale and offset tags {tags} disagree with the spec ({coef['scale']}, "
                          f"{coef['offset']})")
        grid, in_dtype, nodata = _grid(src), src.dtypes[0], src.nodata
        mask_src = None
        internal = _internal_mask_kind(src)
        if mask_path:
            errors += check_external_mask(mask_path, grid)
        qm = None
        if mask_provenance is not None:
            qm = json.loads(Path(mask_provenance).read_text(encoding="utf-8"))
            if not mask_path:
                errors.append("--mask-provenance needs the mask itself (--mask)")
            elif not errors or not any("mask" in e for e in errors):
                errors += check_quality_mask(qm, spec, grid, mask_path)
        if errors:
            raise SpecError(errors)
        tmp = out.with_name(out.name + ".partial.tif")
        profile = {"driver": "GTiff", "dtype": "float32", "nodata": float("nan"), "count": 1, "crs": src.crs,
                   "transform": src.transform, "width": src.width, "height": src.height, "compress": "deflate"}
        counts = dict.fromkeys(("fill", "nodata", "nonfinite", "internal_mask", "external_mask", "invalid", "valid",
                                "more_than_one_reason", "negative", "zero", "above_one"), 0)
        total, lo, hi, acc = 0, math.inf, -math.inf, 0.0
        try:
            mask_src = rasterio.open(mask_path) if mask_path else None
            with rasterio.open(tmp, "w", **profile) as dst:
                for row in range(0, src.height, STRIP):
                    w = Window(0, row, src.width, min(STRIP, src.height - row))
                    v = src.read(1, window=w)
                    r = invalid_reasons(v, spec["fill_values"], nodata, mask_src.read(1, window=w) if mask_src else None,
                                        src.read_masks(1, window=w) if internal else None)
                    n = np.sum([a.astype(np.int64) for a in r.values()], axis=0)
                    bad = n > 0
                    refl = convert_array(v, coef["scale"], coef["offset"], bad)
                    good = refl[~bad]
                    total += v.size
                    for k, a in r.items():
                        counts[k] += int(a.sum())
                    counts["invalid"] += int(bad.sum())
                    counts["valid"] += int((~bad).sum())
                    counts["more_than_one_reason"] += int((n > 1).sum())
                    counts["negative"] += int((good < 0).sum())
                    counts["zero"] += int((good == 0).sum())
                    counts["above_one"] += int((good > 1).sum())
                    if good.size:
                        lo, hi, acc = min(lo, float(good.min())), max(hi, float(good.max())), acc + float(good.sum())
                    dst.write(refl.astype(np.float32), 1, window=w)
                dst.scales, dst.offsets = (1.0,), (0.0,)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            if mask_src is not None:
                mask_src.close()
    if counts["valid"] + counts["invalid"] != total:
        tmp.unlink(missing_ok=True)
        raise SpecError([f"pixel accounting failed: {counts['valid']} + {counts['invalid']} != {total}"])
    counts["total"] = total
    stats = ({"min": lo, "max": hi, "mean": acc / counts["valid"]} if counts["valid"] else
             {"min": None, "max": None, "mean": None})
    if spec["radiometric_state"] == "raw_dn" and str(spec["platform"]).lower() in S2_PLATFORMS:
        formula = "reflectance = (DN + BOA_ADD_OFFSET_band) / BOA_QUANTIFICATION_VALUE"
    elif spec["radiometric_state"] == "offset_applied_dn":
        formula = "reflectance = DN / BOA_QUANTIFICATION_VALUE (the distributor already added BOA_ADD_OFFSET)"
    elif spec["radiometric_state"] == "reflectance":
        formula = "reflectance = value (identity; unit and scale verified)"
    else:
        formula = "reflectance = DN * REFLECTANCE_MULT_BAND_n + REFLECTANCE_ADD_BAND_n"
    return tmp, {"status": "ok", "errors": [], "spec_schema_version": spec["schema_version"],
            "product_id": spec["product_id"], "provider": spec["provider"], "api_version": spec["api_version"],
            "collection": spec["collection"], "item_id": spec["item_id"], "asset_id": spec["asset_id"],
            "platform": spec["platform"], "product_level": spec["product_level"],
            "processing_baseline": spec["processing_baseline"], "band_name": spec["band_name"],
            "band_number": spec["band_number"],
            "coefficients": {"scale": coef["scale"], "offset": coef["offset"],
                             "quantification_value": spec.get("quantification_value"),
                             "band_offsets": spec.get("band_offsets"), "reflectance_mult": spec.get("reflectance_mult"),
                             "reflectance_add": spec.get("reflectance_add"), "source": spec["coefficient_source"]},
            "formula": formula, "radiometric_state": spec["radiometric_state"],
            "preservation_state": spec["preservation_state"], "state_evidence": spec["state_evidence"],
            "conflicts": spec.get("conflicts") or [], "metadata_checked": metadata is not None,
            "fill_values": spec["fill_values"], "input_nodata": None if nodata is None or (isinstance(nodata, float)
                                                                                         and math.isnan(nodata)) else nodata,
            "input": {"path": str(inp), "sha256": _sha256(inp), "dtype": in_dtype},
            "output": {"path": str(out), "sha256": _sha256(tmp), "dtype": "float32", "nodata": "NaN"},
            "internal_mask": internal,
            "external_mask": {"applied": False} if not mask_path else {
                "applied": True, "path": str(mask_path), "sha256": _sha256(mask_path),
                "role": ("quality mask made from the product's QA (see quality_mask)" if qm is not None else
                         "user-supplied valid-pixel mask (0 drop, 1 keep); not a quality mask")},
            "grid": grid, "pixels": counts, "reflectance": stats, "quality_mask_applied": qm is not None,
            "quality_mask": None if qm is None else {
                "provenance": str(mask_provenance), "provenance_sha256": _sha256(mask_provenance),
                "policy": qm.get("policy"), "qa_applied": qm.get("qa_applied"),
                "qa_not_applied": qm.get("qa_not_applied"), "resampling": qm.get("resampling"),
                "valid_by_qa": (qm.get("pixels") or {}).get("valid"),
                "aoi": qm.get("aoi"), "scope": qm.get("quality_mask_scope"),
                "note": "valid_by_qa counts the pixels the QA keeps; pixels.valid counts what is left after the "
                        "conversion also removed fill, NoData, the file's own mask and non-finite values"}}


def _same(a, b):
    """True when a and b name the same file: the same inode when both exist (symlinks, hardlinks), else the same
    resolved path."""
    a, b = Path(a), Path(b)
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return a.resolve() == b.resolve()


def _write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False, default=str),
                          encoding="utf-8")


def _put_json(path, obj):
    """Write obj to path through a temporary file and a rename, so that path is never half written."""
    path = Path(path)
    tmp = path.with_name(path.name + ".partial")
    try:
        _write_json(tmp, obj)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _commit(out_tmp, out, prov, record):
    """Put the provenance in place, then the output. If either step fails, the earlier pair at out and prov is left
    as it was (the old provenance is put back) and no temporary file remains."""
    prov_tmp = prov.with_name(prov.name + ".partial")
    old = prov.read_bytes() if prov.exists() else None
    placed = False
    try:
        _write_json(prov_tmp, record)
        os.replace(prov_tmp, prov)
        placed = True
        os.replace(out_tmp, out)
    except BaseException:
        out_tmp.unlink(missing_ok=True)
        prov_tmp.unlink(missing_ok=True)
        if placed:
            if old is None:
                prov.unlink(missing_ok=True)
            else:
                prov_tmp.write_bytes(old)
                os.replace(prov_tmp, prov)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--provenance", required=True)
    ap.add_argument("--metadata", help="MTD_MSIL2A.xml (Sentinel-2) or MTL.json (Landsat) of the product")
    ap.add_argument("--mask", help="a valid-pixel mask on the same grid, one band of 0 (drop) and 1 (keep)")
    ap.add_argument("--mask-provenance", help="the provenance JSON of a quality mask made by quality_mask.py; with "
                    "--mask. Only then is quality_mask_applied true")
    a = ap.parse_args(argv)
    inp, out, prov = (Path(os.path.abspath(x)) for x in (a.input, a.out, a.provenance))
    out_tmp = out.with_name(out.name + ".partial.tif")
    sources = {"input": inp, "spec": a.spec, "metadata": a.metadata, "mask": a.mask,
               "mask provenance": a.mask_provenance}
    sources = {k: Path(os.path.abspath(v)) for k, v in sources.items() if v}
    clash = [k for k, v in {**sources, "output": out, "temporary output": out_tmp}.items() if _same(prov, v)]
    if clash or _same(prov.with_name(prov.name + ".partial"), out):
        print(f"the provenance path must differ from the {', '.join(clash) or 'output'} (links included); nothing "
              "was written", file=sys.stderr)
        return 2
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    spec = None
    try:
        clash = [k for k, v in sources.items() if _same(out, v) or _same(out_tmp, v)]
        if clash:
            raise SpecError([f"the output path is the {k} (links included)" for k in clash])
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        meta = Path(a.metadata).read_bytes() if a.metadata else None
        out_tmp, record = convert(inp, spec, out, a.mask, meta, a.mask_provenance)
        record.update({"run_at": run_at, "versions": _versions(), "spec": _jsonable(spec)})
        _commit(out_tmp, out, prov, record)
        print(json.dumps({k: record[k] for k in ("status", "pixels", "reflectance")}, allow_nan=False))
        return 0
    except Exception as e:
        if not any(_same(out_tmp, v) for v in sources.values()):
            out_tmp.unlink(missing_ok=True)
        reasons = e.args[0] if isinstance(e, SpecError) and isinstance(e.args[0], list) else [f"{type(e).__name__}: {e}"]
        # a pair that is already there stays a pair: the failure goes beside it, not over its provenance
        target = prov.with_name(prov.stem + ".failed.json") if out.exists() and prov.exists() else prov
        record = {"status": "failed", "errors": reasons, "run_at": run_at, "versions": _versions(),
                  "input": {"path": str(inp)}, "output": None, "spec": _jsonable(spec), "quality_mask_applied": False}
        try:
            _put_json(target, record)
        except Exception as w:
            print(f"could not write the failure record to {target}: {type(w).__name__}: {w}", file=sys.stderr)
        print("refused:\n- " + "\n- ".join(reasons), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
