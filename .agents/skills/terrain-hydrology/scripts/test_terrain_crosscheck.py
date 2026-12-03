"""uvx --with numpy --with rasterio --with pyproj --with shapely --with geopandas --with pyogrio --with pandas --with pytest pytest -q -s test_terrain_crosscheck.py"""

# terrain.py against independent implementations: gdaldem (a separate GDAL install, run as a program) for slope in
# degrees and percent and for aspect, a zonal count of cell centres written with shapely here, and numpy.histogram
# for hypsometry. With GEOAI_REALDATA=1: AW3D30 (JAXA, a geographic DSM) over Hakone with MLIT's municipalities (N03).

import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).parent))
import terrain as tr  # noqa: E402
from test_terrain import UTM, X0, Y0, dem, read, zones  # noqa: E402

GDALDEM = shutil.which("gdaldem")
needs_gdaldem = pytest.mark.skipif(GDALDEM is None, reason="gdaldem is not installed")


def rough(n=60, seed=0):
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 1, (n, n)).cumsum(0).cumsum(1)
    return 800 + 4 * (z - z.mean())


def gdaldem(args):
    env = {k: v for k, v in os.environ.items()}
    subprocess.run([GDALDEM, *map(str, args)], check=True, capture_output=True, env=env)
    v = subprocess.run([GDALDEM, "--version"], capture_output=True, text=True).stdout.strip()
    return v


@needs_gdaldem
@pytest.mark.parametrize("unit", ["degree", "percent"])
def test_slope_against_gdaldem(tmp_path, unit):
    z = rough()
    z[30, 30] = -9999
    p = dem(tmp_path / "d.tif", z)
    assert tr.main(["slope", p, "--unit", unit, "--z-unit", "m", "--out", str(tmp_path / "ours.tif")]) == 0
    ver = gdaldem(["slope", p, tmp_path / "g.tif", *(["-p"] if unit == "percent" else [])])
    ours, _ = read(tmp_path / "ours.tif")
    with rasterio.open(tmp_path / "g.tif") as g:
        theirs = g.read(1, masked=True).filled(np.nan)
    both = np.isfinite(ours) & np.isfinite(theirs)
    print(ver, unit, "cells compared", int(both.sum()), "max |diff|", float(np.abs(ours - theirs)[both].max()))
    assert np.array_equal(np.isfinite(ours), np.isfinite(theirs))      # the same edge and NoData cells
    assert np.allclose(ours[both], theirs[both], rtol=1e-4, atol=1e-3)       # gdaldem computes in float32


@needs_gdaldem
def test_aspect_against_gdaldem(tmp_path):
    p = dem(tmp_path / "d.tif", rough(seed=1))
    assert tr.main(["aspect", p, "--z-unit", "m", "--out", str(tmp_path / "ours.tif")]) == 0
    gdaldem(["aspect", p, tmp_path / "g.tif"])
    ours, _ = read(tmp_path / "ours.tif")
    with rasterio.open(tmp_path / "g.tif") as g:
        theirs = g.read(1, masked=True).filled(np.nan)
    both = np.isfinite(ours) & np.isfinite(theirs) & (ours >= 0)
    d = np.abs((ours[both] - theirs[both] + 180) % 360 - 180)
    print("aspect max |diff| degrees", float(d.max()))
    assert both.sum() > 3000 and d.max() < 0.02                        # float32 in gdaldem, nearly flat cells


