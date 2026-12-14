#!/usr/bin/env python3
"""Erzeugt docs/rdma_malicious_flows.pdf: welche Funktion schreibt/liest welchen Ring
in welcher Domäne beim Export bösartiger Flows DPA -> Host (RDMA WRITE)."""
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rdma_malicious_flows")

# Akteure (Pfeilfarben) und Domänen (Hintergründe)
C_DPA, C_NIC, C_HOST = "#1f5fa8", "#c4651a", "#2e7d32"
BG = {"dpa": ("#f2f6fb", "#a9c1dd"), "nic": ("#fcf5ee", "#e3bf98"), "host": ("#f0f7f0", "#a6cda8")}
# Slot-Zustände
S_FREE, S_STAGED, S_FLIGHT, S_ACKED = "#ffffff", "#cfe0f3", "#f8d9b4", "#e3e3e3"
S_ARRIVED, S_READ = "#cde8cd", "#e3e3e3"
INK, GREY = "#222222", "#777777"
MONO = "DejaVu Sans Mono"

fig = plt.figure(figsize=(16, 11.6))
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, 160)
ax.set_ylim(-6, 110)
ax.set_aspect("equal")
ax.axis("off")


def band(y0, y1, key, title, sub, tx=4):
	fc, ec = BG[key]
	ax.add_patch(FancyBboxPatch((2, y0), 116, y1 - y0, boxstyle="round,pad=0,rounding_size=1.5",
		fc=fc, ec=ec, lw=1.2, zorder=0))
	ax.text(tx, y1 - 2.2, title, fontsize=12.5, weight="bold", color={"dpa": C_DPA, "nic": C_NIC, "host": C_HOST}[key],
		va="top", ha="left")
	ax.text(tx, y1 - 5.0, sub, fontsize=8.5, color=GREY, va="top", ha="left", style="italic")


def fbox(x, y, w, h, name, lines, color):
	ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.8",
		fc="white", ec=color, lw=1.6, zorder=3))
	ax.text(x + w / 2, y + h - 1.6, name, fontsize=10.5, family=MONO, weight="bold", color=color,
		ha="center", va="top", zorder=4)
	for i, l in enumerate(lines):
		ax.text(x + 1.2, y + h - 4.6 - i * 1.85, l, fontsize=7.6, family=MONO, color=INK,
			ha="left", va="top", zorder=4)


def ring(x0, y, n, cw, h, fills, texts, title, sub=None, below=False, shadow=0):
	for s in range(shadow, 0, -1):
		ax.add_patch(Rectangle((x0 + s * 0.7, y + s * 0.7), n * cw, h, fc="white", ec="#bbbbbb",
			lw=0.6, zorder=1))
	for i in range(n):
		ax.add_patch(Rectangle((x0 + i * cw, y), cw, h, fc=fills.get(i, S_FREE), ec="#555555", lw=0.8, zorder=2))
		t = texts.get(i)
		if t is not None:
			ax.text(x0 + (i + .5) * cw, y + h / 2, t, fontsize=6.6, ha="center", va="center", zorder=3,
				color=INK if fills.get(i, S_FREE) != S_FREE else "#999999")
	# Wrap-around-Bogen über dem Ring
	ax.add_patch(FancyArrowPatch((x0 + n * cw, y + h), (x0, y + h), connectionstyle="arc3,rad=0.11",
		arrowstyle="-|>,head_length=3,head_width=1.6", color="#9a9a9a", lw=0.7, zorder=1))
	ty = y - 8.0 if below else y + h + 2.0 + n * cw * 0.055
	ax.text(x0, ty, title, fontsize=9.2, family=MONO, weight="bold", ha="left", va="bottom", color=INK)
	if sub:
		ax.text(x0, ty - 1.5, sub, fontsize=7.2, ha="left", va="bottom", color=GREY)


