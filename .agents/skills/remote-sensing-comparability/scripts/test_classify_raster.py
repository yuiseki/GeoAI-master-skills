"""uvx --with numpy --with rasterio --with pandas --with pyproj --with pytest pytest -q test_classify_raster.py"""

# Known answers for classify_raster.py: half-open classes, gaps, ends, NoData, the scale and the quantity of the table,
# the binding to the provenance by SHA-256 (never by the path alone), and the record of the outputs.

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import Affine, from_origin

sys.path.insert(0, str(Path(__file__).parent))
import classify_raster as cr  # noqa: E402
import spectral_indices as si  # noqa: E402

KB = Path(__file__).parent.parent / "assets" / "thresholds-dnbr-key-benson.json"
CRS = "EPSG:32612"


def tif(path, a, nodata=np.nan, transform=None, dtype="float32", mask=None):
    a = np.asarray(a, dtype=dtype)
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1, dtype=dtype,
                       crs=CRS, transform=transform or from_origin(300000, 4100000, 20, 20), nodata=nodata) as d:
        d.write(a, 1)
        if mask is not None:
            d.write_mask(np.where(mask, 0, 255).astype("uint8"))
    return str(path)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def grid(p):
    with rasterio.open(p) as d:
        return {"crs": d.crs.to_string(), "transform": list(d.transform)[:6], "width": d.width, "height": d.height}


def prov(tmp, raster, index="NBR", difference="before_minus_after", scale=1000, name="p.json", pixels=None, **over):
    """An index_change record of the raster (the fields classify_raster reads)."""
    with rasterio.open(raster) as d:
        v = d.read(1)
        valid = (d.read_masks(1) != 0) & np.isfinite(v) & ~(v == d.nodata)
    n, k = valid.size, int(valid.sum())
    p = {"kind": "index_change", "schema_version": 2, "status": "ok",
         "index": {"name": index, "definition_version": si.DEFINITION_VERSION, "configuration": "standard",
                   "formula": si.formula(index)},
         "definition": {"difference": difference, "scale": scale},
         "outputs": {"index_change": {"path": str(raster), "sha256": sha(raster), "grid": grid(raster)}},
         "pixels": pixels or {"total": n, "outside_aoi": 0, "inside_aoi": n, "not_common_valid": n - k,
                              "common_valid": k, "index_invalid_before_only": 0, "index_invalid_after_only": 0,
                              "index_invalid_both": 0, "change_valid": k}}
    p.update(over)
    (tmp / name).write_text(json.dumps(p), encoding="utf-8")
    return str(tmp / name)


def run(tmp, raster, table=KB, scale="1000", provenance=None, out="c"):
    provenance = provenance or prov(tmp, raster, name=f"{out}.prov.json")
    code = cr.main([raster, "--thresholds", str(table), "--value-scale", scale, "--provenance", provenance,
                    "--out-dir", str(tmp / out)])
    rep = json.loads((tmp / out / "classes.json").read_text(encoding="utf-8"))
    cl = None
    if (tmp / out / "classes.tif").exists():
        with rasterio.open(tmp / out / "classes.tif") as d:
            cl = d.read(1)
    return code, rep, cl


def table(tmp, edit, name="t.json"):
    t = json.loads(KB.read_text(encoding="utf-8"))
    edit(t)
    (tmp / name).write_text(json.dumps(t), encoding="utf-8")
    return tmp / name


def test_the_key_and_benson_levels_and_their_edges(tmp_path):
    vals = [[-600, -500, -251, -250], [-100, 99.9, 100, 269.9], [270, 439.9, 440, 659.9], [660, 1299.9, 1300, np.nan]]
    r = tif(tmp_path / "d.tif", vals)
    n = 16
    px = {"total": n, "outside_aoi": 0, "inside_aoi": n, "not_common_valid": 1, "common_valid": 15,
          "index_invalid_before_only": 0, "index_invalid_after_only": 0, "index_invalid_both": 0, "change_valid": 15}
    code, rep, cl = run(tmp_path, r, provenance=prov(tmp_path, r, pixels=px))
    assert code == 0
    # 1 er_high, 2 er_low, 3 unburned, 4 low, 5 moderate_low, 6 moderate_high, 7 high; 0 unclassified; 255 NoData
    assert cl.tolist() == [[0, 1, 1, 2], [3, 3, 4, 4], [5, 5, 6, 6], [7, 7, 0, 255]]
    c = rep["counts"]
    assert c["high"] == 2 and c["unclassified"] == 2 and c["nodata"] == 1 and sum(c.values()) == 16
    legend = pd.read_csv(tmp_path / "c" / "legend.csv")
    assert legend.loc[legend["code"] == 7, "name"].item() == "high"
    assert "calibrated" in rep["table"]["limits"] and "Key" in rep["table"]["source"]


