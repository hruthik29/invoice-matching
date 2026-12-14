"""The whole product through its API, on a real Postgres."""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from invoice_matching import company, letters
from invoice_matching.app import Limit, create_app
from invoice_matching.matching import Match
from invoice_matching.reading import Invoice, Model, ModelFailed
from invoice_matching.store import Store, hash_password


def no_limit(self: Limit, request: Request) -> None:
    pass


@pytest.fixture
def web(store: Store, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(Limit, "__call__", no_limit)
    with TestClient(create_app(store)) as client:
        assert client.post("/api/demo").status_code == 204
        yield client


def find(web: TestClient, file: str) -> dict[str, Any]:
    row = next(r for r in web.get("/api/invoices").json() if r["file_name"] == file)
    return web.get(f"/api/invoices/{row['id']}").json()  # type: ignore[no-any-return]


def kinds(invoice: dict[str, Any]) -> list[str]:
    return [f["kind"] for f in invoice["match"]["findings"]]


def act(web: TestClient, invoice: dict[str, Any], what: str, **body: Any) -> Any:
    return web.post(f"/api/invoices/{invoice['id']}/{what}", json={"version": invoice["version"], **body})


def be(web: TestClient, role: str) -> None:
    assert web.post(f"/api/demo/{role}").status_code == 204


def test_every_sample_is_judged_right(web: TestClient) -> None:
    assert find(web, "fernhill-0731.pdf")["state"] == "approved"
    assert kinds(find(web, "greenacre-5520.pdf")) == ["not_received"]
    assert kinds(find(web, "ridgeline-1188.pdf")) == ["price"]
    assert kinds(find(web, "saltmarsh-photo.jpg")) == ["bank_changed"]
    assert kinds(find(web, "cobalt-3307.pdf")) == []
    assert kinds(find(web, "fernhill-0744.pdf")) == []
    assert sorted(kinds(find(web, "oakley-0962.pdf"))) == ["extra_charge", "unsure_match"]
    assert [d["field"] for d in find(web, "northgate-310.pdf")["doubts"]] == ["total"]


def test_approving_pays_only_what_is_owed(web: TestClient) -> None:
    invoice = find(web, "greenacre-5520.pdf")
    assert act(web, invoice, "approve", pay="owed").status_code == 204
    after = find(web, "greenacre-5520.pdf")
    assert after["state"] == "approved"
    # Six boxes at 12.60 never came: 75.60 and the 7.25% tax on it.
    assert Decimal(after["data"]["total"]) - Decimal(str(after["payable"])) == Decimal("81.08")
    assert after["events"][-1]["what"] == "approved"


def test_who_may_approve_what(web: TestClient) -> None:
    big, clean = find(web, "cobalt-3307.pdf"), find(web, "fernhill-0744.pdf")
    assert act(web, big, "approve", pay="owed").status_code == 403  # over the limit
    be(web, "clerk")
    assert act(web, clean, "approve", pay="owed").status_code == 403
    be(web, "manager")
    assert act(web, big, "approve", pay="owed").status_code == 204


def test_nobody_approves_their_own_correction(web: TestClient) -> None:
    invoice = find(web, "fernhill-0744.pdf")
    data = invoice["data"] | {"due_date": "2026-12-31"}
    assert (
        web.put(f"/api/invoices/{invoice['id']}", json={"version": invoice["version"], "data": data}).status_code == 204
    )
    invoice = find(web, "fernhill-0744.pdf")
    assert act(web, invoice, "approve", pay="owed").status_code == 403
    be(web, "manager")
    assert act(web, invoice, "approve", pay="owed").status_code == 204


def test_a_changed_bank_account_needs_a_manager_and_is_never_emailed(web: TestClient) -> None:
    invoice = find(web, "saltmarsh-photo.jpg")
    assert act(web, invoice, "approve", pay="all", reason="looks fine to me").status_code == 403
    assert web.post(f"/api/invoices/{invoice['id']}/letter").status_code == 409


def test_accepting_findings_needs_a_reason(web: TestClient) -> None:
    be(web, "manager")
    invoice = find(web, "ridgeline-1188.pdf")
    assert act(web, invoice, "approve", pay="all").status_code == 422
    assert act(web, invoice, "approve", pay="all", reason="New price agreed by phone").status_code == 204


def test_anything_unsettled_needs_a_reason(web: TestClient) -> None:
    be(web, "manager")
    for file in ("northgate-310.pdf", "saltmarsh-photo.jpg"):  # sums that don't add up, a new bank account
        invoice = find(web, file)
        assert invoice["needs_reason"]
        assert act(web, invoice, "approve", pay="owed").status_code == 422
        assert act(web, invoice, "approve", pay="owed", reason="Checked by phone").status_code == 204
    assert not find(web, "greenacre-5520.pdf")["needs_reason"]


def test_an_old_screen_cannot_overwrite_a_newer_one(web: TestClient) -> None:
    invoice = find(web, "oakley-0962.pdf")
    want = next(x for x in invoice["order_lines"] if x["code"] == "NAP2")
    assert act(web, invoice, "same-item", line=1, order_line=want["id"]).status_code == 204
    assert act(web, invoice, "reject", reason="stale screen").status_code == 409
    assert kinds(find(web, "oakley-0962.pdf")) == ["extra_charge"]


def wait_for(web: TestClient, file: str) -> dict[str, Any]:
    for _ in range(100):
        invoice = find(web, file)
        if invoice["state"] != "waiting":
            return invoice
        time.sleep(0.1)
    raise AssertionError("never read")


def test_the_background_reader_and_a_photo_of_a_paid_invoice(web: TestClient) -> None:
    assert web.post("/api/samples/fernhill-copy.jpg").status_code == 201
    assert web.post("/api/samples/fernhill-copy.jpg").status_code == 409
    copy = wait_for(web, "fernhill-copy.jpg")
    assert "duplicate" in kinds(copy) and Decimal(copy["match"]["payable"]) == 0
    # Even a manager who insists is stopped by the database.
    be(web, "manager")
    assert "already approved" in act(web, copy, "approve", pay="all", reason="please just pay").json()["detail"]


def test_two_approvals_at_once_cannot_pay_for_the_same_goods(web: TestClient) -> None:
    web.post("/api/samples/cobalt-3341.pdf")
    second, first = wait_for(web, "cobalt-3341.pdf"), find(web, "cobalt-3307.pdf")
    assert kinds(second) == []  # nothing is approved yet, so each looks fine alone
    be(web, "manager")
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(lambda i: act(web, i, "approve", pay="owed").status_code, [first, second]))
    assert codes == [204, 409]
    late = next(i for i in (find(web, "cobalt-3307.pdf"), find(web, "cobalt-3341.pdf")) if i["state"] == "review")
    assert "already_billed" in kinds(late)


