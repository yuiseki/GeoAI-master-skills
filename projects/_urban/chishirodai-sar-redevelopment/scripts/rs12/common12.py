"""Shared paths and helpers of the RS-12 reanalysis (scripts/rs12/). Plan: ../../RS12_EXPERIMENT_PLAN.md.

HTTP requests are tried once: a 429 or 5xx stops the step and is recorded (no automatic retry loop).
"""
import hashlib
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
ROOT = HERE.parents[4]
ART = ROOT / "artifacts/_urban/chishirodai-sar-redevelopment/rs12"
OUT = PROJECT / "outputs/rs12"
SPEC = PROJECT / "rs12_analysis_spec.json"
SKILL = ROOT / ".agents/skills/remote-sensing-comparability/scripts"
MAP_AREA = ROOT / ".agents/skills/map-area-estimation/scripts"
CATALOGS = {"planetary-computer/sentinel-2-l2a": ("https://planetarycomputer.microsoft.com/api/stac/v1/search",
                                                  "sentinel-2-l2a"),
            "earth-search/sentinel-2-c1-l2a": ("https://earth-search.aws.element84.com/v1/search",
                                               "sentinel-2-c1-l2a")}
UA = {"user-agent": "GeoAI-master-skills RS-12 reanalysis"}


class StopOnHttp(Exception):
    """A 429 or 5xx response: the step stops and records it."""


def spec():
    return json.loads(SPEC.read_text(encoding="utf-8"))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def http(url, body=None, timeout=120):
    """One request. 429 and 5xx raise StopOnHttp; other errors raise as they are."""
    headers = dict(UA)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["content-type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429 or e.code >= 500:
            raise StopOnHttp(f"HTTP {e.code} from {url}") from e
        raise


def stac_search(url, body):
    """Every page of a STAC search (pages follow the next links), and the raw pages for the record."""
    feats, pages, data = [], [], body
    while True:
        r = json.loads(http(url, data))
        pages.append(r)
        feats += r.get("features", [])
        nxt = [lk for lk in r.get("links", []) if lk.get("rel") == "next"]
        if not nxt:
            return feats, pages
        url = nxt[0]["href"]
        data = nxt[0].get("body")
        if data is None:
            raise RuntimeError(f"a next link without a body (GET paging not handled): {nxt[0]}")


ORBIT = re.compile(r"_R(\d{3})_")


def relative_orbit(product_uri):
    """R074 from S2B_MSIL2A_20191229T013049_N0500_R074_T54SVE_20230803T091803.SAFE; None if absent."""
    m = ORBIT.search(product_uri or "")
    return f"R{m.group(1)}" if m else None


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_zones():
    """outputs/rs12/zones.json with every path resolved from the repository root (the file keeps them relative)."""
    z = json.loads((OUT / "zones.json").read_text(encoding="utf-8"))
    for rec in list(z["files"].values()) + [z["aoi_geojson"], z["zones_gpkg"]]:
        p = Path(rec["path"])
        rec["path"] = str(p if p.is_absolute() else ROOT / p)
    return z
