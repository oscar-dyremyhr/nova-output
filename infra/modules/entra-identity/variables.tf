variable "names" {
  description = "Resolved names (naming module output)."
  type        = map(string)
}

variable "groups" {
  description = "Entra security groups to create. Keys are used elsewhere (Databricks grants, gateway policies)."
  type = map(object({
    display_name = string
    description  = string
  }))
}

variable "users_group_key" {
  description = "Key in var.groups whose members may sign in to the Nova gateway."
  type        = string
  default     = "users"
}

variable "group_members" {
  description = "config.yaml: entra.group_members (group key => members: sign-in name, email of a guest/personal account, or object id)."
  type        = map(list(string))
}

variable "grant_admin_consent" {
  description = "config.yaml: entra.grant_admin_consent"
  type        = bool
}

variable "gateway_api" {
  description = "config.yaml: entra.gateway_api"
  type = object({
    scope_name           = string
    access_token_version = number
    assignment_required  = bool
  })
}

variable "copilot_client" {
  description = "config.yaml: entra.copilot_client"
  type = object({
    enabled                = bool
    redirect_uris          = list(string)
    secret_rotation_months = number
  })
}

variable "github_deploy" {
  description = "config.yaml: entra.github_deploy (+ environment = GitHub environment name)"
  type = object({
    repository  = string
    branch      = string
    environment = string
    infra_apply = bool
  })
}

variable "databricks_obo" {
  description = "On-behalf-of access to Azure Databricks for the gateway (automate.enabled and automate.run_as = user)."
  type = object({
    enabled                       = bool
    gateway_identity_principal_id = string
  })
  default = { enabled = false, gateway_identity_principal_id = "" }
}
