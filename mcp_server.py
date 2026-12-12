#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2.2"]
# ///
"""MCP server for flaschenpost.de — catalogue always, cart only when you ask for it.

Lets an assistant (Claude, any MCP client) search the Flaschenpost catalogue, compare unit
prices and — with `--with-cart` — fill your cart. It never orders: checkout, payment and
delivery slots do not exist here, and `konto.py` blocks those paths before any request leaves.

    uv run mcp_server.py --zip 10115                 # catalogue tools only (no account)
    uv run mcp_server.py --zip 10115 --with-cart     # plus cart tools (needs konto.py --from-curl)
    uv run mcp_server.py --selftest                  # list the tools, no network

Register it in an MCP client, e.g. Claude Code:

    claude mcp add flaschenpost -- uv run /path/to/mcp_server.py --zip 10115

The two library files stay standard-library only; this file is the only one with a dependency,
and uv installs it on first start.

Politeness is inherited from flaschenpost.py and not configurable here: one request at a time,
at least 0.5 s apart, 6-hour disk cache.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import flaschenpost as fp  # noqa: E402

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp_types import ToolAnnotations  # noqa: E402

MAX_QUERIES = 30
MAX_POSITIONS = 40
MAX_QUANTITY = 50

READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                        open_world_hint=True)

INSTRUCTIONS = """\
Flaschenpost is a German delivery service (drinks plus a standard grocery range). Product
numbers ("26678") come from the catalogue tools. Batch your work: `search` takes many queries at
once and `set_cart_quantities` takes all positions at once — never one call per product.
Quantities in the cart are TOTALS, not increments. There is no ordering: the user submits the
cart in the shop. Many speciality, baby and gluten-free products are simply not in the range."""


# ---------------------------------------------------------------- formatting


def _product(p: fp.Produkt) -> dict:
    unit = p.grundpreis()
    return {
        "number": p.key,
        "name": p.name,
        "pack": p.packung,
        "price_eur": p.preis_eur,
        "regular_price_eur": None if p.normalpreis_cent is None else p.normalpreis_cent / 100,
        "unit_price": None if unit is None else f"{unit[0]:.2f} €/{unit[1]}",
        "available": p.verfuegbar,
        "note": (p.hinweis or None) if not p.verfuegbar else None,   # shop text, only meaningful when unavailable
    }


# ---------------------------------------------------------------- server


def build(warehouse: int | None, with_cart: bool) -> MCPServer:
    server = MCPServer("flaschenpost", instructions=INSTRUCTIONS)
    state: dict[str, fp.Flaschenpost] = {}

    def shop() -> fp.Flaschenpost:
        if "shop" not in state:
            lager = warehouse
            if lager is None and with_cart:
                import konto
                lager = konto.lager_bestimmen(None)
            if lager is None:
                raise ToolError("no warehouse: start the server with --zip or --warehouse")
            state["shop"] = fp.Flaschenpost(lager)
        return state["shop"]

    @server.tool(annotations=READ)
    def delivery_area(zip_code: str) -> dict:
        """Does Flaschenpost deliver to this German postcode, and on what terms
        (minimum order value, delivery fees, free delivery threshold)?"""
        area = fp.liefergebiet(zip_code)
        if not area:
            return {"delivers": False, "zip_code": zip_code}
        return {"delivers": True, "zip_code": zip_code, "town": area.ort, "warehouse": area.lager,
                "minimum_order_eur": area.mindestbestellwert, "delivery_fee_eur": area.lieferkosten,
                "reduced_fee_from_eur": area.lieferkosten_ab, "reduced_fee_eur": area.lieferkosten2,
                "free_from_eur": area.frei_ab}

    @server.tool(annotations=READ)
    def search(queries: list[str], limit: int = 5) -> dict:
        """Search the catalogue by name. Pass ALL queries in one call (up to 30).
        Matching is word-based and tolerant: word order, umlauts, word stems and compounds
        ("Tofu geräuchert" finds "Räuchertofu"). Returns up to `limit` products per query
        with number, price, pack size, unit price and availability."""
        if not queries:
            raise ToolError("give at least one query")
        if len(queries) > MAX_QUERIES:
            raise ToolError(f"at most {MAX_QUERIES} queries per call")
        limit = max(1, min(int(limit), 20))
        return {q: [_product(p) for p in shop().suche(q, grenze=limit)] for q in queries}

    @server.tool(annotations=READ)
    def products(numbers: list[str]) -> list[dict]:
        """Look up products by their Flaschenpost number (from `search` or `subcategory`)."""
        if not numbers or len(numbers) > MAX_POSITIONS:
            raise ToolError(f"give 1–{MAX_POSITIONS} numbers")
        return [_product(p) for p in shop().artikel(*numbers)]

    @server.tool(annotations=READ)
    def categories() -> list[dict]:
        """The category tree with subcategory ids (for `subcategory`)."""
        return [{"id": str(sub_id), "name": name} for sub_id, name in shop().unterkategorie_ids()]

    @server.tool(annotations=READ)
    def subcategory(subcategory_id: str) -> list[dict]:
        """All products of one subcategory, e.g. to browse a shelf."""
        return [_product(p) for p in shop().unterkategorie(subcategory_id)]

    if with_cart:
        import konto

        def _konto(fn, *args):
            """Session problems and unknown numbers reach the model as a readable reason."""
            try:
                return fn(*args)
            except (RuntimeError, konto.KeineSitzung) as e:
                raise ToolError(str(e)) from None

        def _cart_summary() -> dict:
            raw = _konto(konto.warenkorb)
            lines = []
            for item in konto._posten(raw):
                name = item.get("name") or ""
                if isinstance(name, dict):
                    name = name.get("de-DE") or ""
                cent = (item.get("totalPrice") or {}).get("centAmount")
                lines.append({"number": item.get("productKey"), "name": name,
                              "quantity": item.get("quantity"),
                              "total_eur": cent / 100 if isinstance(cent, int) else None})
            raw = raw if isinstance(raw, dict) else {}
            items = sum(l["total_eur"] or 0 for l in lines)
            fee = ((raw.get("shippingInfo") or {}).get("price") or {}).get("centAmount")
            total = (raw.get("totalPrice") or {}).get("centAmount")
            # Only these fields: the raw cart also carries the delivery address and phone number.
            return {"lines": lines, "items_eur": round(items, 2),
                    "delivery_fee_eur": fee / 100 if isinstance(fee, int) else None,
                    "total_eur": total / 100 if isinstance(total, int) else None}

        @server.tool(annotations=READ)
        def cart() -> dict:
            """The current Flaschenpost cart: lines with number, name, quantity and total."""
            return _cart_summary()

        @server.tool(annotations=WRITE)
        def set_cart_quantities(quantities: dict[str, int]) -> dict:
            """Set the TOTAL quantity of products in the cart, all in one call.
            `quantities` maps product number -> total, e.g. {"26678": 2, "26672": 6}.
            A total is not an increment: if 3 are in the cart and you send 2, there are 2.
            0 removes the line. Check `cart` first when adding to something already there.
            Never orders anything — the user submits the cart in the shop."""
            if not quantities or len(quantities) > MAX_POSITIONS:
                raise ToolError(f"give 1–{MAX_POSITIONS} positions")
            for number, qty in quantities.items():
                if not str(number).isdigit():
                    raise ToolError(f"not a product number: {number!r}")
                if not 0 <= int(qty) <= MAX_QUANTITY:
                    raise ToolError(f"quantity for {number} must be 0–{MAX_QUANTITY}")
            found = _konto(konto.sku_aufloesen, shop().lager, list(quantities))   # catalogue no. -> SKU
            _konto(konto.positionen_setzen, [(found[n].sku, int(q)) for n, q in quantities.items()])
            return _cart_summary()

    return server


def main() -> int:
    ap = argparse.ArgumentParser(description="MCP server for flaschenpost.de (stdio)")
    ap.add_argument("--zip", metavar="ZIP", help="postcode, determines the warehouse")
    ap.add_argument("--warehouse", type=int, metavar="ID", help="warehouse number directly")
    ap.add_argument("--with-cart", action="store_true",
                    help="also offer cart tools (uses the session from konto.py --from-curl)")
    ap.add_argument("--selftest", action="store_true", help="list the tools and exit, no network")
    a = ap.parse_args()

    if a.selftest:
        import asyncio
        for cart_flag in (False, True):
            tools = asyncio.run(build(1, cart_flag).list_tools())
            print(f"with_cart={cart_flag}: " + ", ".join(t.name for t in tools))
        return 0

    warehouse = a.warehouse
    if a.zip:
        area = fp.liefergebiet(a.zip)
        if not area:
            print(f"Flaschenpost does not deliver to {a.zip}", file=sys.stderr)
            return 2
        warehouse = area.lager
    if warehouse is None and not a.with_cart:
        ap.error("give --zip or --warehouse (with --with-cart the stored session's warehouse is used)")
    build(warehouse, a.with_cart).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
