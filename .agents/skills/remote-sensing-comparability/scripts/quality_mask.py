"""Decode the quality layers of one optical satellite acquisition and write a valid-pixel mask for one target grid,
with its provenance.

    uvx --with numpy --with rasterio python quality_mask.py --spec SPEC.json --qa scl=SCL.tif \
        --out MASK.tif --provenance MASK.json [--target B04.tif] [--metadata MTD_MSIL2A.xml|MTL.json] \
        [--aoi AOI.geojson --aoi-crs EPSG:32654]
    uvx --with numpy --with rasterio python quality_mask.py --spec SPEC.json --qa qa_pixel=QA_PIXEL.tif \
        --qa qa_radsat=QA_RADSAT.tif [--qa sr_qa_aerosol=QA_AEROSOL.tif] --out MASK.tif --provenance MASK.json

Products: Sentinel-2 L2A (the SCL scene classification) and Landsat 4, 5, 7, 8, 9 Collection 2 Level-2 (QA_PIXEL and
QA_RADSAT). The auxiliary atmospheric QA (SR_CLOUD_QA, SR_ATMOS_OPACITY of Landsat 4-7, SR_QA_AEROSOL of Landsat 8-9)
can be given; its file is hashed and recorded, and it is never applied.

Decoding and policy are separate steps. decode_scl, decode_qa_pixel and decode_qa_radsat turn the QA values into
named flags; the policy in the spec says which flags exclude a pixel. Every flag has a category: missing (no
observation: SCL 0, QA_PIXEL fill, dropped pixel, terrain occlusion, a QA pixel the QA file itself marks missing),
quality (SCL 1, cloud, cloud shadow, cirrus, saturation, confidences) or purpose (water, snow, SCL 2, 4, 5, 7). The
missing flags and SCL 1 are always excluded. The policy must say for each purpose flag (water, snow, SCL 2 and 7) and
each cloud, shadow, cirrus and used-band saturation flag whether it excludes; nothing is decided by default for
them. The clear bit of QA_PIXEL is counted but cannot be used: it says nothing about shadow, snow or saturation. A
value outside the definition (SCL above 11, a QA bit the sensor does not define, a reserved confidence) stops the run.

The target grid is the grid of the band the mask is for. The QA is read at full resolution in windows (never from an
overview) and put on the target grid by nearest neighbour, which is allowed only when the CRS is the same, the QA
pixel is a whole number of target pixels and the target pixels nest in the QA pixels. A 20 m SCL on a 10 m grid
gives each 10 m pixel the class of the 20 m pixel it lies in; the quality decision stays at 20 m.

The QA and the target must come from one product: the spec names the product ID of the mask, of each QA asset and
of the target, and they must be equal, with written evidence. With --metadata the product ID and the processing
baseline (Sentinel-2) or level (Landsat) must equal the spec.

The mask is uint8 on the target grid: 1 keeps a pixel, 0 excludes it (outside the AOI, or any excluded flag); every
pixel is 0 or 1 and there is no NoData. The provenance records the spec, the policy, the flags, the inputs and the
output (SHA-256), the resampling, the QA values (class or flag counts, missing pixels) and the pixel accounting:
total = outside AOI + inside AOI, inside AOI = valid + invalid, counts per reason (they may overlap) and per
category, the valid fraction in the AOI (null when the AOI is empty), and analysable: false when no pixel is valid.
It is the mask of one acquisition, not a mask common to several acquisitions. Output and provenance are written to
temporary files and renamed, the provenance first; a failure keeps the earlier pair (the failure record then goes
to PROV.failed.json). Exit status 1 on a refusal, 2 when the provenance path overlaps another path.

Decoding the flags correctly is not classifying the ground correctly: the flags are what the producer's algorithm
gave, with its errors.
"""
import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import to_reflectance as tr  # noqa: E402

SCHEMA_VERSION = 1
KIND = "quality_mask"
CATEGORIES = ("missing", "quality", "purpose")
STRIP = 512

# Sentinel-2 L2A SCL (SentiWiki S2 Processing, the classification legend)
SCL_CLASSES = {0: "no_data", 1: "saturated_or_defective", 2: "dark_or_cast_shadow", 3: "cloud_shadow",
               4: "vegetation", 5: "not_vegetated", 6: "water", 7: "unclassified", 8: "cloud_medium_probability",
               9: "cloud_high_probability", 10: "thin_cirrus", 11: "snow_or_ice"}
# flag: (category, rule). always: excluded whatever the policy; decide: the policy must name it; optional: kept
# unless the policy excludes it
S2_FLAGS = {"no_data": ("missing", "always"), "saturated_or_defective": ("quality", "always"),
            "dark_or_cast_shadow": ("purpose", "decide"), "cloud_shadow": ("quality", "decide"),
            "vegetation": ("purpose", "optional"), "not_vegetated": ("purpose", "optional"),
            "water": ("purpose", "decide"), "unclassified": ("purpose", "decide"),
            "cloud_medium_probability": ("quality", "decide"), "cloud_high_probability": ("quality", "decide"),
            "thin_cirrus": ("quality", "decide"), "snow_or_ice": ("purpose", "decide")}

