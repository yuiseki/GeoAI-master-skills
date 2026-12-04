"""R12-008 and R12-010: the series variants (S-RAD, S-MASK series, S-COMMON, S-SEASON) and the optical change point
versions V0 to V10 (S-CP) on the re-acquired old windows. Exploratory: these series are not comparison-passed.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with shapely --with pyproj python \
        scripts/rs12/r12_series.py

Each version changes one factor of scripts/03_s2.py and keeps the others (SITE pixel centres in the outline; a date
used when >= 80 % of SITE is kept; one item per date, the one keeping more pixels; six band means; standardization
by the standard deviation over all used dates; rank.break_2seg in W with >= 5 dates per segment):
V0 the old rules; V1 per-band offsets and quantification from each product's MTD_MSIL2A.xml (S-RAD); V2 SCL 4, 5, 6
(SCL 7 excluded); V3 the main mask policy (SCL 2, 4, 5, 6, 7, 11 kept); V4 relative orbit R074 only; V5 processing
baseline 05.10 only; V6 standardization over the dates in W only; V7 no standardization; V8 NDVI (the mean of the
pixel NDVI of the kept pixels) as the single variable; V9 the SITE pixels kept on every used date (S-COMMON); V10
November to February only (S-SEASON). Writes outputs/rs12/scp.json, series.csv and mask_policy_q2.json.
"""
import csv
import datetime as dt
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common12 as c  # noqa: E402
from rank import break_2seg  # noqa: E402  the old study's change point

