"""Draft the email that asks a supplier to put an invoice right.

The facts come from the checks, never from a model. With a model connected it may polish the
wording, and its version is used only if every number in it was in the original.
"""

from __future__ import annotations

import re

from .matching import Match
from .reading import Invoice, Model, ModelFailed

_ASK = {
    "price": "Please send a credit note for the difference, or tell us if a new price was agreed.",
    "not_received": "Please tell us when the rest will arrive, or send a credit note for it.",
    "already_billed": "Please check your records and send a credit note.",
    "not_ordered": "Please tell us who asked for this, or take it off the invoice.",
    "extra_charge": "Please correct the delivery charge.",
    "duplicate": "Please confirm this is a copy, so we can close it.",
    "possible_duplicate": "Please confirm whether this is a separate sale.",
    "wrong_currency": "Please send the invoice again in the currency of the order.",
    "wrong_supplier": "Please tell us how you are connected to this order.",
    "no_order": "Please send us the order number.",
}


def draft(invoice: Invoice, found: Match, sender: str, company: str) -> tuple[str, str] | None:
    """Subject and body, or None if there is nothing to ask the supplier."""
    # A changed bank account is never raised by email: whoever changed it may be the one reading.
    points = [f for f in found.findings if f.kind in _ASK]
    if not points:
        return None
    money = f"{invoice.currency or ''} ".lstrip()
    number = invoice.invoice_number or "without a number"
    lines = [f"Hello,\n\nWe can't pay invoice {number} in full yet:"]
    for f in points:
        worth = f" ({money}{f.amount:,.2f} before tax)" if f.amount else ""
        lines.append(f"- {f.message.rstrip('.')}{worth}. {_ASK[f.kind]}")
    paid = found.payable
    if paid and invoice.total and 0 < paid < invoice.total:
        lines.append(f"\nThe rest, {money}{paid:,.2f} with tax, is not in question.")
    lines.append(f"\nThank you,\n{sender}\n{company}")
    return f"Invoice {number}: a question before we pay", "\n".join(lines)


def polish(body: str, model: Model) -> str:
    """A friendlier wording, or the original if the model changed any fact."""
    prompt = (
        "Rewrite this email to a supplier so it reads naturally: polite, plain and short. Keep every fact, "
        "number, name and request. Add nothing. Answer with the email only.\n\n" + body
    )
    try:
        better = model.ask(prompt).strip()
    except ModelFailed:
        return body
    return better if _numbers(better) == _numbers(body) and len(better) < 2 * len(body) else body


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))