# Landsat C2 QA_PIXEL (LSDS-1618 v4.0 table 5-5, LSDS-1619 v6.0 table 6-2)
QA_PIXEL_BITS = {"tm_etm": {"fill": 0, "dilated_cloud": 1, "cloud": 3, "cloud_shadow": 4, "snow": 5, "clear": 6,
                            "water": 7},
                 "oli": {"fill": 0, "dilated_cloud": 1, "cirrus": 2, "cloud": 3, "cloud_shadow": 4, "snow": 5,
                         "clear": 6, "water": 7}}
QA_PIXEL_CONF = {"tm_etm": {"cloud_confidence": 8, "cloud_shadow_confidence": 10, "snow_ice_confidence": 12},
                 "oli": {"cloud_confidence": 8, "cloud_shadow_confidence": 10, "snow_ice_confidence": 12,
                         "cirrus_confidence": 14}}
QA_PIXEL_UNUSED = {"tm_etm": (2, 14, 15), "oli": ()}
CONF_LEVELS = {"cloud_confidence": {1: "low", 2: "medium", 3: "high"}}     # others: 1 low, 2 reserved, 3 high
OTHER_LEVELS = {1: "low", 3: "high"}
# QA_RADSAT (LSDS-1618 table 5-7, LSDS-1619 table 6-4): bit -> band number (as text), and other flags
RADSAT_BANDS = {"tm": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6", 6: "7"},
                "etm": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6L", 6: "7", 8: "6H"},
                "oli": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6", 6: "7", 8: "9"}}
RADSAT_FLAGS = {"tm": {"dropped_pixel": 9}, "etm": {"dropped_pixel": 9}, "oli": {"terrain_occlusion": 11}}
LANDSAT_AUX = {"tm": ("sr_cloud_qa", "sr_atmos_opacity"), "etm": ("sr_cloud_qa", "sr_atmos_opacity"),
               "oli": ("sr_qa_aerosol",)}
COMMON_FLAGS = {"qa_missing": ("missing", "always")}
INFORMATION_ONLY = {"clear"}


class MaskError(tr.SpecError):
    pass


# Decoding: QA values -> named flags. No policy here.

def decode_scl(values):
    """{class name: bool array} for the 12 SCL classes, and a bool array of values outside them."""
    v = np.asarray(values)
    flags = {name: v == value for value, name in SCL_CLASSES.items()}
    return flags, ~np.isin(v, list(SCL_CLASSES))


def decode_qa_pixel(values, family):
    """QA_PIXEL bits as flags, the 2-bit confidences as levels (0-3), and the undefined patterns (bits the sensor does
    not define, the reserved level 10 of the shadow, snow/ice and cirrus confidences)."""
    v = np.asarray(values).astype(np.int64)
    flags = {k: ((v >> b) & 1).astype(bool) for k, b in QA_PIXEL_BITS[family].items()}
    conf = {k: (v >> b) & 3 for k, b in QA_PIXEL_CONF[family].items()}
    undefined = np.zeros(v.shape, bool)
    for b in QA_PIXEL_UNUSED[family]:
        undefined |= ((v >> b) & 1).astype(bool)
    for k, c in conf.items():
        if k != "cloud_confidence":
            undefined |= c == 2
    return flags, conf, undefined


def confidence_flags(conf):
    """{name_level: bool} for every defined level of every confidence, e.g. cloud_confidence_medium."""
    out = {}
    for k, c in conf.items():
        for value, level in CONF_LEVELS.get(k, OTHER_LEVELS).items():
            out[f"{k}_{level}"] = c == value
    return out


def decode_qa_radsat(values, sensor, used):
    """QA_RADSAT: saturation of a band in use (used: set of band numbers), of any other band, the other flags of the
    sensor, and undefined bits."""
    v = np.asarray(values).astype(np.int64)
    used = {str(u) for u in used}
    out = {"saturated_used_band": np.zeros(v.shape, bool), "saturated_unused_band": np.zeros(v.shape, bool)}
    defined = 0
    for bit, label in RADSAT_BANDS[sensor].items():
        m = ((v >> bit) & 1).astype(bool)
        out["saturated_used_band" if label in used else "saturated_unused_band"] |= m
        defined |= 1 << bit
    for k, bit in RADSAT_FLAGS[sensor].items():
        out[k] = ((v >> bit) & 1).astype(bool)
        defined |= 1 << bit
    out["undefined"] = (v & ~defined & 0xFFFF) != 0
    return out


def flag_table(product, sensor=None):
    """{flag: (category, rule)} of the product (and Landsat sensor)."""
    if product == "sentinel-2-l2a":
        table = dict(S2_FLAGS)
    else:
        family = "oli" if sensor == "oli" else "tm_etm"
        table = {"fill": ("missing", "always"), "dilated_cloud": ("quality", "decide"),
                 "cloud": ("quality", "decide"), "cloud_shadow": ("quality", "decide"),
                 "snow": ("purpose", "decide"), "water": ("purpose", "decide"),
                 "saturated_used_band": ("quality", "decide"), "saturated_unused_band": ("quality", "optional")}
        if family == "oli":
            table["cirrus"] = ("quality", "decide")
        for k in QA_PIXEL_CONF[family]:
            for level in CONF_LEVELS.get(k, OTHER_LEVELS).values():
                table[f"{k}_{level}"] = ("quality", "optional")
        for k in RADSAT_FLAGS[sensor]:
            table[k] = ("missing", "always")
    table.update(COMMON_FLAGS)
    return table


# Policy: flags -> excluded or not

def check_policy(policy, table, label):
    """Errors in the policy, and the set of excluded flags (the always-excluded ones included)."""
    errors = []
    if not isinstance(policy, dict) or not isinstance(policy.get("name"), str) or not policy["name"]:
        return ["the policy needs a name"], set()
    exclude, keep = policy.get("exclude", []), policy.get("keep", [])
    if not (isinstance(exclude, list) and isinstance(keep, list)):
        return ["the policy's exclude and keep must be lists of flag names"], set()
    for k in sorted(set(exclude) | set(keep)):
        if k in INFORMATION_ONLY:
            errors.append(f"{k} cannot be used in a policy: the clear bit includes cloud shadow, snow and saturated "
                          "pixels; name the flags to exclude instead")
        elif k not in table:
            errors.append(f"{k} is not a flag of {label}: one of {sorted(table)}")
    for k in sorted(set(exclude) & set(keep)):
        errors.append(f"{k} is both excluded and kept")
    for k in keep:
        if table.get(k, ("", ""))[1] == "always":
            errors.append(f"{k} is always excluded ({table[k][0]}); it cannot be kept")
    for k, (cat, rule) in sorted(table.items()):
        if rule == "decide" and k not in exclude and k not in keep:
            errors.append(f"the policy must say whether to exclude {k} ({cat}): list it in exclude or keep")
    excluded = {k for k, (_, rule) in table.items() if rule == "always"} | (set(exclude) & set(table))
    return errors, excluded


def apply_policy(flags, excluded):
    """The excluded flags that are set, and the number of them per pixel."""
    reasons = {k: flags[k] for k in sorted(excluded) if k in flags}
    shape = next(iter(flags.values())).shape
    n = np.sum([a.astype(np.int64) for a in reasons.values()], axis=0) if reasons else np.zeros(shape, np.int64)
    return reasons, n


# Grid

def grid_errors(g, label):
    if not isinstance(g, dict):
        return [f"{label} grid must be an object with crs, transform, width and height"]
    errors = []
    tf = g.get("transform")
    if not (isinstance(tf, list) and len(tf) == 6 and all(tr._finite_number(x) for x in tf)):
        errors.append(f"{label} grid transform must be 6 finite numbers")
    for k in ("width", "height"):
        if not (isinstance(g.get(k), int) and not isinstance(g.get(k), bool) and g[k] > 0):
            errors.append(f"{label} grid {k} must be a positive integer")
    if not g.get("crs"):
        errors.append(f"{label} grid has no CRS")
    return errors


def _grid_like(g):
    """A spec grid in the form rasterio files are described in (tr._grid), so that the two compare equal."""
    from rasterio.crs import CRS
    return {"crs": CRS.from_user_input(g["crs"]).to_string(), "transform": [float(x) for x in g["transform"]],
            "width": g["width"], "height": g["height"]}


def _whole(x):
    return abs(x - round(x)) < 1e-6


def nesting(target, qa):
    """How the target grid sits in the QA grid: (factor, row offset, col offset) in target pixels, or errors."""
    from rasterio.crs import CRS
    errors = []
    if CRS.from_user_input(target["crs"]) != CRS.from_user_input(qa["crs"]):
        return None, [f"the target CRS {target['crs']} is not the QA CRS {qa['crs']}; nothing is reprojected"]
    ta, tb, tc, td, te, tf = target["transform"]
    qa_, qb, qc, qd, qe, qf = qa["transform"]
    if tb or td or qb or qd:
        return None, ["a rotated grid is not handled"]
    if ta <= 0 or qa_ <= 0 or te >= 0 or qe >= 0:
        return None, ["the grids must be north up with positive pixel width"]
    kx, ky = qa_ / ta, qe / te
    if kx < 1 - 1e-9 or ky < 1 - 1e-9:
        return None, [f"the target pixel ({ta} m) must be as fine as or finer than the QA pixel ({qa_} m)"]
    if not (_whole(kx) and _whole(ky)) or round(kx) != round(ky):
        return None, [f"the QA pixel ({qa_}, {-qe}) is not a whole number of target pixels ({ta}, {-te})"]
    k = int(round(kx))
    col, row = (tc - qc) / ta, (tf - qf) / te
    if not (_whole(col) and _whole(row)):
        return None, [f"the target grid is shifted from the QA grid by a fraction of a pixel (by half a pixel or "
                      f"less: {col % 1:.3f}, {row % 1:.3f} of a target pixel); it is not resampled"]
    col, row = int(round(col)), int(round(row))
    if col < 0 or row < 0 or (col + target["width"] - 1) // k >= qa["width"] or \
            (row + target["height"] - 1) // k >= qa["height"]:
        errors.append("the target grid reaches outside the QA grid")
    return (k, row, col), errors


# Spec

S2_PID = re.compile(r"^(S2[A-D])_MSIL2A_\d{8}T\d{6}_N(\d{2})(\d{2})_R\d{3}_T\w{5}_\d{8}T\d{6}(\.SAFE)?$")


def product_of(platform):
    p = str(platform).lower()
    if p in tr.S2_PLATFORMS:
        return "sentinel-2-l2a", None
    if p in tr.LANDSAT_SENSOR:
        return "landsat-c2-l2", tr.LANDSAT_SENSOR[p]
    raise MaskError([f"unknown platform {platform!r}: Sentinel-2 ({tr.S2_PLATFORMS}) or Landsat "
                     f"({sorted(tr.LANDSAT_SENSOR)})"])


REQUIRED = ("schema_version", "provider", "collection", "item_id", "product_id", "platform", "processing_baseline",
            "qa_assets", "bands", "target", "same_product_evidence", "policy")


def check_spec(spec, qa_paths, metadata=None):
    """Errors, and what the run needs: product, sensor, bands [{name, number}], flag table, excluded flags."""
    missing = [k for k in REQUIRED if k not in spec]
    if missing:
        raise MaskError([f"the spec lacks {missing}"])
    errors = []
    if spec["schema_version"] != SCHEMA_VERSION:
        errors.append(f"schema_version {spec['schema_version']} is not {SCHEMA_VERSION}")
    product, sensor = product_of(spec["platform"])
    plat, pid = str(spec["platform"]).lower(), str(spec["product_id"])
    bands = []
    if not isinstance(spec["bands"], list) or not spec["bands"]:
        errors.append("bands must list the bands the mask is for")
    elif product == "sentinel-2-l2a":
        for b in spec["bands"]:
            try:
                name = tr.s2_band(b)
            except tr.SpecError as e:
                errors.append(str(e))
                continue
            if name not in tr.S2_BAND_ID or name == "B10":
                errors.append(f"{b} is not a Sentinel-2 L2A band")
                continue
            bands.append({"name": name, "number": tr.S2_BAND_ID[name]})
        m = S2_PID.match(pid)
        if not m:
            errors.append(f"product_id {pid} is not a Sentinel-2 L2A product name")
        else:
            if plat != "sentinel-2" + m.group(1)[-1].lower():
                errors.append(f"product {pid} is from {m.group(1)}, the spec says {spec['platform']}")
            try:
                pb = tr.parse_baseline(spec["processing_baseline"])
                if (int(m.group(2)), int(m.group(3))) != pb:
                    errors.append(f"product {pid} names baseline N{m.group(2)}{m.group(3)}, the spec says "
                                  f"{spec['processing_baseline']}")
            except tr.SpecError as e:
                errors.append(str(e))
        qa_roles, aux_roles = ("scl",), ()
    else:
        for b in spec["bands"]:
            try:
                bands.append({"name": b, "number": tr.landsat_band_number(plat, b)})
            except tr.SpecError as e:
                errors.append(str(e))
        parts = pid.split("_")
        if len(parts) != 7 or parts[0] != tr.LANDSAT_PREFIX[plat] or parts[5] != "02":
            errors.append(f"product_id {pid} is not a Collection 2 product of {plat} "
                          f"({tr.LANDSAT_PREFIX[plat]}_..._02_T*)")
        elif parts[1] not in ("L2SP", "L2SR"):
            errors.append(f"product {pid} is {parts[1]}, not Level-2 surface reflectance (L2SP or L2SR)")
        elif spec["processing_baseline"] != parts[1]:
            errors.append(f"product {pid} is {parts[1]}, the spec's processing_baseline (the processing level for "
                          f"Landsat) says {spec['processing_baseline']}")
        qa_roles, aux_roles = ("qa_pixel", "qa_radsat"), LANDSAT_AUX[sensor]
    label = spec["platform"] if product == "landsat-c2-l2" else product
    table = flag_table(product, sensor)
    perr, excluded = check_policy(spec["policy"], table, label)
    errors += perr
    # QA assets, auxiliary QA and the target: one product
    qa = spec["qa_assets"] if isinstance(spec["qa_assets"], dict) else {}
    aux = spec.get("auxiliary_qa") or {}
    for role in qa_roles:
        if role not in qa:
            errors.append(f"qa_assets lacks {role}")
        if role not in qa_paths:
            errors.append(f"no file for {role}: give --qa {role}=PATH")
    for role in set(qa) - set(qa_roles):
        errors.append(f"{role} is not a QA asset applied for {label}: {list(qa_roles)}")
    for role in set(aux):
        if role not in aux_roles:
            errors.append(f"{role} is not an auxiliary QA of {label}: {list(aux_roles)}")
    for role in set(qa_paths) - set(qa_roles) - set(aux):
        errors.append(f"--qa {role} is not named in the spec's qa_assets or auxiliary_qa")
    for role, a in list(qa.items()) + list(aux.items()) + [("target", spec["target"])]:
        if not isinstance(a, dict) or not a.get("product_id"):
            errors.append(f"{role} has no product_id: the link between the QA and the image cannot be confirmed")
        elif a["product_id"] != pid:
            errors.append(f"{role} is from {a['product_id']}, not the same product as {pid}: a QA layer is never "
                          "applied to another acquisition or processing version, whatever its grid")
    ev = spec["same_product_evidence"]
    if not (isinstance(ev, list) and ev and all(isinstance(e, str) and e.strip() for e in ev)):
        errors.append("same_product_evidence is empty: say how the QA and the target are known to come from one "
                      "product (the same STAC item, the same product ID in the metadata)")
    errors += grid_errors(spec["target"].get("grid") if isinstance(spec["target"], dict) else None, "the target")
    if metadata is not None:
        errors += _check_metadata(spec, product, metadata)
    return errors, {"product": product, "sensor": sensor, "bands": bands, "table": table, "excluded": excluded,
                    "qa_roles": qa_roles, "aux_roles": aux_roles, "label": label}


def _check_metadata(spec, product, metadata):
    errors = []
    if product == "sentinel-2-l2a":
        m = tr.parse_s2_metadata(metadata)
        uri = (m["product_uri"] or "").removesuffix(".SAFE")
        if uri != str(spec["product_id"]).removesuffix(".SAFE"):
            errors.append(f"the metadata is for {m['product_uri']}, the spec says {spec['product_id']}")
        if m["processing_baseline"] != spec["processing_baseline"]:
            errors.append(f"the metadata has baseline {m['processing_baseline']}, the spec says "
                          f"{spec['processing_baseline']}")
    else:
        m = tr.parse_landsat_mtl(json.loads(metadata))
        if m["product_id"] != spec["product_id"]:
            errors.append(f"the MTL is for {m['product_id']}, the spec says {spec['product_id']}")
        if m["processing_level"] != spec["processing_baseline"]:
            errors.append(f"the MTL has processing level {m['processing_level']}, the spec says "
                          f"{spec['processing_baseline']}")
        if str(m["platform"]).lower().replace("_", "-") != str(spec["platform"]).lower():
            errors.append(f"the MTL is for {m['platform']}, the spec says {spec['platform']}")
    return errors


def _aoi_geometries(path):
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    if obj.get("type") == "FeatureCollection":
        geoms = [f.get("geometry") for f in obj.get("features", [])]
    elif obj.get("type") == "Feature":
        geoms = [obj.get("geometry")]
    else:
        geoms = [obj]
    geoms = [g for g in geoms if g]
    if not geoms:
        raise MaskError([f"the AOI {path} has no geometry"])
    return geoms


# The run

def _open_qa(path, role, errors):
    import rasterio
    src = rasterio.open(path)
    if src.count != 1:
        errors.append(f"{role} has {src.count} bands; give one band")
    if np.dtype(src.dtypes[0]).kind not in "ui":
        errors.append(f"{role} holds {src.dtypes[0]}, not integer QA values")
    if src.crs is None:
        errors.append(f"{role} has no CRS")
    return src


def _missing(src, window, decoded_missing):
    """Pixels the QA file itself marks missing: its own mask band, or its declared NoData where the value does not
    already decode to a missing observation (SCL 0, the fill bit)."""
    from rasterio.enums import MaskFlags
    flags = src.mask_flag_enums[0]
    out = np.zeros((int(window.height), int(window.width)), bool)
    if MaskFlags.per_dataset in flags or MaskFlags.alpha in flags:
        out |= src.read_masks(1, window=window) == 0
    elif src.nodata is not None and MaskFlags.nodata in flags:
        out |= (src.read(1, window=window) == src.nodata) & ~decoded_missing
    return out


def build(spec, qa_paths, out_tmp, metadata=None, aoi=None, aoi_crs=None, target=None):
    """Check everything, then write the mask to out_tmp. Returns the provenance (status ok) or raises MaskError."""
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.transform import Affine
    from rasterio.windows import Window
    errors, ctx = check_spec(spec, qa_paths, metadata)
    g = spec["target"]["grid"] if isinstance(spec["target"], dict) else None
    if errors and grid_errors(g, "the target"):
        raise MaskError(errors)
    product, sensor, table, excluded = ctx["product"], ctx["sensor"], ctx["table"], ctx["excluded"]
    target_rec = {k: spec["target"].get(k) for k in ("item_id", "asset_id", "product_id")}
    if target is not None:
        with rasterio.open(target) as d:
            tg = tr._grid(d)
        if tg != _grid_like(g):
            errors.append(f"the target file's grid {tg} is not the spec's target grid {g}")
        target_rec.update(path=str(target), sha256=tr._sha256(target))
    if aoi is not None:
        from rasterio.crs import CRS
        if not aoi_crs or CRS.from_user_input(aoi_crs) != CRS.from_user_input(g["crs"]):
            errors.append(f"the AOI CRS {aoi_crs} is not the target CRS {g['crs']}; give the AOI in the target CRS")
    srcs, applied = {}, list(ctx["qa_roles"])
    try:
        for role in applied:
            if role in qa_paths:
                srcs[role] = _open_qa(qa_paths[role], role, errors)
        first = srcs.get(applied[0])
        qa_grid = tr._grid(first) if first is not None else None
        for role, s in srcs.items():
            if tr._grid(s) != qa_grid:
                errors.append(f"{role}'s grid {tr._grid(s)} is not {applied[0]}'s grid {qa_grid}")
        nest = None
        if qa_grid is not None and not grid_errors(g, "the target"):
            nest, nerr = nesting(_grid_like(g), qa_grid)
            errors += nerr
        if errors:
            raise MaskError(errors)
        geoms = _aoi_geometries(aoi) if aoi is not None else None
        k, row0, col0 = nest
        width, height = g["width"], g["height"]
        transform = Affine(*g["transform"])
        used = {b["number"] for b in ctx["bands"]}
        cols = (col0 + np.arange(width)) // k
        qc0, qc1 = int(cols.min()), int(cols.max()) + 1
        counts = {"total": 0, "outside_aoi": 0, "inside_aoi": 0, "valid": 0, "invalid": 0,
                  "more_than_one_reason": 0}
        by_reason = dict.fromkeys(sorted(excluded), 0)
        by_category = dict.fromkeys(CATEGORIES, 0)
        flag_counts, class_counts = {}, {}
        qa_missing_total = undefined_total = 0
        profile = {"driver": "GTiff", "dtype": "uint8", "count": 1, "crs": g["crs"], "transform": transform,
                   "width": width, "height": height, "compress": "deflate"}
        with rasterio.open(out_tmp, "w", **profile) as dst:
            step = max(k, STRIP // k * k)
            for r0 in range(0, height, step):
                r1 = min(height, r0 + step)
                rows = (row0 + np.arange(r0, r1)) // k
                qr0, qr1 = int(rows.min()), int(rows.max()) + 1
                qw = Window(qc0, qr0, qc1 - qc0, qr1 - qr0)
                idx = np.ix_(rows - qr0, cols - qc0)
                # a QA pixel its file marks missing says nothing: its flags are dropped, it is qa_missing
                if product == "sentinel-2-l2a":
                    raw = srcs["scl"].read(1, window=qw)
                    flags, undefined = decode_scl(raw)
                    missing = _missing(srcs["scl"], qw, flags["no_data"])
                    flags = {name: a & ~missing for name, a in flags.items()}
                    undefined &= ~missing
                else:
                    raw = srcs["qa_pixel"].read(1, window=qw)
                    rad = srcs["qa_radsat"].read(1, window=qw)
                    family = "oli" if sensor == "oli" else "tm_etm"
                    flags, conf, undefined = decode_qa_pixel(raw, family)
                    flags.update(confidence_flags(conf))
                    miss_p = _missing(srcs["qa_pixel"], qw, flags["fill"])
                    flags = {name: a & ~miss_p for name, a in flags.items()}
                    rflags = decode_qa_radsat(rad, sensor, used)
                    miss_r = _missing(srcs["qa_radsat"], qw, np.zeros(rad.shape, bool))
                    undefined = (undefined & ~miss_p) | (rflags.pop("undefined") & ~miss_r)
                    flags.update({name: a & ~miss_r for name, a in rflags.items()})
                    missing = miss_p | miss_r
                undefined_total += int(undefined.sum())
                if undefined_total:
                    continue
                # on the target grid (nearest: each target pixel takes the QA pixel it lies in)
                flags = {name: a[idx] for name, a in flags.items()}
                flags["qa_missing"] = missing[idx]
                inside = np.ones((r1 - r0, width), bool)
                if geoms is not None:
                    inside = geometry_mask(geoms, out_shape=(r1 - r0, width), invert=True, all_touched=False,
                                           transform=transform @ Affine.translation(0, r0))
                reasons, n = apply_policy(flags, excluded)
                bad = n > 0
                keep = inside & ~bad
                dst.write(keep.astype(np.uint8), 1, window=Window(0, r0, width, r1 - r0))
                counts["total"] += inside.size
                counts["inside_aoi"] += int(inside.sum())
                counts["outside_aoi"] += int((~inside).sum())
                counts["valid"] += int(keep.sum())
                counts["invalid"] += int((inside & bad).sum())
                counts["more_than_one_reason"] += int((inside & (n > 1)).sum())
                qa_missing_total += int((flags["qa_missing"] & inside).sum())
                for name, a in reasons.items():
                    by_reason[name] += int((a & inside).sum())
                for cat in CATEGORIES:
                    hit = np.zeros(inside.shape, bool)
                    for name, a in reasons.items():
                        if table[name][0] == cat:
                            hit |= a
                    by_category[cat] += int((hit & inside).sum())
                for name, a in flags.items():
                    flag_counts[name] = flag_counts.get(name, 0) + int((a & inside).sum())
                if product == "sentinel-2-l2a":
                    vals, c = np.unique(raw[idx][inside & ~flags["qa_missing"]], return_counts=True)
                    for v_, c_ in zip(vals.tolist(), c.tolist()):
                        class_counts[str(v_)] = class_counts.get(str(v_), 0) + c_
    except BaseException:
        Path(out_tmp).unlink(missing_ok=True)
        raise
    finally:
        for s in srcs.values():
            s.close()
    if undefined_total:
        Path(out_tmp).unlink(missing_ok=True)
        raise MaskError([f"{undefined_total} QA pixels hold values outside the definition of {ctx['label']} "
                         "(undefined bits, reserved confidences, or SCL classes above 11); nothing was written"])
    if counts["total"] != counts["outside_aoi"] + counts["inside_aoi"] or \
            counts["inside_aoi"] != counts["valid"] + counts["invalid"] or counts["total"] != width * height:
        Path(out_tmp).unlink(missing_ok=True)
        raise MaskError([f"pixel accounting failed: {counts}"])
    px = dict(counts)
    px["by_reason"] = {k: v for k, v in by_reason.items() if v}
    px["by_category"] = by_category
    px["valid_fraction_in_aoi"] = counts["valid"] / counts["inside_aoi"] if counts["inside_aoi"] else None
    analysable = counts["valid"] > 0
    with rasterio.open(out_tmp) as d:
        grid = tr._grid(d)
    qa_rec = {}
    for role in ctx["qa_roles"]:
        a = spec["qa_assets"][role]
        qa_rec[role] = {"asset_id": a.get("asset_id"), "item_id": a.get("item_id"), "product_id": a["product_id"],
                        "path": str(qa_paths[role]), "sha256": tr._sha256(qa_paths[role]), "grid": qa_grid,
                        "applied": True}
    aux = spec.get("auxiliary_qa") or {}
    for role, a in aux.items():
        qa_rec[role] = {"asset_id": a.get("asset_id"), "item_id": a.get("item_id"), "product_id": a["product_id"],
                        "path": str(qa_paths[role]) if role in qa_paths else None,
                        "sha256": tr._sha256(qa_paths[role]) if role in qa_paths else None, "applied": False,
                        "note": "auxiliary atmospheric QA: recorded, not applied (no validated exclusion rule)"}
    qa_values = {"missing": qa_missing_total, "undefined": 0}
    if product == "sentinel-2-l2a":
        qa_values["scl_class_counts"] = dict(sorted(class_counts.items(), key=lambda x: int(x[0])))
        note = ("SCL is the output of the processor of this processing baseline; the same acquisition processed at "
                "another processing baseline (for example the Collection 1 reprocessing) can give other classes, so "
                "the mask holds for this product only")
    else:
        qa_values["flag_counts"] = {k: v for k, v in sorted(flag_counts.items())}
        note = ("QA_PIXEL comes from the producer's cloud and shadow algorithm (CFMask) for this product; the bit "
                "layout differs between Landsat 4-7 and 8-9")
    return {
        "status": "ok", "kind": KIND, "schema_version": SCHEMA_VERSION, "errors": [],
        "product": product, "provider": spec["provider"], "collection": spec["collection"],
        "item_id": spec["item_id"], "product_id": spec["product_id"], "platform": spec["platform"],
        "processing_baseline": spec["processing_baseline"], "processing_baseline_note": note,
        "bands": ctx["bands"], "target": target_rec, "grid": grid,
        "same_product": {"evidence": spec["same_product_evidence"],
                         "checked": "the product IDs of the mask, every QA asset and the target are equal"
                                    + (" and equal the metadata" if metadata is not None else "")},
        "qa_assets": qa_rec, "qa_applied": list(ctx["qa_roles"]),
        "qa_not_applied": sorted(set(ctx["aux_roles"])),
        "policy": {"name": spec["policy"]["name"], "rationale": spec["policy"].get("rationale"),
                   "exclude": sorted(set(spec["policy"].get("exclude", []))),
                   "keep": sorted(set(spec["policy"].get("keep", []))),
                   "always_excluded": sorted(k for k, (_, r) in table.items() if r == "always"),
                   "excluded": sorted(excluded)},
        "flags": {k: {"category": c, "rule": r} for k, (c, r) in sorted(table.items())},
        "resampling": {"applied": k > 1, "method": "nearest" if k > 1 else "none", "factor": k,
                       "qa_resolution": qa_grid["transform"][0], "target_resolution": g["transform"][0],
                       "note": "each target pixel takes the QA pixel it lies in; the quality decision is "
                               "not finer than the QA pixel"},
        "aoi": None if aoi is None else {"path": str(aoi), "sha256": tr._sha256(aoi), "crs": aoi_crs,
                                         "rule": "pixel centre inside the polygon (GDAL rasterize, all_touched "
                                                 "false)"},
        "qa_values": qa_values, "pixels": px, "analysable": analysable,
        "analysable_note": None if analysable else ("no valid pixel inside the AOI: this acquisition cannot be "
                                                   "analysed here"),
        "quality_mask_scope": "one acquisition and one product; not a valid-pixel mask common to several "
                              "acquisitions",
        "output": {"path": None, "sha256": tr._sha256(out_tmp), "dtype": "uint8",
                   "values": {"0": "excluded", "1": "kept"}, "nodata": None}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--qa", action="append", default=[], metavar="ROLE=PATH",
                    help="scl, qa_pixel, qa_radsat, or an auxiliary QA (sr_cloud_qa, sr_atmos_opacity, sr_qa_aerosol)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--provenance", required=True)
    ap.add_argument("--target", help="the band GeoTIFF the mask is for; its grid must equal the spec's target grid")
    ap.add_argument("--metadata", help="MTD_MSIL2A.xml (Sentinel-2) or MTL.json (Landsat) of the product")
    ap.add_argument("--aoi", help="GeoJSON polygons in the target CRS")
    ap.add_argument("--aoi-crs", help="the CRS of the AOI coordinates (must be the target CRS)")
    a = ap.parse_args(argv)
    out, prov = (Path(os.path.abspath(x)) for x in (a.out, a.provenance))
    out_tmp = out.with_name(out.name + ".partial.tif")
    qa_paths, bad_qa = {}, []
    for item in a.qa:
        role, sep, path = item.partition("=")
        if not sep or not path or role in qa_paths:
            bad_qa.append(item)
        qa_paths[role] = Path(os.path.abspath(path))
    sources = {"spec": a.spec, "target": a.target, "metadata": a.metadata, "aoi": a.aoi}
    sources = {k: Path(os.path.abspath(v)) for k, v in sources.items() if v}
    sources.update({f"qa {k}": v for k, v in qa_paths.items()})
    clash = [k for k, v in {**sources, "output": out, "temporary output": out_tmp}.items() if tr._same(prov, v)]
    if clash or tr._same(prov.with_name(prov.name + ".partial"), out):
        print(f"the provenance path must differ from the {', '.join(clash) or 'output'} (links included); nothing "
              "was written", file=sys.stderr)
        return 2
    run_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    spec = None
    try:
        if bad_qa:
            raise MaskError([f"--qa {x}: give ROLE=PATH once per role" for x in bad_qa])
        clash = [k for k, v in sources.items() if tr._same(out, v) or tr._same(out_tmp, v)]
        if clash:
            raise MaskError([f"the output path is the {k} (links included)" for k in clash])
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        meta = Path(a.metadata).read_bytes() if a.metadata else None
        record = build(spec, qa_paths, out_tmp, meta, a.aoi, a.aoi_crs, a.target)
        record["output"]["path"] = str(out)
        record.update({"run_at": run_at, "versions": tr._versions(), "spec": tr._jsonable(spec)})
        tr._commit(out_tmp, out, prov, record)
        print(json.dumps({k: record[k] for k in ("status", "pixels", "analysable")}, allow_nan=False))
        if not record["analysable"]:
            print(record["analysable_note"], file=sys.stderr)
        return 0
    except Exception as e:
        if not any(tr._same(out_tmp, v) for v in sources.values()):
            out_tmp.unlink(missing_ok=True)
        reasons = e.args[0] if isinstance(e, tr.SpecError) and isinstance(e.args[0], list) else \
            [f"{type(e).__name__}: {e}"]
        target = prov.with_name(prov.stem + ".failed.json") if out.exists() and prov.exists() else prov
        record = {"status": "failed", "kind": KIND, "schema_version": SCHEMA_VERSION, "errors": reasons,
                  "run_at": run_at, "versions": tr._versions(), "output": None, "spec": tr._jsonable(spec)}
        try:
            tr._put_json(target, record)
        except Exception as w:
            print(f"could not write the failure record to {target}: {type(w).__name__}: {w}", file=sys.stderr)
        print("refused:\n- " + "\n- ".join(reasons), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
