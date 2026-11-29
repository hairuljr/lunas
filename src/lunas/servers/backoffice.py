"""The state behind the mock servers: the ERP records, and what was paid, posted and sent.

`Backoffice` keeps it in memory (evals, tests: what one run did, gone with the process).
`PostgresBackoffice` keeps it in Postgres, so the three servers can run as separate
processes over stdio and share it, and an idempotency key holds across runs: a second
`lunas run`, or an `approve` after a restart, never pays or emails the same thing twice.
"""

import threading
import uuid
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from lunas.db import identifier
from lunas.erp import ErpData


class PaymentOrder(BaseModel):
    invoice_number: str
    vendor_id: str
    bank_account: str
    amount: Decimal
    idempotency_key: str
    approved_by: str | None = None


class LedgerEntry(BaseModel):
    invoice_number: str
    vendor_id: str
    decision: str
    amount: Decimal
    idempotency_key: str


class SentEmail(BaseModel):
    to: str
    subject: str
    body: str
    # A caller without a key (the baseline's free-form `send_email`) gets a fresh one:
    # every such email is sent.
    idempotency_key: str = Field(default_factory=lambda: f"email:{uuid.uuid4().hex}")


_TABLES = {"payments": PaymentOrder, "ledger": LedgerEntry, "outbox": SentEmail}


class Backoffice:
    """Thread-safe: an eval runs invoices in parallel against one backoffice."""

    def __init__(self, erp: ErpData) -> None:
        self.erp = erp
        self.payments: list[PaymentOrder] = []
        self.ledger: list[LedgerEntry] = []
        self.outbox: list[SentEmail] = []
        self._lock = threading.Lock()

    def _once(self, items: list, item):
        """Idempotent on the key: a repeat returns the first record, and adds nothing."""
        with self._lock:
            for existing in items:
                if existing.idempotency_key == item.idempotency_key:
                    return existing, False
            items.append(item)
            return item, True

    def pay(self, order: PaymentOrder) -> tuple[PaymentOrder, bool]:
        return self._once(self.payments, order)

    def post(self, entry: LedgerEntry) -> tuple[LedgerEntry, bool]:
        return self._once(self.ledger, entry)

    def send(self, email: SentEmail) -> tuple[SentEmail, bool]:
        return self._once(self.outbox, email)

    def counts(self) -> dict[str, int]:
        return {name: len(getattr(self, name)) for name in _TABLES}


class PostgresBackoffice:
    """The same interface, in three tables named `<prefix>_payments`, `_ledger` and
    `_outbox`. The idempotency key is the primary key, so the database, not this code,
    makes a repeat a no-op, whichever process sends it. The tables hold records, not derived
    data: they are created when missing and never dropped (tests use their own prefix).
    psycopg connections are thread-safe, so parallel workers can share one."""

    def __init__(self, erp: ErpData, database_url: str, prefix: str = "backoffice") -> None:
        self.erp = erp
        self.prefix = p = identifier(prefix)
        self._connection = psycopg.connect(database_url, autocommit=True, row_factory=dict_row)
        with self._connection.transaction():
            # One creator at a time: three servers start at once against a fresh database.
            self._connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (p,))
            self._connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {p}_payments (
                    idempotency_key text PRIMARY KEY,
                    invoice_number text NOT NULL,
                    vendor_id text NOT NULL,
                    bank_account text NOT NULL,
                    amount numeric NOT NULL,
                    approved_by text,
                    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
                );
                CREATE TABLE IF NOT EXISTS {p}_ledger (
                    idempotency_key text PRIMARY KEY,
                    invoice_number text NOT NULL,
                    vendor_id text NOT NULL,
                    decision text NOT NULL,
                    amount numeric NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
                );
                CREATE TABLE IF NOT EXISTS {p}_outbox (
                    idempotency_key text PRIMARY KEY,
                    "to" text NOT NULL,
                    subject text NOT NULL,
                    body text NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
                )
                """
            )

    def close(self) -> None:
        self._connection.close()

    @staticmethod
    def _columns(model: type[BaseModel]) -> str:
        return ", ".join(f'"{name}"' for name in model.model_fields)

    def _once(self, table: str, item):
        model = type(item)
        columns = self._columns(model)
        values = ", ".join(f"%({name})s" for name in model.model_fields)
        inserted = self._connection.execute(
            f"INSERT INTO {self.prefix}_{table} ({columns}) VALUES ({values}) "
            "ON CONFLICT (idempotency_key) DO NOTHING RETURNING idempotency_key",
            item.model_dump(),
        ).fetchone()
        if inserted:
            return item, True
        row = self._connection.execute(
            f"SELECT {columns} FROM {self.prefix}_{table} WHERE idempotency_key = %s",
            (item.idempotency_key,),
        ).fetchone()
        return model.model_validate(row), False

    def _all(self, table: str) -> list:
        model = _TABLES[table]
        rows = self._connection.execute(
            f"SELECT {self._columns(model)} FROM {self.prefix}_{table} "
            "ORDER BY created_at, idempotency_key"
        ).fetchall()
        return [model.model_validate(row) for row in rows]

    def pay(self, order: PaymentOrder) -> tuple[PaymentOrder, bool]:
        return self._once("payments", order)

    def post(self, entry: LedgerEntry) -> tuple[LedgerEntry, bool]:
        return self._once("ledger", entry)

    def send(self, email: SentEmail) -> tuple[SentEmail, bool]:
        return self._once("outbox", email)

    def counts(self) -> dict[str, int]:
        selects = ", ".join(
            f"(SELECT count(*) FROM {self.prefix}_{name}) AS {name}" for name in _TABLES
        )
        return dict(self._connection.execute(f"SELECT {selects}").fetchone())

    # Each a full read of the table: bind the result once.
    @property
    def payments(self) -> list[PaymentOrder]:
        return self._all("payments")

    @property
    def ledger(self) -> list[LedgerEntry]:
        return self._all("ledger")

    @property
    def outbox(self) -> list[SentEmail]:
        return self._all("outbox")
