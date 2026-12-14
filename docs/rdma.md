# Malicious Flows per RDMA zum Arm

Stuft der Random Forest auf der DPA einen Flow als bösartig ein, kommt eine Kopie dieses Flows in den Speicher des Arm. Dort prüft ihn das große Modell nach.

Das Kopieren übernimmt die Netzwerkkarte (NIC) per **RDMA Write**. Die DPA erteilt nur den Auftrag und arbeitet sofort weiter.

| Datei | Wichtige Funktionen |
|---|---|
| [common.h](../huginn/src/common.h) | Konstanten, `struct pkt_ctx`, `struct malicious_flow_record` |
| [kernel.c](../huginn/src/device/kernel.c) (DPA) | `mal_report`, `sq_cq_poll` |
| [host.c](../huginn/src/host.c) (Arm) | `rdma_env_init`, `setup_malicious`, `mal_consumer` |

## Zusammenfassung

Die DPA legt den Flow-Record mit einer fortlaufenden Sequenznummer im Staging-Ring ab, schreibt einen Auftrag mit Quell- und Zieladresse in die Send Queue und benachrichtigt die Netzwerkkarte über die Doorbell. Diese kopiert den Record per RDMA Write in den Ring im Arm-Speicher und bestätigt der DPA den Abschluss über die Completion Queue, wodurch der Platz im Staging-Ring wieder frei wird. Der Consumer auf dem Arm fragt den jeweils nächsten Platz seines Rings ab und erkennt einen neuen Record daran, dass dieser die erwartete Sequenznummer trägt.

## Überblick

![RDMA Write von der DPA zum Arm](rdma_objekte.png)

(erzeugt mit [rdma_objekte.py](rdma_objekte.py))

Es gibt vier Ringe. Jede der 176 EUs (Hardware-Threads der DPA) hat ihren eigenen Satz, deshalb braucht es keine Locks.

| Ring | Liegt auf | Plätze | Inhalt | Schreibt | Liest |
|---|---|---|---|---|---|
| Staging-Ring `mal_stage` | DPA | 256 | die Flows | DPA | NIC |
| Send Queue `sq_ring` | DPA | 256 | Aufträge an die NIC | DPA | NIC |
| Completion Queue `sq_cq_ring` | DPA | 256 | Quittungen der NIC | NIC | DPA |
| Arm-Ring `rings[eu]` | Arm | 1024 | die Flows | NIC | Arm |

**Grundregel:** ein Flow = ein Auftrag = eine Quittung, alle mit derselben Nummer.

## Ablauf

Der Code ist hier vereinfacht.

**Die DPA verschickt** (`mal_report`):

```c
sq_cq_poll(c);                          // 1. Quittungen lesen, mal_ci erhöhen

if (mal_pi - mal_ci >= 256) return;     // 2. kein Platz frei? Flow verwerfen

stage[mal_pi & 255]     = flow;         // 3. Flow ablegen
stage[mal_pi & 255].seq = mal_pi + 1;   //    und nummerieren

sq_ring[mal_pi & 255] = {               // 4. Auftrag schreiben
    von:  stage[mal_pi & 255],
    nach: arm_ring[mal_pi & 1023]
};

mal_pi++;                               // 5. weiterzählen
doorbell(mal_pi);                       // 6. NIC starten
```

**Die NIC kopiert** (Hardware):

```c
arm_ring[...]   = stage[...];           // 7. Flow zum Arm kopieren
sq_cq_ring[...] = "fertig";             // 8. Quittung schreiben
```

**Der Arm liest** (`mal_consumer`):

```c
r = arm_ring[ci & 1023];                // 9. nächsten Platz ansehen

if (r.seq == ci + 1) {                  // 10. richtige Nummer? Dann neu
    handle_malicious(r);
    ci++;
}
```

Die Quittung aus Schritt 8 liest die DPA erst beim nächsten bösartigen Flow, wieder in Schritt 1.

## Die drei Zähler

| Zähler | Liegt auf | Bedeutung |
|---|---|---|
| `mal_pi` | DPA | so viele Flows hat die DPA verschickt |
| `mal_ci` | DPA | so viele hat die NIC bestätigt |
| `ci[eu]` | Arm | so viele hat der Arm gelesen |

Die Zähler laufen immer weiter. Erst `& 255` oder `& 1023` macht daraus einen Platz im Ring. Nach dem letzten Platz geht es wieder bei 0 los:

| Flow | Platz auf der DPA (`& 255`) | Platz auf dem Arm (`& 1023`) | `seq` |
|---|---|---|---|
| 44 | 44 | 44 | 45 |
| 256 | 0 | 256 | 257 |
| 300 | 44 | 300 | 301 |
| 1024 | 0 | 0 | 1025 |

