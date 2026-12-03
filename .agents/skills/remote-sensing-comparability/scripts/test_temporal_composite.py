"""uvx --with numpy --with rasterio --with pytest pytest -q test_temporal_composite.py"""

# Known answers for temporal_composite.py. Every observation is made by the skill's own steps on small synthetic
# files (SCL and DN GeoTIFFs, quality_mask.py, to_reflectance.py), and every pair is checked by compare_scenes.py
# before the composite. With GEOAI_REALDATA=1 only, fixed Sentinel-2 items of Planetary Computer go through the same
# steps.

import json
import os
import shutil
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
import spectral_indices as si  # noqa: E402
import temporal_composite as tc  # noqa: E402
import test_compare_scenes as tcs  # noqa: E402
import test_quality_mask as tq  # noqa: E402

X0, Y0 = tq.X0, tq.Y0


def _s2(day, proc, absolute, pb="05.11", sat="S2B", item=None, start="012809"):
    pid = f"{sat}_MSIL2A_202501{day}T{start}_N{pb.replace('.', '')}_R074_T54SUE_{proc}.SAFE" if len(day) == 2 else \
        f"{sat}_MSIL2A_2025{day}T{start}_N{pb.replace('.', '')}_R074_T54SUE_{proc}.SAFE"
    date = pid.split("_")[2][:8]
    return dict(pid=pid, item=item or pid[:-5].replace(f"_N{pb.replace('.', '')}", ""),
                platform="sentinel-" + sat[1:].lower(), pb=pb,
                tile=f"{sat}_OPER_MSI_L2A_TL_2{sat[2]}PS_{proc}_A{absolute}_T54SUE_N{pb}",
                sensing=f"{date[:4]}-{date[4:6]}-{date[6:]}T01:37:20.000Z", sun=(55.0, 156.0),
                view={3: 2.70, 7: 2.92, 8: 2.97})


# Five acquisitions of one satellite, one relative orbit and one processing baseline, ten days apart
DATES = {"t1": _s2("11", "20250111T040000", "041141"), "t2": _s2("21", "20250121T080743", "041284"),
         "t3": _s2("31", "20250131T050538", "041427"), "t4": _s2("0210", "20250210T025925", "041570"),
         "t5": _s2("0220", "20250220T030000", "041713"),
         # the same product as t3 from another distributor (another item), and t3 reprocessed
         "t3_es": {**_s2("31", "20250131T050538", "041427"), "item": "S2B_T54SUE_20250131T013157_L2A"},
         "t3_n0500": _s2("31", "20250601T000000", "041427", pb="05.00"),
         # another satellite of the family, and another processing baseline on another date
         "t6_s2c": _s2("0215", "20250215T044555", "002345", sat="S2C"),
         "t6_n0500": _s2("0215", "20250701T000000", "041640", pb="05.00"),
         "t6": _s2("0215", "20250215T030000", "041640")}
tcs.S2.update(DATES)
WIDE = {"acquisition_interval_days": {"min": 1, "max": 60, "rationale": "test: one winter"},
        "day_of_year_difference": {"max": 60, "rationale": "test: one winter"},
        "sun_zenith_difference_deg": {"max": 10, "rationale": "test"},
        "view_angle_difference_deg": {"max": 5, "rationale": "test"}}
CLOUD, FILL = None, "fill"
# One row of eight pixels; the AOI holds p0 to p5, p6 and p7 are outside (valid in every observation).
# Each cell is (red, nir); CLOUD is an SCL cloud (both bands invalid), FILL a DN fill of the NIR band only.
ROWS = {
    #       p0            p1             p2            p3     p4             p5            p6          p7
    "t1": [(0.10, 0.30), (-0.05, 0.60), (0.20, 0.30), CLOUD, CLOUD,         CLOUD,        (0.1, 0.2), (0.1, 0.2)],
    "t2": [(0.90, 0.35), CLOUD,         CLOUD,        CLOUD, CLOUD,         (0.90, FILL), (0.1, 0.2), (0.1, 0.2)],
    "t3": [(0.30, 0.40), (0.25, 1.20),  CLOUD,        CLOUD, (0.12, 0.34),  (0.20, 0.40), (0.1, 0.2), (0.1, 0.2)],
    "t4": [(0.20, 0.45), CLOUD,         CLOUD,        CLOUD, CLOUD,         (0.30, 0.60), (0.1, 0.2), (0.1, 0.2)],
    "t5": [(0.40, 0.50), (0.15, 0.40),  (0.60, 0.50), CLOUD, CLOUD,         (0.40, 0.80), (0.1, 0.2), (0.1, 0.2)],
}
AOI6 = [[[X0, Y0], [X0 + 60, Y0], [X0 + 60, Y0 - 10], [X0, Y0 - 10], [X0, Y0]]]


def dn(r):
    return int(round(1000 + r * 10000))                  # PB 05.11: reflectance = (DN - 1000) / 10000


def observation(tmp_path, key, cells, name=None, **kw):
    scl = [[9 if c is CLOUD else 4 for c in cells]]
    red = [[dn(c[0]) if c is not CLOUD else 1000 for c in cells]]
    nir = [[0 if c is not CLOUD and c[1] == FILL else dn(c[1]) if c is not CLOUD else 1000 for c in cells]]
    return tcs.s2_scene(tmp_path, name or key, scl, red=red, nir=nir, key=key, **kw)


