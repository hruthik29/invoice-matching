"""Read the practice invoices and compare every value with the answer key.

uv run python bench/papers.py
uv run --env-file .env python bench/read.py
The model's answers are kept in data/, so scoring again is quick and free.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from invoice_matching import reading
from invoice_matching.pages import Document, Word, open_document

KEPT = Path("data/kept")
FACTS = ("invoice_number", "po_number", "invoice_date", "due_date", "currency", "tax", "total", "document_type")


def pages(path: Path) -> Document:
    data = path.read_bytes()
    kept = KEPT / f"words-{hashlib.sha256(data).hexdigest()[:16]}.json"
    if kept.exists():
        d = json.loads(kept.read_text("utf8"))
        return Document([Word(t, p, tuple(b)) for t, p, b in d["words"]], d["pages"], tuple(d["turns"]))
    d = open_document(data)
    words = [(w.text, w.page, w.box) for w in d.words]
    kept.write_text(json.dumps({"words": words, "pages": d.pages, "turns": d.turns}), "utf8")
    return d


class Remembering(reading.Model):
    """Keeps each answer, keyed by everything that went into it."""

    def ask(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        KEPT.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(json.dumps([self.name, self.effort, prompt, schema]).encode()).hexdigest()[:20]
        kept = KEPT / f"answer-{key}.json"
        if not kept.exists():
            kept.write_text(super().ask(prompt, schema), "utf8")
        return kept.read_text("utf8")


def plain(value: Any) -> Any:
    """Dates as text, amounts as numbers, and text without its case or spaces."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return "".join(value.casefold().split()) if isinstance(value, str) else None if value is None else float(value)


def mistakes(invoice: reading.Invoice, truth: dict[str, Any]) -> list[str]:
    got = [("supplier", invoice.supplier, truth["vendor_name"])]
    got += [(f, getattr(invoice, f), truth.get(f)) for f in FACTS]
    if invoice.subtotal is not None:
        got.append(("subtotal", invoice.subtotal, truth["subtotal"]))
    if len(invoice.lines) != len(truth["lines"]):
        return [f"{len(invoice.lines)} lines, not {len(truth['lines'])}"]
    for n, (line, want) in enumerate(zip(invoice.lines, truth["lines"], strict=True)):
        got += [
            (f"line {n} {f}", getattr(line, f), want.get(f))
            for f in ("description", "quantity", "unit_price", "amount")
        ]
    return [f"{field}: {value!r}, not {want!r}" for field, value, want in got if plain(value) != plain(want)]


def main() -> None:
    KEPT.mkdir(parents=True, exist_ok=True)
    root = Path("data/practice")
    model = reading.Model.from_env()
    if not model:
        sys.exit("Set MODEL_URL and MODEL_NAME first.")
    model = Remembering(model.url, model.name, model.key)
    count: Counter[str] = Counter()
    for name, truth in json.loads((root / "truth.json").read_text("utf8")).items():
        read = reading.read(model, pages(root / name))
        wrong = mistakes(read.invoice, truth)
        count.update(read=1, right=not wrong, photos=name.endswith("jpg"))
        count.update(trusted=not read.doubts, trusted_but_wrong=bool(wrong) and not read.doubts)
        count.update(bad_sums=truth["should_flag"], bad_sums_caught=truth["should_flag"] and bool(read.doubts))
        if wrong:
            print(name, "; ".join(wrong))
    result = {"model": model.name, "date": time.strftime("%Y-%m-%d"), **count}
    Path("results").mkdir(exist_ok=True)
    Path("results/practice.json").write_text(json.dumps(result, indent=2) + "\n", "utf8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
