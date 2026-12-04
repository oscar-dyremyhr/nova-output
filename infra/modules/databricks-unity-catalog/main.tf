# Unity Catalog objects for one client: storage credential, external locations,
# the client's catalog with a medallion + semantic layout, and grants.
#
# Who sees what:
#   admins      ALL PRIVILEGES on the catalog (and owns it)
#   deployers   ALL PRIVILEGES on the catalog (CI / bundle deploys)
#   users +     USE CATALOG, USE SCHEMA + SELECT on `semantic` only.
#   personas    Row filters (deployed by the bundle) decide which rows.
#   role groups Personas with `schemas:` (e.g. engineers, analysts, scientists) also get
#               exactly the privileges listed there on bronze/silver/gold/ops. Nothing else.
#   gateway     same as users: reads metric views in `semantic`, nothing else.
# Nobody else can read bronze/silver/gold directly.

resource "databricks_storage_credential" "lake" {
  name    = var.names.storage_credential
  comment = "Managed identity of the Databricks access connector. Managed by Terraform."
  owner   = var.admins_group_name

  azure_managed_identity {
    access_connector_id = var.access_connector_id
  }
}

resource "databricks_external_location" "this" {
  for_each        = var.container_urls
  name            = lookup(var.names, "external_location_${each.key}", "${var.names.storage_credential}-${each.key}")
  url             = each.value
  credential_name = databricks_storage_credential.lake.id
  owner           = var.admins_group_name
  comment         = "ADLS container '${each.key}'. Managed by Terraform."

  depends_on = [databricks_grants.storage_credential]
}

resource "databricks_catalog" "this" {
  name           = var.catalog_name
  comment        = "Nova catalog. Metric views live in `${var.semantic_schema}`. Managed by Terraform."
  isolation_mode = var.isolation_mode
  storage_root   = "${var.container_urls[var.managed_storage_container]}catalog"
  owner          = var.admins_group_name

  properties = var.tags

  depends_on = [databricks_grants.external_locations]
}

resource "databricks_schema" "this" {
  for_each     = var.schemas
  catalog_name = databricks_catalog.this.name
  name         = each.key
  comment      = each.value
  owner        = var.admins_group_name
}

# ── Grants ──────────────────────────────────────────────────────────────────────
# databricks_grants is authoritative: it replaces any grants made by hand on the
# same object. Add people to Entra groups instead of granting users directly.

locals {
  full_access = concat([var.admins_group_name], var.deployer_principals)
  readers     = concat(var.reader_group_names, var.reader_service_principals)

  # Ask → Automate: extra principals with SELECT on source schemas (gold, semantic).
  # Never MODIFY: these schemas are the source of truth.
  source_readers_flat = distinct(flatten(values(var.source_readers)))
  extra_catalog_users = [for p in local.source_readers_flat : p if !contains(concat(local.full_access, local.readers), p)]

  # Schema grants outside `semantic`: Ask → Automate read-only access plus the role
  # groups' own privileges (entra.personas.<key>.schemas). One authoritative
  # databricks_grants per schema, so both are merged here.
  automate_ro = {
    for s, ps in var.source_readers : s => { for p in ps : p => ["USE SCHEMA", "SELECT"] } if s != var.semantic_schema
  }
  grant_schemas = distinct(concat(keys(local.automate_ro), keys(var.schema_grants)))
  schema_grants = {
    for s in local.grant_schemas : s => {
      for p in distinct(concat(keys(lookup(local.automate_ro, s, {})), keys(lookup(var.schema_grants, s, {})))) :
      p => sort(distinct(concat(lookup(lookup(local.automate_ro, s, {}), p, []), lookup(lookup(var.schema_grants, s, {}), p, []))))
      if !contains(local.full_access, p)
    }
  }
}

resource "databricks_grants" "storage_credential" {
  storage_credential = databricks_storage_credential.lake.id

  dynamic "grant" {
    for_each = toset(local.full_access)
    content {
      principal  = grant.value
      privileges = ["ALL PRIVILEGES"]
    }
  }
}

resource "databricks_grants" "external_locations" {
  for_each          = databricks_external_location.this
  external_location = each.value.id

  dynamic "grant" {
    for_each = toset(local.full_access)
    content {
      principal  = grant.value
      privileges = ["ALL PRIVILEGES"]
    }
  }
}

resource "databricks_grants" "catalog" {
  catalog = databricks_catalog.this.name

  dynamic "grant" {
    for_each = toset(local.full_access)
    content {
      principal  = grant.value
      privileges = ["ALL PRIVILEGES"]
    }
  }

  dynamic "grant" {
    for_each = toset(concat(local.readers, local.extra_catalog_users))
    content {
      principal  = grant.value
      privileges = ["USE CATALOG"]
    }
  }
}

resource "databricks_grants" "semantic" {
  schema = databricks_schema.this[var.semantic_schema].id

  dynamic "grant" {
    for_each = toset(local.readers)
    content {
      principal = grant.value
      # EXECUTE is needed for row-filter functions that live in this schema.
      privileges = var.reader_privileges
    }
  }

  dynamic "grant" {
    for_each = toset([for p in lookup(var.source_readers, var.semantic_schema, []) : p if !contains(concat(local.readers, local.full_access), p)])
    content {
      principal  = grant.value
      privileges = ["USE SCHEMA", "SELECT", "EXECUTE"]
    }
  }
}

resource "databricks_grants" "sources" {
  for_each = { for s, g in local.schema_grants : s => g if length(g) > 0 }
  schema   = databricks_schema.this[each.key].id

  dynamic "grant" {
    for_each = each.value
    content {
      principal  = grant.key
      privileges = grant.value
    }
  }
}
