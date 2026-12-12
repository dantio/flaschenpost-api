#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Flaschenpost-Lesezugriff — inoffiziell, nur Lesen, ohne Anmeldung.

Was das hier ist: Flaschenpost hat keine offizielle Schnittstelle, aber der Web-Shop
holt seine Produktdaten von einer JSON-API, die **jedem** Besucher ohne Schlüssel und
ohne Konto antwortet (`php-product-api`). Dieses Modul spricht genau diese Endpunkte an
und rechnet Grundpreise aus, damit sich Flaschenpost mit Knuspr und Picnic vergleichen
lässt. Details und Messprotokoll: API.md.

Was das hier bewusst NICHT kann — und auch nicht bekommen soll:

  * keine Anmeldung, kein Konto, kein Token;
  * kein Warenkorb, keine Bestellung, kein Checkout, keine Lieferfenster.

Der Grund ist nicht Faulheit: Diese Teile des Shops liegen hinter einem
API-Management-Gateway, das einen Abo-Schlüssel verlangt. Dieser Schlüssel gehört dem
Shop (er wird dem Browser-Client mitgegeben), nicht uns. Alles, was dieses Modul
benutzt, ist dagegen frei abrufbar — damit braucht es kein Geheimnis, es kann keins
verlieren, und es tut nichts, was ein Besucher mit der Seite nicht auch tut.

Höflichkeit ist eingebaut: ein Aufruf zur Zeit, Pause dazwischen, Platten-Cache.

CLI:
    ./flaschenpost.py --zip 10115
    ./flaschenpost.py --zip 10115 --search kaki
    ./flaschenpost.py --zip 10115 --categories
    ./flaschenpost.py --zip 10115 --product 26678 --json
    ./flaschenpost.py --selftest
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path

BASIS = "https://www.flaschenpost.de"
PRODUKT_API = f"{BASIS}/php-product-api/v1"

# Generischer Client-Name. Hier steht NIE ein Name oder eine Mailadresse: die Abfragen
# gehen an einen fremden Dienst, und der braucht nicht zu wissen, wer hier wohnt.
USER_AGENT = "flaschenpost-api/0.1 (personal, read-only)"

CACHE_DIR = Path(os.environ.get("FP_CACHE", Path.home() / ".cache" / "flaschenpost"))
CACHE_TTL_S = int(os.environ.get("FP_CACHE_TTL", 6 * 3600))
PAUSE_S = float(os.environ.get("FP_PAUSE", 0.5))
TIMEOUT_S = 25

_letzter_aufruf = 0.0


class FlaschenpostFehler(RuntimeError):
    """Netz-, HTTP- oder Formatfehler beim Reden mit Flaschenpost."""


# ---------------------------------------------------------------- HTTP + Cache


def _cache_pfad(url: str) -> Path:
    import hashlib

    name = hashlib.sha256(url.encode()).hexdigest()[:20] + ".json"
    return CACHE_DIR / name


