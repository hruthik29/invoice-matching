"""The database: connections, sign-in and everything that changes an invoice."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from importlib.resources import files
from typing import Any

import psycopg
from psycopg import errors
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from . import matching
from .matching import Earlier, Match, Order, OrderLine, match
from .pages import Document
from .reading import Doubt, Invoice, Reading, sums

Db = psycopg.Connection[DictRow]


class Refused(Exception):
    """Something the rules don't allow, worded for the person who tried it."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


class Person(BaseModel):
    id: int
    company: int
    name: str
    role: str
    company_name: str
    approval_limit: Decimal
    demo: bool


class Store:
    def __init__(self, url: str) -> None:
        self.pool: ConnectionPool[Db] = ConnectionPool(
            url, min_size=1, max_size=8, kwargs={"row_factory": dict_row}, open=True
        )

    def prepare(self) -> None:
        with self.pool.connection() as db:
            db.execute("select pg_advisory_xact_lock(3)")  # two servers may start together
            if not db.execute("select to_regclass('company') as t").fetchone()["t"]:  # type: ignore[index]
                db.execute((files("invoice_matching") / "schema.sql").read_text("utf8"))

    @contextmanager
    def system(self) -> Iterator[Db]:
        """For sign-in and background work, before we know whose data it is."""
        with self.pool.connection() as db:
            yield db

    @contextmanager
    def company(self, company: int) -> Iterator[Db]:
        """One transaction that can only see one company."""
        with self.pool.connection() as db:
            db.execute("set local role invoice_app")
            db.execute("select set_config('app.company', %s, true)", [str(company)])
            yield db

    # Sign-in

    def sign_in(self, email: str, password: str) -> str | None:
        with self.system() as db:
            row = db.execute("select id, password from person where email = %s", [email.strip().lower()]).fetchone()
            # Check a password either way, so the time taken doesn't show which emails exist.
            good = check_password(password, row["password"] if row else _NOBODY)
            return new_session(db, row["id"]) if row and good else None

    def who(self, token: str) -> Person | None:
        with self.system() as db:
            row = db.execute(
                """select p.id, p.company, p.name, p.role, c.name as company_name, c.approval_limit, c.demo
                   from session s join person p on p.id = s.person join company c on c.id = p.company
                   where s.token = %s and s.expires > now()""",
                [_digest(token)],
            ).fetchone()
            return Person(**row) if row else None

    def sign_out(self, token: str) -> None:
        with self.system() as db:
            db.execute("delete from session where token = %s", [_digest(token)])

    # Invoices

    def add(self, me: Person, name: str, data: bytes) -> int:
        with self.company(me.company) as db:
            row = db.execute(
                """insert into invoice (company, file_name, file, sha256) values (%s, %s, %s, %s)
                   on conflict (company, sha256) do nothing returning id""",
                [me.company, name[:200], data, hashlib.sha256(data).hexdigest()],
            ).fetchone()
            if not row:
                raise Refused("This exact file is already here.")
            db.execute("insert into job (invoice) values (%s)", [row["id"]])
            log(db, me.company, row["id"], me.id, "added", file=name[:200])
            return int(row["id"])

    def finish_reading(self, db: Db, invoice: int, document: Document, reading: Reading) -> None:
        row = db.execute(
            """update invoice set reading = %s, data = %s, pages = %s, turns = %s, state = 'review'
               where id = %s and state = 'waiting' returning company""",
            [_json(reading), _json(reading.invoice), document.pages, list(document.turns), invoice],
        ).fetchone()
        if row:
            log(db, row["company"], invoice, None, "read", doubts=len(reading.doubts))
            check(db, row["company"], invoice)

    def correct(self, me: Person, invoice: int, version: int, data: Invoice) -> None:
        with self.company(me.company) as db:
            row = _open(db, invoice, version)
            before, after = Invoice.model_validate(row["data"]), data
            changed = [k for k in Invoice.model_fields if getattr(before, k) != getattr(after, k)]
            if not changed:
                return
            db.execute(
                "update invoice set data = %s, edited_by = %s, version = version + 1, match = null where id = %s",
                [_json(after), me.id, invoice],
            )
            log(db, me.company, invoice, me.id, "corrected", fields=changed)
            check(db, me.company, invoice)

    def confirm_item(self, me: Person, invoice: int, version: int, line: int, order_line: int) -> None:
        """Remember that this supplier's wording means this item, here and on later invoices."""
        with self.company(me.company) as db:
            row = _open(db, invoice, version)
            want = db.execute(
                "select * from order_line where id = %s and purchase_order = %s", [order_line, row["purchase_order"]]
            ).fetchone()
            lines = Invoice.model_validate(row["data"]).lines
            if not want or not 0 <= line < len(lines):
                raise Refused("That item is not on this order.", 404)
            words = matching.words(lines[line].description)
            db.execute(
                """insert into wording (company, supplier, words, item) values (%s, %s, %s, %s)
                   on conflict (supplier, words) do update set item = excluded.item""",
                [me.company, row["supplier"], words, _item(want)],
            )
            db.execute("update invoice set version = version + 1, match = null where id = %s", [invoice])
            log(db, me.company, invoice, me.id, "matched", wording=lines[line].description, item=want["description"])
            check(db, me.company, invoice)

    def approve(self, me: Person, invoice: int, version: int, *, pay: str, reason: str) -> None:
        """`pay` is "owed" for what the checks support, or "all" to accept the findings."""
        # Refuse only after the transaction, so the new findings are saved and can be seen.
        if not self._approve(me, invoice, version, pay, reason):
            raise Refused("Something else changed while you were looking. Check the new findings first.")

    def _approve(self, me: Person, invoice: int, version: int, pay: str, reason: str) -> bool:
        with self.company(me.company) as db:
            row = _open(db, invoice, version)
            if me.role == "clerk":
                raise Refused("Only an approver or a manager can approve.", 403)
            if row["edited_by"] == me.id:
                raise Refused("You corrected this invoice, so someone else has to approve it.", 403)
            # Lock the order, then check again: another invoice for it may have been approved meanwhile.
            if row["purchase_order"]:
                db.execute("select 1 from purchase_order where id = %s for update", [row["purchase_order"]])
            found = check(db, me.company, invoice)
            if _json(found).obj != row["match"]:
                return False
            data = Invoice.model_validate(row["data"])
            if data.total is None or data.currency is None or row["supplier"] is None:
                raise Refused("The supplier, currency and total are needed before this can be approved.")
            if data.document_type != "invoice":
                raise Refused("Only invoices can be approved for payment.")
            amount = data.total if pay == "all" else found.payable
            if amount is None or amount <= 0:
                raise Refused("There is nothing to pay on this invoice.")
            settled = found.clean if pay == "all" else found.settled
            if not (settled and not doubts(Reading.model_validate(row["reading"]), data)) and len(reason.strip()) < 5:
                raise Refused("Say why this is fine to pay as it is.", 422)
            if any(f.kind == "bank_changed" for f in found.findings) and me.role != "manager":
                raise Refused("The bank account has changed. A manager has to approve this.", 403)
            if amount > me.approval_limit and me.role != "manager":
                raise Refused(f"Invoices over {me.approval_limit:,.0f} need a manager.", 403)
            try:
                db.execute(
                    "update invoice set state = 'approved', payable = %s, version = version + 1 where id = %s",
                    [amount, invoice],
                )
            except errors.UniqueViolation as error:
                raise Refused("This invoice number from this supplier was already approved.") from error
            for order_line, quantity in _used(data, found, pay).items():
                db.execute("insert into charge values (%s, %s, %s, %s)", [invoice, me.company, order_line, quantity])
            log(db, me.company, invoice, me.id, "approved", amount=str(amount), reason=reason.strip() or None)
            self._refresh(db, me.company, row)
            return True

    def _refresh(self, db: Db, company: int, approved: DictRow) -> None:
        """What was just paid for may change the findings on other open invoices."""
        others = db.execute(
            """select id from invoice where state = 'review' and (supplier = %s or purchase_order = %s)
               order by id for update skip locked""",  # a locked one is being approved, and checks itself
            [approved["supplier"], approved["purchase_order"]],
        ).fetchall()
        for other in others:
            check(db, company, other["id"])

    def reject(self, me: Person, invoice: int, version: int, reason: str) -> None:
        with self.company(me.company) as db:
            _open(db, invoice, version)
            if me.role == "clerk":
                raise Refused("Only an approver or a manager can reject.", 403)
            if len(reason.strip()) < 5:
                raise Refused("Say why you are rejecting it.", 422)
            db.execute("update invoice set state = 'rejected', version = version + 1 where id = %s", [invoice])
            log(db, me.company, invoice, me.id, "rejected", reason=reason.strip())


