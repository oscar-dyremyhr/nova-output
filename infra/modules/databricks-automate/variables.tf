variable "catalog_name" {
  type = string
}

variable "cluster_policy_name" {
  type = string
}

variable "budget_name" {
  type = string
}

variable "managed_storage_url" {
  description = "abfss:// URL of the Unity Catalog managed container; the catalog uses <url>automate."
  type        = string
}

variable "isolation_mode" {
  type = string
}

variable "team_schemas" {
  description = "config.yaml: automate.team_schemas"
  type        = list(string)
}

variable "personal_schemas" {
  description = "config.yaml: automate.personal_schemas"
  type        = bool
}

variable "run_as" {
  description = "config.yaml: automate.run_as (user | service_principal)"
  type        = string
}

variable "admins_group_name" {
  type = string
}

variable "allowed_group_names" {
  description = "Groups allowed to use write tools (config.yaml: automate.allowed_groups, resolved to names)."
  type        = list(string)
}

variable "reader_group_names" {
  description = "Groups that may read saved results (config.yaml: automate.reader_groups)."
  type        = list(string)
}

variable "gateway_principals" {
  description = "Gateway service principal application ids."
  type        = list(string)
}

variable "deployer_principals" {
  type = list(string)
}

variable "node_types" {
  type = list(string)
}

variable "workspace_id" {
  type = number
}

variable "budget_usd" {
  description = "config.yaml: automate.budget_usd"
  type        = number
}

variable "alert_emails" {
  type = list(string)
}

variable "enable_system_tables" {
  description = "config.yaml: automate.audit.system_tables (grant admins read on system.access and system.lakeflow)"
  type        = bool
}

variable "enable_system_schemas" {
  description = "config.yaml: automate.audit.enable_system_schemas (system schemas to switch on; empty when already on)"
  type        = list(string)
}

variable "tags" {
  description = "Tags/properties from naming (module.naming.tags): { product = <naming.product> }, or {} when no product."
  type        = map(string)
  default     = {}
}
