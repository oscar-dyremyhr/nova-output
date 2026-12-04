variable "names" {
  type = map(string)
}

variable "workspace_id" {
  type = number
}

variable "alert_emails" {
  type = list(string)
}

variable "policy_user_groups" {
  description = "Groups allowed to create clusters with the small policy (usually admins only)."
  type        = list(string)
}

variable "settings" {
  description = "config.yaml: databricks_cost"
  type = object({
    cluster_policy_enabled   = bool
    auto_termination_minutes = number
    max_workers              = number
    max_dbus_per_hour        = number
    node_types               = list(string)
    availability             = string
    budget_usd               = number
  })
}

variable "tags" {
  description = "Tags/properties from naming (module.naming.tags): { product = <naming.product> }, or {} when no product."
  type        = map(string)
  default     = {}
}
