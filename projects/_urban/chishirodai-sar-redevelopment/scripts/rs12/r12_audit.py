"""R12-002 and R12-003: the audit of the old optical processing (AUD-01 to AUD-11) on the re-acquired windows.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with rasterio --with shapely --with pyproj \
        python scripts/rs12/r12_audit.py fetch     # MTD_MSIL2A.xml and band headers of the used items
    ... python scripts/rs12/r12_audit.py audit     # outputs/rs12/audit.json

The old raw data were deleted; MANIFEST_s2.json is lost, so the identity of the re-acquired windows with the old
ones cannot be checked (recorded as not reproducible for that check). Everything here is about the re-acquired data.
fetch: for every item the old rules used (outputs/rs12 re-acquired series), the product-metadata XML and the header
(scales, offsets, dtype, nodata) of each band asset; one request each, no retry (a 429 or 5xx stops). For the two
products bracketing D_opt, the B04 and B08 DN windows of the same original product from Earth Search Collection 1, to
check the asset state directly. audit: AUD-01 to AUD-11 (AUD-09 to AUD-11 read outputs/rs12/scp.json).
"""
import collections
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402
import r12_series as rs  # noqa: E402

RAW = c.ART / "reacquired" / "raw"
AUD = c.ART / "audit"
SERIES = c.ART / "reacquired" / "out" / "s2_series.csv"
HEADER_BANDS = ("B02", "B03", "B04", "B08", "B11", "B12", "SCL")
BRACKET = ("2023-08-25", "2023-10-16")


def used_items():
    return [r["item"] for r in csv.DictReader(open(SERIES, encoding="utf-8"))]


def fetch():
    import rasterio
    items = {it["id"]: it for it in json.loads((RAW / "s2_items.json").read_text(encoding="utf-8"))}
    tok = "?" + json.loads(c.http("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a"))["token"]
    (AUD / "xml").mkdir(parents=True, exist_ok=True)
    (AUD / "headers").mkdir(parents=True, exist_ok=True)

    def one(iid):
        it = items[iid]
        xp = AUD / "xml" / f"{iid}.xml"
        if not xp.exists():
            xp.write_bytes(c.http(it["assets"]["product-metadata"]["href"] + tok))
        hp = AUD / "headers" / f"{iid}.json"
        if not hp.exists():
            h = {}
            for b in HEADER_BANDS:
                with rasterio.open(it["assets"][b]["href"] + tok) as d:
                    h[b] = {"scales": list(d.scales), "offsets": list(d.offsets), "dtype": d.dtypes[0],
                            "nodata": d.nodata, "res": list(d.res)}
            h["stac_raster_bands"] = {b: ("raster:bands" in it["assets"][b]) for b in HEADER_BANDS}
            hp.write_text(json.dumps(h), encoding="utf-8")
        return iid

    with ThreadPoolExecutor(8) as ex:
        for k, _ in enumerate(ex.map(one, used_items())):
            if k % 100 == 0:
                print("fetched", k, flush=True)
    direct_check(items, tok)


def direct_check(items, tok):
    """B04 and B08 DN of the two bracketing products from Earth Search Collection 1, on the old window."""
    import rasterio
    from rasterio.windows import from_bounds
    sys.path.insert(0, str(c.PROJECT / "scripts"))
    out = []
    series = {r["date"]: r for r in csv.DictReader(open(SERIES, encoding="utf-8"))}
    for d in BRACKET:
        if d not in series:
            out.append({"date": d, "status": "date not in the re-acquired series"})
            continue
        iid = series[d]["item"]
        pid = items[iid]["properties"]["s2:product_uri"]
        feats, _ = c.stac_search("https://earth-search.aws.element84.com/v1/search", {
            "collections": ["sentinel-2-c1-l2a"], "intersects": {"type": "Point", "coordinates": [140.1949,
                                                                                                   35.6188]},
            "datetime": f"{d}T00:00:00Z/{d}T23:59:59Z", "limit": 20})
        same = [f for f in feats if f["properties"].get("s2:product_uri") == pid]
        rec = {"date": d, "pc_item": iid, "product_id": pid, "es_items_that_day": [f["id"] for f in feats],
               "es_same_product": [f["id"] for f in same]}
        if not same:
            rec["status"] = "no Earth Search Collection 1 item of the same product: not verified"
            out.append(rec)
            continue
        z = np.load(RAW / "s2" / f"{iid}.npz")
        a, b, cc, dd, e, f0 = z["transform"]
        h, w = z["B04"].shape
        box = (cc, f0 + h * e, cc + w * a, f0)
        eq = {}
        for band, asset in (("B04", "red"), ("B08", "nir")):
            with rasterio.open(same[0]["assets"][asset]["href"]) as src:
                win = from_bounds(*box, transform=src.transform).round_offsets().round_lengths()
                es = src.read(1, window=win)
            pc = z[band]
            eq[band] = {"shape_equal": es.shape == pc.shape,
                        "identical": bool(es.shape == pc.shape and np.array_equal(es, pc)),
                        "max_abs_diff": int(np.abs(es.astype(int) - pc.astype(int)).max()) if es.shape == pc.shape
                        else None}
        rec.update(status="checked", comparison=eq)
        out.append(rec)
    c.write_json(AUD / "direct_dn_check.json", out)


