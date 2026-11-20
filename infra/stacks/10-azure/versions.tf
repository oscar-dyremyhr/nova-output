terraform {
  required_version = ">= 1.9"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.40"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.4"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.12"
    }
  }

  # Partial config: the rest comes from clients/<client>/backend.hcl
  # (written by bootstrap/bootstrap.sh). State lives in the client's own subscription.
  backend "azurerm" {}
}

provider "azurerm" {
  tenant_id       = local.cfg.azure.tenant_id
  subscription_id = local.cfg.azure.subscription_id

  # Register only what Nova uses (bootstrap.sh already did this; kept for safety).
  resource_provider_registrations = "none"
  resource_providers_to_register = [
    "Microsoft.App",
    "Microsoft.Consumption",
    "Microsoft.ContainerRegistry",
    "Microsoft.Databricks",
    "Microsoft.EventGrid",
    "Microsoft.Insights",
    "Microsoft.KeyVault",
    "Microsoft.ManagedIdentity",
    "Microsoft.OperationalInsights",
    "Microsoft.Storage",
  ]

  features {
    key_vault {
      purge_soft_delete_on_destroy = true # ignored when purge protection is on
    }
    resource_group {
      # The Databricks managed resource group lives outside Terraform's view.
      prevent_deletion_if_contains_resources = false
    }
  }

  storage_use_azuread = true
}

provider "azuread" {
  tenant_id = local.cfg.azure.tenant_id
}
