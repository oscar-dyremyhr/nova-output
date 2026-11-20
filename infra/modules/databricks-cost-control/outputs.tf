output "cluster_policy_id" {
  value = try(databricks_cluster_policy.small[0].id, null)
}
