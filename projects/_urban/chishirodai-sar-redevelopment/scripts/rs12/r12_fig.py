"""Figures of the RS-12 report from outputs/rs12 (no new computation of results).

    uvx --with numpy --with matplotlib python scripts/rs12/r12_fig.py

fig_series.png: SITE mean B04, B08 and NDVI of the re-acquired old-rules series (V0), coloured by processing
baseline, with D_opt and the change points of V4 and V8. fig_scp.png: the change point of each version with its
bracketing observations. fig_gaps_pb.png: the used observation dates by processing baseline and relative orbit, and
the gaps longer than 30 days in W. fig_registration.png: the measured displacement of B04 and B08 for every examined
S-PB pair. Figures are not drawn for the SITE and CTRL change distributions or the threshold sensitivity: no eligible
pair, no values.
"""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402

PB_COLORS = {"02.12": "#1f77b4", "03.00": "#17becf", "04.00": "#2ca02c", "05.00": "#bcbd22", "05.09": "#9467bd",
             "05.10": "#d62728", "05.11": "#ff7f0e", "05.12": "#8c564b", "05.13": "#7f7f7f"}
SOURCE = ("Contains modified Copernicus Sentinel data 2017-2026 (Planetary Computer sentinel-2-l2a), re-acquired "
          "2026-12-04; RS-12 reanalysis")


def d(x):
    return dt.date.fromisoformat(x)


def series():
    rows = [r for r in csv.DictReader(open(c.OUT / "series.csv", encoding="utf-8")) if r["version"] == "V0"]
    scp = {r["version"]: r for r in json.loads((c.OUT / "scp.json").read_text(encoding="utf-8"))["versions"]}
    fig, ax = plt.subplots(3, 1, figsize=(12, 9), sharex=True)
    for k, (col, label) in enumerate((("B04", "B04 red reflectance"), ("B08", "B08 NIR reflectance"),
                                       ("NDVI", "NDVI (mean of kept pixels)"))):
        for pb, colr in PB_COLORS.items():
            sel = [r for r in rows if r["baseline"] == pb]
            if sel:
                ax[k].scatter([d(r["date"]) for r in sel], [float(r[col]) for r in sel], s=8, color=colr, label=pb)
        ax[k].set_ylabel(label)
        for v, ls in (("V0", "-"), ("V4", "--"), ("V8", ":")):
            if scp[v]["computable"]:
                ax[k].axvline(d(scp[v]["change_point"]), color="k", ls=ls, lw=1)
        ax[k].axvspan(d("2019-04-01"), d("2025-03-31"), color="0.93", zorder=0)
    ax[0].legend(title="processing baseline", ncol=9, fontsize=7, loc="upper left")
    ax[2].set_xlabel(f"date (grey: W; lines: V0 = D_opt {scp['V0']['change_point']}, dashed V4, dotted V8)")
    fig.suptitle("SITE means of the old-rules series on re-acquired windows (exploratory)")
    fig.text(0.01, 0.005, SOURCE, fontsize=7)
    fig.tight_layout(rect=(0, 0.02, 1, 0.97))
    fig.savefig(c.OUT / "fig_series.png", dpi=130)


def scp_fig():
    recs = json.loads((c.OUT / "scp.json").read_text(encoding="utf-8"))["versions"]
    labels = {"V0": "V0 old rules", "V1": "V1 per-band offsets", "V2": "V2 SCL 7 excluded", "V3": "V3 main mask",
              "V4": "V4 R074 only", "V5": "V5 PB 05.10 only", "V6": "V6 std within W", "V7": "V7 no std",
              "V8": "V8 NDVI only", "V9": "V9 common pixels", "V10": "V10 Nov-Feb only"}
    fig, ax = plt.subplots(figsize=(11, 5))
    for i, r in enumerate(recs):
        y = len(recs) - i
        if not r["computable"]:
            ax.text(d("2022-06-01"), y, "not computable: " + r["reason"], va="center", fontsize=8)
            continue
        a, b = d(r["previous"]), d(r["change_point"])
        ax.plot([a, b], [y, y], color="0.5", lw=3)
        ax.plot([b], [y], "o", color="#d62728" if abs(r["difference_to_D_opt_days"]) > 60 else "k")
        ax.text(b + dt.timedelta(days=12), y, f"{r['change_point']} ({r['difference_to_D_opt_days']:+d} d, gap "
                f"{r['gap_days']} d)", va="center", fontsize=8)
    ax.axvline(d("2023-10-16"), color="k", ls="--", lw=1)
    ax.axvspan(d("2023-10-16") - dt.timedelta(days=60), d("2023-10-16") + dt.timedelta(days=60), color="0.92")
    ax.set_yticks(range(len(recs), 0, -1), [labels[r["version"]] for r in recs])
    ax.set_xlim(d("2022-10-01"), d("2024-06-30"))
    ax.set_xlabel("date (dashed: existing D_opt 2023-10-16; grey: +-60 days; bar: previous used observation to the\n"
                  "change point; red: beyond 60 days)")
    ax.set_title("Optical change point by version (exploratory, re-acquired data)")
    fig.text(0.01, 0.005, SOURCE, fontsize=7)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(c.OUT / "fig_scp.png", dpi=130)


