"""uvx --with numpy --with rasterio --with pyproj --with geopandas --with pyogrio --with shapely --with pandas --with pytest pytest -q test_land_cover_transition.py"""

# Known answers for land_cover_transition.py: transition matrices, groups of classes, NoData on either side, zones,
# areas, and the refusals (another grid, a float raster, codes outside the scheme, another scheme or version).

import json
import math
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
import land_cover_transition as lct  # noqa: E402

UTM = "EPSG:32654"
X0, Y0 = 500000.0, 3900000.0


def tif(path, a, dtype="uint8", nodata=0, crs=UTM, res=30.0, x0=X0, y0=Y0):
    a = np.asarray(a)
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1, dtype=dtype,
                       crs=crs, transform=from_origin(x0, y0, res, res), nodata=nodata) as d:
        d.write(a.astype(dtype), 1)
    return str(path)


SCHEME = {"name": "toy", "version": "1", "classes": {"11": "water", "21": "developed open", "22": "developed low",
                                                     "41": "deciduous", "42": "evergreen", "81": "pasture"}}


def scheme(path, **kw):
    s = json.loads(json.dumps(SCHEME))
    s.update(kw)
    Path(path).write_text(json.dumps(s), encoding="utf-8")
    return str(path)


BEFORE = [[41, 41, 42, 11],
          [42, 41, 81, 11],
          [21, 0, 81, 22]]
AFTER = [[21, 41, 22, 11],
         [42, 0, 81, 11],
         [21, 22, 21, 22]]


@pytest.fixture
def pair(tmp_path):
    return (tif(tmp_path / "b.tif", BEFORE), tif(tmp_path / "a.tif", AFTER), scheme(tmp_path / "s.json"))


def run(tmp, args, name="t"):
    out = tmp / name
    code = lct.main([*map(str, args), "--out-dir", str(out)])
    rep = json.loads((out / "transition.json").read_text(encoding="utf-8")) if (out / "transition.json").exists() \
        else None
    return code, out, rep


def test_the_matrix_and_its_margins(tmp_path, pair):
    b, a, s = pair
    code, out, rep = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2"])
    assert code == 0
    m = pd.read_csv(out / "matrix_pixels.csv", index_col=0)
    m.index, m.columns = m.index.astype(str), m.columns.astype(str)
    assert m.loc["41", "21"] == 1 and m.loc["41", "41"] == 1 and m.loc["42", "22"] == 1 and m.loc["42", "42"] == 1
    assert m.loc["81", "81"] == 1 and m.loc["81", "21"] == 1 and m.loc["11", "11"] == 2 and m.loc["22", "22"] == 1
    assert m.loc["21", "21"] == 1 and int(m.values.sum()) == 10
    p = rep["pixels"]
    assert (p["total"], p["valid_both"], p["nodata_before_only"], p["nodata_after_only"], p["nodata_both"]) == \
        (12, 10, 1, 1, 0)
    assert p["total"] == p["valid_both"] + p["nodata_before_only"] + p["nodata_after_only"] + p["nodata_both"]
    # the margins are the class counts of each date over the pixels valid in both
    assert rep["margins"]["before"]["41"] == 2 and rep["margins"]["after"]["21"] == 3
    long = pd.read_csv(out / "transitions.csv")
    assert long["pixels"].sum() == 10 and long["area"].sum() == pytest.approx(10 * 900)


def test_groups_of_classes(tmp_path, pair):
    b, a, s = pair
    code, out, rep = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "ha",
                                    "--group", "forest=41,42", "--group", "developed=21,22",
                                    "--from-group", "forest", "--to-group", "developed"])
    assert code == 0
    g = rep["selected"]
    assert g["pixels"] == 2 and g["area"] == pytest.approx(2 * 900 / 1e4) and g["area_unit"] == "ha"
    gm = pd.read_csv(out / "matrix_groups_pixels.csv", index_col=0)
    assert gm.loc["forest", "developed"] == 2 and gm.loc["forest", "forest"] == 2


def test_overlapping_groups_and_unknown_classes_in_groups_stop(tmp_path, pair):
    b, a, s = pair
    code, _, _ = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--group",
                                "forest=41,42", "--group", "green=42,81"], "o")
    assert code == 1
    code, _, _ = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--group",
                                "forest=41,43"], "u")
    assert code == 1


def test_zones_by_pixel_centre(tmp_path, pair):
    b, a, s = pair
    z = tmp_path / "z.gpkg"
    gpd.GeoDataFrame({"zid": ["west", "east"]}, geometry=[box(X0, Y0 - 90, X0 + 60, Y0), box(X0 + 60, Y0 - 90,
                                                                                            X0 + 120, Y0)],
                     crs=UTM).to_file(z)
    code, out, rep = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--zones",
                                    z, "--zone-id", "zid"])
    long = pd.read_csv(out / "transitions.csv")
    w = long[long["zid"] == "west"]
    assert code == 0 and int(w["pixels"].sum()) == 4 and int(long[long["zid"] == "east"]["pixels"].sum()) == 6
    assert rep["zones"]["west"]["nodata_before"] == 1 and rep["zones"]["west"]["nodata_after"] == 1


