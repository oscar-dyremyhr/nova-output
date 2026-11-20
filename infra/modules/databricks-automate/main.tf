# Ask → Automate (optional add-on, config: automate.*). See docs/AUTOMATE.md.
#
# The safeguard is structural: everything an MCP action creates lives in ONE
# separate catalog. Source schemas (gold, semantic) only ever get SELECT.
#
#   <automate catalog>
#     shared, <team schemas>   objects people save (views, snapshots)
#     usr_<name>               personal schemas, created on demand by the gateway
#     _nova                    objects + actions + test results (gateway bookkeeping)
#
# Writes run as the signed-in user (automate.run_as = user, via Entra on-behalf-of)
# or as the gateway identity (service_principal). The grants follow that choice.

locals {
  writer_principals = var.run_as == "service_principal" ? concat(var.allowed_group_names, var.gateway_principals) : var.allowed_group_names
  full_access       = concat([var.admins_group_name], var.deployer_principals)
}

resource "databricks_catalog" "automate" {
  provider       = databricks.workspace
  name           = var.catalog_name
  comment        = "Nova Ask → Automate: everything created through MCP actions lives here. Never the source of truth; reads gold, never writes it. Managed by Terraform."
  storage_root   = "${var.managed_storage_url}automate"
  owner          = var.admins_group_name
  isolation_mode = var.isolation_mode

  properties = {
    product        = "nova"
    nova_component = "automate"
  }
}

resource "databricks_schema" "team" {
  for_each     = toset(var.team_schemas)
  provider     = databricks.workspace
  catalog_name = databricks_catalog.automate.name
  name         = each.value
  comment      = "Saved results for team '${each.value}'. Created through Nova MCP actions, tested before every refresh."
  owner        = var.admins_group_name
}

resource "databricks_schema" "nova" {
  provider     = databricks.workspace
  catalog_name = databricks_catalog.automate.name
  name         = "_nova"
  comment      = "Nova bookkeeping: objects, actions (audit) and test results. Written by the gateway and the refresh runner only."
  owner        = var.admins_group_name
}

# ── Grants (authoritative) ─────────────────────────────────────────────────────

resource "databricks_grants" "catalog" {
  provider = databricks.workspace
  catalog  = databricks_catalog.automate.name

  dynamic "grant" {
    for_each = toset(local.full_access)
    content {
      principal  = grant.value
      privileges = ["ALL PRIVILEGES"]
    }
  }

  # Writers: may use the catalog and, if personal schemas are on, create their own schema.
  # Skip principals that already have ALL PRIVILEGES above (e.g. admins as a writer):
  # two grant blocks for one principal give a diff on every plan.
  dynamic "grant" {
    for_each = toset([for p in local.writer_principals : p if !contains(local.full_access, p)])
    content {
      principal  = grant.value
      privileges = var.personal_schemas ? ["USE CATALOG", "CREATE SCHEMA"] : ["USE CATALOG"]
    }
  }

  dynamic "grant" {
    for_each = toset([for p in var.reader_group_names : p if !contains(local.writer_principals, p)])
    content {
      principal  = grant.value
      privileges = ["USE CATALOG"]
    }
  }

  # The gateway always reads here (to show results) and writes bookkeeping in _nova.
  dynamic "grant" {
    for_each = toset([for p in var.gateway_principals : p if !contains(local.writer_principals, p)])
    content {
      principal  = grant.value
      privileges = ["USE CATALOG"]
    }
  }
}

resource "databricks_grants" "team" {
  for_each = databricks_schema.team
  provider = databricks.workspace
  schema   = each.value.id

  dynamic "grant" {
    for_each = toset(local.writer_principals)
    content {
      principal = grant.value
      # Views and snapshot tables; MODIFY so a refresh can replace them. No ALL PRIVILEGES, no MANAGE.
      privileges = ["USE SCHEMA", "SELECT", "CREATE TABLE", "CREATE MATERIALIZED VIEW", "MODIFY", "REFRESH"]
    }
  }

  dynamic "grant" {
    for_each = toset([for p in concat(var.reader_group_names, var.gateway_principals) : p if !contains(local.writer_principals, p)])
    content {
      principal  = grant.value
      privileges = ["USE SCHEMA", "SELECT"]
    }
  }
}

