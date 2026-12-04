"""uvx --with numpy --with shapely --with pyproj --with pytest pytest -q test_r12_series.py"""

# Known answers for the change point record and the Q5 rule of r12_series.py.

import datetime as dt
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import r12_series as s  # noqa: E402

RULE = {"max_abs_days_from_D_opt_computed_versions": 60, "max_bracket_gap_days_V4_V5": 60,
        "required_versions": ["V4", "V5"], "scope": "test"}


def rows(step_date, n_before=8, n_after=8, start="2023-06-01", every=10, orbits=("R074", "R031")):
    out, d = [], dt.date.fromisoformat(start)
    for i in range(n_before + n_after):
        level = 0.2 if i < n_before else 0.05
        out.append({"date": d.isoformat(), "item": f"i{i}", "platform": "S2A", "orbit": orbits[i % len(orbits)],
                    "baseline": "05.10", "NDVI": level, **{b: level for b in s.BANDS}})
        d += dt.timedelta(days=every if i != n_before - 1 else step_date)
    return out


def test_the_change_point_is_the_first_date_after_the_step_and_records_its_bracket():
    r = s.change_point(rows(52), "V0")
    assert r["computable"] and r["gap_days"] == 52 and r["dates_in_W"] == 16
    assert r["bracket"]["before"]["item"] == "i7" and r["bracket"]["after"]["item"] == "i8"
    assert r["bracket_same_platform_orbit_baseline"] is False        # R031 then R074 (alternating orbits)
    assert r["change_point"] == (dt.date(2023, 6, 1) + dt.timedelta(days=70 + 52)).isoformat()


def test_too_few_dates_is_not_computable():
    r = s.change_point(rows(10, 4, 4), "V0")
    assert r["computable"] is False and "fewer" in r["reason"]


def rec(v, diff, gap=10, ok=True):
    return {"version": v, "computable": ok, "difference_to_D_opt_days": diff, "gap_days": gap, "reason": "x"}


def test_q5_rule():
    assert s.q5([rec("V0", 0), rec("V4", 30), rec("V5", -59)], RULE)["verdict"] == "robust_relative_to_existing_estimate"
    assert s.q5([rec("V0", 61), rec("V4", 0), rec("V5", 0)], RULE)["verdict"] == "not_robust"
    assert s.q5([rec("V0", 0), rec("V4", 0, ok=False), rec("V5", 0)], RULE)["verdict"] == "undecidable"
    assert s.q5([rec("V0", 0), rec("V4", 0, gap=61), rec("V5", 0)], RULE)["verdict"] == "not_robust"
    r = s.q5([rec("V0", 0), rec("V9", 0, ok=False), rec("V4", 0), rec("V5", 0)], RULE)
    assert r["verdict"] == "robust_relative_to_existing_estimate" and r["not_computed"] == {"V9": "x"}


def test_xml_offsets(tmp_path):
    x = tmp_path / "m.xml"
    x.write_text("<r><Spectral_Information bandId='3' physicalBand='B4'/><Spectral_Information bandId='7' "
                 "physicalBand='B8'/><BOA_QUANTIFICATION_VALUE>10000</BOA_QUANTIFICATION_VALUE>"
                 "<BOA_ADD_OFFSET band_id='3'>-1000</BOA_ADD_OFFSET><BOA_ADD_OFFSET band_id='7'>-1000</BOA_ADD_OFFSET>"
                 "</r>", encoding="utf-8")
    off, qv = s.xml_offsets(x)
    assert off == {"B4": -1000.0, "B8": -1000.0} and qv == 10000.0
