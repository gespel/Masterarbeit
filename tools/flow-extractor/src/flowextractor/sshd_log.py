import datetime
import json
import re
import subprocess

BENIGN, MALICIOUS, UNKNOWN, NOT_APPLICABLE = "benign", "malicious", "unknown", "n/a"
FAIL_THRESHOLD = 3

# Quelle der sshd-Logs:
#   MODE_LIVE: journalctl auf diesem Rechner abfragen (Live-Recording)
#   MODE_FILE: JSON-Zeilen aus einer Datei lesen, z.B. <basename>.sshd.json von record_traffic.sh
MODE_LIVE, MODE_FILE = "live", "file"

_FAILED_RE = re.compile(r"Failed password for.* from (\S+)")
_ACCEPTED_RE = re.compile(r"Accepted \w+ for.* from (\S+)")


def _journal_lines(since, until):
    cmd = ["journalctl", "-u", "sshd", "-o", "json", "--since", since.strftime("%Y-%m-%d %H:%M:%S"), "--until", until.strftime("%Y-%m-%d %H:%M:%S")]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=True).stdout.splitlines()
    except (subprocess.SubprocessError, OSError):
        return []


def _file_lines(log_file, since, until):
    since_us, until_us = int(since.timestamp() * 1e6), int(until.timestamp() * 1e6)
    lines = []
    with open(log_file) as f:
        for line in f:
            if not line.strip():
                continue
            timestamp = int(json.loads(line).get("__REALTIME_TIMESTAMP", 0))
            if since_us <= timestamp <= until_us:
                lines.append(line)
    return lines


def _sshd_auth_stats(lines):
    stats = {}
    for line in lines:
        message = json.loads(line).get("MESSAGE") if line.strip() else None
        if not isinstance(message, str):
            continue
        if match := _FAILED_RE.search(message):
            stats.setdefault(match.group(1), [0, False])[0] += 1
        elif match := _ACCEPTED_RE.search(message):
            stats.setdefault(match.group(1), [0, False])[1] = True
    return stats


def label_ssh_flows(flows, padding_seconds=5, mode=MODE_LIVE, log_file=None):
    if mode == MODE_FILE and log_file is None:
        raise ValueError("mode='file' benötigt log_file (z.B. capture.sshd.json)")
    if mode not in (MODE_LIVE, MODE_FILE):
        raise ValueError(f"Unbekannter mode: {mode!r} (erlaubt: {MODE_LIVE!r}, {MODE_FILE!r})")

    ssh_flows = [f for f in flows if 22 in (f.src_port, f.dst_port) and f.first_packet_time]
    if not ssh_flows:
        return

    since = datetime.datetime.fromtimestamp(float(min(f.first_packet_time for f in ssh_flows)) - padding_seconds)
    until = datetime.datetime.fromtimestamp(float(max(f.last_seen_time for f in ssh_flows)) + padding_seconds)
    lines = _file_lines(log_file, since, until) if mode == MODE_FILE else _journal_lines(since, until)
    stats = _sshd_auth_stats(lines)

    for flow in ssh_flows:
        peer_ip = flow.src_ip if flow.dst_port == 22 else flow.dst_ip
        failed, accepted = stats.get(peer_ip, (0, False))
        if failed >= FAIL_THRESHOLD or (failed and not accepted):
            flow.label = MALICIOUS
            flow.attack_type = "ssh_brute_force"
