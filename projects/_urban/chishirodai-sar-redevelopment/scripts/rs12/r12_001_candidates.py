"""R12-001: metadata of the candidate products and the ranked candidate pairs (no pixel value is read).

    python3 scripts/rs12/r12_001_candidates.py search     # STAC searches -> ART/stac/*.json (raw pages)
    python3 scripts/rs12/r12_001_candidates.py rank       # raw pages -> outputs/rs12/items.csv, pairs.csv, r12_001.json

`search` queries Planetary Computer sentinel-2-l2a and Earth Search sentinel-2-c1-l2a over the site point for the
fiscal years 2019 and 2024 (the baseline investigation) and the S-PB windows, and keeps every raw page. One request
each, no retry: a 429 or 5xx stops and is recorded (a failed search is not "no product"). `rank` reads only the saved
pages (so it can be rerun without the network), keeps MGRS 54SVE, and writes:
- items.csv: every item with product id, item id, sensing time, processing (generation) time, platform, relative
  orbit (from the product id), processing baseline, distributor, cloud cover, and metadata problems;
- pairs.csv: for M and S-PB, every candidate pair passing the metadata rules of the plan (same collection, platform,
  relative orbit, processing baseline and tile; cloud below 60 %; circular day-of-year difference <= 30), ranked by
  the fixed keys (max cloud, day-of-year difference, before time, after time, collection, before product id, after
  product id, before item id, after item id), independent of the order the catalogues returned;
- r12_001.json: the baseline investigation (processing baselines present in FY2019 and FY2024 per collection, and
  whether a common one exists), counts, searches and their outcome.
"""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402

SITE_POINT = {"type": "Point", "coordinates": [140.1949078559463, 35.61884481509456]}
SEARCHES = {"FY2019": ("2019-04-01T00:00:00Z", "2020-03-31T23:59:59Z"),
            "FY2024": ("2024-04-01T00:00:00Z", "2025-03-31T23:59:59Z"),
            "SPB_before": ("2022-11-01T00:00:00Z", "2023-02-28T23:59:59Z"),
            "SPB_after": ("2023-12-14T00:00:00Z", "2024-02-29T23:59:59Z")}
COLLECTION_ORDER = ["planetary-computer/sentinel-2-l2a", "earth-search/sentinel-2-c1-l2a"]
TILE = "54SVE"
FIELDS = ["collection", "item_id", "product_id", "sensing_time", "processing_time", "platform", "relative_orbit",
          "processing_baseline", "mgrs_tile", "cloud_cover", "problems"]


def item_row(collection, f):
    p = f.get("properties", {})
    tile = p.get("s2:mgrs_tile") or (p.get("grid:code") or "").replace("MGRS-", "") or None
    row = {"collection": collection, "item_id": f.get("id"), "product_id": p.get("s2:product_uri"),
           "sensing_time": p.get("datetime"), "processing_time": p.get("s2:generation_time"),
           "platform": (p.get("platform") or "").lower() or None, "relative_orbit": c.relative_orbit(
               p.get("s2:product_uri")), "processing_baseline": p.get("s2:processing_baseline"),
           "mgrs_tile": tile, "cloud_cover": p.get("eo:cloud_cover")}
    row["problems"] = ";".join(k for k in FIELDS[:-1] if row[k] in (None, ""))
    return row


def doy_difference(a, b):
    """Circular day-of-year difference (days) of two ISO times."""
    da, db = (dt.datetime.fromisoformat(x.replace("Z", "+00:00")).timetuple().tm_yday for x in (a, b))
    d = abs(da - db)
    return min(d, 365 - d)


def in_window(t, window):
    d = t[:10]
    return window[0] <= d <= window[1]