BANDS = ("B02", "B03", "B04", "B08", "B11", "B12")
XML_BAND = {"B02": "B2", "B03": "B3", "B04": "B4", "B08": "B8", "B11": "B11", "B12": "B12"}
W = ("2019-04-01", "2025-03-31")
D_OPT = "2023-10-16"
POLICIES = {"old_scl_4_7": (4, 5, 6, 7), "scl_4_6": (4, 5, 6), "main_clouds_and_shadows": (2, 4, 5, 6, 7, 11)}
VERSIONS = ("V0", "V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "V10")
RAW = c.ART / "reacquired" / "raw"


def xml_offsets(path):
    """{band: offset} and the quantification value from MTD_MSIL2A.xml (by band_id via Spectral_Information)."""
    root = ET.fromstring(Path(path).read_bytes())
    names = {}
    for e in root.iter("Spectral_Information"):
        names[e.get("bandId")] = e.get("physicalBand")
    off = {names.get(e.get("band_id")): float(e.text) for e in root.iter("BOA_ADD_OFFSET")}
    qv = [float(e.text) for e in root.iter("BOA_QUANTIFICATION_VALUE")]
    return off, (qv[0] if qv else None)


def orbit(item_id):
    return c.relative_orbit(item_id)


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def site_mask(transform, shape):
    import shapely
    from pyproj import Transformer
    fc = json.loads((c.PROJECT / "labels/site.geojson").read_text(encoding="utf-8"))
    ring = fc["features"][0]["geometry"]["coordinates"][0]
    t = Transformer.from_crs("EPSG:4326", "EPSG:32654", always_xy=True)
    poly = shapely.Polygon(list(zip(*t.transform([p[0] for p in ring], [p[1] for p in ring]))))
    a, b, cc_, d, e, f = transform
    rr, cc = np.mgrid[0:shape[0], 0:shape[1]]
    return shapely.contains_xy(poly, cc_ + (cc + 0.5) * a, f + (rr + 0.5) * e)


def load_items():
    items = json.loads((RAW / "s2_items.json").read_text(encoding="utf-8"))
    out = []
    for it in items:
        z = np.load(RAW / "s2" / f"{it['id']}.npz")
        out.append({"id": it["id"], "pb": str(z["processing_baseline"]), "datetime": str(z["datetime"]),
                    "date": str(z["datetime"])[:10], "platform": it["id"][:3], "orbit": orbit(it["id"]),
                    "arrays": {k: z[k] for k in BANDS + ("SCL",)}, "transform": tuple(z["transform"])})
    return out


def daily(items, site, version, xml_dir):
    """One row per date by the old rules with one factor changed."""
    valid = POLICIES["scl_4_6"] if version == "V2" else POLICIES["main_clouds_and_shadows"] if version == "V3" else \
        POLICIES["old_scl_4_7"]
    best, skipped = {}, {"no_xml": 0, "filtered": 0, "below_80": 0}
    for it in items:
        if version == "V4" and it["orbit"] != "R074":
            skipped["filtered"] += 1
            continue
        if version == "V5" and it["pb"] != "05.10":
            skipped["filtered"] += 1
            continue
        if version == "V10" and int(it["date"][5:7]) not in (11, 12, 1, 2):
            skipped["filtered"] += 1
            continue
        keep = np.isin(it["arrays"]["SCL"], valid) & site
        share = keep.sum() / site.sum()
        if share < 0.8:
            skipped["below_80"] += 1
            continue
        if version == "V1":
            xp = xml_dir / f"{it['id']}.xml"
            if not xp.exists():
                skipped["no_xml"] += 1
                continue
            off, qv = xml_offsets(xp)
            refl = {b: (it["arrays"][b][keep].astype(float) + off.get(XML_BAND[b], 0.0)) / qv for b in BANDS}
        else:
            o = 0.1 if it["pb"] >= "04.00" else 0.0
            refl = {b: it["arrays"][b][keep].astype(float) / 10000 - o for b in BANDS}
        row = {"date": it["date"], "item": it["id"], "share": float(share), "baseline": it["pb"],
               "platform": it["platform"], "orbit": it["orbit"], "keep": keep,
               **{b: float(refl[b].mean()) for b in BANDS}}
        with np.errstate(invalid="ignore", divide="ignore"):
            nd = (refl["B08"] - refl["B04"]) / (refl["B08"] + refl["B04"])
        row["NDVI"] = float(np.nanmean(nd))
        if row["date"] not in best or share > best[row["date"]]["share"]:
            best[row["date"]] = row
    return [best[d] for d in sorted(best)], skipped


def common_rows(rows, items_by_id, site):
    """V9: the SITE pixels kept on every used date; the band means over that set."""
    if not rows:
        return [], 0
    common = np.logical_and.reduce([r["keep"] for r in rows])
    n = int(common.sum())
    if n == 0:
        return [], 0
    out = []
    for r in rows:
        it = items_by_id[r["item"]]
        o = 0.1 if it["pb"] >= "04.00" else 0.0
        out.append({**{k: v for k, v in r.items() if k not in BANDS}, **{b: float(
            (it["arrays"][b][common].astype(float) / 10000 - o).mean()) for b in BANDS}})
    return out, n


def change_point(rows, version):
    """The change point record of one version, or the reason it cannot be computed."""
    inw = [r for r in rows if W[0] <= r["date"] <= W[1]]
    if version == "V8":
        Y = np.array([[r["NDVI"]] for r in rows])
    else:
        Y = np.array([[r[b] for b in BANDS] for r in rows])
    if len(inw) < 10:
        return {"version": version, "computable": False, "reason": f"{len(inw)} dates in W (fewer than 2 x 5)"}
    if version == "V6":
        Yw = np.array([[r[b] for b in BANDS] for r in inw])
        Yw = Yw / Yw.std(0)
    elif version in ("V7", "V8"):
        Yw = np.array([[r["NDVI"]] for r in inw]) if version == "V8" else np.array([[r[b] for b in BANDS] for r in inw])
    else:
        Y = Y / Y.std(0)
        Yw = Y[[W[0] <= r["date"] <= W[1] for r in rows]]
    k, sse = break_2seg(Yw, min_seg=5)
    a, b = inw[k - 1], inw[k]
    return {"version": version, "computable": True, "change_point": b["date"], "previous": a["date"],
            "gap_days": days(a["date"], b["date"]), "difference_to_D_opt_days": days(D_OPT, b["date"]),
            "bracket": {"before": {k_: a[k_] for k_ in ("date", "item", "platform", "orbit", "baseline")},
                        "after": {k_: b[k_] for k_ in ("date", "item", "platform", "orbit", "baseline")}},
            "bracket_same_platform_orbit_baseline": all(a[k_] == b[k_] for k_ in ("platform", "orbit", "baseline")),
            "dates_used": len(rows), "dates_in_W": len(inw),
            "sse": {r["date"]: (None if not np.isfinite(v) else round(float(v), 4)) for r, v in zip(inw, sse)}}


def q5(records, rule):
    comp = [r for r in records if r["computable"]]
    req = {v: next((r for r in records if r["version"] == v), None) for v in rule["required_versions"]}
    missing = [v for v, r in req.items() if not r or not r["computable"]]
    beyond = [r["version"] for r in comp if abs(r["difference_to_D_opt_days"]) > rule["max_abs_days_from_D_opt_computed_versions"]]
    wide = [v for v, r in req.items() if r and r["computable"] and r["gap_days"] > rule["max_bracket_gap_days_V4_V5"]]
    if beyond:
        verdict = "not_robust"
    elif missing:
        verdict = "undecidable"
    elif wide:
        verdict = "not_robust"
    else:
        verdict = "robust_relative_to_existing_estimate"
    return {"verdict": verdict, "computed": [r["version"] for r in comp],
            "not_computed": {r["version"]: r["reason"] for r in records if not r["computable"]},
            "beyond_60_days": beyond, "required_missing": missing, "required_gap_over_60": wide,
            "scope": rule["scope"]}


def mask_q2(items, site):
    """Q2 descriptive indices: per date (the item V0 chooses), SITE kept share and mean NDVI under each policy."""
    rows, _ = daily(items, site, "V0", None)
    by_id = {it["id"]: it for it in items}
    out = {}
    pairs = [("old_scl_4_7", "scl_4_6"), ("old_scl_4_7", "main_clouds_and_shadows")]
    per_date = []
    for r in rows:
        it = by_id[r["item"]]
        o = 0.1 if it["pb"] >= "04.00" else 0.0
        rec = {"date": r["date"], "item": r["item"]}
        for name, valid in POLICIES.items():
            keep = np.isin(it["arrays"]["SCL"], valid) & site
            rec[f"{name}_share"] = float(keep.sum() / site.sum())
            if keep.any():
                b4 = it["arrays"]["B04"][keep].astype(float) / 10000 - o
                b8 = it["arrays"]["B08"][keep].astype(float) / 10000 - o
                with np.errstate(invalid="ignore", divide="ignore"):
                    rec[f"{name}_ndvi"] = float(np.nanmean((b8 - b4) / (b8 + b4)))
            else:
                rec[f"{name}_ndvi"] = None
        per_date.append(rec)
    for a, b in pairs:
        comp = [x for x in per_date if x[f"{a}_ndvi"] is not None and x[f"{b}_ndvi"] is not None]
        dn = [abs(x[f"{a}_ndvi"] - x[f"{b}_ndvi"]) for x in comp]
        ds = [abs(x[f"{a}_share"] - x[f"{b}_share"]) for x in per_date]
        out[f"{a}_vs_{b}"] = {"dates": len(per_date), "comparable_dates": len(comp),
                              "not_computable_dates": len(per_date) - len(comp),
                              "share_of_dates_abs_ndvi_diff_ge_0.02": (sum(v >= 0.02 for v in dn) / len(dn)
                                                                       if dn else None),
                              "share_of_dates_abs_valid_share_diff_ge_0.05": sum(v >= 0.05 for v in ds) / len(ds),
                              "max_abs_ndvi_diff": max(dn) if dn else None, "max_abs_valid_share_diff": max(ds)}
    return out, per_date


def main():
    s = c.spec()
    items = load_items()
    t0 = items[0]["transform"]
    site = site_mask(t0, items[0]["arrays"]["SCL"].shape)
    by_id = {it["id"]: it for it in items}
    xml_dir = c.ART / "audit" / "xml"
    records, series_rows = [], []
    for v in VERSIONS:
        if v == "V9":
            base, skipped = daily(items, site, "V0", xml_dir)
            rows, n = common_rows(base, by_id, site)
            rec = change_point(rows, v) if rows else {"version": v, "computable": False,
                                                      "reason": "no SITE pixel is kept on every used date"}
            rec["common_pixels"] = n
        else:
            rows, skipped = daily(items, site, v, xml_dir)
            rec = change_point(rows, v)
        rec["skipped_items"] = skipped
        records.append(rec)
        for r in rows:
            series_rows.append({"version": v, **{k: r[k] for k in ("date", "item", "share", "baseline", "platform",
                                                                   "orbit", *BANDS, "NDVI")}})
        print(v, rec.get("change_point"), rec.get("difference_to_D_opt_days"), rec.get("gap_days"),
              rec.get("reason", ""), flush=True)
    verdict = q5(records, s["decision_rules"]["Q5"])
    c.write_json(c.OUT / "scp.json", {"step": "R12-010 S-CP", "data": "re-acquired windows (not the old raw data)",
                                      "status": "exploratory", "versions": records, "Q5": verdict,
                                      "D_opt_existing": D_OPT})
    with open(c.OUT / "series.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(series_rows[0]), lineterminator="\n")
        w.writeheader()
        for r in series_rows:
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()})
    q2, per_date = mask_q2(items, site)
    c.write_json(c.OUT / "mask_policy_q2.json", {"step": "R12-008 S-MASK (series)", "indices": q2,
                                                 "note": "descriptive; |differences|; dates of the V0 choice",
                                                 "per_date": per_date})
    print(json.dumps(verdict, indent=1))
    print(json.dumps(q2, indent=1))


if __name__ == "__main__":
    main()
