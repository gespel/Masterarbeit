#!/usr/bin/env python3
"""Erzeugt docs/rdma_objekte.pdf/.png: vereinfachtes Bild, wie ein malicious Flow
per RDMA WRITE von der DPA in den Host-Speicher kommt."""
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rdma_objekte")

C_DPA, C_NIC, C_HOST = "#1f5fa8", "#c4651a", "#2e7d32"
BG = {C_DPA: "#f2f6fb", C_NIC: "#fcf5ee", C_HOST: "#f0f7f0"}
INK, GREY = "#222222", "#888888"

fig = plt.figure(figsize=(13, 5.6))
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, 130)
ax.set_ylim(0, 56)
ax.set_aspect("equal")
ax.axis("off")


def column(x, w, title, color):
	ax.add_patch(FancyBboxPatch((x, 3), w, 50, boxstyle="round,pad=0,rounding_size=1.5",
		fc=BG[color], ec="none", zorder=0))
	ax.text(x + w / 2, 49.5, title, fontsize=14, weight="bold", color=color, ha="center", va="center")


def ring(x, y, title, sub, color, fill, label):
	"""Kasten mit Titel, Untertitel und einer Reihe Slots."""
	ax.add_patch(FancyBboxPatch((x, y), 30, 13, boxstyle="round,pad=0,rounding_size=0.8",
		fc="white", ec=color, lw=1.8, zorder=2))
	ax.text(x + 15, y + 10.6, title, fontsize=11.5, weight="bold", color=color, ha="center", va="center")
	ax.text(x + 15, y + 8.0, sub, fontsize=9, color=INK, ha="center", va="center")
	for i in range(8):
		ax.add_patch(Rectangle((x + 3 + i * 3, y + 2), 3, 3.6, fc=fill if i < 3 else "white",
			ec="#666666", lw=0.7, zorder=3))


def qp(x, y, name, role, has_sq):
	ax.add_patch(FancyBboxPatch((x, y), 18, 15, boxstyle="round,pad=0,rounding_size=0.8",
		fc="white", ec=C_NIC, lw=1.8, zorder=2))
	ax.text(x + 9, y + 12, name, fontsize=13, weight="bold", color=C_NIC, ha="center", va="center",
		family="DejaVu Sans Mono")
	ax.text(x + 9, y + 8.8, role, fontsize=9.5, color=INK, ha="center", va="center")
	for i, (lbl, on) in enumerate([("SQ", has_sq), ("RQ", False)]):
		ax.add_patch(Rectangle((x + 2.5 + i * 6.5, y + 2.2), 6.5, 3.4, fc="#fde4c8" if on else "white",
			ec="#666666", lw=0.8, zorder=3, hatch=None if on else "///"))
		ax.text(x + 5.75 + i * 6.5, y + 3.9, lbl, fontsize=8.5, ha="center", va="center", zorder=4,
			color=INK if on else GREY, weight="bold" if on else None,
			bbox=None if on else dict(fc="white", ec="none", pad=0.6))


def arrow(p0, p1, rad=0.0, lw=2.0):
	ax.add_patch(FancyArrowPatch(p0, p1, connectionstyle=f"arc3,rad={rad}",
		arrowstyle="-|>,head_length=7,head_width=3.5", color=C_NIC, lw=lw, zorder=5, shrinkA=1.5, shrinkB=1.5))


def label(x, y, n, text):
	ax.text(x, y, str(n), fontsize=9, weight="bold", color="white", ha="center", va="center", zorder=7,
		bbox=dict(boxstyle="circle,pad=0.3", fc=C_NIC, ec="white"))
	ax.text(x + 1.8, y, text, fontsize=9.5, color=C_NIC, ha="left", va="center", zorder=7)


# Spalten
column(2, 38, "DPA", C_DPA)
column(43, 50, "NIC", C_NIC)
column(96, 32, "Host (Arm)", C_HOST)

# DPA: Daten und Aufträge getrennt
ring(6, 29, "Staging-Ring", "die Flow-Daten (128 B pro Flow)", C_DPA, "#cfe0f3", "Flow")
ring(6, 8, "Send Queue der dqp", "nur Aufträge: „kopiere Slot k“", C_DPA, "#fde4c8", "WQE")

# NIC: zwei QPs
qp(48, 22, "dqp", "Sender", True)
qp(71, 22, "rqp", "Empfänger", False)
ax.text(71, 9.5, "QP = Send Queue + Receive Queue.", fontsize=8.8, color=GREY, ha="center",
	style="italic")
ax.text(71, 6.5, "Für RDMA WRITE braucht nur der Sender eine Queue.", fontsize=8.8, color=GREY,
	ha="center", style="italic")

# Host
ring(97, 22, "Host-Ring", "gleiches Layout wie Staging", C_HOST, "#cde8cd", "Flow")

# Pfeile
arrow((36, 15), (54, 23.8), rad=0.2)
label(41, 13.5, 1, "Auftrag lesen")
arrow((36, 36), (48, 33), rad=-0.15)
label(38.5, 40.5, 2, "Daten lesen")
arrow((66, 29.5), (71, 29.5), lw=2.6)
label(62.5, 40.5, 3, "RDMA WRITE")
arrow((89, 29.5), (97, 29.5))
label(86.5, 40.5, 4, "schreiben")

fig.savefig(OUT + ".pdf")
fig.savefig(OUT + ".png", dpi=120)