def aoi_file(tmp_path, coords=AOI6, name="aoi.geojson"):
    p = tmp_path / name
    if not p.exists():
        p.write_text(json.dumps({"type": "Polygon", "coordinates": coords}), encoding="utf-8")
    return {"path": str(p), "crs": tq.CRS, "rationale": "test: p0 to p5"}


def compare_all(tmp_path, obs, aoi, alignment=True, tag="cmp", tolerances=WIDE):
    """Every pair (earlier, later) through compare_scenes.py; obs is a list of (key, scene) in time order."""
    reports = []
    for i in range(len(obs)):
        for j in range(i + 1, len(obs)):
            spec = tcs.cmp_spec(obs[i][1], obs[j][1], aoi=aoi, alignment=alignment, tolerances=tolerances)
            _, _, out = tcs.compare(tmp_path, spec, out=f"{tag}_{obs[i][0]}_{obs[j][0]}")
            reports.append(str(out / "comparability.json"))
    return reports


def comp_spec(obs, reports, aoi, minimum=3, start="2025-01-01T00:00:00Z", end="2025-03-01T00:00:00Z",
              budget=256 * 2 ** 20, bands=("red", "nir"), **kw):
    s = {"schema_version": 1, "purpose": "test: a cloud-reduced winter surface reflectance",
         "purpose_rationale": "test", "period": {"start": start, "end": end, "rationale": "test: one winter"},
         "aoi": aoi, "platform": "sentinel-2b", "sensor": "msi", "bands": list(bands),
         "observations": [o for _, o in obs], "comparisons": reports,
         "minimum_valid_observations": {"value": minimum, "rationale": "test"},
         "method": {"statistic": "median", "even_count_rule": "mean_of_the_two_middle_values", "rationale": "test"},
         "memory_budget_bytes": {"value": budget, "rationale": "test"}}
    s.update(kw)
    return s


def run(tmp_path, spec, out="comp", block=None):
    sp = tmp_path / f"{out}.spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    argv = ["--spec", str(sp), "--out-dir", str(tmp_path / out)]
    if block:
        argv += ["--block-shape", str(block[0]), str(block[1])]
    code = tc.main(argv)
    p = tmp_path / out / "composite.json"
    rec = json.loads(p.read_text(encoding="utf-8"), parse_constant=lambda x: pytest.fail(f"non-standard JSON {x}")) \
        if p.exists() else None
    return code, rec, tmp_path / out


def read(out, name):
    with rasterio.open(out / name) as d:
        return d.read(1), d.profile


def build_five(tmp):
    """The five observations, their ten passing comparisons and the composite (minimum 3)."""
    obs = [(k, observation(tmp, k, ROWS[k])) for k in ("t1", "t2", "t3", "t4", "t5")]
    aoi = aoi_file(tmp)
    reports = compare_all(tmp, obs, aoi)
    code, rec, out = run(tmp, comp_spec(obs, reports, aoi))
    return {"tmp": tmp, "obs": obs, "aoi": aoi, "reports": reports, "code": code, "rec": rec, "out": out}


@pytest.fixture(scope="module")
def five(tmp_path_factory):
    return build_five(tmp_path_factory.mktemp("five"))


def f32(*v):
    return np.float32(np.median(np.asarray(np.float32(v), dtype=np.float64)))


# The temporal median on arrays (known answers)

def stack_of(values):
    """values: per observation a list of (red, nir) or None; one pixel, two bands."""
    n = len(values)
    s = np.full((n, 2, 1, 1), np.nan)
    for i, v in enumerate(values):
        if v is not None:
            s[i, :, 0, 0] = v
    return s, np.isfinite(s).all(axis=1)


def test_three_valid_observations_give_the_middle_value():
    s, v = stack_of([(0.3, 0.1), (0.1, 0.5), (0.2, 0.9)])
    r = tc.median_block(s, v)
    assert r["median"][:, 0, 0].tolist() == [0.2, 0.5] and r["count"][0, 0] == 3


def test_two_valid_observations_give_the_mean_of_the_two():
    s, v = stack_of([(0.2, 0.2), None, (0.6, 0.6)])
    r = tc.median_block(s, v)
    assert r["median"][0, 0, 0] == (0.2 + 0.6) / 2 == 0.4
    assert (r["count"][0, 0], r["first"][0, 0], r["last"][0, 0]) == (2, 1, 3)


def test_invalid_observations_are_left_out_of_five():
    s, v = stack_of([(0.9, 0.1), None, (0.1, 0.2), None, (0.5, 0.3)])
    r = tc.median_block(s, v)
    assert r["median"][:, 0, 0].tolist() == [0.5, 0.2] and r["count"][0, 0] == 3


def test_no_valid_observation():
    s, v = stack_of([None, None, None])
    r = tc.median_block(s, v)
    assert np.isnan(r["median"]).all() and (r["count"][0, 0], r["first"][0, 0], r["last"][0, 0]) == (0, 0, 0)


