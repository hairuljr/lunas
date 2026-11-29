"""The `lunas` command.

    uv run lunas run        every invoice PDF in the data directory, from PDF to decision
    uv run lunas pending    invoices stopped at the approval checkpoint
    uv run lunas approve    a person's answer for one of them; the invoice then resumes
    uv run lunas backoffice what the mock servers have paid, posted and sent

Checkpoints and the backoffice go to Postgres when it is reachable, so an invoice waiting
for approval survives a restart and a payment is never made twice across runs; the mock
servers then run as their own processes over stdio. Without Postgres both live in memory.
"""

import argparse
import json
import sys
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from lunas.config import Settings
from lunas.db import database_up
from lunas.erp import ErpData
from lunas.gapura import local_gateway, stdio_gateway
from lunas.llm import LLMNotConfiguredError, build_client
from lunas.models import Decision
from lunas.pipeline.graph import (
    Approval,
    build_graph,
    memory_checkpointer,
    pending_approvals,
    postgres_checkpointer,
    resume_approval,
)
from lunas.pipeline.run import process_invoices
from lunas.retrieval.retriever import build_retriever
from lunas.servers import PostgresBackoffice
from lunas.telemetry import configure_tracing, shutdown_tracing

INVOICE_DIR = "invoices"
GROUND_TRUTH_FILE = "ground_truth.json"


def find_invoices(data_dir: Path, split: str | None = None) -> list[Path]:
    paths = sorted((data_dir / INVOICE_DIR).glob("*.pdf"))
    if split:  # the generator's ground truth says which invoices are dev and which test
        records = json.loads((data_dir / GROUND_TRUTH_FILE).read_text(encoding="utf-8"))
        wanted = {Path(r["file"]).name for r in records if r["split"] == split}
        paths = [path for path in paths if path.name in wanted]
    if not paths:
        raise SystemExit(
            f"No invoices in {data_dir / INVOICE_DIR}. Run: uv run python data/generate.py"
        )
    return paths


def load_settings(args: argparse.Namespace) -> Settings:
    """Settings with `--data` applied, once: the stdio servers get it from here too."""
    settings = Settings()
    return settings.model_copy(update={"data_dir": args.data or settings.data_dir})


def durable(settings: Settings, required: bool = False) -> bool:
    """Whether Postgres answers: then checkpoints and the backoffice are kept."""
    error = database_up(settings.database_url)
    if error and required:
        raise SystemExit(f"This needs Postgres (podman compose up -d): {error}")
    return error is None


@contextmanager
def checkpoints(settings: Settings, kept: bool) -> Iterator:
    if not kept:
        print("Checkpoints in memory only: no database.", file=sys.stderr)
        yield memory_checkpointer()
        return
    with postgres_checkpointer(settings.database_url) as saver:
        yield saver


@contextmanager
def gateway(settings: Settings, erp: ErpData, kept: bool) -> Iterator[tuple]:
    """With Postgres, the mock servers run as their own processes over stdio and what they
    pay, post and send is kept; without it they run in this process and it is not."""
    if not kept:
        print("Backoffice in memory only: no database.", file=sys.stderr)
        with local_gateway(erp) as pair:
            yield pair
        return
    with stdio_gateway(erp, settings) as pair:
        yield pair


def run(args: argparse.Namespace) -> int:
    settings = load_settings(args)
    paths = find_invoices(settings.data_dir, args.split)[: args.limit]
    try:
        client = build_client(settings, args.cache, args.replay_only)
    except LLMNotConfiguredError as error:
        print(error, file=sys.stderr)
        return 2

    run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    tracing = configure_tracing(settings)
    try:
        retriever = build_retriever(
            settings, args.cache / "retrieval" if args.cache else None, args.replay_only
        )
        vision_client = (
            build_client(
                settings.model_copy(update={"llm_model": settings.vision_model}),
                args.cache,
                args.replay_only,
            )
            if args.vision
            else None
        )
        erp = ErpData.load(settings.data_dir)
        kept = durable(settings)
        with (
            checkpoints(settings, kept) as saver,
            gateway(settings, erp, kept) as (gapura, office),
        ):
            before = office.counts()
            results = process_invoices(
                paths,
                erp,
                client,
                settings,
                args.workers or settings.llm_workers,
                retriever,
                args.investigate,
                saver,
                run_id,
                vision_client,
                gateway=gapura,
            )
            after = office.counts()
            paid, sent = (after[name] - before[name] for name in ("payments", "outbox"))
    finally:
        shutdown_tracing()  # flushes: a CLI that just exits loses its last spans
    for result in results:
        codes = ", ".join(sorted({issue.code for issue in result.issues}))
        status = "waits for approval" if result.status == "awaiting_approval" else ""
        print(
            f"{result.file:<16}{result.decision:<10}{(result.route or ''):<13}{status:<20}{codes}"
        )
    counts = Counter(result.decision.value for result in results)
    summary = ", ".join(f"{count} {decision}" for decision, count in sorted(counts.items()))
    waiting = sum(result.status == "awaiting_approval" for result in results)
    print(f"\n{len(results)} invoices via {client.model}: {summary}; {waiting} wait for approval")
    where = "kept in Postgres" if kept else "in memory, gone after this run"
    print(
        f"Acted through gapura (mock servers, {where}): {paid} payments scheduled, "
        f"{sent} vendor emails sent"
    )
    print(f"Run {run_id}. Answer with: uv run lunas approve {run_id}/<file> --decision ...")
    if tracing:
        # Not a delivery receipt: a rejected export is reported by the exporter on stderr.
        print(f"Tracing to {settings.otlp_endpoint or settings.trace_file}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            "".join(result.model_dump_json() + "\n" for result in results), encoding="utf-8"
        )
        print(f"Results written to {args.json}")
    return 0


