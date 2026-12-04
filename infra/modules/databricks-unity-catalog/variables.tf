variable "names" {
  description = "Resolved names (naming module output)."
  type        = map(string)
}

variable "isolation_mode" {
  description = "config.yaml: unity_catalog.isolation_mode (OPEN | ISOLATED)"
  type        = string
}

variable "reader_privileges" {
  description = "config.yaml: unity_catalog.reader_privileges"
  type        = list(string)
}

variable "access_connector_id" {
  description = "Azure resource id of the Databricks access connector."
  type        = string
}

variable "container_urls" {
  description = "Container name => abfss:// URL."
  type        = map(string)
}

variable "managed_storage_container" {
  description = "config.yaml: storage.managed_storage_container"
  type        = string
}

variable "catalog_name" {
  type = string
}

variable "schemas" {
  description = "config.yaml: unity_catalog.schemas (name => comment)"
  type        = map(string)
}

variable "semantic_schema" {
  description = "config.yaml: unity_catalog.semantic_schema"
  type        = string
}

variable "admins_group_name" {
  type = string
}

variable "deployer_principals" {
  description = "Principals (group names or SP application ids) with full access, e.g. the CI service principal."
  type        = list(string)
  default     = []
}

variable "reader_group_names" {
  description = "Groups that may read the semantic schema (users + personas)."
  type        = list(string)
}

variable "reader_service_principals" {
  description = "SP application ids that may read the semantic schema (e.g. the Nova gateway)."
  type        = list(string)
  default     = []
}

variable "source_readers" {
  description = "Schema name => principals that get read-only access (USE SCHEMA, SELECT) for Ask → Automate. Empty when the add-on is off."
  type        = map(list(string))
  default     = {}
}

variable "tags" {
  description = "Tags/properties from naming (module.naming.tags): { product = <naming.product> }, or {} when no product."
  type        = map(string)
  default     = {}
}

variable "schema_grants" {
  description = "Schema name => { group name => privileges }, from entra.personas.<key>.schemas (role groups). Never the semantic schema (readers get that)."
  type        = map(map(list(string)))
  default     = {}
}
