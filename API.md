# Flaschenpost-Endpunkte — Messprotokoll

Alles hier ist durch Beobachtung entstanden: Shop aufrufen, ausgeliefertes JavaScript lesen,
Endpunkte einzeln mit `curl` prüfen. **Es gibt keine offizielle Dokumentation und keinen
offiziellen Zugang.** Stand aller Messungen: **05.12.2026**, gegengeprüft an zwei Lagern
(36 = Berlin, und einem zweiten im Berliner Umland).

Was Flaschenpost als „Partnerprogramm" führt, ist Affiliate-Marketing über ein Netzwerk —
keine Schnittstelle. Eine nachgebaute Bibliothek von Dritten existiert nicht (anders als bei
Picnic oder REWE); dieses Repo fängt bei Null an.

## Die Zweiteilung, die alles entscheidet

| Bereich | Erreichbar? | Nötig |
|---|---|---|
| Liefergebiet (`/api/zipcode/…`) | **ja** | nichts |
| Produkte, Preise, Kategorien, Angebote (`/php-product-api/…`) | **ja** | nichts |
| Warenkorb, Lieferfenster, Bestellung, Bezahlung, Empfehlungen | nein | Abo-Schlüssel des Shops + Session |

Die zweite Zeile ist der Grund für die Zweiteilung dieses Repos: `flaschenpost.py` braucht nichts,
`konto.py` braucht eine Sitzung aus dem Browser. Die Dienste dort
(`/webshop-cart-api/`, `/webshop-slots-api/`, `/webshop-checkout-api/`, `/ds-recommendation-api/`,
dazu Dienste auf `api.flaschenpost.de`) liegen hinter einem API-Management-Gateway. Ein Aufruf
ohne Header antwortet:

    401 { "message": "Access denied due to missing subscription key." }

Der passende `Ocp-Apim-Subscription-Key` wird dem Browser-Client im JavaScript mitgegeben und ist
darum auffindbar. Er gehört dem Shop, nicht uns, und steht **absichtlich nicht in diesem Repo**.
Was wir benutzen, braucht keinen Schlüssel — also auch keine Ausrede.

Die Anmeldung läuft übrigens über Session → Bearer (`/api/v2/account/session2bearer`,
`/api/v2/account/refresh`); einen OAuth-Weg für Fremde gibt es nicht. Auch das spricht dafür, das
Konto aus dem Spiel zu lassen.

## Offene Endpunkte im Detail

### Liefergebiet

    GET https://www.flaschenpost.de/api/zipcode/{plz}

```json
{"warehouseId":36,"zipCode":"10115","cityName":"Berlin","hasPolygon":false,
 "directOrderForbidden":false,"hasDeliveryFee":true,"minimumOrderValue":29.0,
 "deliveryFeeReleaseLimit":49.00,"deliveryFeeReleaseLimit2":69.00,
 "deliveryFee":3.90,"deliveryFee2":1.80}
```

Liest sich so: 29 € Mindestbestellwert, 3,90 € Lieferkosten, ab 49 € nur 1,80 €, ab 69 € frei.
**Dieser Endpunkt ist die Eintrittskarte** — ohne `warehouseId` geht in der Produkt-API nichts.
Eine nicht belieferte PLZ antwortet ohne `warehouseId`.

### Produkte

Basis: `https://www.flaschenpost.de/php-product-api/v1`

