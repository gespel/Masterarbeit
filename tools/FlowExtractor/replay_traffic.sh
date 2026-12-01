#!/usr/bin/env bash
# Spielt ein (mit record_traffic.sh aufgenommenes) pcap von fips1 auf die
# BlueField (fips5, Port p0) ab, damit huginn die Flows extrahieren kann.
#
# Topologie (siehe ~/trex_bluefield.sh):
#   fips1 ens1f0np0 (a0:88:c2:b6:14:1a)  --->  BlueField p0 (c4:70:bd:a0:56:bc)
#
# Vorbereitung (einmalig, Ergebnis wird als <basename>.replay.pcap gecacht):
#   1. reordercap   : pcap zeitlich sortieren (Aufnahme ist nicht strikt geordnet)
#   2. tcprewrite   : Src/Dst-MAC auf fips1 -> BlueField umschreiben,
#                     GRO/TSO-Riesenframes (>MTU) auf MTU kuerzen, Checksummen fixen
#
# Nutzung: ./replay_traffic.sh [optionen] [pcap]
#   -x <faktor>   Geschwindigkeits-Multiplikator relativ zur Aufnahme (Default: 1)
#   -p <pps>      feste Paketrate statt Original-Timing
#   -t            so schnell wie moeglich (topspeed)
#   -l <n>        n-mal abspielen (0 = endlos, Default: 1)
#   -n <anzahl>   nach <anzahl> Paketen stoppen (z.B. fuer Kurztests)
#   -i <iface>    Sende-Interface (Default: ens1f0np0)
#   -d <mac>      Ziel-MAC (Default: c4:70:bd:a0:56:bc = BlueField p0 Capture;
#                 c4:70:bd:a0:56:ac = fips5-Host, siehe Notizen)
#   -m <mtu>      maximale Framegroesse in Bytes inkl. Ethernet-Header (Default: 1514)
#   -f            vorbereitetes .replay.pcap neu erzeugen
#
# Beispiele:
#   ./replay_traffic.sh                       # longrun.pcap in Echtzeit (~16.7 h!)
#   ./replay_traffic.sh -x 100 longrun.pcap   # 100x schneller (~10 min)
#   ./replay_traffic.sh -p 50000              # 50 kpps
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

IFACE="ens1f0np0"
SRC_MAC="a0:88:c2:b6:14:1a"   # fips1 ens1f0np0
DEST_MAC="c4:70:bd:a0:56:bc"  # BlueField p0 (Uplink/Capture, wie trex_bluefield.sh)
MTU_FRAME=1514
SPEED_ARGS=()
LOOP=1
LIMIT_ARGS=()
FORCE=0

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit "${1:-0}"; }

while getopts "x:p:tl:n:i:d:m:fh" opt; do
    case "$opt" in
        x) SPEED_ARGS=(--multiplier="$OPTARG") ;;
        p) SPEED_ARGS=(--pps="$OPTARG") ;;
        t) SPEED_ARGS=(--topspeed) ;;
        l) LOOP="$OPTARG" ;;
        n) LIMIT_ARGS=(--limit="$OPTARG") ;;
        i) IFACE="$OPTARG" ;;
        d) DEST_MAC="$OPTARG" ;;
        m) MTU_FRAME="$OPTARG" ;;
        f) FORCE=1 ;;
        h) usage 0 ;;
        *) usage 1 ;;
    esac
done
shift $((OPTIND - 1))

PCAP_IN="${1:-$SCRIPT_DIR/longrun.pcap}"
[[ -r "$PCAP_IN" ]] || { echo "[!] pcap nicht lesbar: $PCAP_IN" >&2; exit 1; }

for tool in tcpreplay tcprewrite reordercap capinfos; do
    if ! command -v "$tool" >/dev/null; then
        echo "[!] '$tool' fehlt. Installieren mit: sudo apt install tcpreplay wireshark-common" >&2
        exit 1
    fi
done

if pgrep -f _t-rex-64 >/dev/null; then
    echo "[!] TRex laeuft und belegt evtl. $IFACE. Erst stoppen: sudo pkill -f _t-rex-64" >&2
    exit 1
fi

# --- Vorbereitung -----------------------------------------------------------
PCAP_OUT="${PCAP_IN%.pcap}.replay.pcap"
if [[ $FORCE -eq 1 || ! -s "$PCAP_OUT" || "$PCAP_IN" -nt "$PCAP_OUT" ]]; then
    TMP_SORTED="$(mktemp --suffix=.pcap)"
    trap 'rm -f "$TMP_SORTED" "$TMP_SORTED.log"' EXIT

    echo "[*] Sortiere $PCAP_IN nach Zeitstempel..."
    reordercap "$PCAP_IN" "$TMP_SORTED"

    # tcprewrite --mtu bezieht sich auf die L3-Laenge (ohne 14 Byte Ethernet)
    echo "[*] Schreibe MACs um ($SRC_MAC -> $DEST_MAC), kuerze Frames > $MTU_FRAME B..."
    tcprewrite \
        --infile="$TMP_SORTED" --outfile="$PCAP_OUT" \
        --enet-smac="$SRC_MAC" --enet-dmac="$DEST_MAC" \
        --mtu=$((MTU_FRAME - 14)) --mtu-trunc \
        --fixcsum 2> "$TMP_SORTED.log"
    # Ethernet-Padding-Frames (60 B) meldet tcprewrite als "skipping": sie werden
    # trotzdem geschrieben (MAC umgeschrieben), nur die Checksumme bleibt original.
    echo "    $(grep -c '^skipping' "$TMP_SORTED.log" || true) Padding-Frames ohne Checksummen-Fix (unkritisch)"
    rm -f "$TMP_SORTED" "$TMP_SORTED.log"
else
    echo "[*] Verwende vorhandenes $PCAP_OUT (-f zum Neuerzeugen)"
fi

capinfos -c -u -y "$PCAP_OUT" | sed 's/^/    /'

# --- Replay -----------------------------------------------------------------
echo "[*] Replay auf $IFACE -> $DEST_MAC (${SPEED_ARGS[*]:-Original-Timing}, loop=$LOOP)"
sudo tcpreplay \
    --intf1="$IFACE" \
    --loop="$LOOP" \
    "${SPEED_ARGS[@]}" \
    "${LIMIT_ARGS[@]}" \
    --stats=10 \
    --no-flow-stats \
    "$PCAP_OUT"
