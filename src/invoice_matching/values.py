"""Turn text printed on an invoice into numbers and dates.

The same marks mean different things in different countries: 1.234 may be a thousand or just over
one, and 03/04 may be in March or April. Nothing here guesses silently. The whole document decides,
and when it can't, the caller is told.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")

SYMBOLS = {"€": "EUR", "£": "GBP", "N$": "NAD", "US$": "USD", "A$": "AUD", "C$": "CAD", "₹": "INR", "ZK": "ZMW"}
CODES = {"USD", "EUR", "GBP", "ZAR", "NAD", "BWP", "ZMW", "AUD", "CAD", "INR", "CHF", "SEK", "NOK", "DKK",
         "JPY", "NZD", "SGD", "AED", "KES", "NGN", "PLN", "CZK", "MXN", "BRL"}  # fmt: skip

MONTHS = {
    name: number
    for number, names in enumerate(
        [
            "jan january januar janvier enero",
            "feb february februar février febrero",
            "mar march märz mars marzo",
            "apr april avril abril",
            "may mai mayo",
            "jun june juni juin junio",
            "jul july juli juillet julio",
            "aug august août agosto",
            "sep sept september septembre septiembre",
            "oct october okt oktober octobre",
            "nov november novembre noviembre",
            "dec december dez dezember décembre",
        ],
        start=1,
    )  # fmt: skip
    for name in names.split()
}


def decimal_mark(texts: Iterable[str]) -> str | None:
    """Whether this document writes cents after a dot or a comma, judged from all its amounts."""
    votes = {".": 0, ",": 0}
    for text in texts:
        digits = re.sub(r"[^\d.,]", "", text).strip(".,")
        if "." in digits and "," in digits:
            votes[max(".,", key=digits.rfind)] += 5
        elif found := re.search(r"([.,])(\d+)$", digits):
            if len(found[2]) == 3:  # 1,234 is probably a thousand
                votes["," if found[1] == "." else "."] += 1
            else:
                votes[found[1]] += 5
    if votes["."] == votes[","]:
        return None
    return max(votes, key=lambda mark: votes[mark])


def number(text: str | None, mark: str | None = None) -> Decimal | None:
    """The number in a piece of text, or None if there isn't exactly one."""
    if not text:
        return None
    found = re.findall(r"\d[\d.,'’\s  ]*", text)
    if len(found) != 1:
        return None
    digits = re.sub(r"[\s'’  ]", "", found[0]).strip(".,")
    mark = mark or decimal_mark([digits]) or "."
    other = "," if mark == "." else "."
    digits = digits.replace(other, "")
    if digits.count(mark) > 1:
        return None
    try:
        value = Decimal(digits.replace(mark, "."))
    except InvalidOperation:
        return None
    before = text[: text.index(found[0])]
    after = text[text.index(found[0]) + len(found[0]) :]
    negative = bool(re.search(r"[-−–(]\s*[^\d\s]{0,3}\s*$", before)) or bool(re.match(r"\s*(-|−|CR\b)", after))
    return -value if negative else value


def currency(text: str | None) -> str | None:
    if not text:
        return None
    for code in re.findall(r"[A-Z]{3}", text.upper()):
        if code in CODES:
            return str(code)
    for symbol in sorted(SYMBOLS, key=len, reverse=True):
        if symbol in text:
            return SYMBOLS[symbol]
    return None


def dates(text: str | None) -> list[date]:
    """Every date the text could mean: two for 03/04/2026, one for 23/04/2026."""
    if not text:
        return []
    text = text.strip().lower()
    if found := re.search(r"(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})", text):
        return _real([(int(found[1]), int(found[2]), int(found[3]))])
    if found := re.search(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{4}|\d{2})(?!\d)", text):
        a, b, year = int(found[1]), int(found[2]), _year(found[3])
        return _real([(year, b, a), (year, a, b)])
    words = re.findall(r"\d+|[^\W\d_]+", text)
    month = next((MONTHS[w] for w in words if w in MONTHS), None)
    numbers = [w for w in words if w.isdigit()]
    if month and len(numbers) >= 2:
        day, year_text = sorted(numbers[:2], key=len) if len(numbers[0]) == 4 else numbers[:2]
        return _real([(_year(year_text), month, int(day))])
    return []


def settle_dates(issued: str | None, due: str | None, terms: str | None, hints: Iterable[str] = ()) -> Settled:
    """Pick the meaning of both dates together.

    In order: both must be written the same way round, the gap must match the payment terms, and
    other dates on the page (`hints`) may only fit one way. If two readings are left, say so.
    """
    first, second = dates(issued), dates(due)
    if not first:
        return Settled(None, second[0] if len(second) == 1 else None, len(second) > 1)
    pairs: list[tuple[date, date | None]] = []
    for i, a in enumerate(first):
        if not second:
            pairs.append((a, None))
        for j, b in enumerate(second):
            if len(first) == len(second) == 2 and i != j:
                continue
            pairs.append((a, b))
    ordered = [p for p in pairs if p[1] is None or p[0] <= p[1] <= p[0] + timedelta(days=366)]
    pairs = ordered or pairs
    days = re.search(r"\d+", terms or "")
    if len(pairs) > 1 and days and second:
        fits = [p for p in pairs if p[1] and (p[1] - p[0]).days == int(days[0])]
        pairs = fits or pairs
    if len(pairs) > 1:
        order = {_day_first(h) for h in (*hints, issued or "", due or "")} - {None}
        if len(order) == 1:
            pairs = [pairs[0 if order.pop() else 1]]
    return Settled(pairs[0][0], pairs[0][1], len(pairs) > 1)


class Settled(tuple[date | None, date | None, bool]):
    """Issued, due, and whether another reading was just as good."""

    def __new__(cls, issued: date | None, due: date | None, unsure: bool) -> Settled:
        return super().__new__(cls, (issued, due, unsure))


def _day_first(text: str) -> bool | None:
    found = re.search(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](?:\d{4}|\d{2})(?!\d)", text)
    if found and int(found[1]) > 12:
        return True
    if found and int(found[2]) > 12:
        return False
    return None


def _year(text: str) -> int:
    return int(text) + 2000 if len(text) <= 2 else int(text)


def _real(options: list[tuple[int, int, int]]) -> list[date]:
    out: list[date] = []
    for year, month, day in options:
        try:
            value = date(year, month, day)
        except ValueError:
            continue
        if value not in out and 2000 <= year <= 2100:
            out.append(value)
    return out
