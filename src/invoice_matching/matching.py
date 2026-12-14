"""Compare an invoice with what was ordered, what arrived and what was already billed.

No AI here: the same inputs always give the same findings, and each one says what it is worth.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from .reading import Invoice, Line
from .values import CENT

ZERO = Decimal(0)

Kind = Literal[
    "no_order", "wrong_supplier", "wrong_currency", "duplicate", "possible_duplicate", "bank_changed",
    "not_ordered", "price", "not_received", "already_billed", "extra_charge", "unsure_match",
]  # fmt: skip


class OrderLine(BaseModel):
    id: int
    code: str | None = None
    description: str
    quantity: Decimal
    unit_price: Decimal
    received: Decimal = ZERO
    billed: Decimal = ZERO  # on earlier invoices


class Order(BaseModel):
    number: str
    supplier: str
    currency: str
    lines: list[OrderLine]
    shipping: Decimal = ZERO  # agreed in the order


class Earlier(BaseModel):
    """An invoice we already have from this supplier."""

    id: int
    number: str | None
    total: Decimal | None
    issued: date | None


class Rules(BaseModel):
    """What a company lets through without asking."""

    price_percent: Decimal = Decimal(1)
    price_amount: Decimal = Decimal("5.00")  # per line, whichever is smaller
    extra_amount: Decimal = ZERO


class Finding(BaseModel):
    kind: Kind
    message: str
    line: int | None = None  # position on the invoice
    order_line: int | None = None
    amount: Decimal = ZERO  # overcharged before tax
    quantity: Decimal | None = None  # how many of the goods billed are not owed


class Match(BaseModel):
    findings: list[Finding]
    pairs: dict[int, int] = Field(default_factory=dict)  # invoice line to order line
    overcharged: Decimal = ZERO  # with tax
    payable: Decimal | None = None

    @property
    def clean(self) -> bool:
        return not self.findings

    @property
    def settled(self) -> bool:
        """Every finding is a sum already taken off the payable amount, so nothing is left to judge."""
        return all(f.amount > 0 for f in self.findings)


def match(invoice: Invoice, order: Order | None, *, earlier: list[Earlier] | None = None,
          known_account: str | None = None, aliases: dict[str, int] | None = None,
          rules: Rules | None = None) -> Match:  # fmt: skip
    """`aliases` holds pairings a person confirmed before: a supplier's wording to an order line."""
    rules = rules or Rules()
    findings = _repeats(invoice, earlier or [])
    if known_account and invoice.bank_account and _plain(known_account) != _plain(invoice.bank_account):
        findings.append(Finding(kind="bank_changed", message="The bank account is not the one on file. "
                                "Call the supplier on a number you already have before paying."))  # fmt: skip
    if order is None:
        wanted = f"Order {invoice.po_number} was not found" if invoice.po_number else "The invoice names no order"
        findings.append(Finding(kind="no_order", message=f"{wanted}, so there is nothing to check it against."))
        return Match(findings=findings, payable=invoice.total)
    if invoice.supplier and same_name(invoice.supplier, order.supplier) < 80:
        findings.append(Finding(kind="wrong_supplier", message=f"{invoice.supplier} sent this, but the order "
                                f"was placed with {order.supplier}."))  # fmt: skip
    if invoice.currency and invoice.currency != order.currency:
        findings.append(Finding(kind="wrong_currency", message=f"Billed in {invoice.currency}, "
                                f"ordered in {order.currency}."))  # fmt: skip
        return Match(findings=findings, payable=invoice.total)
    pairs, unsure = pair(invoice.lines, order.lines, aliases or {})
    by_id = {line.id: line for line in order.lines}
    left = {line.id: max(ZERO, line.received - line.billed) for line in order.lines}
    for n, line in enumerate(invoice.lines):
        if n not in pairs:
            findings.append(Finding(kind="not_ordered", line=n, amount=line.amount,
                                    message=f"{line.description} is not on the order."))  # fmt: skip
            continue
        agreed = by_id[pairs[n]]
        if n in unsure:
            findings.append(Finding(kind="unsure_match", line=n, order_line=agreed.id,
                                    message=f'Is "{line.description}" the same as "{agreed.description}"?'))  # fmt: skip
        findings += _check(n, line, agreed, left, rules)
    extra = invoice.shipping - order.shipping
    if extra > rules.extra_amount:
        findings.append(Finding(kind="extra_charge", amount=extra,
                                message=f"Delivery is {extra:,.2f} more than agreed."))  # fmt: skip
    return _settle(invoice, findings, pairs)


