"""The analysis AOI, the fetch extent, SITE, CTRL and the registration exclusion on the 10 m grid of 54SVE.

    env -u GDAL_DATA -u PROJ_LIB -u PROJ_DATA uvx --with numpy --with scipy --with rasterio --with shapely \
        --with pyproj --with geopandas --with pyogrio python scripts/rs12/r12_zones.py

Rules (rs12_analysis_spec.json "aoi_analysis", "zones"):
- analysis AOI: 3,200 m square centred on the centroid of labels/site.geojson (EPSG:32654), snapped outward to the
  10 m pixel edges of the tile; the fetch extent: the AOI plus 200 m, snapped outward to the 20 m edges (so the 20 m
  SCL nests in the 10 m grid);
- SITE: pixel centre inside the outline;
- CTRL: WorldCover 2021 v200 class 50 (nearest onto the grid, as scripts/02_grid.py), label 0 of the zoom 16 tile of
  the pixel centre (NA and unlabelled tiles excluded), within 1,500 m of the outline's centroid and at least 100 m
  from the SITE pixels (distance transform x 10 m, as scripts/02_grid.py);
- registration exclusion: pixel centre inside the outline buffered by 200 m, or in a tile labelled 1, 2, NA or not
  labelled, or WorldCover class 80.
Writes ART/zones/{site,ctrl,registration_exclude,worldcover}.tif (uint8 on the fetch grid), outputs/rs12/
aoi_analysis.geojson, outputs/rs12/zones.gpkg (SITE outline and CTRL as pixel squares, for zonal_summary.py) and
outputs/rs12/zones.json.
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
import shapely
from pyproj import Transformer
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common12 as c  # noqa: E402
from rank import tile_xy  # noqa: E402  the old study's tile function

UTM = "EPSG:32654"


def snap(v, origin, step, up):
    k = (v - origin) / step
    return origin + step * (np.ceil(k) if up else np.floor(k))


def tile_origin():
    """The x, y origin of the 54SVE tile grid from the header of one B04 asset (no pixel read)."""
    items = list(csv.DictReader(open(c.OUT / "items.csv", encoding="utf-8")))
    first = next(r for r in items if r["collection"].startswith("planetary") and r["mgrs_tile"] == "54SVE")
    page = json.loads((c.ART / "stac" / "planetary-computer__sentinel-2-l2a__SPB_after.json").read_text(
        encoding="utf-8"))
    feats = {f["id"]: f for p in page["pages"] for f in p["features"]}
    it = feats.get(first["item_id"]) or next(iter(feats.values()))
    tok = json.loads(c.http("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a"))["token"]
    with rasterio.open(it["assets"]["B04"]["href"] + "?" + tok) as d:
        t = d.transform
        assert d.crs.to_string() == UTM and t.a == 10 and t.e == -10
        return t.c, t.f, it["id"]


def worldcover(bounds_utm, grid_t, shape):
    feats, _ = c.stac_search("https://planetarycomputer.microsoft.com/api/stac/v1/search", {
        "collections": ["esa-worldcover"], "intersects": {"type": "Point", "coordinates": [140.1949, 35.6188]},
        "datetime": "2021-01-01T00:00:00Z/2021-12-31T23:59:59Z"})
    it = [f for f in feats if f["properties"].get("esa_worldcover:product_version", "").startswith("2")
          or "2021" in f["id"]]
    it = it[0]
    tok = json.loads(c.http("https://planetarycomputer.microsoft.com/api/sas/v1/token/esa-worldcover"))["token"]
    t = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True)
    xs, ys = t.transform([bounds_utm[0], bounds_utm[2], bounds_utm[0], bounds_utm[2]],
                         [bounds_utm[1], bounds_utm[1], bounds_utm[3], bounds_utm[3]])
    out = np.zeros(shape, np.uint8)
    with rasterio.open(it["assets"]["map"]["href"] + "?" + tok) as src:
        from rasterio.windows import from_bounds
        w = from_bounds(min(xs) - 0.002, min(ys) - 0.002, max(xs) + 0.002, max(ys) + 0.002, transform=src.transform)
        w = w.round_offsets().round_lengths()
        a = src.read(1, window=w)
        reproject(a, out, src_transform=src.window_transform(w), src_crs=src.crs, dst_transform=grid_t, dst_crs=UTM,
                  resampling=Resampling.nearest)
    return out, {"item": it["id"], "collection": "esa-worldcover",
                 "version": it["properties"].get("esa_worldcover:product_version")}


def main():
    s = c.spec()
    x0, y0, ref_item = tile_origin()
    fc = json.loads((c.PROJECT / "labels/site.geojson").read_text(encoding="utf-8"))
    ring = fc["features"][0]["geometry"]["coordinates"][0]
    tr = Transformer.from_crs("EPSG:4326", UTM, always_xy=True)
    poly = shapely.Polygon(list(zip(*tr.transform([p[0] for p in ring], [p[1] for p in ring]))))
    cx, cy = poly.centroid.x, poly.centroid.y
    half = 1600.0
    aoi = (snap(cx - half, x0, 10, False), snap(cy - half, y0, 10, False), snap(cx + half, x0, 10, True),
           snap(cy + half, y0, 10, True))
    box = (snap(aoi[0] - 200, x0, 20, False), snap(aoi[1] - 200, y0, 20, False), snap(aoi[2] + 200, x0, 20, True),
           snap(aoi[3] + 200, y0, 20, True))
    width, height = int(round((box[2] - box[0]) / 10)), int(round((box[3] - box[1]) / 10))
    gt = Affine(10, 0, box[0], 0, -10, box[3])
    rr, cc = np.mgrid[0:height, 0:width]
    x, y = box[0] + (cc + 0.5) * 10, box[3] - (rr + 0.5) * 10
    lon, lat = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True).transform(x, y)
    tx, ty = tile_xy(lon, lat, 16)
    labels = {(int(r["tile_x"]), int(r["tile_y"])): r["label"] for r in csv.DictReader(
        open(c.PROJECT / "labels/labels.csv", encoding="utf-8"))}
    lab = np.vectorize(lambda a, b: labels.get((a, b), "none"))(tx, ty)
    wc, wc_rec = worldcover(box, gt, (height, width))
    site = shapely.contains_xy(poly, x, y)
    in_aoi = (x > aoi[0]) & (x < aoi[2]) & (y > aoi[1]) & (y < aoi[3])
    dist_site = ndimage.distance_transform_edt(~site) * 10.0
    dist_centroid = np.hypot(x - cx, y - cy)
    z = s["zones"]["CTRL"]
    ctrl = (wc == 50) & (lab == "0") & (dist_centroid <= z["max_distance_from_site_centroid_m"]) & \
        (dist_site >= z["min_distance_from_site_outline_m"]) & in_aoi
    e = s["zones"]["registration_exclusion"]
    excl = shapely.contains_xy(poly.buffer(e["site_buffer_m"]), x, y) | np.isin(lab, ["1", "2", "NA", "none"]) | \
        np.isin(wc, e["worldcover_classes_excluded"])
    zdir = c.ART / "zones"
    zdir.mkdir(parents=True, exist_ok=True)
    prof = {"driver": "GTiff", "width": width, "height": height, "count": 1, "dtype": "uint8", "crs": UTM,
            "transform": gt, "compress": "deflate"}
    files = {}
    for name, arr in (("site", site), ("ctrl", ctrl), ("registration_exclude", excl), ("worldcover", wc)):
        p = zdir / f"{name}.tif"
        with rasterio.open(p, "w", **prof) as d:
            d.write(arr.astype(np.uint8), 1)
        files[name] = {"path": str(p), "sha256": c.sha256(p)}
    ring_aoi = [[aoi[0], aoi[1]], [aoi[2], aoi[1]], [aoi[2], aoi[3]], [aoi[0], aoi[3]], [aoi[0], aoi[1]]]
    c.OUT.mkdir(parents=True, exist_ok=True)
    (c.OUT / "aoi_analysis.geojson").write_text(json.dumps({"type": "FeatureCollection", "crs": {"type": "name",
        "properties": {"name": "urn:ogc:def:crs:EPSG::32654"}}, "features": [{"type": "Feature", "properties": {
            "name": "RS-12 analysis AOI"}, "geometry": {"type": "Polygon", "coordinates": [ring_aoi]}}]}),
        encoding="utf-8")
    import geopandas as gpd
    sq = [shapely.box(box[0] + j * 10, box[3] - (i + 1) * 10, box[0] + (j + 1) * 10, box[3] - i * 10)
          for i, j in zip(*np.nonzero(ctrl))]
    gpd.GeoDataFrame({"zone": ["SITE", "CTRL"]}, geometry=[poly, shapely.union_all(sq)], crs=UTM).to_file(
        c.OUT / "zones.gpkg")
    rec = {"tile_origin": [x0, y0], "origin_from_item": ref_item, "site_centroid": [cx, cy],
           "aoi_bounds": list(map(float, aoi)), "aoi_size_m": [aoi[2] - aoi[0], aoi[3] - aoi[1]],
           "fetch_bounds": list(map(float, box)), "grid": {"crs": UTM, "transform": list(gt)[:6], "width": width,
                                                           "height": height},
           "pixels": {"site": int(site.sum()), "site_in_aoi": int((site & in_aoi).sum()), "ctrl": int(ctrl.sum()),
                      "aoi": int(in_aoi.sum()), "registration_excluded_in_aoi": int((excl & in_aoi).sum()),
                      "registration_usable_in_aoi": int((~excl & in_aoi).sum())},
           "ctrl_enough": int(ctrl.sum()) >= z["min_pixels"], "worldcover": wc_rec,
           "labels_in_aoi": {k: int(((lab == k) & in_aoi).sum()) for k in ("0", "1", "2", "NA", "none")},
           "files": files, "aoi_geojson": {"path": str(c.OUT / "aoi_analysis.geojson"),
                                           "sha256": c.sha256(c.OUT / "aoi_analysis.geojson")},
           "zones_gpkg": {"path": str(c.OUT / "zones.gpkg"), "sha256": c.sha256(c.OUT / "zones.gpkg")},
           "rules": s["zones"]}
    c.write_json(c.OUT / "zones.json", rec)
    print(json.dumps({k: rec[k] for k in ("aoi_size_m", "pixels", "ctrl_enough", "labels_in_aoi", "worldcover")},
                     indent=1))


if __name__ == "__main__":
    main()
