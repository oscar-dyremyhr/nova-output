# Optional cost guardrails inside Databricks.
#  - a compute policy for classic clusters: small sizes only, forced
#    auto-termination, product tag from naming.product (most Nova work runs serverless, which has no
#    clusters to leave running, but this stops a hand-made cluster from burning
#    money overnight),
#  - an account-level Databricks budget alert on this workspace's spend
#    (list price, USD). (verify resource schema on your provider version)
# The SQL warehouse auto-stop and statement timeout are in databricks-workspace-config.

resource "databricks_cluster_policy" "small" {
  count       = var.settings.cluster_policy_enabled ? 1 : 0
  provider    = databricks.workspace
  name        = var.names.cluster_policy
  description = "Nova guardrail: max ${var.settings.max_workers} workers, auto-terminate after ${var.settings.auto_termination_minutes} min, tagged. Managed by Terraform."

  definition = jsonencode(merge({
    autotermination_minutes = {
      type         = "range"
      maxValue     = var.settings.auto_termination_minutes
      defaultValue = var.settings.auto_termination_minutes
    }
    num_workers = {
      type         = "range"
      maxValue     = var.settings.max_workers
      defaultValue = 1
    }
    "autoscale.max_workers" = {
      type     = "range"
      maxValue = var.settings.max_workers
    }
    node_type_id = {
      type         = "allowlist"
      values       = var.settings.node_types
      defaultValue = var.settings.node_types[0]
    }
    driver_node_type_id = {
      type         = "allowlist"
      values       = var.settings.node_types
      defaultValue = var.settings.node_types[0]
    }
    dbus_per_hour = {
      type     = "range"
      maxValue = var.settings.max_dbus_per_hour
    }
    "azure_attributes.availability" = {
      type         = "unlimited"
      defaultValue = var.settings.availability
    }
  }, { for k, v in var.tags : "custom_tags.${k}" => { type = "fixed", value = v } }))
}

resource "databricks_permissions" "policy" {
  count             = var.settings.cluster_policy_enabled ? 1 : 0
  provider          = databricks.workspace
  cluster_policy_id = databricks_cluster_policy.small[0].id

  dynamic "access_control" {
    for_each = toset(var.policy_user_groups)
    content {
      group_name       = access_control.value
      permission_level = "CAN_USE"
    }
  }
}

resource "databricks_budget" "workspace" {
  count        = var.settings.budget_usd > 0 ? 1 : 0
  provider     = databricks.account
  display_name = var.names.databricks_budget

  alert_configurations {
    time_period        = "MONTH"
    trigger_type       = "CUMULATIVE_SPENDING_EXCEEDED"
    quantity_type      = "LIST_PRICE_DOLLARS_USD"
    quantity_threshold = tostring(var.settings.budget_usd)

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
  }
}
