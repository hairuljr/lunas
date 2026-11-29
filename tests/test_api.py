"""The review API, over a memory checkpointer and the in-process mock servers."""

from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from data.generate import build_dataset, load_ground_truth, write_dataset
from lunas.api.app import Runtime, create_app
from lunas.config import Settings
from lunas.erp import ErpData
from lunas.gapura import local_gateway
from lunas.pipeline.graph import memory_checkpointer
from lunas.pipeline.run import process_invoices
from tests.test_pipeline import OracleClient

SETTINGS = Settings(_env_file=None)


@pytest.fixture
def api(tmp_path: Path):
    write_dataset(build_dataset(3, 16), tmp_path, 3)
    records = load_ground_truth(tmp_path)
    erp, saver = ErpData.load(tmp_path), memory_checkpointer()
    with local_gateway(erp) as (gateway, office):
        process_invoices(
            [tmp_path / r.file for r in records],
            erp,
            OracleClient(records),
            SETTINGS,
            checkpointer=saver,
            run_id="t",
            gateway=gateway,
        )
        with TestClient(create_app(Runtime(erp, SETTINGS, saver, gateway))) as client:
            yield client, office, erp


def waiting(client: TestClient) -> list[dict]:
    return [item for item in client.get("/api/queue").json() if item["status"] == "waiting"]


def test_the_queue_shows_what_waits_and_what_the_checks_held(api):
    client, _, _ = api
    items = client.get("/api/queue").json()
    assert {item["status"] for item in items} == {"waiting", "held"}
    assert all(item["decision"] == "hold" for item in items if item["status"] == "held")
    first = waiting(client)[0]
    assert client.get(f"/api/queue/{first['id']}").json() == first


def test_approving_pays_the_vendor_master_account_once(api):
    client, office, erp = api
    item = next(i for i in waiting(client) if i["reasons"][0]["code"] == "bank_account_mismatch")
    answer = {"decision": "approve", "approver": "ana", "note": "Called the vendor."}

    response = client.post(f"/api/answers/{item['id']}", json=answer)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert body["answer"]["approver"] == "ana"
    assert "payments.schedule_payment" in [a["tool"] for a in body["actions"]]
    (payment,) = [p for p in office.payments if p.invoice_number == item["invoice_number"]]
    vendor = erp.get_vendor(item["vendor"]["vendor_id"])
    assert payment.bank_account == vendor.bank_account  # never the invoice's account
    assert payment.amount == Decimal(item["total"])

    again = client.post(f"/api/answers/{item['id']}", json=answer)
    assert again.status_code == 409


def test_bad_requests_are_refused(api):
    client, _, _ = api
    item = waiting(client)[0]
    assert client.get("/api/queue/t/nope.pdf").status_code == 404
    assert (
        client.post(
            "/api/answers/t/nope.pdf", json={"decision": "hold", "approver": "a"}
        ).status_code
        == 404
    )
    blank = client.post(f"/api/answers/{item['id']}", json={"decision": "hold", "approver": "  "})
    assert blank.status_code == 422
    escalate = client.post(
        f"/api/answers/{item['id']}", json={"decision": "escalate", "approver": "a"}
    )
    assert escalate.status_code == 422


def test_a_held_invoice_says_who_moves_it_on(api):
    from lunas.api.queue import queue_item
    from lunas.pipeline.graph import InvoiceState
    from lunas.pipeline.nodes.investigate import Diagnosis, ExceptionCause, InvestigationReport

    _, _, erp = api
    OVERCHARGE, SEPARATE = ExceptionCause.OVERCHARGE, ExceptionCause.SEPARATE_DELIVERY

    def held(*causes: ExceptionCause | None):
        report = InvestigationReport(
            diagnoses=[
                Diagnosis(issue_code="possible_duplicate", cause=c, evidence=[], explanation="")
                for c in causes
                if c
            ],
            turns=1,
            finished=True,
        )
        state = InvoiceState(path="x.pdf", decision="hold", investigation=report)
        return queue_item("t/x.pdf", state, None, erp)

    vendor = held(ExceptionCause.OVERCHARGE)
    assert (vendor.status, vendor.next_owner) == ("held", "vendor")
    assert [a.value for a in vendor.recommended_actions] == ["request_credit_note"]
    # Any step that is a person's call puts the invoice with the reviewer.
    assert (
        held(ExceptionCause.SHORT_DELIVERY, ExceptionCause.SEPARATE_DELIVERY).next_owner
        == "reviewer"
    )
    assert held().next_owner is None
    assert [held(c).held_group for c in (OVERCHARGE, SEPARATE, None)] == [
        "waiting_on_others",
        "needs_decision",
        "not_investigated",
    ]
