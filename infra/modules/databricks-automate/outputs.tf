output "catalog_name" {
  value = databricks_catalog.automate.name
}

output "team_schemas" {
  value = [for s in databricks_schema.team : s.name]
}

output "cluster_policy_id" {
  value = databricks_cluster_policy.automate.id
}
