"""A DuckDB file as a source, end to end on a laptop or in CI (no cloud).

Seeds the mock HR database (seed_mock_hr.py) into a DuckDB file, loads every table with
run.py (dialect: duckdb, path:) into a local DuckDB bronze, and checks rows, the
metadata columns, the foreign keys found in the catalog and the copied comments.

    python bundle/src/ingest/dlt/mock/duckdb_smoke.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
WORK = HERE / ".demo_duckdb"
TABLES = ("department", "position", "employee", "salary", "payroll", "absence")


def main() -> None:
    WORK.mkdir(exist_ok=True)
    for f in WORK.glob("*.duckdb*"):
        f.unlink()
    sys.path.insert(0, str(HERE))
    import seed_mock_hr

    seed_mock_hr.seed(str(WORK / "mock_hr.duckdb"))
    (WORK / "ingestion.yaml").write_text(
        """version: 1
defaults: { target_schema: bronze, load: full }
sources:
  mock_hr: { type: sql, dialect: duckdb, path: mock_hr.duckdb, mock: true, description: Fake HR system. }
tables:
  - { source: mock_hr, table: "*" }
""",
        encoding="utf-8",
    )
    out = subprocess.run(
        [sys.executable, str(HERE.parent / "run.py"), "--tables-file", "ingestion.yaml", "--platform", "duckdb",
         "--duckdb-file", "lake.duckdb", "--mode", "e2e"],
        cwd=WORK, capture_output=True, text=True,
    )
    print(out.stdout[-3000:], out.stderr[-3000:], sep="\n")
    assert out.returncode == 0, "run.py failed"
    fks = out.stdout.count("foreign key mock_hr_")
    assert fks == 8, f"expected 8 foreign keys from the DuckDB catalog, found {fks}"
    with duckdb.connect(str(WORK / "lake.duckdb"), read_only=True) as con:
        for t in TABLES:
            n, mock = con.execute(f"SELECT count(*), bool_and(_is_mock) FROM bronze.mock_hr_{t}").fetchone()
            assert n > 0 and mock, f"mock_hr_{t}: {n} rows, is_mock {mock}"
        (comment,) = con.execute("SELECT comment FROM duckdb_columns() WHERE table_name = 'mock_hr_payroll' AND column_name = 'net_pay'").fetchone()
        assert comment and "gross_pay" in comment, f"column comment not copied: {comment!r}"
    print("duckdb smoke: OK (6 tables, 8 foreign keys, comments)")


if __name__ == "__main__":
    main()
