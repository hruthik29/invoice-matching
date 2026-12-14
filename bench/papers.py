"""Makes invoices to practise on: several layouts, countries and kinds of damage.

uv run python bench/papers.py    writes 90 of them and their answers to data/practice
"""

from __future__ import annotations

import io
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

CENT = Decimal("0.01")


@dataclass
class Place:
    currency: str
    symbol: str
    style: str  # how amounts are written
    day: str  # how dates are written
    tax: str
    rates: list[str]
    cities: list[str]


PLACES = {
    "us": Place("USD", "$", "1,234.56", "%m/%d/%Y", "Sales tax", ["7.25", "8.875", "0"], ["Portland, OR 97209", "Austin, TX 78701"]),
    "us2": Place("USD", "US$ ", "1,234.56", "%B %d, %Y", "Tax", ["6", "8.25"], ["Raleigh, NC 27601", "Denver, CO 80202"]),
    "gb": Place("GBP", "£", "1,234.56", "%d/%m/%Y", "VAT", ["20", "0"], ["Leeds LS2 7DJ", "Bristol BS1 4DJ"]),
    "de": Place("EUR", "€", "1.234,56", "%d.%m.%Y", "MwSt", ["19", "7"], ["20457 Hamburg", "50667 Köln"]),
    "fr": Place("EUR", "EUR ", "1 234,56", "%d-%m-%Y", "TVA", ["20", "5.5"], ["69002 Lyon", "13001 Marseille"]),
    "za": Place("ZAR", "R ", "1 234.56", "%Y/%m/%d", "VAT", ["15"], ["Durban 4001", "Pretoria 0002"]),
    "ca": Place("CAD", "C$", "1,234.56", "%d %b %Y", "GST", ["5"], ["Calgary, AB T2P 1J9", "Halifax, NS B3J 1S9"]),
}  # fmt: skip

SUPPLIERS = ["Fernhill Dairy Co-op", "Marlow & Tate Bakery Supply", "Saltmarsh Seafood Ltd", "Cobalt Refrigeration Services",
             "Greenacre Produce LLC", "Oakley Paper & Packaging", "Brightwater Laundry Group", "Ridgeline Coffee Importers",
             "Harbor Knife & Tool", "Juniper Office Goods", "Northgate Cleaning Products", "Tamarind Spice House"]  # fmt: skip
BUYERS = ["Finch & Harbour Cafes", "Lowtide Restaurants Ltd", "Millbrook Schools Trust", "Orchard Lane Hotels"]
GOODS = [("Whole milk 2 L", 2, 4), ("Salted butter 250 g, case of 20", 48, 70), ("Strong bread flour 25 kg", 18, 32),
         ("Sourdough loaf, sliced", 3, 6), ("Cod fillet, skin on, per kg", 14, 24), ("Takeaway cup 12 oz (1000)", 55, 90),
         ("Compressor service call", 120, 260), ("Vine tomatoes 5 kg", 9, 16), ("Espresso beans, dark roast 1 kg", 13, 26),
         ("Chef's knife 8 in", 40, 95), ("A4 paper, 5 reams", 18, 30), ("Floor cleaner 5 L", 9, 22), ("Smoked paprika 1 kg", 11, 20),
         ("Tablecloth hire and wash", 2, 5), ("Paper napkins 2-ply (2000)", 21, 38), ("Door seal kit, model RX-40", 60, 140),
         ("Baby spinach 1 kg", 6, 11), ("Olive oil 5 L", 28, 52), ("Receipt rolls 80 x 80 mm (20)", 17, 28), ("Delivery, weekend", 15, 40)]  # fmt: skip