resource "databricks_grants" "nova" {
  provider = databricks.workspace
  schema   = databricks_schema.nova.id

  # Gateway + refresh runner keep the books. Writers may read their history.
  dynamic "grant" {
    for_each = toset(var.gateway_principals)
    content {
      principal  = grant.value
      privileges = ["USE SCHEMA", "SELECT", "MODIFY", "CREATE TABLE"]
    }
  }

  dynamic "grant" {
    for_each = toset([for p in local.writer_principals : p if !contains(var.gateway_principals, p)])
    content {
      principal  = grant.value
      privileges = ["USE SCHEMA", "SELECT", "MODIFY"] # refresh jobs run as the user and log their own test results
    }
  }
}

# Read-only access to the sources. SELECT only: nothing here can change gold.
# Note: databricks_grants is authoritative per object, so source-schema grants for
# readers of `semantic` are merged in the unity-catalog module, not here.
# This module only reports which principals need SELECT on which source schemas.

# ── Cost guardrails for jobs created by schedule_refresh ───────────────────────

resource "databricks_cluster_policy" "automate" {
  provider    = databricks.workspace
  name        = var.cluster_policy_name
  description = "Nova Ask → Automate jobs: single small node, auto-terminate, tagged nova_automate=true. Managed by Terraform."

  definition = jsonencode({
    num_workers                                   = { type = "fixed", value = 0 }
    "spark_conf.spark.databricks.cluster.profile" = { type = "fixed", value = "singleNode" }
    node_type_id                                  = { type = "allowlist", values = var.node_types, defaultValue = var.node_types[0] }
    driver_node_type_id                           = { type = "allowlist", values = var.node_types, defaultValue = var.node_types[0] }
    autotermination_minutes                       = { type = "fixed", value = 10, hidden = true }
    "custom_tags.nova_automate"                   = { type = "fixed", value = "true" }
    "custom_tags.product"                         = { type = "fixed", value = "nova" }
  })
}

resource "databricks_permissions" "automate_policy" {
  provider          = databricks.workspace
  cluster_policy_id = databricks_cluster_policy.automate.id

  dynamic "access_control" {
    for_each = toset([for p in local.writer_principals : p if !can(regex("^[0-9a-f-]{36}$", p))])
    content {
      group_name       = access_control.value
      permission_level = "CAN_USE"
    }
  }

  dynamic "access_control" {
    for_each = toset([for p in local.writer_principals : p if can(regex("^[0-9a-f-]{36}$", p))])
    content {
      service_principal_name = access_control.value
      permission_level       = "CAN_USE"
    }
  }
}

# Alert when automate jobs (serverless or classic, tagged nova_automate=true) pass the budget.
# (verify) tag filter support and that serverless jobs carry the tag (set via the job's budget policy/tags)
resource "databricks_budget" "automate" {
  count        = var.budget_usd > 0 ? 1 : 0
  provider     = databricks.account
  display_name = var.budget_name

  alert_configurations {
    time_period        = "MONTH"
    trigger_type       = "CUMULATIVE_SPENDING_EXCEEDED"
    quantity_type      = "LIST_PRICE_DOLLARS_USD"
    quantity_threshold = tostring(var.budget_usd)

    dynamic "action_configurations" {
      for_each = toset(var.alert_emails)
      content {
        action_type = "EMAIL_NOTIFICATION"
        target      = action_configurations.value
      }
    }
  }

  filter {
    workspace_id {
      operator = "IN"
      values   = [var.workspace_id]
    }
    tags {
      key = "nova_automate"
      value {
        operator = "IN"
        values   = ["true"]
      }
    }
  }
}

# ── Audit ──────────────────────────────────────────────────────────────────────
# Unity Catalog audit (who created/changed what) and job history come from system
# tables. Nova's own action log (_nova.actions) adds the question, the tool and the
# confirmation.
#
# On a new workspace (2026-11-18) `access` and `lakeflow` were already on, and
# enabling them again failed with "Provider produced inconsistent result". So only
# schemas listed in automate.audit.enable_system_schemas are enabled here.

resource "databricks_system_schema" "enabled" {
  for_each = toset(var.enable_system_schemas)
  provider = databricks.workspace
  schema   = each.value
}

# The old resource name. If an earlier apply left it in state, forget it without
# disabling the schema in Databricks (destroy would switch audit tables off).
removed {
  from = databricks_system_schema.this

  lifecycle {
    destroy = false
  }
}

# Non-authoritative (databricks_grant, not _grants): system schemas are shared with
# Databricks' own grants, which we must not replace.
resource "databricks_grant" "system_read" {
  for_each = var.enable_system_tables ? toset(["access", "lakeflow"]) : toset([])
  provider = databricks.workspace
  schema   = "system.${each.value}"

  principal  = var.admins_group_name
  privileges = ["USE SCHEMA", "SELECT"]

  depends_on = [databricks_system_schema.enabled]
}
