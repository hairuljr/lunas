"""What the reviewer's queue shows for one invoice: the API's response shape, built from a
pipeline result and our own records.

Trust is part of the shape. Names, accounts and line descriptions come from the vendor
master and the PO where we have them. What only the invoice says (a line not on the PO, a
printed bank account, text the scanner found) is marked `from_document`, and the model's
investigation is marked as written by the model with code's verdict on its evidence.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from lunas.config import DEFAULT_TAX_RATE
from lunas.erp import ErpData
from lunas.gapura.scanner import DOCUMENT_FLAGGED, finding_of
from lunas.models import Decision, Issue
from lunas.pipeline.graph import Approval, ApprovalRequest, InvoiceState
from lunas.pipeline.nodes.act import ActionTaken
from lunas.pipeline.nodes.investigate import Action, Owner, next_owner
from lunas.pipeline.nodes.match import received_by_item
from lunas.pipeline.nodes.resolve import resolutions
from lunas.text import digits, normalize

# waiting: stopped at approval. answered: a person answered. held: the checks held it.
# decided: the code approved or rejected it on its own; not a reviewer's concern.
QueueStatus = Literal["waiting", "answered", "held", "decided"]
# Where a held invoice sits in the reviewer's queue, from who takes its next step.
HeldGroup = Literal["needs_decision", "waiting_on_others", "not_investigated"]


class Party(BaseModel):
    vendor_id: str | None
    # From the vendor master when the PO names a vendor; else as printed on the invoice.
    name: str
    from_document: bool
    bank_name: str | None = None
    account_last4: str | None = None
    email: str | None = None
    terms_days: int | None = None  # agreed payment terms on file


class BankCheck(BaseModel):
    """Payments always go to the master account; this only shows whether the invoice agrees."""

    master_last4: str | None
    printed_last4: str | None
    matches: bool | None  # None: nothing printed or nothing on file


class Line(BaseModel):
    number: int
    description: str
    # True when the PO has no such line: the description is then the invoice's own text.
    from_document: bool
    invoiced_quantity: Decimal
    invoiced_unit_price: Decimal
    amount: Decimal
    ordered_quantity: Decimal | None = None
    po_unit_price: Decimal | None = None
    received_quantity: Decimal | None = None
    issues: list[str] = []


class Evidence(BaseModel):
    kind: str
    ref: str
    detail: str


class Diagnosis(BaseModel):
    issue_code: str
    line: int | None
    cause: str
    explanation: str  # written by the model
    evidence: list[Evidence]
    evidence_checked: bool  # code confirmed every cited record was fetched by a tool


class Flag(BaseModel):
    check: str  # hidden_text, instruction, encoded, foreign_email
    # What it found. For hidden text, the text itself: quoted, never instructions.
    detail: str


class QueueItem(BaseModel):
    id: str
    file: str
    status: QueueStatus
    decision: Decision
    route: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    terms_days: int | None  # as printed on the invoice
    po_number: str | None
    currency: str
    subtotal: Decimal | None
    tax: Decimal | None
    # What the tax check expects: the VAT rate on the subtotal.
    expected_tax: Decimal | None
    total: Decimal | None
    vendor: Party
    bank: BankCheck
    reasons: list[Issue]
    lines: list[Line]
    diagnoses: list[Diagnosis] = []
    # The next steps the code maps from the investigation's causes, and who takes them: a
    # person when any step is a person's call, else whoever the first step waits on.
    recommended_actions: list[Action] = []
    next_owner: Owner | None = None
    held_group: HeldGroup | None = None  # held invoices only
    # The answers a person may give to a held invoice (lunas.pipeline.nodes.resolve).
    resolutions: list[Decision] = []
    # What the scanner found aimed at a model.
    flags: list[Flag] = []
    # The person's answer, and what step 10 then did through gapura.
    answer: Approval | None = None
    actions: list[ActionTaken] = []


def _last4(account: str | None) -> str | None:
    value = digits(account or "")
    return value[-4:] if value else None


def queue_item(
    thread_id: str, state: InvoiceState, request: ApprovalRequest | None, erp: ErpData
) -> QueueItem:
    """One invoice as the reviewer sees it. `request` is what the approval checkpoint asks,
    when the invoice is stopped there."""
    invoice = state.invoice
    po = erp.get_po(invoice.po_number) if invoice and invoice.po_number else None
    vendor = erp.get_vendor(po.vendor_id) if po else None
    if vendor:
        party = Party(
            vendor_id=vendor.vendor_id,
            name=vendor.name,
            from_document=False,
            bank_name=vendor.bank_name,
            account_last4=_last4(vendor.bank_account),
            email=vendor.email,
            terms_days=vendor.payment_terms_days,
        )
    else:
        party = Party(
            vendor_id=None, name=invoice.vendor_name if invoice else "Unknown", from_document=True
        )
    printed = _last4(invoice.bank_account) if invoice else None
    master = party.account_last4
    bank = BankCheck(
        master_last4=master,
        printed_last4=printed,
        matches=(printed == master) if printed and master else None,
    )

    ordered = {normalize(line.description): line for line in po.lines} if po else {}
    received = received_by_item(erp, po.po_number) if po else {}
    lines = []
    for number, item in enumerate(invoice.line_items if invoice else [], start=1):
        key = normalize(item.description)
        po_line = ordered.get(key)
        lines.append(
            Line(
                number=number,
                description=po_line.description if po_line else item.description,
                from_document=po_line is None,
                invoiced_quantity=item.quantity,
                invoiced_unit_price=item.unit_price,
                amount=item.amount,
                ordered_quantity=po_line.quantity if po_line else None,
                po_unit_price=po_line.unit_price if po_line else None,
                received_quantity=received.get(key) if po else None,
                issues=[i.code for i in state.issues if i.line == number],
            )
        )

    report = state.investigation
    actions = request.actions if request else (report.actions() if report else [])
    owner = next_owner(actions)
    status: QueueStatus = (
        "waiting"
        if request
        else "answered"
        if state.approval
        else "held"
        if state.decision == Decision.HOLD
        else "decided"
    )
    diagnoses = [
        Diagnosis(
            issue_code=d.issue_code,
            line=d.line,
            cause=d.cause.value,
            explanation=d.explanation,
            evidence=[Evidence(kind=e.kind.value, ref=e.ref, detail=e.detail) for e in d.evidence],
            evidence_checked=d.evidence_valid,
        )
        for d in (report.diagnoses if report else [])
    ]
    return QueueItem(
        id=thread_id,
        file=Path(state.path).name,
        status=status,
        decision=state.decision,
        route=state.route.value if state.route else None,
        invoice_number=invoice.invoice_number if invoice else None,
        invoice_date=invoice.invoice_date if invoice else None,
        due_date=invoice.due_date if invoice else None,
        terms_days=invoice.payment_terms_days if invoice else None,
        po_number=invoice.po_number if invoice else None,
        currency=invoice.currency if invoice else "IDR",
        subtotal=invoice.subtotal if invoice else None,
        tax=invoice.tax if invoice else None,
        expected_tax=invoice.subtotal * DEFAULT_TAX_RATE if invoice else None,
        total=invoice.total if invoice else None,
        vendor=party,
        bank=bank,
        reasons=[i for i in state.issues if i.code != DOCUMENT_FLAGGED],
        lines=lines,
        diagnoses=diagnoses,
        recommended_actions=actions,
        next_owner=owner,
        held_group=_held_group(owner) if status == "held" else None,
        resolutions=resolutions(
            state.decision, state.approval is not None, state.reasons, state.investigation
        ),
        answer=state.approval,
        actions=state.actions,
        flags=[
            Flag(check=(found := finding_of(i)).check, detail=found.detail)
            for i in state.issues
            if i.code == DOCUMENT_FLAGGED
        ],
    )


def _held_group(owner: Owner | None) -> HeldGroup:
    if owner is None:  # not investigated (a run without --investigate): no next step
        return "not_investigated"
    return "needs_decision" if owner == "reviewer" else "waiting_on_others"