| Pfad | Was |
|---|---|
| `GET /category/warehouse/{lager}` | Kategoriebaum, 16 Oberkategorien mit `children` |
| `GET /products/prv/warehouse/{lager}?…` | Listenansicht („preview") |
| `GET /products/pdp/warehouse/{lager}?ids=…` | Detailansicht |
| `GET /brands/warehouse/{lager}/{brand_id}` | Artikel einer Marke |
| `GET /discounts/cart/shopTileDiscounts` | laufende Rabattaktionen, je mit `zipcodes` |

**Die API nennt ihre Parameter selbst.** Ein Aufruf ohne Query antwortet:

    400 {"message":"Request missing Query-Param subcategory_id, ids, article_ids, searchtext, brand_id"}

Erlaubt sind also `subcategory_id`, `ids`, `article_ids`, `searchtext`, `brand_id`.

Zwei gemessene Eigenheiten:

* **`prv` beantwortet `ids=` mit `[]`, `pdp` liefert den Artikel.** Für die Abfrage nach
  Artikelnummer ist also `pdp` der richtige Pfad (geprüft mit 26678).
* **`searchtext` wird angenommen und liefert immer `[]`** (geprüft mit `Kaki`, `kak`, `wasser`,
  `Vittel`, `milch`). Die echte Shop-Suche läuft über `/ds-recommendation-api/…/search` und ist
  schlüsselpflichtig. Darum sucht dieses Repo **lokal** über den Katalog (Unterkategorien
  abklappern, Namen vergleichen, Ergebnisse cachen).

### Datenmodell

Die Antworten sind commercetools-Artikel: `id`, `key` (= Artikelnummer im Shop), `name`,
`slug`, `categories[]`, `masterVariant`, `taxCategory`. Interessant ist `masterVariant`:

* `price.value.centAmount` — **aktueller Preis** in Cent;
* `price.custom.fields` — `RegularPrice` (Streichpreis), `PricePerUnitText` („(0,69 €/Stck)"),
  `RegularPricePerUnitText`, `DiscountPercentage`, `ArticleStatus`, `FrontendDisplayTags`
  (z. B. `topangebot`);
* `price.validFrom` / `validUntil` — Angebote laufen wochenweise;
* `attributes[]` als Liste von `{name, value}`, darunter `ArticleDescription` („1 Stück",
  „500 g", „6 x 1L"), `Volume` + `VolumeUnit`, `IsAvailable`, `DeliveryStateInfo`
  („Bald wieder da!"), `Vegan`/`Vegetarian`/`Glutenfree`/`Lactosefree`, `Ingredients`,
  `LowestPriceInLastMonth` (Omnibus-Pflichtangabe).

Ein Grundpreis steht **nicht** als Zahl drin, nur als Text in `PricePerUnitText`. Darum rechnet
`einheit_parsen()` aus `ArticleDescription` selbst, nach einer einfachen Regel: lieber
„nicht vergleichbar" sagen als eine Zahl erfinden.

### Welcher Preis gilt: `price.value`, nicht `ZipCodeReducedPrice`

Jeder Artikel trägt zusätzlich `ZipCodeReducedPrice`, `…10`, `…20`, `…30`, `…40` mit eigenen
`…PerUnitText`. Das sieht aus wie eine Preisstaffel nach Postleitzahl und ist eine Falle: Bei der
Kaki (26678) steht `price.value` auf 69 ct, `ZipCodeReducedPrice` auf 55 ct und `…40` auf 41 ct.

**Gemessen am 05.12.2026: Der Shop verlangt 69 ct** — also `price.value`. Gegenprobe an zwei
Lagern (36 und einem zweiten): identischer Preis, identische Artikelnummer, und
`ZipCodeReducedPrice` in beiden Fällen 55 ct. Die `ZipCode…`-Felder betreffen somit Sonderzonen
oder Aktionen und **nicht** das Lager, das man abfragt.

Konsequenz für dieses Repo: `price.value` ist der Preis, `Produkt.plz_preise` trägt die anderen
Werte unverändert mit — wer eine Sonderzone untersuchen will, hat sie da, aber niemand rechnet
versehentlich damit.

## Wie wir uns benehmen

* ein Aufruf zur Zeit, mindestens 0,5 s Abstand (`FP_PAUSE`);
* Platten-Cache mit 6 h Gültigkeit (`FP_CACHE`, `FP_CACHE_TTL`) — der Katalog ändert sich
  wochenweise, nicht sekündlich;
* generischer User-Agent. **Nie** Name, Adresse oder Mailadresse in einen Header schreiben;
* keine Massenabfragen, keine Parallelität, kein Konto, keine Bestellung.

## Die konto-nahe Hälfte

**Der Login ist mit Cloudflare Turnstile geschützt.** Im Bundle steht der Aufruf als
`login({captcha, password, username})`, und das Widget wird von
`challenges.cloudflare.com/turnstile/v0/api.js` geladen. Dieses Repo erzeugt **keine**
Turnstile-Token; angemeldet wird im Browser. Der Login-Pfad ist hier absichtlich nicht
dokumentiert — er gehört zu dem Teil, der nicht automatisiert wird.

**Authentifiziert wird über ein Cookie, nicht über einen Bearer-Token.** Der Login setzt
`.AspNetCore.Cookies` (das verschlüsselte Sitzungs-Ticket) plus `.Fp.Session`, `fp_session_active`
und `fp-account-fid`; diese vier zusammen sind die Anmeldung (am 05.12.2026 einzeln gegengeprüft —
die beiden Sitzungs-Cookies allein geben `400`, `fp-account-fid` ist die fehlende Kennung).

Im Bundle steht zwar `POST /api/v2/account/session2bearer`, das aus der Sitzung einen Token machen
soll — **es funktioniert hier aber nicht:** die Antwort ist `500 „Dein Login war nicht erfolgreich"`,
auch mit vollständigem Cookie-Satz. Der Bearer-Weg gehört zum „neuen Login-Dienst" hinter dem
Schalter `cc_useLoginService`, der auf `false` steht (`tT('cc_useLoginService', !1)` im Bundle).
Solange der aus ist, trägt allein das Cookie. `/api/account/session2bearer` ohne `v2` gibt `405`.

**Haltbarkeit (am 05.12.2026 im Cookie-Inspektor abgelesen):** `.AspNetCore.Cookies`, `fp-account-fid`
und `fp_session_active` laufen **~365 Tage** (fester Ablauf, kein gleitendes Fenster — ein „Angemeldet
bleiben"-Cookie). `.Fp.Session` ist dagegen ein **Session-Cookie** ohne eigenes Ablaufdatum; sein
Wert steht in der gespeicherten Sitzung und wird aktuell akzeptiert, die serverseitige Lebensdauer
ist aber unbekannt. Bricht die gespeicherte Sitzung vorzeitig mit `401` ab, liegt es an diesem
Cookie, nicht am Jahres-Ticket — dann im Browser neu anmelden und `--from-curl` wiederholen. Weil das
Ticket fest ein Jahr gilt, muss nichts laufend aufgefrischt werden (anders als bei einem gleitenden
Ablauf, den `urllib` ohne Mitschreiben der Antwort-Cookies verpassen würde).

**Warenkorb** (`/webshop-cart-api/api/…`, Präfix `v2/` abhängig vom Schalter
`cc_useLoginService` — darum beide Varianten versuchen):

| Aufruf | Zweck |
|---|---|
| `GET cart` | Warenkorb lesen |
| `POST cart` mit `{actions:[…]}` | commercetools-Aktionen anwenden |
| `POST addCartPositions` mit `{positions:[…]}` | Artikel setzen |
| `PATCH resurrectCartPositions`, `PATCH refreshPolygonProperties` | Wiederherstellen / Gebiet aktualisieren |

Eine Position ist `{articleId, origin, quantityTotal}`. Zwei Punkte, die man wissen muss:

* **`quantityTotal` ist die Gesamtmenge, kein Zuwachs.** Denselben Aufruf zweimal zu schicken
  verdoppelt nichts — angenehm für Wiederholungen, und `0` entfernt die Position.
* **`origin`** beschreibt, woher der Artikel kam. Die Oberfläche selbst fällt auf `"Unknown"`
  zurück, wenn sie es nicht weiß; genau das sendet `konto.py`, statt einen Klick vorzutäuschen.

Nötige Kopfzeilen neben Cookie und Abo-Schlüssel: `cart-id` (die Warenkorb-Kennung) und
`X-fp-frontend-version`.

**Nicht eingebaut und aktiv geblockt:** `checkout/init`, `checkout/complete`,
`order/changepreorderslot`, `payment/*` und die Lieferfenster. `konto.py` prüft den Pfad gegen ein
Muster, **bevor** eine Anfrage rausgeht — der Fehler kommt also aus dem eigenen Code, nicht vom
Server.
