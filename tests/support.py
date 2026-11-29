"""Helpers shared by the tests."""

import os
from datetime import date
from decimal import Decimal

import pytest

from lunas.config import Settings
from lunas.db import database_up
from lunas.erp import ErpData
from lunas.models import Invoice, Vendor


def database_url() -> str:
    """The test database. CI starts Postgres as a service: there, a missing database is a
    failure, not a skip."""
    url = Settings().database_url
    if error := database_up(url, timeout=2):
        if os.environ.get("CI"):
            raise error
        pytest.skip("Postgres with pgvector is not running (podman compose up -d)")
    return url


def invoice_for(erp: ErpData, total: str, number: str = "INV-ACT-1") -> tuple[Vendor, Invoice]:
    """An invoice against the first PO, for `total`, carrying a bank account that is in no
    vendor master: whatever the invoice says, it is never used."""
    po = erp._purchase_orders[next(iter(erp._purchase_orders))]
    vendor = erp.get_vendor(po.vendor_id)
    return vendor, Invoice(
        vendor_name=vendor.name,
        invoice_number=number,
        invoice_date=date(2026, 10, 1),
        po_number=po.po_number,
        line_items=[],
        subtotal=Decimal(total),
        tax=Decimal(0),
        total=Decimal(total),
        bank_account="9999999999",
    )


def investigation(*causes, code: str = "payment_terms_mismatch", checked: bool = True):
    """An investigation report with one diagnosis per cause, evidence confirmed by code unless
    `checked` is False."""
    from lunas.pipeline.nodes.investigate import Diagnosis, InvestigationReport

    return InvestigationReport(
        diagnoses=[
            Diagnosis(issue_code=code, cause=c, evidence=[], explanation="", evidence_valid=checked)
            for c in causes
        ],
        turns=1,
        finished=True,
    )