def check(db: Db, company: int, invoice: int) -> Match:
    """Find the supplier and order, compare, and save the result."""
    row = db.execute("select data, match from invoice where id = %s for update", [invoice]).fetchone()
    assert row
    data = Invoice.model_validate(row["data"])
    supplier = find_supplier(db, company, data.supplier)
    ordered = _find_order(db, company, data.po_number)
    order, aliases = None, {}
    if ordered:
        order = _order(db, ordered)
        lines = db.execute("select * from order_line where purchase_order = %s", [ordered["id"]]).fetchall()
        known = db.execute("select words, item from wording where supplier = %s", [ordered["supplier"]]).fetchall()
        items = {_item(line): line["id"] for line in lines}
        aliases = {k["words"]: items[k["item"]] for k in known if k["item"] in items}
    earlier = []
    if supplier:
        earlier = [
            Earlier(id=r["id"], number=r["data"]["invoice_number"], total=r["total"], issued=r["data"]["invoice_date"])
            for r in db.execute(
                """select id, data, total from invoice where company = %s and supplier = %s and id <> %s
                   and state in ('review', 'approved') and (state = 'approved' or id < %s)""",
                [company, supplier["id"], invoice, invoice],
            )
        ]
    found = match(data, order, earlier=earlier, aliases=aliases,
                  known_account=supplier["bank_account"] if supplier else None)  # fmt: skip
    db.execute(
        """update invoice set match = %s, supplier = %s, purchase_order = %s, number_key = %s, total = %s,
                  version = version + %s  -- so nobody approves findings they haven't seen
           where id = %s""",
        [_json(found), supplier["id"] if supplier else None, ordered["id"] if ordered else None,
         matching.number_key(data.invoice_number) if data.invoice_number else None, data.total,
         int(row["match"] is not None and row["match"] != _json(found).obj), invoice],
    )  # fmt: skip
    return found


