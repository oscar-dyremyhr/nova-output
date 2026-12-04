terraform {
  required_version = ">= 1.9"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.40"
    }
  }

  backend "azurerm" {}
}

provider "azurerm" {
  tenant_id                       = local.azure.tenant_id
  subscription_id                 = local.azure.subscription_id
  resource_provider_registrations = "none"
  storage_use_azuread             = true
  features {}
}
