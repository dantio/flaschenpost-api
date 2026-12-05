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
  6. `./konto.py --aus-curl ~/fp-sitzung.txt`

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
    ./konto.py --warenkorb
    ./konto.py --hinzufuegen 26678:2 26672:6
    ./konto.py --menge 26678:0            # 0 entfernt die Position
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Eigenes Verzeichnis sicherstellen: im isolierten Modus (python3 -I) steht es nicht
# automatisch im Suchpfad, und dann fehlt der Katalog-Teil.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flaschenpost as fp  # noqa: E402

SITZUNG = Path(
    os.environ.get("FP_SITZUNG", Path.home() / ".config" / "flaschenpost" / "sitzung.json")
)
CART_API = f"{fp.BASIS}/webshop-cart-api/api"

# Die Oberfläche setzt diesen Wert, wenn sie nicht weiß, woher ein Artikel kam
# (im Bundle: Fallback "Unknown"). Wir tun nicht so, als wäre ein Klick passiert.
HERKUNFT = "Unknown"

# Was aus dem cURL-Aufruf übernommen wird. Mehr nicht — insbesondere keine
# Tracking-Kennungen, die der Shop zur Wiedererkennung mitschickt.
GEBRAUCHT = {
    "cookie": "Sitzung",
    "ocp-apim-subscription-key": "Abo-Schlüssel des Shop-Clients",
    "cart-id": "Warenkorb-Kennung",
    "x-fp-frontend-version": "Frontend-Version",
}
PFLICHT = ("cookie", "ocp-apim-subscription-key")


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

    fehlt = [n for n in PFLICHT if n not in kopf]
    if fehlt:
        raise KeineSitzung(
            "im cURL-Text fehlen: " + ", ".join(f"{n} ({GEBRAUCHT[n]})" for n in fehlt)
            + ".\nStammt die kopierte Anfrage wirklich von `webshop-cart-api`?"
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
            f"keine Sitzung in {SITZUNG}.\nErst `--aus-curl <datei>` ausführen; "
            "wie du den cURL-Text bekommst, steht oben in dieser Datei."
        )
    try:
        kopf = json.loads(SITZUNG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise KeineSitzung(f"Sitzung unlesbar ({e}); `--aus-curl` neu ausführen.") from e
    fehlt = [n for n in PFLICHT if not kopf.get(n)]
    if fehlt:
        raise KeineSitzung("Sitzung unvollständig: " + ", ".join(fehlt))
    return kopf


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
        "User-Agent": fp.USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Cookie": kopf["cookie"],
        "Ocp-Apim-Subscription-Key": kopf["ocp-apim-subscription-key"],
    }
    if kopf.get("cart-id"):
        kopfzeilen["cart-id"] = kopf["cart-id"]
    if kopf.get("x-fp-frontend-version"):
        kopfzeilen["X-fp-frontend-version"] = kopf["x-fp-frontend-version"]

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
                "und `--aus-curl` wiederholen.\nAntwort: " + rumpf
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
    for pfad in ("v2/cart", "cart"):
        try:
            return _aufruf("GET", pfad)
        except RuntimeError as e:
            fehler.append(f"{pfad}: {e}")
    raise RuntimeError("Warenkorb nicht lesbar —\n  " + "\n  ".join(fehler))


def positionen_setzen(wuensche: list[tuple[str, int]]) -> object:
    """[(artikelnummer, gesamtmenge)] — Menge 0 entfernt die Position.

    Der Dienst nimmt die **Gesamtmenge** (`quantityTotal`), nicht einen Zuwachs: Zweimal
    dasselbe zu schicken verdoppelt also nichts. Das ist angenehm beim Wiederholen.
    """
    positionen = [
        {"articleId": str(nr), "origin": HERKUNFT, "quantityTotal": int(menge)}
        for nr, menge in wuensche
    ]
    fehler = []
    for pfad in ("v2/addCartPositions", "addCartPositions"):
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
    posten = _posten(korb)
    if not posten:
        print("Warenkorb leer (oder unbekanntes Format — `--json` zeigt die Rohantwort).")
        return
    for p in posten:
        nr = p.get("articleId") or p.get("article_id") or p.get("sku") or "?"
        name = p.get("name") or p.get("articleName") or ""
        if isinstance(name, dict):
            name = name.get("de-DE") or ""
        menge = p.get("quantity") or p.get("quantityTotal") or p.get("amount") or "?"
        preis = p.get("price") or p.get("totalPrice") or {}
        cent = preis.get("centAmount") if isinstance(preis, dict) else None
        betrag = f"{cent / 100:7.2f} €" if isinstance(cent, int) else ""
        print(f"  {str(nr):>7}  {str(name)[:40]:42} ×{str(menge):>3}  {betrag}")


def _wunsch_parsen(angabe: str, standard: int = 1) -> tuple[str, int]:
    nummer, _, menge = angabe.partition(":")
    nummer = nummer.strip()
    if not nummer.isdigit():
        raise ValueError(f"keine Artikelnummer: {angabe!r} (erwartet z. B. 26678 oder 26678:2)")
    return nummer, int(menge) if menge.strip().isdigit() else standard


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Flaschenpost-Warenkorb über die Browser-Sitzung (kein Login, kein Checkout)"
    )
    ap.add_argument("--aus-curl", metavar="DATEI",
                    help='Sitzung aus „Als cURL kopieren" übernehmen')
    ap.add_argument("--status", action="store_true", help="was gespeichert ist, ohne Werte zu zeigen")
    ap.add_argument("--warenkorb", action="store_true", help="Warenkorb anzeigen")
    ap.add_argument("--hinzufuegen", nargs="+", metavar="NR[:MENGE]", help="Artikel in den Korb")
    ap.add_argument("--menge", nargs="+", metavar="NR:MENGE", help="Menge setzen, 0 entfernt")
    ap.add_argument("--json", action="store_true", help="Rohantwort ausgeben")
    args = ap.parse_args(argv)

    try:
        if args.aus_curl:
            kopf = aus_curl_lesen(Path(args.aus_curl).expanduser())
            sitzung_speichern(kopf)
            print(f"Sitzung gespeichert in {SITZUNG} (chmod 600). Übernommen:")
            for name in GEBRAUCHT:
                if name in kopf:
                    print(f"  {GEBRAUCHT[name]}: vorhanden ({len(kopf[name])} Zeichen)")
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

        if args.hinzufuegen or args.menge:
            wuensche = [_wunsch_parsen(a) for a in (args.hinzufuegen or [])]
            wuensche += [_wunsch_parsen(a, standard=0) for a in (args.menge or [])]
            antwort = positionen_setzen(wuensche)
            if args.json:
                print(json.dumps(antwort, ensure_ascii=False, indent=2))
            else:
                for nr, menge in wuensche:
                    print(f"  {nr}: Menge {menge} gesetzt")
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
