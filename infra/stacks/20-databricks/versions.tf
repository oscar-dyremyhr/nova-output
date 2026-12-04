terraform {
  required_version = ">= 1.9"

  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.80" # (verify: pin to the newest 1.x on first init, then commit .terraform.lock.hcl)
    }
  }

  backend "azurerm" {}
}

# Account console: groups, service principals, workspace assignments, OAuth apps.
# Needs a Databricks account admin.
provider "databricks" {
  alias      = "account"
  host       = "https://accounts.azuredatabricks.net"
  account_id = local.cfg.databricks.account_id
  auth_type  = local.databricks_auth_type
  # Without this the provider asks Entra for a token in tenant "common", which fails
  # for personal (gmail/outlook) and guest accounts with AADSTS70011.
  azure_tenant_id = local.cfg.azure.tenant_id
}

# The client's workspace: Unity Catalog, warehouse, grants.
provider "databricks" {
  alias                       = "workspace"
  host                        = local.azure.databricks_workspace_url
  azure_workspace_resource_id = local.azure.databricks_workspace_resource_id
  auth_type                   = local.databricks_auth_type
  azure_tenant_id             = local.cfg.azure.tenant_id
}

locals {
  databricks_auth_type = var.databricks_auth_type != "" ? var.databricks_auth_type : local.cfg.databricks.auth_type
}