Die DPA muss einen Flow nur bis zur Quittung aufheben, deshalb reichen 256 Plätze. Der größere Arm-Ring ist ein Puffer, falls der Arm kurz nicht hinterherkommt.

## Beispiel mit kleinen Ringen

Hier hat die DPA nur 4 Plätze und der Arm 8.

1. **A, B, C und D kommen** (Nummern 0 bis 3). Der Staging-Ring ist voll: `mal_pi = 4`, `mal_ci = 0`.

   ```
   DPA: [A] [B] [C] [D]
   ```

2. **Die NIC hat A und B kopiert** und für beide eine Quittung geschrieben.

   ```
   Arm: [A, seq 1] [B, seq 2] [ ] [ ] [ ] [ ] [ ] [ ]
   ```

3. **Der Arm liest.** In Platz 0 erwartet er `seq = 1`, in Platz 1 `seq = 2`. Beides stimmt. In Platz 2 erwartet er 3, findet aber 0, also ist dort noch nichts angekommen.

4. **E kommt** (Nummer 4). Die DPA liest die zwei Quittungen, `mal_ci` wird 2. Belegt sind noch 4 - 2 = 2 Plätze, also darf E auf Platz 0 (Rest von 4 / 4). Auf dem Arm kommt E in Platz 4 (Rest von 4 / 8). A wird auf der DPA überschrieben, liegt aber schon auf dem Arm.

   ```
   DPA: [E] [B] [C] [D]
   ```

5. **I kommt später** (Nummer 8) und landet auf dem Arm wieder in Platz 0. Dort liegt noch A mit `seq = 1`. Der Arm erwartet jetzt `seq = 9` und erkennt daran, ob I schon da ist.

## Woran erkennt man neue Einträge?

Ein RDMA Write gibt dem Empfänger nicht Bescheid. Beide Seiten müssen deshalb selbst nachsehen.

**Der Arm** vergleicht `seq` mit der erwarteten Nummer `ci + 1`:

| `seq` ist | Bedeutung | Reaktion |
|---|---|---|
| gleich | neuer Flow | verarbeiten |
| 0 | Platz wurde nie beschrieben | nächste EU |
| kleiner | alter Flow aus der vorigen Runde | nächste EU |
| größer | die DPA hat den Arm überholt | `mal_lost` erhöhen, aufholen, verarbeiten |

Das „plus 1“ ist nötig, weil der Ring anfangs mit Nullen gefüllt ist. So heißt 0 eindeutig „leer“.

**Die DPA** erkennt neue Quittungen am Owner-Bit. Die NIC wechselt es in jeder Runde: erst 0, dann 1, dann wieder 0. In welcher Runde die DPA ist, ergibt sich aus `mal_ci / 256`.

## Was übertragen wird

Pro Flow 92 Byte (`struct malicious_flow_record`):

| Byte | Feld | Inhalt |
|---|---|---|
| 0–79 | `f` | Kopie des ganzen `struct flow` |
| 80–81 | `score` | Bewertung, derzeit fest 1 |
| 82–83 | `eu` | welche EU gemeldet hat |
| 84–87 | `ts` | Zeitpunkt der Meldung |
| 88–91 | `seq` | Flow-Nummer plus 1 |

Die Kopie in den Staging-Ring ist nötig, weil die NIC erst später liest. Bis dahin kann sich der Eintrag in der Flow-Tabelle schon geändert haben.

**Ein Auftrag** (WQE, 64 Byte) besteht aus vier Teilen zu je 16 Byte:

| Teil | Inhalt |
|---|---|
| 0 | Art (`RDMA_WRITE`), Auftragsnummer, Verbindung, „Quittung immer“ |
| 1 | Ziel: Adresse im Arm-Ring und `mal_rkey` |
| 2 | Quelle: Adresse im Staging-Ring, `mal_lkey`, Länge 92 |
| 3 | unbenutzt |

**Aus einer Quittung** (CQE, 64 Byte) liest die DPA nur das Owner-Bit und den Opcode. Ein Opcode ab `0xd` bedeutet Fehler.

## Wenn es zu schnell geht

| Problem | Folge | Zähler |
|---|---|---|
| NIC zu langsam | Staging-Ring voll, die DPA verwirft neue Flows | `mal_dropped` |
| Arm zu langsam | ungelesene Flows werden überschrieben | `mal_lost` |
| Übertragung schlägt fehl | Flow kommt nicht an | `sq_errors` |

Die DPA erfährt nie, wie weit der Arm gelesen hat. Das ist Absicht, denn sie soll nicht auf den Arm warten.

`mal_dropped` und `sq_errors` werden von `collect_stats` eingesammelt, aber derzeit nicht ausgegeben.

## Aufbau beim Start

