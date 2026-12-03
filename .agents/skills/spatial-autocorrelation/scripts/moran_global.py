"""Global Moran's I of a value on polygons with contiguity weights, and its analytical test under normality.

    uvx --with numpy --with shapely --with geopandas --with pyogrio --with pandas python moran_global.py POLYGONS \
        --id COL --value COL [--values CSV --values-id COL] --contiguity queen|rook --standardization row|binary \
        --islands stop|keep|drop [--tolerance 0] [--permutations 999 --seed 0] --out moran.csv

Neighbours share a boundary: queen (any shared point) or rook (a shared edge of some length); --tolerance snaps the
coordinates first (shapely.set_precision) so that hairline gaps close (contiguity.py's rule). The value comes from a
column of the polygons, or from a CSV joined by id (every polygon needs exactly one row; missing, duplicate and
unknown ids stop the run). A unit without a neighbour (an island) stops the run unless --islands keep (its row of W is
zero, as in PySAL; it adds to n but not to S0) or drop (it is removed before anything is computed).

    I = (n / S0) z'Wz / z'z,  z = x - mean(x)
    E[I] = -1 / (n - 1)
    Var_N[I] = (n^2 S1 - n S2 + 3 S0^2) / ((n^2 - 1) S0^2) - E[I]^2      (Cliff and Ord, normality assumption)
    S0 = sum w_ij,  S1 = 1/2 sum (w_ij + w_ji)^2,  S2 = sum_i (w_i. + w_.i)^2
    z_N = (I - E[I]) / sqrt(Var_N),  p_N two-sided normal

With --permutations, a pseudo p-value from random permutations of the values is reported apart (p_permutation: the
share of permuted |I - E[I]| at least the observed, with the observed counted once); it is not the analytical one.

Writes OUT (one row: n, morans_i, expected_i, variance_normality, z_normality, p_normality and, with permutations,
p_permutation) and OUT.report.json (units, weights: S0, S1, S2, neighbour counts, islands, components; the tests).
Exit status 0 when written, 1 on a refusal.
"""
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contiguity import components, contiguity  # noqa: E402