def test_one_invalid_band_removes_the_observation_from_every_band():
    s, v = stack_of([(0.1, 0.4), (0.9, np.nan), (0.2, 0.6), (0.3, 0.8)])
    r = tc.median_block(s, v)
    # red uses observations 1, 3 and 4 like the NIR, not the 0.9 of observation 2
    assert r["median"][:, 0, 0].tolist() == [0.2, 0.6] and r["count"][0, 0] == 3


def test_negative_and_above_one_reflectances_are_kept():
    s, v = stack_of([(-0.05, 0.6), (0.25, 1.2), (0.15, 0.4)])
    r = tc.median_block(s, v)
    assert r["median"][:, 0, 0].tolist() == [0.15, 0.6]


def test_the_band_medians_can_be_a_spectrum_that_was_never_observed():
    # A (red 0.1, NIR 0.3), B (0.2, 0.8), C (0.3, 0.5): the band medians are (0.2, 0.5), observed by no acquisition
    obs = [(0.1, 0.3), (0.2, 0.8), (0.3, 0.5)]
    s, v = stack_of(obs)
    m = tuple(tc.median_block(s, v)["median"][:, 0, 0])
    assert m == (0.2, 0.5) and m not in obs


def test_the_index_of_the_median_is_not_the_median_of_the_indices():
    obs = [(0.1, 0.3), (0.2, 0.8), (0.3, 0.5)]
    s, v = stack_of(obs)
    red, nir = tc.median_block(s, v)["median"][:, 0, 0]
    ndvi_of_composite = (nir - red) / (nir + red)
    median_of_ndvi = np.median([(n - r) / (n + r) for r, n in obs])
    assert ndvi_of_composite == pytest.approx(3 / 7, abs=1e-15)
    assert median_of_ndvi == pytest.approx(1 / 2, abs=1e-15)


def test_first_and_last_and_the_time_span():
    days = np.array([0.0, 10.0, 20.0, 30.0, 40.0])
    s, v = stack_of([None, (0.1, 0.1), None, (0.2, 0.2), None])
    r = tc.median_block(s, v)
    assert (r["first"][0, 0], r["last"][0, 0]) == (2, 4)
    assert tc.span_days(r["first"], r["last"], days)[0, 0] == 20.0
    s, v = stack_of([None, None, (0.1, 0.1), None, None])
    r = tc.median_block(s, v)
    assert tc.span_days(r["first"], r["last"], days)[0, 0] == 0.0          # one observation: 0 days
    s, v = stack_of([None] * 5)
    r = tc.median_block(s, v)
    assert np.isnan(tc.span_days(r["first"], r["last"], days)[0, 0])       # no observation: no span


# The composite of five observations (known answers)

def test_the_composite_of_five_observations(five):
    code, rec, out = five["code"], five["rec"], five["out"]
    assert code == 0, rec.get("errors")
    red, prof = read(out, "composite_red.tif")
    nir, _ = read(out, "composite_nir.tif")
    assert prof["dtype"] == "float32" and np.isnan(prof["nodata"])
    want_red = [f32(0.1, 0.9, 0.3, 0.2, 0.4), f32(-0.05, 0.25, 0.15), np.nan, np.nan, np.nan, f32(0.2, 0.3, 0.4)]
    want_nir = [f32(0.3, 0.35, 0.4, 0.45, 0.5), f32(0.6, 1.2, 0.4), np.nan, np.nan, np.nan, f32(0.4, 0.6, 0.8)]
    np.testing.assert_allclose(red[0, :6], want_red, atol=2e-7)
    np.testing.assert_allclose(nir[0, :6], want_nir, atol=2e-7)
    assert np.isnan(red[0, 6:]).all() and np.isnan(nir[0, 6:]).all()          # outside the AOI


def test_the_count_first_last_and_span_of_five(five):
    out = five["out"]
    count, cp = read(out, "valid_observation_count.tif")
    first, fp = read(out, "first_valid_observation.tif")
    last, _ = read(out, "last_valid_observation.tif")
    span, sp = read(out, "temporal_span_days.tif")
    mask, mp = read(out, "composite_valid_mask.tif")
    out_aoi = tc.OUTSIDE_AOI
    assert cp["dtype"] == "uint16" and cp["nodata"] == out_aoi and fp["nodata"] == out_aoi
    assert count[0].tolist() == [5, 3, 2, 0, 1, 3, out_aoi, out_aoi]
    assert first[0].tolist() == [1, 1, 1, 0, 3, 3, out_aoi, out_aoi]
    assert last[0].tolist() == [5, 5, 5, 0, 3, 5, out_aoi, out_aoi]
    np.testing.assert_array_equal(span[0], [40, 40, 40, np.nan, 0, 20, np.nan, np.nan])
    assert sp["dtype"] == "float32"
    assert mp["dtype"] == "uint8" and mp["nodata"] is None and mask[0].tolist() == [1, 1, 0, 0, 0, 1, 0, 0]


