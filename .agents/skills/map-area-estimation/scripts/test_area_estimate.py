"""uvx --with numpy --with rasterio --with pyproj --with pytest pytest -q test_area_estimate.py"""

# Known answers for area_estimate.py: a two-stratum population worked by hand, the forest change example of
# Olofsson et al. (2014) recomputed from its Table 8 and equations, the special cases of the stratified SRSWOR
# variance, refusals of inputs the estimator does not support, and an exhaustive enumeration of every sample of a
# small finite population (the design-based mean of the estimators and of the variance estimators).

import csv
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import area_estimate as ae  # noqa: E402

ASSETS = Path(__file__).parent.parent / "assets"
EXAMPLE = ASSETS / "area-estimate-spec-example.json"
OLOF = ASSETS / "olofsson-2014-example.json"
DELETE = object()


def edit(d, dotted, value):
    keys = dotted.split(".")
    for k in keys[:-1]:
        d = d[int(k)] if isinstance(d, list) else d[k]
    if value is DELETE:
        del d[keys[-1]]
    else:
        d[keys[-1]] = value


def write(tmp, counts, units, unit_area=1.0, unit="ha", codes=None, rows=None, edits=(), name="spec.json"):
    """A spec from the example asset, with strata = map classes and one sample row per unit."""
    s = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    codes = codes or [str(i) for i in range(len(units))]
    s["classes"] = [{"code": c, "name": f"class {c}", "definition": "test"} for c in codes]
    s["strata"] = [{"code": c, "units": u, "area": u * unit_area} for c, u in zip(codes, units)]
    s["assessment_unit"].update(area=unit_area, area_unit=unit)
    if rows is None:
        rows, k = [], 0
        for h, row in enumerate(counts):
            for j, c in enumerate(row):
                for _ in range(c):
                    rows.append({"unit_id": f"u{k}", "stratum": codes[h], "reference": codes[j]})
                    k += 1
    if rows:
        with open(tmp / "samples.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for dotted, value in edits:
        edit(s, dotted, value)
    (tmp / name).write_text(json.dumps(s), encoding="utf-8")
    return tmp / name


def run(tmp, spec, out="out"):
    code = ae.main([str(spec), "--out-dir", str(tmp / out)])
    return code, json.loads((tmp / out / "report.json").read_text(encoding="utf-8"), parse_constant=no_constant)


def no_constant(name):
    raise AssertionError(f"{name} in report.json: not standard JSON")


def by_class(rep, key="areas"):
    return {r["class"]: r for r in rep[key]}


def test_two_strata_by_hand(tmp_path):
    # 80 ha mapped no change, 20 ha mapped change; 10 sample units each. Reference: 1 of 10 no-change units is
    # change, 8 of 10 change units are change.
    code, rep = run(tmp_path, write(tmp_path, [[9, 1], [2, 8]], [80, 20]))
    assert code == 0 and rep["status"] == "estimated"
    a = by_class(rep)
    assert a["1"]["mapped_area"] == 20 and a["0"]["mapped_area"] == 80
    assert a["1"]["error_adjusted_area_estimate"] == pytest.approx(24)      # 100 (0.8 x 0.1 + 0.2 x 0.8)
    assert a["0"]["error_adjusted_area_estimate"] == pytest.approx(76)
    # with the finite population correction: 100^2 (0.64 x 0.875 x 0.1 / 10 + 0.04 x 0.5 x (10/9 x 0.16) / 10)
    assert a["1"]["se"] ** 2 == pytest.approx(59.5555556, rel=1e-8)
    # Olofsson et al. (2014) Eq. (10), no correction: 100^2 (0.64 x 0.09 / 9 + 0.04 x 0.16 / 9)
    assert a["1"]["se_without_fpc"] ** 2 == pytest.approx(71.1111111, rel=1e-8)
    z = 1.959963984540054
    assert a["1"]["ci_lower"] == pytest.approx(24 - z * math.sqrt(59.5555556), rel=1e-8)
    acc = rep["accuracy"]
    assert acc["overall"]["estimate"] == pytest.approx(0.88)
    ua, pa = by_class(rep["accuracy"], "users"), by_class(rep["accuracy"], "producers")
    assert ua["1"]["estimate"] == pytest.approx(0.8) and ua["1"]["commission_error"] == pytest.approx(0.2)
    assert pa["1"]["estimate"] == pytest.approx(2 / 3) and pa["1"]["omission_error"] == pytest.approx(1 / 3)
    # the plain share of the sample is 9 / 20 = 45 % change, not the 24 % of the population
    assert rep["error_matrix_counts"]["sample_reference_share"]["1"] == pytest.approx(0.45)
    p = np.array(rep["error_matrix_area_proportions"]["matrix"])
    assert p.sum() == pytest.approx(1) and np.allclose(p.sum(1), [0.8, 0.2])
    assert p[0, 1] == pytest.approx(0.08) and p[1, 0] == pytest.approx(0.04)   # rows map, columns reference
    assert sum(r["error_adjusted_area_estimate"] for r in rep["areas"]) == pytest.approx(100)
    for f in ("areas.csv", "matrix_counts.csv", "matrix_proportions.csv", "accuracy.csv"):
        assert (tmp_path / "out" / f).exists()
    assert len(rep["inputs"]["sha256"]) == 2 and rep["formula_version"].startswith("map-area-estimation")


def test_olofsson_2014_table_9_and_section_5(tmp_path):
    code, rep = run(tmp_path, OLOF)
    assert code == 0
    p = np.round(np.array(rep["error_matrix_area_proportions"]["matrix"]), 4)
    table9 = [[0.0176, 0, 0.0013, 0.0011], [0, 0.0110, 0.0016, 0.0024], [0.0019, 0, 0.2967, 0.0213],
              [0.0040, 0.0020, 0.0179, 0.6212]]
    assert np.array_equal(p, np.array(table9))
    assert np.array_equal(np.round(p.sum(0), 4), [0.0235, 0.0130, 0.3175, 0.6460])
    a = by_class(rep)
    # recomputed from Table 8 and Eqs. (9)-(11) (no finite population correction), z = 1.96 as in Section 4.4
    want = {"1": (21157.7622, 6157.6344), "2": (11686.1538, 3755.8260), "3": (285769.9301, 15509.8363),
            "4": (581386.1538, 16281.6564)}
    for k, (est, half) in want.items():
        assert a[k]["error_adjusted_area_estimate"] == pytest.approx(est, abs=1e-4)
        assert 1.96 * a[k]["se_without_fpc"] == pytest.approx(half, abs=1e-4)
        assert a[k]["se"] < a[k]["se_without_fpc"]                          # the correction only shrinks it
    # text of Section 5.2.2: S(A1) = 34,907 pixels (printed 34,097; the printed margin 68,418 needs 34,907)
    assert a["1"]["se_without_fpc"] / 0.09 == pytest.approx(34907.2244, abs=1e-3)
    assert a["1"]["mapped_area"] == 18000
    ua, pa = by_class(rep["accuracy"], "users"), by_class(rep["accuracy"], "producers")
    for k, (u, uh) in {"1": (0.88, 0.07), "2": (0.73, 0.10), "3": (0.93, 0.04), "4": (0.96, 0.02)}.items():
        assert round(ua[k]["estimate"], 2) == u and round(1.96 * ua[k]["se_without_fpc"], 2) == uh
    for k, (v, h) in {"1": (0.75, 0.21), "3": (0.93, 0.03)}.items():
        assert round(pa[k]["estimate"], 2) == v and round(1.96 * pa[k]["se_without_fpc"], 2) == h
    # printed 0.85 +- 0.23 and 0.96 +- 0.01; Eq. (7) gives 0.2544 and 0.0184 (samplics agrees, crosscheck test)
    assert round(pa["2"]["estimate"], 2) == 0.85 and 1.96 * pa["2"]["se_without_fpc"] == pytest.approx(0.2544, abs=1e-4)
    assert round(pa["4"]["estimate"], 2) == 0.96 and 1.96 * pa["4"]["se_without_fpc"] == pytest.approx(0.0184, abs=1e-4)
    o = rep["accuracy"]["overall"]
    assert round(o["estimate"], 2) == 0.95 and round(1.96 * o["se_without_fpc"], 2) == 0.02
    assert "duplicate units cannot be checked" in " ".join(rep["unverified"])


def test_a_census_stratum_adds_no_sampling_variance(tmp_path):
    # stratum 1 is fully observed (n = N = 5)
    code, rep = run(tmp_path, write(tmp_path, [[3, 1], [1, 4]], [10, 5]))
    assert code == 0
    W0 = 10 / 15
    s2 = 4 / 3 * 0.75 * 0.25
    want = 15 ** 2 * W0 ** 2 * (1 - 4 / 10) * s2 / 4
    assert by_class(rep)["1"]["se"] ** 2 == pytest.approx(want, rel=1e-10)
    assert rep["strata"][1]["census"] is True
    # every stratum a census: the estimates are the population values, with no sampling variance
    code, rep = run(tmp_path, write(tmp_path, [[3, 1], [1, 4]], [4, 5]), out="all")
    a = by_class(rep)["1"]
    assert code == 0 and a["se"] == 0 and a["zero_variance_reason"] == "census"
    assert a["ci_lower"] == a["ci_upper"] == pytest.approx(a["error_adjusted_area_estimate"])


def test_one_unit_in_a_stratum_leaves_the_variance_unestimated(tmp_path):
    code, rep = run(tmp_path, write(tmp_path, [[5, 1], [0, 1]], [10, 5]))
    a = by_class(rep)["1"]
    assert code == 3 and rep["status"] == "estimated_with_gaps"
    assert a["error_adjusted_area_estimate"] == pytest.approx(15 * (10 / 15 * 1 / 6 + 5 / 15))
    assert a["se"] is None and a["ci_lower"] is None and "stratum 1" in a["not_estimable"]
    # one unit in a stratum of one unit is a census, not a gap: every area has its SE and interval. (Producer's
    # accuracy of class 0 is 1, so its linearized variance is 0 without being certain: no interval, exit 3.)
    code, rep = run(tmp_path, write(tmp_path, [[5, 1], [0, 1]], [10, 1]), out="census1")
    assert code == 3 and rep["not_estimable"] == []
    assert all(r["se"] is not None and r["ci_lower"] is not None for r in rep["areas"])
    assert by_class(rep["accuracy"], "producers")["0"]["zero_variance_reason"] == "ratio_linearization_degenerate"


def test_an_unsampled_stratum_is_not_area_zero(tmp_path):
    code, rep = run(tmp_path, write(tmp_path, [[5, 1, 0], [1, 5, 0], [0, 0, 0]], [50, 40, 10]))
    assert code == 4 and rep["status"] == "not_estimable"
    assert all(r["error_adjusted_area_estimate"] is None for r in rep["areas"])
    assert by_class(rep)["2"]["mapped_area"] == 10
    assert "stratum 2" in " ".join(rep["not_estimable"]) and not (tmp_path / "out" / "accuracy.csv").exists()


def test_a_class_absent_from_the_sample_is_not_a_certain_zero(tmp_path):
    # class 2 is mapped (5 units) but no sample unit has reference 2 ... and the stratum of class 2 holds none
    code, rep = run(tmp_path, write(tmp_path, [[6, 0, 0], [1, 5, 0], [2, 1, 0]], [60, 35, 5]))
    a = by_class(rep)["2"]
    assert code == 3 and a["error_adjusted_area_estimate"] == 0 and a["se"] == 0
    assert a["zero_variance_reason"] == "no_variation_in_sample" and a["ci_lower"] is None
    assert by_class(rep["accuracy"], "producers")["2"]["estimate"] is None
    assert "not observed" in by_class(rep["accuracy"], "producers")["2"]["reason"]
    # a class seen in every unit of each non-census stratum (q 0 or 1) also gives a variance of 0 that is not exact
    assert by_class(rep)["0"]["zero_variance_reason"] is None


def test_an_interval_beyond_the_possible_area_is_flagged_not_clipped(tmp_path):
    code, rep = run(tmp_path, write(tmp_path, [[29, 1], [3, 2]], [990, 10]))
    a = by_class(rep)["1"]
    assert a["ci_lower"] < 0 and a["interval_outside_possible_area"] is True
    assert a["ci_lower"] == pytest.approx(a["error_adjusted_area_estimate"] - rep["z"] * a["se"])


def test_without_a_sample_only_the_mapped_area(tmp_path):
    spec = write(tmp_path, [], [80, 20], rows=[], edits=[("samples", DELETE), ("sampling_design", DELETE),
                                                         ("response_design", DELETE)])
    code, rep = run(tmp_path, spec)
    assert code == 4 and rep["status"] == "mapped_area_only"
    assert [r["mapped_area"] for r in rep["areas"]] == [80, 20]
    assert all("error_adjusted_area_estimate" not in r and "ci_lower" not in r for r in rep["areas"])
    assert "accuracy" not in rep


def test_inclusion_probabilities_of_the_sampler_are_checked(tmp_path):
    rows = [{"unit_id": f"a{i}", "stratum": "0", "reference": str(int(i == 0)), "inclusion": 4 / 80}
            for i in range(4)] + \
           [{"unit_id": f"b{i}", "stratum": "1", "reference": str(int(i != 0)), "inclusion": 4 / 20}
            for i in range(4)]
    code, _ = run(tmp_path, write(tmp_path, None, [80, 20], rows=rows))
    assert code == 0
    rows[0]["inclusion"] = 0.2
    code, rep = run(tmp_path, write(tmp_path, None, [80, 20], rows=rows), out="bad")
    assert code == 1 and "inclusion" in " ".join(rep["errors"])


def dup(rows):
    rows[1]["unit_id"] = rows[0]["unit_id"]
    return rows


def base_rows():
    # 4 units per stratum, one of them with the other reference class
    return [{"unit_id": f"u{i}", "stratum": str(i % 2), "reference": str((i + (i in (2, 5))) % 2)} for i in range(8)]


REFUSALS = {
    "duplicate units": dict(rows=dup(base_rows()), why="duplicate"),
    "more sample units than units": dict(units=[80, 3], why="more sample units"),
    "missing reference label": dict(rows=[{**r, "reference": "" if i == 3 else r["reference"]}
                                          for i, r in enumerate(base_rows())], why="reference label missing"),
    "undefined reference class": dict(rows=[{**r, "reference": "9" if i == 2 else r["reference"]}
                                            for i, r in enumerate(base_rows())], why="not a defined class"),
    "undefined stratum": dict(rows=[{**r, "stratum": "7" if i == 2 else r["stratum"]}
                                    for i, r in enumerate(base_rows())], why="not a stratum"),
    "map class differs from the stratum": dict(rows=[{**r, "map_class": "1" if i == 0 else r["stratum"]}
                                                     for i, r in enumerate(base_rows())], why="map class"),
    "stratum area against units": dict(edits=[("strata.0.area", 81)], why="does not equal"),
    "convenience sample": dict(edits=[("sampling_design.type", "convenience")], why="probability"),
    "probability not declared": dict(edits=[("sampling_design.probability_sample", False)], why="probability"),
    "cluster design": dict(edits=[("sampling_design.type", "stratified_cluster")], why="not supported"),
    "strata other than the map classes": dict(edits=[("sampling_design.strata_are_map_classes", False)],
                                              why="map classes"),
    "no selection record": dict(edits=[("sampling_design.selection_record", "")], why="selection_record"),
    "reference used in training": dict(edits=[("response_design.independent_of_training", False)],
                                       why="independent"),
    "reference is another map product": dict(edits=[("response_design.is_another_map_product", True)],
                                             why="another map product"),
    "no reason the reference is better": dict(edits=[("response_design.why_more_accurate", "")],
                                              why="why_more_accurate"),
    "NoData as a class": dict(edits=[("map.nodata", "1")], why="NoData"),
    "geographic CRS": dict(edits=[("assessment_unit.crs", "EPSG:4326")], why="geographic"),
    "metres but not equal area": dict(edits=[("assessment_unit.crs", "EPSG:32654")], why="not an equal-area"),
    "bounded error without a bound": dict(edits=[("assessment_unit.area_method", "bounded_scale_error"),
                                                 ("assessment_unit.crs", "EPSG:32654")],
                                          why="max_relative_area_error"),
    "no area method": dict(edits=[("assessment_unit.area_method", "pixel_count")], why="area_method"),
    "no confidence level": dict(edits=[("confidence_level", DELETE)], why="confidence_level"),
    "no purpose": dict(edits=[("target.purpose", "")], why="target.purpose"),
}


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_refusals(tmp_path, case):
    c = REFUSALS[case]
    spec = write(tmp_path, None, c.get("units", [80, 20]), rows=c.get("rows", base_rows()), edits=c.get("edits", ()))
    code, rep = run(tmp_path, spec)
    assert code == 1 and rep["status"] == "refused", rep.get("status")
    assert c["why"] in " ".join(rep["errors"]), rep["errors"]
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["report.json"]


def test_an_existing_output_is_not_overwritten(tmp_path):
    spec = write(tmp_path, [[9, 1], [2, 8]], [80, 20])
    assert run(tmp_path, spec)[0] == 0
    assert ae.main([str(spec), "--out-dir", str(tmp_path / "out")]) == 1


# Exhaustive enumeration: every stratified SRSWOR sample of a small population (2 strata, 3 reference classes).
POP = {0: [0, 0, 0, 1, 0, 2, 1], 1: [1, 1, 0, 2, 1]}       # reference class of every unit, by map stratum
N_SAMPLE = {0: 3, 1: 3}


def enumerate_samples():
    per = {h: list(itertools.combinations(POP[h], N_SAMPLE[h])) for h in POP}
    for s0, s1 in itertools.product(per[0], per[1]):
        counts = [[s.count(j) for j in range(3)] for s in (s0, s1)]
        yield ae.estimate(np.array(counts + [[0, 0, 0]]), np.array([7, 5, 0]), 1.0, 1.96)


def test_every_sample_of_a_small_population():
    ests = list(enumerate_samples())
    assert len(ests) == math.comb(7, 3) * math.comb(5, 3)
    truth = np.array([sum(v.count(j) for v in POP.values()) for j in range(3)]) / 12
    area = np.array([e["p"].sum(0) for e in ests])
    # unbiased: the mean over all samples equals the population proportion of each reference class
    assert np.allclose(area.mean(0), truth, atol=1e-12)
    true_var = area.var(0)
    vhat = np.array([e["var_p"] for e in ests])
    assert np.allclose(vhat.mean(0), true_var, rtol=1e-10)                 # the corrected estimator is unbiased
    vnofpc = np.array([e["var_p_nofpc"] for e in ests])
    assert (vnofpc.mean(0) > true_var * 1.5).all()                         # without it, too large here (f = 3/7, 3/5)
    oa = np.array([e["oa"] for e in ests])
    true_oa = (POP[0].count(0) + POP[1].count(1)) / 12
    assert oa.mean() == pytest.approx(true_oa, abs=1e-12)
    assert np.mean([e["var_oa"] for e in ests]) == pytest.approx(oa.var(), rel=1e-10)
    ua = np.array([e["ua"][1] for e in ests])
    assert ua.mean() == pytest.approx(POP[1].count(1) / 5, abs=1e-12)
    assert np.mean([e["var_ua"][1] for e in ests]) == pytest.approx(ua.var(), rel=1e-10)


# A map raster: the units of each stratum are counted from it, NoData is accounted for, and the cell area must be
# an area (equal-area projection, or a stated bound on the scale error that is checked over the raster).
def raster(tmp, crs, origin, size=30.0, name="map.tif"):
    import rasterio
    from rasterio.transform import from_origin
    v = np.zeros((6, 8), np.uint8)
    v[:2, :5] = 1                                   # 10 pixels mapped 1
    v[5, :] = 255                                   # 8 pixels NoData
    with rasterio.open(tmp / name, "w", driver="GTiff", width=8, height=6, count=1, dtype="uint8", crs=crs,
                       transform=from_origin(*origin, size, size), nodata=255) as d:
        d.write(v, 1)
    return str(tmp / name)


EASE = ("EPSG:6933", (13400000.0, 4200000.0))          # Lambert cylindrical equal area, near Tokyo
UTM54 = ("EPSG:32654", (390000.0, 3940000.0))


def raster_spec(tmp, crs, origin, size=30.0, method="equal_area_projection", bound=None, excluded=8, rows=None):
    path = raster(tmp, crs, origin, size)
    au = {"type": "pixel", "area": 900, "area_unit": "m2", "area_method": method, "crs": crs, "rationale": "test"}
    if bound is not None:
        au["max_relative_area_error"] = bound
    rows = rows if rows is not None else base_rows()
    return write(tmp, None, [30, 10], unit_area=900, unit="m2", rows=rows, edits=[
        ("map.raster", path), ("map.nodata", "255"), ("assessment_unit", au),
        ("population.excluded", [{"what": "NoData", "units": excluded, "rationale": "test"}])])


def test_units_counted_from_an_equal_area_raster(tmp_path):
    code, rep = run(tmp_path, raster_spec(tmp_path, *EASE))
    assert code == 0, rep.get("errors")
    assert [s["units"] for s in rep["strata"]] == [30, 10]
    assert by_class(rep)["1"]["mapped_area"] == 9000 and rep["population"]["excluded_units"] == 8
    assert rep["assessment_unit"]["areal_scale_diagnostic"]["observed_max_abs_deviation"] < 1e-9


def test_raster_refusals(tmp_path):
    cases = {
        "geographic": (dict(crs="EPSG:4326", origin=(139.7, 35.7), size=0.0001), "geographic"),
        "utm as equal area": (dict(crs=UTM54[0], origin=UTM54[1]), "not an equal-area"),
        "utm beyond its bound": (dict(crs=UTM54[0], origin=UTM54[1], method="bounded_scale_error", bound=1e-5),
                                 "areal scale"),
        "cell size": (dict(crs=EASE[0], origin=EASE[1], size=20.0), "cell area"),
        "NoData not accounted": (dict(crs=EASE[0], origin=EASE[1], excluded=0), "NoData"),
        "strata units differ": (dict(crs=EASE[0], origin=EASE[1]), "units"),
    }
    for i, (name, (kw, why)) in enumerate(cases.items()):
        d = tmp_path / str(i)
        d.mkdir()
        spec = raster_spec(d, **kw)
        if name == "strata units differ":
            s = json.loads(spec.read_text(encoding="utf-8"))
            s["strata"][0].update(units=31, area=31 * 900)
            spec.write_text(json.dumps(s), encoding="utf-8")
        code, rep = run(d, spec)
        assert code == 1 and why in " ".join(rep["errors"]), (name, rep["errors"])


def test_a_conformal_projection_with_a_checked_bound(tmp_path):
    code, rep = run(tmp_path, raster_spec(tmp_path, *UTM54, method="bounded_scale_error", bound=0.002))
    assert code == 0, rep.get("errors")
    diag = rep["assessment_unit"]["areal_scale_diagnostic"]
    dev = diag["observed_max_abs_deviation"]
    assert 4e-4 < dev < 1e-3                         # UTM 54N, 110 km west of the central meridian: k^2 - 1
    assert diag["points"] == 25 and diag["whole_extent_bound_proven"] is False and diag["allowed_deviation"] == 0.002


def test_a_code_of_the_raster_outside_the_classes(tmp_path):
    import rasterio
    spec = raster_spec(tmp_path, *EASE)
    with rasterio.open(tmp_path / "map.tif", "r+") as d:
        v = d.read(1)
        v[3, 3] = 7
        d.write(v, 1)
    code, rep = run(tmp_path, spec)
    assert code == 1 and "not a defined class" in " ".join(rep["errors"])


def test_producers_accuracy_is_only_approximate_in_small_samples():
    # recorded, not a property to rely on: over the same 350 samples, producer's accuracy of class 1 (true 3/5) has
    # mean 0.652, and the mean of its linearized variance is about half the actual variance
    ests = list(enumerate_samples())
    pa = np.array([e["pa"][1] for e in ests])
    v = np.array([e["var_pa"][1] for e in ests])
    assert pa.mean() == pytest.approx(0.6522, abs=1e-4) and v.mean() / pa.var() == pytest.approx(0.4754, abs=1e-3)
    assert int(np.isnan([e["pa"][0] for e in ests]).sum()) == 4      # no reference unit of class 0 in 4 samples


# ---- RS-09-fix: undefined results, input checks, raster NoData and masks, output safety ----

def test_an_unsampled_stratum_has_null_proportions_not_zeros(tmp_path):
    # stratum 2 has 10 units and no sample unit; stratum 3 has no units at all (a class the map does not hold)
    code, rep = run(tmp_path, write(tmp_path, [[5, 1, 0, 0], [1, 5, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]],
                                    [50, 40, 10, 0]))
    m = rep["error_matrix_area_proportions"]
    assert code == 4 and m["estimable"] is False
    assert m["matrix"][2] == [None] * 4 and m["matrix"][3] == [0, 0, 0, 0]
    assert m["row_status"] == ["estimated", "estimated", "unsampled", "no_units"]
    assert not (tmp_path / "out" / "matrix_proportions.csv").exists() and "accuracy" not in rep


def acc(rep, measure, cls=None):
    if measure == "overall":
        return rep["accuracy"]["overall"]
    return by_class(rep["accuracy"], measure)[cls]


def test_zero_variance_of_accuracy_has_a_reason_and_no_point_interval(tmp_path):
    # class 0: every reference-0 unit is in stratum 0, so P_0 = 1 and the linearized variance drops the stratum 0
    # term (weight (1 - P)^2 = 0) although user's accuracy there is 0.8: a degenerate linearization, not certainty
    code, rep = run(tmp_path, write(tmp_path, [[8, 2], [0, 10]], [100, 50]))
    pa0 = acc(rep, "producers", "0")
    assert code == 3 and pa0["estimate"] == 1 and pa0["se"] == 0
    assert pa0["zero_variance_reason"] == "ratio_linearization_degenerate" and pa0["ci_lower"] is None
    ua1 = acc(rep, "users", "1")                       # 10 of 10 correct in a stratum of 50: no variation seen
    assert ua1["se"] == 0 and ua1["zero_variance_reason"] == "no_variation_in_sample" and ua1["ci_upper"] is None
    assert acc(rep, "users", "0")["zero_variance_reason"] is None and acc(rep, "users", "0")["ci_lower"] is not None
    # overall accuracy with every sample unit correct
    code, rep = run(tmp_path, write(tmp_path, [[5, 0], [0, 5]], [20, 20]), out="diag")
    o = acc(rep, "overall")
    assert code == 3 and o["se"] == 0 and o["zero_variance_reason"] == "no_variation_in_sample"
    assert o["ci_lower"] is None and o["reason"]
    # every stratum a census: a point interval is the population value
    code, rep = run(tmp_path, write(tmp_path, [[3, 1], [1, 4]], [4, 5]), out="census")
    assert code == 0
    for item in [acc(rep, "overall"), acc(rep, "users", "1"), acc(rep, "producers", "1")]:
        assert item["zero_variance_reason"] == "census" and item["ci_lower"] == item["ci_upper"] == item["estimate"]


def test_the_scale_diagnostic_is_not_a_proof(tmp_path):
    code, rep = run(tmp_path, raster_spec(tmp_path, *UTM54, method="bounded_scale_error", bound=0.002))
    d = rep["assessment_unit"]["areal_scale_diagnostic"]
    assert code == 0 and d["layout"].startswith("5 x 5") and d["whole_extent_bound_proven"] is False
    chk = [c for c in rep["assumption_checks"] if c["assumption"] == "equal-area units"][0]
    assert chk["result"] == "passed_at_diagnostic_points"
    assert any("not in the sampling variance" in n for n in rep["unverified"])
    # without a raster, a stated bound is recorded and not verified
    (tmp_path / "nr").mkdir()
    spec = write(tmp_path / "nr", [[9, 1], [2, 8]], [80, 20], edits=[
        ("assessment_unit.area_method", "bounded_scale_error"), ("assessment_unit.crs", "EPSG:32654"),
        ("assessment_unit.max_relative_area_error", 0.001)])
    code, rep = run(tmp_path / "nr", spec)
    chk = [c for c in rep["assumption_checks"] if c["assumption"] == "equal-area units"][0]
    assert code == 0 and chk["result"] == "not_verified" and "areal_scale_diagnostic" not in rep["assessment_unit"]


def make_raster(tmp, values, nodata=255, mask=None, bands=1, dtype="uint8", crs=EASE[0], origin=EASE[1]):
    import rasterio
    from rasterio.transform import from_origin
    v = np.asarray(values)
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
        with rasterio.open(tmp / "map.tif", "w", driver="GTiff", width=v.shape[1], height=v.shape[0], count=bands,
                           dtype=dtype, crs=crs, transform=from_origin(*origin, 30, 30), nodata=nodata) as d:
            for b in range(1, bands + 1):
                d.write(v.astype(dtype), b)
            if mask is not None:
                d.write_mask(np.where(mask, 0, 255).astype("uint8"))
    return str(tmp / "map.tif")


def base_grid():
    v = np.zeros((6, 8))
    v[:2, :5] = 1
    v[5, :] = 255
    return v


def raster_run(tmp, path, excluded, spec_nodata="255", rows=None):
    au = {"type": "pixel", "area": 900, "area_unit": "m2", "area_method": "equal_area_projection", "crs": EASE[0],
          "rationale": "test"}
    spec = write(tmp, None, [30, 10], unit_area=900, unit="m2", rows=rows or base_rows(), edits=[
        ("map.raster", path), ("map.nodata", spec_nodata), ("assessment_unit", au),
        ("population.excluded", [{"what": "NoData and masked", "units": excluded, "rationale": "test"}])])
    s = json.loads(spec.read_text(encoding="utf-8"))
    for st in s["strata"]:
        st.pop("units", None)
        st.pop("area", None)
    spec.write_text(json.dumps(s), encoding="utf-8")
    return run(tmp, spec)


def test_an_internal_mask_and_nodata_are_counted_once(tmp_path):
    mask = np.zeros((6, 8), bool)
    mask[5, :4] = True                                  # 4 NoData pixels also masked
    mask[4, :3] = True                                  # 3 class-0 pixels masked
    path = make_raster(tmp_path, base_grid(), mask=mask)
    code, rep = raster_run(tmp_path, path, excluded=11)
    assert code == 0, rep.get("errors")
    px = rep["population"]["raster_pixels"]
    assert px == {"total": 48, "population_units": 37, "excluded_units": 11, "nodata_value": 8, "masked": 7,
                  "nodata_value_and_masked": 4}
    assert [s["units"] for s in rep["strata"]] == [27, 10]
    d2 = tmp_path / "twice"
    d2.mkdir()
    code, rep = raster_run(d2, make_raster(d2, base_grid(), mask=mask), excluded=15)    # 8 + 7, counted twice
    assert code == 1 and "excluded" in " ".join(rep["errors"])


def test_raster_nodata_and_values_that_are_not_codes(tmp_path):
    cases = {
        "spec NoData, raster none": (dict(nodata=None), "255", "differs from the raster's NoData"),
        "raster NoData, spec none": (dict(), None, "declares NoData"),
        "different NoData": (dict(nodata=254), "255", "differs from the raster's NoData"),
        "two bands": (dict(bands=2), "255", "band"),
        "non-finite": (dict(dtype="float32", nodata=255, values="nan"), "255", "non-finite"),
        "fraction": (dict(dtype="float32", nodata=255, values="half"), "255", "integer"),
    }
    for i, (name, (kw, spec_nd, why)) in enumerate(cases.items()):
        d = tmp_path / str(i)
        d.mkdir()
        v = base_grid()
        if kw.pop("values", None) == "nan":
            v[3, 3] = np.nan
        elif name == "fraction":
            v[3, 3] = 0.5
        code, rep = raster_run(d, make_raster(d, v, **kw), excluded=8, spec_nodata=spec_nd)
        assert code == 1 and why in " ".join(rep["errors"]), (name, rep["errors"])


def test_what_is_not_checked_about_the_sample_is_said(tmp_path):
    code, rep = run(tmp_path, write(tmp_path, [[9, 1], [2, 8]], [80, 20]))
    u = " ".join(rep["unverified"])
    assert "unit_id" in u and "map class" in u
    # with only some inclusion probabilities filled in, the check is partial, not passed
    rows = [{"unit_id": f"a{i}", "stratum": "0", "reference": str(int(i == 0)), "inclusion": 4 / 80 if i else ""}
            for i in range(4)] + [{"unit_id": f"b{i}", "stratum": "1", "reference": str(int(i != 0)),
                                   "inclusion": 4 / 20} for i in range(4)]
    code, rep = run(tmp_path, write(tmp_path, None, [80, 20], rows=rows), out="partial")
    chk = [c for c in rep["assumption_checks"] if c["assumption"] == "SRSWOR within strata"][0]
    assert code == 0 and chk["result"] == "partial" and "7 of 8" in chk["check"]


NUMERIC = {
    "unit area 0": ([("assessment_unit.area", 0)], "assessment_unit.area must be"),
    "negative unit area": ([("assessment_unit.area", -1)], "assessment_unit.area must be"),
    "no units at all": ([("strata.0.units", 0), ("strata.0.area", 0), ("strata.1.units", 0), ("strata.1.area", 0)],
                        "no units"),
    "duplicate stratum": ([("strata", [{"code": "0", "units": 80, "area": 80}, {"code": "0", "units": 80, "area": 80},
                                       {"code": "1", "units": 20, "area": 20}])], "duplicate"),
    "negative excluded": ([("population.excluded", [{"what": "x", "units": -3, "rationale": "x"}])], "excluded"),
    "fractional excluded": ([("population.excluded", [{"what": "x", "units": 2.5, "rationale": "x"}])], "excluded"),
    "bound negative": ([("assessment_unit.area_method", "bounded_scale_error"), ("assessment_unit.crs", "EPSG:32654"),
                        ("assessment_unit.max_relative_area_error", -0.1)], "max_relative_area_error"),
    "bound 1 or more": ([("assessment_unit.area_method", "bounded_scale_error"),
                         ("assessment_unit.crs", "EPSG:32654"), ("assessment_unit.max_relative_area_error", 1.5)],
                        "max_relative_area_error"),
    "bound boolean": ([("assessment_unit.area_method", "bounded_scale_error"), ("assessment_unit.crs", "EPSG:32654"),
                       ("assessment_unit.max_relative_area_error", True)], "max_relative_area_error"),
}


@pytest.mark.parametrize("case", sorted(NUMERIC))
def test_numeric_refusals(tmp_path, case):
    edits, why = NUMERIC[case]
    code, rep = run(tmp_path, write(tmp_path, [[9, 1], [2, 8]], [80, 20], edits=edits))
    assert code == 1 and why in " ".join(rep["errors"]), rep["errors"]


@pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_non_finite_numbers_in_the_spec(tmp_path, text):
    spec = write(tmp_path, [[9, 1], [2, 8]], [80, 20], edits=[("confidence_level", 0.123456)])
    spec.write_text(spec.read_text(encoding="utf-8").replace("0.123456", text), encoding="utf-8")
    code, rep = run(tmp_path, spec)
    assert code == 1 and "non-finite" in " ".join(rep["errors"]), rep["errors"]
    spec = write(tmp_path, [[9, 1], [2, 8]], [80, 20], edits=[("assessment_unit.area", 0.123456)], name="s2.json")
    spec.write_text(spec.read_text(encoding="utf-8").replace("0.123456", text), encoding="utf-8")
    code, rep = run(tmp_path, spec, out="o2")
    assert code == 1 and "non-finite" in " ".join(rep["errors"]), rep["errors"]


@pytest.mark.parametrize("bad", ["0", "1.5", "-0.2", "abc", "nan", "inf"])
def test_invalid_inclusion_probabilities(tmp_path, bad):
    rows = [{"unit_id": f"u{i}", "stratum": str(i % 2), "reference": str((i + (i in (2, 5))) % 2),
             "inclusion": bad if i == 0 else (4 / 80 if i % 2 == 0 else 4 / 20)} for i in range(8)]
    code, rep = run(tmp_path, write(tmp_path, None, [80, 20], rows=rows))
    assert code == 1 and "inclusion must be a number in (0, 1]" in " ".join(rep["errors"]), rep["errors"]


def test_counts_must_be_finite(tmp_path):
    s = json.loads(OLOF.read_text(encoding="utf-8"))
    s["samples"]["counts"][0][0] = 1e999
    (tmp_path / "o.json").write_text(json.dumps(s), encoding="utf-8")
    code, rep = run(tmp_path, tmp_path / "o.json")
    assert code == 1 and "non-finite" in " ".join(rep["errors"]), rep["errors"]


def test_the_output_must_be_a_new_directory(tmp_path):
    spec = write(tmp_path, [[9, 1], [2, 8]], [80, 20])
    (tmp_path / "empty").mkdir()
    assert ae.main([str(spec), "--out-dir", str(tmp_path / "empty")]) == 1
    assert list((tmp_path / "empty").iterdir()) == []
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert ae.main([str(spec), "--out-dir", str(tmp_path)]) == 1          # the folder of the inputs
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before
    assert ae.main([str(spec), "--out-dir", str(spec)]) == 1               # the spec itself
    assert spec.read_bytes() == before["spec.json"]


def test_a_failure_late_in_the_run_leaves_only_the_refusal(tmp_path):
    # the counts are read (a matrix could be written) before n_h > N_h is found
    code, rep = run(tmp_path, write(tmp_path, [[9, 1], [2, 8]], [80, 5]))
    assert code == 1 and sorted(p.name for p in (tmp_path / "out").iterdir()) == ["report.json"]
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".out")]


def test_an_unexpected_failure_after_the_estimates_leaves_no_table(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("late failure")
    monkeypatch.setattr(ae, "accuracy", boom)            # fails after the matrices are ready to be written
    code, rep = run(tmp_path, write(tmp_path, [[9, 1], [2, 8]], [80, 20]))
    assert code == 1 and rep["status"] == "refused" and "late failure" in " ".join(rep["errors"])
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["report.json"]
