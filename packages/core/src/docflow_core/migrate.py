"""Migration komutu. Tablo sahibi rolle çalışır; API ve worker bu bağlantıyı bilmez.

python -m docflow_core.migrate upgrade [head]
python -m docflow_core.migrate downgrade <revizyon|base>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, create_engine


def run(url: str, action: str, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    engine = create_engine(
        url.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    with engine.begin() as connection:
        # Eşzamanlı iki migration birbirini beklesin.
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(727001)")
        config.attributes["connection"] = connection
        {"upgrade": command.upgrade, "downgrade": command.downgrade}[action](config, revision)


def main(arguments: list[str]) -> int:
    match arguments:
        case ["upgrade"]:
            target = "head"
        case ["upgrade" | "downgrade", target]:
            pass
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    run(os.environ["DOCFLOW_MIGRATION_DATABASE_URL"], arguments[0], target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