def test_the_pixel_accounting_of_five(five):
    rec = five["rec"]
    px = rec["pixels"]
    assert (px["total"], px["outside_aoi"], px["inside_aoi"]) == (8, 2, 6)
    assert (px["zero_observations"], px["below_minimum"], px["at_or_above_minimum"]) == (1, 2, 3)
    assert px["composite_valid_fraction"] == 0.5
    oc = rec["observation_counts"]
    assert oc["histogram"] == {"0": 1, "1": 1, "2": 1, "3": 2, "4": 0, "5": 1}
    assert (oc["min"], oc["max"], oc["median"]) == (0, 5, 2.5)
    per = {o["number"]: o["valid_in_aoi"] for o in rec["per_observation"]}
    assert per == {1: 3, 2: 1, 3: 4, 4: 2, 5: 4}
    assert oc["valid_pixel_observation_pairs"] == sum(per.values()) == 14 == oc["sum_of_counts"]
    assert rec["per_observation"][1]["valid_fraction"] == pytest.approx(1 / 6)
    span = rec["temporal_span_days"]
    assert span["pixels_with_an_observation"]["histogram"] == {"0.0": 1, "20.0": 1, "40.0": 3}
    assert span["pixels_with_an_observation"]["median"] == 40.0
    assert span["composite_valid_pixels"]["histogram"] == {"20.0": 1, "40.0": 2}


def test_the_observation_table_and_the_record(five):
    rec = five["rec"]
    table = rec["observations"]
    assert [o["number"] for o in table] == [1, 2, 3, 4, 5]
    assert [o["sensing_time"] for o in table] == [DATES[k]["sensing"] for k in ("t1", "t2", "t3", "t4", "t5")]
    assert [o["product_id"] for o in table] == [DATES[k]["pid"] for k in ("t1", "t2", "t3", "t4", "t5")]
    assert all("granule metadata" in o["sensing_time_source"] for o in table)
    red1 = five["obs"][0][1]["bands"]["red"]["reflectance"]
    assert table[0]["files_sha256"]["red"]["reflectance"] == tc.tr._sha256(red1)
    assert rec["status"] == "ok" and rec["analysable"] is True
    assert "not an observation" in rec["not_an_observation"]
    assert rec["method"]["statistic"] == "median" and rec["minimum_valid_observations"]["value"] == 3
    assert len(rec["comparisons"]["pairs"]) == 10 and all(p["verdict"] == "pass" for p in rec["comparisons"]["pairs"])
    assert rec["duplicates"]["found"] == []
    assert rec["memory"]["block_shape"] and rec["memory"]["estimated_bytes_per_block"] <= rec["memory"]["budget_bytes"]
    outs = rec["outputs"]
    for name in tc.output_names(["red", "nir"]):
        if name != "composite.json":
            assert outs[name]["sha256"] == tc.tr._sha256(five["out"] / name)
    assert rec["versions"]["numpy"] and rec["unverified"] and rec["not_applicable"]


# Input order, block shapes and memory

def test_the_input_order_does_not_change_the_composite(five):
    tmp = five["tmp"]
    obs = list(reversed(five["obs"]))
    obs = [obs[2], obs[0], obs[4], obs[1], obs[3]]
    code, rec, out = run(tmp, comp_spec(obs, list(reversed(five["reports"])), five["aoi"]), out="shuffled")
    assert code == 0
    assert [o["product_id"] for o in rec["observations"]] == [o["product_id"] for o in five["rec"]["observations"]]
    for name in tc.output_names(["red", "nir"]):
        if name.endswith(".tif"):
            a, _ = read(out, name)
            b, _ = read(five["out"], name)
            np.testing.assert_array_equal(a, b)


@pytest.mark.parametrize("block", [(1, 1), (1, 3), (1, 8)])
def test_block_shapes_give_the_same_composite(five, block):
    tmp = five["tmp"]
    code, rec, out = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"]), out=f"b{block[0]}x{block[1]}",
                         block=block)
    assert code == 0 and rec["memory"]["block_shape"] == list(block)
    for name in tc.output_names(["red", "nir"]):
        if name.endswith(".tif"):
            a, _ = read(out, name)
            b, _ = read(five["out"], name)
            np.testing.assert_array_equal(a, b)
    assert rec["pixels"] == five["rec"]["pixels"]
    assert rec["observation_counts"] == five["rec"]["observation_counts"]


def test_a_budget_that_cannot_hold_a_block_stops(five):
    tmp = five["tmp"]
    code, rec, out = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"], budget=1000), out="tiny")
    assert code == 1 and rec["status"] == "failed" and "memory" in " ".join(rec["errors"])
    assert sorted(p.name for p in out.iterdir()) == ["composite.json"]          # no raster, no temporary file
    code, rec, _ = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"], budget=tc.GDAL_CACHE_BYTES +
                                      tc.bytes_per_pixel(5, 2) * 4), out="small", block=(1, 8))
    assert code == 1 and "block" in " ".join(rec["errors"])


def test_the_block_estimate_covers_the_arrays_of_a_block(tmp_path):
    n, nb, h, w = 7, 3, 60, 70
    rng = np.random.default_rng(0)
    srcs = []
    for i in range(n):
        cloud = rng.random((h, w)) < 0.3
        row = []
        for b in range(nb):
            a = rng.random((h, w)).astype(np.float32)
            a[cloud] = np.nan
            row.append(tq.tif(tmp_path / f"o{i}_b{b}.tif", a, dtype="float32", res=10.0, nodata=float("nan")))
        srcs.append(row)
    srcs = [[rasterio.open(p) for p in row] for row in srcs]
    try:
        inside = np.ones((h, w), bool)
        tracemalloc.start()
        tc.process_block(srcs, rasterio.windows.Window(0, 0, w, h), inside, np.arange(n) * 10.0, 3)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    finally:
        for row in srcs:
            for s in row:
                s.close()
    assert peak <= tc.bytes_per_pixel(n, nb) * h * w


