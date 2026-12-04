"""uvx --with pytest pytest -q test_r12_001.py"""

# The metadata rules and the fixed rank of R12-001 on small hand-made items.

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common12 as c  # noqa: E402
import r12_001_candidates as r  # noqa: E402

RULES = {"max_scene_cloud_cover_percent": 60, "max_day_of_year_difference": 30}


def item(iid, t, pb="05.10", orbit="R074", plat="sentinel-2a", cloud=1.0, coll="planetary-computer/sentinel-2-l2a",
         tile="54SVE", gen="20240101T000000"):
    pid = f"S2A_MSIL2A_{t[:10].replace('-', '')}T012701_N{pb.replace('.', '')}_{orbit}_T{tile}_{gen}.SAFE"
    return {"collection": coll, "item_id": iid, "product_id": pid, "sensing_time": t, "processing_time": "x",
            "platform": plat, "relative_orbit": orbit, "processing_baseline": pb, "mgrs_tile": tile,
            "cloud_cover": cloud, "problems": ""}


W = (["2022-11-01", "2023-02-28"], ["2023-12-14", "2024-02-29"])


def test_relative_orbit_and_doy():
    assert c.relative_orbit("S2B_MSIL2A_20191229T013049_N0500_R074_T54SVE_20230803T091803.SAFE") == "R074"
    assert c.relative_orbit(None) is None
    assert r.doy_difference("2023-01-05T01:00:00Z", "2023-12-30T01:00:00Z") == 6        # across the new year


def test_pairs_need_the_same_platform_orbit_baseline_and_collection():
    rows = [item("b1", "2023-01-10T01:37:00Z"), item("a1", "2024-01-15T01:37:00Z"),
            item("a2", "2024-01-15T01:37:00Z", pb="05.11"), item("a3", "2024-01-15T01:37:00Z", orbit="R031"),
            item("a4", "2024-01-15T01:37:00Z", plat="sentinel-2b"),
            item("a5", "2024-01-15T01:37:00Z", coll="earth-search/sentinel-2-c1-l2a"),
            item("a6", "2024-01-15T01:37:00Z", cloud=60.0), item("a7", "2024-01-15T01:37:00Z", tile="54SUE"),
            item("a8", "2024-02-25T01:37:00Z")]                                               # 46 days of year apart
    p = r.pairs(rows, *W, RULES)
    assert [(x["before_item"], x["after_item"]) for x in p] == [("b1", "a1")]


def test_the_rank_is_fixed_and_unique_whatever_the_input_order():
    rows = [item("b1", "2023-01-10T01:37:00Z", cloud=5), item("b2", "2023-01-10T01:37:00Z", cloud=5, gen="20240909T0"),
            item("a1", "2024-01-15T01:37:00Z", cloud=1), item("a2", "2024-01-12T01:37:00Z", cloud=9),
            item("b3", "2023-02-01T01:37:00Z", cloud=1)]
    p1 = r.pairs(rows, *W, RULES)
    p2 = r.pairs(list(reversed(rows)), *W, RULES)
    assert [(x["before_item"], x["after_item"]) for x in p1] == [(x["before_item"], x["after_item"]) for x in p2]
    order = [(x["before_item"], x["after_item"]) for x in p1]
    # max cloud 1 (b3, a1); then max cloud 5, where b1 and b2 tie on cloud, day of year and times and the product id
    # decides; then max cloud 9 by day-of-year difference (b1, b2: 2 days; b3: 20 days)
    assert order == [("b3", "a1"), ("b1", "a1"), ("b2", "a1"), ("b1", "a2"), ("b2", "a2"), ("b3", "a2")]
    assert [x["rank"] for x in p1] == list(range(1, len(p1) + 1))
