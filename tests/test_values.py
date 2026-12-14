from datetime import date
from decimal import Decimal as D

import pytest

from invoice_matching.values import currency, dates, decimal_mark, number, settle_dates


@pytest.mark.parametrize(("text", "mark", "value"), [
    ("£1,234.56", None, "1234.56"), ("1.234,56 €", None, "1234.56"), ("R 33 282,51", None, "33282.51"),
    ("1,234", None, "1234"), ("1.234", ",", "1234"), ("1.234", ".", "1.234"), ("-US$ 399.73", None, "-399.73"),
    ("(45.00)", None, "-45.00"), ("45.00-", None, "-45.00"), ("Invoice total 12.50", None, "12.50"), ("1'250.00", None, "1250.00"),
])  # fmt: skip
def test_numbers(text: str, mark: str | None, value: str) -> None:
    assert number(text, mark) == D(value)


def test_text_without_one_clear_number() -> None:
    assert number("null") is None and number("3 x 4") is None and number("") is None


def test_the_document_decides_what_a_dot_means() -> None:
    assert decimal_mark(["1.234", "99,50"]) == ","
    assert decimal_mark(["1.234", "99.50"]) == "."
    assert decimal_mark(["12", "15"]) is None


def test_dates() -> None:
    assert dates("3 March 2026") == dates("March 3, 2026") == dates("2026-03-03") == [date(2026, 3, 3)]
    assert dates("03.04.26") == [date(2026, 4, 3), date(2026, 3, 4)]
    assert dates("31/02/2026") == []


def test_the_payment_terms_settle_which_way_round_a_date_is() -> None:
    assert settle_dates("01/02/2026", "03/03/2026", "30 days") == (date(2026, 2, 1), date(2026, 3, 3), False)
    assert settle_dates("04/05/2026", "05/05/2026", "30 days") == (date(2026, 4, 5), date(2026, 5, 5), False)


def test_another_date_on_the_page_settles_it_and_otherwise_we_say_so() -> None:
    assert settle_dates("04/05/2026", None, None, ["delivered 25/04/2026"]) == (date(2026, 5, 4), None, False)
    assert settle_dates("04/05/2026", None, None)[2]


def test_currency() -> None:
    assert currency("US$ 5") == "USD" and currency("N$ 5") == "NAD" and currency("ZAR") == "ZAR"
    assert currency("$5") is None