def ptr(x, y, label, color=INK, down=False, dx=0):
	"""Index-Zeiger auf eine Slotgrenze (von unten)."""
	ax.add_patch(FancyArrowPatch((x + dx, y - 3.2), (x, y - 0.2), arrowstyle="-|>,head_length=2.4,head_width=1.2",
		color=color, lw=0.9, zorder=4))
	ax.text(x + dx, y - 3.5, label, fontsize=7.4, family=MONO, ha="center", va="top", color=color)


def arrow(p0, p1, color, read=False, rad=0.0, lw=1.7, cs=None):
	a = FancyArrowPatch(p0, p1, connectionstyle=cs or f"arc3,rad={rad}",
		arrowstyle="-|>,head_length=5,head_width=2.6", color=color, lw=lw,
		linestyle=(0, (4, 2.5)) if read else "-", zorder=5, shrinkA=1, shrinkB=1)
	ax.add_patch(a)


def step(x, y, n, color):
	ax.text(x, y, str(n), fontsize=8.5, weight="bold", color="white", ha="center", va="center", zorder=7,
		bbox=dict(boxstyle="circle,pad=0.22", fc=color, ec="white", lw=0.8))


def note(x, y, s, color=INK, size=7.6, ha="left", **kw):
	ax.text(x, y, s, fontsize=size, color=color, ha=ha, va="center", zorder=6, **kw)


# ----------------------------------------------------------------------------- Domänen
band(63, 108, "dpa", "DPA  ·  Execution Unit i", "Event-Handler pkt_handler(), Speicher im DPA-Adressraum (pkt_ctx i)")
band(38, 60.5, "nic", "ConnectX-NIC  ·  RDMA-Engine", "Hardware: verarbeitet WQEs, führt DMA aus, erzeugt CQEs")
band(2, 35.5, "host", "Host  ·  Arm-CPU der DPU", "Prozess huginn, Thread mal_consumer, registrierte Memory Region", tx=27)

CW, RH = 2.6, 5.5   # Slotbreite, Ringhöhe

# ----------------------------------------------------------------------------- DPA: Funktionen
fbox(5, 88, 36, 13.5, "mal_report()", [
	"aufgerufen von infer_flow()",
	"r = &mal_stage[mal_pi & M]",
	"r->f = *flow; r->score, eu, ts",
	"r->seq = mal_pi + 1;  mal_pi++"], C_DPA)
fbox(46, 88, 34, 13.5, "mal_flush()", [
	"Ende jedes pkt_handler()",
	"sq_post(mal_posted .. mal_pi)",
	"  -> 1 WQE (2 bei Umbruch)",
	"ring_db(sq_pi); mal_posted=mal_pi"], C_DPA)
fbox(85, 88, 31, 13.5, "sq_cq_poll()", [
	"aus mal_flush()/mal_report()",
	"while owner(cqe) passt:",
	"  sq_ci = wqe_counter + 1",
	"  mal_acked = sq_rec_end[wc]"], C_DPA)

# ----------------------------------------------------------------------------- DPA: Ringe
# Staging-Ring (Illustration mit 16 Slots, real 1024)
SX, SY = 5, 70.5
st_fill = {i: S_ACKED for i in range(0, 3)}
st_fill.update({i: S_FLIGHT for i in range(3, 7)})
st_fill.update({i: S_STAGED for i in range(7, 11)})
st_text = {i: str(17 + i) for i in range(0, 11)}
st_text.update({i: str(i + 1) for i in range(11, 16)})
ring(SX, SY, 16, CW, RH, st_fill, st_text, "mal_stage[ ]", "Staging-Ring, 1024 Records, mkey/lkey")
ptr(SX + 3 * CW, SY, "mal_acked\n=19", dx=-2.2)
ptr(SX + 7 * CW, SY, "mal_posted\n=23")
ptr(SX + 11 * CW, SY, "mal_pi\n=27", dx=1.4)