def test_the_median_of_a_block_stays_within_the_estimate():
    n, b, h, w = 7, 3, 60, 70
    rng = np.random.default_rng(0)
    stack = rng.random((n, b, h, w))
    valid = rng.random((n, h, w)) > 0.3
    tracemalloc.start()
    r = tc.median_block(stack, valid)
    tc.span_days(r["first"], r["last"], np.arange(n) * 5.0)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    # the stack exists before; what the median adds must fit the rest of the estimate
    assert peak <= tc.bytes_per_pixel(n, b) * h * w - 8 * n * b * h * w


# Observations that may not be composited

def test_one_acquisition_from_two_distributors_stops(five, tmp_path):
    a = observation(tmp_path, "t3_es", ROWS["t3"])
    obs = five["obs"] + [("t3_es", a)]
    code, rec, _ = run(tmp_path, comp_spec(obs, five["reports"], five["aoi"]))
    assert code == 1 and rec["status"] == "failed"
    msg = " ".join(rec["errors"])
    assert "same acquisition" in msg and DATES["t3"]["pid"] in msg and rec["duplicates"]["found"]


def test_an_original_and_its_reprocessing_stop(five, tmp_path):
    a = observation(tmp_path, "t3_n0500", ROWS["t3"])
    obs = five["obs"] + [("t3_n0500", a)]
    code, rec, _ = run(tmp_path, comp_spec(obs, five["reports"], five["aoi"]))
    assert code == 1 and "same acquisition" in " ".join(rec["errors"])


def test_one_date_with_two_independent_acquisitions_is_two_observations():
    k1 = tc.acquisition_identity("S2B_MSIL2A_20250131T012809_N0511_R074_T54SUE_20250131T050538.SAFE")
    k2 = tc.acquisition_identity("S2B_MSIL2A_20250131T022809_N0511_R075_T54SUE_20250131T050538.SAFE")
    k3 = tc.acquisition_identity("S2B_MSIL2A_20250131T012809_N0500_R074_T54SUE_20250601T000000.SAFE")
    assert k1 != k2 and k1 == k3
    assert tc.duplicates([("a", k1), ("b", k2)]) == []
    assert tc.duplicates([("a", k1), ("b", k3)]) == [["a", "b"]]
    assert tc.acquisition_identity("not a product") is None


def test_an_observation_outside_the_period_stops(five):
    tmp = five["tmp"]
    t5 = DATES["t5"]["sensing"]
    code, rec, _ = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"], end=t5), out="end_excluded")
    assert code == 1 and "period" in " ".join(rec["errors"]) and DATES["t5"]["pid"] in " ".join(rec["errors"])
    code, _, _ = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"], start=DATES["t1"]["sensing"]),
                     out="start_included")
    assert code == 0
    code, rec, _ = run(tmp, comp_spec(five["obs"], five["reports"], five["aoi"], start="2025-01-01T00:00:00"),
                       out="no_zone")
    assert code == 1 and "UTC" in " ".join(rec["errors"])


def test_a_stac_datetime_alone_is_not_the_sensing_time(five, tmp_path):
    obs = [(k, json.loads(json.dumps(o))) for k, o in five["obs"]]
    sc = obs[0][1]
    item = tmp_path / "item.json"
    item.write_text(json.dumps({"type": "Feature", "id": DATES["t1"]["item"], "properties": {
        "datetime": "2025-01-11T01:28:09Z", "s2:product_uri": DATES["t1"]["pid"]}}), encoding="utf-8")
    del sc["granule_metadata"]
    sc["stac_item"] = str(item)
    code, rec, _ = run(tmp_path, comp_spec(obs, five["reports"], five["aoi"]), out="stac")
    assert code == 1 and "sensing time" in " ".join(rec["errors"])
    # the STAC datetime handed over as a supplement is still not the product's sensing time
    sc["supplement"] = {"acquisition_time": {"value": "2025-01-11T01:28:09Z", "source": "STAC properties.datetime",
                                             "evidence": "the distributor's item"}}
    code, rec, _ = run(tmp_path, comp_spec(obs, five["reports"], five["aoi"]), out="supplement")
    assert code == 1 and "sensing time" in " ".join(rec["errors"]) and "supplement" in " ".join(rec["errors"])


@pytest.mark.parametrize("key,word", [("t6_s2c", "platform"), ("t6_n0500", "processing")])
def test_another_satellite_or_processing_stops(five, tmp_path, key, word):
    a = observation(tmp_path, key, ROWS["t4"])
    code, rec, _ = run(tmp_path, comp_spec(five["obs"] + [(key, a)], five["reports"], five["aoi"]))
    assert code == 1 and word in " ".join(rec["errors"])


def test_another_grid_stops(five, tmp_path):
    a = observation(tmp_path, "t6", ROWS["t4"], name="shifted", x0=X0 + 10)
    code, rec, _ = run(tmp_path, comp_spec(five["obs"] + [("t6", a)], five["reports"], five["aoi"]))
    assert code == 1 and "grid" in " ".join(rec["errors"])


