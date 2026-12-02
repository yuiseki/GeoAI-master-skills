"""Read Sentinel-2 L2A items from STAC APIs and compare how each distributor stores the same band, for the dataset
references (planetary-computer/sentinel-2-l2a.md, earth-search/). A survey tool: it reports what the files and the
metadata say and does not convert anything for analysis.

    uvx --with numpy --with rasterio python s2_radiometry_probe.py item API COLLECTION ITEM [ASSET ...]
    uvx --with numpy --with rasterio python s2_radiometry_probe.py compare --epsg 32654 --bounds X0 Y0 X1 Y1 \
        API_A COLLECTION_A ITEM_A ASSET_A API_B COLLECTION_B ITEM_B ASSET_B [--offset-a -1000] [--offset-b 0]
    uvx --with numpy --with rasterio python s2_radiometry_probe.py scl API COLLECTION ITEM ASSET [--factor 6]
    uvx --with numpy --with rasterio python s2_radiometry_probe.py metadata API COLLECTION ITEM ASSET

API is pc (https://planetarycomputer.microsoft.com/api/stac/v1) or es (https://earth-search.aws.element84.com/v1),
or a full URL. Planetary Computer files are signed with the anonymous token of the collection, fetched per run and
never written out. Run without GDAL_DATA, PROJ_LIB, PROJ_DATA and GDAL_DRIVER_PATH from another GDAL (an Anaconda
install): with them, the GeoTIFFs here were read with no CRS (2026-12-02). s3:// hrefs (Earth Search's JPEG 2000 and some product metadata) are
reported, not read.

item      one JSON line per item: API, collection, ID, acquisition and processing times, processing baseline,
          product URI, platform, MGRS tile, relative orbit, earthsearch:boa_offset_applied, and per asset the media
          type, raster:bands (scale, offset, nodata) and what the GeoTIFF itself says (scale, offset, nodata, mask
          flags, data type, resolution, overviews).
compare   two assets on one window. Both must be on the same grid (same CRS, resolution and pixel origin), or it
          stops. Counts every pixel (both valid, only one invalid, both invalid; 0 is NoData), the DN range of each,
          the distribution of a - b, the share of pixels where a - b is exactly 1000, and, for the offsets given
          (DN units, added before dividing by 10000), the reflectance RMSE and the share of negative reflectance.
scl       a classification asset read three ways: full resolution, decimated by --factor through the file's
          overviews (rasterio out_shape), and full resolution then the centre pixel of each block. Class counts,
          values outside 0-11, and the agreement of the two decimated reads.
metadata  the L2A product metadata XML (MTD_MSIL2A.xml or Earth Search's product_metadata): processing baseline,
          product URI, BOA quantification value, BOA_ADD_OFFSET per band (band_id mapped to the band name through
          Spectral_Information).
"""
import argparse
import json
import sys
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np

PC = "https://planetarycomputer.microsoft.com/api/stac/v1"
ES = "https://earth-search.aws.element84.com/v1"
APIS = {"pc": PC, "es": ES}
SCL_CLASSES = set(range(12))
_TOKENS = {}


def _get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def get_item(api, collection, item):
    api = APIS.get(api, api)
    return json.loads(_get(f"{api}/collections/{collection}/items/{item}"))


def http_href(href):
    """The href to read over HTTP, or None for s3:// (not read here)."""
    return None if href.startswith("s3://") else href


def is_raster(asset):
    """Whether the asset is an image GDAL can open (GeoTIFF or JPEG 2000), judged from its media type."""
    t = (asset.get("type") or "").lower()
    return "tiff" in t or "jp2" in t


