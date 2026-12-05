# flaschenpost-api

Inoffizieller **Lesezugriff** auf Flaschenpost: Liefergebiet, Kategorien, Artikel, Preise und
Grundpreise — ohne Konto, ohne Token, ohne Abhängigkeiten. Privat gebaut, um Flaschenpost im
Preisvergleich neben Knuspr und Picnic stellen zu können (Hintergrund: das Domowoi-Projekt).

Flaschenpost ist längst kein Getränkelieferant mehr: Von 16 Oberkategorien sind elf Lebensmittel
und Drogerie, und einzelne Posten liegen deutlich unter dem Hauptladen. Genau das soll messbar
werden, statt geschätzt.

## Schnellstart

```bash
./flaschenpost.py --plz 16547                      # liefert er hierher, zu welchen Bedingungen?
./flaschenpost.py --plz 16547 --kategorien         # Kategoriebaum mit IDs
./flaschenpost.py --plz 16547 --unterkategorie 547 # alle Artikel aus „Obst"
./flaschenpost.py --plz 16547 --artikel 26678      # ein Artikel nach Shop-Nummer
./flaschenpost.py --plz 16547 --suche kaki         # Namenssuche über den Katalog
./flaschenpost.py --selftest                       # ohne Netz
```

Als Bibliothek:

```python
from flaschenpost import Flaschenpost, liefergebiet

gebiet = liefergebiet("16547")          # -> Lager 26, MBW 29 €, Lieferkosten gestaffelt
shop = Flaschenpost(gebiet.lager)
for p in shop.artikel(26678):
    print(p.name, p.preis_eur, p.grundpreis())   # Kaki 0.69 (0.69, 'stk')
```

Python ≥ 3.11, **nur Standardbibliothek**. Mit `uv` läuft die Datei direkt
(`#!/usr/bin/env -S uv run --script`).

## Was es kann — und was es absichtlich nicht kann

**Kann:** Liefergebiet, Kategoriebaum, Artikel je Unterkategorie / Nummer / Marke, laufende
Rabattaktionen, Namenssuche (lokal über den Katalog), Normalisierung auf Preis, Streichpreis,
Packungsgröße, Verfügbarkeit, Tiefstpreis der letzten 30 Tage und **Grundpreis in €/kg, €/l, €/Stück**.

**Kann nicht, und soll es nicht:** keine Anmeldung, kein Warenkorb, keine Lieferfenster, keine
Bestellung, kein Checkout.

Das ist eine Entscheidung, keine Lücke. Der Shop teilt sich sauber in zwei Hälften: Die
Produktdaten antworten jedem Besucher ohne Schlüssel. Alles Konto-Nahe liegt hinter einem
API-Management-Gateway, dessen Abo-Schlüssel dem Shop gehört und seinem Browser-Client mitgegeben
wird. Diesen Schlüssel zu benutzen wäre ein anderer Schritt als eine öffentliche JSON-Antwort zu
lesen — darum bleibt diese Hälfte außen vor, und darum braucht dieses Repo kein einziges
Geheimnis. Es kann keins verlieren.

Details, Messwerte und die offenen Fragen: **[API.md](API.md)**.

## Grenzen und Risiken, nüchtern

* **Inoffiziell.** Kein Vertrag, keine Zusage, keine Versionierung. Ein Deployment kann die
  Pfade ändern, und dann steht das hier still. Nichts davon darf also kritisch sein.
* **AGB.** Automatisierter Zugriff ist in Shop-AGB regelmäßig untersagt. Das ist eine
  Vertragsfrage mit dem eigenen Konto, keine Umgehung eines Schutzmechanismus: Es gibt hier
  **keine Bot-Abwehr und kein CAPTCHA** zu überwinden, die Daten werden jedem Besucher
  ausgeliefert. Wer das Werkzeug benutzt, trifft diese Abwägung selbst.
* **Datenbankrecht.** Dieses Repo holt einzelne Artikel und Unterkategorien für den eigenen
  Haushalt — keine Vollkopie des Katalogs, keine Weitergabe, keine Veröffentlichung von Daten.
* **Höflichkeit ist Pflicht.** Ein Aufruf zur Zeit, Pause dazwischen, Cache. Wer das abschaltet,
  wird zum Problem für einen Dienst, der freiwillig offen antwortet.
* **Privat.** Dieses Repo bleibt privat. Veröffentlichter Scraper-Code ist der Teil, der aus einer
  privaten Nutzung ein fremdes Problem macht.

## Stand

Gemessen am 05.12.2026 gegen Lager 26 (Birkenwerder). Selbsttest: 19 Prüfungen, alle grün
(Einheiten-Logik und Normalisierung gegen `fixtures/kaki.json`, ohne Netz).

Nächste Schritte, in dieser Reihenfolge:

1. **PLZ-Preise klären** (siehe API.md) — solange das offen ist, taugt der Preis für den
   Hausgebrauch, aber nicht für einen harten Vergleich.
2. Ausgabe im Format, das Domowois `preisvergleich.py` annimmt, damit Flaschenpost als dritter
   Laden im Grundpreisvergleich auftauchen kann.
3. Marken-IDs erschließen (`brand_id` ist dokumentiert, aber die IDs kennt nur der Shop).