def test_another_quality_policy_stops(five, tmp_path):
    a = observation(tmp_path, "t6", ROWS["t4"], name="water",
                    exclude=["cloud_shadow", "cloud_medium_probability", "cloud_high_probability", "thin_cirrus",
                             "water"], keep=["dark_or_cast_shadow", "unclassified", "snow_or_ice"])
    code, rec, _ = run(tmp_path, comp_spec(five["obs"] + [("t6", a)], five["reports"], five["aoi"]))
    assert code == 1 and "quality_mask" in " ".join(rec["errors"])


def test_a_reflectance_file_changed_after_its_provenance_stops(five, tmp_path):
    obs = [(k, json.loads(json.dumps(o))) for k, o in five["obs"]]
    src = Path(obs[1][1]["bands"]["red"]["reflectance"])
    dst = tmp_path / "edited_red.tif"
    shutil.copy(src, dst)
    with rasterio.open(dst, "r+") as d:
        a = d.read(1)
        a[0, 0] = 0.5
        d.write(a, 1)
    obs[1][1]["bands"]["red"]["reflectance"] = str(dst)
    code, rec, _ = run(tmp_path, comp_spec(obs, five["reports"], five["aoi"]))
    assert code == 1 and "SHA-256" in " ".join(rec["errors"])


def test_fewer_than_three_observations_stop(five):
    code, rec, _ = run(five["tmp"], comp_spec(five["obs"][:2], five["reports"][:1], five["aoi"], minimum=1),
                       out="two")
    assert code == 1 and "three" in " ".join(rec["errors"])


def test_bands_of_different_native_resolutions_stop(tmp_path):
    obs = [(k, observation(tmp_path, k, ROWS[k][:1], names=("B04", "B8A"))) for k in ("t1", "t2", "t3")]
    code, rec, _ = run(tmp_path, comp_spec(obs, [], {"whole_grid": True, "rationale": "test"}))
    assert code == 1 and "native resolution" in " ".join(rec["errors"])


@pytest.mark.parametrize("bad,word", [({"value": 2.5, "rationale": "x"}, "integer"), ({"value": 3}, "rationale"),
                                      ({"value": 0, "rationale": "x"}, "at least 1"),
                                      ({"value": 6, "rationale": "x"}, "more than")])
def test_the_minimum_needs_an_integer_and_a_rationale(five, bad, word):
    s = comp_spec(five["obs"], five["reports"], five["aoi"])
    s["minimum_valid_observations"] = bad
    code, rec, _ = run(five["tmp"], s, out=f"min_{word.replace(' ', '_')}")
    assert code == 1 and word in " ".join(rec["errors"])


@pytest.mark.parametrize("field", ["purpose", "period", "aoi", "platform", "sensor", "bands", "method",
                                   "memory_budget_bytes", "minimum_valid_observations"])
def test_an_unstated_field_stops(five, field):
    s = comp_spec(five["obs"], five["reports"], five["aoi"])
    del s[field]
    code, rec, _ = run(five["tmp"], s, out=f"no_{field}")
    assert code == 1 and field in " ".join(rec["errors"])


def test_only_the_median_with_the_mean_of_the_two_middle_values(five):
    s = comp_spec(five["obs"], five["reports"], five["aoi"])
    s["method"]["statistic"] = "mean"
    code, rec, _ = run(five["tmp"], s, out="mean")
    assert code == 1 and "median" in " ".join(rec["errors"])


# The comparisons

def test_comparisons_without_alignment_evidence_abstain_and_nothing_is_composited(five, tmp_path):
    reports = compare_all(tmp_path, five["obs"], five["aoi"], alignment=False)
    code, rec, out = run(tmp_path, comp_spec(five["obs"], reports, five["aoi"]))
    assert code == 4 and rec["status"] == "not_comparable"
    assert {p["verdict"] for p in rec["comparisons"]["pairs"]} == {"abstain"}
    assert all(p["abstained"] == ["alignment"] for p in rec["comparisons"]["pairs"])
    assert sorted(p.name for p in out.iterdir()) == ["composite.json"]


def test_a_failed_comparison_stops(five, tmp_path):
    reports = list(five["reports"])
    tight = {**WIDE, "acquisition_interval_days": {"min": 1, "max": 15, "rationale": "test: too tight"}}
    reports[1:2] = compare_all(tmp_path, [five["obs"][0], five["obs"][2]], five["aoi"], tolerances=tight)
    code, rec, _ = run(tmp_path, comp_spec(five["obs"], reports, five["aoi"]))
    assert code == 4 and [p["verdict"] for p in rec["comparisons"]["pairs"]].count("fail") == 1


def test_a_missing_pair_stops(five):
    code, rec, _ = run(five["tmp"], comp_spec(five["obs"], five["reports"][1:], five["aoi"]), out="missing_pair")
    assert code == 1 and "pair" in " ".join(rec["errors"])


def test_a_comparison_of_other_observations_stops(five, tmp_path):
    other = [(k, observation(tmp_path, k, ROWS[k][:6] + [(0.3, 0.4)] * 2, name=f"o_{k}")) for k in ("t1", "t2")]
    rep = compare_all(tmp_path, other, five["aoi"])
    code, rec, _ = run(tmp_path, comp_spec(five["obs"], five["reports"] + rep, five["aoi"]))
    assert code == 1 and "not of these observations" in " ".join(rec["errors"])


