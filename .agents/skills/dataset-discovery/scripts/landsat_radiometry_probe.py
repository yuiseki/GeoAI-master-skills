"""Read Landsat Collection 2 Level-2 items from Planetary Computer (landsat-c2-l2) and report what the files, the STAC
item and the MTL metadata say, how the QA bands split a window, and how the scale and offset change NDVI. A survey
tool for the dataset references (landsat-c2-l2.md, planetary-computer/landsat-c2-l2.md): it does not prepare data for
analysis.

    uvx --with numpy --with rasterio python landsat_radiometry_probe.py item ITEM [ASSET ...]
    uvx --with numpy --with rasterio python landsat_radiometry_probe.py mtl ITEM
    uvx --with numpy --with rasterio python landsat_radiometry_probe.py window ITEM --bounds X0 Y0 X1 Y1 [--bands red nir08]
    uvx --with numpy --with rasterio python landsat_radiometry_probe.py cloudblocks ITEM [--block 40]

Files are signed with Planetary Computer's anonymous token for the collection, fetched per run and never written out.
Bounds are in the item's own CRS (proj:epsg) and must fall on the 30 m grid. Run without GDAL_DATA, PROJ_LIB,
PROJ_DATA and GDAL_DRIVER_PATH from another GDAL (an Anaconda install): with them, GeoTIFFs were read with no CRS.

item         platform, instruments, dates, WRS-2 path and row, collection category, processing level, CRS, and per
             asset raster:bands (scale, offset, nodata) and the GeoTIFF's own scale, offset, nodata, data type,
             resolution, mask flags and overviews; where the MTL metadata is.
mtl          the Level-2 sections of the MTL JSON: product contents, processing record, surface reflectance and
             temperature parameters (per band multiplier, additive offset, DN and reflectance limits).
window       the QA_PIXEL, QA_RADSAT and the given bands at full resolution over the bounds: pixels, fill (in the band
             DNs and in QA_PIXEL), cloud, cloud shadow, snow, cirrus, saturation of the bands read and of the others,
             dropped pixels, terrain occlusion, water, pixels with more than one reason, valid pixels (every pixel is
             valid or invalid), DNs outside 7273-43636 (reflectance below 0 or above 1; counted, not dropped), and
             NDVI from the DNs, with the scale only, and with the scale and offset.
cloudblocks  blocks of the full-resolution QA_PIXEL with the most cloud, to choose a window that holds cloud.
"""
import argparse
import json
import sys
import urllib.request

import numpy as np

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "landsat-c2-l2"
SR_SCALE, SR_OFFSET = 0.0000275, -0.2        # USGS Collection 2 Level-2 surface reflectance
ST_SCALE, ST_OFFSET = 0.00341802, 149.0      # surface temperature, kelvin
SR_VALID = (7273, 43636)                     # the product guides' "valid range": reflectance 0 to 1
_TOKEN = []

