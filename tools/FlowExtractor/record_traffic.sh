#!/usr/bin/env bash
# Zeichnet den Netzwerkverkehr mit tcpdump auf und schreibt parallel die sshd-Logs
# (journalctl, JSON-Format) in eine Datei daneben, damit die SSH-Flows später
# offline anhand der Auth-Logs gelabelt werden können.
#
# Nutzung: ./record_traffic.sh [basename] [interface]
#   -> <basename>.pcap und <basename>.sshd.json
set -euo pipefail

BASENAME="${1:-capture}"
IFACE="${2:-ens18}"
PCAP_FILE="${BASENAME}.pcap"
SSHD_LOG_FILE="${BASENAME}.sshd.json"

# sudo-Passwort einmal vorab abfragen, damit beide Prozesse ohne Prompt starten
sudo -v

# sshd-Logs ab jetzt mitschreiben (JSON-Zeilen inkl. __REALTIME_TIMESTAMP).
# Unit heißt je nach Distribution "sshd" (Fedora/Arch) oder "ssh" (Debian/Ubuntu).
sudo journalctl -u sshd -u ssh -o json --follow --since now > "$SSHD_LOG_FILE" &
JOURNAL_PID=$!

cleanup() {
    kill "$JOURNAL_PID" 2>/dev/null || true
    wait "$JOURNAL_PID" 2>/dev/null || true
    echo "Pakete:    $PCAP_FILE"
    echo "SSHD-Logs: $SSHD_LOG_FILE ($(wc -l < "$SSHD_LOG_FILE") Einträge)"
}
trap cleanup EXIT

sudo tcpdump -i "$IFACE" -n -s 0 -B 65536 -Z "$USER" -w "$PCAP_FILE"
