"""Match address strings to a local table of address points with an explicit rule set, without a web geocoder.

    uvx --with pandas --with pyproj python geocode_addresses.py --addresses ADDR.csv --id ID --address COL \
        --points POINTS.csv --rules RULES.json --out-crs EPSG:4326 --out geocoded.csv [--zip COL] [--same-place-m 50]

The rule set (JSON; assets/rules-us-street.json, assets/rules-jp-isj-block.json) names the address system, its
parser, the columns of the point table and its CRS, the rows to leave out, the points to prefer among candidates at
several places (such as a block's representative point), and every normalisation (abbreviations,
directions, street types, unicode width, dash and kana variants, text in parentheses, unit numbers). Nothing else is
changed: names that the rules do not map must agree exactly. An address system is one rule set; one country's rules
are not used for another.

Parsers:
    us_street  number, prefix direction, street name, street type, suffix direction, ZIP. A direction must agree
               exactly (missing on one side is no match). The last word is the street type only when it is a type
               (the rules' abbreviations, and with street_types_from_points the values in the points' type field);
               an address without a type accepts any type (missing_street_type: any).
    jp_block   prefecture (optional), city and ward (the longest name of the points' cities), oaza or town, chome,
               block or lot. "4-16-19" may be chome 4 block 16, or lot 4: both are looked up, and when both exist the
               address is ambiguous. The match is at the level of the block or lot point.

Every address gets one row: status matched (one place: all candidates within --same-place-m of the first, the first
point's coordinates written), ambiguous (candidates at several places after the tie-break, such as the ZIP; no
coordinates), unmatched (parsed, no candidate) or unparsed (the parts cannot be read). A guess is never written as a
match. Coordinates are written in --out-crs (x is easting or longitude). The report (OUT.report.json) holds the
counts, the rules and their SHA-256, the point rows used and left out, and the versions. Exit status 0 when written,
1 on a refusal (duplicate address ids, unknown parser, missing columns, a point table without a CRS).
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path

PREFECTURES = (
    "北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 "
    "東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 "
    "滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 "
    "香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県 "
).split()
STATUSES = ("matched", "ambiguous", "unmatched", "unparsed")


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def kanji_number(n):
    """1..99 in kanji numerals as written in chome names (四丁目, 十一丁目, 二十三丁目)."""
    d = "〇一二三四五六七八九"
    if not 1 <= n <= 99:
        raise ValueError(n)
    t, o = divmod(n, 10)
    return ("" if t == 0 else ("" if t == 1 else d[t]) + "十") + ("" if o == 0 else d[o])


def _clean(s):
    return "" if s is None or (isinstance(s, float) and math.isnan(s)) else str(s).strip()


# US street addresses

class UsStreet:
    def __init__(self, rules, street_types):
        n = rules["normalize"]
        self.remove = [re.compile(p) for p in n.get("remove_patterns", [])]
        self.units = [re.compile(p) for p in n.get("unit_patterns", [])]
        self.dirs = dict(n.get("directions", {}))
        self.dir_values = set(self.dirs.values())
        self.types = dict(n.get("street_types", {}))
        self.type_values = set(self.types.values()) | set(street_types)

    def word(self, w):
        return self.types.get(w, self.dirs.get(w, w))

    def norm_dir(self, v):
        v = _clean(v).upper()
        return self.dirs.get(v, v)

    def norm_type(self, v):
        v = _clean(v).upper()
        return self.types.get(v, v)

    def parse(self, text):
        s = _clean(text).upper()
        for p in self.remove:
            s = p.sub(" ", s)
        z = re.search(r"\b(\d{5})(?:-\d{4})?\s*$", s)
        zip_ = z.group(1) if z else ""
        street = s.split(",")[0]
        for p in self.units:
            street = p.sub(" ", street)
        words = [self.word(w) for w in re.sub(r"[.,]", " ", street).split()]
        if len(words) < 2 or not re.fullmatch(r"\d+[A-Z]?", words[0]):
            return None
        num, rest = words[0], words[1:]
        pre = rest.pop(0) if len(rest) > 1 and rest[0] in self.dir_values else ""
        suf = rest.pop() if len(rest) > 1 and rest[-1] in self.dir_values else ""
        typ = rest.pop() if len(rest) > 1 and rest[-1] in self.type_values else None
        if not rest or (len(rest) == 1 and rest[0] in self.dir_values and not (pre or suf or typ)):
            return None                                  # a direction alone is not a street name
        return {"house_number": num, "prefix_dir": pre, "street_name": " ".join(rest), "street_type": typ,
                "suffix_dir": suf, "zip": zip_}


def us_candidates(parts, pts, missing_type):
    m = (pts["house_number"] == parts["house_number"]) & (pts["prefix_dir"] == parts["prefix_dir"]) & \
        (pts["street_name"] == parts["street_name"]) & (pts["suffix_dir"] == parts["suffix_dir"])
    if parts["street_type"] is not None or missing_type != "any":
        m &= pts["street_type"] == (parts["street_type"] or "")
    return pts[m]


# Japanese block-level addresses

class JpBlock:
    def __init__(self, rules, pts):
        n = rules["normalize"]
        self.form = n.get("unicode", "NFKC")
        self.remove = [re.compile(p) for p in n.get("remove_patterns", [])]
        self.dash = re.compile("(?<=[0-9])[" + re.escape(n.get("dash_chars", "-")) + "](?=[0-9])")
        self.variants = dict(n.get("variants", {}))
        self.cities = {}
        for pref, city in set(zip(pts["pref"], pts["city"])):
            self.cities.setdefault(city, set()).add(pref)

    def norm_name(self, s):
        """The same width and kana variants on the points' names as on the addresses."""
        s = unicodedata.normalize(self.form, _clean(s))
        for a, b in self.variants.items():
            s = s.replace(a, b)
        return s

    def norm(self, s):
        s = self.norm_name(s)
        for p in self.remove:
            s = p.sub("", s)
        s = self.dash.sub("-", re.sub(r"\s+", "", s))
        s = re.sub(r"(\d+)丁目", lambda m: kanji_number(int(m.group(1))) + "丁目", s)
        s = re.sub(r"(\d+)番地?の?(?=\d)", r"\1-", s)
        s = re.sub(r"(\d+)(?:番地|番|号)", r"\1", s)
        return s

    def parse(self, text):
        s = self.norm(text)
        pref = next((p for p in PREFECTURES if s.startswith(p)), "")
        s = s[len(pref):]
        m = re.search(r"\d", s)
        if not m:
            return None
        head, nums = s[:m.start()], re.findall(r"\d+", s[m.start():])
        cities = sorted((c for c in self.cities if head.startswith(c) and (not pref or pref in self.cities[c])),
                        key=len, reverse=True)
        city = cities[0] if cities else None
        oaza = head[len(city):] if city else head
        keys = []
        if city is not None:
            if oaza.endswith("丁目"):
                keys.append((oaza, nums[0]))
            else:
                if len(nums) >= 2 and 1 <= int(nums[0]) <= 99:
                    keys.append((oaza + kanji_number(int(nums[0])) + "丁目", nums[1]))
                keys.append((oaza, nums[0]))
        prefs = sorted(self.cities.get(city, set())) if not pref else [pref]
        return {"pref": pref, "city": city, "oaza": oaza, "numbers": "-".join(nums), "keys": keys, "prefs": prefs}