# Send Queue (Illustration mit 10 Slots, real 64)
QX, QY = 50, 70.5
sq_fill = {0: S_ACKED, 1: S_ACKED, 2: S_FLIGHT, 3: S_FLIGHT, 4: S_FLIGHT}
sq_text = {0: "W", 1: "W", 2: "W", 3: "W·S", 4: "W"}
ring(QX, QY, 10, CW, RH, sq_fill, sq_text, "sq_ring[ ]", "Send Queue der dqp, 64 WQEs à 64 B")
ptr(QX + 2 * CW, QY, "sq_ci")
ptr(QX + 5 * CW, QY, "sq_pi")

# Completion Queue (Illustration mit 8 Slots, real 64)
CX, CY = 86, 70.5
cq_fill = {0: S_ACKED, 1: S_FLIGHT}
cq_text = {0: "CQE", 1: "CQE"}
ring(CX, CY, 8, CW, RH, cq_fill, cq_text, "sq_cq_ring[ ]", "Send-CQ, 64 CQEs, no_arm")
ptr(CX + 1 * CW, CY, "sq_cq_ci")
# CQ-Doorbell-Record
ax.add_patch(Rectangle((108.5, CY), 8, RH, fc="white", ec="#555555", lw=0.8, zorder=2))
note(112.5, CY + RH / 2, "ci", ha="center", family=MONO, size=7)
ax.text(108.5, CY + RH + 0.5, "sq_cq_dbr", fontsize=7.6, family=MONO, weight="bold", ha="left", va="bottom")

# ----------------------------------------------------------------------------- NIC
fbox(8, 43, 30, 11.5, "rqp", ["RC-QP, Responder", "no_sq, RQ der Größe 0", "prüft rkey der Host-MR"], C_NIC)
fbox(52, 43, 30, 11.5, "dqp", ["RC-QP, Requester", "liest WQE + Payload", "QP-Doorbell (UAR, MMIO)"], C_NIC)
note(93, 50.5, "Loopback-Verbindung:", color=C_NIC, size=7.8, weight="bold")
note(93, 48.2, "beide QPs auf derselben NIC,", size=7.4)
note(93, 46.2, "gleiche GID/MAC, gleiche PD", size=7.4)
note(93, 44.2, "wie die Host-MR", size=7.4)

# ----------------------------------------------------------------------------- Host
HX, HY = 5, 20
h_fill = {0: S_READ, 1: S_READ, 2: S_ARRIVED, 3: S_FLIGHT, 4: S_FLIGHT, 5: S_FLIGHT, 6: S_FLIGHT}
h_text = {0: "17", 1: "18", 2: "19"}
h_text.update({i: str(i + 1) for i in range(3, 16)})
ring(HX, HY, 16, CW, RH, h_fill, h_text, "env->rings[i·1024 ...]", "Host-Ring der EU i (einer von 176), MR mit rkey", below=True, shadow=3)
ptr(HX + 2 * CW, HY, "ci[i] = 18, erwartet seq 19", dx=8)
fbox(58, 8, 36, 19, "mal_consumer()", [
	"Host-Thread, Endlosschleife",
	"for eu in 0..175:",
	"  r = &ring[eu][ci & M]",
	"  seq = load_acquire(r->seq)",
	"  seq == ci+1: handle_malicious()",
	"  seq <= ci  : nichts Neues",
	"  seq >  ci+1: mal_lost += Δ",
	"  ci++"], C_HOST)
note(97, 22.5, "Kein Rückkanal zur DPA:", color=C_HOST, size=7.6, weight="bold")
note(97, 20.4, "überholt mal_pi den Leser,", size=7.3)
note(97, 18.4, "wird der Slot überschrieben;", size=7.3)
note(97, 16.4, "der Sprung in seq zeigt", size=7.3)
note(97, 14.4, "den Verlust an (mal_lost).", size=7.3)

