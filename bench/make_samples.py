"""Builds the demo company: its orders, its invoices and what the AI read from each one.

uv run --env-file .env python bench/make_samples.py
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from papers import Paper, draw, photo
from read import Remembering

from invoice_matching.pages import open_document
from invoice_matching.reading import read

OUT = Path("src/invoice_matching/samples")
NAME = "Finch & Harbour Cafes"


def lines(*rows: tuple[str, str, int, str]) -> list[dict[str, Any]]:
    return [{"code": c, "description": d, "quantity": q, "unit_price": D(p), "amount": D(p) * q} for c, d, q, p in rows]


def order(
    number: str, *rows: tuple[str, str, int, str, int], currency: str = "USD", shipping: str = "0"
) -> dict[str, Any]:
    return {"number": number, "currency": currency, "shipping": shipping, "lines": [
        {"code": c, "description": d, "quantity": q, "unit_price": p, "received": r} for c, d, q, p, r in rows]}  # fmt: skip


SUPPLIERS = [
    {"name": "Fernhill Dairy Co-op", "email": "billing@fernhill.example", "bank_account": "4410027781", "orders": [
        order("PO-2101", ("MK2", "Whole milk 2 L", 120, "2.85", 120), ("BT20", "Salted butter 250 g, case of 20", 6, "58.00", 6)),
        order("PO-2118", ("MK2", "Whole milk 2 L", 150, "2.85", 150), ("YG5", "Plain yoghurt 5 kg", 10, "16.40", 10)),
    ]},
    {"name": "Ridgeline Coffee Importers", "email": "accounts@ridgeline.example", "bank_account": "7702915530", "orders": [
        order("PO-2104", ("ESP1", "Espresso beans, dark roast 1 kg", 80, "18.50", 80), ("DEC1", "Decaf beans 1 kg", 20, "19.75", 20)),
    ]},
    {"name": "Greenacre Produce LLC", "email": "office@greenacre.example", "bank_account": "3308816402", "orders": [
        order("PO-2109", ("TOM5", "Vine tomatoes 5 kg", 24, "12.60", 18), ("SPN1", "Baby spinach 1 kg", 30, "8.20", 30), ("LEM", "Lemons, box of 100", 4, "31.00", 4)),
    ]},
    {"name": "Saltmarsh Seafood Ltd", "email": "ar@saltmarsh.example", "bank_account": "5519004427", "orders": [
        order("PO-2112", ("COD", "Cod fillet, skin on, per kg", 35, "19.90", 35), ("MUS", "Mussels 2 kg net", 20, "11.25", 20)),
    ]},
    {"name": "Cobalt Refrigeration Services", "email": "service@cobalt.example", "bank_account": "9021176658", "orders": [
        order("PO-2097", ("CDR", "Walk-in cold room, 12 m3, installed", 1, "8450.00", 1), ("SVC", "Compressor service call", 2, "185.00", 2)),
    ]},
    {"name": "Oakley Paper & Packaging", "email": "hello@oakley.example", "bank_account": "6120458893", "orders": [
        order("PO-2115", ("CUP12", "Takeaway cup 12 oz (1000)", 12, "64.00", 12), ("NAP2", "Paper napkins 2-ply (2000)", 8, "26.50", 8), ("LID", "Cup lids (1000)", 12, "28.00", 12)),
    ]},
    {"name": "Northgate Cleaning Products", "email": "sales@northgate.example", "bank_account": "2287340916", "orders": [
        order("PO-2120", ("FLR5", "Floor cleaner 5 L", 16, "14.20", 16), ("DEG5", "Kitchen degreaser 5 L", 10, "17.90", 10)),
    ]},
]  # fmt: skip
BANK = {s["name"]: s["bank_account"] for s in SUPPLIERS}


def paper(supplier: str, number: str, issued: date, po: str | None, rows: list[dict[str, Any]], **more: Any) -> Paper:
    more = {"place": "us", "layout": 0, "terms": 30, "rate": D("7.25"), "account": BANK[supplier]} | more
    return Paper(supplier=supplier, buyer=NAME, number=number, issued=issued, po=po, lines=rows, **more)


MILK = lines(("MK2", "Whole milk 2 L", 120, "2.85"), ("BT20", "Salted butter 250 g, case of 20", 6, "58.00"))
# name, paper, photo harshness, already approved
INVOICES = [
    ("fernhill-0731.pdf", paper("Fernhill Dairy Co-op", "INV-00731", date(2026, 11, 16), "PO-2101", MILK), 0, True),
    ("greenacre-5520.pdf", paper("Greenacre Produce LLC", "GA-5520", date(2026, 11, 18), "PO-2109",
        lines(("TOM5", "Vine tomatoes 5 kg", 24, "12.60"), ("SPN1", "Baby spinach 1 kg", 30, "8.20"), ("LEM", "Lemons, box of 100", 4, "31.00")), layout=2), 0, False),
    ("ridgeline-1188.pdf", paper("Ridgeline Coffee Importers", "1188/2026", date(2026, 11, 19), "PO-2104",
        lines(("ESP1", "Espresso beans, dark roast 1 kg", 80, "21.00"), ("DEC1", "Decaf beans 1 kg", 20, "19.75")), layout=1, place="us2", rate=D("6")), 0, False),
    ("saltmarsh-photo.jpg", paper("Saltmarsh Seafood Ltd", "SM-20417", date(2026, 11, 20), "PO-2112",
        lines(("COD", "Cod fillet, skin on, per kg", 35, "19.90"), ("MUS", "Mussels 2 kg net", 20, "11.25")), layout=3, account="8840013925"), 0.9, False),
    ("cobalt-3307.pdf", paper("Cobalt Refrigeration Services", "CR-3307", date(2026, 11, 21), "PO-2097",
        lines(("CDR", "Walk-in cold room, 12 m3, installed", 1, "8450.00"), ("SVC", "Compressor service call", 2, "185.00")), terms=14), 0, False),
    ("oakley-0962.pdf", paper("Oakley Paper & Packaging", "F26-0962", date(2026, 11, 23), "PO-2115",
        lines(("CUP12", "Takeaway cup 12 oz (1000)", 12, "64.00"), ("NAP2", "Serviettes, two ply, 2000", 8, "26.50"), ("LID", "Cup lids (1000)", 12, "28.00")), layout=1, shipping=D("38.00")), 0, False),
    ("fernhill-0744.pdf", paper("Fernhill Dairy Co-op", "INV-00744", date(2026, 11, 24), "PO-2118",
        lines(("MK2", "Whole milk 2 L", 150, "2.85"), ("YG5", "Plain yoghurt 5 kg", 10, "16.40"))), 0, False),
    ("northgate-310.pdf", paper("Northgate Cleaning Products", "310", date(2026, 11, 25), "PO-2120",
        lines(("FLR5", "Floor cleaner 5 L", 16, "14.20"), ("DEG5", "Kitchen degreaser 5 L", 10, "17.90")), layout=2, total_error=D("90.00")), 0, False),
]  # fmt: skip
TRAY = [
    ("fernhill-copy.jpg", "A phone photo of an invoice you already paid", paper("Fernhill Dairy Co-op", "INV-00731", date(2026, 11, 16), "PO-2101", MILK), 1.1),
    ("cobalt-3341.pdf", "Two service calls that were already billed", paper("Cobalt Refrigeration Services", "CR-3341", date(2026, 11, 30), "PO-2097",
        lines(("SVC", "Compressor service call", 2, "185.00")), terms=14), 0),
    ("greenacre-sideways.jpg", "A sideways photo with no order number", paper("Greenacre Produce LLC", "GA-5561", date(2026, 12, 1), None,
        lines(("TOM5", "Vine tomatoes 5 kg", 10, "12.60")), layout=2), 0.8),
]  # fmt: skip


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    model = Remembering(os.environ["MODEL_URL"], os.environ["MODEL_NAME"], os.environ["MODEL_KEY"])
    rng = random.Random(4)
    readings = {}

    def add(name: str, p: Paper, harsh: float) -> None:
        data = draw(p)
        if harsh:
            data = photo(data, rng, harsh)
            if "sideways" in name:
                from io import BytesIO

                from PIL import Image

                out = BytesIO()
                Image.open(BytesIO(data)).rotate(90, expand=True).save(out, "JPEG", quality=80)
                data = out.getvalue()
        (OUT / name).write_bytes(data)
        document = open_document(data)
        result = read(model, document)
        print(
            name,
            result.invoice.invoice_number,
            result.invoice.total,
            p.total,
            [f"{d.field}: {d.why}" for d in result.doubts],
        )
        readings[hashlib.sha256(data).hexdigest()] = {"pages": document.pages, "turns": document.turns,
                                                      "reading": result.model_dump(mode="json")}  # fmt: skip

    for name, p, harsh, _ in INVOICES:
        add(name, p, harsh)
    for name, _, p, harsh in TRAY:
        add(name, p, harsh)
    book = {"name": NAME, "suppliers": SUPPLIERS, "invoices": [{"file": n, "approved": a} for n, _, _, a in INVOICES],
            "tray": [{"file": n, "about": about} for n, about, _, _ in TRAY], "readings": readings, "read_by": model.name}  # fmt: skip
    (OUT / "company.json").write_text(json.dumps(book, indent=1), "utf8")


if __name__ == "__main__":
    main()
