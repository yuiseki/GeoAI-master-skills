"""R12-011: rerun from the fixed inputs into an independent folder and compare.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with scipy --with rasterio --with shapely \
        --with pyproj --with geopandas --with pyogrio --with pandas python scripts/rs12/r12_repro.py WORK_DIR

Fixed inputs: the saved STAC pages (ART/stac), the fetched windows and metadata (ART/raw_items, ART/reacquired/raw).
No network is used. Compared: (i) candidates: items.csv and pairs.csv (content and SHA-256), the eligibility of every
examined pair with its failing step and reason; (ii) provenance: every reflectance provenance of the examined items
traces to its quality mask provenance and to the fetched raw files by SHA-256, and the raw files to the product id of
the STAC item; (iii) rasters: the SHA-256 of every quality mask and reflectance raster made in both runs; no change
or class raster exists because no pair was eligible (not verified); (iv) the old-rules series on the re-acquired
data (s2_series.csv, s2_break.json). Writes outputs/rs12/reproducibility.json.
"""
import csv
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def eligibility_view(e):
    return [{"rank": x["rank"], "before": x["before_item"], "after": x["after_item"], "failed_step": x["failed_step"],
             "reason": x["reason"],
             "registration": {b: {"verdict": r["verdict"], "accepted": r["accepted_windows"],
                                  "dx": round((r.get("global") or {}).get("dx", 0.0), 6),
                                  "dy": round((r.get("global") or {}).get("dy", 0.0), 6)}
                              for b, r in (x["steps"].get("3_registration") or {}).items()}}
            for x in e["examined"]] + [{"status": e["status"]}]


def main():
    work = Path(sys.argv[1]).resolve()
    if work.exists():
        sys.exit(f"refused: {work} exists")
    work.mkdir(parents=True)
    res = {"work": str(work), "network": "not used"}
    # (i) candidates
    import r12_001_candidates as r1
    out0 = c.OUT
    c.OUT = work / "out"
    r1.c.OUT = c.OUT
    r1.rank()
    c.OUT = out0
    r1.c.OUT = out0
    same = {f: c.sha256(out0 / f) == c.sha256(work / "out" / f) for f in ("items.csv", "pairs.csv")}
    res["candidates"] = {"files_identical": same}
    import r12_pairs as rp
    el = {}
    for name in ("M", "S-PB"):
        rp.evaluate(name, work)
        a = json.loads((out0 / f"eligibility_{name}.json").read_text(encoding="utf-8"))
        b = json.loads((work / "out" / f"eligibility_{name}.json").read_text(encoding="utf-8"))
        el[name] = {"same_eligibility": eligibility_view(a) == eligibility_view(b), "status": [a["status"],
                                                                                              b["status"]]}
    res["eligibility"] = el
    # (ii) provenance chains and (iii) rasters
    chains, rasters = [], []
    for proc in sorted((c.ART / "proc").glob("*")):
        raw = c.ART / "raw_items" / proc.name
        fetch = json.loads((raw / "fetch.json").read_text(encoding="utf-8"))
        item = json.loads((raw / "item.json").read_text(encoding="utf-8"))
        ok = c.sha256(raw / "item.json") == fetch["files"]["item"]["sha256"] and all(
            c.sha256(fetch["files"][k]["path"]) == fetch["files"][k]["sha256"] for k in ("B04", "B08", "SCL",
                                                                                          "product", "granule"))
        mp = json.loads((proc / "mask.json").read_text(encoding="utf-8"))
        link = {"raw_files_match_fetch_record": ok, "product_id": item["properties"]["s2:product_uri"],
                "mask_product": mp.get("product_id") == item["properties"]["s2:product_uri"]}
        for role in ("red", "nir"):
            pr = json.loads((proc / f"{role}_refl.json").read_text(encoding="utf-8"))
            link[f"{role}_output_sha256"] = pr["output"]["sha256"] == c.sha256(proc / f"{role}_refl.tif")
            link[f"{role}_mask_provenance"] = (pr.get("quality_mask") or {}).get("provenance_sha256") == \
                c.sha256(proc / "mask.json")
            link[f"{role}_product"] = pr.get("product_id") == item["properties"]["s2:product_uri"]
        chains.append({"item": proc.name, **link, "complete": all(v for k, v in link.items() if k != "product_id")})
        for f in ("mask.tif", "red_refl.tif", "nir_refl.tif"):
            other = work / "proc" / proc.name / f
            rasters.append({"item": proc.name, "file": f, "identical": other.exists() and
                            c.sha256(proc / f) == c.sha256(other)})
    res["provenance"] = {"items": len(chains), "complete": sum(x["complete"] for x in chains), "detail": chains}
    res["rasters"] = {"compared": len(rasters), "identical": sum(x["identical"] for x in rasters),
                      "not_identical": [x for x in rasters if not x["identical"]],
                      "change_and_class_rasters": "not verified: no eligible pair, none was made"}
    # (iv) the old-rules series
    sys.path.insert(0, str(c.PROJECT / "scripts"))
    m = load("s2_series_repro", c.PROJECT / "scripts" / "03_s2.py")
    m.RAW, m.OUT = c.ART / "reacquired" / "raw", work / "old_rules"
    m.OUT.mkdir(parents=True)
    m.main()
    res["old_rules_series"] = {f: c.sha256(c.ART / "reacquired" / "out" / f) == c.sha256(work / "old_rules" / f)
                               for f in ("s2_series.csv", "s2_break.json")}
    res["verdict"] = {"candidates": all(same.values()) and all(v["same_eligibility"] for v in el.values()),
                      "provenance": res["provenance"]["complete"] == res["provenance"]["items"],
                      "rasters_made": res["rasters"]["identical"] == res["rasters"]["compared"],
                      "change_and_class_rasters": "not verified (none made)",
                      "old_rules_series": all(res["old_rules_series"].values())}
    c.write_json(c.OUT / "reproducibility.json", res)
    print(json.dumps({k: res[k] for k in ("candidates", "eligibility", "verdict")}, indent=1))
    print({k: res["provenance"][k] for k in ("items", "complete")}, {k: res["rasters"][k] for k in ("compared",
                                                                                                    "identical")})


if __name__ == "__main__":
    main()
