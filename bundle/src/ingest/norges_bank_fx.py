"""Land NOK exchange rates from Norges Bank into bronze.

Source: Norges Bank open data, SDMX REST API, dataset EXR (daily rates).
Licence: open, attribution "Norges Bank" (verify current terms).
Example of a small, public, keyless source; ERP packs follow the same shape:
fetch -> write raw rows to bronze with load metadata, never transform here.
"""

import argparse
import csv
import io
from datetime import datetime, timezone

import requests
from pyspark.sql import SparkSession

# (verify) URL format and CSV columns: BASE_CUR, QUOTE_CUR, UNIT_MULT, TIME_PERIOD, OBS_VALUE
URL = (
    "https://data.norges-bank.no/api/data/EXR/B.{currencies}.NOK.SP"
    "?format=csv&startPeriod={start}&locale=en&bom=exclude"
)
CURRENCIES = ["EUR", "SEK", "DKK", "USD"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--start", default="2020-01-01")
    args = parser.parse_args()

    url = URL.format(currencies="+".join(CURRENCIES), start=args.start)
    response = requests.get(url, timeout=60)
    response.raise_for_status()

    text = response.text
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,")
    rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    if not rows:
        raise RuntimeError(f"Norges Bank returned no rows for {url}")

    loaded_at = datetime.now(timezone.utc).isoformat()
    records = [
        {
            "base_cur": r.get("BASE_CUR"),
            "quote_cur": r.get("QUOTE_CUR"),
            "unit_mult": r.get("UNIT_MULT"),
            "time_period": r.get("TIME_PERIOD"),
            "obs_value": r.get("OBS_VALUE"),
            "_source_url": url,
            "_loaded_at": loaded_at,
        }
        for r in rows
    ]

    spark = SparkSession.builder.getOrCreate()
    table = f"`{args.catalog}`.bronze.norges_bank_fx_raw"
    # Full reload: the source is small. Large sources append with a load id instead.
    schema = ", ".join(f"{k} STRING" for k in records[0])  # all raw values land as strings
    spark.createDataFrame(records, schema=schema).write.mode("overwrite").option(
        "overwriteSchema", "true"
    ).saveAsTable(table)
    spark.sql(
        f"COMMENT ON TABLE {table} IS 'Raw daily NOK exchange rates from Norges Bank (EXR). Loaded by nova-nightly.'"
    )
    print(f"Wrote {len(records)} rows to {table}")


if __name__ == "__main__":
    main()
