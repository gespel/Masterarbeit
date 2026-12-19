#!/usr/bin/env bash
# Komplette Messreihe Suricata-Varianten vs. Huginn bei der aktuell anliegenden Last,
# danach Plot. Dauer ca. 20 min bei -d 30.
#
# Nutzung: ./sweep.sh [-d sekunden] [-m min_kpps]
#   -m  Abbruch, wenn weniger als min_kpps ankommen (Default 1000 = 1 Mpps),
#       damit keine Niedriglast-Laeufe als Vergleichswert entstehen
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DURATION=30
MIN_KPPS=1000
while getopts "d:m:h" opt; do
    case "$opt" in
        d) DURATION="$OPTARG" ;;
        m) MIN_KPPS="$OPTARG" ;;
        *) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
    esac
done

rate() {
    local a b
    a=$(ethtool -S enp3s0f0s0 | awk '/ rx_vport_unicast_packets:/ {print $2}'); sleep 3
    b=$(ethtool -S enp3s0f0s0 | awk '/ rx_vport_unicast_packets:/ {print $2}')
    echo $(( (b - a) / 3000 ))
}

KPPS=$(rate)
echo "[*] Eingang: $KPPS kpps"
(( KPPS >= MIN_KPPS )) || { echo "[!] unter $MIN_KPPS kpps, Abbruch (Sender pruefen oder -m setzen)" >&2; exit 1; }

# threads rules capture
VARIANTS=(
    "14 full flow"      # Default-Setup (Suricata 7, ET Open, AF_PACKET)
    "14 minimal flow"   # nur Huginn-aequivalente SSH-Regeln
    "14 none flow"      # ohne Regeln: Obergrenze AF_PACKET
    "8 full qm"         # RSS-Queues der NIC statt Software-Hash (8 Queues)
    "8 none qm"
    "15 full dpdk"      # Suricata 8 + DPDK, Kerne 1-15
    "15 minimal dpdk"
    "15 none dpdk"      # ohne Regeln: Obergrenze DPDK
)
for v in "${VARIANTS[@]}"; do
    set -- $v
    echo "[*] Suricata threads=$1 rules=$2 capture=$3"
    "$HERE/run.sh" -t "$1" -r "$2" -c "$3" -d "$DURATION" | tail -1
done

echo "[*] Huginn"
"$HERE/run_huginn.sh" -d "$DURATION" | tail -1

echo "[*] Eingang nach der Messreihe: $(rate) kpps"
python3 "$HERE/plot_results.py"
