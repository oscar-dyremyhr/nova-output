# Workspace-level setup: the serverless SQL warehouse every question runs on,
# who may use it, SQL entitlements for service principals, and access to the
# Genie One MCP server (Path A).

resource "databricks_sql_endpoint" "this" {
  name                      = var.warehouse_name
  cluster_size              = var.warehouse.size
  min_num_clusters          = var.warehouse.min_clusters
  max_num_clusters          = var.warehouse.max_clusters
  auto_stop_mins            = var.warehouse.auto_stop_mins
  enable_serverless_compute = var.warehouse.serverless
  warehouse_type            = var.warehouse.type

  channel {
    name = var.warehouse.channel
  }

  dynamic "tags" {
    for_each = length(var.tags) > 0 ? [1] : []
    content {
      dynamic "custom_tags" {
        for_each = var.tags
        content {
          key   = custom_tags.key
          value = custom_tags.value
        }
      }
    }
  }
}

resource "databricks_permissions" "warehouse" {
  sql_endpoint_id = databricks_sql_endpoint.this.id

  access_control {
    group_name       = var.admins_group_name
    permission_level = "CAN_MANAGE"
  }

  dynamic "access_control" {
    for_each = toset(var.user_group_names)
    content {
      group_name       = access_control.value
      permission_level = "CAN_USE"
    }
  }

  dynamic "access_control" {
    for_each = toset(var.service_principal_application_ids)
    content {
      service_principal_name = access_control.value
      permission_level       = "CAN_USE"
    }
  }
}

# Service principals need the "Databricks SQL access" entitlement to query.
data "databricks_service_principal" "sp" {
  for_each       = toset(var.service_principal_application_ids)
  application_id = each.value
}

resource "databricks_entitlements" "sp_sql" {
  for_each                   = data.databricks_service_principal.sp
  service_principal_id       = each.value.id
  databricks_sql_access      = true
  workspace_access           = true
  allow_cluster_create       = false
  allow_instance_pool_create = false
}

# ── Genie One MCP (Path A) ──────────────────────────────────────────────────────
# Lets the user groups call the managed Genie One MCP server from Claude/ChatGPT.
# (verify: object name system.ai.genie_one_mcp and the exact privileges in current docs)

resource "databricks_grants" "genie_one_mcp" {
  count    = var.enable_genie_one_mcp ? 1 : 0
  function = var.genie_one_mcp_object

  dynamic "grant" {
    for_each = toset(var.user_group_names)
    content {
      principal  = grant.value
      privileges = ["EXECUTE"]
    }
  }
}

# Workspace-wide SQL statement timeout (stops runaway queries from AI clients).
# (verify) parameter name and that this resource still applies to serverless warehouses.
resource "databricks_sql_global_config" "this" {
  count = var.warehouse.statement_timeout_seconds > 0 ? 1 : 0
  sql_config_params = {
    STATEMENT_TIMEOUT = tostring(var.warehouse.statement_timeout_seconds)
  }
}
