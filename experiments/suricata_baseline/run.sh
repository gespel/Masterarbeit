#!/usr/bin/env bash
# Misst Suricata (AF_PACKET, workers) auf den BF-3-ARM-Kernen mit demselben
# gespiegelten Traffic, den Huginn auf der DPA sieht (OVS-Mirror p0 -> SF).
# Huginn darf dabei NICHT laufen (beide lesen dieselbe SF).
#
# Nutzung: ./run.sh [-t threads] [-d sekunden] [-o ausgabeverzeichnis]
#   -t  Worker-Threads (= ARM-Kerne), Default 4
#   -d  Messfenster in Sekunden (nach Regel-Laden), Default 30
#   -r  Regeln: full | minimal | none (Default full, siehe make_config.py)
#   -c  Capture: flow | qm (AF_PACKET, Suricata 7 apt) | dpdk (Suricata 8, Default flow)
#   -o  Default: results/<datum>_t<threads>[_<rules>][_<cluster>]
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IFACE=enp3s0f0s0
THREADS=4
DURATION=30
OUT=""
RULES=full
CLUSTER=flow

while getopts "t:d:o:r:c:h" opt; do
    case "$opt" in
        t) THREADS="$OPTARG" ;;
        d) DURATION="$OPTARG" ;;
        o) OUT="$OPTARG" ;;
        r) RULES="$OPTARG" ;;
        c) CLUSTER="$OPTARG" ;;
        *) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
    esac
done
SUFFIX=""; [[ $RULES != full ]] && SUFFIX+="_$RULES"; [[ $CLUSTER != flow ]] && SUFFIX+="_$CLUSTER"
OUT="${OUT:-$HERE/results/$(date +%Y%m%d-%H%M%S)_t$THREADS$SUFFIX}"
mkdir -p "$OUT"

if pgrep -x huginn >/dev/null; then
    echo "[!] huginn laeuft, erst stoppen (beide lesen $IFACE)" >&2; exit 1
fi

python3 "$HERE/make_config.py" "$THREADS" "$OUT/suricata.yaml" "$RULES" "$CLUSTER"

nic_drops() { ethtool -S "$IFACE" | awk '/ rx_out_of_buffer:/ {print $2}'; }
cpu_ticks() { awk '{print $14 + $15}' "/proc/$1/stat"; }
sys_ticks() { awk '/^cpu / {print $2 + $3 + $4 + $7 + $8}' /proc/stat; }  # user nice system irq softirq
offered() { ethtool -S "$IFACE" | awk '/ rx_vport_unicast_packets:/ {print $2}'; }

if [[ $CLUSTER == dpdk ]]; then
    # Suricata 8.0.9 aus dem Build-Verzeichnis (DPDK 26.03 aus DOCA). Vectorscan 5.4.9
    # (Ubuntu) stuerzt in hs_compile ab -> Aho-Corasick wie bei Suricata 7 auf ARM.
    SURICATA=(/home/ubuntu/suricata-build/suricata-8.0.9/src/suricata --dpdk --set mpm-algo=ac --set spm-algo=bm)
else
    SURICATA=(suricata --af-packet="$IFACE")
fi
sudo rm -f "$OUT/eve.json" "$OUT/suricata.log"
sudo "${SURICATA[@]}" -c "$OUT/suricata.yaml" -l "$OUT" \
    --pidfile "$OUT/suricata.pid" -D >/dev/null
sleep 1
PID=$(sudo cat "$OUT/suricata.pid")
trap 'sudo kill -INT $PID 2>/dev/null || true' EXIT

echo "[*] Suricata PID $PID, lade Regeln..."
T_LOAD0=$(date +%s.%N)
until sudo grep -qi "engine started" "$OUT/suricata.log" 2>/dev/null; do
    sudo kill -0 "$PID" 2>/dev/null || { echo "[!] Suricata beendet:"; sudo tail "$OUT/suricata.log"; exit 1; }
    sleep 1
