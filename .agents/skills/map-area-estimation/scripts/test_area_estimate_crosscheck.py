"""uvx --with numpy --with rasterio --with pyproj --with samplics --with pytest pytest -q -s test_area_estimate_crosscheck.py"""

# area_estimate.py against samplics (Taylor linearization for stratified designs with a finite population
# correction), and the empirical coverage of its normal intervals in repeated stratified SRSWOR samples of two
# simulated populations fixed before the run (seed, populations, sample sizes, trials). With GEOAI_REALDATA=1: ESA
# WorldCover 2021 (v200) over central Tokyo, where no probability sample of reference labels exists, so only the
# mapped area is reported (in degrees it is refused; projected to an equal-area CRS it is counted).

import json
import math
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import area_estimate as ae  # noqa: E402
from test_area_estimate import OLOF, by_class, run, write  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore::FutureWarning")      # samplics announces it is archived


def unit_rows(counts):
    st, ref = [], []
    for h, row in enumerate(counts):
        for j, c in enumerate(row):
            st += [h] * c
            ref += [j] * c
    return np.array(st), np.array(ref)


def samplics_check(counts, units, unit_area):
    """Area totals, overall, user's and producer's accuracy and their SEs from samplics, unit by unit."""
    from samplics.estimation import TaylorEstimator
    from samplics.utils.types import PopParam
    counts, units = np.asarray(counts), np.asarray(units, float)
    st, ref = unit_rows(counts)
    nh = counts.sum(1)
    w = (units / nh)[st] * unit_area
    fpc = {h: 1 - nh[h] / units[h] for h in range(len(units))}

    def est(param, y, x=None):
        e = TaylorEstimator(param)
        kw = {"x": x} if x is not None else {}
        e.estimate(y=y.astype(float), samp_weight=w, stratum=st, fpc=fpc, **kw)
        return float(e.point_est), float(e.stderror)
    q = len(units)
    out = {"area": [est(PopParam.total, ref == j) for j in range(q)],
           "overall": est(PopParam.mean, ref == st),
           "users": [est(PopParam.ratio, (ref == i) & (st == i), st == i) for i in range(q)],
           "producers": [est(PopParam.ratio, (ref == j) & (st == j), ref == j) for j in range(q)]}
    return out