def _check(n: int, line: Line, agreed: OrderLine, left: dict[int, Decimal], rules: Rules) -> list[Finding]:
    out: list[Finding] = []
    quantity = line.quantity
    if quantity is None:  # some invoices print only a line total
        quantity = (line.amount / agreed.unit_price).quantize(Decimal(1)) if agreed.unit_price else Decimal(1)
    if not quantity:
        return out
    price = line.amount / quantity
    free = left[agreed.id]
    left[agreed.id] = max(ZERO, free - quantity)
    over = max(ZERO, quantity - free)
    if over:
        before = agreed.received - free  # billed earlier, on another invoice or higher up this one
        kind: Kind = "already_billed" if before > 0 else "not_received"
        why = f"{_count(before)} of the {_count(agreed.received)} delivered were already billed"
        if kind == "not_received":
            why = f"{_count(agreed.received)} arrived" if agreed.received else "none have arrived"
        out.append(Finding(kind=kind, line=n, order_line=agreed.id, amount=(over * price).quantize(CENT), quantity=over,
                           message=f"Billed for {_count(quantity)} of {agreed.description}, but {why}."))  # fmt: skip
    # Charge the price gap only on what we do owe, so nothing is counted twice.
    owed = quantity - over
    gap = price - agreed.unit_price
    allowed = min(rules.price_amount, agreed.unit_price * quantity * rules.price_percent / 100)
    if gap > 0 and gap * quantity > max(allowed, CENT):
        out.append(Finding(kind="price", line=n, order_line=agreed.id, amount=(gap * owed).quantize(CENT),
                           message=f"{agreed.description} costs {price:,.2f} each; "
                           f"the agreed price is {agreed.unit_price:,.2f}."))  # fmt: skip
    return out


def pair(lines: list[Line], ordered: list[OrderLine], aliases: dict[str, int]) -> tuple[dict[int, int], set[int]]:
    """Which order line each charge belongs to, best matches first. Also the ones to double-check.

    A supplier may split one order line over several charges, so an order line can be used again,
    but an unused one wins a tie.
    """
    scores: list[tuple[float, int, int]] = []
    for n, line in enumerate(lines):
        for want in ordered:
            scores.append((_alike(line, want, aliases), n, want.id))
    scores.sort(key=lambda s: (-s[0], s[1], s[2]))
    pairs: dict[int, int] = {}
    used: set[int] = set()
    for fresh in (True, False):
        for score, n, at in scores:
            if n in pairs or score < (60 if fresh else 85) or (fresh and at in used):
                continue
            pairs[n] = at
            used.add(at)
    unsure = {n for score, n, at in scores if pairs.get(n) == at and score < 80}
    return pairs, unsure


def _alike(line: Line, want: OrderLine, aliases: dict[str, int]) -> float:
    if aliases.get(words(line.description)) == want.id:
        return 101
    if line.code and want.code and _plain(line.code) == _plain(want.code):
        return 100
    a, b = words(line.description), words(want.description)
    score = 0.6 * fuzz.token_sort_ratio(a, b) + 0.4 * fuzz.token_set_ratio(a, b)
    price = line.unit_price or (line.amount / line.quantity if line.quantity else None)
    if price and want.unit_price and abs(price - want.unit_price) <= want.unit_price / 50:
        score += 8
    if set(re.findall(r"\d+", a)) != set(re.findall(r"\d+", b)):
        score = min(score - 15, 75)  # a 2 L bottle is not a 5 L bottle, so always ask
    if line.quantity == want.quantity and line.unit_price == want.unit_price:
        score = max(score, 65)  # same count and price under another name: ask
    return min(score, 99)


def _repeats(invoice: Invoice, earlier: list[Earlier]) -> list[Finding]:
    for old in earlier:
        if invoice.invoice_number and old.number and number_key(invoice.invoice_number) == number_key(old.number):
            return [Finding(kind="duplicate", message=f"Invoice {old.number} from this supplier is already here.")]
    for old in earlier:
        close = invoice.invoice_date and old.issued and abs((invoice.invoice_date - old.issued).days) <= 7
        if invoice.total and invoice.total == old.total and close:
            return [Finding(kind="possible_duplicate", message=f"Invoice {old.number} has the same total and "
                            "almost the same date.")]  # fmt: skip
    return []


def _settle(invoice: Invoice, findings: list[Finding], pairs: dict[int, int]) -> Match:
    over = sum((f.amount for f in findings), ZERO)
    if invoice.total is None:
        return Match(findings=findings, pairs=pairs)
    before_tax = invoice.total - invoice.tax
    over = min(over, before_tax)
    with_tax = (over * invoice.total / before_tax).quantize(CENT) if before_tax > 0 else over
    if any(f.kind == "duplicate" for f in findings):
        with_tax = invoice.total
    return Match(findings=findings, pairs=pairs, overcharged=with_tax, payable=invoice.total - with_tax)


def same_name(a: str, b: str) -> float:
    """How alike two company names are, ignoring endings such as Ltd."""
    ends = r"\b(ltd|limited|llc|inc|corp|co|gmbh|plc|pty|cc|group)\b"
    a, b = (" ".join(re.sub(ends, "", words(x)).split()) for x in (a, b))
    return fuzz.token_sort_ratio(a, b) if a and b else 0


def words(text: str) -> str:
    return " ".join(re.findall(r"[a-z]+|\d+", text.casefold()))


def _plain(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def number_key(text: str) -> str:
    """INV-00123 and inv 123 are the same invoice; typing a number twice is how many get paid twice."""
    return re.sub(r"(?<!\d)0+(?=\d)", "", _plain(text))


def _count(value: Decimal) -> str:
    return f"{value.normalize():f}"
