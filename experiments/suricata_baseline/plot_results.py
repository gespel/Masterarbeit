#!/usr/bin/env python3
"""Rendert den Durchsatzvergleich Suricata vs. Huginn aus results/*/summary.json.

Pro Lastniveau (Eingangsrate) ein Panel; je System/Thread-Anzahl gilt der
neueste Lauf. Farben: batlow (Crameri), Suricata nach Thread-Anzahl, Huginn am
Ende der Skala.

Nutzung: python3 plot_results.py [ausgabe-basename]   (Default: throughput)
  -> <basename>.pdf und <basename>.png neben diesem Skript
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from cmcrameri import cm

HERE = Path(__file__).resolve().parent
MIN_KPPS = 200  # aeltere Testlaeufe mit ~65 kpps ignorieren
RULE_LABEL = {"full": "ET Open", "minimal": "SSH-Regeln", "none": "keine Regeln"}


def load():
    runs = defaultdict(dict)  # level -> label -> summary (neuester Lauf gewinnt)
    for f in sorted((HERE / "results").glob("*/summary.json")):
        s = json.loads(f.read_text())
        offered = s.get("offered_kpps") or s.get("rx_kpps")
        if offered is None or offered < MIN_KPPS:
            continue
        level = round(offered / 1e3, 1)  # Mpps, z.B. 0.3 oder 20.2
        if s.get("system") == "huginn":
            label, order = "Huginn\n(DPA)", (2, 0, 0)
        else:
            rules, capture = s.get("rules", "full"), s.get("cluster", "flow")
            engine = "S8 DPDK" if capture == "dpdk" else "S7 AF_PKT" + (" qm" if capture == "qm" else "")
            label = f"{engine}\n{s['threads']} Thr.\n{RULE_LABEL[rules]}"
            order = (int(capture == "dpdk"), s["threads"], list(RULE_LABEL).index(rules))
        loss = s.get("lost_pct")
        if loss is None:
            loss = max(0.0, 100 * (1 - s["processed_kpps"] / offered))
        runs[level][label] = {"mpps": s["processed_kpps"] / 1e3, "loss": loss, "threads": s.get("threads"),
                              "order": order}
    return dict(sorted(runs.items()))


def main():
    out = HERE / (sys.argv[1] if len(sys.argv) > 1 else "throughput")
    runs = load()
    if not runs:
        sys.exit("keine Ergebnisse in results/")

    thread_counts = sorted({r["threads"] for lv in runs.values() for r in lv.values() if r["threads"]})
    colors = {t: cm.batlow(i / len(thread_counts) * 0.75) for i, t in enumerate(thread_counts)}
    huginn_color = cm.batlow(0.92)

    widths = [len(v) for v in runs.values()]
    fig, axes = plt.subplots(1, len(runs), figsize=(0.85 * sum(widths) + 1.5, 4.2), squeeze=False,
                             gridspec_kw={"width_ratios": widths})
    for ax, (level, systems) in zip(axes[0], runs.items()):
        labels = sorted(systems, key=lambda l: systems[l]["order"])
        vals = [systems[l]["mpps"] for l in labels]
        cols = [huginn_color if l.startswith("Huginn") else colors[systems[l]["threads"]] for l in labels]
        bars = ax.bar(labels, vals, color=cols, edgecolor="black", linewidth=0.5)
        ax.axhline(level, color="0.3", linestyle="--", linewidth=1)
        ax.text(-0.5, level, f"Eingang {level:g} Mpps", ha="left", va="bottom", fontsize=8, color="0.3")
        for b, l in zip(bars, labels):
            ax.annotate(f"{systems[l]['mpps']:.2f}\n{systems[l]['loss']:.0f} %",
                        (b.get_x() + b.get_width() / 2, b.get_height()),
                        xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=7)
        ax.set_ylim(0, level * 1.25)
        ax.set_ylabel("verarbeitet [Mpps]")
        ax.set_title(f"Eingangsrate {level:g} Mpps", fontsize=10)
        ax.tick_params(axis="x", labelsize=7)
        ax.spines[["top", "right"]].set_visible(False)

    fig.text(0.5, 0.005, "Über den Balken: verarbeitete Mpps und Paketverlust", ha="center", fontsize=7, color="0.3")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    for ext in ("pdf", "png"):
        fig.savefig(out.with_suffix(f".{ext}"), dpi=200)
    print(f"geschrieben: {out}.pdf, {out}.png")


if __name__ == "__main__":
    main()
