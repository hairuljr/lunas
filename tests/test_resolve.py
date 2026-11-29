"""A person resolving an invoice the checks held (lunas.pipeline.nodes.resolve)."""

from pathlib import Path

import pytest

from data.generate import build_dataset, load_ground_truth, write_dataset
from lunas.config import Settings
from lunas.erp import ErpData
from lunas.gapura import local_gateway
from lunas.models import Decision, Issue
from lunas.pipeline.graph import (
    Approval,
    build_graph,
    config,
    memory_checkpointer,
    read_state,
    resume_approval,
)
from lunas.pipeline.nodes.investigate import ExceptionCause
from lunas.pipeline.nodes.resolve import resolutions
from lunas.pipeline.run import process_invoice
from tests.support import investigation
from tests.test_pipeline import OracleClient

SETTINGS = Settings(_env_file=None)
HOLD = Decision.HOLD


def issues(*codes: str) -> list[Issue]:
    return [Issue(code=code, message="m") for code in codes]


def test_only_a_person_s_question_with_checked_evidence_can_be_resolved():
    terms = issues("payment_terms_mismatch")
    shorter, overcharge = ExceptionCause.PAYMENT_TERMS_SHORTER, ExceptionCause.OVERCHARGE
    assert resolutions(HOLD, False, terms, investigation(shorter)) == [Decision.APPROVE]
    dup = issues("possible_duplicate")
    resubmitted = investigation(ExceptionCause.RESUBMISSION, code="possible_duplicate")
    assert resolutions(HOLD, False, dup, resubmitted) == [Decision.REJECT]
    # Refused: the vendor must fix it, code did not confirm the citations, a reason was not
    # diagnosed, a security finding, already answered, or not held at all.
    assert resolutions(HOLD, False, terms, investigation(overcharge)) == []
    assert resolutions(HOLD, False, terms, investigation(shorter, checked=False)) == []
    assert (
        resolutions(
            HOLD, False, issues("payment_terms_mismatch", "tax_mismatch"), investigation(shorter)
        )
        == []
    )
    assert (
        resolutions(HOLD, False, terms + issues("document_flagged"), investigation(shorter)) == []
    )
    assert resolutions(HOLD, True, terms, investigation(shorter)) == []
    assert resolutions(Decision.ESCALATE, False, terms, investigation(shorter)) == []
    assert resolutions(HOLD, False, terms, None) == []


@pytest.fixture
def held(tmp_path: Path):
    """An invoice held for shorter payment terms, with a checked diagnosis on its state."""
    write_dataset(build_dataset(3, 16), tmp_path, 3)
    records = load_ground_truth(tmp_path)
    record = next(r for r in records if r.label == "payment_terms")
    erp, saver = ErpData.load(tmp_path), memory_checkpointer()
    with local_gateway(erp) as (gateway, office):
        graph = build_graph(erp, OracleClient(records), SETTINGS, saver, gateway=gateway)
        thread = f"t/{Path(record.file).name}"
        process_invoice(
            tmp_path / record.file,
            erp,
            OracleClient(records),
            SETTINGS,
            graph=graph,
            thread_id=thread,
        )
        # What an investigation would have found, written as the investigation's output.
        diagnosis = investigation(ExceptionCause.PAYMENT_TERMS_SHORTER)
        graph.update_state(config(thread), {"investigation": diagnosis}, as_node="act")
        yield graph, thread, office, erp


def test_a_resolved_hold_is_paid_to_the_vendor_master_and_recorded_twice(held):
    graph, thread, office, erp = held
    state, _ = read_state(graph, thread)
    assert state.decision == HOLD and [p for p in office.payments] == []

    answer = Approval(decision=Decision.APPROVE, approver="ana", note="Agreed 30 days.")
    state = resume_approval(graph, thread, answer)

    (payment,) = office.payments
    vendor = erp.get_vendor(erp.get_po(state.invoice.po_number).vendor_id)
    assert payment.bank_account == vendor.bank_account  # never the invoice's
    assert payment.approved_by == "ana"
    assert [e.decision for e in office.ledger] == ["hold", "approve"]
    assert "payments.schedule_payment" in [a.tool for a in state.actions]
    with pytest.raises(ValueError, match="cannot be answered"):  # once only
        resume_approval(graph, thread, answer)


def test_an_answer_the_rule_does_not_allow_is_refused(held):
    graph, thread, office, _ = held
    with pytest.raises(ValueError, match="allowed: \\['approve'\\]"):
        resume_approval(graph, thread, Approval(decision=Decision.REJECT, approver="ana"))
    assert office.payments == []
