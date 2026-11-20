# Stack 00-preview: shows every resource name and checks the client's config.yaml
# WITHOUT touching Azure. No cloud credentials needed, local state only.
#
#   make preview CLIENT=oscar-sbx
#
# Globally unique names show "xxxx" where the random suffix will go.

terraform {
  required_version = ">= 1.9"
  required_providers {
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

variable "config_file" {
  type = string
}

module "config" {
  source      = "../../modules/config"
  config_file = var.config_file
}

module "naming" {
  source          = "../../modules/naming"
  client_code     = module.config.config.client.code
  environment     = module.config.config.client.environment
  location        = module.config.config.azure.location
  naming          = module.config.config.naming
  suffix_override = "xxxx"
}

locals {
  cfg = module.config.config
}

output "names" {
  value = module.naming.names
}

output "groups" {
  value = merge(
    module.naming.group_name_for_role,
    { for k, p in local.cfg.entra.personas : k => join(module.naming.separator, compact([module.naming.group_prefix, p.name])) }
  )
}

output "summary" {
  description = "Key settings, for a quick read before you apply."
  value = {
    region              = local.cfg.azure.location
    databricks_sku      = local.cfg.databricks_workspace.sku
    storage_replication = local.cfg.storage.replication
    warehouse           = "${local.cfg.warehouse.size}, auto-stop ${local.cfg.warehouse.auto_stop_mins} min"
    cost_controls       = local.cfg.cost.enabled ? "on: budget ${local.cfg.cost.budget_amount}/${local.cfg.cost.time_grain}, subscription ${local.cfg.cost.subscription_budget}" : "off"
    gateway_mode        = local.cfg.gateway.mode
    naming_pattern      = join(" ", local.cfg.naming.pattern)
  }
}

output "bootstrap" {
  description = "Read by bootstrap/bootstrap.sh."
  value = {
    tenant_id              = local.cfg.azure.tenant_id
    subscription_id        = local.cfg.azure.subscription_id
    location               = local.cfg.azure.location
    client_code            = local.cfg.client.code
    environment            = local.cfg.client.environment
    product                = local.cfg.naming.product
    state_resource_group   = local.cfg.state.resource_group_name != "" ? local.cfg.state.resource_group_name : module.naming.names.tfstate_resource_group
    state_storage_sku      = local.cfg.state.storage_sku
    state_container        = local.cfg.state.container_name
    state_soft_delete_days = local.cfg.state.blob_soft_delete_days
  }
}
