output "warehouse_id" {
  value = databricks_sql_endpoint.this.id
}

output "warehouse_http_path" {
  value = databricks_sql_endpoint.this.odbc_params[0].path
}