def audit():
    s = c.spec()
    items = {it["id"]: it for it in json.loads((RAW / "s2_items.json").read_text(encoding="utf-8"))}
    used = list(csv.DictReader(open(SERIES, encoding="utf-8")))
    arr = rs.load_items()
    by_id = {it["id"]: it for it in arr}
    site = rs.site_mask(arr[0]["transform"], arr[0]["arrays"]["SCL"].shape)
    res = {"data": "re-acquired windows (scripts/rs12/r12_reacquire.py); the old raw data and MANIFEST_s2.json were "
                   "deleted, so identity with the old data is not checkable",
           "manifest_check": "not reproducible: MANIFEST_s2.json is lost"}
    # AUD-01 offsets and quantification
    a01 = {"items": len(used), "xml_missing": [], "match": 0, "mismatch": []}
    for r in used:
        xp = AUD / "xml" / f"{r['item']}.xml"
        if not xp.exists():
            a01["xml_missing"].append(r["item"])
            continue
        off, qv = rs.xml_offsets(xp)
        want = -1000.0 if r["baseline"] >= "04.00" else None
        got = {b: off.get(rs.XML_BAND[b]) for b in rs.BANDS}
        ok = qv == 10000.0 and all(v == want for v in got.values())
        if ok:
            a01["match"] += 1
        else:
            a01["mismatch"].append({"item": r["item"], "baseline": r["baseline"], "offsets": got, "qv": qv})
    a01["verdict"] = ("assumption holds for every used product" if not a01["mismatch"] and not a01["xml_missing"]
                      else "conditional")
    res["AUD-01"] = a01
    # AUD-02 asset state
    tags = collections.Counter()
    rb = 0
    for r in used:
        hp = AUD / "headers" / f"{r['item']}.json"
        if hp.exists():
            h = json.loads(hp.read_text(encoding="utf-8"))
            for b in rs.BANDS:
                tags[(tuple(h[b]["scales"]), tuple(h[b]["offsets"]), h[b]["dtype"], str(h[b]["nodata"]))] += 1
            rb += any(h["stac_raster_bands"].values())
    direct = json.loads((AUD / "direct_dn_check.json").read_text(encoding="utf-8")) if \
        (AUD / "direct_dn_check.json").exists() else []
    res["AUD-02"] = {"band_headers": {str(k): v for k, v in tags.items()}, "items_with_stac_raster_bands": rb,
                     "direct_dn_check": direct,
                     "verdict": "headers carry no scale or offset; the original-DN state is checked directly only "
                                "for the products in direct_dn_check; the other products are not verified individually"}
    # AUD-03 DN 0 among kept pixels
    zero = []
    for r in used:
        it = by_id[r["item"]]
        keep = np.isin(it["arrays"]["SCL"], (4, 5, 6, 7)) & site
        n = {b: int((it["arrays"][b][keep] == 0).sum()) for b in rs.BANDS}
        if any(n.values()):
            zero.append({"date": r["date"], "item": r["item"], "dn0": n})
    res["AUD-03"] = {"dates_with_dn0_in_kept_site_pixels": len(zero), "detail": zero[:50]}
    # AUD-04, AUD-05: SCL classes in SITE (and the CTRL pixels inside the old box) by processing baseline
    import rasterio
    z = c.load_zones()
    with rasterio.open(z["files"]["ctrl"]["path"]) as d:
        ctrl_full, ct = d.read(1).astype(bool), d.transform
    a, _, x0, _, e, y0 = arr[0]["transform"]
    hh, ww = arr[0]["arrays"]["SCL"].shape
    rr, cc = np.mgrid[0:hh, 0:ww]
    cols = ((x0 + (cc + 0.5) * a - ct.c) / ct.a).astype(int)
    rows = ((y0 + (rr + 0.5) * e - ct.f) / ct.e).astype(int)
    inside = (rows >= 0) & (rows < ctrl_full.shape[0]) & (cols >= 0) & (cols < ctrl_full.shape[1])
    ctrl_box = np.zeros(site.shape, bool)
    ctrl_box[inside] = ctrl_full[rows[inside], cols[inside]]
    freq = {"SITE": collections.defaultdict(collections.Counter), "CTRL_in_old_box": collections.defaultdict(
        collections.Counter)}
    scl7 = []
    for r in used:
        it = by_id[r["item"]]
        for zn, zm in (("SITE", site), ("CTRL_in_old_box", ctrl_box)):
            for k, v in zip(*np.unique(it["arrays"]["SCL"][zm], return_counts=True)):
                freq[zn][it["pb"]][int(k)] += int(v)
        keep = np.isin(it["arrays"]["SCL"], (4, 5, 6, 7)) & site
        scl7.append({"date": r["date"], "baseline": it["pb"], "scl7_share_of_kept": float(
            (it["arrays"]["SCL"][keep] == 7).sum() / keep.sum())})
    def norm(cnt):
        t = sum(cnt.values())
        return {str(k): round(v / t, 4) for k, v in sorted(cnt.items())}
    res["AUD-04"] = {"scl_share_by_baseline": {zn: {pb: norm(cnt) for pb, cnt in sorted(f.items())}
                                               for zn, f in freq.items()},
                     "ctrl_scope": {"ctrl_pixels_in_old_box": int(ctrl_box.sum()), "ctrl_pixels_total":
                                    int(ctrl_full.sum()), "share": float(ctrl_box.sum() / ctrl_full.sum()),
                                    "status": "partial audit" if ctrl_box.any() else "not verifiable"}}
    by_pb = collections.defaultdict(list)
    for x in scl7:
        by_pb[x["baseline"]].append(x["scl7_share_of_kept"])
    res["AUD-05"] = {"scl7_share_of_kept_by_baseline": {pb: {"dates": len(v), "mean": float(np.mean(v)),
                                                             "max": float(np.max(v))} for pb, v in sorted(
        by_pb.items())}, "see": "scp.json V2 (SCL 7 excluded)"}
    # AUD-06 window alignment of the 20 m bands
    import pyproj  # noqa: F401
    sys.path.insert(0, str(c.PROJECT / "scripts"))
    origin = z["tile_origin"]
    off20 = [((x0 - origin[0]) / 20) % 1, ((origin[1] - y0) / 20) % 1]
    import shapely
    from pyproj import Transformer
    fc = json.loads((c.PROJECT / "labels/site.geojson").read_text(encoding="utf-8"))
    ring = fc["features"][0]["geometry"]["coordinates"][0]
    t = Transformer.from_crs("EPSG:4326", "EPSG:32654", always_xy=True)
    poly = shapely.Polygon(list(zip(*t.transform([p[0] for p in ring], [p[1] for p in ring]))))
    gx = np.arange(np.floor((poly.bounds[0] - origin[0]) / 20), np.ceil((poly.bounds[2] - origin[0]) / 20))
    gy = np.arange(np.floor((origin[1] - poly.bounds[3]) / 20), np.ceil((origin[1] - poly.bounds[1]) / 20))
    XX, YY = np.meshgrid(origin[0] + (gx + 0.5) * 20, origin[1] - (gy + 0.5) * 20)
    n20 = int(shapely.contains_xy(poly, XX, YY).sum())
    res["AUD-06"] = {"old_window_origin": [x0, y0], "tile_origin": origin,
                     "offset_in_20m_pixels": off20, "aligned_to_20m": off20 == [0.0, 0.0],
                     "site_pixels_10m": int(site.sum()), "site_pixels_20m_independent": n20,
                     "note": "B11, B12 and SCL were read onto the 10 m window by nearest; a 10 m window that does not "
                             "start on a 20 m edge reads the 20 m bands through a half-pixel fractional window; the "
                             "upsampled pixels are not independent"}
    # AUD-07 per-date kept shares
    sh = [float(r["share"]) for r in used]
    res["AUD-07"] = {"dates": len(sh), "share_min": min(sh), "share_median": float(np.median(sh)),
                     "dates_below_1": sum(x < 1 for x in sh), "see": "scp.json V9 (common pixels)"}
    # AUD-08 several items per date
    per = collections.defaultdict(list)
    for iid, it in items.items():
        per[it["properties"]["datetime"][:10]].append((iid, it["properties"].get("s2:processing_baseline")))
    multi = {d: v for d, v in per.items() if len(v) > 1}
    chosen = {r["date"]: r["item"] for r in used}
    mixed = [{"date": d, "items": v, "chosen": chosen.get(d)} for d, v in sorted(multi.items())
             if len({pb for _, pb in v}) > 1]
    res["AUD-08"] = {"dates_with_several_items": len(multi), "of_them_used": sum(d in chosen for d in multi),
                     "dates_with_different_baselines": len(mixed), "detail": mixed[:40]}
    scp = json.loads((c.OUT / "scp.json").read_text(encoding="utf-8")) if (c.OUT / "scp.json").exists() else None
    if scp:
        v = {r["version"]: r for r in scp["versions"]}
        res["AUD-09"] = {k: {kk: v[k].get(kk) for kk in ("computable", "change_point", "difference_to_D_opt_days",
                                                         "reason")} for k in ("V0", "V6", "V7")}
        res["AUD-10"] = {k: {kk: v[k].get(kk) for kk in ("computable", "change_point", "difference_to_D_opt_days",
                                                         "bracket", "reason")} for k in ("V0", "V4", "V5", "V10")}
        res["AUD-11"] = {k: {kk: v[k].get(kk) for kk in ("change_point", "previous", "gap_days",
                                                         "bracket_same_platform_orbit_baseline")}
                         for k in v if v[k]["computable"]}
    c.write_json(c.OUT / "audit.json", res)
    print(json.dumps({k: (v if not isinstance(v, dict) else {kk: vv for kk, vv in list(v.items())[:6]})
                      for k, v in res.items()}, indent=1, default=str)[:6000])


if __name__ == "__main__":
    {"fetch": fetch, "audit": audit}[sys.argv[1]]()
