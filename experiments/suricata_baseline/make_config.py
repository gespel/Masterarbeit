#!/usr/bin/env python3
"""Erzeugt suricata.yaml fuer den Huginn-Vergleich aus der Distributions-Config.

Ersetzt ganze Top-Level-Abschnitte textuell (kein PyYAML auf der BF-3):
  - outputs:   nur eve.json mit alert + stats (kein flow/http/dns-Logging, das
               wuerde den Durchsatz verfaelschen; Huginn loggt auch nur Alarme)
  - af-packet: Capture auf der SF-Netdev, auf die OVS p0 spiegelt (dieselben
               Pakete, die Huginn auf der DPA sieht)
  - stats:     Intervall 1 s
und setzt HOME_NET auf den Server aus longrun.pcap sowie die
Tuning-Werte FLOW_TUNING und MAX_PENDING_PACKETS.

Nutzung: make_config.py <threads> <out.yaml> [rules] [cluster]
  rules:   full    = ET Open + custom.rules (Default)
           minimal = nur die zu Huginn aequivalenten SSH-Regeln (minimal.rules)
           none    = keine Regeln (Obergrenze von Capture/Decode/Flow/Stream)
  cluster: flow = cluster_flow (Software-Hash, Default)
           qm   = cluster_qm (ein Thread pro RSS-Queue der NIC; threads = Queues)
           dpdk = DPDK-Capture statt AF_PACKET (Suricata 8 aus SURICATA8_DIR,
                  Kernel-Bypass, RSS in Hardware, Vectorscan als MPM)
"""
import re
import sys
from pathlib import Path

SURICATA8_DIR = Path("/home/ubuntu/suricata-build/suricata-8.0.9")
DPDK_DEV = "mlx5_core.sf.2"  # Auxiliary-Device der SF (= enp3s0f0s0), dieselbe wie Huginn
HERE = Path(__file__).resolve().parent
IFACE = "enp3s0f0s0"
HOME_NET = "[37.60.229.253]"
# Tuning fuer den Suricata-Best-Case, einzeln gemessen bei 20 Mpps und ~1 Mio. gleichzeitigen Flows:
#   hash-size 65536 -> 1048576: DPDK 1.8 -> 3.4 Mpps, AF_PACKET (14 Thr.) 1.8 -> 2.3-2.5 Mpps
#   memcap: Default 128 MB war voll; max-pending-packets: Effekt nur im Rahmen der Streuung
# Bewusst NICHT gesetzt: stream.memcap (bei 2 GB bricht DPDK auf ~0 Mpps ein), detect.profile high,
# CPU-Affinitaet bei AF_PACKET (beide langsamer), jemalloc, hash-size 4M (kein Gewinn).
FLOW_TUNING = {"memcap": "2gb", "hash-size": "1048576", "prealloc": "1000000"}
MAX_PENDING_PACKETS = 8192


def write_config(threads, out, rules="full", cluster="flow"):
    out = Path(out)
    dpdk = cluster == "dpdk"
    SRC = SURICATA8_DIR / "suricata.yaml" if dpdk else Path("/etc/suricata/suricata.yaml")
    RULE_FILES = {
        "full": ["suricata.rules", str(HERE / "custom.rules")],
        "minimal": [str(HERE / "minimal.rules")],
        "none": [],
    }[rules]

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
    cluster-type: cluster_{cluster}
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
        "dpdk": f"""dpdk:
  eal-params:
    proc-type: primary
    allow: ["auxiliary:{DPDK_DEV}"]
    huge-dir: /dev/hugepages2M
    file-prefix: suricata
  interfaces:
    - interface: {DPDK_DEV}
      threads: {threads}
      promisc: true
      multicast: true
      checksum-checks: false
      checksum-checks-offload: false
      mtu: 1500
      vlan-strip-offload: false
      rss-hash-functions: auto
      linkup-timeout: 0
      mempool-size: auto
      mempool-cache-size: auto
      rx-descriptors: 4096   # auto = Maximum -> zu viel zusammenhaengender Hugepage-Speicher
      tx-descriptors: 256    # IDS-Modus sendet nicht
      copy-mode: none
      copy-iface: none
""",
        # DPDK-Runmode verlangt feste Affinitaet: Kern 0 Management, Worker exklusiv ab Kern 1
        "threading": f"""threading:
  set-cpu-affinity: yes
  autopin: no
  cpu-affinity:
    management-cpu-set:
      cpu: [ 0 ]
    receive-cpu-set:
      cpu: [ 0 ]
    worker-cpu-set:
      cpu: [ "1-{threads}" ]
      mode: "exclusive"
      prio:
        default: "high"
""",
        "unix-command": """unix-command:
  enabled: no
""",
        "rule-files": "rule-files:" + ("".join(f"\n  - {r}" for r in RULE_FILES) or " []") + "\n",
    }

    if not dpdk:
        for k in ("dpdk", "threading", "unix-command"):
            SECTIONS.pop(k)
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
    flow = re.search(r'^flow:\n(?:[ #].*\n|\n)*', text, flags=re.M)
    section = flow.group(0)
    for key, value in FLOW_TUNING.items():
        section, n = re.subn(rf'^(  {key}:).*$', rf'\g<1> {value}', section, count=1, flags=re.M)
        assert n == 1, key
    text = text[:flow.start()] + section + text[flow.end():]
    text, n = re.subn(r'^#?\s*max-pending-packets:.*$', f"max-pending-packets: {MAX_PENDING_PACKETS}", text, count=1, flags=re.M)
    assert n == 1
    if dpdk:  # Suricata 8 wurde nicht installiert: Regeln/Configs der apt-Installation nutzen
        text = text.replace("/opt/suricata-8/var/lib/suricata/rules", "/var/lib/suricata/rules")
        text = text.replace("/opt/suricata-8/etc/suricata/", "/etc/suricata/")
        text = text.replace("/opt/suricata-8/var/log/suricata/", "/tmp/")
    out.write_text(text)
    print(f"{out}: threads={threads} rules={rules} cluster={cluster} iface={IFACE} HOME_NET={HOME_NET}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    write_config(sys.argv[1], sys.argv[2], *sys.argv[3:5])