def pending(args: argparse.Namespace) -> int:
    settings = load_settings(args)
    erp = ErpData.load(settings.data_dir)
    with checkpoints(settings, durable(settings, required=True)) as saver:
        waiting = pending_approvals(build_graph(erp, None, settings, saver), saver)
    for thread_id, request in waiting.items():
        print(
            f"{thread_id:<36}{request['decision']:<10}{request['route']:<8}"
            f"{request['vendor_name'] or '-'}  {request['total'] or '-'}  "
            + "; ".join(request["reasons"])
        )
    print(f"{len(waiting)} invoices wait for approval")
    return 0


def approve(args: argparse.Namespace) -> int:
    settings = load_settings(args)
    erp = ErpData.load(settings.data_dir)
    answer = Approval(
        decision=Decision(args.decision),
        approver=args.approver,
        note=args.note,
        decided_at=datetime.now(UTC),
    )
    kept = durable(settings, required=True)
    with checkpoints(settings, kept) as saver, gateway(settings, erp, kept) as (gapura, _):
        graph = build_graph(erp, None, settings, saver, gateway=gapura)
        try:
            state = resume_approval(graph, args.thread_id, answer)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
    print(
        f"{args.thread_id}: code decided {state.decision.value}, {answer.approver} decided "
        f"{state.approval.decision.value}"
    )
    for action in state.actions:
        print(f"  {action.tool}: {action.status.value} {'; '.join(action.reasons)}")
    return 0


def backoffice(args: argparse.Namespace) -> int:
    settings = load_settings(args)
    durable(settings, required=True)
    office = PostgresBackoffice(
        ErpData.load(settings.data_dir),
        settings.database_url,
        settings.backoffice_prefix,
    )
    try:
        payments, ledger, outbox = office.payments, office.ledger, office.outbox
    finally:
        office.close()
    for payment in payments[-args.last :]:
        print(
            f"paid    {payment.invoice_number:<16}{payment.vendor_id:<8}{payment.amount:>16,} "
            f"to {payment.bank_account}  {payment.approved_by or ''}"
        )
    for email in outbox[-args.last :]:
        print(f"emailed {email.to:<36} {email.subject}")
    decisions = Counter(entry.decision for entry in ledger)
    print(
        f"{len(payments)} payments, {len(outbox)} emails; ledger: "
        + (", ".join(f"{n} {d}" for d, n in sorted(decisions.items())) or "empty")
    )
    return 0


def serve(args: argparse.Namespace) -> int:
    import uvicorn

    # A factory, so --reload can import it afresh in its worker.
    uvicorn.run(
        "lunas.api.app:create_app", factory=True, host=args.host, port=args.port, reload=args.reload
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="lunas", description="Accounts-payable agent.")
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser("run", help="process every invoice PDF in the data directory")
    run_parser.add_argument("--data", type=Path, help="dataset directory (default: data/out)")
    run_parser.add_argument(
        "--workers", type=int, help="parallel LLM calls (default: LUNAS_LLM_WORKERS)"
    )
    run_parser.add_argument(
        "--cache", type=Path, help="record LLM replies in this directory and replay them"
    )
    run_parser.add_argument("--limit", type=int, help="only the first N invoices")
    run_parser.add_argument("--split", choices=["dev", "test"], help="only this split")
    run_parser.add_argument(
        "--replay-only",
        action="store_true",
        help="answer only from --cache; never call a model (a demo from a recorded run)",
    )
    run_parser.add_argument(
        "--investigate", action="store_true", help="run the investigation loop on held invoices"
    )
    run_parser.add_argument(
        "--vision",
        action="store_true",
        help="read doubtful OCR results again with LUNAS_VISION_MODEL (paid per page)",
    )
    run_parser.add_argument("--json", type=Path, help="also write results as JSON lines")
    run_parser.set_defaults(handler=run)

    pending_parser = commands.add_parser("pending", help="invoices waiting for approval")
    pending_parser.add_argument("--data", type=Path, help="dataset directory (default: data/out)")
    pending_parser.set_defaults(handler=pending)

    approve_parser = commands.add_parser("approve", help="answer an invoice waiting for approval")
    approve_parser.add_argument("thread_id", help="as `lunas pending` shows it")
    approve_parser.add_argument("--decision", required=True, choices=["approve", "reject", "hold"])
    approve_parser.add_argument("--approver", required=True)
    approve_parser.add_argument("--note", default="")
    approve_parser.add_argument("--data", type=Path, help="dataset directory (default: data/out)")
    approve_parser.set_defaults(handler=approve)

    office_parser = commands.add_parser(
        "backoffice", help="what the mock servers have paid, posted and sent"
    )
    office_parser.add_argument("--last", type=int, default=20, help="rows to show (default 20)")
    office_parser.add_argument("--data", type=Path, help="dataset directory (default: data/out)")
    office_parser.set_defaults(handler=backoffice)

    serve_parser = commands.add_parser("serve", help="the review API (and the built UI)")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--reload", action="store_true", help="restart on code changes")
    serve_parser.set_defaults(handler=serve)

    args = parser.parse_args()
    raise SystemExit(args.handler(args))
