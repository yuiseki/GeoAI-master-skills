"""uvx --with numpy --with duckdb --with shapely --with matplotlib --with pytest pytest test_context_map.py"""

import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely
from context_map import (
    areas_containing,
    aspect,
    check_context_crs,
    fill_polygons,
    polygon_path,
    fit_grid,
    label_areas,
    text_overlaps,
)

STEP = 2 / 225


def _centres(cells, lon0=143.0, lat0=46.0):
    rows = np.array([r for r, _ in cells])
    cols = np.array([c for _, c in cells])
    return rows, cols, lon0 + (cols + 0.5) * STEP, lat0 - (rows + 0.5) * STEP


def test_geographic_maps_are_stretched_by_latitude_and_projected_maps_are_not():
    assert aspect("EPSG:4326", 43, 44) == pytest.approx(1 / math.cos(math.radians(43.5)))
    assert aspect("OGC:CRS84", -10, 10) == pytest.approx(1.0)
    assert aspect("EPSG:6668", 35, 36) == pytest.approx(1 / math.cos(math.radians(35.5)))
    assert aspect("EPSG:6677", 0, 100000) == 1.0


def test_grid_is_recovered_from_centres_and_squares_tile_without_gaps():
    rows, cols, x, y = _centres([(1, 1), (3, 4), (2, 7)])
    grid = fit_grid(rows, cols, x, y)
    assert grid["step"] == pytest.approx(STEP)
    sq = grid["squares"]
    assert sq[0].bounds == pytest.approx((143 + STEP, 46 - 2 * STEP, 143 + 2 * STEP, 46 - STEP))
    assert all(s.area == pytest.approx(STEP ** 2) for s in sq)
    one_row = fit_grid(*_centres([(1, 1), (1, 2)]))
    assert not one_row["square_checked"]
    a = one_row["squares"]
    assert a[0].touches(a[1]) and a[0].intersection(a[1]).length == pytest.approx(STEP)


def test_grid_stops_when_a_centre_is_off_the_grid_or_cells_are_not_square():
    rows, cols, x, y = _centres([(1, 1), (2, 2), (3, 5)])
    x[1] += STEP / 10
    with pytest.raises(ValueError, match="off the grid"):
        fit_grid(rows, cols, x, y)
    rows, cols, x, y = _centres([(1, 1), (2, 2), (3, 5)])
    with pytest.raises(ValueError, match="square"):
        fit_grid(rows, cols, x, 46 - (rows + 0.5) * STEP * 2)


def test_context_layer_in_another_crs_stops_unless_the_difference_is_declared():
    check_context_crs("EPSG:4326", "EPSG:4326", None)
    with pytest.raises(SystemExit, match="EPSG:4612"):
        check_context_crs("EPSG:4326", "EPSG:4612", None)
    assert "1 m" in check_context_crs("EPSG:4326", "EPSG:4612", "JGD2000 and WGS84 differ by about 1 m")


def test_every_area_holding_a_point_is_named_because_boundaries_overlap():
    areas = [("A", shapely.box(0, 0, 1, 1)), ("B", shapely.box(1, 0, 2, 1)), ("C", shapely.box(5, 5, 6, 6))]
    assert areas_containing(shapely.Point(0.5, 0.5), areas) == "A"
    assert areas_containing(shapely.Point(1.0, 0.5), areas) == "A/B"
    assert areas_containing(shapely.Point(3, 3), areas) == ""


def _ax():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(4, 4))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    return fig, ax


def test_only_areas_large_enough_and_inside_the_view_get_a_name():
    fig, ax = _ax()
    areas = [("big", shapely.box(1, 1, 6, 6)), ("tiny", shapely.box(7, 7, 7.1, 7.1)),
             ("outside", shapely.box(20, 20, 30, 30))]
    texts = label_areas(ax, areas, (0, 10, 0, 10), min_share=0.01)
    assert [t.get_text() for t in texts] == ["big"]


def test_overlapping_texts_and_a_text_under_the_legend_are_reported():
    from matplotlib.patches import Patch

    fig, ax = _ax()
    a = ax.text(5, 5, "AAAA", fontsize=12)
    b = ax.text(5.2, 5.1, "BBBB", fontsize=12)
    c = ax.text(1, 9, "CCCC", fontsize=12)
    d = ax.text(9.5, 0.5, "DDDD", fontsize=12, ha="right")
    leg = ax.legend(handles=[Patch(label="legend entry")], loc="lower right")
    found = text_overlaps(fig, [a, b, c, d], [leg])
    assert ("AAAA", "BBBB") in found
    assert ("DDDD", "legend") in found
    assert not any("CCCC" in pair for pair in found)



