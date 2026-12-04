"""uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_zonal_summary.py"""

# Known answers for zonal_summary.py: class areas by zone and index statistics with a minimum of valid pixels; the
# binding of the raster and legend to their provenance; zones (CRS, ids, geometry, overlaps); NoData and the internal
# mask; the cell area of a rotated grid.

import hashlib
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import Affine, from_origin
from shapely.geometry import LineString, Polygon, box

sys.path.insert(0, str(Path(__file__).parent))
import zonal_summary as zs  # noqa: E402

X0, Y0, CRS = 300000.0, 4100000.0, "EPSG:32612"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def grid(p):
    with rasterio.open(p) as d:
        return {"crs": d.crs.to_string(), "transform": list(d.transform)[:6], "width": d.width, "height": d.height}


def tif(path, a, dtype="float32", nodata=np.nan, transform=None, mask=None):
    a = np.asarray(a)
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1, dtype=dtype, crs=CRS,
                       transform=transform or from_origin(X0, Y0, 20, 20), nodata=nodata) as d:
        d.write(a.astype(dtype), 1)
        if mask is not None:
            d.write_mask(np.where(mask, 0, 255).astype("uint8"))
    return str(path)


def classes(tmp, a, mask=None, transform=None):
    """A classes.tif, its legend and a classification record binding them (the fields zonal_summary reads)."""
    cl = tif(tmp / "c.tif", a, dtype="uint8", nodata=255, mask=mask, transform=transform)
    leg = tmp / "legend.csv"
    pd.DataFrame({"code": [3, 6, 7, 0, 255], "name": ["unburned", "moderate_high", "high", "unclassified",
                                                      "nodata"]}).to_csv(leg, index=False)
    rec = {"kind": "classification", "schema_version": 2, "status": "ok",
           "outputs": {"classes": {"path": cl, "sha256": sha(cl), "nodata": 255, "unclassified": 0, "grid": grid(cl)},
                       "legend": {"path": str(leg), "sha256": sha(leg)}}}
    (tmp / "classes.json").write_text(json.dumps(rec), encoding="utf-8")
    return cl, str(leg), str(tmp / "classes.json")


def index_prov(tmp, raster, name="idx.json"):
    rec = {"kind": "index_change", "schema_version": 2, "status": "ok",
           "outputs": {"index_change": {"path": raster, "sha256": sha(raster), "grid": grid(raster)}}}
    (tmp / name).write_text(json.dumps(rec), encoding="utf-8")
    return str(tmp / name)


def zones(path, geoms=None, ids=None, crs=CRS):
    geoms = geoms or [box(X0, Y0 - 40, X0 + 40, Y0), box(X0 + 40, Y0 - 40, X0 + 80, Y0),
                      box(X0 + 1, Y0 - 9, X0 + 9, Y0 - 1)]
    gpd.GeoDataFrame({"zid": ids or ["a", "b", "tiny"][:len(geoms)]}, geometry=geoms, crs=crs).to_file(path)
    return str(path)


def run_classes(tmp, cl, leg, prov, z, out="a.csv", minimum="1", unit="acre"):
    code = zs.main(["classes", cl, z, "--zone-id", "zid", "--legend", leg, "--provenance", prov, "--area-unit",
                    unit, "--min-valid-pixels", minimum, "--out", str(tmp / out)])
    rep = json.loads((tmp / (out + ".report.json")).read_text(encoding="utf-8"))
    return code, (pd.read_csv(tmp / out) if code == 0 else None), rep


def test_class_areas_by_zone(tmp_path):
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]])
    code, t, rep = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z.gpkg"))
    assert code == 0
    a = t[t["zid"] == "a"].set_index("class")
    assert a.loc["high", "pixels"] == 2 and a.loc["nodata", "pixels"] == 1 and a["pixels"].sum() == 4
    assert a.loc["high", "planar_area"] == pytest.approx(800 / 4046.8564224)
    assert a["valid_pixels"].iloc[0] == 3 and a["valid_fraction"].iloc[0] == pytest.approx(0.75)
    assert (t[t["zid"] == "tiny"]["status"] == "no_pixel_centre").all()
    assert t[t["zid"] == "b"].set_index("class").loc["unburned", "pixels"] == 3
    assert rep["area"]["kind"] == "projected_planar_area" and "not a ground area" in rep["area"]["note"]
    assert rep["zones"]["overlap"]["pixels_in_more_than_one_zone"] == 0