@needs_gdaldem
def test_steep_share_against_cell_centres_and_gdaldem(tmp_path):
    p = dem(tmp_path / "d.tif", rough(seed=2))
    polys = {"a": box(X0 + 33, Y0 - 407, X0 + 288, Y0 - 61), "b": box(X0 + 251, Y0 - 591, X0 + 556, Y0 - 301)}
    zz = zones(tmp_path, polys)
    assert tr.main(["zonal", p, zz, "--zone-id", "zid", "--z-unit", "m", "--threshold", "30", "--threshold-unit",
                    "degree", "--comparison", "gt", "--out", str(tmp_path / "z.csv")]) == 0
    ours = pd.read_csv(tmp_path / "z.csv").set_index("zid")
    gdaldem(["slope", p, tmp_path / "g.tif"])
    with rasterio.open(tmp_path / "g.tif") as g:
        s = g.read(1, masked=True).filled(np.nan)
        t = g.transform
    for k, poly in polys.items():
        cells = [(r, c) for r in range(s.shape[0]) for c in range(s.shape[1])
                 if poly.contains(Point(*(t @ (c + 0.5, r + 0.5))))]
        vals = np.array([s[r, c] for r, c in cells])
        vals = vals[np.isfinite(vals)]
        assert ours.loc[k, "cells_in_zone"] == len(cells)
        assert ours.loc[k, "pct_steep"] == pytest.approx(100 * (vals > 30).mean(), abs=1e-9)


def test_the_pixel_centre_rule_on_a_boundary_is_gdal_s():
    # GDAL rasterize (all_touched false): a centre exactly on the left edge is out; on the right, top and bottom
    # edges it is in (measured with rasterio 1.5.2 and GDAL 3.12.2). Zones that share an edge on cell centres can both
    # claim or both miss those cells.
    from rasterio.features import geometry_mask
    from rasterio.transform import from_origin
    m = geometry_mask([box(5, 55, 35, 95)], out_shape=(6, 5), transform=from_origin(0, 100, 10, 10), invert=True,
                      all_touched=False)
    assert m.astype(int).tolist() == [[0, 1, 1, 1, 0]] * 5 + [[0] * 5]


def test_hypsometry_against_numpy_histogram(tmp_path):
    z = rough(seed=3)
    p = dem(tmp_path / "d.tif", z)
    assert tr.main(["hypsometry", p, "--z-unit", "m", "--band-width", "50", "--out", str(tmp_path / "h.csv")]) == 0
    h = pd.read_csv(tmp_path / "h.csv")
    edges = np.arange(h["band_min_m"].min(), h["band_max_m"].max() + 1, 50)
    counts, _ = np.histogram(z.astype("float32").astype(float), bins=edges)
    assert h["cells"].tolist() == counts.tolist()


# Real data

REAL = os.environ.get("GEOAI_REALDATA") == "1"
AW3D30 = ("https://s3.ap-northeast-1.wasabisys.com/je-pds/cog/v1/JAXA.EORC_ALOS.PRISM_AW3D30.v4.1_global/2024-04/3/"
          "{band}/{tile}-DSM.tiff")
N03 = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2024/N03-20240101_14_GML.zip"
HAKONE = (138.95, 35.10, 139.25, 35.32)      # Hakone, Yugawara, Manazuru and the south of Odawara
TOWNS = {"14382": "箱根町", "14383": "真鶴町", "14384": "湯河原町"}


def aw3d30_window(bounds, path):
    from rasterio.merge import merge
    urls = [AW3D30.format(band=f"E{lo:03d}.00-E{lo + 1:03d}.00", tile=f"E{lo:03d}.00-N{la:02d}.00-E{lo + 1:03d}.00"
                          f"-N{la + 1:02d}.00") for lo in (138, 139) for la in (35,)]
    a, t = merge([rasterio.open(u) for u in urls], bounds=bounds)
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[2], height=a.shape[1], count=1, dtype="float32",
                       crs="EPSG:4326", transform=t, nodata=-9999) as d:
        d.write(a[0].astype("float32"), 1)
    return str(path)


