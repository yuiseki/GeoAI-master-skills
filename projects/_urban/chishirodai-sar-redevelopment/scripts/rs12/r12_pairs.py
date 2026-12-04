"""R12-005 to R12-007: the eligibility of the ranked candidate pairs (five steps) and the analysis of the first pair
that passes, with the skill's own scripts (remote-sensing-comparability). No algorithm is reimplemented here: this
script fetches windows, writes the specs and counts mask pixels.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with scipy --with rasterio --with shapely \
        --with pyproj --with geopandas --with pyogrio --with pandas python scripts/rs12/r12_pairs.py evaluate S-PB
    ... python scripts/rs12/r12_pairs.py analyse S-PB [--work DIR]

evaluate: pairs.csv in rank order, at most 10 (selection.max_pairs_examined); for each: (1) product check and the
reflectance conversion of B04 and B08 (quality_mask.py, to_reflectance.py) exit 0; (2) the quality mask keeps >= 0.90
of SITE and >= 0.80 of CTRL on each date; (3) measure_registration.py passes for B04 and B08; (4) compare_scenes.py
passes overall with coverage measured_all_bands; (5) the AOI x common valid mask x both NDVI valid masks covers >= 0.90
of SITE and >= 0.80 of CTRL (counted from the 0/1 masks; no index value is read). The first failure discards the pair
and the next is examined; the first pair passing all five is selected. Writes outputs/rs12/eligibility_<name>.json.

analyse: for the selected pair only: index_change.py (after_minus_before, scale 1), classify_raster.py with the four
symmetric tables, zonal_summary.py for SITE and CTRL, the SITE and CTRL statistics, the threshold sensitivity, the
decision rules of Q3 and Q4, the planar areas and the areal scale diagnostic. Writes outputs/rs12/analysis_<name>.json
and threshold_sensitivity_<name>.csv. --work puts the run under another folder (the reproducibility check, R12-011).

HTTP: one request per file, no retry; a 429 or 5xx stops the run and is recorded.
"""
import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402

sys.path.insert(0, str(c.SKILL))
import classify_raster as cr  # noqa: E402
import compare_scenes as cs  # noqa: E402
import index_change as ic  # noqa: E402
import measure_registration as mr  # noqa: E402
import quality_mask as qm  # noqa: E402
import spectral_indices as si  # noqa: E402
import to_reflectance as tr  # noqa: E402
import zonal_summary as zs  # noqa: E402

UTM = "EPSG:32654"
BANDS = {"red": ("B04", 3), "nir": ("B08", 7)}
ASSETS = {"planetary-computer/sentinel-2-l2a": {"B04": "B04", "B08": "B08", "SCL": "SCL",
                                                "product": "product-metadata", "granule": "granule-metadata"},
          "earth-search/sentinel-2-c1-l2a": {"B04": "red", "B08": "nir", "SCL": "scl",
                                             "product": "product_metadata", "granule": "granule_metadata"}}
STATE_EVIDENCE = {
    "planetary-computer/sentinel-2-l2a": ["dataset card planetary-computer/sentinel-2-l2a.md: band assets store the "
                                          "original product DN (no scale or offset tags, no raster:bands); same DNs "
                                          "as the Earth Search Collection 1 COG of the same product (checked on "
                                          "54SUE products, 2026-12-02); not checked on this product"],
    "earth-search/sentinel-2-c1-l2a": ["dataset card earth-search/sentinel-2-c1-l2a.md: the Collection 1 COG holds "
                                       "the product DN; not checked on this product"]}
_tokens = {}


def token(coll):
    if not coll.startswith("planetary"):
        return ""
    if "s2" not in _tokens:
        _tokens["s2"] = "?" + json.loads(c.http("https://planetarycomputer.microsoft.com/api/sas/v1/token/"
                                                "sentinel-2-l2a"))["token"]
    return _tokens["s2"]


def feature(coll, item_id):
    for p in sorted((c.ART / "stac").glob(f"{coll.replace('/', '__')}__*.json")):
        for page in json.loads(p.read_text(encoding="utf-8"))["pages"]:
            for f in page["features"]:
                if f["id"] == item_id:
                    return f
    raise KeyError(f"{item_id} not in the saved searches of {coll}")


