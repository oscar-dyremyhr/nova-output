variable "databricks_auth_type" {
  description = "Overrides databricks.auth_type, e.g. github-oidc-azure in CI (TF_VAR_databricks_auth_type). Empty = config."
  type        = string
  default     = ""
}

variable "config_file" {
  description = "Path to the client's config.yaml. Every setting lives there."
  type        = string
}

variable "azure_state" {
  description = "Where stack 10-azure keeps its state. Written by bootstrap to clients/<client>/state.tfvars.json."
  type = object({
    resource_group_name  = string
    storage_account_name = string
    container_name       = string
    key                  = string
  })
}

variable "env_file" {
  description = "Optional clients/<client>/env/<env>.yaml overlay (the Makefile passes it with ENV=<env>)."
  type        = string
  default     = ""
}