@dataclass
class Paper:
    place: str
    layout: int
    supplier: str
    buyer: str
    number: str
    issued: date
    terms: int | None
    po: str | None
    lines: list[dict[str, Any]]
    rate: Decimal
    discount: Decimal = Decimal(0)
    shipping: Decimal = Decimal(0)
    credit: bool = False
    inclusive: bool = False
    total_error: Decimal = Decimal(0)
    account: str = ""
    extra: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        added = sum((x["amount"] for x in self.lines), Decimal(0))
        base = added - self.discount + self.shipping
        if self.inclusive:
            self.tax = (base - base / (1 + self.rate / 100)).quantize(CENT)
            self.subtotal, self.total = base - self.tax, base
        else:
            self.subtotal = added
            self.tax = (base * self.rate / 100).quantize(CENT)
            self.total = base + self.tax
        self.total += self.total_error

    def truth(self) -> dict[str, Any]:
        return {
            "vendor_name": self.supplier, "invoice_number": self.number, "invoice_date": self.issued.isoformat(),
            "due_date": (self.issued + timedelta(self.terms)).isoformat() if self.terms is not None else None,
            "currency": PLACES[self.place].currency, "subtotal": float(self.subtotal), "tax": float(self.tax),
            "total": float(self.total), "document_type": "credit_note" if self.credit else "invoice",
            "lines": [{"description": x["description"], "amount": float(x["amount"]), "alt_amounts": [],
                       **({} if self.layout == 4 else {"quantity": float(x["quantity"]), "unit_price": float(x["unit_price"])})} for x in self.lines],
            "should_flag": bool(self.total_error), "references": [], "po_number": self.po,
            "scored": ["vendor_name", "invoice_number", "invoice_date", "due_date", "currency", "subtotal", "tax", "total",
                       "document_type", "line_items", "flag"],
        }  # fmt: skip


def money(value: Decimal, style: str) -> str:
    whole = f"{value:,.2f}"
    table = {"1,234.56": ",.", "1.234,56": ".,", "1 234,56": " ,", "1 234.56": " ."}[style]
    return whole.translate(str.maketrans({",": table[0], ".": table[1]}))


