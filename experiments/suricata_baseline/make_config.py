#!/usr/bin/env python3
"""Erzeugt suricata.yaml fuer den Huginn-Vergleich aus der Distributions-Config.

Ersetzt ganze Top-Level-Abschnitte textuell (kein PyYAML auf der BF-3):
  - outputs:   nur eve.json mit alert + stats (kein flow/http/dns-Logging, das
               wuerde den Durchsatz verfaelschen; Huginn loggt auch nur Alarme)
  - af-packet: Capture auf der SF-Netdev, auf die OVS p0 spiegelt (dieselben
               Pakete, die Huginn auf der DPA sieht)
  - stats:     Intervall 1 s
und setzt HOME_NET auf den Server aus longrun.pcap.

Nutzung: make_config.py <threads> <out.yaml>
"""
import re
import sys
from pathlib import Path

SRC = Path("/etc/suricata/suricata.yaml")
HERE = Path(__file__).resolve().parent
IFACE = "enp3s0f0s0"
HOME_NET = "[37.60.229.253]"

threads = sys.argv[1]
out = Path(sys.argv[2])

SECTIONS = {
    "outputs": f"""outputs:
  - eve-log:
      enabled: yes
      filetype: regular
      filename: eve.json
      types:
        - alert:
            tagged-packets: no
        - stats:
            totals: yes
            threads: no
            deltas: no
""",
    "af-packet": f"""af-packet:
  - interface: {IFACE}
    threads: {threads}
    cluster-id: 99
    cluster-type: cluster_flow
    defrag: yes
    use-mmap: yes
    tpacket-v3: yes
    ring-size: 100000
    block-size: 1048576
    checksum-checks: no
""",
    "stats": """stats:
  enabled: yes
  interval: 1
""",
    "rule-files": f"""rule-files:
  - suricata.rules
  - {HERE / 'custom.rules'}
""",
}

text = SRC.read_text()
lines = text.splitlines(keepends=True)
result, skip = [], False
for line in lines:
    m = re.match(r"^([A-Za-z][\w-]*):", line)
    if m:  # neuer Top-Level-Abschnitt
        key = m.group(1)
        skip = key in SECTIONS
        if skip:
            result.append(SECTIONS.pop(key))
            continue
    if not skip:
        result.append(line)
assert not SECTIONS, f"Abschnitte nicht gefunden: {list(SECTIONS)}"

text = "".join(result)
text, n = re.subn(r'^(\s+HOME_NET:).*$', rf'\1 "{HOME_NET}"', text, count=1, flags=re.M)
assert n == 1
text, n = re.subn(r'^runmode:.*$|^#runmode:.*$', "runmode: workers", text, count=1, flags=re.M)
assert n == 1
out.write_text(text)
print(f"{out}: threads={threads} iface={IFACE} HOME_NET={HOME_NET}")
