"""
Checks that the Alembic migrations actually create the schema the app uses.

Runs Alembic in offline mode (`upgrade head --sql`), which only needs the
PostgreSQL dialect, not a running database. Before the initial migration
existed, this produced an empty `BEGIN; COMMIT;` and `docker compose up`
started an API with no `documents` table.
"""

import os
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def _sql_de_upgrade_head() -> str:
    env = {
        **os.environ,
        "DATABASE_URL": "postgresql://postgres:postgres@localhost:5432/novaextract",
        "OPENAI_API_KEY": "no-se-usa-en-modo-offline",
    }
    resultado = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return resultado.stdout


def test_upgrade_head_crea_la_tabla_documents():
    sql = _sql_de_upgrade_head()

    assert "CREATE TABLE documents" in sql


def test_upgrade_head_crea_el_tipo_enum_de_estado():
    sql = _sql_de_upgrade_head()

    assert "CREATE TYPE document_status_enum AS ENUM ('PENDING', 'APPROVED', 'REJECTED')" in sql
