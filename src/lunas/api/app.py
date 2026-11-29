"""The HTTP API behind the review UI: the queue, one invoice, and a person's answer.

    uv run lunas serve            # http://127.0.0.1:8000, OpenAPI at /docs

It reads the invoices `lunas run` (or `python -m lunas.api.seed`) left in the Postgres
checkpointer, and an answer resumes the invoice exactly as `lunas approve` does: the graph
continues to step 10, which acts through gapura and the stdio mock servers.

Not built yet: authentication. The approver is whoever the request says, as with the CLI's
`--approver` (see "Approval permissions" in CLAUDE.md).
"""

from collections.abc import Iterator
from contextlib import ExitStack, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from lunas.api.queue import QueueItem, queue_item
from lunas.config import Settings
from lunas.erp import ErpData
from lunas.gapura import stdio_gateway
from lunas.models import Decision
from lunas.pipeline.graph import (
    Approval,
    UnknownInvoice,
    build_graph,
    postgres_checkpointer,
    read_state,
    resume_approval,
    thread_ids,
)

UI_DIST = Path(__file__).resolve().parents[3] / "ui" / "dist"


class AnswerRequest(BaseModel):
    decision: Literal["approve", "hold", "reject"]
    approver: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    note: str = Field("", max_length=2000)


def approval_of(body: AnswerRequest) -> Approval:
    return Approval(
        decision=Decision(body.decision),
        approver=body.approver,
        note=body.note,
        decided_at=datetime.now(UTC),
    )


class Runtime:
    """What every request needs: one graph over one checkpointer and one gateway."""

    def __init__(self, erp: ErpData, settings: Settings, checkpointer, gateway) -> None:
        self.erp = erp
        self.checkpointer = checkpointer
        # No chat client: an answer only runs approval and act, which need no model.
        self.graph = build_graph(erp, None, settings, checkpointer, gateway=gateway)

    def item(self, thread_id: str) -> QueueItem | None:
        state, request = read_state(self.graph, thread_id)
        return queue_item(thread_id, state, request, self.erp) if state else None

    def queue(self) -> Iterator[QueueItem]:
        """Invoices a reviewer looks at: waiting, answered, or held by the checks. Those the
        code approved or rejected on its own are not in the queue."""
        for thread_id in thread_ids(self.checkpointer):
            item = self.item(thread_id)
            if item and item.status != "decided":
                yield item


def create_app(runtime: Runtime | None = None) -> FastAPI:
    """With no runtime, one is opened at startup over Postgres and the stdio servers."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with ExitStack() as stack:
            if runtime is None:
                settings = Settings()
                erp = ErpData.load(settings.data_dir)
                saver = stack.enter_context(postgres_checkpointer(settings.database_url))
                gateway, _ = stack.enter_context(stdio_gateway(erp, settings))
                app.state.runtime = Runtime(erp, settings, saver, gateway)
            else:
                app.state.runtime = runtime
            yield

    app = FastAPI(title="lunas", version="0.1.0", lifespan=lifespan)

    def current(request: Request) -> Runtime:
        return request.app.state.runtime

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/queue", operation_id="listQueue")
    def list_queue(request: Request) -> list[QueueItem]:
        return list(current(request).queue())

    @app.get("/api/queue/{thread_id:path}", operation_id="getQueueItem")
    def get_item(thread_id: str, request: Request) -> QueueItem:
        item = current(request).item(thread_id)
        if item is None:
            raise HTTPException(404, f"No invoice {thread_id}")
        return item

    @app.post("/api/answers/{thread_id:path}", operation_id="answer")
    def answer(thread_id: str, body: AnswerRequest, request: Request) -> QueueItem:
        """A person's answer: to an invoice waiting for approval, or to one the checks held
        where its `resolutions` allow it (409 otherwise). Approving pays the vendor master's
        account through gapura; the invoice's own account is never used."""
        runtime = current(request)
        try:
            state = resume_approval(runtime.graph, thread_id, approval_of(body))
        except UnknownInvoice as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        return queue_item(thread_id, state, None, runtime.erp)

    if UI_DIST.is_dir():  # the built UI, served from the same origin
        app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
    return app