def signed(api, collection, href):
    if APIS.get(api, api) != PC or href is None:
        return href
    if collection not in _TOKENS:
        _TOKENS[collection] = json.loads(_get(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{collection}"))[
            "token"]
    return f"{href}?{_TOKENS[collection]}"


def compare_dn(a, b, nodata=0, offset_a=0, offset_b=0, quantification=10000.0):
    a, b = np.asarray(a).astype(np.int64), np.asarray(b).astype(np.int64)
    if a.shape != b.shape:
        raise SystemExit(f"shapes differ: {a.shape} {b.shape}")
    va, vb = a != nodata, b != nodata
    both = va & vb
    r = {"pixels": int(a.size), "both_valid": int(both.sum()), "only_a_invalid": int((~va & vb).sum()),
         "only_b_invalid": int((va & ~vb).sum()), "both_invalid": int((~va & ~vb).sum())}
    assert r["both_valid"] + r["only_a_invalid"] + r["only_b_invalid"] + r["both_invalid"] == r["pixels"]
    for name, x, v in (("a", a, va), ("b", b, vb)):
        r[f"dn_{name}"] = ({"min": int(x[v].min()), "median": float(np.median(x[v])), "max": int(x[v].max()),
                            "below_1000": int((x[v] < 1000).sum())} if v.any() else None)
    r["only_b_invalid_a_below_1000"] = int((va & ~vb & (a < 1000)).sum())
    r["only_a_invalid_b_below_1000"] = int((vb & ~va & (b < 1000)).sum())
    if not both.any():
        return r
    d = a[both] - b[both]
    r["diff"] = {"min": int(d.min()), "p01": float(np.percentile(d, 1)), "median": float(np.median(d)),
                 "p99": float(np.percentile(d, 99)), "max": int(d.max())}
    r["share_diff_eq_1000"] = float(np.mean(d == 1000))
    r["share_diff_eq_0"] = float(np.mean(d == 0))
    ra = (a[both] + offset_a) / quantification
    rb = (b[both] + offset_b) / quantification
    r["offsets_dn"] = {"a": offset_a, "b": offset_b}
    r["reflectance_rmse"] = float(np.sqrt(np.mean((ra - rb) ** 2)))
    r["share_negative_a"] = float(np.mean(ra < 0))
    r["share_negative_b"] = float(np.mean(rb < 0))
    return r


def scl_stats(a):
    vals, n = np.unique(np.asarray(a), return_counts=True)
    counts = {int(v): int(c) for v, c in zip(vals, n)}
    return {"pixels": int(np.asarray(a).size), "counts": counts,
            "outside_definition": int(sum(c for v, c in counts.items() if v not in SCL_CLASSES))}


def decimate_nearest(a, factor):
    """The centre pixel of each factor x factor block (the blocks that fit)."""
    h, w = (a.shape[0] // factor) * factor, (a.shape[1] // factor) * factor
    return a[factor // 2:h:factor, factor // 2:w:factor]


def agreement(x, y):
    x, y = np.asarray(x), np.asarray(y)
    if x.shape != y.shape:
        raise SystemExit(f"shapes differ: {x.shape} {y.shape}")
    return float(np.mean(x == y))


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_l2a_metadata(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = {"processing_baseline": None, "product_uri": None, "boa_quantification_value": None,
           "boa_add_offset_by_band": {}}
    names, offsets = {}, {}
    for e in root.iter():
        t = _local(e.tag)
        if t == "PROCESSING_BASELINE":
            out["processing_baseline"] = e.text
        elif t == "PRODUCT_URI":
            out["product_uri"] = e.text
        elif t == "BOA_QUANTIFICATION_VALUE":
            out["boa_quantification_value"] = float(e.text)
        elif t == "BOA_ADD_OFFSET":
            offsets[e.get("band_id")] = float(e.text)
        elif t == "Spectral_Information":
            names[e.get("bandId")] = e.get("physicalBand")
    out["boa_add_offset_by_band"] = {names.get(k, f"band_id {k}"): v for k, v in offsets.items()}
    return out


def _asset(item, name):
    if name not in item["assets"]:
        raise SystemExit(f"{item['id']} has no asset {name}: {sorted(item['assets'])}")
    return item["assets"][name]


def read_window(api, collection, item_id, asset, epsg, bounds):
    import rasterio
    from rasterio.windows import from_bounds
    item = get_item(api, collection, item_id)
    href = http_href(_asset(item, asset)["href"])
    if href is None:
        raise SystemExit(f"{item_id} {asset} is on s3:// and is not read here")
    with rasterio.open(signed(api, collection, href)) as src:
        if src.crs.to_epsg() != epsg:
            raise SystemExit(f"{item_id} {asset} is in {src.crs}, not EPSG:{epsg}")
        w = from_bounds(*bounds, transform=src.transform)
        if abs(w.col_off - round(w.col_off)) > 1e-6 or abs(w.row_off - round(w.row_off)) > 1e-6:
            raise SystemExit(f"the bounds are not on the pixel grid of {item_id} {asset}")
        w = w.round_offsets().round_lengths()
        return {"data": src.read(1, window=w), "transform": tuple(src.window_transform(w))[:6], "res": src.res}


def describe(api, collection, item_id, assets=()):
    import rasterio
    it = get_item(api, collection, item_id)
    p = it["properties"]
    rec = {"api": APIS.get(api, api), "collection": collection, "item": it["id"], "datetime": p.get("datetime"),
           "processing_time": p.get("s2:generation_time") or p.get("created"),
           "processing_baseline": p.get("s2:processing_baseline"), "product_uri": p.get("s2:product_uri"),
           "platform": p.get("platform"), "mgrs_tile": p.get("s2:mgrs_tile") or
           "".join(str(p.get(k, "")) for k in ("mgrs:utm_zone", "mgrs:latitude_band", "mgrs:grid_square")),
           "relative_orbit": p.get("sat:relative_orbit"),
           "boa_offset_applied": p.get("earthsearch:boa_offset_applied", "absent"), "assets": {}}
    for name in assets or ():
        a = _asset(it, name)
        rb = (a.get("raster:bands") or [{}])[0]
        info = {"type": a.get("type"), "href_scheme": a["href"].split(":", 1)[0],
                "raster_bands": {k: rb.get(k) for k in ("scale", "offset", "nodata", "data_type", "spatial_resolution")}}
        href = http_href(a["href"])
        if href is not None and is_raster(a):
            with rasterio.open(signed(api, collection, href)) as src:
                info["geotiff"] = {"driver": src.driver, "dtype": src.dtypes[0], "res": src.res, "nodata": src.nodata,
                                   "scales": list(src.scales), "offsets": list(src.offsets),
                                   "mask_flags": [str(f) for f in src.mask_flag_enums[0]],
                                   "overviews": src.overviews(1), "crs": str(src.crs)}
        rec["assets"][name] = info
    return rec


def scl_report(api, collection, item_id, asset, factor):
    import rasterio
    item = get_item(api, collection, item_id)
    href = http_href(_asset(item, asset)["href"])
    with rasterio.open(signed(api, collection, href)) as src:
        full = src.read(1)
        ovr = src.read(1, out_shape=(src.height // factor, src.width // factor))
        overviews = src.overviews(1)
        tags = src.tags(1)
    near = decimate_nearest(full, factor)
    h, w = min(near.shape[0], ovr.shape[0]), min(near.shape[1], ovr.shape[1])
    return {"item": item_id, "asset": asset, "overviews": overviews, "band_tags": tags,
            "full": scl_stats(full), "overview_read": scl_stats(ovr), "nearest_from_full": scl_stats(near),
            "agreement_overview_vs_nearest": agreement(ovr[:h, :w], near[:h, :w]), "factor": factor}


def metadata_report(api, collection, item_id, asset):
    item = get_item(api, collection, item_id)
    href = http_href(_asset(item, asset)["href"])
    if href is None:
        return {"item": item_id, "asset": asset, "read": False, "href": _asset(item, asset)["href"],
                "note": "s3:// href: not read here"}
    return {"item": item_id, "asset": asset, "read": True, **parse_l2a_metadata(_get(signed(api, collection, href)))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("item")
    s.add_argument("api")
    s.add_argument("collection")
    s.add_argument("item")
    s.add_argument("assets", nargs="*")
    s = sub.add_parser("compare")
    s.add_argument("--epsg", type=int, required=True)
    s.add_argument("--bounds", type=float, nargs=4, required=True)
    s.add_argument("--offset-a", type=float, default=0)
    s.add_argument("--offset-b", type=float, default=0)
    s.add_argument("spec", nargs=8)
    s = sub.add_parser("scl")
    s.add_argument("api")
    s.add_argument("collection")
    s.add_argument("item")
    s.add_argument("asset")
    s.add_argument("--factor", type=int, default=6)
    s = sub.add_parser("metadata")
    s.add_argument("api")
    s.add_argument("collection")
    s.add_argument("item")
    s.add_argument("asset")
    a = ap.parse_args(argv)
    if a.cmd == "item":
        out = describe(a.api, a.collection, a.item, a.assets)
    elif a.cmd == "compare":
        A = read_window(*a.spec[:4], a.epsg, tuple(a.bounds))
        B = read_window(*a.spec[4:], a.epsg, tuple(a.bounds))
        if A["transform"] != B["transform"] or A["res"] != B["res"]:
            raise SystemExit(f"the two windows are on different grids: {A['transform']} {B['transform']}")
        out = {"a": a.spec[:4], "b": a.spec[4:], "epsg": a.epsg, "bounds": a.bounds, "res": A["res"],
               **compare_dn(A["data"], B["data"], offset_a=a.offset_a, offset_b=a.offset_b)}
    elif a.cmd == "scl":
        out = scl_report(a.api, a.collection, a.item, a.asset, a.factor)
    else:
        out = metadata_report(a.api, a.collection, a.item, a.asset)
    print(json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    sys.exit(main())