def window(href, bounds, path):
    from rasterio.windows import from_bounds
    with rasterio.open(href) as s:
        w = from_bounds(*bounds, transform=s.transform)
        if abs(w.col_off - round(w.col_off)) > 1e-6 or abs(w.row_off - round(w.row_off)) > 1e-6:
            raise RuntimeError(f"the fetch extent is not on the pixel edges of {href.split('?')[0]}")
        w = w.round_offsets().round_lengths()
        data = s.read(1, window=w)
        prof = {"driver": "GTiff", "height": data.shape[0], "width": data.shape[1], "count": 1,
                "dtype": s.dtypes[0], "crs": s.crs, "transform": s.window_transform(w), "nodata": s.nodata}
        tags = {"scales": list(s.scales), "offsets": list(s.offsets), "dtype": s.dtypes[0], "nodata": s.nodata}
    with rasterio.open(path, "w", **prof) as d:
        d.write(data, 1)
    return tags


def fetch_item(coll, item_id, bounds):
    """Windows of B04, B08 (10 m) and SCL (20 m), the product and granule metadata and the STAC item."""
    d = c.ART / "raw_items" / item_id
    done = d / "fetch.json"
    if done.exists():
        return json.loads(done.read_text(encoding="utf-8"))
    d.mkdir(parents=True, exist_ok=True)
    f = feature(coll, item_id)
    (d / "item.json").write_text(json.dumps(f), encoding="utf-8")
    a, tok = ASSETS[coll], token(coll)
    rec = {"collection": coll, "item_id": item_id, "product_id": f["properties"]["s2:product_uri"], "files": {},
           "asset_tags": {}, "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    for key in ("B04", "B08", "SCL"):
        href = f["assets"][a[key]]["href"]
        rec["asset_tags"][key] = window(href + tok, bounds, d / f"{key}.tif")
        rec["files"][key] = {"url": href, "path": str(d / f"{key}.tif"), "sha256": c.sha256(d / f"{key}.tif")}
    for key, name in (("product", "product.xml"), ("granule", "granule.xml")):
        href = f["assets"][a[key]]["href"]
        (d / name).write_bytes(c.http(href + tok))
        rec["files"][key] = {"url": href, "path": str(d / name), "sha256": c.sha256(d / name)}
    rec["files"]["item"] = {"path": str(d / "item.json"), "sha256": c.sha256(d / "item.json")}
    c.write_json(done, rec)
    return rec


def grid_of(path):
    with rasterio.open(path) as d:
        return tr._grid(d)


def convert(item, s, work):
    """Step 1: quality mask and reflectance of B04 and B08 (the skill's scripts), written under work/proc/<item>
    from the raw files (never overwritten). Returns (ok, record, scene)."""
    raw = Path(item["files"]["B04"]["path"]).parent
    d = work / "proc" / item["item_id"]
    d.mkdir(parents=True, exist_ok=True)
    f = json.loads((raw / "item.json").read_text(encoding="utf-8"))
    p = f["properties"]
    coll = item["collection"]
    provider, collection = coll.split("/")
    pid, iid, pb = p["s2:product_uri"], item["item_id"], p["s2:processing_baseline"]
    platform = p["platform"].lower()
    meta = tr.parse_s2_metadata((raw / "product.xml").read_bytes())
    pol = s["main_analysis"]["quality_mask_policy"]
    out = {"product_metadata": {"product_uri": meta["product_uri"], "processing_baseline": meta["processing_baseline"],
                                "quantification_value": meta["quantification_value"],
                                "band_offsets": {k: meta["band_offsets"].get(k) for k in ("B4", "B8")}}}
    mspec = {"schema_version": 1, "provider": provider, "collection": collection, "item_id": iid, "product_id": pid,
             "platform": platform, "processing_baseline": pb,
             "qa_assets": {"scl": {"asset_id": ASSETS[coll]["SCL"], "item_id": iid, "product_id": pid}},
             "bands": ["B04", "B08"],
             "target": {"item_id": iid, "asset_id": ASSETS[coll]["B04"], "product_id": pid,
                        "grid": grid_of(raw / "B04.tif")},
             "same_product_evidence": [f"SCL, B04 and B08 are assets of the STAC item {iid} ({provider}), "
                                       f"s2:product_uri {pid}"],
             "policy": {"name": pol["name"], "exclude": pol["exclude"], "keep": pol["keep"],
                        "rationale": "RS-12 main policy (rs12_analysis_spec.json): clouds, cloud shadows and cirrus "
                                     "are not the surface; water, snow, SCL 2 and 7 are kept and counted"}}
    (d / "mask.spec.json").write_text(json.dumps(mspec), encoding="utf-8")
    for old in ("mask.tif", "mask.json"):
        (d / old).unlink(missing_ok=True)
    code = qm.main(["--spec", str(d / "mask.spec.json"), "--qa", f"scl={raw / 'SCL.tif'}", "--target",
                    str(raw / "B04.tif"), "--metadata", str(raw / "product.xml"), "--out", str(d / "mask.tif"),
                    "--provenance", str(d / "mask.json")])
    out["quality_mask_exit"] = code
    if code != 0:
        out["errors"] = json.loads((d / "mask.json").read_text(encoding="utf-8")).get("errors")
        return False, out, None
    bands = {}
    for role, (band, number) in BANDS.items():
        off = meta["band_offsets"].get(tr.s2_band(band), 0.0)
        qv = meta["quantification_value"]
        rs = {"schema_version": 1, "provider": provider, "api_version": "STAC API v1", "collection": collection,
              "item_id": iid, "asset_id": ASSETS[coll][band], "product_id": pid, "platform": platform,
              "product_level": "L2A", "processing_baseline": pb, "band_name": band, "band_number": number,
              "radiometric_state": "raw_dn", "preservation_state": "lossless", "quantification_value": qv,
              "band_offsets": {tr.s2_band(band): off} if off else {}, "scale": 1 / qv, "offset": off / qv,
              "fill_values": [0], "coefficient_source": f"product-metadata (MTD_MSIL2A.xml) of {pid}: "
                                                         f"BOA_QUANTIFICATION_VALUE {qv}, BOA_ADD_OFFSET {off}",
              "state_evidence": STATE_EVIDENCE[coll], "conflicts": []}
        sp = d / f"{role}.spec.json"
        sp.write_text(json.dumps(rs), encoding="utf-8")
        for old in (f"{role}_refl.tif", f"{role}_refl.json"):
            (d / old).unlink(missing_ok=True)
        code = tr.main([str(raw / f"{band}.tif"), "--spec", str(sp), "--metadata", str(raw / "product.xml"), "--out",
                        str(d / f"{role}_refl.tif"), "--provenance", str(d / f"{role}_refl.json"), "--mask",
                        str(d / "mask.tif"), "--mask-provenance", str(d / "mask.json")])
        out[f"{role}_conversion_exit"] = code
        if code != 0:
            out["errors"] = json.loads((d / f"{role}_refl.json").read_text(encoding="utf-8")).get("errors")
            return False, out, None
        bands[role] = {"reflectance": str(d / f"{role}_refl.tif"), "provenance": str(d / f"{role}_refl.json"),
                       "quality_mask_provenance": str(d / "mask.json")}
    scene = {"bands": bands, "product_metadata": str(raw / "product.xml"), "granule_metadata":
             str(raw / "granule.xml"), "stac_item": str(raw / "item.json")}
    return True, out, scene


def zones():
    z = c.load_zones()
    arr = {}
    for k in ("site", "ctrl", "registration_exclude"):
        with rasterio.open(z["files"][k]["path"]) as d:
            arr[k] = d.read(1).astype(bool)
            arr["grid"] = tr._grid(d)
    return z, arr


def shares(mask, zs_):
    return {"SITE": float(mask[zs_["site"]].mean()), "CTRL": float(mask[zs_["ctrl"]].mean())}


def registration_spec(s, ref, mov, band, z):
    r = s["main_analysis"]["registration_rules"]
    why = {"min_valid_fraction": "the validated condition of the sub-pixel allowance (RS-10)",
           "min_texture_std": "RS-10 rule: below this spread a window is water or a flat surface",
           "min_peak_ncc": "RS-10 rule", "max_ambiguity_ratio": "RS-10 rule", "min_windows": "RS-10 rule",
           "min_quadrants": "RS-10 rule", "max_local_spread_pixels": "RS-10 rule",
           "max_fraction_beyond_tolerance": "RS-10 rule"}
    acc = {k: {"value": r[k], "rationale": why[k]} for k in why}
    return {"schema_version": 1, "purpose": f"RS-12 registration of {band}",
            "purpose_rationale": "the pixel comparison of the pair needs measured alignment of every band",
            "band": band, "scenes": {"reference": ref, "moving": mov},
            "aoi": {"path": z["aoi_geojson"]["path"], "crs": UTM},
            "measurement_region": {"window_size_pixels": r["window_size_pixels"],
                                   "window_step_pixels": r["window_step_pixels"],
                                   "exclude_mask": {"path": z["files"]["registration_exclude"]["path"],
                                                    "rationale": "SITE + 200 m, tiles labelled 1, 2, NA or not "
                                                                 "labelled, WorldCover water (RS-12 plan)"},
                                   "selection_rule": "a regular grid of 48-pixel windows from the AOI corner, every "
                                                     "48 pixels, fixed in the plan",
                                   "stable_features_rationale": "roads and roofs of tiles labelled 0 (one AI "
                                                                "model's visual judgment; not verified)",
                                   "decided_before_measurement": True},
            "method": {"name": mr.METHOD_NAME, "subpixel": r["subpixel"],
                       "search_radius_pixels": r["search_radius_pixels"]},
            "acceptance": acc, "tolerance": {"pixels": r["tolerance_pixels"],
                                             "rationale": "a third of a pixel (RS-10 and RS-11 rule)"}}


def evaluate(name, work):
    s = c.spec()
    z, Z = zones()
    bounds = z["fetch_bounds"]
    sel = s["selection"]
    rows = [r for r in csv.DictReader(open(c.OUT / "pairs.csv", encoding="utf-8")) if r["analysis"] == name]
    rows.sort(key=lambda r: int(r["rank"]))
    win = sel["pairs"][name]
    tol = s["main_analysis"]["comparison_tolerances"]
    result = {"analysis": name, "max_pairs_examined": sel["max_pairs_examined"], "candidates": len(rows),
              "examined": [], "selected": None, "rules": sel["eligibility_order"]}
    for r in rows[:sel["max_pairs_examined"]]:
        ev = {"rank": int(r["rank"]), "before_item": r["before_item"], "after_item": r["after_item"],
              "collection": r["collection"], "steps": {}, "failed_step": None, "reason": None}
        result["examined"].append(ev)
        pd_ = work / "pairs" / f"{name}_rank{int(r['rank']):02d}"
        pd_.mkdir(parents=True, exist_ok=True)
        try:
            items = {k: fetch_item(r["collection"], r[f"{k}_item"], bounds) for k in ("before", "after")}
            scenes, conv = {}, {}
            for k, it in items.items():
                ok, rec, sc = convert(it, s, work)
                conv[k] = rec
                scenes[k] = sc
                if not ok:
                    break
            ev["steps"]["1_product_and_reflectance"] = conv
            if not all(scenes.get(k) for k in ("before", "after")):
                ev.update(failed_step=1, reason="product check or reflectance conversion stopped")
                continue
            if grid_of(scenes["before"]["bands"]["red"]["reflectance"]) != Z["grid"]:
                raise RuntimeError("the reflectance grid is not the zones grid")
            kept = {}
            for k in ("before", "after"):
                with rasterio.open(Path(scenes[k]["bands"]["red"]["quality_mask_provenance"]).with_suffix(".tif")) \
                        as d:
                    kept[k] = shares(d.read(1) == 1, Z)
            ev["steps"]["2_quality_mask_kept"] = kept
            if any(v["SITE"] < sel["final_valid_share"]["SITE_min"] or v["CTRL"] < sel["final_valid_share"][
                    "CTRL_min"] for v in kept.values()):
                ev.update(failed_step=2, reason=f"quality mask kept share below SITE 0.90 or CTRL 0.80: {kept}")
                continue
            regs, rr = [], {}
            for role, (band, _) in BANDS.items():
                spec = registration_spec(s, {"bands": {role: scenes["before"]["bands"][role]},
                                             "product_metadata": scenes["before"]["product_metadata"],
                                             "granule_metadata": scenes["before"]["granule_metadata"]},
                                         {"bands": {role: scenes["after"]["bands"][role]},
                                          "product_metadata": scenes["after"]["product_metadata"],
                                          "granule_metadata": scenes["after"]["granule_metadata"]}, role, z)
                sp = pd_ / f"reg_{role}.spec.json"
                sp.write_text(json.dumps(spec), encoding="utf-8")
                od = pd_ / f"reg_{role}"
                code = mr.main(["--spec", str(sp), "--out-dir", str(od)])
                rep = json.loads((od / "registration_report.json").read_text(encoding="utf-8"))
                rr[band] = {"exit": code, "verdict": rep.get("verdict"), "reasons": rep.get("reasons") or
                            rep.get("errors"), "accepted_windows": rep.get("accepted_windows"),
                            "windows_total": rep.get("windows_total"), "global": rep.get("global"),
                            "max_window_magnitude": rep.get("max_window_magnitude"), "report": str(od /
                                                                                                    "registration_report.json")}
                regs.append({"path": str(od / "registration_report.json"),
                             "sha256": c.sha256(od / "registration_report.json")})
            ev["steps"]["3_registration"] = rr
            if any(v["verdict"] != "pass" for v in rr.values()):
                ev.update(failed_step=3, reason="registration " + ", ".join(f"{b} {v['verdict']}" for b, v in
                                                                             rr.items()))
                continue
            cspec = {"schema_version": 1, "purpose": "temporal_surface_reflectance",
                     "purpose_rationale": f"RS-12 {name}: the pixel comparison of NDVI between the two winters",
                     "bands": ["red", "nir"],
                     "aoi": {"path": z["aoi_geojson"]["path"], "crs": UTM, "rationale": "the RS-12 analysis AOI"},
                     "scenes": {"before": scenes["before"], "after": scenes["after"]},
                     "tolerances": {"acquisition_interval_days": {**win["acquisition_interval_days"],
                                                                  "rationale": "RS-12 plan for this analysis"},
                                    "day_of_year_difference": {"max": tol["day_of_year_difference"],
                                                               "rationale": "the same winter season (RS-12 plan)"},
                                    "sun_zenith_difference_deg": {"max": tol["sun_zenith_difference_deg"],
                                                                  "rationale": "RS-06 to RS-11 rule"},
                                    "view_angle_difference_deg": {"max": tol["view_angle_difference_deg"],
                                                                  "rationale": "the same relative orbit"}},
                     "alignment": {"registration_reports": regs, "tolerance_pixels":
                                   s["main_analysis"]["registration_rules"]["tolerance_pixels"],
                                   "rationale": "a third of a pixel (RS-10 rule)"}}
            sp = pd_ / "comparison.spec.json"
            sp.write_text(json.dumps(cspec), encoding="utf-8")
            code = cs.main(["compare", "--spec", str(sp), "--out-dir", str(pd_ / "cmp")])
            rep = json.loads((pd_ / "cmp" / "comparability.json").read_text(encoding="utf-8"))
            cov = ((rep.get("checks") or {}).get("alignment") or {}).get("values", {}).get("coverage")
            ev["steps"]["4_comparison"] = {"exit": code, "overall": (rep.get("overall") or {}).get("verdict"),
                                           "failed": (rep.get("overall") or {}).get("failed"),
                                           "abstained": (rep.get("overall") or {}).get("abstained"),
                                           "coverage": cov, "errors": rep.get("errors"),
                                           "checks": {k: v["verdict"] for k, v in (rep.get("checks") or {}).items()},
                                           "pixels": rep.get("pixels"), "report": str(pd_ / "cmp" /
                                                                                       "comparability.json")}
            if (rep.get("overall") or {}).get("verdict") != "pass" or cov != "measured_all_bands":
                ev.update(failed_step=4, reason=f"comparison {(rep.get('overall') or {}).get('verdict')} "
                                                f"(failed {(rep.get('overall') or {}).get('failed')}, abstained "
                                                f"{(rep.get('overall') or {}).get('abstained')}, coverage {cov})")
                continue
            idx = {}
            for k in ("before", "after"):
                ispec = {"schema_version": 1, "index": "NDVI", "rationale": f"RS-12 {name}",
                         "denominator_tolerance": {"value": s["main_analysis"]["index"]["denominator_tolerance"],
                                                   "rationale": "about 100 quantization steps of the sum (RS-11)"},
                         "bands": {"red": scenes[k]["bands"]["red"], "nir": scenes[k]["bands"]["nir"]},
                         "aoi": {"path": z["aoi_geojson"]["path"], "crs": UTM, "rationale": "the RS-12 analysis AOI"}}
                sp = pd_ / f"ndvi_{k}.spec.json"
                sp.write_text(json.dumps(ispec), encoding="utf-8")
                code = si.main(["--spec", str(sp), "--out-dir", str(pd_ / f"ndvi_{k}")])
                idx[k] = {"exit": code, "provenance": str(pd_ / f"ndvi_{k}" / "spectral_index.json")}
            ev["steps"]["5_indices"] = idx
            if any(v["exit"] != 0 for v in idx.values()):
                ev.update(failed_step=5, reason="an NDVI run stopped or has no valid pixel")
                continue
            with rasterio.open(pd_ / "cmp" / "common_valid_mask.tif") as d:
                m = d.read(1) == 1
            for k in ("before", "after"):
                with rasterio.open(pd_ / f"ndvi_{k}" / "spectral_index_valid_mask.tif") as d:
                    m &= d.read(1) == 1
            fv = shares(m, Z)
            ev["steps"]["5_final_valid_share"] = fv
            if fv["SITE"] < sel["final_valid_share"]["SITE_min"] or fv["CTRL"] < sel["final_valid_share"]["CTRL_min"]:
                ev.update(failed_step=5, reason=f"final valid share below SITE 0.90 or CTRL 0.80: {fv}")
                continue
            ev["failed_step"], ev["reason"] = None, "passed all five steps"
            result["selected"] = {**ev, "pair_dir": str(pd_), "ndvi": {k: v["provenance"] for k, v in idx.items()},
                                  "comparison": str(pd_ / "cmp" / "comparability.json")}
            break
        except c.StopOnHttp as e:
            ev.update(failed_step="http", reason=str(e))
            result["stopped"] = str(e)
            break
    result["status"] = ("selected" if result["selected"] else "stopped_http" if result.get("stopped") else
                        "not_analysable_no_eligible_pair")
    c.write_json(work / "out" / f"eligibility_{name}.json" if work != c.ART else c.OUT / f"eligibility_{name}.json",
                 result)
    print(json.dumps({"status": result["status"], "examined": [(e["rank"], e["failed_step"], e["reason"]) for e in
                                                                result["examined"]]}, indent=1, default=str))
    return result


def thresholds_table(t):
    return {"name": f"exploratory dNDVI split at +-{t}",
            "source": "RS-12 plan (rs12_analysis_spec.json main_analysis.thresholds), fixed before the run",
            "applies_to": {"index": "NDVI", "difference": "after_minus_before", "scale": 1},
            "limits": "a split of an index difference set for comparison with RS-11; not claimed optimal for "
                      "demolition; not land cover change; no field data",
            "classes": [{"name": "decrease", "min": None, "max": -t, "change": True},
                        {"name": "no_change", "min": -t, "max": t, "change": False},
                        {"name": "increase", "min": t, "max": None, "change": True}]}


def areal_scale(bounds):
    from pyproj import CRS, Proj
    p = Proj(CRS.from_user_input(UTM))
    xs = np.linspace(bounds[0], bounds[2], 5)
    ys = np.linspace(bounds[1], bounds[3], 5)
    from pyproj import Transformer
    t = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True)
    vals = []
    for x in xs:
        for y in ys:
            lon, lat = t.transform(x, y)
            vals.append(p.get_factors(lon, lat).areal_scale)
    return {"points": 25, "min": float(min(vals)), "max": float(max(vals)),
            "max_abs_deviation": float(max(abs(v - 1) for v in vals))}