@pytest.mark.skipif(not REAL, reason="reads AW3D30 from JAXA Earth and MLIT N03; set GEOAI_REALDATA=1")
def test_real_hakone_steep_share_and_the_geographic_trap(tmp_path):
    import geopandas as gpd
    raw = aw3d30_window(HAKONE, tmp_path / "aw3d30_ll.tif")
    with urllib.request.urlopen(N03, timeout=120) as r:
        zipfile.ZipFile(io.BytesIO(r.read())).extractall(tmp_path / "n03")
    n03 = gpd.read_file(next((tmp_path / "n03").rglob("*.geojson")))
    towns = n03[n03["N03_007"].isin(list(TOWNS))].dissolve("N03_007", as_index=False)
    towns.to_file(tmp_path / "towns.gpkg")
    assert tr.main(["diagnose", raw, "--z-unit", "m", "--out", str(tmp_path / "diag.json")]) == 0
    diag = json.loads((tmp_path / "diag.json").read_text(encoding="utf-8"))
    assert tr.main(["slope", raw, "--unit", "degree", "--z-unit", "m", "--out", str(tmp_path / "s.tif")]) == 1
    res = {}
    for how in ("bilinear", "nearest"):
        utm = tmp_path / f"utm_{how}.tif"
        assert tr.main(["prepare", raw, "--dst-crs", UTM, "--resolution", "30", "--resampling", how, "--out",
                        str(utm)]) == 0
        out = tmp_path / f"steep_{how}.csv"
        assert tr.main(["zonal", str(utm), str(tmp_path / "towns.gpkg"), "--zone-id", "N03_007", "--z-unit", "m",
                        "--threshold", "30", "--threshold-unit", "degree", "--comparison", "gt", "--out",
                        str(out)]) == 0
        res[how] = pd.read_csv(out, dtype={"N03_007": str}).set_index("N03_007")
    # the trap: the same DEM with degrees taken as metres (what a script reading the geotransform as metres does)
    z, valid, prof, crs, t = tr.read_dem(raw)
    gx, gy, _ = tr.horn(z, valid, abs(t.a), abs(t.e))
    naive = np.degrees(np.arctan(np.hypot(gx, gy)))
    assert tr.main(["zonal", str(tmp_path / "utm_bilinear.tif"), str(tmp_path / "towns.gpkg"), "--zone-id", "N03_007",
                    "--z-unit", "m", "--threshold", "30", "--threshold-unit", "percent", "--comparison", "gt",
                    "--out", str(tmp_path / "steep_pct.csv")]) == 0
    pct30 = pd.read_csv(tmp_path / "steep_pct.csv", dtype={"N03_007": str}).set_index("N03_007")
    assert tr.main(["hypsometry", str(tmp_path / "utm_bilinear.tif"), "--z-unit", "m", "--band-width", "100",
                    "--zones", str(tmp_path / "towns.gpkg"), "--zone-id", "N03_007", "--out",
                    str(tmp_path / "hyps.csv")]) == 0
    hyps = pd.read_csv(tmp_path / "hyps.csv", dtype={"N03_007": str})
    summary = {"diagnose": {k: diag[k] for k in ("crs", "pixel_size_m", "elevation_m", "degree_as_metre_factor")},
               "pct_steep_30deg_bilinear": res["bilinear"]["pct_steep"].round(2).to_dict(),
               "pct_steep_30deg_nearest": res["nearest"]["pct_steep"].round(2).to_dict(),
               "pct_steep_30percent": pct30["pct_steep"].round(2).to_dict(),
               "naive_degrees_as_metres_pct_over_30": round(float((naive[np.isfinite(naive)] > 30).mean() * 100), 2),
               "naive_median_slope": round(float(np.nanmedian(naive)), 2),
               "hakone_bands": len(hyps[hyps["N03_007"] == "14382"])}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    assert diag["crs"]["kind"] == "geographic" and diag["degree_as_metre_factor"] > 1e5
    assert np.nanmedian(naive) > 85                           # degrees as metres: nearly vertical everywhere
    for k in TOWNS:
        assert 0 < res["bilinear"].loc[k, "pct_steep"] < 60
        assert pct30.loc[k, "pct_steep"] > res["bilinear"].loc[k, "pct_steep"]
    g = hyps.groupby("N03_007")["pct_area"].sum()
    assert np.allclose(g.to_numpy(), 100.0)
