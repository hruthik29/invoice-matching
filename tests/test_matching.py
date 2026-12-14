import random
from datetime import date
from decimal import Decimal as D

import pytest

from invoice_matching.matching import Earlier, Match, Order, OrderLine, Rules, match
from invoice_matching.reading import Invoice, Line


def order(**milk: str) -> Order:
    first = {"quantity": "10", "unit_price": "4.00", "received": "10", "billed": "0"} | milk
    return Order(number="PO-1", supplier="Fernhill Dairy Co-op Ltd", currency="USD", lines=[
        OrderLine(id=1, code="MLK2", description="Whole milk 2 L", **{k: D(v) for k, v in first.items()}),
        OrderLine(id=2, description="Salted butter 250 g", quantity=D(5), unit_price=D(20), received=D(5)),
    ])  # fmt: skip


def invoice(*lines: tuple[str, str, str], tax: str = "0", shipping: str = "0", **rest: object) -> Invoice:
    rows = [Line(description=d, quantity=D(q), unit_price=D(p), amount=D(q) * D(p)) for d, q, p in lines]
    total = sum((r.amount for r in rows), D(0)) + D(tax) + D(shipping)
    facts = {"supplier": "FERNHILL DAIRY CO-OP", "invoice_number": "INV-0042", "currency": "USD", "po_number": "PO-1"}
    return Invoice(document_type="invoice", lines=rows, tax=D(tax), shipping=D(shipping), total=total,
                   invoice_date=date(2026, 3, 1), **(facts | rest))  # type: ignore[arg-type]  # fmt: skip


MILK, BUTTER = ("Whole milk 2 L", "10", "4.00"), ("Salted butter 250 g", "5", "20.00")


def kinds(m: Match) -> list[str]:
    return [f.kind for f in m.findings]


def test_an_honest_invoice_passes() -> None:
    m = match(invoice(MILK, BUTTER, tax="14.00"), order())
    assert m.clean and m.payable == D("154.00") and m.pairs == {0: 1, 1: 2}


def test_a_higher_price_is_held_with_the_tax_on_it() -> None:
    m = match(invoice(("Whole milk 2 L", "10", "5.00"), tax="5.00"), order())
    assert kinds(m) == ["price"]
    assert m.findings[0].amount == D("10.00")
    assert m.overcharged == D("11.00") and m.payable == D("44.00")


def test_short_delivery() -> None:
    m = match(invoice(MILK), order(received="7"))
    assert kinds(m) == ["not_received"] and m.overcharged == D("12.00")


def test_goods_billed_twice_on_different_invoices() -> None:
    m = match(invoice(MILK), order(billed="6"))
    assert kinds(m) == ["already_billed"] and m.overcharged == D("24.00")


def test_the_same_goods_twice_on_one_invoice() -> None:
    m = match(invoice(MILK, MILK), order())
    assert kinds(m) == ["already_billed"] and m.overcharged == D("40.00")


def test_price_and_quantity_problems_do_not_count_the_same_money_twice() -> None:
    m = match(invoice(("Whole milk 2 L", "10", "5.00")), order(received="6"))
    # We owe six at the agreed price, whatever else is wrong.
    assert set(kinds(m)) == {"price", "not_received"} and m.payable == D("24.00")


@pytest.mark.parametrize(
    ("number", "same"), [("INV-0042", True), ("inv 42", True), ("INV/0042", True), ("INV-0043", False)]
)
def test_repeated_invoice_numbers(number: str, same: bool) -> None:
    old = [Earlier(id=1, number=number, total=D(1), issued=date(2025, 1, 1))]
    m = match(invoice(MILK), order(), earlier=old)
    assert ("duplicate" in kinds(m)) is same and (m.payable == 0) is same


def test_a_new_number_on_an_old_invoice() -> None:
    old = [Earlier(id=1, number="A-9", total=D("40.00"), issued=date(2026, 2, 27))]
    assert kinds(match(invoice(MILK), order(), earlier=old)) == ["possible_duplicate"]


def test_bank_details() -> None:
    assert match(invoice(MILK, bank_account="12 34 56"), order(), known_account="123456").clean
    assert kinds(match(invoice(MILK, bank_account="999999"), order(), known_account="123456")) == ["bank_changed"]


def test_things_nobody_ordered() -> None:
    m = match(invoice(MILK, ("Fuel surcharge", "1", "15.00"), shipping="8.00"), order())
    assert kinds(m) == ["not_ordered", "extra_charge"] and m.payable == D("40.00")


def test_wrong_order_supplier_or_currency() -> None:
    assert kinds(match(invoice(MILK), None)) == ["no_order"]
    assert kinds(match(invoice(MILK, currency="EUR"), order())) == ["wrong_currency"]
    assert "wrong_supplier" in kinds(match(invoice(MILK, supplier="Saltmarsh Seafood"), order()))


def test_small_differences_are_let_through_up_to_the_limit() -> None:
    cheap = invoice(("Whole milk 2 L", "10", "4.03"))
    assert match(cheap, order()).clean
    assert kinds(match(cheap, order(), rules=Rules(price_percent=D(0)))) == ["price"]


def test_different_wording_is_a_question_until_someone_answers_it() -> None:
    odd = invoice(("Full cream milk 2L", "10", "4.00"))
    assert kinds(match(odd, order())) == ["unsure_match"]
    assert match(odd, order(), aliases={"full cream milk 2 l": 1}).clean


def test_a_different_size_is_not_the_same_item() -> None:
    m = match(invoice(("Whole milk 5 L", "10", "4.00")), order())
    assert kinds(m) == ["unsure_match"]


def test_a_line_with_only_a_total() -> None:
    bill = invoice(MILK)
    bill.lines[0].quantity = bill.lines[0].unit_price = None
    assert match(bill, order()).clean
    assert kinds(match(bill, order(received="8"))) == ["not_received"]


@pytest.mark.parametrize("seed", range(300))
def test_we_never_pay_more_than_is_owed(seed: int) -> None:
    """Plant random wrong prices, quantities, deliveries and earlier bills, then check the total by hand."""
    rng = random.Random(seed)
    names = ["Olive oil", "Bread flour", "Paper napkins", "Espresso beans", "Floor cleaner"]
    wanted, lines, owed = [], [], D(0)
    for n, name in enumerate(rng.sample(names, rng.randint(1, 5))):
        price, received = D(rng.randint(100, 9000)) / 100, rng.randint(0, 20)
        billed, quantity = rng.randint(0, received), rng.randint(1, 25)
        charged = price * rng.choice([1, 1, D("1.2"), D("0.9")])
        wanted.append(
            OrderLine(id=n, description=name, quantity=D(20), unit_price=price, received=D(received), billed=D(billed))
        )
        lines.append(Line(description=name, quantity=D(quantity), unit_price=charged, amount=charged * quantity))
        owed += min(quantity, received - billed) * min(charged, price)
    rng.shuffle(lines)
    total = sum((x.amount for x in lines), D(0))
    bill = Invoice(document_type="invoice", lines=lines, total=total, currency="USD", supplier="A")
    m = match(bill, Order(number="1", supplier="A", currency="USD", lines=wanted),
              rules=Rules(price_percent=D(0), price_amount=D(0)))  # fmt: skip
    assert m.payable is not None and abs(m.payable - owed) <= D("0.10")
