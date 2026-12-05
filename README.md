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

Warenkorb, nach einem Login im Browser (Ablauf steht im Kopf von `konto.py`):

```bash
./konto.py --aus-curl ~/fp-sitzung.txt   # Sitzung einmalig übernehmen
./konto.py --status                      # prüfen, ohne Werte auszugeben
./konto.py --warenkorb
./konto.py --hinzufuegen 26678:2 26672:6
./konto.py --menge 26678:0               # 0 entfernt die Position
```

Python ≥ 3.11, keine Abhängigkeiten. Mit [uv](https://docs.astral.sh/uv/) laufen die Dateien direkt
(`#!/usr/bin/env -S uv run --script`).

## Warum das hier existiert

Nicht, um einen Shop zu umgehen. Sondern um zu zeigen, **was fehlt** — und was ein offener Zugang
beiden Seiten bringt.

Ein Mitbewerber macht es vor: **Knuspr betreibt einen offiziellen MCP-Server** mit OAuth und
abgestuften Rechten. Ein Haushalt kann seinen Einkauf dort automatisieren, ohne dass jemand etwas
nachbauen muss, und der Laden behält die Kontrolle: Er sieht, wer zugreift, kann begrenzen,
protokollieren, widerrufen und einzelne Fähigkeiten ausschließen. Das ist der Unterschied zwischen
einer Tür mit Schloss und einem Fenster, das jemand von außen findet.

Die Rechnung dahinter ist einfach: **Assistenten werden zu einer Ladentür.** Wer eine Schnittstelle
hat, wird von ihnen bedient; wer keine hat, wird übersprungen — nicht aus Böswilligkeit, sondern
weil ein Assistent den Laden nimmt, den er erreichen kann. Lebensmittel sind dabei die am stärksten
automatisierbare Kategorie des Einzelhandels: Der Wocheneinkauf ist Gewohnheit, nicht Entscheidung.
Wer für den Assistenten eines Haushalts erreichbar ist, bekommt diese Gewohnheit. Ein Plugin, das
direkt einkaufen kann, ist ein Vertriebskanal, kein Leck.

**Und die Kehrseite, offen gesagt:** Eine offene Schnittstelle macht Preise vergleichbar. Das ist
der eigentliche Grund zu zögern, und er gehört benannt. Die Antwort darauf ist unangenehm, aber
alt: Unsichtbar zu sein ist schlimmer als vergleichbar zu sein. Das haben Suchmaschinen vor
zwanzig Jahren vorgeführt, und niemand hält heute `robots.txt`-Vollsperre für eine Strategie.

Dazu ein Sicherheitsargument, das oft übersehen wird: **Nachgebaute Clients entstehen sowieso** —
dieses Repo ist der Beweis. Sie identifizieren sich nicht, halten keine Grenzen ein und sind von
einem Angriff kaum zu unterscheiden. Eine offizielle API ist auch die *sichere* Variante, weil sie
den Verkehr sichtbar und abschaltbar macht.

## Was es kann — und wo die Grenzen bewusst liegen

**Katalog, ohne alles** (`flaschenpost.py`): Liefergebiet, Kategoriebaum, Artikel je Unterkategorie /
Nummer / Marke, Rabattaktionen, Namenssuche, Normalisierung auf Preis, Streichpreis, Packungsgröße,
Verfügbarkeit, Tiefstpreis der letzten 30 Tage und **Grundpreis in €/kg, €/l, €/Stück**. Diese
Hälfte des Shops antwortet jedem Besucher ohne Schlüssel und ohne Konto.

**Warenkorb, mit der eigenen Browser-Sitzung** (`konto.py`): Warenkorb lesen, Artikel hinzufügen,
Mengen setzen, Positionen entfernen.

> **Hinweis zur Historie dieses Repos:** Die erste Fassung versprach, es werde *nie* einen
> Konto-Teil geben. Das Versprechen ist zurückgenommen, statt es stillschweigend zu unterlaufen —
> denn der Warenkorb ist genau der Punkt, an dem sich zeigt, was eine offizielle Schnittstelle
> leisten würde. Zwei Grenzen bleiben dafür hart:

**Kein Captcha wird umgangen.** Der Login ist mit Cloudflare Turnstile geschützt. Angemeldet wird
**im Browser, von Hand**; danach übernimmt `konto.py` die bestehende Sitzung. Ein Werkzeug, das
Turnstile-Token erzeugt, wird hier nicht entstehen — das ist die Grenze zwischen „ich benutze mein
Konto" und „ich überwinde eine Schutzmaßnahme", und sie ist auch juristisch die entscheidende.

**Kein Bestellen.** Checkout, Lieferfenster-Reservierung und Bezahlung sind nicht eingebaut; die
Pfade werden sogar aktiv geblockt, bevor eine Anfrage rausgeht. Der Warenkorb wird gefüllt,
abgeschickt wird er von einem Menschen. Ein Demonstrator, der vor der Kasse stehen bleibt, macht
seinen Punkt auch so.

**Kein Schlüssel im Repo.** Die konto-nahen Dienste verlangen den Abo-Schlüssel, den der Shop
seinem Browser-Client mitgibt. Der steht hier nicht — `konto.py` liest ihn aus einem
„Als cURL kopieren"-Text aus **deinem** Browser, zusammen mit Sitzung und Warenkorb-Kennung, und
legt ihn mit `chmod 600` außerhalb des Repos ab. Dieses Projekt verteilt also kein Geheimnis und
ist bewusst kein fertiger Bot zum Mitnehmen.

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
es überflüssig wird — durch eine Schnittstelle, die ihr selbst betreibt und kontrolliert. Bei
Interesse, Fragen oder Einwänden: einfach ein Issue aufmachen. Wenn ihr sagt, etwas soll hier nicht
stehen, reden wir darüber.

---

**English summary.** An unofficial, mostly read-only client for the German grocery delivery service
flaschenpost.de. Its catalogue API is open to any visitor — no key, no account — so prices and unit
prices can be compared across shops. Cart operations work by reusing a session from your own
browser; the login is protected by Cloudflare Turnstile and **this project does not bypass it**,
nor does it implement checkout. The point is advocacy: a competitor (Knuspr) runs an official MCP
server with OAuth and scoped permissions, which lets households automate their shopping while the
shop keeps full control — visibility, rate limits, revocation. Agents are becoming a storefront;
shops that offer an interface get served by them, shops that don't get skipped. Reverse-engineered
clients appear anyway, so an official API is also the safer option.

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