def test_a_comparison_with_the_band_roles_swapped_stops(five, tmp_path):
    # the same files, so the same set of SHA-256, but red and NIR exchanged in the comparison
    swap = lambda o: {**o, "bands": {"red": o["bands"]["nir"], "nir": o["bands"]["red"]}}  # noqa: E731
    obs = five["obs"]
    reports = list(five["reports"])
    reports[0:1] = compare_all(tmp_path, [(obs[0][0], swap(obs[0][1])), (obs[1][0], swap(obs[1][1]))],
                               five["aoi"], tag="swapped")
    assert json.loads(Path(reports[0]).read_text(encoding="utf-8"))["overall"]["verdict"] == "pass"
    code, rec, _ = run(tmp_path, comp_spec(obs, reports, five["aoi"]))
    assert code == 1 and "role" in " ".join(rec["errors"])


def test_the_binding_checks_the_role_and_the_sensing_time():
    obs = {"number": 1, "product_id": "P1", "sensing_time": "2025-01-11T01:37:20Z",
           "files": {"red": {"reflectance": "r1", "provenance": "p1", "quality_mask_provenance": "q1"},
                     "nir": {"reflectance": "n1", "provenance": "pn1", "quality_mask_provenance": "q1"}}}
    other = {"number": 2, "product_id": "P2", "sensing_time": "2025-01-21T01:37:20Z",
             "files": {"red": {"reflectance": "r2", "provenance": "p2", "quality_mask_provenance": "q2"},
                       "nir": {"reflectance": "n2", "provenance": "pn2", "quality_mask_provenance": "q2"}}}
    roles = {f"{s}/{b}/{w}": o["files"][b][w] for s, o in (("before", obs), ("after", other)) for b in ("red", "nir")
             for w in ("reflectance", "provenance", "quality_mask_provenance")}
    man = {"before": {"product_id": "P1", "acquisition_time": "2025-01-11T01:37:20.000Z"},
           "after": {"product_id": "P2", "acquisition_time": "2025-01-21T01:37:20Z"}}
    assert tc.binding_problems(roles, man, obs, other, ["red", "nir"]) == []
    swapped = {**roles, "before/red/reflectance": "n1", "before/nir/reflectance": "r1"}
    assert any("role" in p for p in tc.binding_problems(swapped, man, obs, other, ["red", "nir"]))
    late = {**man, "before": {"product_id": "P1", "acquisition_time": "2025-01-12T01:37:20Z"}}
    assert any("sensing time" in p for p in tc.binding_problems(roles, late, obs, other, ["red", "nir"]))
    pid = {**man, "after": {"product_id": "P9", "acquisition_time": "2025-01-21T01:37:20Z"}}
    assert any("product" in p for p in tc.binding_problems(roles, pid, obs, other, ["red", "nir"]))


def test_a_comparison_over_another_aoi_stops(five, tmp_path):
    other = aoi_file(tmp_path, coords=[[[X0, Y0], [X0 + 40, Y0], [X0 + 40, Y0 - 10], [X0, Y0 - 10], [X0, Y0]]],
                     name="aoi4.geojson")
    code, rec, _ = run(tmp_path, comp_spec(five["obs"], five["reports"], other))
    assert code == 1 and "AOI" in " ".join(rec["errors"])


def test_an_edited_comparison_report_stops(five, tmp_path):
    rep = json.loads(Path(five["reports"][0]).read_text(encoding="utf-8"))
    rep["checks"]["alignment"]["verdict"] = "abstain"         # the overall still says pass
    p = tmp_path / "edited.json"
    p.write_text(json.dumps(rep), encoding="utf-8")
    code, rec, _ = run(tmp_path, comp_spec(five["obs"], [str(p)] + five["reports"][1:], five["aoi"]))
    assert code == 4 and rec["comparisons"]["pairs"][0]["verdict"] == "abstain"


# The AOI, the outputs and the next steps

def test_outside_the_aoi_is_not_zero_observations(five):
    count, prof = read(five["out"], "valid_observation_count.tif")
    with rasterio.open(five["out"] / "valid_observation_count.tif") as d:
        m = d.read_masks(1)
    assert m[0].tolist() == [255] * 6 + [0, 0]                   # NoData only outside the AOI
    assert count[0, 3] == 0 and count[0, 6] == prof["nodata"]


def test_no_composite_pixel_is_not_analysable(tmp_path):
    rows = {"t1": [(0.1, 0.2), (0.1, 0.2), CLOUD], "t2": [CLOUD, (0.2, 0.3), (0.2, 0.3)],
            "t3": [(0.3, 0.4), CLOUD, (0.3, 0.4)]}
    obs = [(k, observation(tmp_path, k, rows[k])) for k in ("t1", "t2", "t3")]
    aoi = {"whole_grid": True, "rationale": "test"}
    code, rec, out = run(tmp_path, comp_spec(obs, compare_all(tmp_path, obs, aoi), aoi, minimum=3))
    assert code == 3 and rec["analysable"] is False and rec["pixels"]["at_or_above_minimum"] == 0
    assert rec["pixels"]["below_minimum"] == 3
    red, _ = read(out, "composite_red.tif")
    assert np.isnan(red).all()


