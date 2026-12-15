#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Baut aus deiner Artikelliste eine Zuordnungstabelle zu Flaschenpost-Artikeln.

Eingabe ist eine Liste aus einem anderen Laden (CSV mit `name`, gern auch `size` und `id`, oder
schlicht ein Name je Zeile). Ausgabe ist eine CSV: je Artikel die Flaschenpost-Nummer, wie sicher
die Zuordnung ist und was dagegen spricht. Läden geben selten eine EAN heraus, darum läuft alles
über Name und Packungsgröße — jede Zeile ist eine Schätzung, bis ein Mensch sie bestätigt.

Bestätigen heißt: in der Spalte `confirmed` ein „yes" eintragen. Solche Zeilen fasst ein neuer
Lauf nicht mehr an. Preise stehen nicht in der Tabelle, die wären morgen falsch.

CLI:
    ./zuordnung.py --zip 10115 --list artikel.csv --out zuordnung.csv
    ./zuordnung.py --zip 10115 --check zuordnung.csv      gibt es die Nummern noch?
    ./zuordnung.py --selftest                             ohne Netz
"""

from __future__ import annotations

import argparse
import csv
import difflib
import io
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import flaschenpost as fp

WORTLISTEN = Path(__file__).parent / "wortlisten.json"
SPALTEN = ["id", "name", "size", "fp_number", "fp_name", "fp_size", "divisor",
           "confidence", "note", "confirmed", "checked"]
# „12x1,0 l", „1 Stk.", „500 g" mitten im Namen. Prozentangaben gehören zum Produkt und bleiben.
GROESSE = re.compile(r"(?:\b\d+\s*[x×]\s*)?\b\d+(?:[.,]\d+)?\s*(?:kg|g|ml|cl|l|stück|stk|st)\b\.?", re.I)
PROZENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
JA = {"yes", "ja", "x", "1", "true"}


# ---------------------------------------------------------------- Wörter


@dataclass(frozen=True)
class Woerter:
    """Wortlisten, alle gefaltet (klein, ohne Umlaute, ß als ss)."""

    synonyme: dict[str, str]
    gebinde: frozenset[str]      # „MEHRWEG", „Netz": sagt nichts über das Produkt
    hausmarken: frozenset[str]   # führt kein anderer Laden -> Treffer ist immer ein Ersatz
    marken: frozenset[str]       # gut zum Suchen, aber nie das Wort, das das Produkt ausmacht
    fuellwoerter: frozenset[str]

    @classmethod
    def laden(cls, pfad: Path) -> "Woerter":
        d = json.loads(pfad.read_text(encoding="utf-8"))

        def menge(name: str) -> frozenset[str]:
            return frozenset(fp._falten(w) for w in d.get(name, []))

        return cls({fp._falten(k): fp._falten(v) for k, v in d.get("synonyms", {}).items()},
                   menge("packaging"), menge("house_brands"), menge("brands"), menge("filler"))

    def alle(self, name: str) -> list[str]:
        """Alle Wörter des Namens ohne Größe, Gebinde und Hausmarke, Synonyme ersetzt, jedes einmal."""
        worte = (t for w in fp._falten(GROESSE.sub(" ", name)).split() for t in self.synonyme.get(w, w).split())
        return [w for w in dict.fromkeys(worte) if w not in self.gebinde | self.hausmarken]

    def produkt(self, name: str) -> list[str]:
        """Nur die Wörter, nach denen sich zu suchen lohnt."""
        return [w for w in self.alle(name)
                if len(w) > 1 and not w[0].isdigit() and w not in self.fuellwoerter]

    def kern(self, name: str) -> str:
        """Das Wort, ohne das ein Treffer ein anderes Produkt ist."""
        worte = self.produkt(name)
        return max([w for w in worte if w not in self.marken] or worte, key=len, default="")

    def ist_hausmarke(self, name: str) -> bool:
        return bool(self.hausmarken & set(fp._falten(name).split()))


# ---------------------------------------------------------------- Zuordnen


def aehnlich(a: str, b: str) -> float:
    """0..1 aus gemeinsamen Wörtern (tolerant für Beugung und Zusammensetzung) und Zeichen."""
    wa, wb = fp._falten(a).split(), fp._falten(b).split()
    if not wa or not wb:
        return 0.0
    dice = (sum(fp.wort_im_namen(w, b) for w in wa) + sum(fp.wort_im_namen(w, a) for w in wb)) / (len(wa) + len(wb))
    zeichen = difflib.SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio()
    return min(1.0, 0.5 * dice / (2 - dice) + 0.5 * zeichen + (0.15 if wa[0] == wb[0] else 0.0))


def groessen_faktor(eigen: str, shop: str) -> float | None:
    """Wie viel größer ist die Shop-Packung? None, wenn sich das nicht sagen lässt."""
    a, b = fp.einheit_parsen(eigen), fp.einheit_parsen(shop)
    return b[0] / a[0] if a and b and a[1] == b[1] and a[0] > 0 else None


def zuordnen(artikel: dict, katalog: list[fp.Produkt], w: Woerter) -> dict:
    """Eine Zeile der Tabelle. `confidence`: high, medium, low oder none."""
    name, groesse = artikel["name"], artikel.get("size", "")
    zeile = {"id": artikel.get("id", ""), "name": name, "size": groesse, "fp_number": "", "fp_name": "",
             "fp_size": "", "divisor": "", "confidence": "none", "note": "", "confirmed": "",
             "checked": date.today().isoformat()}
    worte, kern, eigen = w.produkt(name), w.kern(name), " ".join(w.alle(name))
    begriffe = dict.fromkeys(b for b in (" ".join(worte[:4]), " ".join(worte[:2]), kern) if b)

    beste: tuple[float, float, fp.Produkt, float | None] | None = None
    for begriff in begriffe:
        for p in fp.suche_sortieren(begriff, katalog, grenze=10, mindestens=0.5):
            if not fp.wort_im_namen(kern, p.name):
                continue                       # gleiche Marke, anderes Produkt
            # „Club-Mate Original" ist die Club-Mate, „Club-Mate Zero" nicht: Füllwörter kosten nichts.
            shop_name = " ".join(x for x in fp._falten(p.name).split() if x not in w.fuellwoerter or x in eigen.split())
            wert, faktor = aehnlich(eigen, shop_name), groessen_faktor(groesse, p.packung)
            rang = wert + (0.1 if faktor and 0.8 <= faktor <= 1.25 else 0.0)
            if beste is None or rang > beste[0]:
                beste = (rang, wert, p, faktor)
    if beste is None or beste[1] < 0.35:
        return zeile | {"note": "no match found - that does not prove the shop lacks it"}

    _, wert, p, faktor = beste
    passt = faktor is not None and 0.8 <= faktor <= 1.25
    fremd = [x for x in fp._falten(p.name).split() if len(x) > 2 and not x[0].isdigit()
             and x not in w.fuellwoerter and not fp.wort_im_namen(x, eigen)]
    prozent = [{float(x.replace(",", ".")) for x in PROZENT.findall(n)} for n in (name, p.name)]
    anders = prozent[0] != prozent[1]          # „3,5 %" und „1,5 %" sind zwei Artikel
    hinweise = []
    if anders:
        hinweise.append("percentage differs or is missing")
    if w.ist_hausmarke(name):
        hinweise.append("house brand, so this is a substitute")
    if fremd:
        hinweise.append("other variety or brand? " + " ".join(fremd))
    if not groesse:
        hinweise.append("no size given")
    elif faktor is None:
        hinweise.append("sizes not comparable")
    elif not passt:
        hinweise.append(f"pack is {faktor:.2g}x the size")
    if not p.verfuegbar:
        hinweise.append("currently unavailable")

    stufe = "high" if wert >= 0.75 and passt else "medium" if wert >= 0.55 else "low"
    if stufe == "high" and (fremd or anders or w.ist_hausmarke(name)):
        stufe = "medium"                       # ein Ersatz ist nie „derselbe Artikel"
    # Einzelflasche gegen Kiste: 12 Flaschen sind 1 Kiste. Nur bei echten Mehrfachpackungen.
    kiste = faktor and faktor >= 2 and abs(faktor - round(faktor)) < 0.02 and " x " in f" {p.packung.lower()} "
    return zeile | {"fp_number": p.key, "fp_name": p.name.strip(), "fp_size": p.packung,
                    "divisor": round(faktor) if kiste else 1, "confidence": stufe, "note": "; ".join(hinweise)}


# ---------------------------------------------------------------- Dateien


def lesen(text: str) -> list[dict]:
    """CSV (Komma oder Semikolon, mit Spalte `name`) oder ein Name je Zeile."""
    text = text.lstrip("\ufeff").strip()
    if not text:
        return []
    kopf = text.splitlines()[0]
    trenner = ";" if kopf.count(";") > kopf.count(",") else ","
    if "name" not in [s.strip().strip('"').lower() for s in kopf.split(trenner)]:
        return [{"name": z.strip()} for z in text.splitlines() if z.strip()]
    zeilen = []
    for roh in csv.DictReader(io.StringIO(text), delimiter=trenner):
        z = {k.strip().lower(): (v or "").strip() for k, v in roh.items() if isinstance(k, str) and not isinstance(v, list)}
        if z.get("name"):
            zeilen.append(z)
    return zeilen


def schreiben(pfad: Path, zeilen: list[dict]) -> None:
    tmp = pfad.with_name(pfad.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        aus = csv.DictWriter(f, SPALTEN, extrasaction="ignore", restval="", lineterminator="\n")
        aus.writeheader()
        aus.writerows(zeilen)
    os.replace(tmp, pfad)


def schluessel(z: dict) -> str:
    return z.get("id") or f"{fp._falten(z['name'])}|{z.get('size', '')}"


def tabelle(artikel: list[dict], alt: list[dict], katalog: list[fp.Produkt], w: Woerter) -> list[dict]:
    """Ordnet neu zu, behält aber jede von Hand bestätigte Zeile — auch wenn sie in der neuen
    Liste fehlt. Doppelte Artikel kommen einmal vor."""
    fest = {schluessel(z): z for z in alt if z.get("confirmed", "").lower() in JA}
    neu = {schluessel(a): a for a in artikel}
    return [fest.get(k) or zuordnen(a, katalog, w) for k, a in neu.items()] + \
           [z for k, z in fest.items() if k not in neu]


def pruefen(zeilen: list[dict], katalog: list[fp.Produkt]) -> tuple[list[str], int]:
    """(Meldungen, Zahl der verschwundenen Nummern)."""
    nach_nummer = {p.key: p for p in katalog}
    meldungen, weg = [], 0
    for z in zeilen:
        nummer = z.get("fp_number", "")
        if not nummer:
            continue
        p = nach_nummer.get(nummer)
        if p is None:
            weg += 1
            meldungen.append(f"weg           {nummer:>6}  {z['name']}")
        elif z.get("fp_name") and p.name.strip() != z["fp_name"]:
            meldungen.append(f"umbenannt     {nummer:>6}  {z['fp_name']} -> {p.name.strip()}")
        elif not p.verfuegbar:
            meldungen.append(f"ausverkauft   {nummer:>6}  {p.name.strip()}")
    return meldungen, weg


def katalog_lesen(shop: fp.Flaschenpost) -> list[fp.Produkt]:
    """Alle Artikel eines Lagers. Beim ersten Mal etwa zwei Minuten, danach aus dem Cache.

    Scheitert eine Unterkategorie, brechen wir ab: Ein halber Katalog würde vorhandene
    Artikel als „gibt es nicht" in die Tabelle schreiben."""
    nach_nummer: dict[str, fp.Produkt] = {}
    for kid, _pfad in shop.unterkategorie_ids():
        for p in shop.unterkategorie(kid):
            nach_nummer.setdefault(p.key, p)
    if not nach_nummer:
        raise fp.FlaschenpostFehler("der Katalog ist leer - stimmt das Lager?")
    return list(nach_nummer.values())