def find_supplier(db: Db, company: int, name: str | None) -> DictRow | None:
    rows = db.execute("select * from supplier where company = %s", [company]).fetchall()
    best = max(rows, key=lambda r: matching.same_name(name or "", r["name"]), default=None)
    return best if best and matching.same_name(name or "", best["name"]) >= 85 else None


def doubts(reading: Reading, data: Invoice) -> list[Doubt]:
    """What is still uncertain: sums as they are now, and doubts about fields nobody has corrected."""
    seen = reading.invoice
    kept = [
        d for d in reading.doubts
        if d.field not in ("subtotal", "total") and not d.field.endswith(".amount")
        and getattr(data, d.field.split(".")[0], None) == getattr(seen, d.field.split(".")[0], None)
    ]  # fmt: skip
    unread = [d for d in reading.doubts if d.field == "total" and "page" in d.why and data.total == seen.total]
    return kept + unread + sums(data)


def _order(db: Db, row: DictRow) -> Order:
    lines = db.execute(
        """select l.*, coalesce((select sum(quantity) from charge where order_line = l.id), 0) as billed
           from order_line l where purchase_order = %s order by id""",
        [row["id"]],
    ).fetchall()
    return Order(number=row["number"], supplier=row["supplier_name"], currency=row["currency"],
                 shipping=row["shipping"], lines=[OrderLine(**line) for line in lines])  # fmt: skip


def _find_order(db: Db, company: int, number: str | None) -> DictRow | None:
    if not number:
        return None
    rows = db.execute(
        """select o.*, s.name as supplier_name from purchase_order o join supplier s on s.id = o.supplier
           where o.company = %s""",
        [company],
    )
    return next((r for r in rows if matching.number_key(r["number"]) == matching.number_key(number)), None)


def _open(db: Db, invoice: int, version: int) -> DictRow:
    row = db.execute("select * from invoice where id = %s for update", [invoice]).fetchone()
    if not row:
        raise Refused("There is no such invoice.", 404)
    if row["state"] != "review":
        raise Refused("This invoice is not open for review.")
    if row["version"] != version:
        raise Refused("Someone else changed this invoice. Reload to see the latest.")
    return row


def _used(data: Invoice, found: Match, pay: str) -> dict[int, Decimal]:
    """How much of each order line this payment covers."""
    used: dict[int, Decimal] = {}
    short = {f.line: f.quantity for f in found.findings if f.kind in ("not_received", "already_billed")}
    for n, at in found.pairs.items():
        quantity = data.lines[n].quantity or Decimal(1)
        if pay != "all":
            quantity -= short.get(n) or Decimal(0)
        if quantity > 0:
            used[at] = used.get(at, Decimal(0)) + quantity
    return used


def log(db: Db, company: int, invoice: int | None, person: int | None, what: str, **detail: Any) -> None:
    db.execute(
        "insert into event (company, invoice, person, what, detail) values (%s, %s, %s, %s, %s)",
        [company, invoice, person, what, Jsonb({k: v for k, v in detail.items() if v is not None})],
    )


def new_session(db: Db, person: int) -> str:
    token = secrets.token_urlsafe(32)
    db.execute("delete from session where expires < now()")
    db.execute("insert into session values (%s, %s, now() + interval '12 hours')", [_digest(token), person])
    return token


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, want = stored.split(":")
    return secrets.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), want)


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


_NOBODY = hash_password(secrets.token_hex(8))


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _item(line: DictRow) -> str:
    return str(line["code"] or matching.words(line["description"]))


def _json(value: BaseModel) -> Jsonb:
    return Jsonb(value.model_dump(mode="json"))
