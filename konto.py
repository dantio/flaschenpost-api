#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Flaschenpost-Warenkorb — mit der Sitzung aus dem eigenen Browser.

Der Shop schützt den **Login** mit Cloudflare Turnstile (ein Captcha). Dieses Werkzeug
umgeht das nicht und wird es nie: Angemeldet wird **im Browser, von Hand**. Danach
übernimmt dieses Skript die bestehende Sitzung und redet mit demselben Warenkorb-Dienst,
den die Shop-Oberfläche benutzt.

So bekommst du die Sitzung hierher, ohne irgendwo ein Passwort einzutippen:

  1. Im Browser bei flaschenpost.de anmelden (das Turnstile löst du dabei selbst).
  2. Entwicklerwerkzeuge öffnen (F12), Reiter „Netzwerk".
  3. Im Shop den Warenkorb öffnen, damit eine Anfrage an `webshop-cart-api` erscheint.
  4. Diese Anfrage rechtsklicken -> „Kopieren" -> „Als cURL kopieren".
  5. In eine Datei einfügen, z. B. `~/fp-sitzung.txt`.
  6. `./konto.py --from-curl ~/fp-sitzung.txt`

Daraus liest dieses Skript genau vier Dinge: den Cookie-Kopf, den Abo-Schlüssel des
Shop-Clients, die Warenkorb-Kennung und die Frontend-Version. Sie landen in
`~/.config/flaschenpost/sitzung.json` mit `chmod 600` — **nicht** im Repo, und das
Skript gibt sie nie aus. Danach kann die Datei aus Schritt 5 gelöscht werden.

Deshalb steht in diesem Repo auch kein Schlüssel: Was hier benutzt wird, kommt aus
deinem eigenen Browser.

Was bewusst fehlt: **Bestellen.** Es gibt hier kein Checkout, keine Lieferfenster-
Reservierung, keine Bezahlung — die Endpunkte dafür existieren, sind aber nicht
eingebaut. Der Warenkorb wird gefüllt, abgeschickt wird er von einem Menschen.

Beispiele:
    ./konto.py --status
    ./konto.py --cart
    ./konto.py --add 26678:2 26672:6
    ./konto.py --set 26678:0              # 0 entfernt die Position
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# Eigenes Verzeichnis sicherstellen: im isolierten Modus (python3 -I) steht es nicht
# automatisch im Suchpfad, und dann fehlt der Katalog-Teil.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flaschenpost as fp  # noqa: E402

# Eigener Name: der Katalog-Client liest nur, dieser hier schreibt in den Warenkorb.
USER_AGENT = "flaschenpost-api/0.1 (personal, cart)"

SITZUNG = Path(
    os.environ.get("FP_SITZUNG", Path.home() / ".config" / "flaschenpost" / "sitzung.json")
)
CART_API = f"{fp.BASIS}/webshop-cart-api/api"

# `origin` ist ein Enum, kein Text: 0=Unknown, 1=ProductRangeView, 2=ProductDetailPage,
# 3=ArticleSearch, … 15=Favorites, 16=Cart. Wir senden 0 — der Shop benutzt denselben
# Wert, wenn er die Herkunft nicht kennt. Einen Klick vorzutäuschen wäre gelogen.
HERKUNFT = 0

# Was aus dem cURL-Aufruf übernommen wird. Mehr nicht — insbesondere keine
# Tracking-Kennungen, die der Shop zur Wiedererkennung mitschickt.
GEBRAUCHT = {
    "cookie": "Sitzung",
    "cart-id": "Warenkorb-Kennung",
    "x-fp-frontend-version": "Frontend-Version",
    "x-instance": "Shop-Instanz",
    # Gemessen am 05.12.2026: Der Warenkorb-Dienst verlangt KEINEN Abo-Schlüssel — die
    # Sitzung genügt. Anders als Lieferfenster und Empfehlungen, die am Gateway hängen.
    # Wird einer mitgeliefert, nehmen wir ihn mit; nötig ist er nicht.
    "ocp-apim-subscription-key": "Abo-Schlüssel (optional, für den Warenkorb nicht nötig)",
}
PFLICHT = ("cookie",)

