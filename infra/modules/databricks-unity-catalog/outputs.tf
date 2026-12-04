output "catalog_name" {
  value = databricks_catalog.this.name
}

output "schemas" {
  value = keys(databricks_schema.this)
}

output "external_locations" {
  value = { for k, l in databricks_external_location.this : k => l.url }
}
