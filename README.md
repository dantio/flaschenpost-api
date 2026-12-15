# flaschenpost-api

Inoffizieller Client für [Flaschenpost](https://www.flaschenpost.de), in zwei Hälften:

* **Katalog** (`flaschenpost.py`): Liefergebiet, Kategorien, Artikel, Preise und Grundpreise —
  ohne Konto, ohne Token. Reiner Lesezugriff.
* **Warenkorb** (`konto.py`): Warenkorb lesen, Artikel hineinlegen, Mengen ändern, entfernen — mit
  der Sitzung aus deinem eigenen Browser. **Lesen und Schreiben**, aber kein Bestellen.

* **Zuordnung** (`zuordnung.py`): baut aus deiner eigenen Artikelliste eine Tabelle „mein Artikel →
  Flaschenpost-Nummer", mit Sicherheit je Zeile. Ohne Konto.
* **MCP-Server** (`mcp_server.py`): beides als Werkzeuge für Assistenten (Claude & Co.) — der
  Katalog immer, der Warenkorb nur mit `--with-cart`.

Die Python-Dateien daneben kommen mit der Standardbibliothek aus; nur der MCP-Server braucht das
Paket `mcp`, und das installiert uv beim ersten Start selbst.

Flaschenpost ist längst kein Getränkelieferant mehr: Von 16 Oberkategorien sind elf Lebensmittel
und Drogerie. Wer mehrere Lieferdienste nutzt, will Grundpreise vergleichen können (€/kg, €/l,
€/Stück) — und genau dafür fehlte ein Werkzeug, weil es keine offizielle Schnittstelle gibt.

## Schnellstart

```bash
./flaschenpost.py --zip 10115                      # liefert er dorthin, zu welchen Bedingungen?
./flaschenpost.py --zip 10115 --categories         # Kategoriebaum mit IDs
./flaschenpost.py --zip 10115 --subcategory 547 # alle Artikel aus „Obst"
./flaschenpost.py --zip 10115 --product 26678      # ein Artikel nach Shop-Nummer
./flaschenpost.py --zip 10115 --search kaki         # Namenssuche über den Katalog
./flaschenpost.py --selftest                       # ohne Netz
```

```
$ ./flaschenpost.py --zip 10115 --subcategory 547 | head -4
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

Python ≥ 3.11, keine Abhängigkeiten. Mit [uv](https://docs.astral.sh/uv/) laufen die Dateien direkt
(`#!/usr/bin/env -S uv run --script`).

## Etwas in den Warenkorb legen

Der Warenkorb braucht dein Konto. Angemeldet wird **im Browser** (dort löst du auch das Captcha),
`konto.py` übernimmt danach diese Sitzung. Einmalig:

1. Im Browser bei flaschenpost.de anmelden.
2. Entwicklerwerkzeuge öffnen (F12), Reiter „Netzwerk".
3. Im Shop den Warenkorb öffnen, damit eine Anfrage an `webshop-cart-api` erscheint.
4. Diese Anfrage rechtsklicken → „Kopieren" → „Als cURL kopieren", in eine Datei einfügen.
5. Übernehmen und prüfen:

```bash
./konto.py --from-curl ~/fp-sitzung.txt   # speichert nach ~/.config/flaschenpost/sitzung.json (600)
rm ~/fp-sitzung.txt                      # wird danach nicht mehr gebraucht
./konto.py --status                      # Sitzung prüfen, ohne Werte auszugeben
```

Danach geht es mit den **Artikelnummern aus dem Katalog** — also genau den Nummern, die
`flaschenpost.py --search` oder `--subcategory` ausgibt:

```bash
./flaschenpost.py --zip 10115 --search kaki    # Nummer finden: 26678  Kaki …
./konto.py --zip 10115 --add 26678:2 26672:6   # 2× Kaki, 6× Banane; PLZ nur beim 1. Mal
./konto.py --add 26678:3                       # ohne --zip (Lager gemerkt); danach 3 Kaki, nicht 5
./konto.py --cart                              # nachsehen
./konto.py --set 26672:4                       # Bananen auf 4 ändern
./konto.py --set 26678:0                       # 0 entfernt die Position
```

Beispielausgabe (gekürzt, Preise je nach Lager und Tag):

```
$ ./konto.py --zip 10115 --add 26678:2 26672:6
Aufgelöst (Katalognummer -> SKU):
  26678 -> 30360  Kaki                                   0.69 €  Menge 2
  26672 -> 30354  Banane                                 0.39 €  Menge 6
Warenkorb danach:
    26678 / 30360  Kaki                                 ×  2    1.38 €
    26672 / 30354  Banane                               ×  6    2.34 €
    Summe          8 Artikel                                  3.72 €
```

Mehrere Artikel gehen in **einem** Aufruf, das ist auch eine einzige Anfrage an den Shop.

Zwei Dinge, die man wissen muss:

* **Die Menge ist immer die Gesamtmenge, kein Zuwachs.** Der Dienst nimmt `quantityTotal`:
  `--add 26678:2` heißt „danach liegen 2 im Korb", auch wenn vorher schon 3 drin waren.
  Zweimal dasselbe schicken verdoppelt also nichts. `--add` und `--set` unterscheiden
  sich nur im Standardwert ohne `:QTY` (1 bzw. 0).
* **Katalognummer ≠ SKU.** Der Warenkorb will die interne SKU, beide sind fünfstellig und
  verwechselbar (26737 ist „Banane Chiquita", deren SKU 30420). `konto.py` löst die Nummer deshalb
  vorher über den Katalog des Lagers auf und zeigt Name und Preis an — ein Tippfehler fällt dort auf,
  statt still den falschen Artikel zu bestellen. `--sku` umgeht das bewusst, für den Fall, dass man
  die SKU schon kennt.

Als Bibliothek, etwa aus einem eigenen Skript oder einem Assistenten heraus:

```python
import konto

lager = konto.lager_bestimmen(None)                    # aus der gespeicherten Sitzung
artikel = konto.sku_aufloesen(lager, ["26678", "26672"])
konto.positionen_setzen([(artikel["26678"].sku, 2), (artikel["26672"].sku, 6)])
konto.korb_zeigen(konto.warenkorb())
```

**Abgeschickt wird der Korb im Shop, von dir.** `konto.py` kennt kein Checkout und sperrt Pfade mit
`checkout`, `order`, `payment` oder `slot`, bevor eine Anfrage rausgeht. Läuft die Sitzung ab
(Antwort 401/403), einfach Schritt 1–5 wiederholen; das Anmelde-Cookie hält etwa ein Jahr.

## Zuordnungstabelle: mein Artikel → Flaschenpost-Nummer

Wer denselben Einkauf bei zwei Läden vergleichen oder übertragen will, muss wissen, welcher Artikel
drüben derselbe ist. `zuordnung.py` macht dafür einen ersten Vorschlag, du prüfst ihn:

```bash
./zuordnung.py --zip 10115 --list artikel.csv --out zuordnung.csv   # Tabelle bauen
./zuordnung.py --zip 10115 --check zuordnung.csv                    # gibt es die Nummern noch?
./zuordnung.py --selftest                                           # ohne Netz
```

`artikel.csv` hat eine Spalte `name`, dazu möglichst `size` und `id` (Komma oder Semikolon). Ein Name
je Zeile geht auch, dann fehlt der Größenvergleich. Der erste Lauf liest den ganzen Katalog des Lagers
und dauert etwa zwei Minuten, danach kommt er sechs Stunden lang aus dem Cache. Ein Auszug:

| name | size | fp_number | fp_name | fp_size | divisor | confidence | note |
|---|---|---|---|---|---|---|---|
| Süßkartoffel, 1 Stk. | 1 Stk | 26724 | Süßkartoffeln | 1 Stück | 1 | high | |
| Mio Mio Mate | 500 ml | 1412 | Mio Mio Mate | 12 x 0,5L (Glas) | 12 | medium | pack is 12x the size |
| Kitchin Kokosmilch | 400 ml | 21488 | Cookina Kokosmilch | 400ml | 1 | medium | house brand, so this is a substitute; … |
| Tempeh | 200 g | | | | | none | no match found - that does not prove the shop lacks it |

* **Jede Zeile ist eine Schätzung.** Geprüft wird über Name und Packungsgröße, eine EAN gibt der Shop
  nicht heraus. Trag bei richtigen Zeilen `yes` in `confirmed` ein und korrigiere falsche Nummern:
  Bestätigte Zeilen fasst ein neuer Lauf nicht an, alle anderen ordnet er neu zu.
* **`none` heißt „nicht gefunden", nicht „gibt es nicht".** Ein anderer Name im Regal oder ein
  Tippfehler im Katalog reicht dafür.
* **`divisor`** rechnet Einzelflaschen in Kisten um: zwölf Stück deiner Liste sind eine Packung.
* **`wortlisten.json`** enthält Synonyme („Cannellini" = „Weiße Bohnen"), Marken, Hausmarken und
  Gebinde-Wörter. Die Hausmarken darin sind die von Knuspr; für einen anderen Laden eine eigene Datei
  mit `--words` angeben. Ergänzungen gern als Pull Request.
* **Deine Tabelle gehört dir.** Sie verrät, was du einkaufst, und `zuordnung*.csv` sowie `artikel*.csv`
  stehen deshalb in der `.gitignore`. Eine fertige Tabelle liegt hier bewusst nicht: Das Repo
  veröffentlicht Code, keine Daten, und sie wäre ohnehin schnell veraltet.

## Als MCP-Server (für Claude und andere Assistenten)

`mcp_server.py` macht aus beiden Hälften Werkzeuge, die ein Assistent selbst aufrufen kann — so,
wie Knuspr es mit seinem offiziellen MCP-Server anbietet. Start über stdio:

```bash
uv run mcp_server.py --zip 10115                 # nur Katalog, ohne Konto
uv run mcp_server.py --zip 10115 --with-cart     # zusätzlich Warenkorb (Sitzung aus konto.py --from-curl)
uv run mcp_server.py --selftest                  # zeigt die Werkzeuge, ohne Netz
```

In Claude Code eintragen:

```bash
claude mcp add flaschenpost -- uv run /pfad/zu/mcp_server.py --zip 10115 --with-cart
```

| Werkzeug | Was es tut | |
|---|---|---|
| `delivery_area` | Liefergebiet, Mindestbestellwert, Lieferkosten, frei ab | immer |
| `search` | Namenssuche, **viele Begriffe in einem Aufruf** (bis 30) | immer |
| `products` | Artikel nach Nummer | immer |
| `categories`, `subcategory` | Kategoriebaum, ein Regal durchsehen | immer |
| `cart` | Warenkorb mit Positionen, Warenwert, Lieferkosten, Summe | `--with-cart` |
| `set_cart_quantities` | Gesamtmengen setzen, alle Positionen auf einmal, 0 entfernt | `--with-cart` |

Ein paar Entscheidungen, die man beim Benutzen merkt:

* **Der Warenkorb ist abgeschaltet, bis man ihn einschaltet.** Wer den Server nur startet, gibt
  einem Assistenten den Katalog, aber keinen Zugriff aufs Konto.
* **Sammeln statt einzeln.** `search` und `set_cart_quantities` nehmen Listen, und die
  Server-Anweisung sagt dem Modell, sie so zu benutzen. Ein Assistent, der 40 Artikel einzeln
  abarbeitet, braucht Minuten — die Werkzeuge selbst antworten in unter zwei Sekunden.
* **Gesamtmenge, kein Zuwachs** — wie beim Kommandozeilen-Werkzeug, und so in der
  Werkzeugbeschreibung erklärt. Zweimal dasselbe schicken ändert nichts.
* **Kein Werkzeug zum Bestellen.** Abgeschickt wird der Korb im Shop.
* **`cart` gibt nur Positionen und Beträge zurück.** Die Rohantwort des Shops enthält auch
  Lieferadresse und Telefonnummer; die bleiben draußen.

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

**Warenkorb, mit der eigenen Browser-Sitzung** (`konto.py`): Warenkorb lesen **und schreiben** —
Artikel hinzufügen, Mengen setzen, Positionen entfernen. Anleitung oben unter
[Etwas in den Warenkorb legen](#etwas-in-den-warenkorb-legen).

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
legt ihn mit `chmod 600` außerhalb des Repos ab. Dieses Projekt verteilt also kein Geheimnis.
Der MCP-Server macht den Warenkorb für Assistenten bequem — aber nur für den, der sich selbst im
Browser angemeldet hat, und nie bis zur Kasse.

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

**English summary.** An unofficial client for the German grocery delivery service flaschenpost.de,
in two halves. The catalogue API is open to any visitor — no key, no account — so prices and unit
prices can be compared across shops (`flaschenpost.py`, read-only). The cart can be read **and
written** — add items, change quantities, remove them (`konto.py`) — by reusing a session from your
own browser; the login is protected by Cloudflare Turnstile and **this project does not bypass it**,
nor does it implement checkout: the filled cart is submitted by a human, in the shop.
`zuordnung.py` matches your own product list to article numbers and writes a CSV for you to review.
`mcp_server.py` exposes both halves as MCP tools for assistants (catalogue always, cart only with
`--with-cart`). The point is advocacy: a competitor (Knuspr) runs an official MCP
server with OAuth and scoped permissions, which lets households automate their shopping while the
shop keeps full control — visibility, rate limits, revocation. Agents are becoming a storefront;
shops that offer an interface get served by them, shops that don't get skipped. Reverse-engineered
clients appear anyway, so an official API is also the safer option.

## Stand

Katalog gemessen am 05.12.2026, gegengeprüft an zwei Lagern; Warenkorb im Einsatz seit 11.12.2026.
Selbsttest: 31 Prüfungen, alle grün (Einheiten-Logik, Normalisierung gegen `fixtures/kaki.json` und
die Namenssuche, ohne Netz), dazu ein eigener für `zuordnung.py`.

Nächste Schritte:

1. Ausgabe in ein Format, das ein Grundpreisvergleich über mehrere Läden direkt annehmen kann.
2. Marken-IDs erschließen (`brand_id` ist dokumentiert, aber die IDs kennt nur der Shop).
3. Gewichtsware: „Bund", „Stück", „ca. 500 g" sind teils nicht vergleichbar — bewusst `None`
   statt geraten, könnte aber besser werden.

## Lizenz

MIT, siehe [LICENSE](LICENSE). Kein Bezug zu, keine Unterstützung durch und keine Zusammenarbeit
mit der Flaschenpost SE; „flaschenpost" ist deren Marke und steht hier nur beschreibend.