# Diese beiden erzeugt die Oberfläche pro Anfrage neu. Aus einem Mitschnitt übernommen
# wären sie ein Fehler: Ein wiederholter Idempotenz-Schlüssel lässt den Server die
# Anfrage verwerfen, und zwar still — „es passiert nichts" ohne Fehlermeldung.
FRISCH_JE_ANFRAGE = ("idempotency-key", "x-correlation-id")


# Von den vielen Cookies, die der Browser mitschickt, braucht der Warenkorb nur diese.
# Erlaubnisliste, nicht Sperrliste: Was hier nicht steht, wird beim Import verworfen —
# insbesondere Name und E-Mail-Hashes (fp-account-full-name, fp-email-*) und
# Tracking-Kennungen (_gcl_au, _dd_s, ConstructorioID, fp-retailer-visitor-id).
# Am 05.12.2026 am echten Konto gemessen: die ersten vier genügen zur Anmeldung,
# Lager/PLZ sind nur bequem (sonst `--zip` einmal angeben).
COOKIE_ERLAUBT = (
    ".AspNetCore.Cookies",   # das verschlüsselte Sitzungs-Ticket
    ".Fp.Session",           # Flaschenpost-Sitzung (ohne sie: HTTP 400)
    "fp_session_active",
    "fp-account-fid",        # Konto-Kennung; ohne sie: HTTP 400
    "fp-account-warehouse",  # bequem: Lager ohne erneute PLZ-Abfrage
    "fp-account-zipcode",
)


def cookies_filtern(roh: str) -> str:
    """Behält nur die Cookies aus COOKIE_ERLAUBT. Gibt (gefiltert, verworfene Namen) ...
    nein: gibt den gefilterten Cookie-Kopf zurück; die verworfenen meldet der Aufrufer."""
    behalten = []
    for teil in roh.split(";"):
        name = teil.strip().split("=", 1)[0].strip()
        if name in COOKIE_ERLAUBT:
            behalten.append(teil.strip())
    return "; ".join(behalten)


def cookie_namen(roh: str) -> list[str]:
    return [t.strip().split("=", 1)[0].strip() for t in roh.split(";") if t.strip()]


class KeineSitzung(RuntimeError):
    pass


# ---------------------------------------------------------------- Sitzung


def aus_curl_lesen(pfad: Path) -> dict[str, str]:
    """Zieht die gebrauchten Kopfzeilen aus einem „Als cURL kopieren"-Text."""
    text = pfad.read_text(encoding="utf-8", errors="replace")
    kopf: dict[str, str] = {}
    # -H 'name: wert' oder -H "name: wert", auch über Zeilenumbrüche hinweg
    for treffer in re.finditer(r"""-H\s+(['"])(.+?)\1""", text, re.S):
        zeile = treffer.group(2)
        if ":" not in zeile:
            continue
        name, _, wert = zeile.partition(":")
        name = name.strip().lower()
        if name in GEBRAUCHT:
            kopf[name] = wert.strip()
    # Cookies gibt Chrome manchmal als -b mit
    if "cookie" not in kopf:
        m = re.search(r"""-b\s+(['"])(.+?)\1""", text, re.S)
        if m:
            kopf["cookie"] = m.group(2).strip()

    # Hinweis geben, wenn die kopierte Anfrage nicht vom Warenkorb-Dienst stammt.
    ziel = re.search(r"""(?:curl|--url)\s+(['"]?)(https?://[^\s'"]+)""", text)
    if ziel and "webshop-cart-api" not in ziel.group(2):
        print(
            f"Hinweis: Die kopierte Anfrage ging an {ziel.group(2)[:70]} —\n"
            "  die Sitzung passt meist trotzdem, aber `cart-id` fehlt dann oft.",
            file=sys.stderr,
        )

    fehlt = [n for n in PFLICHT if n not in kopf]
    if fehlt:
        raise KeineSitzung(
            "im cURL-Text fehlen: " + ", ".join(f"{n} ({GEBRAUCHT[n]})" for n in fehlt)
            + ".\nStammt die kopierte Anfrage wirklich von `webshop-cart-api`?"
        )

    # Hier fällt alles Persönliche und alles Tracking weg — bevor es gespeichert wird.
    vorher = cookie_namen(kopf["cookie"])
    kopf["cookie"] = cookies_filtern(kopf["cookie"])
    behalten = cookie_namen(kopf["cookie"])
    kopf["_verworfen"] = sorted(set(vorher) - set(behalten))
    if not kopf["cookie"]:
        raise KeineSitzung(
            "nach dem Filtern blieb kein Cookie übrig — fehlt `.AspNetCore.Cookies`? "
            "Kam die Anfrage aus einer angemeldeten Sitzung?"
        )
    return kopf


