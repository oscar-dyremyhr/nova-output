"""CI check for the ingestion dashboard: render it headless over the demo's DuckDB file.

Run after demo.py (it reads mock/.demo/lake.duckdb):
    python bundle/src/ingest/dlt/mock/dashboard_smoke.py
"""

import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
DEMO = HERE / ".demo"


def main() -> int:
    sys.argv = ["dashboard.py", "--tables-file", str(DEMO / "ingestion.yaml"), "--platform", "duckdb", "--duckdb-file", str(DEMO / "lake.duckdb")]
    at = AppTest.from_file(str(HERE.parent / "dashboard.py"), default_timeout=120).run()
    problems = [f"exception: {e.value}" for e in at.exception] + [f"error: {e.value}" for e in at.error]
    metrics = {m.label: m.value for m in at.metric}
    if metrics.get("Tables") in (None, "0"):
        problems.append(f"no tables shown: {metrics}")
    for target in at.selectbox[0].options if at.selectbox else []:
        at.selectbox[0].select(target).run()
        problems += [f"{target}: {e.value}" for e in list(at.exception) + list(at.error)]
    print(f"dashboard metrics: {metrics}")
    if problems:
        print("\n".join(problems))
        return 1
    print("Dashboard smoke test OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