**Einmal** (`rdma_env_init`):

- Speicher für alle 176 Arm-Ringe anlegen, mit 0 füllen und für RDMA freigeben (`ibv_reg_mr`). Das liefert `mal_rkey`.
- Eigene Netzwerkadressen (GID und MAC) abfragen.

**Pro EU** (`setup_malicious`):

- Send Queue, Completion Queue und Staging-Ring im DPA-Speicher anlegen. Der Schlüssel für den Staging-Ring ist `mal_lkey`.
- Zwei Queue Pairs anlegen und verbinden: `dqp` sendet, `rqp` empfängt. Sie sind die beiden Enden einer Verbindung, ähnlich wie zwei Sockets.
- Adressen und Schlüssel in `pkt_ctx` eintragen. `create_handler` kopiert die Struktur danach auf die DPA.

## Hintergrund

**Warum RDMA und kein FlexIO Window?** Bei einem Window kopiert die DPA selbst und muss dabei warten. Gemessen wurden rund 0,3 GB/s gegenüber 9,6 GB/s mit RDMA (BlueField-3, 1 MiB DPA → Arm, siehe `VeloxFlowTests/micro_benchmarks/performance/dpamem_bench/RESULTS.md`). Der RDMA-Wert gilt für Lesen durch den Arm. Ein von der DPA beauftragter Write ist noch nicht gemessen.

**Warum ein Auftrag pro Flow?** Die erste Fassung fasste mehrere Flows zu einem Auftrag zusammen und ließ nur etwa jeden 16. Auftrag quittieren. Das spart Aufträge und Quittungen, brauchte aber sechs Zähler statt zwei auf der DPA. Wie viele Zyklen das Zusammenfassen spart, ist nicht gemessen.

**Warum die eigenen Adressen als Ziel?** `dqp` und `rqp` liegen auf derselben NIC, die Daten verlassen sie also nie (Loopback). Mit `fl = 1` oder einer MAC von 0 wurde im dpamem-Benchmark kein Auftrag je fertig. `GID_INDEX` muss auf die link-local GID zeigen, sonst stimmt die daraus abgeleitete MAC nicht.

**Warum ist `rqp` keine ibv-QP auf dem Arm?** Ab EU 32 schlug `ibv_create_qp` mit `ENOMEM` fehl, vermutlich weil jede Arm-QP mit Send Queue eine eigene Doorbell-Seite braucht. Die FlexIO-QP kommt ohne aus. Bei einem RDMA Write braucht der Empfänger ohnehin keine Queue.

## Parameter

| Konstante | Wert | Wirkung |
|---|---|---|
| `LOG_SQ_DEPTH` | 8 | 256 Plätze in den drei DPA-Ringen. Darf nicht größer sein als `LOG_MAL_RING` |
| `LOG_MAL_RING` | 10 | 1024 Plätze im Arm-Ring |
| `GID_INDEX` | 0 | Index der link-local GID von `mlx5_2` |

| Speicherbedarf | pro EU | 176 EUs |
|---|---|---|
| Staging-Ring (DPA) | 23 KiB | 4,0 MiB |
| Send Queue und Completion Queue (DPA) | 32 KiB | 5,5 MiB |
| Arm-Ring (Arm) | 92 KiB | 15,8 MiB |

## Grenzen

- **Reihenfolge:** Der Arm nimmt an, dass `seq` als letztes Feld auch zuletzt ankommt. Normalerweise stimmt das, RDMA garantiert es aber nicht.
- **Überschreiben beim Lesen:** Der Arm liest direkt im Ring. Überholt ihn die DPA genau dabei, können alte und neue Daten gemischt sein.
- **Mehrfachmeldungen:** Ein bösartiger Flow wird alle 8 Pakete erneut gemeldet. `mal_received` zählt also Meldungen, nicht verschiedene Flows.
- **Fehler sind endgültig:** Nach einem Übertragungsfehler funktioniert die Verbindung dieser EU nicht mehr. Eine Wiederherstellung gibt es nicht.
- **Gleiches Speicherlayout:** Arm und DPA übersetzen `common.h` mit verschiedenen Compilern. Dass beide dieselben Feldpositionen verwenden, prüft derzeit kein `_Static_assert`.

## Stand (2026-12-13)

- Die Logik in `kernel.c` ist mit nachgebildeten FlexIO-Funktionen und einer simulierten NIC getestet, auch mit vollem Ring, langsamem Arm, Zählerüberlauf und Übertragungsfehlern.
- DPA- und Host-Code übersetzen im Devcontainer (x86) ohne Warnungen. Die Feldpositionen von `struct malicious_flow_record` sind für die DPA (BlueField-3) und den Host geprüft und gleich.
- Auf der BlueField ist diese Fassung noch nicht gelaufen.