def test_the_outputs_are_recorded_and_nodata_is_in_the_file(tmp_path):
    r = tif(tmp_path / "d.tif", [[0, 700], [np.nan, 2000]])
    code, rep, cl = run(tmp_path, r)
    od = tmp_path / "c"
    with rasterio.open(od / "classes.tif") as d:
        assert d.nodata == 255 and d.dtypes[0] == "uint8"
    o = rep["outputs"]
    assert o["classes"]["sha256"] == sha(od / "classes.tif") and o["legend"]["sha256"] == sha(od / "legend.csv")
    assert o["classes"]["nodata"] == 255 and o["classes"]["unclassified"] == 0 and o["classes"]["grid"] == grid(r)
    assert rep["input"]["provenance_sha256"] == sha(tmp_path / "c.prov.json") and rep["input"]["sha256"] == sha(r)
    assert rep["classification"]["rule"].startswith("[min, max)") and cl.tolist() == [[3, 7], [255, 0]]
    assert rep["counts"]["unclassified"] == 1 and rep["counts"]["nodata"] == 1


def test_the_same_path_with_other_content_is_refused(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    p = prov(tmp_path, r)
    tif(tmp_path / "d.tif", [[100]])                         # rewritten in place after the provenance was made
    code, rep, cl = run(tmp_path, r, provenance=p)
    assert code == 1 and cl is None and "SHA-256" in " ".join(rep["errors"])
    assert not (tmp_path / "c" / "legend.csv").exists()


def test_a_moved_file_with_the_same_content_is_accepted_and_recorded(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    p = prov(tmp_path, r)
    (tmp_path / "moved").mkdir()
    m = shutil.copy(r, tmp_path / "moved" / "d.tif")
    code, rep, cl = run(tmp_path, str(m), provenance=p)
    assert code == 0 and cl.tolist() == [[7]]
    assert rep["input"]["moved"] is True and rep["input"]["recorded_path"] == r


def test_the_provenance_must_be_complete_and_current(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    for k, v, word in (("status", "failed", "completed"), ("schema_version", 1, "schema_version"),
                       ("kind", "classification", "completed")):
        code, rep, _ = run(tmp_path, r, provenance=prov(tmp_path, r, name=f"{k}.json", **{k: v}), out=k)
        assert code == 1 and word in " ".join(rep["errors"]), k
    with pytest.raises(SystemExit):
        cr.main([r, "--thresholds", str(KB), "--value-scale", "1000", "--out-dir", str(tmp_path / "x")])


def test_the_scale_must_be_the_table_s(tmp_path):
    r = tif(tmp_path / "d.tif", [[0.3, 0.7]])
    code, rep, cl = run(tmp_path, r, scale="1", provenance=prov(tmp_path, r, scale=1))
    assert code == 1 and cl is None and "scale" in " ".join(rep["errors"])


def test_the_quantity_sign_and_definition_of_the_provenance_must_be_the_table_s(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    code, rep, _ = run(tmp_path, r, provenance=prov(tmp_path, r, index="NDVI", difference="after_minus_before"))
    assert code == 1 and "applies to" in " ".join(rep["errors"])
    code, rep, _ = run(tmp_path, r, provenance=prov(tmp_path, r, difference="after_minus_before", name="s.json"),
                       out="sign")
    assert code == 1 and "applies to" in " ".join(rep["errors"])           # dNBR with the other sign
    bad = prov(tmp_path, r, name="d.json")
    p = json.loads(Path(bad).read_text(encoding="utf-8"))
    p["index"]["definition_version"] = 0
    Path(bad).write_text(json.dumps(p), encoding="utf-8")
    code, rep, _ = run(tmp_path, r, provenance=bad, out="def")
    assert code == 1 and "definition" in " ".join(rep["errors"])


def test_a_table_with_overlaps_or_without_its_source_stops(tmp_path):
    r = tif(tmp_path / "d.tif", [[0]])
    code, rep, _ = run(tmp_path, r, table=table(tmp_path, lambda t: t["classes"][3].update(max=300), "o.json"),
                       out="o")
    assert code == 1 and "overlaps" in " ".join(rep["errors"])
    code, rep, _ = run(tmp_path, r, table=table(tmp_path, lambda t: t.pop("source"), "s.json"), out="s")
    assert code == 1 and "source" in " ".join(rep["errors"])


@pytest.mark.parametrize("edit,word", [
    (lambda t: t["classes"][0].update(min="NaN"), "finite"),
    (lambda t: t["classes"][0].update(min=float("inf")), "finite"),
    (lambda t: t["classes"][0].update(min=True), "finite"),
    (lambda t: t["classes"][1].update(name="unburned"), "unique"),
    (lambda t: t["classes"][6].update(max=5000), "range"),
    (lambda t: t["classes"][2].update(change="maybe"), "change")])
def test_thresholds_must_be_finite_unique_and_within_the_range(tmp_path, edit, word):
    r = tif(tmp_path / "d.tif", [[0]])
    code, rep, _ = run(tmp_path, r, table=table(tmp_path, edit))
    assert code == 1 and word in " ".join(rep["errors"])


def test_nodata_values_and_the_internal_mask_are_nodata_not_unclassified(tmp_path):
    r = tif(tmp_path / "d.tif", [[-9999, 700, 2000, 700]], nodata=-9999, mask=np.array([[False, False, False, True]]))
    code, rep, cl = run(tmp_path, r)
    assert code == 0 and cl.tolist() == [[255, 7, 0, 255]]
    assert rep["counts"]["nodata"] == 2 and rep["counts"]["unclassified"] == 1
    assert rep["input"]["nodata_pixels"] == {"nodata_value": 1, "internal_mask": 1, "nonfinite": 0}


def test_the_raster_grid_and_type_must_be_the_provenance_s(tmp_path):
    r = tif(tmp_path / "d.tif", [[700]])
    p = prov(tmp_path, r)
    d = json.loads(Path(p).read_text(encoding="utf-8"))
    d["outputs"]["index_change"]["grid"]["width"] = 2
    Path(p).write_text(json.dumps(d), encoding="utf-8")
    code, rep, _ = run(tmp_path, r, provenance=p)
    assert code == 1 and "grid" in " ".join(rep["errors"])
    i = tif(tmp_path / "i.tif", [[7]], nodata=None, dtype="int16")
    code, rep, _ = run(tmp_path, i, out="int")
    assert code == 1 and "float" in " ".join(rep["errors"])


def test_the_area_accounting_separates_aoi_comparable_change_and_unobservable(tmp_path):
    t = table(tmp_path, lambda t: [c.update(change=c["name"] != "unburned") for c in t["classes"]], "f.json")
    # 6 pixels of a rotated 20 m grid (cell area |det| = 400 m2): outside AOI 1, not comparable 1, index invalid 1,
    # change 3 (one high, one unburned, one beyond the table)
    tr = Affine(20 * 0.8, -20 * 0.6, 300000, 20 * 0.6, 20 * 0.8, 4100000) @ Affine(1, 0, 0, 0, -1, 0)
    r = tif(tmp_path / "d.tif", [[np.nan, np.nan, np.nan, 700, 0, 2000]], transform=tr)
    px = {"total": 6, "outside_aoi": 1, "inside_aoi": 5, "not_common_valid": 1, "common_valid": 4,
          "index_invalid_before_only": 1, "index_invalid_after_only": 0, "index_invalid_both": 0, "change_valid": 3}
    code, rep, _ = run(tmp_path, r, table=t, provenance=prov(tmp_path, r, pixels=px))
    a = rep["area_accounting"]
    assert code == 0 and a["kind"] == "projected_planar_area" and a["cell_area_m2"] == pytest.approx(400)
    m2 = {k: v["m2"] for k, v in a["areas"].items()}
    assert m2["aoi"] == pytest.approx(2000) and m2["outside_aoi"] == pytest.approx(400)
    assert m2["comparable"] == pytest.approx(1600) and m2["change_computed"] == pytest.approx(1200)
    assert m2["classified_change"] == pytest.approx(400) and m2["classified_no_change"] == pytest.approx(400)
    assert m2["unclassified"] == pytest.approx(400) and m2["unobservable"] == pytest.approx(800)
    assert "not a ground area" in a["note"]


def test_a_nodata_count_that_disagrees_with_the_provenance_stops(tmp_path):
    r = tif(tmp_path / "d.tif", [[700, np.nan]])
    px = {"total": 2, "outside_aoi": 0, "inside_aoi": 2, "not_common_valid": 0, "common_valid": 2,
          "index_invalid_before_only": 0, "index_invalid_after_only": 0, "index_invalid_both": 0, "change_valid": 2}
    code, rep, _ = run(tmp_path, r, provenance=prov(tmp_path, r, pixels=px))
    assert code == 1 and "accounting" in " ".join(rep["errors"])
