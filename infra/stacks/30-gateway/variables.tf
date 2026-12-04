variable "config_file" {
  description = "Path to the client's config.yaml. Every setting lives there (section: gateway)."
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

variable "databricks_state_key" {
  description = "State key of stack 20-databricks in the same container."
  type        = string
  default     = "20-databricks.tfstate"
}

variable "env_file" {
  description = "Optional clients/<client>/env/<env>.yaml overlay (the Makefile passes it with ENV=<env>)."
  type        = string
  default     = ""
}
