"""Ingestion dashboard (Streamlit), run on your own machine: what nova-ingest loaded.

Turned on per client with `ingestion.dashboard: true` in config.yaml. Start it with
    make ingest-dashboard CLIENT=<client>     # reads the client's Databricks (your az login)
    make ingest-dashboard-demo                # reads the mocked demo's DuckDB file

It only reads: <catalog>.ops.ingest_runs (one row per table per run) and the bronze
tables, through the client's own SQL warehouse (auto-stop, billed to the client).
Nothing is hosted: it runs on localhost and stops when you close it. Open source
Streamlit only; dltHub's hosted dashboards are not used.

Pages: latest status per table, run history, and per table its columns (metadata
columns marked), rows per batch and a sample. Mock data is labelled on every page.

    streamlit run dashboard.py -- --tables-file ingestion.yaml --platform duckdb --duckdb-file lake.duckdb
    streamlit run dashboard.py -- --tables-file ingestion.yaml --platform databricks \
        --host https://adb-....azuredatabricks.net --warehouse-id <id> --catalog <catalog>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_config import METADATA_COLUMNS, load_config  # noqa: E402


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tables-file", required=True)
    p.add_argument("--platform", choices=["duckdb", "databricks"], default="duckdb")
    p.add_argument("--duckdb-file", default="")
    p.add_argument("--host", default="", help="Databricks workspace URL")
    p.add_argument("--warehouse-id", default="")
    p.add_argument("--catalog", default="")
    p.add_argument("--ops-schema", default="ops")
    return p.parse_args(argv)


class Reader:
    """Read-only SQL on the platform where bronze lives."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.platform = args.platform

    def name(self, schema: str, table: str) -> str:
        if self.platform == "duckdb":
            return f'"{schema}"."{table}"'
        return f"`{self.args.catalog}`.`{schema}`.`{table}`"

    def columns_sql(self, schema: str, table: str) -> str:
        info = "information_schema" if self.platform == "duckdb" else f"`{self.args.catalog}`.information_schema"
        return (
            f"SELECT column_name, data_type FROM {info}.columns "
            f"WHERE table_schema = '{schema}' AND table_name = '{table}' ORDER BY ordinal_position"
        )

    def query(self, sql: str):
        import pandas as pd

        if self.platform == "duckdb":
            import duckdb

            with duckdb.connect(str(Path(self.args.duckdb_file).resolve()), read_only=True) as con:
                return con.execute(sql).df()
        # Your own login (az login / databricks auth) through databricks-sdk. (verify)
        from databricks import sql as dbsql
        from databricks.sdk.core import Config

        cfg = Config(host=self.args.host)
        with dbsql.connect(
            server_hostname=cfg.host.replace("https://", "").rstrip("/"),
            http_path=f"/sql/1.0/warehouses/{self.args.warehouse_id}",
            credentials_provider=lambda: cfg.authenticate,
        ) as con, con.cursor() as cur:
            cur.execute(sql)
            return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])


def main(argv: list[str]) -> None:
    import streamlit as st

    args = parse_args(argv)
    cfg = load_config(args.tables_file)
    reader = Reader(args)
    meta_names = {cfg.meta_name(k): k for k in METADATA_COLUMNS}
    batch_col, loaded_col, mock_col = cfg.meta_name("batch_id"), cfg.meta_name("loaded_at"), cfg.meta_name("is_mock")

    st.set_page_config(page_title="Nova ingestion", layout="wide")
    where = args.duckdb_file if args.platform == "duckdb" else f"{args.catalog} on {args.host}"
    st.title("Nova ingestion")
    st.caption(f"{args.platform}: {where} · tables file {args.tables_file}")

    @st.cache_data(ttl=300, show_spinner="Reading the ops log…")
    def runs():
        return reader.query(f"SELECT * FROM {reader.name(args.ops_schema, 'ingest_runs')} ORDER BY finished_at DESC")

    try:
        df = runs()
    except Exception as e:  # noqa: BLE001
        st.error(f"Could not read {args.ops_schema}.ingest_runs (has nova-ingest run yet?): {e}")
        return

    loads = df[df["status"].isin(["loaded", "failed"]) & df["target"].notna()]
    latest = loads.drop_duplicates("target", keep="first")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tables", len(latest))
    c2.metric("Failed in last run", int((latest["status"] == "failed").sum()))
    c3.metric("Mock tables", int(latest["is_mock"].fillna(False).astype(bool).sum()))
    c4.metric("Runs", df["run_id"].nunique())

    tab_status, tab_history, tab_table = st.tabs(["Latest status", "Run history", "Table"])
    with tab_status:
        show = latest[["target", "status", "rows", "load", "landing", "is_mock", "write_disposition", "finished_at", "error"]].copy()
        show["is_mock"] = show["is_mock"].map(lambda v: "MOCK" if v else "")
        st.dataframe(show, hide_index=True, width="stretch")
    with tab_history:
        per_run = df.groupby(["run_id", "mode"], dropna=False).agg(
            finished=("finished_at", "max"), tables=("target", "nunique"), rows=("rows", "sum"),
            failed=("status", lambda s: int((s == "failed").sum())),
        ).reset_index().sort_values("finished", ascending=False)
        st.dataframe(per_run, hide_index=True, width="stretch")
        ok = loads[loads["status"] == "loaded"]
        if not ok.empty:
            st.subheader("Rows loaded per run")
            st.bar_chart(ok.pivot_table(index="finished_at", columns="target", values="rows", aggfunc="sum").fillna(0))
    with tab_table:
        targets = sorted(latest["target"].dropna().unique())
        if not targets:
            st.info("No tables loaded yet.")
            return
        target = st.selectbox("Table", targets)
        row = latest[latest["target"] == target].iloc[0]
        parts = target.split(".")
        schema, table = parts[-2], parts[-1]
        if row["is_mock"]:
            st.warning("MOCK DATA: generated for demos and tests, not real.")
        cols = reader.query(reader.columns_sql(schema, table))
        cols["metadata"] = cols["column_name"].map(lambda c: "✓" if c in meta_names else "")
        left, right = st.columns([1, 2])
        with left:
            st.subheader("Columns")
            st.dataframe(cols, hide_index=True, width="stretch")
            missing = [n for n, k in meta_names.items() if k in cfg.metadata["columns"] and k != "landing_file" and n not in set(cols["column_name"])]
            if missing:
                st.error(f"Metadata columns missing: {', '.join(missing)}")
        with right:
            full = reader.name(schema, table)
            if batch_col in set(cols["column_name"]):
                st.subheader("Rows per batch")
                per_batch = reader.query(
                    f"SELECT {batch_col} AS batch, min({loaded_col}) AS loaded_at, count(*) AS row_count "
                    f"FROM {full} GROUP BY 1 ORDER BY 2"
                )
                st.dataframe(per_batch, hide_index=True, width="stretch")
            st.subheader("Sample (100 rows)")
            st.dataframe(reader.query(f"SELECT * FROM {full} LIMIT 100"), hide_index=True, width="stretch")
    st.caption(f"Metadata columns: {', '.join(n for n, k in meta_names.items() if k in cfg.metadata['columns'])} · mock flag {mock_col}")


if __name__ == "__main__":
    main(sys.argv[1:])
