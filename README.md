# Home Assistant – PV, Warmwasser & GrowZelt

Meine Home-Assistant-Konfiguration als öffentliche Referenz: drei Speicher, ein Warmwasser-Zeitplan und ein klimageregeltes GrowZelt. Dazu ein Satz Wächter-Automationen, die auch dann Alarm schlagen, wenn das Problem in Home Assistant selbst liegt.

> **Kein Plug-and-play.** Entity-IDs, Schwellen und Zeiten passen zu genau dieser Anlage. Das Repo ist zum Lesen, Abschauen und Diskutieren gedacht, nicht zum Einspielen.

![Energieportal](screenshots/energieportal.png)
<!-- Platzhalter: Screenshot Energieportal -->

---

## Inhalt

- [Überblick](#überblick)
- [Hardware & Basis](#hardware--basis)
- [Säule 1: PV & Speicher](#säule-1-pv--speicher)
- [Säule 2: Warmwasser](#säule-2-warmwasser)
- [Säule 3: GrowZelt](#säule-3-growzelt)
- [Wächter-Logik](#wächter-logik)
- [Lehren aus dem Betrieb](#lehren-aus-dem-betrieb)
- [Integrationen](#integrationen)
- [Repo-Struktur](#repo-struktur)
- [Wie das Repo aktualisiert wird](#wie-das-repo-aktualisiert-wird)

---

## Überblick

| Säule | Aufgabe | Kern |
|---|---|---|
| **PV & Speicher** | Eigenverbrauch maximieren, nachts aus den Speichern versorgen | Dachanlage mit Hybridspeicher (Modbus TCP), zwei AC-gekoppelte Batteriesysteme an Shelly-Steckern |
| **Warmwasser** | Elektroboiler nach Zeitfenstern heizen | 3 frei einstellbare Fenster + Boost, zustandsbasiert statt flankenbasiert |
| **GrowZelt** | Luftfeuchte halten, Kompressor schonen | Entfeuchter-Automatik mit Hysterese, Wiederanlaufsperre und Störungserkennung über den Stromverbrauch |

Darüber liegt eine **Überwachungsschicht**: Wächter melden ausgefallene Sensoren, ausgefallene Integrationen, deaktivierte Kernautomationen und Drift in der Energiebilanz per Push und persistenter Benachrichtigung.

---

## Hardware & Basis

- **Home Assistant OS** auf einem Dell Wyse 5070 Thin Client (Celeron J4105, 8 GB RAM, SSD per USB)
- **Zigbee** über ZHA mit SONOFF ZBDongle-E
- Apps (früher „Add-ons“): Samba share, Studio Code Server, Terminal & SSH
- Frontend: native Karten, ergänzt um [power-flow-card-plus](https://github.com/flixlix/power-flow-card-plus) und [ApexCharts](https://github.com/RomRider/apexcharts-card) (HACS)

---

## Säule 1: PV & Speicher

| Komponente | Anbindung | Rolle |
|---|---|---|
| Dachanlage mit Ampere.StoragePro (FoxESS-basiert) + Chint DTSU666 | Modbus TCP, HACS `ampere_modbus` | misst Erzeugung, Speicher **und den Netzpunkt des ganzen Hauses** |
| „Turm“: Hoymiles HMS-1600-4T mit 2× HiBattery | Hoymiles-Cloud (HACS) + Shelly Plug S G3 | eigene PV, lädt ausschließlich aus dieser |
| „Speicher 3“: 1× HiBattery | Hoymiles-Cloud + Shelly Plug S G3 | lädt nur bei echtem PV-Überschuss, speist nachts ein |

**Abgeleitete Größen** (alle als UI-Helfer, siehe [`ui-export/helpers/`](ui-export/helpers/)):
- Netzbezug und Einspeisung getrennt aus dem vorzeichenbehafteten Netzwert, als Riemann-Integral in kWh
- Hausverbrauch als Bilanz aus Dach-PV, Dachspeicher, Netz und den beiden AC-Speichern
- Autarkiegrad und Eigenverbrauchsquote seit Mitternacht
- Tageszähler (`utility_meter`) mit eigener „Gestern“-Kette über `input_number`

**Speicher 3 – Überschussladung** ([`automations.yaml`](config/automations.yaml), „Solar: Ueberschussladung Speicher 3“):
- Ladefenster 11:30–19:00: Stecker an bei > 1100 W Überschuss (der Speicher zieht fest ~1 kW; darunter käme die Differenz aus dem Netz)
- 17:00–19:00: bei Netzbezug ab
- 19:00–11:30: Stecker an, das Gerät speist nach eigenem Programm ein
- 10-Minuten-Check, der in **beide Richtungen** nachholt (siehe [Lehren](#lehren-aus-dem-betrieb))
- eigener Zweig für „Shelly wieder erreichbar, steht aber auf aus“ im Nachtfenster
- Zwangsladung per `input_boolean`

**Turm – Sicherheitsnetz:** hält den Stecker dauerhaft an und schaltet ihn zurück, falls er aus ist (WLAN-Ausfall, Stromausfall, Handbedienung). Einen Tiefentladeschutz in Home Assistant gibt es bewusst nicht mehr, die Begründung steht unter [Lehren](#lehren-aus-dem-betrieb).

---

## Säule 2: Warmwasser

Elektroboiler an einem Shelly Plug S G3. Die Automation „Warmwasser Keller: Zeitplan (3 Fenster)“:

- drei Zeitfenster über `input_datetime`-Helfer, direkt im Dashboard einstellbar, auch über Mitternacht
- **Boost**-Schalter hält den Boiler außerhalb der Fenster an
- **zustandsbasiert**: Geprüft wird zu jeder Schaltzeit, nach HA-Start, bei Änderung einer Uhrzeit, wenn der Shelly wieder erreichbar ist, und alle 5 Minuten. Verpasste Schaltzeiten werden nachgeholt.
- geschaltet wird nur, wenn der Shelly `on`/`off` meldet, nie bei `unavailable`

Dasselbe Muster (Uhrzeit-Helfer + periodische Soll/Ist-Prüfung) steuert auch die Anzuchtlampe.

---

## Säule 3: GrowZelt

![Grow-Dashboard](screenshots/grow.png)
<!-- Platzhalter: Screenshot Grow-Dashboard -->

| Komponente | Anbindung |
|---|---|
| Mars Hydro Controller mit Temperatur-/Feuchtesensor | MarsPro (MQTT) |
| Entfeuchter Brandson 10 L | Tuya Cloud |
| Zigbee-Messstecker (TS011F) vor dem Entfeuchter | ZHA |
| Shelly Plug PM Gen3 für das ganze Zelt | Shelly |

### Entfeuchter-Automatik mit Kompressorschutz

Prioritäten in genau dieser Reihenfolge: **1. Kompressor schonen, 2. Strom sparen, 3. Feuchte unter 58 % halten.**

- **Hysterese** 57 % ein / 52 % aus, jeweils mit 1 Minute Bestätigung. Ein breites Band bedeutet wenige Starts und lange Laufzeiten. Der Stromverbrauch hängt kaum an der Taktung, sondern an der mittleren Zeltfeuchte.
- **Wiederanlaufsperre 5 Minuten**: Eingeschaltet wird nur, wenn das Gerät mindestens 5 Minuten aus war (Druckausgleich im Kältekreis). Ein eigener Trigger `sperre_abgelaufen` holt ein gesperrtes Einschalten nach.
- **Geregelt wird nach dem Zeltsensor, nicht nach dem Gerät**: Direkt nach dem Einschalten und im 10-Minuten-Check wird der Modus `continuous` erzwungen. Im Modus „dehumidify“ würde der Entfeuchter nach seinem eigenen Bodensensor regeln, der 5–11 Punkte zu niedrig misst.
- **Verfügbarkeits-Guards**: keine Schaltbefehle bei `unavailable`/`unknown` (Tuya-Cloud-Aussetzer)
- **Periodik mit Sekunden-Versatz** (`xx:x0:37`): Die Tuya-Cloud hat Befehle genau zur vollen Stunde mehrfach abgelehnt, zu anderen Zeiten nie.

### Störungserkennung über den Stromverbrauch

`binary_sensor.growzelt_entfeuchter_gestort` ist an, wenn
- die Tuya-Entität fehlt oder `unavailable` ist,
- der Messstecker aus oder nicht erreichbar ist, oder
- Tuya „an“ meldet, der Stecker aber unter 20 W misst (Tank voll oder Standby; im Betrieb ~130–150 W).

Statistik dazu: Starts und Laufzeit pro Tag (`history_stats`), Monatsverbrauch und -kosten des Grow-Bereichs.

---

## Wächter-Logik

Alle Wächter folgen demselben Muster:

| Element | Umsetzung |
|---|---|
| Grundlage | ein Template-Binärsensor mit `device_class: problem` |
| Alarm | Push (Companion-App) **und** persistente Benachrichtigung mit fester `notification_id` |
| Kein Spam | `tag` + `alert_once: true`: Wiederholungen aktualisieren die Karte lautlos |
| Entwarnung | `persistent_notification.dismiss` + `clear_notification`: beides räumt sich selbst weg |
| Sicherheitsnetz | 30-Minuten-Check für verpasste Zustandswechsel (z. B. rund um einen Neustart) |

| Wächter | Erkennt |
|---|---|
| **Kernautomationen deaktiviert** | eine der 8 tragenden Automationen ist länger als 5 Min. nicht `on` (z. B. Fehltoggle im Dashboard). Er überwacht damit auch die anderen Wächter. |
| **GrowZelt Feuchtesensor eingefroren** | Wert seit > 30 Min. unverändert oder > 10 Min. `unavailable`. Bewusst `last_changed` statt `last_reported`, weil eine eingefrorene Integration den alten Wert weiter melden kann. |
| **GrowZelt Entfeuchtung** | Stufe 1: Entfeuchter gestört (s. o.), Stufe 2: Zelt > 58 % für 5 Min. |
| **Dach-Integration ausgefallen** | Modbus-Integration liefert 10 Min. keine Werte. Ohne sie sind Speicherlogik und alle Energie-Integrale blind. |
| **Einspeisung Nacht Drift** | nächtliche Einspeisung 00:00–06:00 über einem `utility_meter` mit Tarifen |

### Drift-Wächter: drei unterscheidbare Lagen

Leitsatz: **Kein Ausfall darf wie ein plausibler Messwert aussehen.**

1. **> 0,5 kWh**: echte Drift (Basis gemessen ~0,08 kWh/Nacht)
2. **0 oder unbekannt**: keine Messung (Tarifumschaltung um 23:00 hat nicht gegriffen oder HA war nachts aus)
3. **> 3 kWh** irgendwann am Tag: Der Tarif hängt auf „nacht“ (06:00-Umschaltung ausgefallen)

Lage 2 ist bewusst als **Negation** von `numeric_state above: 0.01` formuliert, nicht als `below`. Eine `numeric_state`-Bedingung trifft auf `unknown` nie zu, ein `below` würde den Ausfall also stillschweigend übergehen.

---

## Lehren aus dem Betrieb

- **`numeric_state`-Trigger sind Flanken.** Wird eine Schwelle *vor* Fensterbeginn überschritten und fällt danach nie darunter, feuert nichts mehr. Ausgerechnet an den sonnigsten Tagen blieb dadurch ein Speicher ungeladen. Konsequenz: Jede periodische Prüfung schaltet in **beide** Richtungen.
- **Cloud-Fehlwerte:** Die Hoymiles-Cloud meldet zuverlässig jede Nacht um Mitternacht kurz 0 % SoC. Ein HA-Tiefentladeschutz hat deshalb nie eine Tiefentladung verhindert (das BMS begrenzt selbst bei ~9 %), aber regelmäßig fälschlich abgeschaltet. Er wurde entfernt. Regel: nie auf einen einzelnen Cloud-Messwert schalten.
- **Reihenfolge beim Tagesreset:** Alle `input_number.set_value` für die „Gestern“-Werte müssen *vor* `utility_meter.reset` stehen, sonst wird eine 0 gesichert.
- **`last_period` ist keine verlässliche Gestern-Quelle**, wenn der Zähler einmal die Quelle gewechselt hat (Einheitenrest, Faktor 1000).
- **`utility_meter` bei Quellwechsel:** Der Zählerstand bleibt und übernimmt die neue Einheit. Danach `utility_meter.reset` und die Statistik korrigieren.
- **Availability-Templates** an allen abgeleiteten Leistungssensoren: Fällt die Quelle aus, liefern sie `unavailable` statt einer glaubwürdigen 0.

---

## Integrationen

| Integration | Zweck |
|---|---|
| `ampere_modbus` (HACS) | Ampere.StoragePro / FoxESS über Modbus TCP |
| `hoymiles_cloud` (HACS) | Turm und Speicher 3 (nur lesend; geschaltet wird über die Shellys) |
| Shelly | Plug S G3 (Speicher, Warmwasser), Plug PM Gen3 (GrowZelt) |
| ZHA | Zigbee-Messstecker TS011F |
| Tuya | Entfeuchter |
| MarsPro | Grow-Controller und Zeltsensor |
| Mobile App | Push-Benachrichtigungen |
| FRITZ!Box | Netzwerkstatus |

---

## Repo-Struktur

```
config/                     # YAML-Dateien aus /config, bereinigt
  configuration.yaml
  automations.yaml
ui-export/                  # aus dem UI-Speicher exportiert – nur zur Ansicht
  dashboards/               # Energieportal, Grow-Dashboard
  helpers/                  # Template-Sensoren, utility_meter, Riemann, history_stats, input_*
screenshots/
tools/
  ha_export.py              # Export, Bereinigung, Scan
  update-repo.sh            # Export -> Scan -> Diff -> Rückfrage -> Push
  export.example.json       # Vorlage für die private Konfiguration
```

Vieles ist in Home Assistant über die Oberfläche angelegt (Dashboards, Template-Helfer, Zähler) und liegt deshalb nicht als YAML vor. `ui-export/` macht diese Inhalte lesbar, ist aber **nicht direkt ladbar**.

---

## Wie das Repo aktualisiert wird

`tools/update-repo.sh` läuft in der Terminal-App auf dem HA-Host:

1. **Export:** Whitelist-Dateien aus `/config` und ausgewählte Inhalte aus `.storage` (nur lesend) werden in einen getrennten Klon geschrieben.
2. **Bereinigung:** Ersetzungen und Ausschlüsse aus einer **privaten** Konfigurationsdatei außerhalb des Repos.
3. **Scan als harte Sperre:** IPs, MAC-Adressen, E-Mail, Tokens, IDs, Koordinaten, Hostnamen und private Stichwörter. Bei einem Fund bricht das Skript ab.
4. **Diff und Rückfrage:** Gepusht wird nur nach ausdrücklicher Bestätigung.

Die `.gitignore` arbeitet nach dem Whitelist-Prinzip: Alles ist ausgeschlossen, was nicht ausdrücklich freigegeben ist. `secrets.yaml`, `.storage/`, die Datenbank, Logs und Backups kommen so nie ins Repo.

---

## Lizenz

[MIT](LICENSE). Übernehmen, anpassen, verbessern. Über Hinweise auf Fehler freue ich mich.
