output "scope_name" {
  value = databricks_secret_scope.ingest.name
}

output "landing_path" {
  description = "Path the nova-ingest job writes landing files to."
  value       = "/Volumes/${databricks_volume.landing.catalog_name}/${databricks_volume.landing.schema_name}/${databricks_volume.landing.name}"
}
