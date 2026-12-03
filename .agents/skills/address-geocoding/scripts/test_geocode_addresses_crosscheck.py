"""uvx --with pandas --with pyproj --with usaddress --with geopandas --with pyogrio --with pytest pytest -q -s test_geocode_addresses_crosscheck.py"""

# geocode_addresses.py against independent work: the US street parser against usaddress (a conditional random field
# parser trained on US addresses), and, with GEOAI_REALDATA=1, Japanese block-level matches of the schools of
# Kanagawa (MLIT P29, 2021) against MLIT's block-level address points (isj 2024), compared with the schools' own
# coordinates.

import io
import itertools
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import geocode_addresses as ga  # noqa: E402

ASSETS = Path(__file__).parent.parent / "assets"
RULES = json.loads((ASSETS / "rules-us-street.json").read_text(encoding="utf-8"))
USADDRESS = {"AddressNumber": "house_number", "StreetNamePreDirectional": "prefix_dir", "StreetName": "street_name",
             "StreetNamePostType": "street_type", "StreetNamePostDirectional": "suffix_dir", "ZipCode": "zip"}


def synthetic_addresses():
    nums, pres = ["12", "450", "7781"], ["", "North", "W"]
    names, types = ["Maple", "Cherry Hill", "Lincoln"], ["Street", "Ave", "Boulevard", "Court"]
    sufs, units, zips = ["", "SE"], ["", " Apt 3", " Suite 210"], ["", ", Springfield, IL 62704"]
    for n, p, nm, t, s, u, z in itertools.product(nums, pres, names, types, sufs, units, zips):
        yield " ".join(x for x in (n, p, nm, t, s) if x) + u + z


def test_the_us_parser_agrees_with_usaddress():
    import usaddress
    parser = ga.UsStreet(RULES, street_types=set())
    agree, total, differ = 0, 0, []
    for text in synthetic_addresses():
        ours = parser.parse(text)
        tagged, _ = usaddress.tag(text)
        theirs = {k: "" for k in USADDRESS.values()}
        for k, v in tagged.items():
            if k in USADDRESS:
                theirs[USADDRESS[k]] = v.upper().replace(".", "")
        theirs["prefix_dir"] = parser.norm_dir(theirs["prefix_dir"])
        theirs["suffix_dir"] = parser.norm_dir(theirs["suffix_dir"])
        theirs["street_type"] = parser.norm_type(theirs["street_type"])
        mine = {k: (ours[k] or "") for k in USADDRESS.values()}
        total += 1
        if mine == theirs:
            agree += 1
        else:
            differ.append((text, mine, theirs))
    print(json.dumps({"addresses": total, "agree": agree, "first_differences": differ[:3]}, indent=1))
    assert total == 1296 and agree / total > 0.99


REAL = os.environ.get("GEOAI_REALDATA") == "1"
ISJ = "https://nlftp.mlit.go.jp/isj/dls/data/23.0a/14000-23.0a.zip"
P29 = "https://nlftp.mlit.go.jp/ksj/gml/data/P29/P29-21/P29-21_14_GML.zip"


def fetch(url, d):
    with urllib.request.urlopen(url, timeout=180) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(d)
    return d


@pytest.mark.skipif(not REAL, reason="reads MLIT isj and P29 for Kanagawa; set GEOAI_REALDATA=1")
def test_real_kanagawa_schools_against_their_own_coordinates(tmp_path):
    import geopandas as gpd
    from pyproj import Geod
    isj = next(fetch(ISJ, tmp_path / "isj").rglob("*.csv"))
    schools = gpd.read_file(next(fetch(P29, tmp_path / "p29").rglob("*.geojson")))
    addr = pd.DataFrame({"sid": [f"s{i}" for i in range(len(schools))], "address": schools["P29_005"]})
    addr.to_csv(tmp_path / "addr.csv", index=False)
    out = tmp_path / "out.csv"
    assert ga.main(["--addresses", str(tmp_path / "addr.csv"), "--id", "sid", "--address", "address", "--points",
                    str(isj), "--rules", str(ASSETS / "rules-jp-isj-block.json"), "--out-crs", "EPSG:6668",
                    "--out", str(out)]) == 0
    res = pd.read_csv(out).set_index("sid")
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    m = res[res["status"] == "matched"]
    own = schools.set_index(addr["sid"]).loc[m.index]
    d = Geod(ellps="GRS80").inv(m["x"].to_numpy(), m["y"].to_numpy(), own.geometry.x.to_numpy(),
                                own.geometry.y.to_numpy())[2]
    q = pd.Series(d).quantile([0.5, 0.9, 0.99]).round(1).to_dict()
    summary = {"counts": rep["counts"], "points_used": rep["points"]["rows_used"],
               "points_excluded": rep["points"]["excluded_by_rules"], "distance_m_quantiles": q,
               "over_500_m": int((d > 500).sum()), "unmatched_examples": res[res["status"] == "unmatched"][
                   "address"].head(5).tolist(), "ambiguous_examples": res[res["status"] == "ambiguous"][
                   "address"].head(3).tolist()}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    assert sum(rep["counts"].values()) == len(schools) == 2638
    assert rep["counts"]["matched"] > 0.5 * len(schools) and q[0.5] < 150