def analyse(name, work):
    s = c.spec()
    z, Z = zones()
    el_path = (work / "out" if work != c.ART else c.OUT) / f"eligibility_{name}.json"
    el = json.loads(el_path.read_text(encoding="utf-8"))
    out_dir = work / "out" if work != c.ART else c.OUT
    if not el["selected"]:
        rec = {"analysis": name, "status": el["status"], "reason": "no eligible pair: no change is computed"}
        c.write_json(out_dir / f"analysis_{name}.json", rec)
        print(rec)
        return rec
    sel = el["selected"]
    pd_ = Path(sel["pair_dir"])
    chg = pd_ / "dndvi"
    code = ic.main(["--before-index", sel["ndvi"]["before"], "--after-index", sel["ndvi"]["after"], "--comparison",
                    sel["comparison"], "--difference", "after_minus_before", "--scale", "1", "--out-dir", str(chg)])
    crec = json.loads((chg / "index_change.json").read_text(encoding="utf-8"))
    rec = {"analysis": name, "pair": {k: sel[k] for k in ("rank", "before_item", "after_item", "collection")},
           "index_change": {"exit": code, "pixels": crec.get("pixels"), "values": crec.get("values"),
                            "dates": (crec.get("comparison") or {}).get("dates"),
                            "alignment_evidence": (crec.get("alignment_evidence") or {}).get("coverage"),
                            "path": str(chg / "index_change.json")}}
    if code != 0:
        rec["status"] = "change_not_computed"
        c.write_json(out_dir / f"analysis_{name}.json", rec)
        return rec
    with rasterio.open(chg / "index_change.tif") as d:
        v = d.read(1).astype(np.float64)
    q = s["main_analysis"]["thresholds"]
    ths = [q["primary"]] + q["sensitivity"]
    stats, sens = {}, []
    for zn, zm in (("SITE", Z["site"]), ("CTRL", Z["ctrl"])):
        x = v[zm & np.isfinite(v)]
        stats[zn] = {"pixels": int(zm.sum()), "change_valid": int(x.size), "change_valid_share": x.size / zm.sum(),
                     "mean": float(x.mean()), "median": float(np.median(x)),
                     **{f"p{p:02d}": float(np.percentile(x, p)) for p in (5, 25, 75, 95)}}
    classes = {}
    for t in sorted(ths):
        tp = pd_ / f"table_{t}.json"
        tp.write_text(json.dumps(thresholds_table(t)), encoding="utf-8")
        od = pd_ / f"classes_{t}"
        code = cr.main([str(chg / "index_change.tif"), "--thresholds", str(tp), "--value-scale", "1",
                        "--provenance", str(chg / "index_change.json"), "--out-dir", str(od)])
        crj = json.loads((od / "classes.json").read_text(encoding="utf-8"))
        with rasterio.open(od / "classes.tif") as d:
            cl = d.read(1)
        row = {"threshold": t, "classify_exit": code}
        for zn, zm in (("SITE", Z["site"]), ("CTRL", Z["ctrl"])):
            ok = zm & (cl != 255)
            n = int(ok.sum())
            dec, noc, inc = (int((ok & (cl == k)).sum()) for k in (1, 2, 3))
            row.update({f"{zn}_valid": n, f"{zn}_decrease": dec / n, f"{zn}_no_change": noc / n,
                        f"{zn}_increase": inc / n, f"{zn}_absolute_change": (dec + inc) / n,
                        f"{zn}_decrease_area_m2": dec * 100.0})
        row["SITE_minus_CTRL_decrease"] = row["SITE_decrease"] - row["CTRL_decrease"]
        row["CTRL_over_SITE_absolute_change"] = (row["CTRL_absolute_change"] / row["SITE_absolute_change"]
                                                 if row["SITE_absolute_change"] else None)
        row["area_accounting_m2"] = {k: a["m2"] for k, a in crj["area_accounting"]["areas"].items()}
        row["classes_sha256"] = crj["outputs"]["classes"]["sha256"]
        sens.append(row)
        classes[t] = od
    # zonal summary of the primary split (SITE and CTRL zones, pixel centre)
    od = classes[q["primary"]]
    zout = out_dir / f"zonal_{name}.csv"
    for pth in (zout, Path(str(zout) + ".report.json")):
        pth.unlink(missing_ok=True)
    zcode = zs.main(["classes", str(od / "classes.tif"), z["zones_gpkg"]["path"], "--zone-id", "zone", "--legend",
                     str(od / "legend.csv"), "--provenance", str(od / "classes.json"), "--area-unit", "m2",
                     "--min-valid-pixels", str(s["main_analysis"]["zonal_min_valid_pixels"]), "--out", str(zout)])
    d4 = s["decision_rules"]["Q4"]
    prim = next(r for r in sens if r["threshold"] == q["primary"])
    rules = {"a_site_decrease_ge_0.50": prim["SITE_decrease"] >= d4["site_decrease_share_min"],
             "b_site_minus_ctrl_decrease_ge_0.30": prim["SITE_minus_CTRL_decrease"] >=
             d4["site_minus_ctrl_decrease_share_min"],
             "c_ctrl_abs_le_0.5_site_abs": prim["CTRL_absolute_change"] <= d4["ctrl_abs_change_max_ratio_to_site"] *
             prim["SITE_absolute_change"],
             "d_sensitivity_differences_ge_0.20": all(r["SITE_minus_CTRL_decrease"] >=
                                                      d4["sensitivity_site_minus_ctrl_decrease_share_min"]
                                                      for r in sens if r["threshold"] in d4["sensitivity_thresholds"])}
    n_thr = sum(1 for r in sens if r["SITE_decrease"] >= d4["site_decrease_share_min"] and
                r["SITE_minus_CTRL_decrease"] >= d4["site_minus_ctrl_decrease_share_min"] and
                r["CTRL_absolute_change"] <= d4["ctrl_abs_change_max_ratio_to_site"] * r["SITE_absolute_change"])
    q3 = stats["SITE"]["change_valid_share"] >= s["selection"]["final_valid_share"]["SITE_min"] and \
        stats["CTRL"]["change_valid_share"] >= s["selection"]["final_valid_share"]["CTRL_min"]
    rec.update(status="analysed", stats=stats, sensitivity=sens,
               Q3={"conditions_met": q3, "rule": s["decision_rules"]["Q3"]},
               Q4={"rules": rules, "distinguishable": all(rules) and q3,
                   "thresholds_meeting_primary_rules": n_thr},
               zonal={"exit": zcode, "path": str(zout)},
               areal_scale=areal_scale(z["aoi_bounds"]),
               area_note="projected planar areas of 10 m pixels (100 m2), not the demolition area; no adjusted area "
                         "(no probability sample)")
    with open(out_dir / f"threshold_sensitivity_{name}.csv", "w", newline="", encoding="utf-8") as f:
        keys = [k for k in sens[0] if k not in ("area_accounting_m2",)]
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(sens)
    c.write_json(out_dir / f"analysis_{name}.json", rec)
    print(json.dumps({k: rec[k] for k in ("status", "stats", "Q3", "Q4")}, indent=1, default=str))
    return rec


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("evaluate", "analyse"))
    ap.add_argument("name", choices=("M", "S-PB"))
    ap.add_argument("--work", default=None, help="another folder for the whole run (reproducibility check)")
    a = ap.parse_args()
    work = Path(a.work) if a.work else c.ART
    (evaluate if a.step == "evaluate" else analyse)(a.name, work)


if __name__ == "__main__":
    main()