done
T_LOAD=$(echo "$(date +%s.%N) - $T_LOAD0" | bc)
sleep 3  # erste Stats-Zeile abwarten

echo "[*] Messfenster ${DURATION}s, ${THREADS} Threads"
TICK=$(getconf CLK_TCK)
STATS0=$(sudo grep '"event_type":"stats"' "$OUT/eve.json" | tail -1)
CPU0=$(cpu_ticks "$PID"); SYS0=$(sys_ticks); OFF0=$(offered); NIC0=$(nic_drops); T0=$(date +%s.%N)
sleep "$DURATION"
STATS1=$(sudo grep '"event_type":"stats"' "$OUT/eve.json" | tail -1)
CPU1=$(cpu_ticks "$PID"); SYS1=$(sys_ticks); OFF1=$(offered); NIC1=$(nic_drops); T1=$(date +%s.%N)

sudo kill -INT "$PID"; trap - EXIT
while sudo kill -0 "$PID" 2>/dev/null; do sleep 0.5; done
sudo chown -R "$USER" "$OUT"

python3 - "$OUT" "$THREADS" "$T_LOAD" "$T0" "$T1" "$CPU0" "$CPU1" "$TICK" "$NIC0" "$NIC1" "$SYS0" "$SYS1" "$OFF0" "$OFF1" <<EOF
import json, sys
out, threads, t_load, t0, t1, c0, c1, tick, n0, n1, y0, y1, o0, o1 = sys.argv[1:]
s0 = json.loads('''$STATS0''')["stats"]; s1 = json.loads('''$STATS1''')["stats"]
dt = float(t1) - float(t0)
d = lambda *k: (lambda a, b: b - a)(*(
    __import__("functools").reduce(lambda x, y: x.get(y, 0) if isinstance(x, dict) else 0, k, s) for s in (s0, s1)))
if "$CLUSTER" == "dpdk":  # DPDK: Drops = imissed (Rx-Queue voll) + no_mbufs
    pkts, dec = d("capture", "packets"), d("decoder", "pkts")
    kdrop = d("capture", "dpdk", "imissed") + d("capture", "dpdk", "no_mbufs")
else:
    pkts, kdrop, dec = d("capture", "kernel_packets"), d("capture", "kernel_drops"), d("decoder", "pkts")
nic = int(n1) - int(n0)
res = {
    "suricata": s1.get("version") or ("8.0.9" if "$CLUSTER" == "dpdk" else "7.0.3"),
    "threads": int(threads),
    "rules": "$RULES",
    "cluster": "$CLUSTER",
    "window_s": round(dt, 2),
    "rule_load_s": round(float(t_load), 1),
    "rules_loaded": s1.get("detect", {}).get("engines", [{}])[0].get("rules_loaded"),
    "offered_kpps": round((int(o1) - int(o0)) / dt / 1e3, 1),
    "rx_kpps": round((pkts + nic) / dt / 1e3, 1),
    "processed_kpps": round(dec / dt / 1e3, 1),
    "kernel_drop_pct": round(100 * kdrop / pkts, 3) if pkts else 0,
    "nic_drop_pct": round(100 * nic / (pkts + nic), 3) if pkts + nic else 0,
    "arm_cores_used": round((int(c1) - int(c0)) / int(tick) / dt, 2),
    "system_cores_busy": round((int(y1) - int(y0)) / int(tick) / dt, 2),
    "lost_pct": round(100 * (1 - dec / (int(o1) - int(o0))), 2) if int(o1) > int(o0) else 0,
    "alerts": d("detect", "alert"),
    "flows": d("flow", "total"),
    "mem_flow_mb": round(s1.get("flow", {}).get("memuse", 0) / 2**20, 1),
}
json.dump(res, open(f"{out}/summary.json", "w"), indent=2)
print(json.dumps(res, indent=2))
EOF
echo "[*] Ergebnisse: $OUT"
