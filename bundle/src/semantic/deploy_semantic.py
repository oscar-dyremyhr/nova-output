"""Deploy the semantic layer: row-filter functions, then metric views.

Reads:
  metric_views/<view>.yaml   -> CREATE OR REPLACE VIEW <catalog>.semantic.<view> WITH METRICS
  row_filters/*.sql          -> run as-is after placeholder substitution

Idempotent: safe to run on every deploy.
"""

import argparse
import os
import sys
from pathlib import Path

import yaml
from pyspark.sql import SparkSession

def script_dir(files_root: str | None, sub: str) -> Path:
    """Folder of this script. A Databricks spark_python_task has no __file__, so the
    job passes --files ${workspace.file_path}; __file__ / argv[0] are local fallbacks."""
    if files_root:
        return Path(files_root) / "src" / sub
    try:
        return Path(os.path.dirname(os.path.abspath(__file__)))  # noqa: F821
    except NameError:
        return Path(os.path.dirname(os.path.abspath(sys.argv[0])))



def substitute(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("${" + key + "}", value)
    return text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument(
        "--group-prefix",
        default=None,
        help="Entra/Databricks group prefix, e.g. nova-oscar-sbx. Default: derived from the catalog name.",
    )
    parser.add_argument("--files", default=None, help="Bundle files root (${workspace.file_path}).")
    args = parser.parse_args()
    HERE = script_dir(args.files, "semantic")

    # nova_oscar_sbx -> nova-oscar-sbx (matches Terraform naming)
    group_prefix = args.group_prefix or args.catalog.replace("_", "-")
    values = {"catalog": args.catalog, "group_prefix": group_prefix}
    spark = SparkSession.builder.getOrCreate()

    for sql_file in sorted((HERE / "row_filters").glob("*.sql")):
        print(f"Row filter: {sql_file.name}")
        spark.sql(substitute(sql_file.read_text(), values))

    for yaml_file in sorted((HERE / "metric_views").glob("*.yaml")):
        view = yaml_file.stem
        body = substitute(yaml_file.read_text(), values)
        spec = yaml.safe_load(body)  # fail early on invalid YAML
        comment = (spec.get("comment") or "").replace("'", "''")
        # Strip our own header comments; Databricks gets clean YAML.
        clean = yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)
        statement = (
            f"CREATE OR REPLACE VIEW `{args.catalog}`.semantic.`{view}`\n"
            f"WITH METRICS\nLANGUAGE YAML\nCOMMENT '{comment}'\nAS $$\n{clean}$$"
        )
        print(f"Metric view: semantic.{view}")
        spark.sql(statement)


if __name__ == "__main__":
    main()
