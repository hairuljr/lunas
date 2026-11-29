"""Serve one mock server over stdio: `python -m lunas.servers erp|payments|mail`.

Over stdio each server is its own process, so they share the Postgres backoffice
(LUNAS_DATABASE_URL); the ERP records come from LUNAS_DATA_DIR. `lunas.gapura.stdio_gateway`
starts all three with only those two variables: the servers never see the LLM key.
"""

import sys

from lunas.config import Settings
from lunas.erp import ErpData
from lunas.servers import SERVERS, PostgresBackoffice


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in SERVERS:
        sys.exit(f"usage: python -m lunas.servers {'|'.join(SERVERS)}")
    settings = Settings()
    office = PostgresBackoffice(
        ErpData.load(settings.data_dir), settings.database_url, settings.backoffice_prefix
    )
    try:
        SERVERS[sys.argv[1]](office).run("stdio")
    finally:
        office.close()


if __name__ == "__main__":
    main()
