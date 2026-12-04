variable "warehouse_name" {
  type = string
}

variable "warehouse" {
  description = "config.yaml: warehouse"
  type = object({
    size                      = string
    min_clusters              = number
    max_clusters              = number
    auto_stop_mins            = number
    serverless                = bool
    type                      = string
    channel                   = string
    statement_timeout_seconds = number
  })
}

variable "admins_group_name" {
  type = string
}

variable "user_group_names" {
  description = "Groups that may run queries (users + personas)."
  type        = list(string)
}

variable "service_principal_application_ids" {
  description = "Service principals that may run queries (gateway, CI)."
  type        = list(string)
}

variable "enable_genie_one_mcp" {
  description = "config.yaml: genie_one_mcp.enabled"
  type        = bool
}

variable "genie_one_mcp_object" {
  description = "config.yaml: genie_one_mcp.object_name"
  type        = string
}

variable "tags" {
  description = "Tags/properties from naming (module.naming.tags): { product = <naming.product> }, or {} when no product."
  type        = map(string)
  default     = {}
}