CASES = {
    "two strata by hand": ([[9, 1], [2, 8]], [80, 20], 1.0),
    "Olofsson et al. 2014 Table 8": ([[66, 0, 5, 4], [0, 55, 8, 12], [1, 0, 153, 11], [2, 1, 9, 313]],
                                     [200000, 150000, 3200000, 6450000], 0.09),
    "large sampling fractions": ([[7, 2, 1], [1, 5, 2], [0, 3, 9]], [15, 12, 20], 2.5),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_against_samplics(tmp_path, case):
    counts, units, ua = CASES[case]
    code, rep = run(tmp_path, write(tmp_path, counts, units, unit_area=ua))
    assert code == 0
    s = samplics_check(counts, units, ua)
    for j, row in enumerate(rep["areas"]):
        assert row["error_adjusted_area_estimate"] == pytest.approx(s["area"][j][0], rel=1e-10)
        assert row["se"] == pytest.approx(s["area"][j][1], rel=1e-8)
    acc = rep["accuracy"]
    assert acc["overall"]["estimate"] == pytest.approx(s["overall"][0], rel=1e-10)
    assert acc["overall"]["se"] == pytest.approx(s["overall"][1], rel=1e-8)
    for j in range(len(units)):
        assert acc["users"][j]["estimate"] == pytest.approx(s["users"][j][0], rel=1e-10)
        assert acc["users"][j]["se"] == pytest.approx(s["users"][j][1], rel=1e-8)
        assert acc["producers"][j]["estimate"] == pytest.approx(s["producers"][j][0], rel=1e-10)
        assert acc["producers"][j]["se"] == pytest.approx(s["producers"][j][1], rel=1e-8)


def test_samplics_on_the_published_producers_accuracy():
    # Eq. (7) without the correction gives 0.2544 for forest gain (printed 0.23); samplics with a negligible
    # correction (f < 0.001) agrees with the recomputation, not with the print
    counts, units, ua = CASES["Olofsson et al. 2014 Table 8"]
    s = samplics_check(counts, units, ua)
    assert 1.96 * s["producers"][1][1] == pytest.approx(0.2544, abs=2e-4)
    assert 1.96 * s["producers"][3][1] == pytest.approx(0.0184, abs=2e-4)
    assert s["area"][0][1] / 0.09 == pytest.approx(34907, abs=2)          # printed 34,097


# Coverage of the normal intervals. Fixed before the first run (2026-12-04), not tuned afterwards.
SEED, TRIALS = 20261204, 2000
POPULATIONS = {
    # name: units per stratum (map classes no-change, change), units of reference class "change" in each stratum,
    # sample units per stratum. Unit area 1 ha.
    "enough sample": ([8000, 2000], [400, 1500], [100, 100]),
    "rare class": ([9900, 100], [20, 60], [50, 20]),
}


def coverage(name):
    units, change, n = POPULATIONS[name]
    rng = np.random.default_rng(SEED)
    truth = float(sum(change))
    z = 1.959963984540054
    hit = no_interval = 0
    for _ in range(TRIALS):
        k = [rng.hypergeometric(c, u - c, m) for u, c, m in zip(units, change, n)]
        r = ae.estimate(np.array([[m - kk, kk] for m, kk in zip(n, k)]), np.array(units), 1.0, z)
        est, var = r["A"] * r["p"][:, 1].sum(), r["var_p"][1]
        if r["zero"][1] == "no_variation_in_sample":
            no_interval += 1
            continue
        se = r["A"] * math.sqrt(var)
        hit += est - z * se <= truth <= est + z * se
    return {"population": name, "trials": TRIALS, "seed": SEED, "covered": hit / TRIALS,
            "covered_of_intervals": hit / (TRIALS - no_interval), "no_interval": no_interval}


def test_coverage_of_the_normal_interval():
    a, b = coverage("enough sample"), coverage("rare class")
    print(json.dumps([a, b], indent=1))
    assert 0.93 <= a["covered"] <= 0.97 and a["no_interval"] == 0      # about 4 binomial SE around 0.95
    assert b["covered"] < a["covered"]                                    # recorded; no nominal claim for it


REAL = os.environ.get("GEOAI_REALDATA") == "1"
WINDOW = (139.70, 35.62, 139.80, 35.70)          # central Tokyo
CODES = ["10", "20", "30", "40", "50", "60", "70", "80", "90", "95", "100"]


def worldcover(path):
    import rasterio
    from rasterio.windows import from_bounds
    url = ("https://ai4edataeuwest.blob.core.windows.net/esa-worldcover/v200/2021/map/"
           "ESA_WorldCover_10m_2021_v200_N33E138_Map.tif")
    with urllib.request.urlopen("https://planetarycomputer.microsoft.com/api/sas/v1/token/esa-worldcover",
                                timeout=60) as r:
        token = json.load(r)["token"]
    with rasterio.open(f"{url}?{token}") as src:
        w = from_bounds(*WINDOW, transform=src.transform).round_offsets().round_lengths()
        a = src.read(1, window=w)
        prof = {"driver": "GTiff", "width": a.shape[1], "height": a.shape[0], "count": 1, "dtype": a.dtype,
                "crs": src.crs, "transform": src.window_transform(w), "nodata": src.nodata}
    with rasterio.open(path, "w", **prof) as d:
        d.write(a, 1)
    return path


def spec_for(tmp, raster, crs, cell, excluded):
    s = json.loads((Path(__file__).parent.parent / "assets" / "area-estimate-spec-example.json").read_text(
        encoding="utf-8"))
    s["target"] = {"quantity": "area of each WorldCover class", "purpose": "real data check of the mapped area"}
    s["region"] = {"name": "central Tokyo window", "description": f"lon/lat {WINDOW}"}
    s["period"] = "2021"
    s["population"] = {"definition": "every pixel of the projected window", "excluded": [
        {"what": "NoData (0) and cells outside the source window after projection", "units": excluded,
         "rationale": "not mapped"}]}
    s["assessment_unit"] = {"type": "pixel", "area": cell, "area_unit": "m2", "area_method": "equal_area_projection",
                            "crs": crs, "rationale": "projected with nearest neighbour to a Lambert azimuthal "
                            "equal-area grid centred on the window"}
    s["classes"] = [{"code": c, "name": c, "definition": "ESA WorldCover v200 legend"} for c in CODES]
    s["strata"] = [{"code": c} for c in CODES]
    s["map"] = {"raster": str(raster), "nodata": "0", "provenance": "ESA WorldCover 2021 v200 tile N33E138"}
    for k in ("samples", "sampling_design", "response_design"):
        s.pop(k)
    return s


@pytest.mark.skipif(not REAL, reason="reads ESA WorldCover from Planetary Computer; set GEOAI_REALDATA=1")
def test_real_worldcover_mapped_area_only(tmp_path):
    import rasterio
    from pyproj import Geod
    from rasterio.warp import Resampling, calculate_default_transform, reproject
    src = worldcover(tmp_path / "wc2021.tif")
    with rasterio.open(src) as d:
        v, tr, crs = d.read(1), d.transform, d.crs
    # in degrees: refused
    s = spec_for(tmp_path, src, "EPSG:4326", 100, int((v == 0).sum()))
    s["assessment_unit"]["crs"] = None
    s["assessment_unit"]["area_method"] = "stated_by_source"
    (tmp_path / "deg.json").write_text(json.dumps(s), encoding="utf-8")
    code, rep = run(tmp_path, tmp_path / "deg.json", out="deg")
    assert code == 1 and "geographic" in " ".join(rep["errors"])
    # ellipsoidal area of each class on the degree grid (an independent count: area of every row of cells)
    geod = Geod(ellps="WGS84")
    ell = {}
    for r in range(v.shape[0]):
        lat0, lat1 = tr.f + r * tr.e, tr.f + (r + 1) * tr.e
        cell = abs(geod.polygon_area_perimeter([tr.c, tr.c + tr.a, tr.c + tr.a, tr.c], [lat0, lat0, lat1, lat1])[0])
        for c, k in zip(*np.unique(v[r], return_counts=True)):
            ell[str(c)] = ell.get(str(c), 0.0) + k * cell
    laea = "+proj=laea +lat_0=35.66 +lon_0=139.75 +datum=WGS84 +units=m +no_defs"
    t2, w2, h2 = calculate_default_transform(crs, laea, v.shape[1], v.shape[0], *rasterio.transform.array_bounds(
        v.shape[0], v.shape[1], tr), resolution=10)
    dst = np.zeros((h2, w2), np.uint8)
    reproject(v, dst, src_transform=tr, src_crs=crs, dst_transform=t2, dst_crs=laea, resampling=Resampling.nearest,
              src_nodata=0, dst_nodata=0)
    with rasterio.open(tmp_path / "laea.tif", "w", driver="GTiff", width=w2, height=h2, count=1, dtype="uint8",
                       crs=laea, transform=t2, nodata=0) as d:
        d.write(dst, 1)
    s = spec_for(tmp_path, tmp_path / "laea.tif", laea, 100, int((dst == 0).sum()))
    (tmp_path / "laea.json").write_text(json.dumps(s), encoding="utf-8")
    code, rep = run(tmp_path, tmp_path / "laea.json", out="laea")
    assert code == 4 and rep["status"] == "mapped_area_only", rep.get("errors")
    a = by_class(rep)
    summary = {"pixels_degree_grid": int(v.size), "nodata_degree_grid": int((v == 0).sum()),
               "projected": {"shape": [h2, w2], "excluded_units": rep["population"]["excluded_units"],
                             "areal_scale_max_deviation": rep["assessment_unit"]["areal_scale_max_deviation"]},
               "class_km2": {c: {"mapped_laea": round(a[c]["mapped_area"] / 1e6, 4),
                                 "ellipsoidal_degree_grid": round(ell.get(c, 0) / 1e6, 4)}
                             for c in CODES if a[c]["mapped_area"] or ell.get(c)},
               "not_estimable": rep["not_estimable"]}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    tot_l = sum(r["mapped_area"] for r in rep["areas"])
    tot_e = sum(x for c, x in ell.items() if c != "0")
    assert abs(tot_l / tot_e - 1) < 0.01
    assert all("error_adjusted_area_estimate" not in r for r in rep["areas"])
