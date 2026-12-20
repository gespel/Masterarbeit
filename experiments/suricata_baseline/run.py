#!/usr/bin/env python3
"""Suricata-Baseline vs. Huginn auf dem BF-3 (nur Python-Standardbibliothek).

Beide Systeme sehen denselben gespiegelten Traffic (OVS-Mirror p0 -> SF) und
duerfen daher nicht gleichzeitig laufen. Root-Rechte werden per sudo geholt,
das Skript selbst laeuft als normaler Benutzer.

Nutzung:
  ./run.py suricata [-t threads] [-d sekunden] [-r full|minimal|none]
                    [-c flow|qm|dpdk] [-o ausgabeverzeichnis]
      Misst Suricata (workers-Runmode) auf den ARM-Kernen.
        -t  Worker-Threads (= ARM-Kerne), Default 4
        -d  Messfenster in Sekunden (nach Regel-Laden), Default 30
        -r  Regeln (siehe make_config.py), Default full
        -c  Capture: flow | qm (AF_PACKET, Suricata 7 apt) | dpdk (Suricata 8), Default flow
        -o  Default: results/<datum>_t<threads>[_<rules>][_<cluster>]
  ./run.py huginn [-d sekunden] [-o ausgabeverzeichnis]
      Misst Huginn (DPA). Default -o: results/<datum>_huginn
  ./run.py sweep [-d sekunden] [-m min_kpps]
      Komplette Messreihe aller Suricata-Varianten + Huginn, danach Plot
      (ca. 20 min bei -d 30). Bricht ab, wenn weniger als min_kpps ankommen
      (Default 1000 = 1 Mpps), damit keine Niedriglast-Laeufe entstehen.

Ergebnis je Lauf: <ausgabeverzeichnis>/summary.json (gelesen von plot_results.py).
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import make_config

HERE = Path(__file__).resolve().parent
HUGINN_DIR = HERE / ".." / ".." / "huginn"
IFACE = make_config.IFACE
SURICATA8 = make_config.SURICATA8_DIR / "src" / "suricata"
TICK = os.sysconf("SC_CLK_TCK")

# threads, rules, capture
SWEEP_VARIANTS = [
    (14, "full", "flow"),      # Default-Setup (Suricata 7, ET Open, AF_PACKET)
    (14, "minimal", "flow"),   # nur Huginn-aequivalente SSH-Regeln
    (14, "none", "flow"),      # ohne Regeln: Obergrenze AF_PACKET
    (8, "full", "qm"),         # RSS-Queues der NIC statt Software-Hash (8 Queues)
    (8, "none", "qm"),
    (15, "full", "dpdk"),      # Suricata 8 + DPDK, Kerne 1-15
    (15, "minimal", "dpdk"),
    (15, "none", "dpdk"),      # ohne Regeln: Obergrenze DPDK
]


# ---------------------------------------------------------------- Hilfsfunktionen

def log(msg):
    print(msg, flush=True)


def sudo(*cmd, **kw):
    return subprocess.run(["sudo", *map(str, cmd)], **kw)


def sudo_read(path):
    """Liest eine Datei, die root gehoert ('' falls nicht vorhanden)."""
    r = sudo("cat", path, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def find_pids(name):
    """PIDs aller Prozesse, deren argv[0] (ohne Pfad) == name ist.

    argv[0] statt comm, weil Suricata seinen Hauptthread in 'Suricata-Main'
    umbenennt und 'pgrep -x suricata' ihn deshalb nicht findet."""
    pids = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            argv0 = (p / "cmdline").read_bytes().split(b"\0", 1)[0]
        except OSError:
            continue
        if os.path.basename(argv0).decode(errors="replace") == name:
            pids.append(int(p.name))
    return pids


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # gehoert root, existiert aber
        return True
    return True


def stop(pid, timeout=None):
    """SIGINT, warten; nach timeout Sekunden SIGKILL."""
    sudo("kill", "-INT", pid, stderr=subprocess.DEVNULL)
    t0 = time.monotonic()
    while alive(pid):
        if timeout is not None and time.monotonic() - t0 > timeout:
            sudo("kill", "-KILL", pid, stderr=subprocess.DEVNULL)
            timeout = None
        time.sleep(0.5)


def ethtool_stats():
    out = subprocess.run(["ethtool", "-S", IFACE], capture_output=True, text=True, check=True).stdout
    return {k.strip(): int(v) for k, v in re.findall(r"^\s*([\w\-\[\]]+):\s*(-?\d+)\s*$", out, re.M)}


def proc_cpu_ticks(pid):
    """utime + stime des Prozesses (alle Threads)."""
    stat = Path(f"/proc/{pid}/stat").read_text()
    fields = stat[stat.rindex(")") + 2:].split()  # ab Feld 3 (state), comm kann Leerzeichen enthalten
    return int(fields[11]) + int(fields[12])


def sys_busy_ticks():
    """user + nice + system + irq + softirq ueber alle CPUs."""
    f = Path("/proc/stat").read_text().splitlines()[0].split()
    return sum(int(f[i]) for i in (1, 2, 3, 6, 7))


def snapshot(pid):
    e = ethtool_stats()
    return {
        "t": time.monotonic(),
        "cpu": proc_cpu_ticks(pid),
        "sys": sys_busy_ticks(),
        "offered": e["rx_vport_unicast_packets"],
        "nic_drops": e["rx_out_of_buffer"],
    }


def ingress_kpps(seconds=3):
    a = ethtool_stats()["rx_vport_unicast_packets"]
    time.sleep(seconds)
    b = ethtool_stats()["rx_vport_unicast_packets"]
    return (b - a) // (seconds * 1000)


def default_out(tag):
    return HERE / "results" / f"{time.strftime('%Y%m%d-%H%M%S')}_{tag}"


def write_summary(out, res, hide=()):
    (out / "summary.json").write_text(json.dumps(res, indent=2) + "\n")
    log(json.dumps({k: v for k, v in res.items() if k not in hide}, indent=2))
    log(f"[*] Ergebnisse: {out}")
    return res


# ---------------------------------------------------------------- Suricata

def last_stats(eve):
    r = sudo("grep", '"event_type":"stats"', eve, capture_output=True, text=True)
    lines = r.stdout.splitlines()
    if not lines:
        raise RuntimeError(f"keine stats-Zeile in {eve}")
    return json.loads(lines[-1])["stats"]


def run_suricata(threads=4, duration=30, rules="full", cluster="flow", out=None):
    suffix = ("" if rules == "full" else f"_{rules}") + ("" if cluster == "flow" else f"_{cluster}")
    out = Path(out) if out else default_out(f"t{threads}{suffix}")
    out.mkdir(parents=True, exist_ok=True)

    if find_pids("huginn"):
        sys.exit(f"[!] huginn laeuft, erst stoppen (beide lesen {IFACE})")

    yaml, eve, slog, pidfile = (out / n for n in ("suricata.yaml", "eve.json", "suricata.log", "suricata.pid"))
    make_config.write_config(threads, yaml, rules, cluster)

    if cluster == "dpdk":
        # Suricata 8.0.9 aus dem Build-Verzeichnis (DPDK 26.03 aus DOCA). Vectorscan 5.4.9
        # (Ubuntu) stuerzt in hs_compile ab -> Aho-Corasick wie bei Suricata 7 auf ARM.
        cmd = [SURICATA8, "--dpdk", "--set", "mpm-algo=ac", "--set", "spm-algo=bm"]
    else:
        cmd = ["suricata", f"--af-packet={IFACE}"]
    sudo("rm", "-f", eve, slog, check=True)
    sudo(*cmd, "-c", yaml, "-l", out, "--pidfile", pidfile, "-D", stdout=subprocess.DEVNULL, check=True)
    time.sleep(1)
    pid = int(sudo_read(pidfile))

    try:
        log(f"[*] Suricata PID {pid}, lade Regeln...")
        t_load0 = time.monotonic()
        while sudo("grep", "-qi", "engine started", slog).returncode != 0:
            if not alive(pid):
                log("[!] Suricata beendet:\n" + "".join(sudo_read(slog).splitlines(True)[-10:]))
                sys.exit(1)
            time.sleep(1)
        t_load = time.monotonic() - t_load0
        time.sleep(3)  # erste Stats-Zeile abwarten

        log(f"[*] Messfenster {duration}s, {threads} Threads")
        s0, a = last_stats(eve), snapshot(pid)
        time.sleep(duration)
        s1, b = last_stats(eve), snapshot(pid)
    finally:
        stop(pid)
        sudo("chown", "-R", os.getuid(), out)

    def d(*keys):  # Zaehler-Differenz im Messfenster, fehlende Schluessel = 0
        def get(s):
            for k in keys:
                s = s.get(k, 0) if isinstance(s, dict) else 0
            return s
        return get(s1) - get(s0)

    if cluster == "dpdk":  # DPDK: Drops = imissed (Rx-Queue voll) + no_mbufs
        pkts = d("capture", "packets")
        kdrop = d("capture", "dpdk", "imissed") + d("capture", "dpdk", "no_mbufs")
    else:
        pkts, kdrop = d("capture", "kernel_packets"), d("capture", "kernel_drops")
    dec = d("decoder", "pkts")
    dt = b["t"] - a["t"]
    nic = b["nic_drops"] - a["nic_drops"]
    offered = b["offered"] - a["offered"]

    return write_summary(out, {
        "suricata": s1.get("version") or ("8.0.9" if cluster == "dpdk" else "7.0.3"),
        "threads": threads,
        "rules": rules,
        "cluster": cluster,
        "window_s": round(dt, 2),
        "rule_load_s": round(t_load, 1),
        "rules_loaded": s1.get("detect", {}).get("engines", [{}])[0].get("rules_loaded"),
        "offered_kpps": round(offered / dt / 1e3, 1),
        "rx_kpps": round((pkts + nic) / dt / 1e3, 1),
        "processed_kpps": round(dec / dt / 1e3, 1),
        "kernel_drop_pct": round(100 * kdrop / pkts, 3) if pkts else 0,
        "nic_drop_pct": round(100 * nic / (pkts + nic), 3) if pkts + nic else 0,
        "arm_cores_used": round((b["cpu"] - a["cpu"]) / TICK / dt, 2),
        "system_cores_busy": round((b["sys"] - a["sys"]) / TICK / dt, 2),
        "lost_pct": round(100 * (1 - dec / offered), 2) if offered > 0 else 0,
        "alerts": d("detect", "alert"),
        "flows": d("flow", "total"),
        "mem_flow_mb": round(s1.get("flow", {}).get("memuse", 0) / 2**20, 1),
    })


# ---------------------------------------------------------------- Huginn

def run_huginn(duration=30, out=None):
    out = Path(out) if out else default_out("huginn")
    out.mkdir(parents=True, exist_ok=True)
    if find_pids("suricata"):
        sys.exit("[!] suricata laeuft")

    raw = out / "huginn.raw.log"
    with open(raw, "w") as f:
        proc = subprocess.Popen(["sudo", "./huginn"], cwd=HUGINN_DIR, stdout=f, stderr=subprocess.STDOUT)
    time.sleep(12)  # DPA-Setup + erste Stats
    pids = find_pids("huginn")
    if not pids:
        log("[!] huginn nicht gestartet\n" + raw.read_text(errors="replace"))
        sys.exit(1)
    pid = pids[0]

    try:
        l0 = len(raw.read_text(errors="replace").splitlines())
        a = snapshot(pid)
        time.sleep(duration)
        b = snapshot(pid)
    finally:
        stop(pid, timeout=5)  # huginn reagiert nicht immer auf SIGINT
        proc.wait()

    text = re.sub(r"\x1b\[[0-9;]*m", "", raw.read_text(errors="replace"))
    (out / "huginn.log").write_text(text)
    raw.unlink()

    lines = text.splitlines()[l0:]
    mpps = [float(m.group(1)) for l in lines if (m := re.match(r"million pkt/s: ([\d.]+)", l))]
    dt = b["t"] - a["t"]
    offered = b["offered"] - a["offered"]
    return write_summary(out, {
        "system": "huginn",
        "window_s": round(dt, 2),
        "offered_kpps": round(offered / dt / 1e3, 1),
        "processed_kpps": round(statistics.median(mpps) * 1e3, 1) if mpps else None,
        "nic_drop_pct": round(100 * (b["nic_drops"] - a["nic_drops"]) / offered, 3) if offered else 0,
        "arm_cores_used": round((b["cpu"] - a["cpu"]) / TICK / dt, 2),
        "samples_mpps": mpps,
    }, hide=("samples_mpps",))


# ---------------------------------------------------------------- Messreihe

def run_sweep(duration=30, min_kpps=1000):
    kpps = ingress_kpps()
    log(f"[*] Eingang: {kpps} kpps")
    if kpps < min_kpps:
        sys.exit(f"[!] unter {min_kpps} kpps, Abbruch (Sender pruefen oder -m setzen)")

    for threads, rules, cluster in SWEEP_VARIANTS:
        log(f"[*] Suricata threads={threads} rules={rules} capture={cluster}")
        run_suricata(threads, duration, rules, cluster)
    log("[*] Huginn")
    run_huginn(duration)

    log(f"[*] Eingang nach der Messreihe: {ingress_kpps()} kpps")
    # Plot braucht matplotlib/cmcrameri; Fehlen soll die Messreihe nicht entwerten
    if subprocess.run([sys.executable, HERE / "plot_results.py"]).returncode != 0:
        log("[!] Plot fehlgeschlagen, Messwerte liegen in results/ (plot_results.py spaeter ausfuehren)")


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("suricata", help="Suricata messen")
    s.add_argument("-t", "--threads", type=int, default=4)
    s.add_argument("-d", "--duration", type=int, default=30)
    s.add_argument("-r", "--rules", choices=("full", "minimal", "none"), default="full")
    s.add_argument("-c", "--cluster", choices=("flow", "qm", "dpdk"), default="flow")
    s.add_argument("-o", "--out")

    h = sub.add_parser("huginn", help="Huginn messen")
    h.add_argument("-d", "--duration", type=int, default=30)
    h.add_argument("-o", "--out")

    w = sub.add_parser("sweep", help="komplette Messreihe + Plot")
    w.add_argument("-d", "--duration", type=int, default=30)
    w.add_argument("-m", "--min-kpps", type=int, default=1000)

    a = ap.parse_args()
    if a.cmd == "suricata":
        run_suricata(a.threads, a.duration, a.rules, a.cluster, a.out)
    elif a.cmd == "huginn":
        run_huginn(a.duration, a.out)
    else:
        run_sweep(a.duration, a.min_kpps)


if __name__ == "__main__":
    main()
