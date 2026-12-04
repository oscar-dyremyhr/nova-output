variable "scope_name" {
  description = "Secret scope name (ingestion.secret_scope, or names.secret_scope)."
  type        = string
}

variable "key_vault_backed" {
  description = "config.yaml: ingestion.key_vault_backed. true = read the client's Key Vault."
  type        = bool
}

variable "key_vault_id" {
  description = "Azure resource id of the client's Key Vault (stack 10 output key_vault_id)."
  type        = string
}

variable "key_vault_uri" {
  description = "Key Vault URI, e.g. https://kv-oscar-sbx-ab12.vault.azure.net/ (stack 10 output key_vault_uri)."
  type        = string
}

variable "reader_principals" {
  description = "Group names or service principal application ids that get READ on the scope."
  type        = list(string)
  default     = []
}

variable "catalog_name" {
  description = "Client catalog that holds the landing schema."
  type        = string
}

variable "landing" {
  description = "Landing zone volume: name, schema and abfss:// location inside the landing external location."
  type = object({
    volume_name = string
    schema_name = string
    storage_url = string
    owner       = string # group that owns the volume (admins), like the schemas
  })
}