# QA_PIXEL (LSDS-1618 v4.0 table 5-5, LSDS-1619 v6.0 table 6-2): single bits, then 2-bit confidences
QA_BITS = {
    "tm_etm": {"fill": 0, "dilated_cloud": 1, "cloud": 3, "cloud_shadow": 4, "snow": 5, "clear": 6, "water": 7},
    "oli": {"fill": 0, "dilated_cloud": 1, "cirrus": 2, "cloud": 3, "cloud_shadow": 4, "snow": 5, "clear": 6,
            "water": 7},
}
QA_CONF = {
    "tm_etm": {"cloud_confidence": 8, "cloud_shadow_confidence": 10, "snow_confidence": 12},
    "oli": {"cloud_confidence": 8, "cloud_shadow_confidence": 10, "snow_confidence": 12, "cirrus_confidence": 14},
}
# QA_RADSAT (LSDS-1618 table 5-7, LSDS-1619 table 6-4): bit -> band label, and other flags
RADSAT_BANDS = {
    "tm": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6", 6: "7"},
    "etm": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6L", 6: "7", 8: "6H"},
    "oli": {0: "1", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6", 6: "7", 8: "9"},
}
RADSAT_FLAGS = {"tm": {"dropped_pixel": 9}, "etm": {"dropped_pixel": 9}, "oli": {"terrain_occlusion": 11}}
# Planetary Computer asset name -> band number (USGS band designations)
BAND_NUMBER = {
    "tm_etm": {"blue": 1, "green": 2, "red": 3, "nir08": 4, "swir16": 5, "swir22": 7},
    "oli": {"coastal": 1, "blue": 2, "green": 3, "red": 4, "nir08": 5, "swir16": 6, "swir22": 7},
}


def qa_family(platform):
    return "oli" if platform in ("landsat-8", "landsat-9") else "tm_etm"


def radsat_family(platform):
    return {"landsat-4": "tm", "landsat-5": "tm", "landsat-7": "etm"}.get(platform, "oli")


def band_number(platform, asset):
    table = BAND_NUMBER[qa_family(platform)]
    if asset not in table:
        raise SystemExit(f"{platform} has no surface reflectance band named {asset}: {sorted(table)}")
    return table[asset]


def sr_reflectance(dn):
    dn = np.asarray(dn, float)
    return np.where(dn == 0, np.nan, dn * SR_SCALE + SR_OFFSET)


def st_kelvin(dn):
    dn = np.asarray(dn, float)
    return np.where(dn == 0, np.nan, dn * ST_SCALE + ST_OFFSET)


def decode_qa_pixel(qa, family):
    qa = np.asarray(qa, np.int64)
    out = {k: ((qa >> b) & 1).astype(bool) for k, b in QA_BITS[family].items()}
    out.update({k: (qa >> b) & 3 for k, b in QA_CONF[family].items()})
    return out


def saturated_bands(rad, family):
    rad = np.asarray(rad, np.int64)
    out = {}
    for bit, label in RADSAT_BANDS[family].items():
        m = ((rad >> bit) & 1).astype(bool)
        if m.any():
            out[label] = m.tolist()
    return out


def radsat_flags(rad, family):
    rad = np.asarray(rad, np.int64)
    return {k: ((rad >> b) & 1).astype(bool) for k, b in RADSAT_FLAGS[family].items()}


def reasons(qa, rad, bands, platform):
    """Every pixel as valid or invalid, with the count of each reason (a pixel can have several)."""
    qa, rad = np.asarray(qa, np.int64), np.asarray(rad, np.int64)
    q = decode_qa_pixel(qa, qa_family(platform))
    fam = radsat_family(platform)
    used = {str(band_number(platform, a)) for a in bands}
    sat_used = np.zeros(qa.shape, bool)
    sat_other = np.zeros(qa.shape, bool)
    for bit, label in RADSAT_BANDS[fam].items():
        m = ((rad >> bit) & 1).astype(bool)
        if label in used:
            sat_used |= m
        else:
            sat_other |= m
    flags = radsat_flags(rad, fam)
    r = {"qa_fill": q["fill"], "dn_fill": np.any([np.asarray(b) == 0 for b in bands.values()], axis=0),
         "cloud": q["cloud"] | q["dilated_cloud"], "cloud_shadow": q["cloud_shadow"], "snow": q["snow"],
         "saturated_used_band": sat_used, **flags}
    if "cirrus" in q:
        r["cirrus"] = q["cirrus"]
    stack = np.array(list(r.values()))
    n = stack.sum(axis=0)
    out = {"pixels": int(qa.size), "by_reason": {k: int(v.sum()) for k, v in r.items()},
           "invalid": int((n > 0).sum()), "valid": int((n == 0).sum()), "more_than_one_reason": int((n > 1).sum()),
           "water": int(q["water"].sum()), "saturated_unused_band": int(sat_other.sum()),
           "clear_bit": int(q["clear"].sum())}
    assert out["valid"] + out["invalid"] == out["pixels"]
    out["valid_mask"] = n == 0
    return out


def ndvi_variants(red, nir):
    red, nir = np.asarray(red, float), np.asarray(nir, float)

    def nd(a, b):
        with np.errstate(all="ignore"):
            v = (b - a) / (b + a)
        v[~np.isfinite(v)] = np.nan
        return v

    return {"dn": nd(red, nir), "scale_only": nd(red * SR_SCALE, nir * SR_SCALE),
            "scale_and_offset": nd(red * SR_SCALE + SR_OFFSET, nir * SR_SCALE + SR_OFFSET)}


def ndvi_summary(v, mask=None):
    m = np.ones(v["dn"].shape, bool) if mask is None else mask
    out = {"pixels": int(m.sum()), "zero_denominator": {k: int(np.isnan(a[m]).sum()) for k, a in v.items()}}
    for k, a in v.items():
        x = a[m][np.isfinite(a[m])]
        out[k] = ({"median": float(np.median(x)), "p05": float(np.percentile(x, 5)), "p95": float(np.percentile(x, 95))}
                  if x.size else None)
    d = (v["scale_and_offset"] - v["dn"])[m]
    d = d[np.isfinite(d)]
    if d.size:
        out["scale_and_offset_minus_dn"] = {"median": float(np.median(d)), "min": float(d.min()), "max": float(d.max())}
    return out


def _get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def get_item(item_id):
    return json.loads(_get(f"{STAC}/collections/{COLLECTION}/items/{item_id}"))


def signed(href):
    if not _TOKEN:
        _TOKEN.append(json.loads(_get(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{COLLECTION}"))["token"])
    return f"{href}?{_TOKEN[0]}"


def describe(item_id, assets=()):
    import rasterio
    it = get_item(item_id)
    p = it["properties"]
    rec = {"item": it["id"], "platform": p.get("platform"), "instruments": p.get("instruments"),
           "datetime": p.get("datetime"), "created": p.get("created"),
           "wrs_path_row": [p.get("landsat:wrs_path"), p.get("landsat:wrs_row")],
           "collection_category": p.get("landsat:collection_category"),
           "collection_number": p.get("landsat:collection_number"), "processing_level": p.get("landsat:correction"),
           "epsg": p.get("proj:epsg") or p.get("proj:code"), "cloud_cover": p.get("eo:cloud_cover"),
           "metadata_assets": {k: it["assets"][k]["href"].split("?")[0] for k in ("mtl.json", "mtl.xml", "mtl.txt")
                               if k in it["assets"]},
           "assets": {}}
    for name in assets:
        if name not in it["assets"]:
            raise SystemExit(f"{item_id} has no asset {name}: {sorted(it['assets'])}")
        a = it["assets"][name]
        rb = (a.get("raster:bands") or [{}])[0]
        info = {"type": a.get("type"), "eo_bands": [b.get("name") or b.get("common_name") for b in a.get("eo:bands", [])],
                "raster_bands": {k: rb.get(k) for k in ("scale", "offset", "nodata", "data_type", "spatial_resolution")}}
        with rasterio.open(signed(a["href"])) as src:
            info["geotiff"] = {"dtype": src.dtypes[0], "res": list(src.res), "nodata": src.nodata,
                               "scales": list(src.scales), "offsets": list(src.offsets),
                               "mask_flags": [str(f) for f in src.mask_flag_enums[0]], "overviews": src.overviews(1),
                               "crs": str(src.crs), "shape": [src.height, src.width]}
        rec["assets"][name] = info
    return rec


def mtl(item_id):
    it = get_item(item_id)
    m = json.loads(_get(signed(it["assets"]["mtl.json"]["href"])))["LANDSAT_METADATA_FILE"]
    keep = ("PRODUCT_CONTENTS", "IMAGE_ATTRIBUTES", "LEVEL2_PROCESSING_RECORD", "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS",
            "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS")
    return {k: m[k] for k in keep if k in m}


def read_window(item_id, asset, bounds):
    import rasterio
    from rasterio.windows import from_bounds
    it = get_item(item_id)
    with rasterio.open(signed(it["assets"][asset]["href"])) as src:
        w = from_bounds(*bounds, transform=src.transform)
        if abs(w.col_off - round(w.col_off)) > 1e-6 or abs(w.row_off - round(w.row_off)) > 1e-6:
            raise SystemExit(f"the bounds are not on the 30 m grid of {item_id}")
        return src.read(1, window=w.round_offsets().round_lengths())


def window(item_id, bounds, bands=("red", "nir08")):
    platform = get_item(item_id)["properties"]["platform"]
    qa = read_window(item_id, "qa_pixel", bounds)
    rad = read_window(item_id, "qa_radsat", bounds)
    dn = {b: read_window(item_id, b, bounds) for b in bands}
    r = reasons(qa, rad, dn, platform)
    valid = r.pop("valid_mask")
    out = {"item": item_id, "platform": platform, "bounds": list(bounds), **r, "dn": {}}
    for b, a in dn.items():
        x = a[a != 0]
        out["dn"][b] = {"min": int(x.min()) if x.size else None, "max": int(x.max()) if x.size else None,
                        "below_valid_range": int(((a > 0) & (a < SR_VALID[0])).sum()),
                        "above_valid_range": int((a > SR_VALID[1]).sum()), "equal_65535": int((a == 65535).sum()),
                        "below_valid_range_among_valid": int(((a > 0) & (a < SR_VALID[0]) & valid).sum())}
    if "red" in dn and "nir08" in dn:
        out["ndvi_valid_pixels"] = ndvi_summary(ndvi_variants(dn["red"], dn["nir08"]), valid)
    return out


def cloudblocks(item_id, block=40, top=5):
    import rasterio
    it = get_item(item_id)
    with rasterio.open(signed(it["assets"]["qa_pixel"]["href"])) as src:
        qa = src.read(1).astype(np.int64)
        t = src.transform
    fam = qa_family(it["properties"]["platform"])
    q = decode_qa_pixel(qa, fam)
    cloud = (q["cloud"] | q["dilated_cloud"]) & ~q["fill"]
    h, w = (qa.shape[0] // block) * block, (qa.shape[1] // block) * block
    share = cloud[:h, :w].reshape(h // block, block, w // block, block).mean(axis=(1, 3))
    fill = q["fill"][:h, :w].reshape(h // block, block, w // block, block).mean(axis=(1, 3))
    water = q["water"][:h, :w].reshape(h // block, block, w // block, block).mean(axis=(1, 3))
    cand = [(abs(share[i, j] - 0.5), i, j) for i in range(share.shape[0]) for j in range(share.shape[1])
            if fill[i, j] == 0 and water[i, j] < 0.1 and 0.2 <= share[i, j] <= 0.8]
    out = []
    for _, i, j in sorted(cand)[:top]:
        x0, y1 = t * (j * block, i * block)
        x1, y0 = t * ((j + 1) * block, (i + 1) * block)
        out.append({"bounds": [x0, y0, x1, y1], "cloud_share": round(float(share[i, j]), 3)})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("item")
    s.add_argument("item")
    s.add_argument("assets", nargs="*")
    s = sub.add_parser("mtl")
    s.add_argument("item")
    s = sub.add_parser("window")
    s.add_argument("item")
    s.add_argument("--bounds", type=float, nargs=4, required=True)
    s.add_argument("--bands", nargs="+", default=["red", "nir08"])
    s = sub.add_parser("cloudblocks")
    s.add_argument("item")
    s.add_argument("--block", type=int, default=40)
    a = ap.parse_args(argv)
    if a.cmd == "item":
        out = describe(a.item, a.assets)
    elif a.cmd == "mtl":
        out = mtl(a.item)
    elif a.cmd == "window":
        out = window(a.item, tuple(a.bounds), a.bands)
    else:
        out = cloudblocks(a.item, a.block)
    print(json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    sys.exit(main())
