"""bronze -> silver -> gold for the Norges Bank example.

silver.fx_rates: typed, deduplicated, NOK per 1 unit of currency.
gold.fx_daily:   the table the metric view reads. Business-ready names and comments.
"""

import argparse

from pyspark.sql import SparkSession


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True)
    args = parser.parse_args()
    c = f"`{args.catalog}`"
    spark = SparkSession.builder.getOrCreate()

    # Explicit types everywhere: the division returns DOUBLE, so cast back to DECIMAL,
    # and try_cast so one bad source value cannot fail the whole load (the DQ gate
    # below catches NULLs).
    spark.sql(f"""
        CREATE OR REPLACE TABLE {c}.silver.fx_rates AS
        SELECT DISTINCT
            try_cast(time_period AS DATE)                                  AS rate_date,
            base_cur                                                       AS currency,
            -- SEK/DKK are quoted per 100 units (UNIT_MULT = 2). Normalise to per 1 unit.
            CAST(
                try_cast(obs_value AS DECIMAL(18, 6))
                / POWER(10, coalesce(try_cast(unit_mult AS INT), 0))
                AS DECIMAL(18, 6))                                         AS nok_per_unit,
            CAST(_loaded_at AS STRING)                                     AS loaded_at
        FROM {c}.bronze.norges_bank_fx_raw
        WHERE obs_value IS NOT NULL AND obs_value <> ''
    """)

    # Define the gold table (with column comments) first, then fill it. Avoids a
    # column list inside CREATE TABLE ... AS SELECT, which not every runtime accepts.
    spark.sql(f"""
        CREATE OR REPLACE TABLE {c}.gold.fx_daily (
            rate_date    DATE          COMMENT 'Business day the rate applies to',
            currency     STRING        COMMENT 'ISO 4217 code of the foreign currency, e.g. EUR',
            nok_per_unit DECIMAL(18,6) COMMENT 'How many NOK one unit of the currency costs (Norges Bank mid rate)',
            loaded_at    STRING        COMMENT 'When the row was loaded (UTC)'
        )
        COMMENT 'Daily NOK exchange rates, one row per currency and business day. Source: Norges Bank.'
    """)
    spark.sql(f"""
        INSERT INTO {c}.gold.fx_daily
        SELECT rate_date, currency, nok_per_unit, loaded_at FROM {c}.silver.fx_rates
    """)

    # Simple data quality gate: fail the job rather than publish broken numbers.
    bad = spark.sql(f"""
        SELECT COUNT(*) AS n FROM {c}.gold.fx_daily
        WHERE nok_per_unit IS NULL OR nok_per_unit <= 0 OR rate_date IS NULL
    """).first()["n"]
    if bad:
        raise RuntimeError(f"{bad} invalid rows in gold.fx_daily")


if __name__ == "__main__":
    main()
