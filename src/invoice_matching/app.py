"""The web API, and the page that uses it."""

import io
import os
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import demo, letters
from .matching import Match
from .pages import render
from .reading import Invoice, Model, Reading
from .store import Person, Refused, Store, doubts
from .worker import Worker

MAX_FILE = 10 * 1024 * 1024
COOKIE = "session"


class SignIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class Correction(BaseModel):
    version: int
    data: Invoice


class SameItem(BaseModel):
    version: int
    line: int
    order_line: int


class Approval(BaseModel):
    version: int
    pay: Literal["owed", "all"]
    reason: str = Field(default="", max_length=1000)


class Rejection(BaseModel):
    version: int
    reason: str = Field(max_length=1000)


class Limit:
    """At most `count` calls a minute from one address."""

    def __init__(self, count: int) -> None:
        self.count = count
        self.calls: dict[str, deque[float]] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        now, calls = time.monotonic(), self.calls[request.client.host if request.client else "?"]
        while calls and calls[0] < now - 60:
            calls.popleft()
        if len(calls) >= self.count:
            raise HTTPException(429, "Too many tries. Wait a minute.")
        calls.append(now)
        if len(self.calls) > 10_000:
            self.calls.clear()


def create_app(store: Store, model: Model | None = None, *, work: bool = True) -> FastAPI:
    worker = Worker(store, model)

    @asynccontextmanager
    async def life(_: FastAPI) -> AsyncIterator[None]:
        store.prepare()
        if work:
            worker.start()
        yield
        if work:
            worker.stop()

    app = FastAPI(title="Invoice Matching", lifespan=life, docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.worker = worker

    def me(session: Annotated[str | None, Cookie()] = None) -> Person:
        person = store.who(session) if session else None
        if not person:
            raise HTTPException(401, "Sign in first.")
        return person

    Me = Annotated[Person, Depends(me)]

    @app.exception_handler(Refused)
    async def refused(_: Request, error: Refused) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, error.status)

    @app.middleware("http")
    async def headers(request: Request, go: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await go(request)
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["referrer-policy"] = "same-origin"
        if not request.url.path.startswith("/api/docs"):
            response.headers["content-security-policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
            )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("cache-control", "no-store")
        return response

    def signed_in(request: Request, token: str) -> Response:
        response = Response(status_code=204)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure, max_age=12 * 3600)
        return response

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        with store.system() as db:
            db.execute("select 1")
        return {"ok": True}

    @app.post("/api/sign-in", dependencies=[Depends(Limit(10))])
    def sign_in(body: SignIn, request: Request) -> Response:
        token = store.sign_in(body.email, body.password)
        if not token:
            raise HTTPException(401, "That email and password don't match.")
        return signed_in(request, token)

    @app.post("/api/sign-out")
    def sign_out(session: Annotated[str | None, Cookie()] = None) -> Response:
        if session:
            store.sign_out(session)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    @app.post("/api/demo", dependencies=[Depends(Limit(6))])
    def start_demo(request: Request) -> Response:
        return signed_in(request, demo.open_company(store))

    @app.post("/api/demo/{role}")
    def switch_person(role: str, person: Me, request: Request) -> Response:
        token = demo.switch(store, person, role)
        if not token:
            raise HTTPException(404)
        return signed_in(request, token)

    @app.get("/api/me")
    def who(person: Me) -> dict[str, Any]:
        return person.model_dump(mode="json") | {"samples": demo.tray() if person.demo else []}

    @app.get("/api/summary")
    def summary(person: Me) -> dict[str, Any]:
        with store.company(person.company) as db:
            row = db.execute(
                """select count(*) filter (where state = 'waiting') as waiting,
                          count(*) filter (where state = 'review') as review,
                          count(*) filter (where state = 'approved') as approved,
                          count(*) filter (where state = 'review' and match->'findings' = '[]') as clean
                   from invoice"""
            ).fetchone()
            held = db.execute(
                """select data->>'currency' as currency, sum((match->>'overcharged')::numeric) as amount
                   from invoice where state in ('review', 'approved') and (match->>'overcharged')::numeric > 0
                     and (state = 'review' or payable < total) group by 1 order by 2 desc"""
            ).fetchall()
        return {**(row or {}), "held": held}

    @app.get("/api/invoices")
    def invoices(person: Me, q: str = "") -> list[dict[str, Any]]:
        with store.company(person.company) as db:
            return db.execute(
                """select i.id, i.state, i.file_name, i.total, i.payable, i.created, i.problem,
                          coalesce(s.name, i.data->>'supplier') as supplier, i.data->>'currency' as currency,
                          i.data->>'invoice_number' as number, i.data->>'due_date' as due,
                          (i.match->>'overcharged')::numeric as overcharged,
                          jsonb_array_length(coalesce(i.reading->'doubts', '[]')) as doubts,
                          (select coalesce(jsonb_agg(f->>'kind'), '[]') from jsonb_array_elements(i.match->'findings') f) as kinds
                   from invoice i left join supplier s on s.id = i.supplier
                   where %(q)s = '' or concat_ws(' ', s.name, i.data->>'supplier', i.data->>'invoice_number',
                                                 i.data->>'po_number') ilike '%%' || %(q)s || '%%'
                   order by i.created desc, i.id desc limit 200""",
                {"q": q.replace("%", "").replace("_", "")},
            ).fetchall()

    @app.post("/api/invoices", status_code=201, dependencies=[Depends(Limit(30))])
    def upload(person: Me, file: UploadFile) -> dict[str, int]:
        if person.demo:
            raise HTTPException(403, "The demo only takes its own samples, so nobody's real invoices end up here.")
        data = file.file.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise HTTPException(413, "Files can be up to 10 MB.")
        if not data.startswith((b"%PDF-", b"\x89PNG", b"\xff\xd8")):
            raise HTTPException(415, "Send a PDF, PNG or JPEG.")
        added = store.add(person, Path(file.filename or "invoice").name, data)
        worker.wake.set()
        return {"id": added}

    @app.post("/api/samples/{name}", status_code=201)
    def add_sample(name: str, person: Me) -> dict[str, int]:
        data = demo.sample(name)
        if not data or not person.demo:
            raise HTTPException(404)
        added = store.add(person, name, data)
        worker.wake.set()
        return {"id": added}

    def load(person: Person, invoice: int) -> dict[str, Any]:
        with store.company(person.company) as db:
            row = db.execute(
                """select i.id, i.state, i.file_name, i.pages, i.version, i.data, i.reading, i.match, i.payable, i.problem,
                          i.edited_by, i.created, s.name as supplier, s.email as supplier_email,
                          o.id as order_id, o.number as order_number, o.currency as order_currency
                   from invoice i left join supplier s on s.id = i.supplier
                   left join purchase_order o on o.id = i.purchase_order where i.id = %s""",
                [invoice],
            ).fetchone()
            if not row:
                raise HTTPException(404, "There is no such invoice.")
            row["order_lines"] = db.execute(
                """select id, code, description, quantity, unit_price, received,
                          coalesce((select sum(quantity) from charge where order_line = l.id and invoice <> %s), 0) as billed
                   from order_line l where purchase_order = %s order by id""",
                [invoice, row["order_id"]],
            ).fetchall()
            row["events"] = db.execute(
                """select e.what, e.detail, e.at, p.name as person from event e left join person p on p.id = e.person
                   where e.invoice = %s order by e.id""",
                [invoice],
            ).fetchall()
            return row

    @app.get("/api/invoices/{invoice}")
    def one(invoice: int, person: Me) -> dict[str, Any]:
        row = load(person, invoice)
        if row["reading"]:
            reading = Reading.model_validate(row.pop("reading"))
            row["places"] = {k: p.model_dump() for k, p in reading.places.items()}
            row["doubts"] = [d.model_dump() for d in doubts(reading, Invoice.model_validate(row["data"]))]
            row["needs_reason"] = bool(row["doubts"]) or not Match.model_validate(row["match"]).settled
        return row

    @app.get("/api/invoices/{invoice}/pages/{page}")
    def picture(invoice: int, page: int, person: Me) -> Response:
        with store.company(person.company) as db:
            row = db.execute("select file, pages, turns from invoice where id = %s", [invoice]).fetchone()
        if not row or not 0 <= page < row["pages"]:
            raise HTTPException(404)
        image = render(row["file"], page, row["turns"][page] if row["turns"] else 0)
        image.thumbnail((1400, 2000))
        out = io.BytesIO()
        image.save(out, "WEBP", quality=82)
        return Response(out.getvalue(), media_type="image/webp", headers={"cache-control": "private, max-age=3600"})

    @app.put("/api/invoices/{invoice}", status_code=204)
    def correct(invoice: int, body: Correction, person: Me) -> None:
        store.correct(person, invoice, body.version, body.data)

    @app.post("/api/invoices/{invoice}/same-item", status_code=204)
    def same_item(invoice: int, body: SameItem, person: Me) -> None:
        store.confirm_item(person, invoice, body.version, body.line, body.order_line)

    @app.post("/api/invoices/{invoice}/approve", status_code=204)
    def approve(invoice: int, body: Approval, person: Me) -> None:
        store.approve(person, invoice, body.version, pay=body.pay, reason=body.reason)

    @app.post("/api/invoices/{invoice}/reject", status_code=204)
    def reject(invoice: int, body: Rejection, person: Me) -> None:
        store.reject(person, invoice, body.version, body.reason)

    @app.post("/api/invoices/{invoice}/letter", dependencies=[Depends(Limit(20))])
    def letter(invoice: int, person: Me) -> dict[str, str | None]:
        row = load(person, invoice)
        if not row["match"]:
            raise HTTPException(409, "This invoice hasn't been read yet.")
        found, data = Match.model_validate(row["match"]), Invoice.model_validate(row["data"])
        written = letters.draft(data, found, person.name, person.company_name)
        if not written:
            raise HTTPException(409, "There is nothing to ask the supplier.")
        subject, body = written
        if model and not person.demo:
            body = letters.polish(body, model)
        return {"to": row["supplier_email"], "subject": subject, "body": body}

    @app.get("/api/orders")
    def orders(person: Me) -> list[dict[str, Any]]:
        with store.company(person.company) as db:
            rows = db.execute(
                """select o.id, o.number, o.currency, o.shipping, s.name as supplier from purchase_order o
                   join supplier s on s.id = o.supplier order by o.number"""
            ).fetchall()
            lines = db.execute(
                """select l.*, coalesce((select sum(quantity) from charge where order_line = l.id), 0) as billed
                   from order_line l order by id"""
            ).fetchall()
        return [{**r, "lines": [x for x in lines if x["purchase_order"] == r["id"]]} for r in rows]

    page = Path(os.environ.get("WEB_DIR", "web/dist")).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def site(path: str) -> Response:
        if path.startswith("api/"):
            raise HTTPException(404)
        file = (page / path).resolve()
        if file.is_file() and file.is_relative_to(page):
            return FileResponse(file)
        if (page / "index.html").exists():
            return FileResponse(page / "index.html")
        raise HTTPException(404)

    return app


def main() -> FastAPI:
    """uvicorn invoice_matching.app:main --factory"""
    return create_app(Store(os.environ["DATABASE_URL"]), Model.from_env())