def draw(p: Paper) -> bytes:
    place = PLACES[p.place]
    out = io.BytesIO()
    c = Canvas(out, pagesize=A4, invariant=1)
    w, h = A4
    body, bold = [("Helvetica", "Helvetica-Bold"), ("Times-Roman", "Times-Bold"), ("Courier", "Courier-Bold")][
        p.layout % 3
    ]
    ink = HexColor(["#1f3a5f", "#7a2e1d", "#22543d", "#000000", "#4a2c6b"][p.layout % 5])
    sign = "-" if p.credit and p.layout % 2 else ""
    cash = lambda v, s=True: f"{sign}{place.symbol if s else ''}{money(abs(v), place.style)}"  # noqa: E731
    day = lambda d: d.strftime(place.day)  # noqa: E731
    title = (
        "CREDIT NOTE"
        if p.credit
        else {"de": "RECHNUNG", "fr": "FACTURE"}.get(p.place, ["INVOICE", "Tax Invoice", "Invoice"][p.layout % 3])
    )
    words = {"de": ("Rechnungsnr.", "Datum", "Fällig am"), "fr": ("Facture n°", "Date", "Échéance")}.get(
        p.place,
        [
            ("Invoice no.", "Date", "Due date"),
            ("Invoice #", "Issued", "Payment due"),
            ("Number", "Invoice date", "Due"),
        ][p.layout % 3],
    )
    facts = [(words[0] if not p.credit else "Credit note no.", p.number), (words[1], day(p.issued))]
    if p.terms is not None:
        facts += [(words[2], day(p.issued + timedelta(p.terms))), ("Terms", f"{p.terms} days")]
    if p.po:
        facts.append((["PO number", "Your order", "Purchase order"][p.layout % 3], p.po))
    facts += p.extra

    def put(
        x: float, y: float, s: str, size: float = 9, font: str = body, right: bool = False, color: Any = black
    ) -> None:
        c.setFont(font, size)
        c.setFillColor(color)
        (c.drawRightString if right else c.drawString)(x, y, s)

    left, right = 45, w - 45
    y = h - 60
    flip = p.layout in (1, 4)
    if p.layout == 3:
        c.setFillColor(ink)
        c.rect(0, h - 85, w, 85, stroke=0, fill=1)
    tone = white if p.layout == 3 else ink
    put(right if flip else left, y, p.supplier, 15, bold, flip, tone)
    put(left if flip else right, y, title, 18, bold, not flip, tone)
    y -= 45 if p.layout == 3 else 16
    for n, s in enumerate(
        [f"{11 + len(p.supplier)} Station Road", place.cities[len(p.supplier) % 2], "accounts@example.com"]
    ):
        put(right if flip else left, y - 12 * n, s, 8.5, right=flip)
    for n, (k, v) in enumerate(facts):
        x = left if flip else 350
        put(x, y - 13 * n, k + ":", 8.5, color=HexColor("#555555"))
        put(x + (95 if flip else 200), y - 13 * n, v, 8.5, bold, not flip)
    y -= max(50, 13 * len(facts) + 18)
    put(left, y, {"de": "Rechnung an", "fr": "Facturé à"}.get(p.place, "BILL TO"), 8, bold, color=ink)
    put(left, y - 13, p.buyer, 9, bold)
    put(left, y - 25, "4 Quay Street", 8.5)
    y -= 55

    # Where each column ends. Some layouts lead with a code, some leave out the unit price.
    code = p.layout in (2, 3)
    cols = [("Qty", 375, "quantity"), ("Unit price", 455, "unit_price"), ("Amount", right, "amount")]
    if p.layout == 4:
        cols = [("Amount", right, "amount")]

    def head() -> None:
        nonlocal y
        if p.layout % 2 == 0:
            c.setFillColor(HexColor("#eeeeee"))
            c.rect(left - 4, y - 4, right - left + 8, 15, stroke=0, fill=1)
        if code:
            put(left, y, "Code", 8.5, bold)
        put(
            left + (55 if code else 0),
            y,
            {"de": "Bezeichnung", "fr": "Désignation"}.get(p.place, "Description"),
            8.5,
            bold,
        )
        for name, x, _ in cols:
            put(x, y, name, 8.5, bold, True)
        c.setStrokeColor(ink)
        c.line(left - 4, y - 5, right + 4, y - 5)
        y -= 19

    head()
    for x in p.lines:
        if y < 150:
            put(right, 60, "Continued on next page", 8, right=True)
            c.showPage()
            y = h - 70
            put(left, y + 25, f"{p.supplier}  {p.number}", 8)
            head()
        if code:
            put(left, y, x["code"], 8.5)
        put(left + (55 if code else 0), y, x["description"], 8.5)
        for _, at, key in cols:
            put(
                at,
                y,
                str(x["quantity"]) if key == "quantity" else cash(x[key], key == "amount" and p.layout == 0),
                8.5,
                right=True,
            )
        y -= 16
    y -= 12
    rows = [({"de": "Nettobetrag", "fr": "Total HT"}.get(p.place, "Subtotal"), p.subtotal)]
    if p.discount:
        rows.append(("Discount", -p.discount))
    if p.shipping:
        rows.append((["Shipping", "Delivery", "Freight"][p.layout % 3], p.shipping))
    rows.append((f"{place.tax} {p.rate}%", p.tax))
    if p.inclusive:
        rows = rows[1:-1] + [(f"Includes {place.tax} {p.rate}% of", p.tax), ("Net amount", p.subtotal)]
    for k, v in rows:
        put(455, y, k, 9, right=True)
        put(right, y, ("-" if v < 0 else "") + cash(abs(v)), 9, right=True)
        y -= 15
    put(
        455,
        y - 3,
        {"de": "Gesamtbetrag", "fr": "Total TTC"}.get(p.place, ["TOTAL", "Amount due", "Total due"][p.layout % 3]),
        11,
        bold,
        True,
    )
    put(right, y - 3, cash(p.total), 11, bold, True)
    if p.account:
        put(left, 80, f"Pay to: {p.supplier}  Account {p.account}", 8)
    c.save()
    return out.getvalue()