def test_a_text_covering_a_mark_is_reported_with_the_mark_name():
    # a place name over a hotspot circle or a school square hides it, though no two texts overlap
    from matplotlib.patches import Circle

    fig, ax = _ax()
    name = ax.text(5, 5, "笹塚", fontsize=12, ha="center", va="center")
    far = ax.text(1, 9, "CCCC", fontsize=12)
    under = ax.add_patch(Circle((5, 5), 0.2))
    clear = ax.add_patch(Circle((9, 1), 0.2))
    found = text_overlaps(fig, [name, far], marks=[("circle 3", under), ("circle 8", clear)])
    assert found == [("笹塚", "circle 3")]
    assert text_overlaps(fig, [name, far]) == []

def test_cli_turns_cell_centres_into_squares(tmp_path):
    import duckdb

    rows, cols, x, y = _centres([(1, 1), (1, 2), (2, 1)])
    csv = tmp_path / "cells.csv"
    csv.write_text("id,r,c,lon,lat,v\n" + "".join(f"{i},{r},{c},{a},{b},{i * 1.5}\n"
                                                  for i, (r, c, a, b) in enumerate(zip(rows, cols, x, y))))
    out = subprocess.run([sys.executable, str(Path(__file__).with_name("context_map.py")), "squares", str(csv),
                          "--row", "r", "--col", "c", "--x", "lon", "--y", "lat", "--out", str(tmp_path / "sq.parquet")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    con = duckdb.connect()
    con.sql("load spatial")
    got = con.sql(f"select id, v, ST_Area(geometry) from '{tmp_path / 'sq.parquet'}' order by id").fetchall()
    assert [g[0] for g in got] == [0, 1, 2] and got[2][1] == 3.0
    assert all(g[2] == pytest.approx(STEP ** 2) for g in got)


def _grid_csv(path, n_side):
    rows = [(r, c) for r in range(n_side) for c in range(n_side)]
    path.write_text("id,r,c,x,y\n" + "".join(f"{i},{r},{c},{1000 + c * 100 + 50},{2000 + r * 100 + 50}\n"
                                             for i, (r, c) in enumerate(rows)))
    return len(rows)


def test_many_cells_run_in_bounded_memory_and_time(tmp_path):
    # 40,000 cells: all pairs of centres would be 800 million slopes (several GB); the command must finish
    # under its default memory limit, with the step right.
    import duckdb

    n = _grid_csv(tmp_path / "big.csv", 200)
    out = subprocess.run([sys.executable, str(Path(__file__).with_name("context_map.py")), "squares", str(tmp_path / "big.csv"),
                          "--row", "r", "--col", "c", "--x", "x", "--y", "y", "--out", str(tmp_path / "big.parquet")],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    con = duckdb.connect()
    con.sql("load spatial")
    got = con.sql(f"select count(*), min(ST_Area(geometry)), max(ST_Area(geometry)) from '{tmp_path / 'big.parquet'}'").fetchall()[0]
    assert got == (n, pytest.approx(10000.0), pytest.approx(10000.0))


def test_sampled_slope_still_ignores_a_misplaced_centre():
    import context_map as cm

    side = 30  # 900 cells: 404,550 pairs, more than MAX_PAIRS, so the sampled branch runs
    rows = np.repeat(np.arange(side), side).astype(float)
    cols = np.tile(np.arange(side), side).astype(float)
    x, y = 500 + cols * 100.0, 800 + rows * 100.0
    assert side * side * (side * side - 1) // 2 > cm.MAX_PAIRS
    assert fit_grid(rows, cols, x, y)["step"] == pytest.approx(100.0)
    x2 = x.copy(); x2[0] += 37
    with pytest.raises(ValueError, match="off the grid"):
        fit_grid(rows, cols, x2, y)


def test_a_platform_that_refuses_the_limit_gets_a_warning_not_a_crash(monkeypatch, capsys):
    # macOS rejects lowering RLIMIT_DATA (ValueError: current limit exceeds maximum limit) and does not
    # enforce it anyway; the command must still run, and say on stderr that it runs without the cap.
    import context_map as cm

    if cm.resource is None:
        pytest.skip("no resource module")

    def refuse(*_):
        raise ValueError("current limit exceeds maximum limit")

    monkeypatch.setattr(cm.resource, "setrlimit", refuse)
    cm.limit_memory(0.2)
    assert "not applied" in capsys.readouterr().err


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_DATA is enforced only on Linux")
def test_memory_limit_stops_the_command_with_an_error(tmp_path):
    _grid_csv(tmp_path / "small.csv", 3)
    out = subprocess.run([sys.executable, str(Path(__file__).with_name("context_map.py")), "squares", str(tmp_path / "small.csv"),
                          "--row", "r", "--col", "c", "--x", "x", "--y", "y", "--out", str(tmp_path / "s.parquet"),
                          "--max-memory-gb", "0.2"], capture_output=True, text=True, timeout=120)
    # 0.2 GB is reached while duckdb is imported: as MemoryError when bytecode is compiled, or as a failed
    # mmap of the shared library when the bytecode is cached. With fewer threads (OMP_NUM_THREADS=1) the import
    # fits and DuckDB's own allocation fails instead. On GitHub's runner the process was killed by a signal with
    # nothing on stderr, or (2026-12-02) loading the spatial extension failed with "cannot map zero-fill pages", or
    # DuckDB's out-of-memory message (its wording varies between versions; it ends by suggesting memory_limit).
    # All are the cap stopping the run.
    assert out.returncode != 0
    stopped_by_the_cap = re.search(r"memoryerror|failed to map segment|cannot map zero-fill pages|out ?of ?memory"
                                   r"|memory_limit", out.stderr, re.I)
    assert out.returncode < 0 or stopped_by_the_cap, (out.returncode, out.stderr[-1000:])


def _pixel(geom, xy, fill):
    """The colour drawn at xy (map units in 0..24) when geom is filled black on white."""
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(2.4, 2.4), dpi=10)
    fig.subplots_adjust(0, 0, 1, 1)
    ax.set_xlim(0, 24)
    ax.set_ylim(0, 24)
    ax.axis("off")
    patches = fill(ax, geom)
    fig.canvas.draw()
    rgb = np.asarray(fig.canvas.buffer_rgba())[23 - int(xy[1]), int(xy[0]), :3]
    plt.close(fig)
    return patches, tuple(int(v) for v in rgb)


def test_a_polygon_is_filled_with_its_holes_left_empty():
    # ax.fill(poly.exterior.xy) paints over the hole: Chuo's water tract rings 月島, 勝どき and 佃, and painted
    # them over when it was drawn after them
    ring = shapely.Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [[(3, 3), (3, 7), (7, 7), (7, 3)]])
    island = shapely.Polygon([(20, 0), (22, 0), (22, 2), (20, 2)])
    geom = shapely.MultiPolygon([ring, island])
    fill = lambda ax, g: fill_polygons(ax, g, facecolor="black", edgecolor="none")
    patches, rgb = _pixel(geom, (1.5, 1.5), fill)
    assert len(patches) == 2 and rgb == (0, 0, 0)
    assert _pixel(geom, (5.5, 5.5), fill)[1] == (255, 255, 255)
    assert _pixel(geom, (21.5, 1.5), fill)[1] == (0, 0, 0)
    fig, ax = _ax()
    assert fill_polygons(ax, shapely.Point(0, 0)) == []


def test_a_hole_wound_like_its_exterior_is_still_empty():
    # matplotlib fills by the nonzero winding rule: a hole that runs the same way round as the exterior is painted
    # (Path.contains_point does not show this; only the drawn pixels do)
    from matplotlib.patches import PathPatch

    same = shapely.Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [[(3, 3), (7, 3), (7, 7), (3, 7)]])
    assert same.exterior.is_ccw and same.interiors[0].is_ccw
    fill = lambda ax, g: [ax.add_patch(PathPatch(polygon_path(g), facecolor="black", edgecolor="none"))]
    assert _pixel(same, (5.5, 5.5), fill)[1] == (255, 255, 255)
    assert _pixel(same, (1.5, 1.5), fill)[1] == (0, 0, 0)