def test_an_existing_output_directory_is_refused(five):
    before = sorted(p.name for p in five["out"].iterdir())
    code = tc.main(["--spec", str(five["tmp"] / "comp.spec.json"), "--out-dir", str(five["out"])])
    assert code == 1 and sorted(p.name for p in five["out"].iterdir()) == before


def test_a_failure_leaves_the_inputs(five, tmp_path):
    files = [Path(o["bands"][b][w]) for _, o in five["obs"] for b in ("red", "nir") for w in ("reflectance",
                                                                                               "provenance")]
    sums = [tc.tr._sha256(f) for f in files]
    run(tmp_path, comp_spec(five["obs"], five["reports"], five["aoi"], budget=1000))
    assert [tc.tr._sha256(f) for f in files] == sums


def test_the_spectral_index_script_does_not_take_a_composite(five, tmp_path):
    out = five["out"]
    spec = {"schema_version": 1, "index": "NDVI", "configuration": "standard", "rationale": "test",
            "denominator_tolerance": {"value": 1e-6, "rationale": "test"}, "aoi": {"whole_grid": True,
                                                                                    "rationale": "test"},
            "bands": {r: {"reflectance": str(out / f"composite_{r}.tif"), "provenance": str(out / "composite.json"),
                          "quality_mask_provenance": str(out / "composite.json")} for r in ("red", "nir")}}
    sp = tmp_path / "index.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    assert si.main(["--spec", str(sp), "--out-dir", str(tmp_path / "ndvi")]) == 1
    assert not (tmp_path / "ndvi" / "spectral_index.tif").exists()


def test_the_example_spec_in_assets_is_complete():
    p = Path(__file__).parent.parent / "assets" / "composite-spec-example.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    assert tc.spec_errors(s) == []
    assert len(s["observations"]) >= 3 and len(s["comparisons"]) == len(s["observations"]) * (
        len(s["observations"]) - 1) // 2


# Real data (GEOAI_REALDATA=1): three winter acquisitions of S2B, relative orbit 74, PB 05.11, over Tokyo

REAL = os.environ.get("GEOAI_REALDATA") == "1"
real = pytest.mark.skipif(not REAL, reason="reads Planetary Computer; set GEOAI_REALDATA=1")
# Chosen before any composite was made (RS-08, 2026-12-03): the acquisitions of RS-06 on R074 in January and
# February 2025, one with clouds over the window (01-21) and two nearly clear (01-31, 02-10); the period
# 2025-01-15 (included) to 2025-02-15 (excluded); at least 2 valid observations per pixel.
REAL_ITEMS = ("S2B_MSIL2A_20250121T012859_R074_T54SUE_20250121T080743", tq.S2_ITEM,
              "S2B_MSIL2A_20250210T012819_R074_T54SUE_20250210T025925")


@real
def test_real_three_winter_acquisitions_stop_without_alignment_evidence(tmp_path):
    obs = [(f"r{i}", tcs._s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", it, ("B04", "B08"), "SCL", tcs.PC_META,
                                        f"r{i}")) for i, it in enumerate(REAL_ITEMS)]
    aoi = {"whole_grid": True, "rationale": "the 2 km window of RS-06"}
    reports = compare_all(tmp_path, obs, aoi, alignment=False, tolerances=tcs.REAL_TOL)
    spec = comp_spec(obs, reports, aoi, minimum=2, start="2025-01-15T00:00:00Z", end="2025-02-15T00:00:00Z")
    code, rec, out = run(tmp_path, spec)
    print(json.dumps({"status": rec["status"], "pairs": rec["comparisons"]["pairs"],
                      "observations": rec["observations"]}, indent=1))
    assert code == 4 and rec["status"] == "not_comparable"
    assert all(p["verdict"] == "abstain" and p["abstained"] == ["alignment"] for p in rec["comparisons"]["pairs"])
    assert sorted(p.name for p in out.iterdir()) == ["composite.json"]


@real
def test_real_one_acquisition_from_two_distributors_is_one_observation(tmp_path):
    a = tcs._s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", tq.S2_ITEM, ("B04", "B08"), "SCL", tcs.PC_META, "pc")
    b = tcs._s2_real_scene(tmp_path, tq.ES, "sentinel-2-c1-l2a", "S2B_T54SUE_20250131T013157_L2A", ("red", "nir"),
                           "scl", tcs.ES_META, "es")
    c = tcs._s2_real_scene(tmp_path, tq.PC, "sentinel-2-l2a", REAL_ITEMS[2], ("B04", "B08"), "SCL", tcs.PC_META,
                           "feb10")
    aoi = {"whole_grid": True, "rationale": "the 2 km window of RS-06"}
    spec = comp_spec([("pc", a), ("es", b), ("feb10", c)], [], aoi, minimum=2, start="2025-01-15T00:00:00Z",
                     end="2025-02-15T00:00:00Z")
    code, rec, _ = run(tmp_path, spec)
    print(json.dumps({"errors": rec["errors"], "duplicates": rec["duplicates"]}, indent=1))
    assert code == 1 and "same acquisition" in " ".join(rec["errors"])
