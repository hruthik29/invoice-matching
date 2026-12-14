"""A made-up company to try the product with. Every visitor gets their own copy."""

from __future__ import annotations

import functools
import hashlib
import json
from importlib.resources import files
from typing import Any

from . import company
from .pages import Document
from .reading import Reading
from .store import Person, Store, new_session

_FOLDER = files("invoice_matching") / "samples"
PEOPLE = [
    {"name": "Maya Chen", "role": "clerk"},
    {"name": "Tom Okafor", "role": "approver"},
    {"name": "Priya Nair", "role": "manager"},
]


@functools.cache
def _book() -> dict[str, Any]:
    book: dict[str, Any] = json.loads((_FOLDER / "company.json").read_text("utf8"))
    return book


@functools.cache
def _file(name: str) -> bytes:
    return (_FOLDER / name).read_bytes()


def reading(sha256: str) -> tuple[Document, Reading] | None:
    """What the AI read from a sample earlier, so the demo costs nothing to run."""
    saved = _book()["readings"].get(sha256)
    if not saved:
        return None
    return Document([], saved["pages"], tuple(saved["turns"])), Reading.model_validate(saved["reading"])


def tray() -> list[dict[str, str]]:
    return [{"name": s["file"], "about": s["about"]} for s in _book()["tray"]]


def sample(name: str) -> bytes | None:
    return _file(name) if any(s["file"] == name for s in _book()["tray"]) else None


def open_company(store: Store) -> str:
    """Build a fresh copy and sign in as the approver."""
    book = _book()
    with store.system() as db:
        # A day each, and never more than 200, so visitors can't fill the disk.
        db.execute(
            """delete from company where demo and (created < now() - interval '24 hours'
               or id not in (select id from company where demo order by id desc limit 199))"""
        )
        people, _ = company.add(db, book | {"people": PEOPLE}, demo=True)
        token = new_session(db, people["approver"])
    me = store.who(token)
    assert me
    for paper in book["invoices"]:
        data = _file(paper["file"])
        invoice = store.add(me.model_copy(update={"id": people["clerk"]}), paper["file"], data)
        saved = reading(hashlib.sha256(data).hexdigest())
        assert saved
        with store.company(me.company) as db:
            store.finish_reading(db, invoice, *saved)
        with store.system() as db:
            db.execute("delete from job where invoice = %s", [invoice])
        if paper.get("approved"):
            store.approve(me, invoice, 1, pay="owed", reason="")
    return token


def switch(store: Store, me: Person, role: str) -> str | None:
    """Demo visitors can be anyone in their own copy."""
    with store.system() as db:
        row = db.execute("select id from person where company = %s and role = %s", [me.company, role]).fetchone()
        return new_session(db, row["id"]) if row and me.demo else None