def test_too_few_valid_pixels_in_a_zone(tmp_path):
    cl, leg, prov = classes(tmp_path, [[255, 255, 3, 0], [6, 255, 3, 3]])
    code, t, _ = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z.gpkg"), minimum="2")
    st = t.drop_duplicates("zid").set_index("zid")["status"]
    assert code == 0 and st["a"] == "too_few_valid_pixels" and st["b"] == "ok"


def test_the_raster_and_the_legend_are_bound_to_the_classification(tmp_path):
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]])
    other = tmp_path / "other.csv"
    pd.read_csv(leg).assign(name=lambda d: d["name"].str.upper()).to_csv(other, index=False)
    code, _, rep = run_classes(tmp_path, cl, str(other), prov, zones(tmp_path / "z.gpkg"), out="l.csv")
    assert code == 1 and "legend" in " ".join(rep["errors"])
    tif(tmp_path / "c.tif", [[3, 3, 3, 3], [3, 3, 3, 3]], dtype="uint8", nodata=255)      # rewritten in place
    code, _, rep = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z2.gpkg"), out="r.csv")
    assert code == 1 and "SHA-256" in " ".join(rep["errors"])


def test_the_nodata_of_the_file_must_be_the_classification_s(tmp_path):
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]])
    with rasterio.open(cl, "r+") as d:
        d.nodata = 0
    p = json.loads(Path(prov).read_text(encoding="utf-8"))
    p["outputs"]["classes"]["sha256"] = sha(cl)
    Path(prov).write_text(json.dumps(p), encoding="utf-8")
    code, _, rep = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z.gpkg"))
    assert code == 1 and "NoData" in " ".join(rep["errors"])


def test_the_internal_mask_counts_as_nodata(tmp_path):
    m = np.zeros((2, 4), bool)
    m[0, 0] = True
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]], mask=m)
    code, t, _ = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z.gpkg"))
    a = t[t["zid"] == "a"].set_index("class")
    assert code == 0 and a.loc["high", "pixels"] == 1 and a.loc["nodata", "pixels"] == 2


@pytest.mark.parametrize("kind", ["duplicate", "null", "line", "invalid", "no_crs"])
def test_zones_must_have_unique_ids_valid_polygons_and_a_crs(tmp_path, kind):
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]])
    bow = Polygon([(X0, Y0), (X0 + 40, Y0 - 40), (X0 + 40, Y0), (X0, Y0 - 40)])          # a self-intersecting bowtie
    z = {"duplicate": lambda p: zones(p, ids=["a", "a", "c"]),
         "null": lambda p: gpd.GeoDataFrame({"zid": ["a", None]}, geometry=[box(X0, Y0 - 40, X0 + 40, Y0)] * 2,
                                            crs=CRS).to_file(p) or str(p),
         "line": lambda p: gpd.GeoDataFrame({"zid": ["a"]}, geometry=[LineString([(X0, Y0), (X0 + 40, Y0 - 40)])],
                                            crs=CRS).to_file(p) or str(p),
         "invalid": lambda p: zones(p, geoms=[bow], ids=["a"]),
         "no_crs": lambda p: zones(p, crs=None)}[kind](tmp_path / "z.gpkg")
    code, _, rep = run_classes(tmp_path, cl, leg, prov, z)
    assert code == 1, rep
    word = {"duplicate": "unique", "null": "unique", "line": "Polygon", "invalid": "valid", "no_crs": "CRS"}[kind]
    assert word in " ".join(rep["errors"])


