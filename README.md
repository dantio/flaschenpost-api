# flaschenpost-api

Inoffizieller **Lesezugriff** auf [Flaschenpost](https://www.flaschenpost.de): Liefergebiet,
Kategorien, Artikel, Preise und Grundpreise — ohne Konto, ohne Token, ohne Abhängigkeiten.
Eine einzelne Python-Datei, nur Standardbibliothek.

Flaschenpost ist längst kein Getränkelieferant mehr: Von 16 Oberkategorien sind elf Lebensmittel
und Drogerie. Wer mehrere Lieferdienste nutzt, will Grundpreise vergleichen können (€/kg, €/l,
€/Stück) — und genau dafür fehlte ein Werkzeug, weil es keine offizielle Schnittstelle gibt.

## Schnellstart

```bash
./flaschenpost.py --plz 10115                      # liefert er dorthin, zu welchen Bedingungen?
./flaschenpost.py --plz 10115 --kategorien         # Kategoriebaum mit IDs
./flaschenpost.py --plz 10115 --unterkategorie 547 # alle Artikel aus „Obst"
./flaschenpost.py --plz 10115 --artikel 26678      # ein Artikel nach Shop-Nummer
./flaschenpost.py --plz 10115 --suche kaki         # Namenssuche über den Katalog
./flaschenpost.py --selftest                       # ohne Netz
```

```
$ ./flaschenpost.py --plz 10115 --unterkategorie 547 | head -4
  26708  Tafeltrauben hell kernlos                      2.49 €       4.98 €/kg
  26750  Clementinen                                    2.49 €       2.49 €/kg
  26672  Banane                                         0.39 €      0.39 €/stk
  26678  Kaki                                           0.69 € (statt 0.99 €)      0.69 €/stk
```

Als Bibliothek:

```python
from flaschenpost import Flaschenpost, liefergebiet

gebiet = liefergebiet("10115")          # -> Lager 36, MBW 29 €, Lieferkosten gestaffelt
shop = Flaschenpost(gebiet.lager)
for p in shop.artikel(26678):
    print(p.name, p.preis_eur, p.grundpreis())   # Kaki 0.69 (0.69, 'stk')
```

Python ≥ 3.11, keine Abhängigkeiten. Mit [uv](https://docs.astral.sh/uv/) läuft die Datei direkt
(`#!/usr/bin/env -S uv run --script`).

## Was es kann — und was es absichtlich nicht kann

**Kann:** Liefergebiet, Kategoriebaum, Artikel je Unterkategorie / Nummer / Marke, laufende
Rabattaktionen, Namenssuche (lokal über den Katalog), Normalisierung auf Preis, Streichpreis,
Packungsgröße, Verfügbarkeit, Tiefstpreis der letzten 30 Tage und **Grundpreis in €/kg, €/l,
€/Stück**.

**Kann nicht, und soll es nicht:** keine Anmeldung, kein Warenkorb, keine Lieferfenster, keine
Bestellung, kein Checkout.

Das ist eine Entscheidung, keine Lücke. Der Shop teilt sich sauber in zwei Hälften: Die
Produktdaten antworten jedem Besucher ohne Schlüssel. Alles Konto-Nahe liegt hinter einem
API-Management-Gateway, dessen Abo-Schlüssel dem Shop gehört und seinem Browser-Client mitgegeben
wird. Diesen Schlüssel zu benutzen wäre ein anderer Schritt als eine öffentliche JSON-Antwort zu
lesen — darum bleibt diese Hälfte außen vor. Folge: Dieses Projekt braucht **kein einziges
Geheimnis** und kann keins verlieren. Patches, die Anmeldung, Warenkorb oder Bestellung
nachrüsten, werden nicht übernommen.

Details, Messwerte und Eigenheiten der API: **[API.md](API.md)**.

## Grenzen und Risiken, nüchtern

* **Inoffiziell.** Kein Vertrag, keine Zusage, keine Versionierung. Ein Deployment kann die Pfade
  ändern, und dann steht das hier still. Nichts davon darf also kritisch sein.
* **AGB.** Automatisierter Zugriff ist in Shop-AGB regelmäßig untersagt. Das ist eine
  Vertragsfrage zwischen Nutzer und Shop, keine Umgehung eines Schutzmechanismus: Es gibt hier
  **keine Bot-Abwehr und kein CAPTCHA** zu überwinden, die Daten werden jedem Besucher
  ausgeliefert. Wer das Werkzeug benutzt, trifft diese Abwägung selbst.
* **Datenbankrecht.** Gedacht für einzelne Artikel und Unterkategorien zum eigenen Gebrauch —
  nicht für Vollkopien des Katalogs, nicht für Weiterverkauf von Preisdaten. Dieses Repo
  veröffentlicht **Code, keine Daten**: die eine beiliegende Beispielantwort
  (`fixtures/kaki.json`) dient dem netzfreien Selbsttest.
* **Höflichkeit ist eingebaut, bitte nicht ausbauen.** Ein Aufruf zur Zeit, mindestens 0,5 s
  Abstand, 6-Stunden-Cache, generischer User-Agent. Wer das abschaltet, wird zum Problem für
  einen Dienst, der freiwillig offen antwortet.

**An Flaschenpost, falls das hier jemand liest:** Der schönste Ausgang für dieses Repo ist, dass
es überflüssig wird. Ein Mitbewerber (Knuspr) betreibt einen offiziellen MCP-Server mit OAuth und
abgestuften Rechten — der Laden sieht dort, wer zugreift, kann begrenzen und abschalten. Das ist
für beide Seiten besser als nachgebaute Clients. Bei Interesse oder Einwänden: einfach ein Issue
aufmachen.

## Stand

Gemessen am 05.12.2026, gegengeprüft an zwei Lagern. Selbsttest: 19 Prüfungen, alle grün
(Einheiten-Logik und Normalisierung gegen `fixtures/kaki.json`, ohne Netz).

Nächste Schritte:

1. Ausgabe in ein Format, das ein Grundpreisvergleich über mehrere Läden direkt annehmen kann.
2. Marken-IDs erschließen (`brand_id` ist dokumentiert, aber die IDs kennt nur der Shop).
3. Gewichtsware: „Bund", „Stück", „ca. 500 g" sind teils nicht vergleichbar — bewusst `None`
   statt geraten, könnte aber besser werden.

## Lizenz

MIT, siehe [LICENSE](LICENSE). Kein Bezug zu, keine Unterstützung durch und keine Zusammenarbeit
mit der Flaschenpost SE; „flaschenpost" ist deren Marke und steht hier nur beschreibend.
