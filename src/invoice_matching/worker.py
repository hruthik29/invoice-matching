"""Reads waiting invoices in the background.

The queue is a Postgres table. A worker leases a job for a few minutes, so if it dies half way the
job comes back by itself, and `skip locked` lets any number of workers share the queue.
"""

from __future__ import annotations

import logging
import threading

from . import demo
from .pages import Document, Unreadable, open_document
from .reading import Model, ModelFailed, Reading, read
from .store import Store, log

TRIES = 4
logger = logging.getLogger("invoice_matching")


class Worker:
    def __init__(self, store: Store, model: Model | None) -> None:
        self.store, self.model = store, model
        self.wake = threading.Event()
        self.stopping = False
        self.thread = threading.Thread(target=self._loop, daemon=True, name="reader")

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopping = True
        self.wake.set()
        self.thread.join(timeout=5)

    def _loop(self) -> None:
        while not self.stopping:
            try:
                if self.one():
                    continue
            except Exception:  # keep the queue moving, whatever one file does
                logger.exception("reading failed")
            self.wake.wait(timeout=2)
            self.wake.clear()

    def one(self) -> bool:
        """Do one job. False if there was nothing to do."""
        with self.store.system() as db:
            job = db.execute(
                """update job set attempts = attempts + 1, run_at = now() + interval '5 minutes'
                   where invoice = (select invoice from job where run_at <= now()
                                    order by run_at for update skip locked limit 1)
                   returning invoice, attempts"""
            ).fetchone()
            if not job:
                return False
            row = db.execute("select file, sha256, company from invoice where id = %s", [job["invoice"]]).fetchone()
            assert row
        try:
            document, reading = self._read(row["file"], row["sha256"])
        except (ModelFailed, Unreadable) as error:
            final = isinstance(error, Unreadable) or job["attempts"] >= TRIES
            logger.warning("invoice %s: %s", job["invoice"], error)
            with self.store.system() as db:
                if final:
                    why = str(error) if isinstance(error, Unreadable) else "The reading service isn't answering."
                    db.execute("update invoice set state = 'unreadable', problem = %s where id = %s",
                               [why[0].upper() + why[1:], job["invoice"]])  # fmt: skip
                    db.execute("delete from job where invoice = %s", [job["invoice"]])
                    log(db, row["company"], job["invoice"], None, "unreadable", reason=why)
                else:
                    db.execute("update job set run_at = now() + %s * interval '10 seconds' where invoice = %s",
                               [2 ** job["attempts"], job["invoice"]])  # fmt: skip
            return True
        # As the company itself, not as the system: a bad invoice can't reach anyone else's data.
        with self.store.company(row["company"]) as db:
            self.store.finish_reading(db, job["invoice"], document, reading)
        with self.store.system() as db:
            db.execute("delete from job where invoice = %s", [job["invoice"]])
        return True

    def _read(self, data: bytes, sha256: str) -> tuple[Document, Reading]:
        if saved := demo.reading(sha256):
            return saved
        if not self.model:
            raise Unreadable("no reading service is set up here, so only the sample invoices can be read")
        document = open_document(data)
        if not document.words:
            raise Unreadable("there is no text in this file")
        return document, read(self.model, document)