def test_overlapping_zones_are_reported_and_not_summed(tmp_path):
    cl, leg, prov = classes(tmp_path, [[7, 7, 3, 0], [6, 255, 3, 3]])
    z = zones(tmp_path / "z.gpkg", geoms=[box(X0, Y0 - 40, X0 + 60, Y0), box(X0 + 40, Y0 - 40, X0 + 80, Y0)],
              ids=["a", "b"])
    code, t, rep = run_classes(tmp_path, cl, leg, prov, z)
    o = rep["zones"]["overlap"]
    assert code == 0 and o["pixels_in_more_than_one_zone"] == 2 and o["overlapping_pairs"] == [["a", "b"]]
    assert "do not sum" in o["note"] and "total" not in rep
    assert t.drop_duplicates("zid")["zone_pixels"].sum() == 10          # 8 pixels, 2 counted in both zones


def test_the_cell_area_of_a_rotated_grid_is_the_determinant(tmp_path):
    tr = Affine(20 * 0.8, 20 * 0.6, X0, 20 * 0.6, -20 * 0.8, Y0)          # rotated 20 m cells: |det| = 400 m2
    cl, leg, prov = classes(tmp_path, [[7, 7], [7, 7]], transform=tr)
    big = box(X0 - 200, Y0 - 200, X0 + 200, Y0 + 200)
    code, t, rep = run_classes(tmp_path, cl, leg, prov, zones(tmp_path / "z.gpkg", geoms=[big], ids=["a"]),
                               unit="m2")
    assert code == 0 and rep["area"]["cell_m2"] == pytest.approx(400)
    assert t.set_index("class").loc["high", "planar_area"] == pytest.approx(1600)


def test_index_statistics_need_enough_valid_pixels(tmp_path):
    v = tif(tmp_path / "v.tif", [[0.2, 0.4, 0.1, np.nan], [0.6, np.nan, np.nan, np.nan]])
    out = tmp_path / "s.csv"
    assert zs.main(["stats", v, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--provenance",
                    index_prov(tmp_path, v), "--min-valid-pixels", "3", "--out", str(out)]) == 0
    t = pd.read_csv(out).set_index("zid")
    assert t.loc["a", "valid_pixels"] == 3 and t.loc["a", "mean"] == pytest.approx(0.4)
    assert t.loc["a", "median"] == pytest.approx(0.4) and t.loc["a", "valid_fraction"] == pytest.approx(0.75)
    assert t.loc["b", "valid_pixels"] == 1 and np.isnan(t.loc["b", "mean"]) and t.loc["b", "status"] == \
        "too_few_valid_pixels"
    assert t.loc["tiny", "status"] == "no_pixel_centre"
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    assert rep["rule"]["min_valid_pixels"] == 3 and rep["input"]["sha256"] == sha(v)


def test_the_statistics_raster_must_match_its_provenance(tmp_path):
    v = tif(tmp_path / "v.tif", [[0.2, 0.4, 0.1, np.nan], [0.6, np.nan, np.nan, np.nan]])
    p = index_prov(tmp_path, v)
    tif(tmp_path / "v.tif", [[0.3, 0.4, 0.1, np.nan], [0.6, np.nan, np.nan, np.nan]])
    assert zs.main(["stats", v, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--provenance", p,
                    "--min-valid-pixels", "1", "--out", str(tmp_path / "s.csv")]) == 1


def test_the_minimum_has_no_default_and_geographic_rasters_stop(tmp_path):
    v = tif(tmp_path / "v.tif", [[0.2]])
    with pytest.raises(SystemExit):
        zs.main(["stats", v, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--provenance", "p", "--out",
                 str(tmp_path / "x.csv")])
    with rasterio.open(tmp_path / "g.tif", "w", driver="GTiff", width=1, height=1, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(139, 35, 0.001, 0.001)) as d:
        d.write(np.ones((1, 1), "float32"), 1)
    g = str(tmp_path / "g.tif")
    assert zs.main(["stats", g, zones(tmp_path / "z2.gpkg"), "--zone-id", "zid", "--provenance",
                    index_prov(tmp_path, g, "g.json"), "--min-valid-pixels", "1", "--out", str(tmp_path / "g.csv")]) == 1