class Refused(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def weights(nb, n, standardization):
    w = np.zeros((n, n))
    for i, js in nb.items():
        for j in js:
            w[i, j] = 1.0
    if standardization == "row":
        rs = w.sum(axis=1)
        w = np.divide(w, rs[:, None], out=np.zeros_like(w), where=rs[:, None] > 0)
    return w


def moran(x, w):
    n = len(x)
    z = x - x.mean()
    s0 = w.sum()
    i = n / s0 * (z @ w @ z) / (z @ z)
    s1 = 0.5 * ((w + w.T) ** 2).sum()
    s2 = ((w.sum(axis=1) + w.sum(axis=0)) ** 2).sum()
    e = -1.0 / (n - 1)
    var = (n * n * s1 - n * s2 + 3 * s0 * s0) / ((n * n - 1) * s0 * s0) - e * e
    if var <= 1e-12:
        # every unit neighbours every other (a complete graph): I is -1 / (n - 1) whatever the values
        zn = p = float("nan")
    else:
        zn = (i - e) / math.sqrt(var)
        p = math.erfc(abs(zn) / math.sqrt(2))
    return {"n": n, "morans_i": float(i), "expected_i": e, "variance_normality": float(var), "z_normality": float(zn),
            "p_normality": p}, {"s0": float(s0), "s1": float(s1), "s2": float(s2)}


def run(a, rep):
    import geopandas as gpd
    import pandas as pd
    g = gpd.read_file(a.polygons)
    if a.id not in g.columns or g[a.id].isna().any() or g[a.id].duplicated().any():
        raise Refused([f"the id {a.id!r} must be a unique, present column of the polygons"])
    g = g.reset_index(drop=True)
    g[a.id] = g[a.id].astype(str)
    if a.values:
        v = pd.read_csv(a.values, dtype={a.values_id: str})
        for c in (a.values_id, a.value):
            if c not in v.columns:
                raise Refused([f"{a.values} has no column {c!r}"])
        dup = v[a.values_id][v[a.values_id].duplicated()]
        if len(dup):
            raise Refused([f"duplicate ids in {a.values}: {sorted(set(dup))[:5]}"])
        missing = sorted(set(g[a.id]) - set(v[a.values_id]))
        extra = sorted(set(v[a.values_id]) - set(g[a.id]))
        if missing or extra:
            raise Refused([f"the values and the polygons must have the same ids (no value for {missing[:5]}, no "
                           f"polygon for {extra[:5]})"])
        x = g[a.id].map(dict(zip(v[a.values_id], v[a.value]))).astype(float).to_numpy()
    else:
        if a.value not in g.columns:
            raise Refused([f"the polygons have no column {a.value!r}"])
        x = pd.to_numeric(g[a.value], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(x).all():
        raise Refused([f"{int((~np.isfinite(x)).sum())} units have a missing or non-numeric value (e.g. "
                       f"{list(g[a.id][~np.isfinite(x)][:5])}): fill them by a stated rule or drop them first"])
    nb = contiguity(list(g.geometry), a.contiguity, a.tolerance)
    islands = [g[a.id][i] for i, js in nb.items() if not js]
    units = {"input": len(g), "dropped_islands": []}
    if islands and a.islands == "stop":
        raise Refused([f"{len(islands)} units have no neighbour ({islands[:5]}): choose --islands keep (a zero row of "
                       "W) or drop, or a --tolerance that closes hairline gaps"])
    if islands and a.islands == "drop":
        keep = np.array([bool(nb[i]) for i in range(len(g))])
        g, x = g[keep].reset_index(drop=True), x[keep]
        units["dropped_islands"] = islands
        nb = contiguity(list(g.geometry), a.contiguity, a.tolerance)
        islands = [g[a.id][i] for i, js in nb.items() if not js]
    if np.ptp(x) == 0:
        raise Refused(["the value is constant: Moran's I is undefined"])
    if len(x) < 3:
        raise Refused(["fewer than three units"])
    w = weights(nb, len(x), a.standardization)
    res, s = moran(x, w)
    if not math.isfinite(res["z_normality"]):
        rep["degenerate"] = ("the variance under normality is 0 (every unit neighbours every other): I equals E[I] "
                             "for any values, and no z or p-value exists")
    counts = [len(js) for js in nb.values()]
    tests = {"normality": {"kind": "analytical", "assumption": "the values are normal; variance of Cliff and Ord",
                           "p": "two-sided"}}
    if a.permutations:
        rng = np.random.default_rng(a.seed)
        e = res["expected_i"]
        obs = abs(res["morans_i"] - e)
        z = x - x.mean()
        zz = z @ z
        k = 0
        for _ in range(a.permutations):
            p = rng.permutation(z)
            k += abs(len(x) / s["s0"] * (p @ w @ p) / zz - e) >= obs - 1e-12
        res["p_permutation"] = (k + 1) / (a.permutations + 1)
        tests["permutation"] = {"kind": "pseudo p-value from random permutations of the values", "permutations":
                                a.permutations, "seed": a.seed, "p": "two-sided (|I - E[I]|)",
                                "note": "not the analytical p-value; it cannot be below 1 / (permutations + 1)"}
    units["used"] = len(x)
    rep.update(units=units, tests=tests,
               weights={"contiguity": a.contiguity, "standardization": a.standardization, "tolerance": a.tolerance,
                        **s, "islands": islands, "islands_rule": a.islands,
                        "neighbours": {"min": int(min(counts)), "median": float(np.median(counts)),
                                       "max": int(max(counts))},
                        "components": len(components(nb))},
               value={"column": a.value, "source": a.values or a.polygons, "mean": float(x.mean())}, **res)
    return pd.DataFrame([res])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("polygons")
    ap.add_argument("--id", required=True)
    ap.add_argument("--value", required=True, help="the value column (of the polygons, or of --values)")
    ap.add_argument("--values", help="a CSV of values joined to the polygons by id")
    ap.add_argument("--values-id", help="the id column of --values")
    ap.add_argument("--contiguity", required=True, choices=("queen", "rook"))
    ap.add_argument("--standardization", required=True, choices=("row", "binary"))
    ap.add_argument("--islands", required=True, choices=("stop", "keep", "drop"))
    ap.add_argument("--tolerance", type=float, default=0.0, help="snap coordinates to this grid before contiguity")
    ap.add_argument("--permutations", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.values and not a.values_id:
        ap.error("--values needs --values-id")
    out = Path(a.out)
    rp = Path(str(out) + ".report.json")
    if out.exists() or rp.exists():
        print(f"refused: {out} or its report exists (nothing was written)", file=sys.stderr)
        return 1
    import geopandas
    rep = {"status": "ok", "errors": [], "args": vars(a),
           "run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "geopandas": geopandas.__version__}}
    try:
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
    return code


if __name__ == "__main__":
    sys.exit(main())
