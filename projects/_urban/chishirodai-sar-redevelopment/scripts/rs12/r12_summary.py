"""Tables of the RS-12 report from outputs/rs12 (no new computation of results).

    python3 scripts/rs12/r12_summary.py

eligibility_table.csv: every examined pair with its failing step and the step values; existing_comparison.json: the
published results beside the RS-12 ones; sha256.csv: path and SHA-256 of every file in outputs/rs12 and of the RS-12
artifacts (inputs and outputs). Absolute paths of the repository in the text outputs are made repository-relative
first (no machine path in Git). comparability_table.csv is not written: no pair reached the comparison step.
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402


def main():
    rows = []
    for name in ("M", "S-PB"):
        e = json.loads((c.OUT / f"eligibility_{name}.json").read_text(encoding="utf-8"))
        if not e["examined"]:
            rows.append({"analysis": name, "rank": None, "status": e["status"], "failed_step": None,
                         "reason": "no candidate pair (no common processing baseline in FY2019 and FY2024)"})
        for x in e["examined"]:
            k = x["steps"].get("2_quality_mask_kept") or {}
            r = x["steps"].get("3_registration") or {}
            rows.append({"analysis": name, "rank": x["rank"], "before_item": x["before_item"],
                         "after_item": x["after_item"], "failed_step": x["failed_step"], "reason": x["reason"],
                         **{f"kept_{d}_{z}": round(v, 4) for d, s in k.items() for z, v in s.items()},
                         **{f"{b}_{q}": (round(v["global"][q], 4) if v.get("global") else None) for b, v in r.items()
                            for q in ("dx", "dy")},
                         **{f"{b}_verdict": v["verdict"] for b, v in r.items()},
                         **{f"{b}_accepted_windows": v["accepted_windows"] for b, v in r.items()}})
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(c.OUT / "eligibility_table.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    old = json.loads((c.PROJECT / "outputs/s2_break.json").read_text(encoding="utf-8"))
    rep = json.loads((c.OUT / "s_repro.json").read_text(encoding="utf-8"))
    scp = json.loads((c.OUT / "scp.json").read_text(encoding="utf-8"))
    blocks = json.loads((c.PROJECT / "outputs/blocks.json").read_text(encoding="utf-8"))
    cmpx = {"existing": {"D_opt": old["D_opt"], "last_date_before": old["last_date_before"],
                         "dates_used": old["dates_used"], "sse_min": old["sse_min"],
                         "D_sar": blocks["A"]["D_sar"], "D_sar_iqr": [blocks["A"]["D_sar_q1"], blocks["A"]["D_sar_q3"]],
                         "C2": blocks["C2"]},
            "rs12_old_rules_on_reacquired_data": rep["break"]["new"],
            "rs12_series_difference": rep["max_abs_reflectance_difference"],
            "rs12_change_points": {r["version"]: r.get("change_point") for r in scp["versions"]},
            "rs12_Q5": scp["Q5"]["verdict"],
            "main_analysis": json.loads((c.OUT / "analysis_M.json").read_text(encoding="utf-8"))["status"],
            "S-PB": json.loads((c.OUT / "analysis_S-PB.json").read_text(encoding="utf-8"))["status"],
            "note": "closeness to the existing results is neither a success nor a failure condition"}
    c.write_json(c.OUT / "existing_comparison.json", cmpx)
    for p in c.OUT.glob("*"):                              # repository-relative paths in the outputs kept in Git
        if p.suffix in (".json", ".csv", ".geojson"):
            t = p.read_text(encoding="utf-8")
            r = t.replace(str(c.ROOT) + "/", "")
            if r != t:
                p.write_text(r, encoding="utf-8")
    files = sorted(p for p in c.OUT.glob("*") if p.is_file() and p.name != "sha256.csv")
    art = sorted(p for sub in ("stac", "zones", "raw_items", "proc", "audit", "reacquired/out") for p in
                 (c.ART / sub).rglob("*") if p.is_file())
    with open(c.OUT / "sha256.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["path", "bytes", "sha256"])
        for p in files + art:
            w.writerow([str(p.relative_to(c.ROOT)), p.stat().st_size, c.sha256(p)])
    print(len(rows), "eligibility rows;", len(files) + len(art), "files hashed")


if __name__ == "__main__":
    main()