# Places and the run

def _distance_m(a, b, geographic):
    if geographic:
        from pyproj import Geod
        return abs(Geod(ellps="GRS80").inv(a[0], a[1], b[0], b[1])[2])
    return math.hypot(a[0] - b[0], a[1] - b[1])


def places(cands, geographic, limit):
    """Group the candidates into places: each joins the first place whose anchor is within limit metres."""
    anchors, groups = [], []
    for i, xy in enumerate(zip(cands["__x"], cands["__y"])):
        for k, a in enumerate(anchors):
            if _distance_m(a, xy, geographic) <= limit:
                groups[k].append(i)
                break
        else:
            anchors.append(xy)
            groups.append([i])
    return groups


def read_points(path, rules):
    import pandas as pd
    spec = rules["points"]
    p = Path(path)
    if p.suffix.lower() == ".csv":
        df = pd.read_csv(p, dtype=str, encoding=spec.get("encoding", "utf-8"), keep_default_na=False)
    elif p.suffix.lower() == ".parquet":
        df = pd.read_parquet(p)
    else:
        import geopandas as gpd
        df = gpd.read_file(p)
    need = [c for c in list(spec["fields"].values()) + [spec.get("x"), spec.get("y"), spec.get("id")] if c]
    geom = spec.get("x") is None and "geometry" in df.columns
    missing = [c for c in need if c not in df.columns]
    if missing:
        raise Refused([f"the point table has no columns {missing} named in the rules "
                       f"(columns: {list(df.columns)[:20]})"])
    crs = spec.get("crs") or (str(df.crs) if geom and getattr(df, "crs", None) else None)
    if not crs:
        raise Refused(["the rules do not give the points' CRS (points.crs): set it from the data's documentation"])
    excluded = 0
    for ex in spec.get("exclude", []):
        drop = df[ex["column"]].astype(str) == str(ex["equals"])
        excluded += int(drop.sum())
        df = df[~drop]
    out = pd.DataFrame({k: df[c].map(_clean) for k, c in spec["fields"].items()})
    if geom:
        out["__x"], out["__y"] = df.geometry.x.to_numpy(), df.geometry.y.to_numpy()
    else:
        out["__x"] = pd.to_numeric(df[spec["x"]]).to_numpy()
        out["__y"] = pd.to_numeric(df[spec["y"]]).to_numpy()
    out["__id"] = df[spec["id"]].astype(str).to_numpy() if spec.get("id") else df.index.astype(str)
    for i, pr in enumerate(spec.get("prefer", [])):
        if pr["column"] not in df.columns:
            raise Refused([f"the point table has no column {pr['column']!r} named in points.prefer"])
        out[f"__prefer{i}"] = (df[pr["column"]].astype(str) == str(pr["equals"])).to_numpy()
    return out.reset_index(drop=True), crs, excluded


