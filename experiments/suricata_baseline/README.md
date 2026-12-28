# Suricata-Baseline vs. Huginn

Vergleicht den Durchsatz von Suricata auf den ARM-Kernen des BlueField-3 mit Huginn auf der DPA.
Beide Systeme bekommen denselben gespiegelten Traffic (OVS-Mirror `p0` -> SF `enp3s0f0s0`).
Sie dürfen deshalb nicht gleichzeitig laufen.

## Voraussetzungen (auf dem BF-3)

- Python 3 (nur Standardbibliothek), `ethtool`, `sudo`
- Suricata 7 (apt) für `flow`/`qm`, Suricata 8 mit DPDK unter `/home/ubuntu/suricata-build/suricata-8.0.9` für `dpdk`
- Gebautes Huginn in `../../huginn`
- Nur für den Plot: `matplotlib`, `cmcrameri`

## Nutzung

```bash
./run.py suricata -t 14 -r full -c flow -d 30   # ein Suricata-Lauf
./run.py huginn -d 30                           # ein Huginn-Lauf
./run.py sweep -d 30 -m 1000                    # komplette Messreihe + Plot (ca. 20 min)
python3 plot_results.py                         # Plot neu erzeugen
```

| Option | Bedeutung | Default |
|---|---|---|
| `-t` | Worker-Threads (= ARM-Kerne) | 4 |
| `-d` | Messfenster in Sekunden (nach dem Laden der Regeln) | 30 |
| `-r` | `full` (ET Open + `custom.rules`), `minimal` (`minimal.rules`, SSH wie Huginn), `none` | full |
| `-c` | `flow` (AF_PACKET, Software-Hash), `qm` (AF_PACKET, RSS-Queues), `dpdk` (Suricata 8) | flow |
| `-o` | Ausgabeverzeichnis | `results/<datum>_<variante>` |
| `-m` | `sweep` bricht ab, wenn weniger kpps ankommen | 1000 |

Das Skript läuft als normaler Benutzer und holt Root-Rechte selbst per `sudo`.
Die Varianten der Messreihe stehen in `SWEEP_VARIANTS` in `run.py`.

## Dateien

- `run.py`: startet die Systeme, misst und schreibt `summary.json`
- `make_config.py`: erzeugt `suricata.yaml` aus der Distributions-Config (nur eve.json mit alert und stats, Stats-Intervall 1 s, `HOME_NET`, Tuning für den Suricata-Best-Case)
- `plot_results.py`: erzeugt `throughput.pdf`/`.png` aus `results/*/summary.json`
- `custom.rules`, `minimal.rules`: zusätzliche bzw. Huginn-äquivalente Regeln

## Kennzahlen in `summary.json`

| Feld | Quelle |
|---|---|
| `offered_kpps` | `rx_vport_unicast_packets` der SF (ethtool), also das, was ankommt |
| `processed_kpps` | Suricata: `decoder.pkts`; Huginn: Median der `million pkt/s`-Ausgaben |
| `kernel_drop_pct` | AF_PACKET `kernel_drops` bzw. DPDK `imissed + no_mbufs` |
| `nic_drop_pct` | `rx_out_of_buffer` (ethtool) |
| `lost_pct` | Anteil der angebotenen Pakete, die nicht dekodiert wurden |
| `arm_cores_used` | CPU-Zeit des Prozesses / Messfenster |
| `system_cores_busy` | belegte Kerne systemweit (`/proc/stat`) |
