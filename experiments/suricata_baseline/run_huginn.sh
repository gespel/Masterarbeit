#!/usr/bin/env bash
# Misst Huginn (DPA) mit demselben gespiegelten Traffic wie run.sh (Suricata).
# Nutzung: ./run_huginn.sh [-d sekunden] [-o ausgabeverzeichnis]
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HUGINN="$HERE/../../huginn"
IFACE=enp3s0f0s0
DURATION=30
OUT=""
while getopts "d:o:h" opt; do
    case "$opt" in
        d) DURATION="$OPTARG" ;;
        o) OUT="$OPTARG" ;;
        *) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
    esac
done
OUT="${OUT:-$HERE/results/$(date +%Y%m%d-%H%M%S)_huginn}"
mkdir -p "$OUT"
pgrep -x suricata >/dev/null && { echo "[!] suricata laeuft" >&2; exit 1; }

eth() { ethtool -S "$IFACE" | awk -v k=" $1:" '$0 ~ k {print $2}'; }

cd "$HUGINN"
sudo ./huginn > "$OUT/huginn.raw.log" 2>&1 &
sleep 12  # DPA-Setup + erste Stats
PID=$(pgrep -x huginn) || { echo "[!] huginn nicht gestartet"; cat "$OUT/huginn.raw.log"; exit 1; }
trap 'sudo kill -INT $PID 2>/dev/null || true' EXIT
L0=$(wc -l < "$OUT/huginn.raw.log")

TICK=$(getconf CLK_TCK)
C0=$(awk '{print $14 + $15}' "/proc/$PID/stat"); V0=$(eth rx_vport_unicast_packets); D0=$(eth rx_out_of_buffer); T0=$(date +%s.%N)
sleep "$DURATION"
C1=$(awk '{print $14 + $15}' "/proc/$PID/stat"); V1=$(eth rx_vport_unicast_packets); D1=$(eth rx_out_of_buffer); T1=$(date +%s.%N)

sudo kill -INT "$PID"; trap - EXIT
for _ in $(seq 10); do pgrep -x huginn >/dev/null || break; sleep 0.5; done
pgrep -x huginn >/dev/null && sudo kill -KILL "$PID"  # huginn reagiert nicht immer auf SIGINT
for _ in $(seq 10); do pgrep -x huginn >/dev/null || break; sleep 0.5; done
sed 's/\x1b\[[0-9;]*m//g' "$OUT/huginn.raw.log" > "$OUT/huginn.log"; rm -f "$OUT/huginn.raw.log"

python3 - "$OUT" "$L0" "$T0" "$T1" "$C0" "$C1" "$TICK" "$V0" "$V1" "$D0" "$D1" <<'EOF'
import json, re, statistics, sys
out, l0, t0, t1, c0, c1, tick, v0, v1, d0, d1 = sys.argv[1:]
dt = float(t1) - float(t0)
lines = open(f"{out}/huginn.log").read().splitlines()[int(l0):]
mpps = [float(m.group(1)) for l in lines if (m := re.match(r"million pkt/s: ([\d.]+)", l))]
offered = (int(v1) - int(v0)) / dt
drops = int(d1) - int(d0)
res = {
    "system": "huginn",
    "window_s": round(dt, 2),
    "offered_kpps": round(offered / 1e3, 1),
    "processed_kpps": round(statistics.median(mpps) * 1e3, 1) if mpps else None,
    "nic_drop_pct": round(100 * drops / offered / dt, 3) if offered else 0,
    "arm_cores_used": round((int(c1) - int(c0)) / int(tick) / dt, 2),
    "samples_mpps": mpps,
}
json.dump(res, open(f"{out}/summary.json", "w"), indent=2)
print(json.dumps({k: v for k, v in res.items() if k != "samples_mpps"}, indent=2))
EOF
echo "[*] Ergebnisse: $OUT"
