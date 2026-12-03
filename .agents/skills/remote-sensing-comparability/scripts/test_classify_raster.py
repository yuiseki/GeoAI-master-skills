"""uvx --with numpy --with rasterio --with pandas --with pytest pytest -q test_classify_raster.py"""

# Known answers for classify_raster.py: half-open classes, gaps, ends, NoData, the scale and the quantity of the table.

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).parent))
import classify_raster as cr  # noqa: E402

KB = Path(__file__).parent.parent / "assets" / "thresholds-dnbr-key-benson.json"


def tif(path, a):
    a = np.asarray(a, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1, dtype="float32",
                       crs="EPSG:32612", transform=from_origin(300000, 4100000, 20, 20), nodata=np.nan) as d:
        d.write(a, 1)
    return str(path)


def run(tmp, raster, table=KB, scale="1000", extra=(), out="c"):
    code = cr.main([raster, "--thresholds", str(table), "--value-scale", scale, *extra, "--out-dir", str(tmp / out)])
    rep = json.loads((tmp / out / "classes.json").read_text(encoding="utf-8"))
    cl = None
    if (tmp / out / "classes.tif").exists():
        with rasterio.open(tmp / out / "classes.tif") as d:
            cl = d.read(1)
    return code, rep, cl


def test_the_key_and_benson_levels_and_their_edges(tmp_path):
    vals = [[-600, -500, -251, -250], [-100, 99.9, 100, 269.9], [270, 439.9, 440, 659.9], [660, 1299.9, 1300, np.nan]]
    code, rep, cl = run(tmp_path, tif(tmp_path / "d.tif", vals))
    assert code == 0
    # 1 er_high, 2 er_low, 3 unburned, 4 low, 5 moderate_low, 6 moderate_high, 7 high; 0 unclassified; 255 NoData
    assert cl.tolist() == [[0, 1, 1, 2], [3, 3, 4, 4], [5, 5, 6, 6], [7, 7, 0, 255]]
    c = rep["counts"]
    assert c["high"] == 2 and c["unclassified"] == 2 and c["nodata"] == 1 and sum(c.values()) == 16
    legend = pd.read_csv(tmp_path / "c" / "legend.csv")
    assert legend.loc[legend["code"] == 7, "name"].item() == "high"
    assert "calibrated" in rep["table"]["limits"] and "Key" in rep["table"]["source"]


def test_the_scale_must_be_the_table_s(tmp_path):
    code, rep, cl = run(tmp_path, tif(tmp_path / "d.tif", [[0.3, 0.7]]), scale="1")
    assert code == 1 and cl is None and "scale" in " ".join(rep["errors"])


def test_a_table_with_overlaps_or_without_its_source_stops(tmp_path):
    t = json.loads(KB.read_text(encoding="utf-8"))
    t["classes"][3]["max"] = 300
    (tmp_path / "o.json").write_text(json.dumps(t), encoding="utf-8")
    code, rep, _ = run(tmp_path, tif(tmp_path / "d.tif", [[0]]), table=tmp_path / "o.json", out="o")
    assert code == 1 and "overlaps" in " ".join(rep["errors"])
    t = json.loads(KB.read_text(encoding="utf-8"))
    del t["source"]
    (tmp_path / "s.json").write_text(json.dumps(t), encoding="utf-8")
    code, rep, _ = run(tmp_path, tif(tmp_path / "d.tif", [[0]]), table=tmp_path / "s.json", out="s")
    assert code == 1 and "source" in " ".join(rep["errors"])


def test_the_quantity_of_the_provenance_must_be_the_table_s(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    prov = {"kind": "index_change", "status": "ok", "index": {"name": "NDVI"},
            "definition": {"difference": "after_minus_before", "scale": 1000},
            "outputs": {"index_change": {"path": r, "sha256": "x"}}}
    (tmp_path / "p.json").write_text(json.dumps(prov), encoding="utf-8")
    code, rep, _ = run(tmp_path, r, extra=["--provenance", str(tmp_path / "p.json")])
    assert code == 1 and "applies to" in " ".join(rep["errors"])
    prov["index"]["name"], prov["definition"]["difference"] = "NBR", "before_minus_after"
    (tmp_path / "p.json").write_text(json.dumps(prov), encoding="utf-8")
    code, rep, cl = run(tmp_path, r, extra=["--provenance", str(tmp_path / "p.json")], out="ok")
    assert code == 0 and cl.tolist() == [[7]]
