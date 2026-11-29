"""The Postgres backoffice and the mock servers over stdio (SPEC §10)."""

import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from data.generate import build_dataset, write_dataset
from lunas.config import Settings
from lunas.erp import ErpData
from lunas.gapura import stdio_gateway, stdio_parameters
from lunas.gapura.gateway import Status
from lunas.models import Decision, Issue
from lunas.pipeline.nodes.act import act
from lunas.servers import PaymentOrder, PostgresBackoffice, SentEmail
from tests.support import database_url, invoice_for


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("dataset")
    write_dataset(build_dataset(3, 16), path, 3)
    return path


@pytest.fixture
def settings(out: Path):
    """Settings for a backoffice of its own, dropped afterwards."""
    url = database_url()
    prefix = f"test_{uuid.uuid4().hex[:8]}"
    yield Settings(database_url=url, data_dir=out, backoffice_prefix=prefix)
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(
            f"DROP TABLE IF EXISTS {prefix}_payments, {prefix}_ledger, {prefix}_outbox"
        )


def test_an_idempotency_key_holds_across_backoffice_instances(settings):
    erp = ErpData.load(settings.data_dir)
    order = PaymentOrder(
        invoice_number="INV-1",
        vendor_id="V-1",
        bank_account="123",
        amount=Decimal("10.50"),
        idempotency_key="pay:V-1:INV-1",
    )
    first = PostgresBackoffice(erp, settings.database_url, settings.backoffice_prefix)
    second = PostgresBackoffice(erp, settings.database_url, settings.backoffice_prefix)
    try:
        assert first.pay(order) == (order, True)
        repeat = order.model_copy(update={"amount": Decimal("99")})
        assert second.pay(repeat) == (order, False)  # the first record, not the repeat
        second.send(SentEmail(to="a@b.test", subject="s", body="b"))
        assert first.payments == [order]
        assert [email.to for email in first.outbox] == ["a@b.test"]
    finally:
        first.close()
        second.close()


def test_the_servers_get_no_llm_key_and_no_env_file(settings):
    parameters = stdio_parameters(
        settings.model_copy(update={"llm_api_key": "sk-test-not-real"}), "payments"
    )
    assert set(parameters.env) == {
        "LUNAS_DATABASE_URL",
        "LUNAS_DATA_DIR",
        "LUNAS_BACKOFFICE_PREFIX",
    }
    assert Path(parameters.cwd) == settings.data_dir.resolve()  # not the repo, so no .env


def test_payments_over_stdio_go_to_the_vendor_master_and_survive_the_processes(settings):
    erp = ErpData.load(settings.data_dir)
    vendor, invoice = invoice_for(erp, number=f"INV-{uuid.uuid4().hex[:6]}", total="1000000")
    with stdio_gateway(erp, settings) as (gateway, office):
        assert gateway.quarantined() == {}  # the pins hold over stdio too
        actions = act(invoice, Decision.APPROVE, [], erp, gateway)
        assert [a.status for a in actions] == [Status.EXECUTED, Status.EXECUTED]
    # New server processes, same database: the same invoice is not paid again.
    with stdio_gateway(erp, settings) as (gateway, office):
        act(invoice, Decision.APPROVE, [], erp, gateway)
        (payment,) = office.payments
        assert len(office.ledger) == 1
    assert payment.bank_account == vendor.bank_account
    assert payment.amount == Decimal("1000000")


def test_a_rerun_does_not_email_the_vendor_again(settings):
    erp = ErpData.load(settings.data_dir)
    _, invoice = invoice_for(erp, number=f"INV-{uuid.uuid4().hex[:6]}", total="1000000")
    price = Issue(code="price_mismatch", message="m")
    for _ in range(2):
        with stdio_gateway(erp, settings) as (gateway, office):
            act(invoice, Decision.HOLD, [price], erp, gateway)
            sent = len(office.outbox)
    assert sent == 1
