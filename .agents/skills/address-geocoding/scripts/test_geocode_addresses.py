"""uvx --with pandas --with pyproj --with pytest pytest -q test_geocode_addresses.py"""

# Known answers for geocode_addresses.py with two explicit rule sets: US street addresses and Japanese block-level
# addresses. The point tables are small and synthetic; every expected status is decided by the rules by hand.

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import geocode_addresses as ga  # noqa: E402

ASSETS = Path(__file__).parent.parent / "assets"


def us_rules():
    return json.loads((ASSETS / "rules-us-street.json").read_text(encoding="utf-8"))


def jp_rules():
    return json.loads((ASSETS / "rules-jp-isj-block.json").read_text(encoding="utf-8"))


US_POINTS = [
    # id, number, prefix, name, type, suffix, zip, x, y  (EPSG:32612 metres)
    (1, "123", "N", "MAIN", "ST", "", "84101", 425000.0, 4510000.0),
    (2, "456", "E", "3300", "", "S", "84106", 426000.0, 4505000.0),
    (3, "789", "W", "ELM", "AVE", "", "84102", 427000.0, 4511000.0),
    (4, "500", "S", "STATE", "ST", "", "84111", 425500.0, 4512000.0),
    (5, "100", "E", "BROADWAY", "", "", "84111", 425600.0, 4512100.0),
    (6, "20", "", "PARK", "WAY", "", "84103", 425700.0, 4512200.0),
    (7, "10", "", "OAK", "LN", "", "84020", 430000.0, 4490000.0),     # one address in two towns
    (8, "10", "", "OAK", "LN", "", "84047", 440000.0, 4495000.0),
    (9, "77", "", "CEDAR", "CIR", "", "84121", 431000.0, 4492000.0),  # several units of one building
    (10, "77", "", "CEDAR", "CIR", "", "84121", 431005.0, 4492004.0),
    (11, "5", "", "MOUNT", "CT", "", "84108", 432000.0, 4493000.0),
    (12, "900", "N", "MAIN", "ST", "", "84101", 425100.0, 4510900.0),
    (13, "900", "N", "MAIN", "ST", "", "84101", 425100.0, 4510900.0),  # the same point twice
    (14, "300", "North", "TEMPLE", "Street", "", "84103", 424000.0, 4513000.0),   # words in the points too
]


@pytest.fixture
def us(tmp_path):
    pts = pd.DataFrame(US_POINTS, columns=["pid", "addnum", "prefixdir", "streetname", "streettype", "suffixdir",
                                           "zipcode", "x", "y"])
    pp = tmp_path / "points.csv"
    pts.to_csv(pp, index=False)
    rules = us_rules()
    rules["points"].update({"id": "pid", "x": "x", "y": "y", "crs": "EPSG:32612"})
    rp = tmp_path / "rules.json"
    rp.write_text(json.dumps(rules), encoding="utf-8")
    return tmp_path, pp, rp


def geocode(tmp, pp, rp, rows, out_crs="EPSG:32612", extra=()):
    ap = tmp / "addresses.csv"
    pd.DataFrame(rows, columns=["sid", "address"]).to_csv(ap, index=False)
    out = tmp / f"out_{len(list(tmp.glob('out_*.report.json')))}.csv"
    code = ga.main(["--addresses", str(ap), "--id", "sid", "--address", "address", "--points", str(pp), "--rules",
                    str(rp), "--out-crs", out_crs, "--out", str(out), *extra])
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    return code, (pd.read_csv(out, dtype={"sid": str}).set_index("sid") if out.exists() else None), rep


def test_us_exact_normalised_and_cleaned(us):
    tmp, pp, rp = us
    code, out, rep = geocode(tmp, pp, rp, [
        ("a", "123 N MAIN ST"),
        ("b", "123 North Main Street, Salt Lake City, UT 84101"),
        ("c", "(Station 5) 456 East 3300 South"),
        ("d", "789 W Elm Ave Suite 200"),
        ("e", "789 W ELM AVE #12"),
    ])
    assert code == 0
    assert out["status"].tolist() == ["matched"] * 5
    assert (out.loc["a", "x"], out.loc["a", "y"]) == (425000.0, 4510000.0)
    assert out.loc["c", "street_name"] == "3300" and out.loc["c", "suffix_dir"] == "S"
    assert rep["counts"] == {"matched": 5, "ambiguous": 0, "unmatched": 0, "unparsed": 0}


