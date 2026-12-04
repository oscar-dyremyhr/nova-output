# One place that turns the client's naming convention into concrete names for
# every resource Nova creates (Azure, Entra ID and Databricks), and checks each
# name against the rules of its resource type before anything is deployed.
#
# Name = parts in naming.pattern order, joined by naming.separator, then
# normalised per resource type (e.g. storage accounts: lowercase letters and
# digits only). Empty parts are skipped (an empty naming.product leaves no
# double separator). naming.overrides wins over everything.

locals {
  # English CAF abbreviations (https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/resource-abbreviations)
  default_abbreviations = {
    resource_group              = "rg"
    log_analytics               = "log"
    application_insights        = "appi"
    key_vault                   = "kv"
    storage_account             = "st"
    databricks_access_connector = "dbac"
    databricks_workspace        = "dbw"
    databricks_managed_rg       = "rg"
    managed_identity            = "id"
    container_registry          = "cr"
    container_app_environment   = "cae"
    container_app               = "ca"
    action_group                = "ag"
    budget                      = "budget"
    anomaly_alert               = "anomaly"
    entra_group                 = ""
    entra_app                   = "app"
    databricks_catalog          = ""
    databricks_warehouse        = "wh"
    databricks_storage_cred     = "sc"
    databricks_external_loc     = "el"
    databricks_cluster_policy   = "policy"
    databricks_budget           = "budget"
    databricks_sp               = "sp"
    databricks_oauth_app        = "oauth"
    databricks_secret_scope     = "scope"
  }

  default_purposes = {
    none         = ""
    gateway      = "gateway"
    managed      = "managed"
    cost         = "cost"
    subscription = "subscription"
    deploy       = "deploy"
    tfstate      = "tfstate"
    workspace    = "workspace"
    automate     = "automate"
    copilot      = "copilot"
    claude       = "claude"
    chatgpt      = "chatgpt"
    small        = "small"
    lake         = "lake"
    landing      = "landing"
    catalog      = "catalog"
    ingest       = "ingest"
  }

  default_roles = {
    admins = "admins"
    users  = "users"
  }

  abbr     = merge(local.default_abbreviations, var.naming.abbreviations)
  purposes = merge(local.default_purposes, var.naming.purposes)
  roles    = merge(local.default_roles, var.naming.roles)
  sep      = var.naming.separator
  product  = var.naming.product == null ? "" : var.naming.product

  base_parts = {
    product = local.product
    client  = var.client_code
    env     = lookup(var.naming.environment_names, var.environment, var.environment)
    region  = lookup(var.naming.region_codes, var.location, var.location)
  }

  # What each name is made of: resource type + optional purpose.
  specs = {
    resource_group              = { type = "resource_group", purpose = "none" }
    log_analytics               = { type = "log_analytics", purpose = "none" }
    application_insights        = { type = "application_insights", purpose = "none" }
    key_vault                   = { type = "key_vault", purpose = "none" }
    storage_account             = { type = "storage_account", purpose = "none" }
    databricks_access_connector = { type = "databricks_access_connector", purpose = "none" }
    databricks_workspace        = { type = "databricks_workspace", purpose = "none" }
    databricks_managed_rg       = { type = "databricks_managed_rg", purpose = "managed" }
    gateway_identity            = { type = "managed_identity", purpose = "gateway" }
    container_registry          = { type = "container_registry", purpose = "none" }
    container_app_environment   = { type = "container_app_environment", purpose = "none" }
    gateway_app                 = { type = "container_app", purpose = "gateway" }
    cost_action_group           = { type = "action_group", purpose = "cost" }
    budget                      = { type = "budget", purpose = "none" }
    subscription_budget         = { type = "budget", purpose = "subscription" }
    anomaly_alert               = { type = "anomaly_alert", purpose = "none" }
    entra_app_gateway_api       = { type = "entra_app", purpose = "gateway" }
    entra_app_copilot           = { type = "entra_app", purpose = "copilot" }
    entra_app_github_deploy     = { type = "entra_app", purpose = "deploy" }
    catalog                     = { type = "databricks_catalog", purpose = "none" }
    warehouse                   = { type = "databricks_warehouse", purpose = "none" }
    storage_credential          = { type = "databricks_storage_cred", purpose = "lake" }
    external_location_landing   = { type = "databricks_external_loc", purpose = "landing" }
    external_location_catalog   = { type = "databricks_external_loc", purpose = "catalog" }
    cluster_policy              = { type = "databricks_cluster_policy", purpose = "small" }
    databricks_budget           = { type = "databricks_budget", purpose = "none" }
    sp_gateway                  = { type = "databricks_sp", purpose = "gateway" }
    sp_deploy                   = { type = "databricks_sp", purpose = "deploy" }
    oauth_claude                = { type = "databricks_oauth_app", purpose = "claude" }
    oauth_chatgpt               = { type = "databricks_oauth_app", purpose = "chatgpt" }
    tfstate_resource_group      = { type = "resource_group", purpose = "tfstate" }
    automate_catalog            = { type = "databricks_catalog", purpose = "workspace" }
    automate_cluster_policy     = { type = "databricks_cluster_policy", purpose = "automate" }
    automate_budget             = { type = "databricks_budget", purpose = "automate" }
    secret_scope                = { type = "databricks_secret_scope", purpose = "ingest" }
  }

  # Resources whose names must be globally unique in Azure.
  needs_suffix = toset(["key_vault", "storage_account", "container_registry"])

  joined = {
    for key, s in local.specs : key => join(local.sep, compact([
      for p in lookup(var.naming.type_patterns, s.type, var.naming.pattern) :
      p == "type" ? local.abbr[s.type] : p == "purpose" ? lookup(local.purposes, s.purpose, s.purpose) : local.base_parts[p]
    ]))
  }

  with_suffix = {
    for key, n in local.joined : key => (
      contains(local.needs_suffix, key) && var.naming.unique_suffix ? "${n}${local.sep}${local.suffix}" : n
    )
  }

  # Per-type normalisation.
  alnum_lower = toset(["storage_account", "container_registry"])
  normalised = {
    for key, n in local.with_suffix : key => (
      contains(local.alnum_lower, key) ? lower(replace(n, "/[^A-Za-z0-9]/", "")) :
      contains(["catalog", "automate_catalog"], key) ? lower(replace(n, "/[^A-Za-z0-9_]/", "_")) :
      key == "gateway_app" || key == "container_app_environment" ? lower(n) :
      n
    )
  }

  names = merge(local.normalised, var.naming.overrides)

  # Group names: everything except type/purpose, then the role word.
  group_prefix = join(local.sep, compact([
    for p in var.naming.pattern : contains(["type", "purpose"], p) ? (p == "type" ? local.abbr["entra_group"] : "") : local.base_parts[p]
  ]))

  # Azure / Databricks naming rules (min, max, allowed characters).
  rules = {
    resource_group              = { min = 1, max = 90, regex = "^[-\\w._()]*[-\\w_()]$" }
    tfstate_resource_group      = { min = 1, max = 90, regex = "^[-\\w._()]*[-\\w_()]$" }
    databricks_managed_rg       = { min = 1, max = 90, regex = "^[-\\w._()]*[-\\w_()]$" }
    log_analytics               = { min = 4, max = 63, regex = "^[A-Za-z0-9][A-Za-z0-9-]*[A-Za-z0-9]$" }
    application_insights        = { min = 1, max = 260, regex = "^[^%&\\\\?/]+$" }
    key_vault                   = { min = 3, max = 24, regex = "^[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]$" }
    storage_account             = { min = 3, max = 24, regex = "^[a-z0-9]+$" }
    databricks_access_connector = { min = 3, max = 64, regex = "^[A-Za-z0-9][A-Za-z0-9_.-]*$" }
    databricks_workspace        = { min = 3, max = 64, regex = "^[A-Za-z0-9][A-Za-z0-9_-]*$" }
    gateway_identity            = { min = 3, max = 128, regex = "^[A-Za-z0-9][A-Za-z0-9_-]*$" }
    container_registry          = { min = 5, max = 50, regex = "^[a-z0-9]+$" }
    container_app_environment   = { min = 2, max = 60, regex = "^[a-z][a-z0-9-]*[a-z0-9]$" } # (verify max)
    gateway_app                 = { min = 2, max = 32, regex = "^[a-z][a-z0-9-]*[a-z0-9]$" }
    cost_action_group           = { min = 1, max = 260, regex = "^[^%&\\\\?/]+$" }
    budget                      = { min = 1, max = 63, regex = "^[A-Za-z0-9_-]+$" }
    subscription_budget         = { min = 1, max = 63, regex = "^[A-Za-z0-9_-]+$" }
    anomaly_alert               = { min = 1, max = 260, regex = "^[A-Za-z0-9_-]+$" }
    catalog                     = { min = 1, max = 255, regex = "^[a-z0-9_]+$" }
    automate_catalog            = { min = 1, max = 255, regex = "^[a-z0-9_]+$" }
    secret_scope                = { min = 1, max = 128, regex = "^[A-Za-z0-9_.@-]+$" }
  }

  invalid = [
    for key, r in local.rules : "${key} = \"${local.names[key]}\" (${r.min}-${r.max} chars, pattern ${r.regex})"
    if length(local.names[key]) < r.min || length(local.names[key]) > r.max || !can(regex(r.regex, local.names[key]))
  ]

  # Action group short name: max 12 chars, shown in SMS/email.
  action_group_short = substr(replace(join("", [local.product, var.client_code, local.base_parts.env]), "/[^A-Za-z0-9]/", ""), 0, 12)
}

locals {
  suffix = var.suffix_override != null ? var.suffix_override : random_string.suffix[0].result
}

resource "random_string" "suffix" {
  count   = var.suffix_override == null ? 1 : 0
  length  = 4
  upper   = false
  special = false
}
