terraform {
  required_version = ">= 1.9"
  required_providers {
    azuread = { source = "hashicorp/azuread" }
    random  = { source = "hashicorp/random" }
    time    = { source = "hashicorp/time" }
  }
}