def test_us_directions_must_match_exactly(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "123 MAIN ST"), ("b", "123 S MAIN ST"), ("c", "456 E 3300")])
    # missing on one side is not a match; a wrong direction is not a match
    assert out["status"].tolist() == ["unmatched", "unmatched", "unmatched"]


def test_us_a_missing_street_type_accepts_any_type(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "500 S STATE"), ("b", "500 S STATE AVE")])
    assert out.loc["a", "status"] == "matched" and out.loc["b", "status"] == "unmatched"


def test_us_a_street_type_is_a_value_of_the_points(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "20 PARK WAY"), ("b", "100 E BROADWAY")])
    # WAY is a type because the points use it; BROADWAY is a name, not BROADWAY = BROAD + WAY
    assert out.loc["a", "street_type"] == "WAY" and out.loc["a", "status"] == "matched"
    assert out.loc["b", "street_name"] == "BROADWAY" and pd.isna(out.loc["b", "street_type"])
    assert out.loc["b", "status"] == "matched"


def test_us_the_zip_chooses_between_places_only_when_needed(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "10 OAK LN, Bluffdale, UT 84020"), ("b", "10 OAK LN"),
                                       ("c", "10 OAK LN, UT 84999"), ("d", "123 N MAIN ST, UT 84999")])
    assert out.loc["a", "status"] == "matched" and out.loc["a", "x"] == 430000.0 and out.loc["a", "tie_break"] == "zip"
    assert out.loc["b", "status"] == "ambiguous" and pd.isna(out.loc["b", "x"]) and out.loc["b", "places"] == 2
    assert out.loc["c", "status"] == "ambiguous"
    assert out.loc["d", "status"] == "matched"            # one place: the ZIP does not have to agree


def test_us_several_points_of_one_place_are_one_match(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "77 CEDAR CIR"), ("b", "900 N MAIN ST")])
    assert out.loc["a", "status"] == "matched" and out.loc["a", "candidates"] == 2 and out.loc["a", "places"] == 1
    assert out.loc["a", "spread_m"] == pytest.approx(6.403, abs=1e-3)
    assert out.loc["b", "status"] == "matched" and out.loc["b", "candidates"] == 2
    _, out, _ = geocode(tmp, pp, rp, [("a", "77 CEDAR CIR")], extra=["--same-place-m", "5"])
    assert out.loc["a", "status"] == "ambiguous"


def test_us_the_points_are_normalised_by_the_same_rules(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "300 N TEMPLE ST")])
    assert out.loc["a", "status"] == "matched" and out.loc["a", "x"] == 424000.0


def test_us_names_are_not_changed_beyond_the_rules(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "5 MT CT"), ("b", "5 MOUNT COURT")])
    assert out.loc["a", "status"] == "unmatched" and out.loc["b", "status"] == "matched"


def test_us_unparsed_and_every_row_once(us):
    tmp, pp, rp = us
    code, out, rep = geocode(tmp, pp, rp, [("a", "PO BOX 12"), ("b", ""), ("c", "123 N MAIN ST")])
    assert code == 0 and out["status"].tolist() == ["unparsed", "unparsed", "matched"]
    assert sum(rep["counts"].values()) == rep["rows"]["input"] == 3


def test_output_crs(us):
    tmp, pp, rp = us
    _, out, _ = geocode(tmp, pp, rp, [("a", "123 N MAIN ST")], out_crs="EPSG:4326")
    assert out.loc["a", "x"] == pytest.approx(-111.894, abs=0.01) and out.loc["a", "y"] == pytest.approx(40.74,
                                                                                                      abs=0.01)


def test_duplicate_address_ids_stop(us):
    tmp, pp, rp = us
    code, out, rep = geocode(tmp, pp, rp, [("a", "123 N MAIN ST"), ("a", "789 W ELM AVE")])
    assert code == 1 and out is None and "duplicate" in " ".join(rep["errors"])