def test_another_grid_stops(tmp_path, pair):
    b, _, s = pair
    shifted = tif(tmp_path / "x.tif", AFTER, x0=X0 + 15)
    code, _, rep = run(tmp_path, [b, shifted, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2"])
    assert code == 1 and "grid" in " ".join(rep["errors"])
    coarse = tif(tmp_path / "c.tif", AFTER, res=60.0)
    code, _, rep = run(tmp_path, [b, coarse, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2"], "c")
    assert code == 1 and "grid" in " ".join(rep["errors"])


def test_an_interpolated_raster_stops(tmp_path, pair):
    b, _, s = pair
    f = tif(tmp_path / "f.tif", np.array(AFTER, float) + 0.5, dtype="float32")
    code, _, rep = run(tmp_path, [b, f, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2"])
    assert code == 1 and "integer" in " ".join(rep["errors"])
    odd = np.array(AFTER)
    odd[0, 0] = 31                                               # a code between classes: averaged, not classified
    o = tif(tmp_path / "o.tif", odd)
    code, _, rep = run(tmp_path, [b, o, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2"], "o")
    assert code == 1 and "31" in " ".join(rep["errors"])


def test_another_scheme_or_version_needs_a_crosswalk_or_a_rationale(tmp_path, pair):
    b, a, s = pair
    s2 = scheme(tmp_path / "s2.json", version="2")
    code, _, rep = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s2, "--area-unit", "m2"])
    assert code == 1 and "version" in " ".join(rep["errors"])
    code, _, rep = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s2, "--area-unit", "m2",
                                  "--same-classes-rationale", "test: the producer states the legend is unchanged"],
                       "r")
    assert code == 0 and rep["schemes"]["rationale"].startswith("test")
    other = scheme(tmp_path / "s3.json", name="another", classes={"1": "forest", "2": "built", "3": "water",
                                                                  "4": "other"})
    a3 = tif(tmp_path / "a3.tif", [[2, 1, 2, 3], [1, 0, 4, 3], [2, 2, 2, 2]])
    code, _, rep = run(tmp_path, [b, a3, "--before-scheme", s, "--after-scheme", other, "--area-unit", "m2"], "x")
    assert code == 1 and "crosswalk" in " ".join(rep["errors"])
    cw = tmp_path / "cw.csv"
    pd.DataFrame({"side": ["before"] * 6 + ["after"] * 4,
                  "code": [11, 21, 22, 41, 42, 81, 1, 2, 3, 4],
                  "common": ["water", "built", "built", "forest", "forest", "other", "forest", "built", "water",
                             "other"]}).to_csv(cw, index=False)
    code, out, rep = run(tmp_path, [b, a3, "--before-scheme", s, "--after-scheme", other, "--area-unit", "m2",
                                    "--crosswalk", cw], "cw")
    assert code == 0
    m = pd.read_csv(out / "matrix_pixels.csv", index_col=0)
    assert m.loc["forest", "built"] == 2 and m.loc["forest", "forest"] == 2 and int(m.values.sum()) == 10


@pytest.mark.parametrize("unit, m2", [("km2", 1e6), ("acre", 4046.8564224), ("us_survey_acre", 4046.872609874252)])
def test_area_units(tmp_path, pair, unit, m2):
    b, a, s = pair
    _, out, _ = run(tmp_path, [b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", unit], unit)
    long = pd.read_csv(out / "transitions.csv")
    assert long["area"].sum() == pytest.approx(9000 / m2)


def test_geographic_cells_have_their_ellipsoidal_area(tmp_path):
    a = np.full((3, 2), 41)
    b = tif(tmp_path / "b.tif", a, crs="EPSG:4326", res=0.01, x0=139.0, y0=60.03)
    s = scheme(tmp_path / "s.json")
    code, out, rep = run(tmp_path, [b, b, "--before-scheme", s, "--after-scheme", s, "--area-unit", "km2"])
    from pyproj import Geod
    g = Geod(ellps="WGS84")
    want = sum(2 * abs(g.polygon_area_perimeter([139.0, 139.01, 139.01, 139.0], [la - 0.01, la - 0.01, la, la])[0])
               for la in (60.03, 60.02, 60.01)) / 1e6
    assert code == 0 and rep["area"]["method"] == "ellipsoidal (per row)"
    assert pd.read_csv(out / "transitions.csv")["area"].sum() == pytest.approx(want, rel=1e-9)
    assert want < 6 * 1.112 * 1.112 * math.cos(math.radians(60)) * 1.01


def test_existing_output_directory_is_refused(tmp_path, pair):
    b, a, s = pair
    (tmp_path / "t").mkdir()
    code = lct.main([b, a, "--before-scheme", s, "--after-scheme", s, "--area-unit", "m2", "--out-dir",
                     str(tmp_path / "t")])
    assert code == 1