def pairs(rows, before, after, rules):
    """Candidate pairs by the plan's metadata rules, ranked by the fixed keys."""
    ok = [r for r in rows if not r["problems"] and r["mgrs_tile"] == TILE
          and r["cloud_cover"] < rules["max_scene_cloud_cover_percent"]]
    b = [r for r in ok if in_window(r["sensing_time"], before)]
    a = [r for r in ok if in_window(r["sensing_time"], after)]
    out = []
    for x in b:
        for y in a:
            if any(x[k] != y[k] for k in ("collection", "platform", "relative_orbit", "processing_baseline",
                                           "mgrs_tile")):
                continue
            d = doy_difference(x["sensing_time"], y["sensing_time"])
            if d > rules["max_day_of_year_difference"]:
                continue
            out.append({"collection": x["collection"], "platform": x["platform"], "relative_orbit": x["relative_orbit"],
                        "processing_baseline": x["processing_baseline"], "max_cloud": max(x["cloud_cover"],
                                                                                           y["cloud_cover"]),
                        "doy_difference": d, "before_time": x["sensing_time"], "after_time": y["sensing_time"],
                        "before_product": x["product_id"], "after_product": y["product_id"],
                        "before_item": x["item_id"], "after_item": y["item_id"],
                        "before_cloud": x["cloud_cover"], "after_cloud": y["cloud_cover"]})
    out.sort(key=lambda r: (r["max_cloud"], r["doy_difference"], r["before_time"], r["after_time"],
                            COLLECTION_ORDER.index(r["collection"]), r["before_product"], r["after_product"],
                            r["before_item"], r["after_item"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


def search():
    log = []
    for coll in COLLECTION_ORDER:
        url, cid = c.CATALOGS[coll]
        for name, (t0, t1) in SEARCHES.items():
            body = {"collections": [cid], "intersects": SITE_POINT, "datetime": f"{t0}/{t1}", "limit": 100}
            path = c.ART / "stac" / f"{coll.replace('/', '__')}__{name}.json"
            rec = {"collection": coll, "search": name, "url": url, "body": body, "path": str(path)}
            try:
                feats, pages = c.stac_search(url, body)
                c.write_json(path, {"request": {"url": url, "body": body}, "pages": pages,
                                    "searched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
                rec.update(status="ok", items=len(feats), sha256=c.sha256(path))
            except c.StopOnHttp as e:
                rec.update(status="stopped_http", error=str(e))
            except Exception as e:  # noqa: BLE001  a failed search is recorded, never read as "no product"
                rec.update(status="failed", error=f"{type(e).__name__}: {e}")
            log.append(rec)
            print(rec["collection"], rec["search"], rec["status"], rec.get("items"), flush=True)
    c.write_json(c.ART / "stac" / "search_log.json", log)


def rank():
    s = c.spec()
    sel = s["selection"]
    log = json.loads((c.ART / "stac" / "search_log.json").read_text(encoding="utf-8"))
    rows, seen = [], set()
    for rec in log:
        if rec["status"] != "ok":
            continue
        d = json.loads(Path(rec["path"]).read_text(encoding="utf-8"))
        for page in d["pages"]:
            for f in page["features"]:
                key = (rec["collection"], f["id"])
                if key not in seen:
                    seen.add(key)
                    rows.append(item_row(rec["collection"], f))
    rows.sort(key=lambda r: (COLLECTION_ORDER.index(r["collection"]), r["sensing_time"] or "", r["item_id"]))
    c.OUT.mkdir(parents=True, exist_ok=True)
    with open(c.OUT / "items.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    allp = {}
    for name in ("M", "S-PB"):
        win = sel["pairs"][name]
        allp[name] = pairs(rows, win["before"], win["after"], sel)
    with open(c.OUT / "pairs.csv", "w", newline="", encoding="utf-8") as f:
        keys = ["analysis", "rank"] + [k for k in next(iter([p for v in allp.values() for p in v]), {}) if k != "rank"]
        w = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        for name, ps in allp.items():
            for p in ps:
                w.writerow({"analysis": name, **p})
    complete = {(r["collection"]) for r in log if r["status"] == "ok"}
    inv = {}
    for coll in COLLECTION_ORDER:
        fy = {}
        for fy_name, (a, b) in (("FY2019", ("2019-04-01", "2020-03-31")), ("FY2024", ("2024-04-01", "2025-03-31"))):
            searched = any(r["collection"] == coll and r["search"] == fy_name and r["status"] == "ok" for r in log)
            pbs = sorted({r["processing_baseline"] for r in rows if r["collection"] == coll and r["mgrs_tile"] == TILE
                          and r["processing_baseline"] and a <= r["sensing_time"][:10] <= b})
            fy[fy_name] = {"searched": searched, "processing_baselines": pbs}
        common = sorted(set(fy["FY2019"]["processing_baselines"]) & set(fy["FY2024"]["processing_baselines"]))
        inv[coll] = {**fy, "common": common,
                     "decidable": fy["FY2019"]["searched"] and fy["FY2024"]["searched"]}
    decidable = all(v["decidable"] for v in inv.values())
    any_common = any(v["common"] for v in inv.values())
    result = {
        "step": "R12-001", "searches": log, "items": len(rows),
        "items_with_metadata_problems": sum(bool(r["problems"]) for r in rows),
        "items_not_54SVE": sum(r["mgrs_tile"] != TILE for r in rows if r["mgrs_tile"]),
        "baseline_investigation": inv,
        "main_analysis_status": ("not_analysable_processing_baseline" if decidable and not any_common else
                                 "candidates_possible" if any_common else "undecided_search_incomplete"),
        "pairs": {k: len(v) for k, v in allp.items()},
        "rank_keys": sel["rank"], "outputs": {"items.csv": c.sha256(c.OUT / "items.csv"),
                                              "pairs.csv": c.sha256(c.OUT / "pairs.csv")}}
    c.write_json(c.OUT / "r12_001.json", result)
    print(json.dumps({k: result[k] for k in ("items", "main_analysis_status", "pairs")}, indent=1))
    print(json.dumps(inv, indent=1))


if __name__ == "__main__":
    {"search": search, "rank": rank}[sys.argv[1]]()