def test_rules_are_checked(us, tmp_path):
    tmp, pp, rp = us
    bad = json.loads(rp.read_text(encoding="utf-8"))
    bad["parser"] = "world"
    rp2 = tmp_path / "bad.json"
    rp2.write_text(json.dumps(bad), encoding="utf-8")
    code, _, rep = geocode(tmp, pp, rp2, [("a", "123 N MAIN ST")])
    assert code == 1 and "parser" in " ".join(rep["errors"])
    bad = json.loads(rp.read_text(encoding="utf-8"))
    bad["points"]["fields"]["street_name"] = "nosuch"
    rp2.write_text(json.dumps(bad), encoding="utf-8")
    code, _, rep = geocode(tmp, pp, rp2, [("a", "123 N MAIN ST")])
    assert code == 1 and "nosuch" in " ".join(rep["errors"])


def test_us_parse_components():
    r = us_rules()
    p = ga.UsStreet(r, street_types={"ST", "AVE", "WAY", "CIR", "LN", "CT"})
    assert p.parse("123 North Main Street Apt 4, Salt Lake City, UT 84101-1234") == {
        "house_number": "123", "prefix_dir": "N", "street_name": "MAIN", "street_type": "ST", "suffix_dir": "",
        "zip": "84101"}
    assert p.parse("1234 E 3300 S")["street_name"] == "3300"
    assert p.parse("12 N") is None                       # a direction alone is not a street


# Japanese block-level addresses

JP_POINTS = [
    # pref, city, oaza, koaza, block, flag_jukyo, rep, before, after, lat, lon
    ("神奈川県", "横浜市鶴見区", "東寺尾四丁目", "", "16", "1", "1", "0", "0", 35.5100, 139.6600),
    ("神奈川県", "横浜市鶴見区", "東寺尾四丁目", "", "16", "1", "1", "1", "0", 35.5000, 139.6000),  # before an update
    ("神奈川県", "横浜市鶴見区", "上の宮二丁目", "", "6", "1", "1", "0", "0", 35.514716, 139.635860),
    ("神奈川県", "横浜市港北区", "霞ケ丘", "", "2", "0", "1", "0", "0", 35.5300, 139.6200),
    ("神奈川県", "横浜市港北区", "岸根町", "", "370", "0", "1", "0", "0", 35.5011, 139.6135),
    ("神奈川県", "横浜市港北区", "岸根町", "", "370", "0", "1", "0", "0", 35.5012, 139.6136),     # two lots, ~14 m apart
    ("神奈川県", "川崎市中原区", "木月", "", "4", "0", "1", "0", "0", 35.5700, 139.6500),
    ("神奈川県", "川崎市中原区", "桜ヶ丘", "", "8", "0", "1", "0", "0", 35.5750, 139.6550),     # ヶ in the points
    ("神奈川県", "川崎市中原区", "木月四丁目", "", "16", "1", "1", "0", "0", 35.5710, 139.6510),
    ("東京都", "府中市", "宮町一丁目", "", "1", "1", "1", "0", "0", 35.6720, 139.4800),
    ("広島県", "府中市", "府川町", "", "1", "0", "1", "0", "0", 34.5680, 133.2360),
    ("広島県", "府中市", "宮町一丁目", "", "1", "1", "1", "0", "0", 34.5600, 133.2400),
    ("神奈川県", "横浜市鶴見区", "矢向五丁目", "", "3", "1", "1", "0", "0", 35.5400, 139.6700),   # representative
    ("神奈川県", "横浜市鶴見区", "矢向五丁目", "", "3", "1", "0", "0", "0", 35.5420, 139.6720),   # another piece
    ("神奈川県", "横浜市鶴見区", "矢向六丁目", "", "1", "1", "0", "0", "0", 35.5500, 139.6800),   # no representative
    ("神奈川県", "横浜市鶴見区", "矢向六丁目", "", "1", "1", "0", "0", "0", 35.5520, 139.6820),
]
JP_COLS = ["都道府県名", "市区町村名", "大字・丁目名", "小字・通称名", "街区符号・地番", "住居表示フラグ", "代表フラグ",
           "更新前履歴フラグ", "更新後履歴フラグ", "緯度", "経度"]