def gaps():
    rows = [r for r in csv.DictReader(open(c.OUT / "series.csv", encoding="utf-8")) if r["version"] == "V0"]
    fig, ax = plt.subplots(figsize=(12, 3.8))
    ys = {"R074": 1, "R031": 0}
    for pb, colr in PB_COLORS.items():
        sel = [r for r in rows if r["baseline"] == pb]
        if sel:
            ax.scatter([d(r["date"]) for r in sel], [ys.get(r["orbit"], -1) + (0.15 if r["platform"] == "S2B" else
                                                                             -0.15 if r["platform"] == "S2A" else 0)
                                                     for r in sel], s=10, color=colr, label=pb)
    inw = sorted(d(r["date"]) for r in rows if "2019-04-01" <= r["date"] <= "2025-03-31")
    for a, b in zip(inw, inw[1:]):
        if (b - a).days > 30:
            ax.axvspan(a, b, color="#fde0dd", zorder=0)
            if (b - a).days >= 45:
                ax.text(a, 1.55, f"{(b - a).days} d", fontsize=7, rotation=90, va="bottom")
    ax.axvline(d("2023-10-16"), color="k", ls="--", lw=1)
    ax.set_yticks([0, 1], ["R031", "R074"])
    ax.set_ylim(-0.6, 2.3)
    ax.set_xlim(d("2019-01-01"), d("2025-06-30"))
    ax.legend(title="processing baseline", ncol=9, fontsize=7, loc="upper left")
    ax.set_title("Used observations (>= 80 % of SITE kept): orbit (S2A below, S2B above each line), processing "
                 "baseline; pink: gaps over 30 days in W")
    fig.text(0.01, 0.005, SOURCE, fontsize=7)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(c.OUT / "fig_gaps_pb.png", dpi=130)


def registration():
    e = json.loads((c.OUT / "eligibility_S-PB.json").read_text(encoding="utf-8"))
    fig, ax = plt.subplots(figsize=(6.5, 6))
    for x in e["examined"]:
        for b, m in (("B04", "o"), ("B08", "s")):
            r = (x["steps"].get("3_registration") or {}).get(b)
            if r and r.get("global"):
                g = r["global"]
                col = {"pass": "#2ca02c", "fail": "#d62728", "abstain": "#ff7f0e"}[r["verdict"]]
                ax.scatter(g["dx"], g["dy"], marker=m, color=col)
                ax.annotate(str(x["rank"]), (g["dx"], g["dy"]), fontsize=7, xytext=(3, 3), textcoords="offset points")
    t = np.linspace(0, 2 * np.pi, 100)
    ax.plot(0.3 * np.cos(t), 0.3 * np.sin(t), "k--", lw=1)
    ax.axhline(0, color="0.8")
    ax.axvline(0, color="0.8")
    ax.set_aspect("equal")
    ax.set_xlabel("dx (columns, pixels; moving - reference)")
    ax.set_ylabel("dy (rows, pixels; + is southward)")
    ax.set_title("S-PB examined pairs: median displacement\n(o B04, s B08; colour verdict; label rank; "
                 "dashed: 0.3 px)")
    fig.text(0.01, 0.005, SOURCE, fontsize=6)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(c.OUT / "fig_registration.png", dpi=130)


if __name__ == "__main__":
    series()
    scp_fig()
    gaps()
    registration()
    print("figures written")
