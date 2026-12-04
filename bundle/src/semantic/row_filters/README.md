# Row filters

Row filters decide *which rows* a person sees, for every tool (Genie, the Nova
gateway, dashboards, Power BI). They are SQL functions in the `semantic` schema,
driven by Entra group membership (Terraform creates the groups, `<prefix>-<persona>`).

Files ending in `.sql` here are deployed by `deploy_semantic.py` in name order.
`${catalog}` and `${group_prefix}` are replaced at deploy time.

The example below is for the fictional Nordlys Handel AS (stores). It is kept as
`.sql.example` so it is not deployed until the client has a `gold.sales` table.

Watch out: metric views cannot be *materialized* on tables with row filters or
column masks. Keep those views unmaterialized, or filter upstream.
