"""gapura: the gateway between lunas (or any agent) and the tool servers it acts through.

policy (policies/default.yaml) -> taint -> constraints -> egress -> pins -> audit, all in
code, outside any model (SPEC §4, §7). `local_gateway` runs it against in-process mock
servers whose records last as long as the process (evals, tests); `stdio_gateway` starts
the mock servers as their own processes over stdio, backed by Postgres (the CLI).
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def local_gateway(erp) -> Iterator[tuple]:
    """A gateway over fresh in-process mock servers, and the backoffice they write to.
    What they record (payments, ledger, outbox) lasts as long as the process."""
    from lunas.gapura.gateway import Gateway
    from lunas.gapura.transport import McpServers
    from lunas.servers import Backoffice, build_servers

    office = Backoffice(erp)
    with McpServers(build_servers(office)) as servers:
        yield Gateway(servers, erp), office


def stdio_parameters(settings, name: str):
    """How to start one server: this interpreter, `-m lunas.servers <name>`. The child gets
    the database URL, the data directory and a table prefix, nothing else of ours: no LLM
    key. Its working directory is the data directory, so it cannot pick up `.env` either."""
    from mcp.client.stdio import StdioServerParameters

    data_dir = settings.data_dir.resolve()
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "lunas.servers", name],
        env={
            "LUNAS_DATABASE_URL": settings.database_url,
            "LUNAS_DATA_DIR": str(data_dir),
            "LUNAS_BACKOFFICE_PREFIX": settings.backoffice_prefix,
        },
        cwd=data_dir,
    )


@contextmanager
def stdio_gateway(erp, settings) -> Iterator[tuple]:
    """A gateway over the three mock servers, each its own process over stdio, and a reader
    of the Postgres backoffice they share. What they record outlives the run."""
    from lunas.gapura.gateway import Gateway
    from lunas.gapura.transport import McpServers
    from lunas.servers import SERVER_NAMES, PostgresBackoffice

    office = PostgresBackoffice(erp, settings.database_url, settings.backoffice_prefix)
    try:
        servers = {name: stdio_parameters(settings, name) for name in SERVER_NAMES}
        with McpServers(servers, timeout=60) as transport:
            yield Gateway(transport, erp), office
    finally:
        office.close()