def _hole(url: str, *, cache: bool = True) -> object:
    """GET mit Platten-Cache, Pause und klaren Fehlern. Gibt geparstes JSON zurück."""
    global _letzter_aufruf

    pfad = _cache_pfad(url)
    if cache and pfad.exists() and time.time() - pfad.stat().st_mtime < CACHE_TTL_S:
        try:
            return json.loads(pfad.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass  # kaputter Cache ist kein Fehler, nur ein Fehlschlag

    # Eine Anfrage zur Zeit, mit Mindestabstand. Wir sind Gast auf fremdem Server.
    abstand = time.time() - _letzter_aufruf
    if abstand < PAUSE_S:
        time.sleep(PAUSE_S - abstand)

    anfrage = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(anfrage, timeout=TIMEOUT_S) as antwort:
            rohdaten = antwort.read()
    except urllib.error.HTTPError as e:
        leib = e.read()[:300].decode("utf-8", "replace")
        raise FlaschenpostFehler(f"HTTP {e.code} bei {url}: {leib}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FlaschenpostFehler(f"nicht erreichbar: {url} ({e})") from e
    finally:
        _letzter_aufruf = time.time()

    try:
        daten = json.loads(rohdaten)
    except json.JSONDecodeError as e:
        # Der Shop antwortet auf unbekannte /api/-Pfade mit seiner HTML-Seite; das
        # sieht wie ein Erfolg aus und ist keiner.
        raise FlaschenpostFehler(f"keine JSON-Antwort von {url} ({e})") from e

    if cache:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            pfad.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass  # ohne Cache geht es auch

    return daten


# ---------------------------------------------------------------- Liefergebiet


@dataclass(frozen=True)
class Liefergebiet:
    plz: str
    ort: str
    lager: int
    mindestbestellwert: float
    lieferkosten: float
    lieferkosten_ab: float | None  # ab dieser Summe gilt `lieferkosten2`
    lieferkosten2: float | None
    frei_ab: float | None

    @property
    def liefert(self) -> bool:
        return bool(self.lager)


def liefergebiet(plz: str | int) -> Liefergebiet | None:
    """Liefert Flaschenpost an diese PLZ? Gibt None zurück, wenn nicht.

    Dies ist der einzige Endpunkt außerhalb der Produkt-API, den wir benutzen — und
    der einzige, der die Lager-Nummer verrät. Ohne die geht nichts anderes.
    """
    plz = str(plz).strip()
    if not re.fullmatch(r"\d{5}", plz):
        raise ValueError(f"keine deutsche PLZ: {plz!r}")

    daten = _hole(f"{BASIS}/api/zipcode/{plz}")
    if not isinstance(daten, dict) or not daten.get("warehouseId"):
        return None

    return Liefergebiet(
        plz=str(daten.get("zipCode") or plz),
        ort=daten.get("cityName") or "",
        lager=int(daten["warehouseId"]),
        mindestbestellwert=float(daten.get("minimumOrderValue") or 0),
        lieferkosten=float(daten.get("deliveryFee") or 0),
        lieferkosten_ab=_zahl(daten.get("deliveryFeeReleaseLimit")),
        lieferkosten2=_zahl(daten.get("deliveryFee2")),
        frei_ab=_zahl(daten.get("deliveryFeeReleaseLimit2")),
    )


def _zahl(x: object) -> float | None:
    try:
        return float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- Produkte


@dataclass
class Produkt:
    key: str                      # Artikelnummer, wie im Shop ("26678")
    sku: str                      # interne Nummer — DIE nimmt der Warenkorb, nicht `key`
    name: str
    preis_cent: int | None        # aktueller Preis
    normalpreis_cent: int | None  # Streichpreis, wenn im Angebot
    rabatt_prozent: int | None
    preis_je_einheit: str         # Shop-Text, z. B. "(0,69 €/Stck)"
    packung: str                  # ArticleDescription, z. B. "1 Stück", "500 g"
    verfuegbar: bool
    hinweis: str                  # z. B. "Bald wieder da!"
    tiefstpreis_30t_cent: int | None
    plz_preise: dict[str, int] = field(default_factory=dict)
    kategorie: str = ""
    roh: dict = field(default_factory=dict, repr=False)

    @property
    def preis_eur(self) -> float | None:
        return None if self.preis_cent is None else self.preis_cent / 100

    def grundpreis(self) -> tuple[float, str] | None:
        """(Preis je kg/l/Stück, Einheit) — oder None, wenn die Packung unklar ist."""
        if self.preis_cent is None:
            return None
        menge = einheit_parsen(self.packung)
        if not menge:
            return None
        anzahl, einheit = menge
        if anzahl <= 0:
            return None
        return round(self.preis_cent / 100 / anzahl, 4), einheit


def _attribute(variante: dict) -> dict:
    return {a.get("name"): a.get("value") for a in variante.get("attributes") or []}


def _cent(x: object) -> int | None:
    if isinstance(x, dict) and isinstance(x.get("centAmount"), int):
        return x["centAmount"]
    return None


def normalisieren(roh: dict) -> Produkt:
    """Wandelt einen commercetools-Artikel in etwas um, das man vergleichen kann."""
    variante = roh.get("masterVariant") or {}
    attr = _attribute(variante)
    preis = variante.get("price") or {}
    felder = (preis.get("custom") or {}).get("fields") or {}

    plz_preise: dict[str, int] = {}
    for schluessel, wert in attr.items():
        if schluessel.startswith("ZipCodeReducedPrice") and isinstance(wert, dict):
            betrag = _cent(wert)
            if betrag is not None:
                plz_preise[schluessel.removeprefix("ZipCodeReducedPrice") or "basis"] = betrag

    kategorie = ""
    for k in roh.get("categories") or []:
        obj = k.get("obj") or {}
        kategorie = (obj.get("name") or {}).get("de-DE") or ""
        if kategorie:
            break

    return Produkt(
        key=str(roh.get("key") or ""),
        sku=str(variante.get("sku") or ""),
        name=(roh.get("name") or {}).get("de-DE") or "",
        preis_cent=_cent(preis.get("value")),
        normalpreis_cent=_cent(felder.get("RegularPrice")),
        rabatt_prozent=felder.get("DiscountPercentage"),
        preis_je_einheit=felder.get("PricePerUnitText") or "",
        packung=attr.get("ArticleDescription") or "",
        verfuegbar=bool(attr.get("IsAvailable")),
        hinweis=attr.get("DeliveryStateInfo") or "",
        tiefstpreis_30t_cent=_cent(attr.get("LowestPriceInLastMonth")),
        plz_preise=plz_preise,
        kategorie=kategorie,
        roh=roh,
    )


# Einheiten-Logik nach einer einfachen Regel: lieber
# "nicht vergleichbar" sagen als eine Zahl erfinden.
_EINHEITEN = {
    "kg": ("kg", 1.0),
    "g": ("kg", 0.001),
    "l": ("l", 1.0),
    "ml": ("l", 0.001),
    "cl": ("l", 0.01),
    "stück": ("stk", 1.0),
    "stk": ("stk", 1.0),
    "st": ("stk", 1.0),
    "bund": ("stk", 1.0),
}


def einheit_parsen(text: str) -> tuple[float, str] | None:
    """„500 g" -> (0.5, 'kg'); „6 x 1L" -> (6.0, 'l'); „1 Stück" -> (1.0, 'stk').

    Gibt None zurück, wenn sich keine verlässliche Menge lesen lässt („ca. 500 g"
    bleibt lesbar, „Bund Petersilie" wird zu einem Stück, „Gewichtsware" zu None).
    """
    if not text:
        return None
    t = text.lower().replace(",", ".").strip()
    t = re.sub(r"\b(ca|circa|etwa)\.?\s*", "", t)

    # Mehrfachpackungen: "6 x 1L", "12x0.5 l"
    m = re.search(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*([a-zä]+)", t)
    if m:
        anzahl, menge, roh_einheit = float(m.group(1)), float(m.group(2)), m.group(3)
        treffer = _EINHEITEN.get(roh_einheit)
        if treffer:
            einheit, faktor = treffer
            return anzahl * menge * faktor, einheit
        return None

    m = re.search(r"(\d+(?:\.\d+)?)\s*([a-zä]+)", t)
    if m:
        menge, roh_einheit = float(m.group(1)), m.group(2)
        treffer = _EINHEITEN.get(roh_einheit)
        if treffer:
            einheit, faktor = treffer
            return menge * faktor, einheit
        return None

    # "Stück" ohne Zahl
    for wort, (einheit, _) in _EINHEITEN.items():
        if t.startswith(wort) and einheit == "stk":
            return 1.0, "stk"
    return None


# ---------------------------------------------------------------- Shop


class Flaschenpost:
    """Ein Lager, also eine Stadt. Jede Abfrage braucht die Lager-Nummer."""

    def __init__(self, lager: int, *, cache: bool = True) -> None:
        self.lager = int(lager)
        self.cache = cache

    @classmethod
    def fuer_plz(cls, plz: str | int, **kw) -> "Flaschenpost":
        gebiet = liefergebiet(plz)
        if not gebiet:
            raise FlaschenpostFehler(f"Flaschenpost liefert nicht nach {plz}")
        shop = cls(gebiet.lager, **kw)
        shop.gebiet = gebiet  # type: ignore[attr-defined]
        return shop

    # -- rohe Endpunkte ---------------------------------------------------

    def kategorien(self) -> list[dict]:
        """Vollständiger Kategoriebaum des Lagers (16 Oberkategorien, mit `children`)."""
        daten = _hole(f"{PRODUKT_API}/category/warehouse/{self.lager}", cache=self.cache)
        return daten if isinstance(daten, list) else []

    def _produkte(self, **parameter: object) -> list[Produkt]:
        """Die API nennt ihre erlaubten Parameter selbst, wenn man keinen schickt:
        subcategory_id, ids, article_ids, searchtext, brand_id."""
        frage = urllib.parse.urlencode({k: v for k, v in parameter.items() if v is not None})
        url = f"{PRODUKT_API}/products/prv/warehouse/{self.lager}?{frage}"
        daten = _hole(url, cache=self.cache)
        return [normalisieren(p) for p in daten] if isinstance(daten, list) else []

    def unterkategorie(self, subcategory_id: str | int) -> list[Produkt]:
        return self._produkte(subcategory_id=subcategory_id)

    def marke(self, brand_id: str | int) -> list[Produkt]:
        daten = _hole(
            f"{PRODUKT_API}/brands/warehouse/{self.lager}/{brand_id}", cache=self.cache
        )
        return [normalisieren(p) for p in daten] if isinstance(daten, list) else []

    def artikel(self, *keys: str | int) -> list[Produkt]:
        """Artikel über ihre Shop-Nummer holen (das ist der `pdp`-Endpunkt).

        Falle: `prv` beantwortet `ids=` mit einer leeren Liste, `pdp` liefert den
        Artikel. Nachgemessen am 05.12.2026 mit 26678 (Kaki).
        """
        ids = ",".join(str(k) for k in keys)
        url = f"{PRODUKT_API}/products/pdp/warehouse/{self.lager}?ids={ids}"
        daten = _hole(url, cache=self.cache)
        return [normalisieren(p) for p in daten] if isinstance(daten, list) else []

    def angebote(self) -> list[dict]:
        daten = _hole(f"{PRODUKT_API}/discounts/cart/shopTileDiscounts", cache=self.cache)
        return daten if isinstance(daten, list) else []

    # -- Suche ------------------------------------------------------------

    def unterkategorie_ids(self) -> list[tuple[str, str]]:
        """[(externalId, 'Oberkategorie / Unterkategorie'), …] für die lokale Suche."""
        ergebnis: list[tuple[str, str]] = []
        for oben in self.kategorien():
            oben_name = (oben.get("name") or {}).get("de-DE") or "?"
            for kind in oben.get("children") or []:
                kid = kind.get("externalId")
                if kid:
                    name = (kind.get("name") or {}).get("de-DE") or "?"
                    ergebnis.append((str(kid), f"{oben_name} / {name}"))
        return ergebnis

    def suche(self, text: str, *, grenze: int = 20) -> list[Produkt]:
        """Namenssuche über den Katalog.

        Der `searchtext`-Parameter der API wird zwar akzeptiert, antwortet aber immer
        mit einer leeren Liste (am 05.12.2026 mit fünf Begriffen geprüft) — die echte
        Shop-Suche läuft über einen anderen, schlüsselpflichtigen Dienst. Darum suchen
        wir selbst: Unterkategorien durchgehen und Namen vergleichen. Beim ersten Mal
        kostet das einige Abfragen, danach liegt alles im Cache.
        """
        if not text.strip():
            return []
        alle: list[Produkt] = []
        gesehen: set[str] = set()
        for kid, _pfad in self.unterkategorie_ids():
            try:
                for p in self.unterkategorie(kid):
                    if p.key not in gesehen:         # ein Artikel steht oft in mehreren Kategorien
                        gesehen.add(p.key)
                        alle.append(p)
            except FlaschenpostFehler as e:
                print(f"warnung: Unterkategorie {kid}: {e}", file=sys.stderr)
        return suche_sortieren(text, alle, grenze=grenze, mindestens=0.5)


# ---------------------------------------------------------------- Namenssuche

# Wörter, die in fast jedem Namen stehen oder nichts unterscheiden.
_FUELLWOERTER = {"und", "mit", "ohne", "in", "im", "aus", "von", "der", "die", "das", "fuer", "bio", "x"}
_ENDUNGEN = ("ern", "en", "er", "es", "em", "e", "n", "s", "t")


def _falten(text: str) -> str:
    """Kleinschreibung, Umlaute gefaltet, Satzzeichen zu Leerzeichen."""
    t = text.lower().translate(str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"}))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _stamm(wort: str) -> str:
    """Grober deutscher Wortstamm: „geräuchert" -> „rauch", „Bananen" -> „banan".

    Absichtlich einfach — er muss nur zwei Schreibweisen desselben Produkts
    zusammenbringen, keine Grammatik können. Mindestens 4 Buchstaben bleiben stehen,
    damit aus kurzen Wörtern kein Allerweltsbruchstück wird.
    """
    if wort.isdigit() or len(wort) <= 4:
        return wort
    if wort.startswith("ge") and wort.endswith("t") and len(wort) > 6:   # Partizip: geräuchert
        wort = wort[2:]
    for _ in range(2):
        for endung in _ENDUNGEN:
            if wort.endswith(endung) and len(wort) - len(endung) >= 4:
                wort = wort[: -len(endung)]
                break
        else:
            break
    return wort


def _wort_trifft(wort: str, name: str) -> bool:
    """Steckt das Wort im Namen — direkt, als Stamm oder als zusammengesetztes Wort?

    `name` ist bereits gefaltet. Zusammensetzungen gehen in beide Richtungen:
    „tofu" findet „Räuchertofu" (Teilstring), und „räuchertofu" findet „Tofu geräuchert",
    weil beide Hälften („rauch…" + „tofu") im Namen vorkommen.
    """
    if wort in name or _stamm(wort) in name:
        return True
    for i in range(4, len(wort) - 3):          # beide Teile mindestens 4 Buchstaben
        links, rechts = wort[:i], wort[i:]
        if _stamm(links) in name and _stamm(rechts) in name:
            return True
    return False


def wort_im_namen(wort: str, name: str) -> bool:
    """Öffentliche Fassung von `_wort_trifft` für fremde Namen (faltet beide selbst)."""
    w = _falten(wort)
    return bool(w) and all(_wort_trifft(t, _falten(name)) for t in w.split())


def namens_treffer(suche: str, name: str) -> float:
    """Wie gut passt `name` zur Suche? 0.0 = gar nicht, 1.0 = jedes Suchwort gefunden.

    Reihenfolge der Wörter egal, Umlaute egal, Beugung und Zusammensetzung toleriert.
    Füllwörter zählen nicht mit — „Tofu geräuchert bio" verlangt also nur Tofu + geräuchert.
    """
    woerter = [w for w in _falten(suche).split() if w not in _FUELLWOERTER] or _falten(suche).split()
    if not woerter:
        return 0.0
    gefaltet = _falten(name)
    return sum(_wort_trifft(w, gefaltet) for w in woerter) / len(woerter)


def suche_sortieren(suche: str, produkte, *, name=lambda p: p.name, grenze: int = 20,
                    mindestens: float = 1.0) -> list:
    """Bewertet alle Produkte und gibt die besten zurück. Erst vollständige Treffer;
    gibt es keinen, die Teiltreffer ab `mindestens` (Standard: nur vollständige)."""
    bewertet = []
    for i, p in enumerate(produkte):
        wert = namens_treffer(suche, name(p))
        if wert > 0:
            bewertet.append((wert, len(name(p)), i, p))
    bewertet.sort(key=lambda t: (-t[0], t[1], t[2]))   # bester Wert, dann kürzerer Name
    voll = [t for t in bewertet if t[0] >= 1.0]
    auswahl = voll or [t for t in bewertet if t[0] >= mindestens]
    return [t[3] for t in auswahl[:grenze]]


# ---------------------------------------------------------------- Selbsttest


def selbsttest() -> int:
    faelle = [
        ("500 g", (0.5, "kg")),
        ("1 kg", (1.0, "kg")),
        ("1 Stück", (1.0, "stk")),
        ("1L", (1.0, "l")),
        ("750 ml", (0.75, "l")),
        ("6 x 1L", (6.0, "l")),
        ("12x0,5 l", (6.0, "l")),
        ("ca. 500 g", (0.5, "kg")),
        ("Bund", (1.0, "stk")),
        ("", None),
        ("Gewichtsware", None),
        ("Großpackung", None),
    ]
    fehler = 0
    for text, erwartet in faelle:
        ergebnis = einheit_parsen(text)
        if erwartet is None:
            ok = ergebnis is None
        else:
            ok = ergebnis is not None and abs(ergebnis[0] - erwartet[0]) < 1e-9 and ergebnis[1] == erwartet[1]
        print(f"  {'ok  ' if ok else 'FEHL'} einheit_parsen({text!r}) -> {ergebnis}")
        fehler += 0 if ok else 1

    pfad = Path(__file__).parent / "fixtures" / "kaki.json"
    if pfad.exists():
        p = normalisieren(json.loads(pfad.read_text(encoding="utf-8")))
        pruefungen = [
            ("name", p.name == "Kaki"),
            ("key", p.key == "26678"),
            ("sku", p.sku == "30360"),
            ("preis", p.preis_cent == 69),
            ("normalpreis", p.normalpreis_cent == 99),
            ("packung", p.packung == "1 Stück"),
            ("grundpreis", p.grundpreis() == (0.69, "stk")),
            ("plz_preise", "40" in p.plz_preise and p.plz_preise["40"] == 41),
        ]
        for name, ok in pruefungen:
            print(f"  {'ok  ' if ok else 'FEHL'} normalisieren/{name}")
            fehler += 0 if ok else 1
    else:
        print("  warnung: fixtures/kaki.json fehlt, Normalisierung ungeprüft")

    # Namenssuche: (Suche, Name, soll treffen?)
    suchfaelle = [
        ("Tofu geräuchert", "Alnatura Bio Räuchertofu", True),       # Partizip <-> Zusammensetzung
        ("Räuchertofu", "K-take it veggie Bio Tofu geräuchert", True),  # und umgekehrt
        ("tofu", "Taifun Bio Räuchertofu Mandel-Sesam", True),
        ("Bananen", "Banane", True),                                   # Beugung
        ("Champignons braun", "Champignons braun", True),
        ("Mate Mio Mio", "Mio Mio Mate Ginger Zero", True),            # Reihenfolge egal
        ("Gurke", "Salatgurke", True),
        ("Tofu geräuchert", "Alnatura Bio Tofu Natur", False),         # nur halb -> kein Volltreffer
        ("Hafermilch", "Weihenstephan H-Milch 3,5%", False),
        ("Kakao", "Kaki", False),
    ]
    for suche, name, soll in suchfaelle:
        wert = namens_treffer(suche, name)
        ok = (wert >= 1.0) == soll
        print(f"  {'ok  ' if ok else 'FEHL'} namens_treffer({suche!r}, {name!r}) = {wert:.2f}")
        fehler += 0 if ok else 1
    reihe = suche_sortieren("Tofu geräuchert", ["Alnatura Bio Tofu Natur", "Alnatura Bio Räuchertofu",
                                                "K-take it veggie Bio Tofu geräuchert"], name=str)
    ok = reihe == ["Alnatura Bio Räuchertofu", "K-take it veggie Bio Tofu geräuchert"]
    print(f"  {'ok  ' if ok else 'FEHL'} suche_sortieren: {reihe}")
    fehler += 0 if ok else 1

    print(f"\n{'alles grün' if not fehler else str(fehler) + ' Fehler'}")
    return 1 if fehler else 0


# ---------------------------------------------------------------- CLI


def _zeile(p: Produkt) -> str:
    preis = "—" if p.preis_eur is None else f"{p.preis_eur:5.2f} €"
    gp = p.grundpreis()
    gp_text = f"{gp[0]:.2f} €/{gp[1]}" if gp else (p.preis_je_einheit or "")
    marke = ""
    if p.normalpreis_cent and p.preis_cent and p.normalpreis_cent > p.preis_cent:
        marke = f" (statt {p.normalpreis_cent / 100:.2f} €)"
    zustand = "" if p.verfuegbar else f"  [{p.hinweis or 'nicht verfügbar'}]"
    return f"{p.key:>7}  {p.name[:44]:46}{preis}{marke}  {gp_text:>14}{zustand}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read flaschenpost.de (unofficial, no account)")
    ap.add_argument("--zip", dest="plz", metavar="ZIP", help="postcode, determines the warehouse")
    ap.add_argument("--warehouse", dest="lager", type=int, metavar="ID",
                    help="warehouse number directly (instead of --zip)")
    ap.add_argument("--search", dest="suche", metavar="TEXT", help="search products in the catalogue")
    ap.add_argument("--subcategory", dest="unterkategorie", metavar="ID",
                    help="all products of a subcategory")
    ap.add_argument("--product", dest="artikel", nargs="+", metavar="NR", help="products by shop number")
    ap.add_argument("--categories", dest="kategorien", action="store_true", help="show the category tree")
    ap.add_argument("--json", action="store_true", help="print raw data as JSON")
    ap.add_argument("--no-cache", dest="kein_cache", action="store_true", help="bypass the disk cache")
    ap.add_argument("--selftest", action="store_true", help="run checks without network")
    args = ap.parse_args(argv)

    if args.selftest:
        return selbsttest()

    if not args.plz and not args.lager:
        ap.error("give --zip or --warehouse")

    try:
        if args.lager:
            shop = Flaschenpost(args.lager, cache=not args.kein_cache)
            gebiet = None
        else:
            gebiet = liefergebiet(args.plz)
            if not gebiet:
                print(f"Flaschenpost liefert nicht nach {args.plz}.")
                return 1
            shop = Flaschenpost(gebiet.lager, cache=not args.kein_cache)

        if gebiet and not (args.suche or args.unterkategorie or args.artikel or args.kategorien):
            if args.json:
                print(json.dumps(asdict(gebiet), ensure_ascii=False, indent=2))
            else:
                print(f"{gebiet.ort} ({gebiet.plz}): Lager {gebiet.lager}")
                print(f"  Mindestbestellwert  {gebiet.mindestbestellwert:.2f} €")
                print(f"  Lieferkosten        {gebiet.lieferkosten:.2f} €", end="")
                if gebiet.lieferkosten_ab and gebiet.lieferkosten2 is not None:
                    print(f", ab {gebiet.lieferkosten_ab:.0f} € nur {gebiet.lieferkosten2:.2f} €", end="")
                if gebiet.frei_ab:
                    print(f", ab {gebiet.frei_ab:.0f} € frei", end="")
                print()
            return 0

        if args.kategorien:
            baum = shop.kategorien()
            if args.json:
                print(json.dumps(baum, ensure_ascii=False, indent=2))
                return 0
            for oben in baum:
                name = (oben.get("name") or {}).get("de-DE")
                print(f"{oben.get('externalId'):>5}  {name}")
                for kind in oben.get("children") or []:
                    kname = (kind.get("name") or {}).get("de-DE")
                    print(f"       {kind.get('externalId'):>5}  {kname}")
            return 0

        if args.artikel:
            produkte = shop.artikel(*args.artikel)
        elif args.unterkategorie:
            produkte = shop.unterkategorie(args.unterkategorie)
        else:
            produkte = shop.suche(args.suche)

        if args.json:
            print(json.dumps([{k: v for k, v in asdict(p).items() if k != "roh"}
                              for p in produkte], ensure_ascii=False, indent=2))
            return 0

        if not produkte:
            print("keine Treffer")
            return 1
        for p in produkte:
            print(_zeile(p))
        return 0

    except (FlaschenpostFehler, ValueError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
