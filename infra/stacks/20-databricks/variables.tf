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
