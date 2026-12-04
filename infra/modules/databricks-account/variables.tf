variable "workspace_id" {
  description = "Numeric Databricks workspace id."
  type        = number
}

variable "groups" {
  description = "Group key => Entra group { object_id, display_name }."
  type = map(object({
    object_id    = string
    display_name = string
  }))
}

variable "workspace_admin_group_keys" {
  description = "config.yaml: databricks.workspace_admin_groups"
  type        = list(string)
}

variable "service_principals" {
  description = "Key => Entra application (client) id to register as a Databricks service principal."
  type = map(object({
    application_id  = string
    display_name    = string
    workspace_admin = bool
    account_admin   = optional(bool, false)
  }))
  default = {}
}

variable "oauth_token_ttl" {
  description = "config.yaml: oauth.access_token_ttl_minutes / refresh_token_ttl_minutes"
  type = object({
    access_minutes  = number
    refresh_minutes = number
  })
}

variable "mcp_oauth_clients" {
  description = "OAuth app connections for MCP clients (Claude, ChatGPT)."
  type = map(object({
    name          = string
    redirect_urls = list(string)
    scopes        = list(string)
  }))
  default = {}
}