# ----------------------------------------------------------------------------- Pfeile
# 1 mal_report -> Staging-Slot mal_pi
arrow((32, 88), (SX + 11.5 * CW, SY + RH + 1.2), C_DPA)
step(34.5, 84.5, 1, C_DPA)
# 2 sq_post -> SQ-Slot sq_pi
arrow((61, 88), (QX + 5.5 * CW, QY + RH + 1.0), C_DPA)
step(63.3, 84.5, 2, C_DPA)
# 3 Doorbell (MMIO) -> dqp
arrow((80, 89.5), (80.5, 54.5), C_DPA, cs="arc3,rad=0")
step(82.3, 66, 3, C_DPA)
note(81.6, 62.4, "Doorbell", color=C_DPA, size=7.2)
# 4 dqp liest WQE
arrow((QX + 3.5 * CW, QY - 4.6), (QX + 3.5 * CW, 54.5), C_NIC, read=True)
step(QX + 3.5 * CW - 2.2, 61.5, 4, C_NIC)
# 5 dqp liest Payload aus Staging
arrow((SX + 5 * CW, SY - 4.6), (54, 54.5), C_NIC, read=True, rad=0.12)
step(36, 63.2, 5, C_NIC)
note(38, 61.3, "lkey, mal_stage+off", color=C_NIC, size=7.0, family=MONO)
# 6 RDMA WRITE dqp -> rqp
arrow((52, 48.5), (38, 48.5), C_NIC, lw=2.6)
step(45, 51.0, 6, C_NIC)
note(45, 46.3, "RDMA WRITE", color=C_NIC, size=7.4, ha="center", weight="bold")
# 7 rqp -> Host-Ring (DMA)
arrow((20, 43), (HX + 5 * CW, HY + RH + 3.4), C_NIC, lw=2.0)
step(15.5, 36.8, 7, C_NIC)
note(22.5, 39.4, "DMA: rkey, mal_raddr+off", color=C_NIC, size=7.0, family=MONO)
note(22.5, 37.4, "gleicher Offset wie im Staging-Ring", color=C_NIC, size=7.0)
# 8 NIC schreibt CQE
arrow((82, 46), (CX + 1.5 * CW, CY - 4.6), C_NIC, cs="angle,angleA=0,angleB=-90,rad=2")
step(CX + 1.5 * CW + 2.3, 56.5, 8, C_NIC)
note(CX + 1.5 * CW + 4.3, 56.5, "nur signalisierte WQEs", color=C_NIC, size=7.0)
# 9 sq_cq_poll liest CQE, schreibt sq_cq_dbr
arrow((CX + 0.5 * CW, CY + RH + 1.0), (92, 88), C_DPA, read=True)
arrow((110, 88), (112.5, CY + RH + 3.0), C_DPA)
step(97, 84.5, 9, C_DPA)
# 10 mal_consumer liest Host-Slot
arrow((HX + 16 * CW + 0.6, HY + RH / 2), (58, 20.5), C_HOST, read=True)
step(52, 24.5, 10, C_HOST)


# ----------------------------------------------------------------------------- Legende rechts
LX = 122
ax.text(LX, 106, "Legende", fontsize=12, weight="bold", va="top")
yy = 101.5
for c, lbl in [(C_DPA, "Software auf der DPA"), (C_NIC, "NIC-Hardware (DMA)"), (C_HOST, "Software auf dem Host")]:
	ax.add_patch(FancyArrowPatch((LX, yy), (LX + 7, yy), arrowstyle="-|>,head_length=4,head_width=2", color=c, lw=1.7))
	note(LX + 9, yy, lbl, size=8.4)
	yy -= 2.8
ax.add_patch(FancyArrowPatch((LX, yy), (LX + 7, yy), arrowstyle="-|>,head_length=4,head_width=2", color=INK, lw=1.5))
note(LX + 9, yy, "schreibt", size=8.4)
yy -= 2.8
ax.add_patch(FancyArrowPatch((LX, yy), (LX + 7, yy), arrowstyle="-|>,head_length=4,head_width=2", color=INK, lw=1.5,
	linestyle=(0, (4, 2.5))))