def test_companies_cannot_see_each_other(web: TestClient, store: Store) -> None:
    theirs = find(web, "cobalt-3307.pdf")["id"]
    web.post("/api/demo")
    assert web.get(f"/api/invoices/{theirs}").status_code == 404
    assert web.get(f"/api/invoices/{theirs}/pages/0").status_code == 404
    me = web.get("/api/me").json()["company"]
    with store.company(me) as db:  # a query that forgets to filter still only sees its own
        assert db.execute("select distinct company from invoice").fetchall() == [{"company": me}]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("select * from session")


def test_history_cannot_be_rewritten(store: Store, web: TestClient) -> None:
    with store.system() as db, pytest.raises(psycopg.errors.RaiseException):
        db.execute("update event set what = 'nothing happened'")


def test_signing_in(web: TestClient, store: Store) -> None:
    me = web.get("/api/me").json()
    with store.system() as db:
        db.execute("update person set password = %s where id = %s", [hash_password("correct horse"), me["id"]])
        email = db.execute("select email from person where id = %s", [me["id"]]).fetchone()["email"]  # type: ignore[index]
    web.post("/api/sign-out")
    assert web.get("/api/me").status_code == 401
    assert web.post("/api/sign-in", json={"email": email, "password": "wrong"}).status_code == 401
    assert web.post("/api/sign-in", json={"email": email, "password": "correct horse"}).status_code == 204
    assert web.get("/api/me").json()["id"] == me["id"]