def run(a, rep):
    import pandas as pd
    from pyproj import CRS, Transformer
    rules = json.loads(Path(a.rules).read_text(encoding="utf-8"))
    rep["rules"] = {"path": a.rules, "sha256": hashlib.sha256(Path(a.rules).read_bytes()).hexdigest(),
                    "system": rules.get("system"), "parser": rules.get("parser"), "scope": rules.get("scope")}
    if rules.get("parser") not in ("us_street", "jp_block"):
        raise Refused([f"parser {rules.get('parser')!r} is not one of us_street, jp_block: each address system needs "
                       "its own written rules"])
    addr = pd.read_csv(a.addresses, dtype=str, keep_default_na=False, encoding=a.encoding)
    for c in [a.id, a.address] + ([a.zip] if a.zip else []):
        if c not in addr.columns:
            raise Refused([f"the address table has no column {c!r}"])
    dup = addr[a.id][addr[a.id].duplicated()]
    if len(dup):
        raise Refused([f"duplicate address ids {sorted(set(dup))[:5]}: every address needs its own id"])
    pts, pcrs, excluded = read_points(a.points, rules)
    geographic = CRS.from_user_input(pcrs).is_geographic
    limit = a.same_place_m if a.same_place_m is not None else rules.get("same_place_m", 50)
    tr = Transformer.from_crs(pcrs, a.out_crs, always_xy=True)
    rep["points"] = {"path": a.points, "rows_used": len(pts), "excluded_by_rules": excluded, "crs": pcrs}
    if rules["parser"] == "us_street":
        types = set(pts["street_type"]) - {""} if rules.get("street_types_from_points") else set()
        parser = UsStreet(rules, {t.upper() for t in types})
        for k in ("prefix_dir", "suffix_dir"):
            pts[k] = pts[k].map(parser.norm_dir)
        pts["street_type"] = pts["street_type"].map(parser.norm_type)
        pts["street_name"] = pts["street_name"].str.upper()
    else:
        parser = JpBlock(rules, pts)
        for k in ("oaza", "city"):
            pts[k] = pts[k].map(parser.norm_name)
        pts["__key"] = list(zip(pts["pref"], pts["city"], pts["oaza"], pts["block"]))
    rows = []
    for _, r in addr.iterrows():
        text = r[a.address]
        row = {a.id: r[a.id], "address": text, "status": None, "match_level": "", "x": None, "y": None,
               "candidates": 0, "places": 0, "spread_m": None, "tie_break": "", "reason": ""}
        parts = parser.parse(text)
        if parts is None:
            row.update(status="unparsed", reason="the parts of the address could not be read by the rules")
            rows.append(row)
            continue
        if rules["parser"] == "us_street":
            if a.zip and r[a.zip]:
                parts["zip"] = re.sub(r"\D", "", r[a.zip])[:5]
            row.update({k: parts[k] or "" for k in ("house_number", "prefix_dir", "street_name", "street_type",
                                                    "suffix_dir", "zip")})
            cands = us_candidates(parts, pts, rules.get("missing_street_type", "any"))
            level = "address_point"
        else:
            row.update(pref=parts["pref"], city=parts["city"] or "", oaza=parts["oaza"], numbers=parts["numbers"])
            if parts["city"] is None:
                row.update(status="unmatched", reason="the city is not in the address points")
                rows.append(row)
                continue
            keys = {(p, parts["city"], o, b) for p in parts["prefs"] for o, b in parts["keys"]}
            cands = pts[pts["__key"].isin(keys)]
            level = "block"
        row["candidates"] = len(cands)
        if not len(cands):
            row.update(status="unmatched", reason="no address point has these parts")
            rows.append(row)
            continue
        for i in range(len(rules["points"].get("prefer", []))):
            pref = cands[cands[f"__prefer{i}"]]
            if 0 < len(pref) < len(cands) and len(places(cands, geographic, limit)) > 1:
                cands, row["tie_break"] = pref, "prefer"
        groups = places(cands, geographic, limit)
        if len(groups) > 1 and "zip" in rules.get("tie_break", []) and row.get("zip"):
            z = cands[cands["zip"] == row["zip"]]
            zg = places(z, geographic, limit) if len(z) else []
            if len(zg) == 1:
                cands, groups, row["tie_break"] = z, zg, "zip"
        row["places"] = len(groups)
        if len(groups) > 1:
            row.update(status="ambiguous", reason=f"{len(cands)} candidates at {len(groups)} places; none is chosen")
            rows.append(row)
            continue
        first = cands.iloc[0]
        x, y = tr.transform(first["__x"], first["__y"])
        row.update(status="matched", match_level=level, x=x, y=y, point_id=first["__id"],
                   spread_m=max(_distance_m((first["__x"], first["__y"]), xy, geographic)
                                for xy in zip(cands["__x"], cands["__y"])))
        rows.append(row)
    out = pd.DataFrame(rows)
    counts = {s: int((out["status"] == s).sum()) for s in STATUSES}
    if sum(counts.values()) != len(addr):
        raise Refused([f"address accounting failed: {counts} for {len(addr)} rows"])
    rep["counts"] = counts
    rep["rows"] = {"input": len(addr), "output": len(out)}
    rep["rule"] = {"same_place_m": limit, "out_crs": a.out_crs, "location": "the first candidate in the point table's "
                   "order (all candidates of a match lie within same_place_m of it; spread_m is the farthest)"}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--addresses", required=True, help="CSV of the addresses")
    ap.add_argument("--id", required=True, help="column of the address id (unique)")
    ap.add_argument("--address", required=True, help="column of the address text")
    ap.add_argument("--zip", help="column of a separate postal code, if any")
    ap.add_argument("--encoding", default="utf-8", help="encoding of the address CSV")
    ap.add_argument("--points", required=True, help="the address points: CSV, Parquet or a GIS file")
    ap.add_argument("--rules", required=True, help="the rule set (JSON) of the address system")
    ap.add_argument("--out-crs", required=True, help="CRS of the written x and y, such as EPSG:26912 or EPSG:4326")
    ap.add_argument("--same-place-m", type=float, help="candidates within this many metres are one place (rules' "
                                                       "same_place_m by default)")
    ap.add_argument("--out", required=True, help="CSV, one row per address")
    a = ap.parse_args(argv)
    out = Path(a.out)
    rp = Path(str(out) + ".report.json")
    if out.exists() or rp.exists():
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    rep = {"status": "ok", "errors": [], "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds"), "args": vars(a)}
    try:
        import pandas
        import pyproj
        rep["versions"] = {"python": sys.version.split()[0], "pandas": pandas.__version__, "pyproj": pyproj.__version__}
        res = run(a, rep)
        tmp = Path(str(out) + ".partial")
        res.to_csv(tmp, index=False, encoding="utf-8")
        os.replace(tmp, out)
        code = 0
    except Refused as e:
        rep.update(status="failed", errors=e.errors)
        code = 1
    except Exception as e:  # noqa: BLE001  any other failure is reported as a failure
        rep.update(status="failed", errors=[f"{type(e).__name__}: {e}"])
        code = 1
    rp.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if code:
        print("refused:\n- " + "\n- ".join(rep["errors"]), file=sys.stderr)
    else:
        print(json.dumps({"status": "ok", "counts": rep["counts"]}))
    return code


if __name__ == "__main__":
    sys.exit(main())
