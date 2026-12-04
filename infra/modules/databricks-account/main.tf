# Account-level identities and OAuth apps. Runs against the Databricks account
# console (accounts.azuredatabricks.net) and needs a Databricks ACCOUNT ADMIN.
#
# Groups: created as account groups that point at the Entra groups (external_id).
# With automatic identity management (default for new Azure Databricks accounts)
# membership is read from Entra at sign-in, so nobody maintains members twice.
# (verify: AIM on, and that Terraform-created groups with external_id resolve members)

resource "databricks_group" "this" {
  for_each     = var.groups
  display_name = each.value.display_name
  external_id  = each.value.object_id
}

resource "databricks_mws_permission_assignment" "groups" {
  for_each     = var.groups
  workspace_id = var.workspace_id
  principal_id = databricks_group.this[each.key].id
  permissions  = contains(var.workspace_admin_group_keys, each.key) ? ["ADMIN"] : ["USER"]
}

# ── Service principals (Entra-managed: no Databricks secrets) ───────────────────

resource "databricks_service_principal" "this" {
  for_each       = var.service_principals
  application_id = each.value.application_id
  display_name   = each.value.display_name
}

resource "databricks_mws_permission_assignment" "service_principals" {
  for_each     = var.service_principals
  workspace_id = var.workspace_id
  principal_id = databricks_service_principal.this[each.key].id
  permissions  = each.value.workspace_admin ? ["ADMIN"] : ["USER"]
}

# Account admin for the pipeline identity when it applies stack 20 (github_deploy.infra_apply).
# (verify: role name and that an Entra-managed SP can use it via azure-cli/OIDC auth)
resource "databricks_service_principal_role" "account_admin" {
  for_each             = { for k, sp in var.service_principals : k => sp if sp.account_admin }
  service_principal_id = databricks_service_principal.this[each.key].id
  role                 = "account_admin"
}

# ── OAuth apps for MCP clients (Path A: Genie One MCP) ──────────────────────────
# Databricks has no dynamic client registration, so Claude/ChatGPT custom
# connectors need a pre-registered OAuth app. Public client + PKCE.
# (verify: scopes Genie One MCP needs, and the ChatGPT redirect URL)

resource "databricks_custom_app_integration" "mcp_clients" {
  for_each      = var.mcp_oauth_clients
  name          = each.value.name
  redirect_urls = each.value.redirect_urls
  confidential  = false
  scopes        = each.value.scopes

  token_access_policy {
    access_token_ttl_in_minutes  = var.oauth_token_ttl.access_minutes
    refresh_token_ttl_in_minutes = var.oauth_token_ttl.refresh_minutes
  }
}
