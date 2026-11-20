# Optional cost guardrails on the Azure side.
#  - an action group that emails the owners (reused by other alerts),
#  - a monthly budget on Nova's resource group (actual + forecast alerts),
#  - optionally a budget on the whole subscription (catches the Databricks
#    managed resource group too, which sits outside Nova's resource group),
#  - optionally Azure's cost anomaly alert on the subscription.
#
# Budgets ALERT, they do not stop spending. Hard stops come from small sizes,
# auto-stop/auto-termination and the Databricks policies in databricks-cost-control.
# Azure Databricks DBUs are billed through Azure, so they show up in these budgets
# (with up to ~24h delay). (verify: DBU charges land on the workspace's resource group
# or the managed resource group in your billing data)

resource "azurerm_monitor_action_group" "cost" {
  name                = var.names.cost_action_group
  resource_group_name = var.resource_group_name
  short_name          = var.action_group_short_name
  tags                = var.tags

  dynamic "email_receiver" {
    for_each = toset(var.alert_emails)
    content {
      name                    = "email-${index(var.alert_emails, email_receiver.value)}"
      email_address           = email_receiver.value
      use_common_alert_schema = true
    }
  }
}

locals {
  # Budgets need a start date on the first of a month; fixed once created.
  budget_start = formatdate("YYYY-MM-01'T'00:00:00Z", timestamp())
}

resource "azurerm_consumption_budget_resource_group" "nova" {
  name              = var.names.budget
  resource_group_id = var.resource_group_id
  amount            = var.cost.budget_amount
  time_grain        = var.cost.time_grain

  time_period {
    start_date = local.budget_start
  }

  dynamic "notification" {
    for_each = toset(var.cost.actual_thresholds)
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = "Actual"
      contact_emails = var.alert_emails
      contact_groups = [azurerm_monitor_action_group.cost.id]
    }
  }

  dynamic "notification" {
    for_each = var.cost.forecast_threshold > 0 ? [var.cost.forecast_threshold] : []
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = "Forecasted"
      contact_emails = var.alert_emails
      contact_groups = [azurerm_monitor_action_group.cost.id]
    }
  }

  lifecycle {
    ignore_changes = [time_period]
  }
}

resource "azurerm_consumption_budget_subscription" "all" {
  count           = var.cost.subscription_budget > 0 ? 1 : 0
  name            = var.names.subscription_budget
  subscription_id = "/subscriptions/${var.subscription_id}"
  amount          = var.cost.subscription_budget
  time_grain      = var.cost.time_grain

  time_period {
    start_date = local.budget_start
  }

  dynamic "notification" {
    for_each = toset(var.cost.actual_thresholds)
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = "Actual"
      contact_emails = var.alert_emails
      contact_groups = [azurerm_monitor_action_group.cost.id]
    }
  }

  dynamic "notification" {
    for_each = var.cost.forecast_threshold > 0 ? [var.cost.forecast_threshold] : []
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      threshold_type = "Forecasted"
      contact_emails = var.alert_emails
      contact_groups = [azurerm_monitor_action_group.cost.id]
    }
  }

  lifecycle {
    ignore_changes = [time_period]
  }
}

resource "azurerm_cost_anomaly_alert" "subscription" {
  count           = var.cost.anomaly_alert ? 1 : 0
  name            = var.names.anomaly_alert
  display_name    = "${var.names.anomaly_alert}: unusual spend"
  subscription_id = "/subscriptions/${var.subscription_id}"
  email_subject   = "Unusual Azure spend: ${var.names.resource_group}"
  email_addresses = var.alert_emails
}
