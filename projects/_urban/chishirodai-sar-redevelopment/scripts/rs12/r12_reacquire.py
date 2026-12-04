"""R12-004 (S-REPRO): re-acquire the old study's Sentinel-2 windows by its own rules and recompute its series and
change point with its own code, then compare with the published outputs.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with rasterio --with pyproj --with shapely \
        python scripts/rs12/r12_reacquire.py fetch      # scripts/01_fetch_s2.py, paths redirected
    ... python scripts/rs12/r12_reacquire.py series     # scripts/03_s2.py, paths redirected
    ... python scripts/rs12/r12_reacquire.py compare    # against outputs/s2_series.csv and outputs/s2_break.json

The old raw data (raw/s2/, MANIFEST_s2.json, s2_items.json) were deleted after a disk-full failure. By the
requester's instruction (plan change of RS-12b) the same search and windows are fetched again into
ART/reacquired/raw/. This is a re-acquisition, not the old raw data: the old SHA-256 are lost and identity cannot be
checked. The old modules are imported unchanged; only RAW and OUT are redirected, common.get is replaced by one
request without retry (a 429 or 5xx stops), and the thread pool is reduced from 24 to 8.
"""
import csv
import importlib.util
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402

OLD = c.PROJECT / "scripts"
sys.path.insert(0, str(OLD))
import common as oldcommon  # noqa: E402

RE = c.ART / "reacquired"
RAW = RE / "raw"
OUTR = RE / "out"


def single_get(url, data=None, tries=None, headers=None):
    return c.http(url, json.loads(data) if data else None)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def fetch():
    oldcommon.get = single_get
    m = load("fetch_s2", OLD / "01_fetch_s2.py")
    m.RAW = RAW
    m.ThreadPoolExecutor = lambda n: ThreadPoolExecutor(8)
    RAW.mkdir(parents=True, exist_ok=True)
    m.main()


def series():
    m = load("s2_series", OLD / "03_s2.py")
    m.RAW, m.OUT = RAW, OUTR
    OUTR.mkdir(parents=True, exist_ok=True)
    m.main()


def compare():
    old = list(csv.DictReader(open(c.PROJECT / "outputs/s2_series.csv", encoding="utf-8")))
    new = list(csv.DictReader(open(OUTR / "s2_series.csv", encoding="utf-8")))
    ob = json.loads((c.PROJECT / "outputs/s2_break.json").read_text(encoding="utf-8"))
    nb = json.loads((OUTR / "s2_break.json").read_text(encoding="utf-8"))
    items_new = json.loads((RAW / "s2_items.json").read_text(encoding="utf-8"))
    o = {r["date"]: r for r in old}
    n = {r["date"]: r for r in new}
    bands = ("B02", "B03", "B04", "B08", "B11", "B12")
    same_item, diff_item, diffs = [], [], []
    for d in sorted(set(o) & set(n)):
        (same_item if o[d]["item"] == n[d]["item"] else diff_item).append(d)
        diffs.append(max(abs(float(o[d][b]) - float(n[d][b])) for b in bands))
    used_old_items = {r["item"] for r in old}
    new_ids = {f["id"] for f in items_new}
    rec = {"step": "R12-004 S-REPRO", "data": "re-acquired (not the old raw data; identity not checkable)",
           "search": {"old_items": ob["items"], "new_items": len(items_new),
                      "old_used_items_missing_from_new_search": sorted(used_old_items - new_ids)},
           "dates": {"old": len(old), "new": len(new), "only_old": sorted(set(o) - set(n)),
                     "only_new": sorted(set(n) - set(o)), "both": len(set(o) & set(n)),
                     "same_item_chosen": len(same_item), "other_item_chosen": diff_item},
           "max_abs_reflectance_difference": {"max": max(diffs) if diffs else None,
                                              "dates_above_1e-5": sum(x > 1e-5 for x in diffs)},
           "break": {"old": {k: ob[k] for k in ("D_opt", "last_date_before", "dates_used", "dates_in_W",
                                                "items_below_80pct_clear", "site_pixels")},
                     "new": {k: nb[k] for k in ("D_opt", "last_date_before", "dates_used", "dates_in_W",
                                                "items_below_80pct_clear", "site_pixels")}},
           "files": {"new_series": {"path": str(OUTR / "s2_series.csv"), "sha256": c.sha256(OUTR / "s2_series.csv")},
                     "new_break": {"path": str(OUTR / "s2_break.json"), "sha256": c.sha256(OUTR / "s2_break.json")},
                     "manifest": {"path": str(RAW / "MANIFEST_s2.json"), "sha256": c.sha256(RAW / "MANIFEST_s2.json")}}}
    rec["reproduced"] = (rec["break"]["old"]["D_opt"] == rec["break"]["new"]["D_opt"]
                         and not rec["dates"]["only_old"] and not rec["dates"]["only_new"]
                         and rec["max_abs_reflectance_difference"]["dates_above_1e-5"] == 0)
    c.write_json(c.OUT / "s_repro.json", rec)
    print(json.dumps({k: rec[k] for k in ("search", "dates", "max_abs_reflectance_difference", "break",
                                          "reproduced")}, indent=1, default=str)[:4000])


if __name__ == "__main__":
    {"fetch": fetch, "series": series, "compare": compare}[sys.argv[1]]()
