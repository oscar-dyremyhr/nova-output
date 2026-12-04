# Ingestion with dlt (ingestion.enabled): the secret scope the nova-ingest job reads
# source passwords and API keys from. The job itself is in the bundle
# (bundle/resources/nova_ingest.job.yml); tables are listed in clients/<client>/ingestion.yaml.
#
# Key Vault-backed (default): the scope is a read-only window on the client's Key
# Vault; secrets are added in Key Vault, never in Databricks or git.
# (verify) creating a Key Vault-backed scope needs an Entra user token (az login as a
# person), not a service principal, so stack 20 must be run by a person for this.

resource "databricks_secret_scope" "ingest" {
  name = var.scope_name
  # Databricks-backed scopes: only the creator and workspace admins manage it; readers below.

  dynamic "keyvault_metadata" {
    for_each = var.key_vault_backed ? [1] : []
    content {
      resource_id = var.key_vault_id
      dns_name    = var.key_vault_uri
    }
  }
}

# Who may read the secrets (and so run the job by hand). Workspace admins can always.
resource "databricks_secret_acl" "readers" {
  for_each   = toset(var.reader_principals)
  scope      = databricks_secret_scope.ingest.name
  principal  = each.value
  permission = "READ"
}

# Landing zone: an external volume over the ADLS landing container. Tables with
# `landing: adls` in ingestion.yaml are written here by dlt as Parquet (kept as a
# backup of every load), then loaded into bronze with Auto Loader. Same storage
# account, same client subscription; no extra cost beyond the files.
resource "databricks_volume" "landing" {
  name             = var.landing.volume_name
  catalog_name     = var.catalog_name
  schema_name      = var.landing.schema_name
  volume_type      = "EXTERNAL"
  storage_location = var.landing.storage_url
  owner            = var.landing.owner
  comment          = "dlt landing zone: Parquet backup of every ingestion load; Auto Loader reads it into bronze. Managed by Terraform (nova-platform)."
}
