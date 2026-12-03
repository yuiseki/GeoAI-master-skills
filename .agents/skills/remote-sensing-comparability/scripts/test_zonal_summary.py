"""uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_zonal_summary.py"""

# Known answers for zonal_summary.py: class areas by zone and index statistics with a minimum of valid pixels.

import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).parent))
import zonal_summary as zs  # noqa: E402

X0, Y0, CRS = 300000.0, 4100000.0, "EPSG:32612"


def tif(path, a, dtype="float32", nodata=np.nan):
    a = np.asarray(a)
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1, dtype=dtype, crs=CRS,
                       transform=from_origin(X0, Y0, 20, 20), nodata=nodata) as d:
        d.write(a.astype(dtype), 1)
    return str(path)


def zones(path):
    gpd.GeoDataFrame({"zid": ["a", "b", "tiny"]}, geometry=[box(X0, Y0 - 40, X0 + 40, Y0), box(X0 + 40, Y0 - 40,
                                                                                              X0 + 80, Y0),
                                                          box(X0 + 1, Y0 - 9, X0 + 9, Y0 - 1)], crs=CRS).to_file(path)
    return str(path)


def test_class_areas_by_zone(tmp_path):
    cl = tif(tmp_path / "c.tif", [[7, 7, 3, 0], [6, 255, 3, 3]], dtype="uint8", nodata=None)
    leg = tmp_path / "legend.csv"
    pd.DataFrame({"code": [3, 6, 7, 0, 255], "name": ["unburned", "moderate_high", "high", "unclassified",
                                                      "nodata"]}).to_csv(leg, index=False)
    out = tmp_path / "a.csv"
    assert zs.main(["classes", cl, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--legend", str(leg),
                    "--area-unit", "acre", "--out", str(out)]) == 0
    t = pd.read_csv(out)
    a = t[t["zid"] == "a"].set_index("class")
    assert a.loc["high", "pixels"] == 2 and a.loc["nodata", "pixels"] == 1 and a["pixels"].sum() == 4
    assert a.loc["high", "area"] == pytest.approx(800 / 4046.8564224)
    assert (t[t["zid"] == "tiny"]["status"] == "no_pixel_centre").all()
    assert t[t["zid"] == "b"].set_index("class").loc["unburned", "pixels"] == 3


def test_index_statistics_need_enough_valid_pixels(tmp_path):
    v = tif(tmp_path / "v.tif", [[0.2, 0.4, 0.1, np.nan], [0.6, np.nan, np.nan, np.nan]])
    out = tmp_path / "s.csv"
    assert zs.main(["stats", v, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--min-valid-pixels", "3", "--out",
                    str(out)]) == 0
    t = pd.read_csv(out).set_index("zid")
    assert t.loc["a", "valid_pixels"] == 3 and t.loc["a", "mean"] == pytest.approx(0.4)
    assert t.loc["a", "median"] == pytest.approx(0.4)
    assert t.loc["b", "valid_pixels"] == 1 and np.isnan(t.loc["b", "mean"]) and t.loc["b", "status"] == \
        "too_few_valid_pixels"
    assert t.loc["tiny", "status"] == "no_pixel_centre"
    rep = json.loads(Path(str(out) + ".report.json").read_text(encoding="utf-8"))
    assert rep["rule"]["min_valid_pixels"] == 3


def test_the_minimum_has_no_default_and_geographic_rasters_stop(tmp_path):
    v = tif(tmp_path / "v.tif", [[0.2]])
    with pytest.raises(SystemExit):
        zs.main(["stats", v, zones(tmp_path / "z.gpkg"), "--zone-id", "zid", "--out", str(tmp_path / "x.csv")])
    with rasterio.open(tmp_path / "g.tif", "w", driver="GTiff", width=1, height=1, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(139, 35, 0.001, 0.001)) as d:
        d.write(np.ones((1, 1), "float32"), 1)
    assert zs.main(["stats", str(tmp_path / "g.tif"), zones(tmp_path / "z2.gpkg"), "--zone-id", "zid",
                    "--min-valid-pixels", "1", "--out", str(tmp_path / "g.csv")]) == 1