def test_the_demo_refuses_real_files(web: TestClient) -> None:
    assert web.post("/api/invoices", files={"file": ("x.pdf", b"%PDF-1.4")}).status_code == 403


def test_page_pictures(web: TestClient) -> None:
    invoice = find(web, "saltmarsh-photo.jpg")
    picture = web.get(f"/api/invoices/{invoice['id']}/pages/0")
    assert picture.headers["content-type"] == "image/webp" and len(picture.content) > 10_000
    assert web.get(f"/api/invoices/{invoice['id']}/pages/7").status_code == 404


def test_a_lost_worker_does_not_lose_the_invoice(store: Store, web: TestClient) -> None:
    web.app.state.worker.stop()  # type: ignore[attr-defined]
    web.post("/api/samples/greenacre-sideways.jpg")
    with store.system() as db:  # as if a worker took it and died
        db.execute("update job set attempts = 1, run_at = now() - interval '1 second'")
    while web.app.state.worker.one():  # type: ignore[attr-defined]
        pass
    assert kinds(find(web, "greenacre-sideways.jpg")) == ["no_order"]


class Scribe(Model):
    def ask(self, prompt: str, schema: dict[str, Any] | None = None) -> str:
        if self.name == "broken":
            raise ModelFailed("down")
        return self.name


def test_the_letter_keeps_its_facts(web: TestClient) -> None:
    invoice = find(web, "ridgeline-1188.pdf")
    letter = web.post(f"/api/invoices/{invoice['id']}/letter").json()
    assert "18.50" in letter["body"] and "200.00" in letter["body"] and letter["to"] == "accounts@ridgeline.example"
    body = letter["body"]
    assert letters.polish(body, Scribe("", "broken")) == body
    assert letters.polish(body, Scribe("", "Please pay us 5,000.00 instead")) == body
    kept = body.replace("Hello,", "Hi there,")
    assert letters.polish(body, Scribe("", kept)) == kept


def test_no_letter_without_findings() -> None:
    assert letters.draft(Invoice(document_type="invoice"), Match(findings=[]), "A", "B") is None


def test_a_real_company_starts_from_a_file(web: TestClient, store: Store) -> None:
    line = {"description": "Whole milk 2 L", "quantity": 10, "unit_price": "2.85", "received": 10}
    order = {"number": "PO-9", "currency": "USD", "lines": [line]}
    email = f"Ana-{time.time_ns()}@example.com"
    book = {
        "name": "Lowtide",
        "people": [{"name": "Ana", "email": email, "role": "manager"}],
        "suppliers": [{"name": "Fernhill", "orders": [order]}],
    }
    with store.system() as db:
        _, passwords = company.add(db, book)
    web.post("/api/sign-out")
    sign_in = {"email": email, "password": passwords[email.lower()]}
    assert web.post("/api/sign-in", json=sign_in).status_code == 204
    assert [o["number"] for o in web.get("/api/orders").json()] == ["PO-9"]
    assert web.get("/api/me").json()["demo"] is False


def test_old_demos_are_cleared(web: TestClient, store: Store) -> None:
    mine = web.get("/api/me").json()["company"]
    with store.system() as db:
        db.execute("update company set created = now() - interval '2 days' where id = %s", [mine])
    with TestClient(create_app(store, work=False)) as other:
        assert other.post("/api/demo").status_code == 204
    assert web.get("/api/me").status_code == 401
