"""Set up a company: its people, its suppliers, and what was ordered and delivered."""

from __future__ import annotations

import secrets
from typing import Any

from .store import Db, hash_password


def add(db: Db, book: dict[str, Any], *, demo: bool = False) -> tuple[dict[str, int], dict[str, str]]:
    """Returns the last person added in each role, and a new password for each email."""
    company = _id(
        db, "insert into company (name, approval_limit, demo) values (%s, %s, %s) returning id",
        [book["name"], book.get("approval_limit", 1000), demo],
    )  # fmt: skip
    roles, passwords = {}, {}
    for p in book["people"]:
        email = f"{p['role']}-{company}@example.com" if demo else p["email"].strip().lower()
        if not demo:  # nobody signs in to a demo with a password
            passwords[email] = secrets.token_urlsafe(12)
        roles[p["role"]] = _id(
            db, "insert into person (company, name, email, role, password) values (%s, %s, %s, %s, %s) returning id",
            [company, p["name"], email, p["role"], hash_password(passwords[email]) if email in passwords else _LOCKED],
        )  # fmt: skip
    for s in book["suppliers"]:
        supplier = _id(
            db, "insert into supplier (company, name, email, bank_account) values (%s, %s, %s, %s) returning id",
            [company, s["name"], s.get("email"), s.get("bank_account")],
        )  # fmt: skip
        for o in s["orders"]:
            order = _id(
                db, """insert into purchase_order (company, supplier, number, currency, shipping)
                       values (%s, %s, %s, %s, %s) returning id""",
                [company, supplier, o["number"], o["currency"], o.get("shipping", 0)],
            )  # fmt: skip
            for x in o["lines"]:
                db.execute(
                    """insert into order_line
                       (company, purchase_order, code, description, quantity, unit_price, received)
                       values (%s, %s, %s, %s, %s, %s, %s)""",
                    [company, order, x.get("code"), x["description"], x["quantity"], x["unit_price"], x["received"]],
                )
    return roles, passwords


_LOCKED = hash_password(secrets.token_hex(16))


def _id(db: Db, sql: str, values: list[Any]) -> int:
    row = db.execute(sql, values).fetchone()
    assert row
    return int(row["id"])