@pytest.fixture
def jp(tmp_path):
    pp = tmp_path / "isj.csv"
    pd.DataFrame(JP_POINTS, columns=JP_COLS).to_csv(pp, index=False, encoding="cp932")
    rp = tmp_path / "rules.json"
    rp.write_text(json.dumps(jp_rules()), encoding="utf-8")
    return tmp_path, pp, rp


def test_jp_block_forms_and_widths(jp):
    tmp, pp, rp = jp
    _, out, rep = geocode(tmp, pp, rp, [
        ("a", "横浜市鶴見区東寺尾四丁目16番19号"),
        ("b", "神奈川県横浜市鶴見区東寺尾４丁目１６－１９"),
        ("c", "横浜市鶴見区上の宮2-6"),
        ("d", "横浜市港北区霞ヶ丘2"),
        ("e", "川崎市中原区桜ケ丘8"),
    ], out_crs="EPSG:6668")
    assert out["status"].tolist() == ["matched"] * 5
    assert (out.loc["a", "y"], out.loc["a", "x"]) == (35.51, 139.66)          # not the row before the update
    assert out.loc["a", "match_level"] == "block" and out.loc["a", "oaza"] == "東寺尾四丁目"
    assert rep["points"]["excluded_by_rules"] == 1


def test_jp_chome_or_lot_is_ambiguous_when_both_exist(jp):
    tmp, pp, rp = jp
    _, out, _ = geocode(tmp, pp, rp, [("a", "川崎市中原区木月4-16"), ("b", "川崎市中原区木月四丁目16")])
    # 4-16 can be chome 4 block 16 or lot 4 (with 16 after it): both exist, so nothing is chosen
    assert out.loc["a", "status"] == "ambiguous" and pd.isna(out.loc["a", "x"])
    assert out.loc["b", "status"] == "matched"


def test_jp_a_city_name_in_two_prefectures_needs_the_prefecture(jp):
    tmp, pp, rp = jp
    _, out, _ = geocode(tmp, pp, rp, [("a", "府中市宮町1-1"), ("b", "東京都府中市宮町1-1"), ("c", "広島県府中市府川町1")],
                        out_crs="EPSG:6668")
    assert out.loc["a", "status"] == "ambiguous"
    assert out.loc["b", "status"] == "matched" and out.loc["b", "y"] == 35.672
    assert out.loc["c", "status"] == "matched"


def test_jp_two_lots_of_one_number_and_unmatched(jp):
    tmp, pp, rp = jp
    _, out, _ = geocode(tmp, pp, rp, [("a", "横浜市港北区岸根町370（岸根高校内）"), ("b", "横浜市鶴見区東寺尾四丁目99"),
                                       ("c", "横浜市青葉区"), ("d", "大阪市北区梅田1-1")])
    assert out.loc["a", "status"] == "matched" and out.loc["a", "places"] == 1 and out.loc["a", "candidates"] == 2
    assert out.loc["b", "status"] == "unmatched" and out.loc["c", "status"] == "unparsed"
    assert out.loc["d", "status"] == "unmatched" and "city" in out.loc["d", "reason"]


def test_jp_the_representative_point_of_a_block_in_pieces(jp):
    tmp, pp, rp = jp
    _, out, _ = geocode(tmp, pp, rp, [("a", "横浜市鶴見区矢向5-3-25"), ("b", "横浜市鶴見区矢向6-1-2")], out_crs="EPSG:6668")
    assert out.loc["a", "status"] == "matched" and out.loc["a", "y"] == 35.54 and out.loc["a", "tie_break"] == "prefer"
    # without a representative point the pieces stay two places
    assert out.loc["b", "status"] == "ambiguous"


def test_kanji_numerals():
    assert [ga.kanji_number(n) for n in (1, 4, 10, 11, 20, 23, 99)] == ["一", "四", "十", "十一", "二十", "二十三",
                                                                      "九十九"]