# ---------------------------------------------------------------- Selbsttest


def selbsttest() -> int:
    def produkt(key: str, name: str, packung: str, da: bool = True) -> fp.Produkt:
        return fp.Produkt(key, "", name, 100, None, None, "", packung, da, "", None)

    w = Woerter.laden(WORTLISTEN)
    katalog = [produkt("1", "Weiße Bohnen", "400g"), produkt("2", "Grüne Bohnen", "400g"),
               produkt("3", "K-Bio Sesammus", "250g"), produkt("4", "Mio Mio Mate", "12 x 0,5L (Glas)"),
               produkt("5", "Gehackte Tomaten", "400g"), produkt("6", "Alnatura Bio Hafer Drink", "1L"),
               produkt("7", "Süßkartoffeln", "1 Stück"), produkt("8", "Alpro Haferdrink Original", "1L", False),
               produkt("10", "Club-Mate Zero", "20 x 0,5L (Glas)"), produkt("11", "Club-Mate Original", "20 x 0,5L (Glas)"),
               produkt("9", "Kokosmilch 18%", "400ml")]
    fehler = 0

    def pruefe(was: str, ok: bool) -> None:
        nonlocal fehler
        print(f"  {'ok  ' if ok else 'FEHL'} {was}")
        fehler += not ok

    for name, groesse, nummer, stufe in [
        ("Cannellini", "400 g", "1", "high"),                        # Synonym
        ("BioZentrale Tahin", "250 g", "3", "low"),                  # Synonym, andere Marke
        ("Kitchin gehackte Tomaten", "400 g", "5", "medium"),        # Hausmarke: nie „high"
        ("Mio Mio Mate (MEHRWEG)", "500 ml", "4", "medium"),         # Gebinde zählt nicht als Kernwort
        ("Süßkartoffel, 1 Stk.", "1 Stk", "7", "high"),              # Beugung, ß
        ("Alnatura Tempeh", "200 g", "", "none"),                    # gleiche Marke reicht nicht
        ("Alpro Haferdrink Original", "1 l", "8", "high"),
        ("Club-Mate Kiste (MEHRWEG)", "20 x 0,5 l", "11", "high"),   # nicht die Zero
        ("Kokosmilch 18 %", "400 ml", "9", "high"),
        ("Kokosmilch 6 %", "400 ml", "9", "medium"),                 # andere Prozentzahl: anderer Artikel
    ]:
        z = zuordnen({"name": name, "size": groesse}, katalog, w)
        pruefe(f"{name!r} -> {z['fp_number'] or '-'} {z['confidence']}",
               (z["fp_number"], z["confidence"]) == (nummer, stufe))

    z = zuordnen({"name": "Mio Mio Mate", "size": "500 ml"}, katalog, w)
    pruefe("Flasche gegen Kiste: divisor 12", z["divisor"] == 12)
    z = zuordnen({"name": "Alpro Haferdrink Original", "size": "1 l"}, katalog, w)
    pruefe("ausverkauft steht in der Notiz", "unavailable" in z["note"])
    pruefe("CSV mit Semikolon", lesen("id;name;size\n7;Kaki;1 Stk") == [{"id": "7", "name": "Kaki", "size": "1 Stk"}])
    pruefe("ein Name je Zeile", lesen("Kaki\n\nTomaten, passiert\n") == [{"name": "Kaki"}, {"name": "Tomaten, passiert"}])
    alt = [{"id": "9", "name": "Cannellini", "size": "400 g", "fp_number": "2", "confirmed": "yes"},
           {"id": "10", "name": "Alt", "size": "", "fp_number": "5", "confirmed": "yes"}]
    t = tabelle([{"id": "9", "name": "Cannellini", "size": "400 g"}], alt, katalog, w)
    pruefe("Bestätigtes bleibt unverändert", [z["fp_number"] for z in t] == ["2", "5"])
    alt[0]["confirmed"] = ""
    t = tabelle([{"id": "9", "name": "Cannellini", "size": "400 g"}], alt, katalog, w)
    pruefe("Unbestätigtes wird neu zugeordnet", t[0]["fp_number"] == "1")
    meldungen, weg = pruefen([{"name": "Alt", "fp_number": "99"}, {"name": "Hafer", "fp_number": "8"}], katalog)
    pruefe("--check meldet weg und ausverkauft", weg == 1 and len(meldungen) == 2)

    print(f"\n{'alles grün' if not fehler else str(fehler) + ' Fehler'}")
    return 1 if fehler else 0


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Match your product list to flaschenpost.de article numbers")
    ap.add_argument("--zip", dest="plz", metavar="ZIP", help="postcode, determines the warehouse")
    ap.add_argument("--warehouse", dest="lager", type=int, metavar="ID",
                    help="warehouse number directly (instead of --zip)")
    ap.add_argument("--list", dest="liste", type=Path, metavar="FILE",
                    help="your products: CSV with a `name` column (optional: size, id) or one name per line")
    ap.add_argument("--out", dest="ziel", type=Path, metavar="CSV",
                    help="table to write; confirmed rows in an existing file are kept")
    ap.add_argument("--check", dest="pruefen", type=Path, metavar="CSV",
                    help="report article numbers that are gone, renamed or sold out")
    ap.add_argument("--words", dest="woerter", type=Path, default=WORTLISTEN, metavar="JSON",
                    help="word lists (default: wortlisten.json next to this script)")
    ap.add_argument("--selftest", action="store_true", help="run checks without network")
    args = ap.parse_args(argv)

    if args.selftest:
        return selbsttest()
    if not args.plz and not args.lager:
        ap.error("give --zip or --warehouse")
    if bool(args.pruefen) == bool(args.liste):
        ap.error("give either --list (with --out) or --check")
    if args.liste and not args.ziel:
        ap.error("--list needs --out")
    if args.liste and args.ziel.resolve() == args.liste.resolve():
        ap.error("--out must not be the file given to --list")

    try:
        zeilen = lesen((args.pruefen or args.liste).read_text(encoding="utf-8"))
        if not zeilen:
            print("Die Liste ist leer.", file=sys.stderr)
            return 1
        woerter = Woerter.laden(args.woerter)
        alt = lesen(args.ziel.read_text(encoding="utf-8")) if args.ziel and args.ziel.exists() else []
        shop = fp.Flaschenpost(args.lager) if args.lager else fp.Flaschenpost.fuer_plz(args.plz)
        print("Lese den Katalog (beim ersten Mal etwa zwei Minuten) …", file=sys.stderr)
        katalog = katalog_lesen(shop)

        if args.pruefen:
            meldungen, weg = pruefen(zeilen, katalog)
            print("\n".join(meldungen) or "alle Nummern sind noch im Katalog")
            return 1 if weg else 0

        ergebnis = tabelle(zeilen, alt, katalog, woerter)
        schreiben(args.ziel, ergebnis)
    except (fp.FlaschenpostFehler, OSError, ValueError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2

    offen = [z for z in ergebnis if z.get("confirmed", "").lower() not in JA]
    zahl = {s: sum(z["confidence"] == s for z in offen) for s in ("high", "medium", "low", "none")}
    print(f"{args.ziel}: {len(ergebnis)} Artikel, {len(ergebnis) - len(offen)} bestätigt, "
          + ", ".join(f"{n} {s}" for s, n in zahl.items()))
    print("Bitte durchsehen und richtige Zeilen in `confirmed` mit yes bestätigen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