note(LX + 9, yy, "liest", size=8.4)
yy -= 4.2
for fc, lbl in [(S_STAGED, "gestaged, noch nicht gepostet"), (S_FLIGHT, "gepostet, in Übertragung"),
		(S_ACKED, "bestätigt bzw. gelesen"), (S_ARRIVED, "auf Host angekommen, ungelesen"),
		(S_FREE, "frei bzw. veraltet (alte Runde)")]:
	ax.add_patch(Rectangle((LX, yy - 1.1), 4.2, 2.2, fc=fc, ec="#555555", lw=0.8))
	note(LX + 6, yy, lbl, size=8.0)
	yy -= 2.7
note(LX, yy - 0.3, "Zahl im Slot = seq des Records", size=7.6, color=GREY)
note(LX, yy - 2.3, "W = WQE, S = signalisiert", size=7.6, color=GREY)

yy -= 6.3
ax.text(LX, yy, "Ablauf", fontsize=12, weight="bold", va="top")
yy -= 4.0
steps = [
	(C_DPA, "Record mit seq = mal_pi+1 in den\nStaging-Slot schreiben"),
	(C_DPA, "RDMA-WRITE-WQE für [mal_posted,\nmal_pi) in die SQ schreiben"),
	(C_DPA, "Doorbell: sq_pi an die NIC"),
	(C_NIC, "WQE aus der SQ lesen"),
	(C_NIC, "Records aus mal_stage lesen"),
	(C_NIC, "RDMA WRITE dqp → rqp"),
	(C_NIC, "Records in den Host-Ring schreiben"),
	(C_NIC, "CQE schreiben (jeder 16. WQE oder\nRing halb voll)"),
	(C_DPA, "CQE lesen, mal_acked setzen (Slots\nfrei), sq_cq_dbr schreiben"),
	(C_HOST, "seq lesen; bei seq = ci+1 Record\nverarbeiten"),
]
for n, (c, s) in enumerate(steps, 1):
	step(LX + 1.3, yy, n, c)
	ax.text(LX + 3.6, yy + 0.9, s, fontsize=7.9, va="top", ha="left", linespacing=1.25)
	yy -= 4.4 if "\n" in s else 3.2

# WQE-Aufbau
yy -= 1.5
ax.text(LX, yy, "Aufbau eines WQE (64 B)", fontsize=9.5, weight="bold", va="top")
yy -= 3.0
for lbl in ["Ctrl: RDMA_WRITE, sq_pi, qp_num, CE", "RDMA: mal_rkey, mal_raddr + off",
		"Data: n·sizeof(rec), mal_lkey, mal_stage + off", "(ungenutzt)"]:
	ax.add_patch(Rectangle((LX, yy - 2.4), 36, 2.4, fc="white", ec="#555555", lw=0.8))
	ax.text(LX + 0.8, yy - 1.2, lbl, fontsize=6.9, family=MONO, va="center", color=INK if "unge" not in lbl else GREY)
	yy -= 2.4

# ----------------------------------------------------------------------------- Bildunterschrift
ax.text(2, -1.2,
	"Abbildung: Export bösartiger Flows von einer DPA-Execution-Unit zum Host per RDMA WRITE. Jede der 176 EUs besitzt "
	"eigenen Staging-Ring, Send Queue, Completion Queue und Host-Ring;\n"
	"die Ringe sind verkürzt dargestellt (16 bzw. 10 und 8 statt 1024 bzw. 64 Slots). Staging- und Host-Ring haben "
	"dasselbe Layout, Record k liegt in beiden in Slot k & (1024-1).",
	fontsize=8.6, va="top", ha="left", color="#333333", linespacing=1.4)

fig.savefig(OUT + ".pdf")
fig.savefig(OUT + ".png", dpi=110)