def sitzung_speichern(kopf: dict[str, str]) -> None:
    SITZUNG.parent.mkdir(parents=True, exist_ok=True)
    # Erst mit 0600 anlegen, dann schreiben — nicht umgekehrt, sonst steht die
    # Sitzung einen Moment lang für alle lesbar da.
    fd = os.open(SITZUNG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(kopf, f)
    os.chmod(SITZUNG, 0o600)


def sitzung_laden() -> dict[str, str]:
    if not SITZUNG.exists():
        raise KeineSitzung(
            f"keine Sitzung in {SITZUNG}.\nErst `--from-curl <datei>` ausführen; "
            "wie du den cURL-Text bekommst, steht oben in dieser Datei."
        )
    try:
        kopf = json.loads(SITZUNG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise KeineSitzung(f"Sitzung unlesbar ({e}); `--from-curl` neu ausführen.") from e
    fehlt = [n for n in PFLICHT if not kopf.get(n)]
    if fehlt:
        raise KeineSitzung("Sitzung unvollständig: " + ", ".join(fehlt))
    return kopf


def lager_bestimmen(plz: str | None) -> int:
    """Lager aus --zip, sonst aus der gemerkten Sitzung. Einmal angeben genügt."""
    kopf = sitzung_laden()
    if plz:
        gebiet = fp.liefergebiet(plz)
        if not gebiet:
            raise RuntimeError(f"Flaschenpost liefert nicht nach {plz}")
        kopf["lager"] = str(gebiet.lager)
        sitzung_speichern(kopf)
        return gebiet.lager
    if kopf.get("lager"):
        return int(kopf["lager"])
    raise RuntimeError(
        "Lager unbekannt: einmal `--zip <deine PLZ>` mitgeben, dann wird es gemerkt.\n"
        "Alternativ `--sku <nummer>:<menge>` nutzen, das braucht keinen Katalog."
    )


# ---------------------------------------------------------------- HTTP


def _aufruf(methode: str, pfad: str, nutzlast: object | None = None) -> object:
    """Ruft den Warenkorb-Dienst mit der gespeicherten Sitzung auf.

    Zwei Sicherungen: Der Pfad wird gegen eine Erlaubnisliste geprüft (kein Checkout,
    keine Bestellung), und Kopfzeilen-Werte tauchen in keiner Fehlermeldung auf.
    """
    if re.search(r"checkout|order|payment|slot", pfad, re.I):
        raise RuntimeError(
            f'„{pfad}" ist in diesem Werkzeug nicht vorgesehen: Bestellen, Bezahlen und '
            'Lieferfenster passieren im Shop, nicht hier.'
        )

    kopf = sitzung_laden()
    kopfzeilen = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Cookie": kopf["cookie"],
        # Jede Anfrage bekommt eigene Kennungen, nie die aus dem Mitschnitt.
        "idempotency-key": str(uuid.uuid4()),
        "x-correlation-id": str(uuid.uuid4()),
    }
    for name, ziel in (
        ("cart-id", "cart-id"),
        ("x-fp-frontend-version", "X-fp-frontend-version"),
        ("x-instance", "x-instance"),
        ("ocp-apim-subscription-key", "Ocp-Apim-Subscription-Key"),
    ):
        if kopf.get(name):
            kopfzeilen[ziel] = kopf[name]

    daten = None if nutzlast is None else json.dumps(nutzlast).encode()
    anfrage = urllib.request.Request(
        f"{CART_API}/{pfad.lstrip('/')}", data=daten, headers=kopfzeilen, method=methode
    )
    try:
        with urllib.request.urlopen(anfrage, timeout=fp.TIMEOUT_S) as antwort:
            leib = antwort.read()
    except urllib.error.HTTPError as e:
        rumpf = e.read()[:300].decode("utf-8", "replace")
        if e.code in (401, 403):
            raise KeineSitzung(
                f"HTTP {e.code}: Die Sitzung gilt nicht mehr. Im Browser neu anmelden "
                "und `--from-curl` wiederholen.\nAntwort: " + rumpf
            ) from e
        raise RuntimeError(f"HTTP {e.code} bei {pfad}: {rumpf}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f"nicht erreichbar: {pfad} ({e})") from e

    if not leib:
        return None
    try:
        return json.loads(leib)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"keine JSON-Antwort von {pfad} ({e})") from e


def warenkorb() -> object:
    """Der Shop kennt zwei Fassungen, je nach Schalter `cc_useLoginService`."""
    fehler = []
    for pfad in ("v3/cart", "v2/cart", "cart"):
        try:
            return _aufruf("GET", pfad)
        except RuntimeError as e:
            fehler.append(f"{pfad}: {e}")
    raise RuntimeError("Warenkorb nicht lesbar —\n  " + "\n  ".join(fehler))


def sku_aufloesen(lager: int, nummern: list[str]) -> dict[str, fp.Produkt]:
    """Katalognummer -> Produkt (mit SKU, Name und Preis), damit nichts Falsches reingeht."""
    shop = fp.Flaschenpost(lager)
    gefunden = {p.key: p for p in shop.artikel(*nummern)}
    fehlt = [n for n in nummern if n not in gefunden]
    if fehlt:
        raise RuntimeError(f"nicht im Katalog von Lager {lager}: {', '.join(fehlt)}")
    return gefunden


def positionen_setzen(wuensche: list[tuple[str, int]]) -> object:
    """[(sku, gesamtmenge)] — Menge 0 entfernt die Position.

    Der Dienst nimmt die **Gesamtmenge** (`quantityTotal`), nicht einen Zuwachs: Zweimal
    dasselbe zu schicken verdoppelt also nichts. Das ist angenehm beim Wiederholen.
    """
    # articleId ist eine ZAHL und zwar die SKU — nicht die Artikelnummer aus dem Katalog.
    # Beides sieht gleich aus (fünfstellig) und trifft verschiedene Artikel: Katalognummer
    # 26737 ist „Banane Chiquita", deren SKU 30420 lautet. Verwechslung = stiller Fehlgriff.
    positionen = [
        {"articleId": int(sku), "origin": HERKUNFT, "quantityTotal": int(menge)}
        for sku, menge in wuensche
    ]
    fehler = []
    for pfad in ("v3/addCartPositions", "v2/addCartPositions", "addCartPositions"):
        try:
            return _aufruf("POST", pfad, {"positions": positionen})
        except RuntimeError as e:
            fehler.append(f"{pfad}: {e}")
    raise RuntimeError("Hinzufügen fehlgeschlagen —\n  " + "\n  ".join(fehler))


# ---------------------------------------------------------------- Anzeige


def _posten(korb: object) -> list[dict]:
    """Findet die Positionsliste, ohne das Antwortformat zu kennen."""
    if isinstance(korb, dict):
        for schluessel in ("positions", "lineItems", "items", "cartPositions"):
            wert = korb.get(schluessel)
            if isinstance(wert, list):
                return wert
        for wert in korb.values():  # eine Ebene tiefer nachsehen
            if isinstance(wert, dict):
                tiefer = _posten(wert)
                if tiefer:
                    return tiefer
    return []


def korb_zeigen(korb: object) -> None:
    """Der Warenkorb ist ein commercetools-Objekt: `lineItems` mit `productKey`,
    `variant.sku`, `quantity` und `totalPrice`; die Summe steht oben in `totalPrice`."""
    posten = _posten(korb)
    if not posten:
        print("  (leer — oder unbekanntes Format; `--json` zeigt die Rohantwort)")
        return

    for p in posten:
        nummer = p.get("productKey") or p.get("articleId") or "?"
        sku = (p.get("variant") or {}).get("sku") or ""
        name = p.get("name") or ""
        if isinstance(name, dict):
            name = name.get("de-DE") or ""
        menge = p.get("quantity") or p.get("quantityTotal") or "?"
        cent = (p.get("totalPrice") or {}).get("centAmount")
        betrag = f"{cent / 100:7.2f} €" if isinstance(cent, int) else ""
        print(f"  {str(nummer):>7} / {sku:<6} {str(name)[:34]:36} ×{str(menge):>3} {betrag}")

    if isinstance(korb, dict):
        summe = (korb.get("totalPrice") or {}).get("centAmount")
        anzahl = korb.get("totalLineItemQuantity")
        if isinstance(summe, int):
            print(f"  {'Summe':>7}   {'':<6} {str(anzahl or '') + ' Artikel':36}     {summe / 100:7.2f} €")


def _wunsch_parsen(angabe: str, standard: int = 1) -> tuple[str, int]:
    nummer, _, menge = angabe.partition(":")
    nummer = nummer.strip()
    if not nummer.isdigit():
        raise ValueError(f"keine Artikelnummer: {angabe!r} (erwartet z. B. 26678 oder 26678:2)")
    return nummer, int(menge) if menge.strip().isdigit() else standard


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Flaschenpost cart via your own browser session (no login, no checkout)"
    )
    ap.add_argument("--from-curl", dest="aus_curl", metavar="FILE",
                    help='import the session from a "Copy as cURL" text')
    ap.add_argument("--status", action="store_true", help="show what is stored, without values")
    ap.add_argument("--cart", dest="warenkorb", action="store_true", help="show the cart")
    ap.add_argument("--add", dest="hinzufuegen", nargs="+", metavar="NR[:QTY]",
                    help="put products in the cart (QTY is the total, default 1)")
    ap.add_argument("--set", dest="menge", nargs="+", metavar="NR:QTY",
                    help="set the total quantity, 0 removes")
    ap.add_argument("--sku", nargs="+", metavar="SKU:QTY",
                    help="use the internal SKU directly, without catalogue lookup")
    ap.add_argument("--zip", dest="plz", metavar="ZIP",
                    help="determine the warehouse (needed once, stored in the session)")
    ap.add_argument("--json", action="store_true", help="print the raw response")
    args = ap.parse_args(argv)

    try:
        if args.aus_curl:
            kopf = aus_curl_lesen(Path(args.aus_curl).expanduser())
            sitzung_speichern(kopf)
            print(f"Sitzung gespeichert in {SITZUNG} (chmod 600).")
            print(f"  Cookies behalten: {len(cookie_namen(kopf['cookie']))} "
                  f"({', '.join(cookie_namen(kopf['cookie']))})")
            verworfen = kopf.get("_verworfen") or []
            if verworfen:
                print(f"  Verworfen ({len(verworfen)}): {', '.join(verworfen)}")
            print("Die cURL-Datei kann jetzt gelöscht werden.")
            return 0

        if args.status:
            try:
                kopf = sitzung_laden()
            except KeineSitzung as e:
                print(e)
                return 1
            print(f"{SITZUNG}:")
            for name, zweck in GEBRAUCHT.items():
                print(f"  {zweck}: {'vorhanden' if kopf.get(name) else 'fehlt'}")
            print("Probe:", end=" ")
            try:
                korb = warenkorb()
                print(f"Warenkorb lesbar, {len(_posten(korb))} Posten.")
            except (RuntimeError, KeineSitzung) as e:
                print(f"nicht lesbar — {e}")
                return 1
            return 0

        if args.hinzufuegen or args.menge or args.sku:
            katalog = [_wunsch_parsen(a) for a in (args.hinzufuegen or [])]
            katalog += [_wunsch_parsen(a, standard=0) for a in (args.menge or [])]
            wuensche = [_wunsch_parsen(a) for a in (args.sku or [])]

            if katalog:
                lager = lager_bestimmen(args.plz)
                gefunden = sku_aufloesen(lager, [nr for nr, _ in katalog])
                print("Aufgelöst (Katalognummer -> SKU):")
                for nr, menge in katalog:
                    prod = gefunden[nr]
                    preis = "—" if prod.preis_eur is None else f"{prod.preis_eur:.2f} €"
                    print(f"  {nr} -> {prod.sku}  {prod.name[:36]:38} {preis}  Menge {menge}")
                    wuensche.append((prod.sku, menge))

            antwort = positionen_setzen(wuensche)
            if args.json:
                print(json.dumps(antwort, ensure_ascii=False, indent=2))
            else:
                print("Warenkorb danach:")
                korb_zeigen(antwort if _posten(antwort) else warenkorb())
            return 0

        if args.warenkorb:
            korb = warenkorb()
            print(json.dumps(korb, ensure_ascii=False, indent=2) if args.json else "")
            if not args.json:
                korb_zeigen(korb)
            return 0

        ap.print_help()
        return 0

    except (KeineSitzung, RuntimeError, ValueError, OSError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