def photo(pdf: bytes, rng: random.Random, harsh: float) -> bytes:
    """Make it look like someone photographed the page."""
    import pypdfium2

    image = pypdfium2.PdfDocument(pdf)[0].render(scale=2.2).to_pil().convert("RGB")
    image = image.rotate(
        rng.uniform(-2.5, 2.5) * harsh, expand=True, fillcolor=(205, 200, 190), resample=Image.Resampling.BICUBIC
    )
    shade = Image.linear_gradient("L").resize(image.size).point(lambda v: 255 - int(v * 0.35 * harsh))
    image = Image.composite(image, Image.new("RGB", image.size, (90, 85, 80)), shade)
    if rng.random() < 0.7:
        image = image.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.3) * harsh))
    noise = Image.effect_noise(image.size, 14 * harsh).convert("RGB")
    image = Image.blend(image, noise, 0.06 * harsh)
    if rng.random() < 0.15:
        image = image.rotate(rng.choice([90, 180, 270]), expand=True)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=rng.randint(45, 85))
    return out.getvalue()


def invent(rng: random.Random) -> Paper:
    place = rng.choice(list(PLACES))
    count = rng.choice([1, 2, 3, 3, 4, 5, 6, 8, 12, 38])
    lines = []
    for _ in range(count):
        name, low, high = rng.choice(GOODS)
        price = Decimal(rng.randint(low * 100, high * 100)) / 100
        quantity = rng.randint(1, 60)
        lines.append({"code": f"{name[:2].upper()}{rng.randint(100, 999)}", "description": name, "quantity": quantity,
                      "unit_price": price, "amount": price * quantity})  # fmt: skip
    number = rng.choice(["INV-{:05}", "{:06}", "F26-{:04}", "{:04}/2026"]).format(rng.randint(1, 9999))
    credit = rng.random() < 0.08
    added = sum((x["amount"] for x in lines), Decimal(0))
    return Paper(
        place=place, layout=rng.randrange(5), supplier=rng.choice(SUPPLIERS), buyer=rng.choice(BUYERS), number=number,
        issued=date(2026, 1, 1) + timedelta(rng.randrange(330)), terms=rng.choice([None, 7, 14, 30, 30, 30, 60]),
        po=rng.choice([None, f"PO-{rng.randint(1000, 9999)}", f"45{rng.randint(10000000, 99999999)}"]), lines=lines,
        rate=Decimal(rng.choice(PLACES[place].rates)),
        discount=(added / 20).quantize(CENT) if rng.random() < 0.15 and not credit else Decimal(0),
        shipping=Decimal(rng.randint(500, 4500)) / 100 if rng.random() < 0.2 and not credit else Decimal(0),
        credit=credit, inclusive=rng.random() < 0.08,
        total_error=Decimal(rng.choice(["10.00", "-9.00", "90.00"])) if rng.random() < 0.06 else Decimal(0),
        account=str(rng.randint(10**7, 10**10)) if rng.random() < 0.6 else "",
        extra=[("Customer no.", str(rng.randint(10000, 99999)))] if rng.random() < 0.4 else [],
    )  # fmt: skip


if __name__ == "__main__":
    import json

    folder = Path("data/practice")
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    truth = {}
    for n in range(90):
        paper = invent(rng)
        file = draw(paper)
        shot = n % 3 == 2 and len(paper.lines) < 20
        if shot:
            file = photo(file, rng, rng.uniform(0.4, 1.3))
        name = f"{n:03}.{'jpg' if shot else 'pdf'}"
        (folder / name).write_bytes(file)
        truth[name] = paper.truth()
    (folder / "truth.json").write_text(json.dumps(truth, indent=1))
