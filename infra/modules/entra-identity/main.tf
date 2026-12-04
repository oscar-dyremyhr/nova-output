# Everything Nova needs in the client's Microsoft Entra ID tenant:
#  - security groups for admins, users and personas (who may see which rows),
#  - an app registration for the Nova gateway API (Path B, OAuth resource),
#  - a client app for Copilot Studio / Teams to call the gateway on behalf of a user,
#  - an app for GitHub Actions to deploy with OIDC (no stored secrets).
#
# Requires: Terraform runs as a user with Application Administrator (or Global
# Administrator) and Groups Administrator in the tenant. Admin consent below needs
# Cloud Application Administrator or Global Administrator.

data "azuread_client_config" "current" {}

locals {
  owners = [data.azuread_client_config.current.object_id]

  # Flatten { group_key = [member, ...] } into one entry per membership.
  memberships = merge([
    for group_key, members in var.group_members : {
      for m in members : "${group_key}|${m}" => { group_key = group_key, member = m }
    }
  ]...)

  # A member can be written three ways in config.yaml:
  #  - an object id (GUID): used as is.
  #  - a sign-in name in one of the tenant's domains (cfo@acme.no, x@acme.onmicrosoft.com),
  #    or a guest UPN that already contains #EXT#: looked up as the UPN.
  #  - any other email (gmail.com, outlook.com, a partner's domain): this is a guest or the
  #    personal account that created the tenant. Entra gives it the UPN
  #    <email with @ as _>#EXT#@<initial domain> (seen on a real tenant 2026-11-18:
  #    oscar.dyremyhr_gmail.com#EXT#@oscardyremyhrgmail.onmicrosoft.com), so that is what
  #    we look up. (verify the azuread lookup of #EXT# UPNs on a real apply)
  tenant_domains = [for d in data.azuread_domains.tenant.domains : lower(d.domain_name)]
  initial_domain = one([for d in data.azuread_domains.tenant.domains : d.domain_name if d.initial])
  guid_pattern   = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"

  member_lookup = {
    for m in toset([for v in values(local.memberships) : v.member]) : m => (
      can(regex(local.guid_pattern, m)) ? { object_id = m, upn = null } :
      strcontains(upper(m), "#EXT#") || contains(local.tenant_domains, lower(try(split("@", m)[1], ""))) ? { object_id = null, upn = m } :
      { object_id = null, upn = "${replace(lower(m), "@", "_")}#EXT#@${local.initial_domain}" }
    )
  }
}

data "azuread_domains" "tenant" {}

# ── Groups ──────────────────────────────────────────────────────────────────────

resource "azuread_group" "this" {
  for_each         = var.groups
  display_name     = each.value.display_name
  description      = each.value.description
  security_enabled = true
  mail_enabled     = false
  owners           = local.owners
}

data "azuread_user" "members" {
  for_each            = local.member_lookup
  object_id           = each.value.object_id
  user_principal_name = each.value.upn
}

resource "azuread_group_member" "this" {
  for_each         = local.memberships
  group_object_id  = azuread_group.this[each.value.group_key].object_id
  member_object_id = data.azuread_user.members[each.value.member].object_id
}

# ── Nova gateway API (OAuth resource for Path B) ────────────────────────────────

resource "random_uuid" "scope_metrics_read" {}

resource "azuread_application" "gateway_api" {
  display_name     = var.names.entra_app_gateway_api
  owners           = local.owners
  sign_in_audience = "AzureADMyOrg"

  # Puts the user's group ids in the token, so the gateway can map them to access policies.
  group_membership_claims = ["SecurityGroup"]

  api {
    requested_access_token_version = var.gateway_api.access_token_version

    oauth2_permission_scope {
      id                         = random_uuid.scope_metrics_read.result
      value                      = var.gateway_api.scope_name
      type                       = "User"
      enabled                    = true
      admin_consent_display_name = "Read Nova metrics"
      admin_consent_description  = "Lets the app ask Nova for defined metrics on behalf of the signed-in user. Row access follows the user's groups."
      user_consent_display_name  = "Read Nova metrics as you"
      user_consent_description   = "Lets the app ask Nova for the metrics you are allowed to see."
    }
  }

  optional_claims {
    access_token {
      name = "groups"
    }
  }

  # Ask → Automate with run_as = user: the gateway exchanges the user's token for a
  # Databricks token (on-behalf-of), so writes run with the user's own grants.
  dynamic "required_resource_access" {
    for_each = var.databricks_obo.enabled ? [1] : []
    content {
      resource_app_id = local.azure_databricks_app_id
      resource_access {
        id   = azuread_service_principal.azure_databricks[0].oauth2_permission_scope_ids["user_impersonation"]
        type = "Scope"
      }
    }
  }

  lifecycle {
    # Set by azuread_application_identifier_uri below.
    ignore_changes = [identifier_uris]
  }
}

resource "azuread_application_identifier_uri" "gateway_api" {
  application_id = azuread_application.gateway_api.id
  identifier_uri = "api://${azuread_application.gateway_api.client_id}"
}

resource "azuread_service_principal" "gateway_api" {
  client_id = azuread_application.gateway_api.client_id
  owners    = local.owners

  # Only members of the "users" group can get a token for the gateway.
  app_role_assignment_required = var.gateway_api.assignment_required
}

resource "azuread_app_role_assignment" "gateway_api_users" {
  app_role_id         = "00000000-0000-0000-0000-000000000000" # default access
  principal_object_id = azuread_group.this[var.users_group_key].object_id
  resource_object_id  = azuread_service_principal.gateway_api.object_id
}

# ── On-behalf-of to Azure Databricks (Ask → Automate) ───────────────────────────

locals {
  azure_databricks_app_id = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d" # AzureDatabricks first-party app
}

# First-party service principal; created in the tenant if it isn't there yet.
resource "azuread_service_principal" "azure_databricks" {
  count        = var.databricks_obo.enabled ? 1 : 0
  client_id    = local.azure_databricks_app_id
  use_existing = true
}

resource "azuread_service_principal_delegated_permission_grant" "gateway_to_databricks" {
  count                                = var.databricks_obo.enabled && var.grant_admin_consent ? 1 : 0
  service_principal_object_id          = azuread_service_principal.gateway_api.object_id
  resource_service_principal_object_id = azuread_service_principal.azure_databricks[0].object_id
  claim_values                         = ["user_impersonation"]
}

# OBO needs a client credential for the gateway API app. Instead of a secret, the
# gateway's managed identity is trusted as a federated credential. (verify: managed
# identity as federated credential for an app registration, issuer/subject format)
resource "azuread_application_federated_identity_credential" "gateway_mi" {
  count          = var.databricks_obo.enabled ? 1 : 0
  application_id = azuread_application.gateway_api.id
  display_name   = "gateway-managed-identity"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://login.microsoftonline.com/${data.azuread_client_config.current.tenant_id}/v2.0"
  subject        = var.databricks_obo.gateway_identity_principal_id
}

# ── Copilot Studio / Teams client ───────────────────────────────────────────────

data "azuread_application_published_app_ids" "well_known" {}

data "azuread_service_principal" "msgraph" {
  client_id = data.azuread_application_published_app_ids.well_known.result["MicrosoftGraph"]
}

resource "azuread_application" "copilot_client" {
  count            = var.copilot_client.enabled ? 1 : 0
  display_name     = var.names.entra_app_copilot
  owners           = local.owners
  sign_in_audience = "AzureADMyOrg"

  web {
    # Copilot Studio shows the exact redirect URL when you add the MCP tool with
    # OAuth 2.0. Put it in copilot_redirect_uris and apply again. (verify the URL format)
    redirect_uris = var.copilot_client.redirect_uris
  }

  required_resource_access {
    resource_app_id = azuread_application.gateway_api.client_id
    resource_access {
      id   = random_uuid.scope_metrics_read.result
      type = "Scope"
    }
  }

  required_resource_access {
    resource_app_id = data.azuread_application_published_app_ids.well_known.result["MicrosoftGraph"]
    resource_access {
      id   = data.azuread_service_principal.msgraph.oauth2_permission_scope_ids["User.Read"]
      type = "Scope"
    }
    resource_access {
      id   = data.azuread_service_principal.msgraph.oauth2_permission_scope_ids["openid"]
      type = "Scope"
    }
    resource_access {
      id   = data.azuread_service_principal.msgraph.oauth2_permission_scope_ids["offline_access"]
      type = "Scope"
    }
  }
}

resource "azuread_service_principal" "copilot_client" {
  count     = var.copilot_client.enabled ? 1 : 0
  client_id = azuread_application.copilot_client[0].client_id
  owners    = local.owners
}

# Secret for Copilot Studio's OAuth settings. It lands in Terraform state (which is
# why the state account is locked down) and in Key Vault, where you copy it from.
resource "time_rotating" "copilot_secret" {
  count           = var.copilot_client.enabled ? 1 : 0
  rotation_months = var.copilot_client.secret_rotation_months
}

resource "azuread_application_password" "copilot_client" {
  count          = var.copilot_client.enabled ? 1 : 0
  application_id = azuread_application.copilot_client[0].id
  display_name   = "copilot-studio"
  rotate_when_changed = {
    rotation = time_rotating.copilot_secret[0].id
  }
}

# Tenant-wide admin consent, so users are not asked one by one.
resource "azuread_service_principal_delegated_permission_grant" "copilot_to_gateway" {
  count                                = var.copilot_client.enabled && var.grant_admin_consent ? 1 : 0
  service_principal_object_id          = azuread_service_principal.copilot_client[0].object_id
  resource_service_principal_object_id = azuread_service_principal.gateway_api.object_id
  claim_values                         = [var.gateway_api.scope_name]
}

resource "azuread_service_principal_delegated_permission_grant" "copilot_to_graph" {
  count                                = var.copilot_client.enabled && var.grant_admin_consent ? 1 : 0
  service_principal_object_id          = azuread_service_principal.copilot_client[0].object_id
  resource_service_principal_object_id = data.azuread_service_principal.msgraph.object_id
  claim_values                         = ["User.Read", "openid", "offline_access"]
}

# ── GitHub Actions deploy identity (OIDC, no secrets) ───────────────────────────

resource "azuread_application" "github_deploy" {
  count            = var.github_deploy.repository == "" ? 0 : 1
  display_name     = var.names.entra_app_github_deploy
  owners           = local.owners
  sign_in_audience = "AzureADMyOrg"
}

resource "azuread_service_principal" "github_deploy" {
  count     = var.github_deploy.repository == "" ? 0 : 1
  client_id = azuread_application.github_deploy[0].client_id
  owners    = local.owners
}

resource "azuread_application_federated_identity_credential" "github" {
  # One deploy identity per client environment, usable only from two GitHub environments
  # (docs/CICD.md), whose protection rules live in GitHub:
  #   <code>-<env>       apply + bundle deploy (prd: required reviewers, main branch only)
  #   <code>-<env>-plan  plan only: pull requests and the pipeline (prd: main branch only)
  # No bare branch or pull_request subjects: every token comes through an environment.
  for_each = var.github_deploy.repository == "" ? {} : {
    env  = "repo:${var.github_deploy.repository}:environment:${var.github_deploy.environment}"
    plan = "repo:${var.github_deploy.repository}:environment:${var.github_deploy.environment}-plan"
  }
  application_id = azuread_application.github_deploy[0].id
  display_name   = "github-${each.key}"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = each.value
}

# Pipeline applies the infra stacks (github_deploy.infra_apply): Microsoft Graph application
# roles to manage Nova's groups and apps and to look up members. Admin consent is given by
# whoever applies this stack (needs Global Admin / Privileged Role Admin). (verify: exact set)
resource "azuread_app_role_assignment" "github_deploy_graph" {
  for_each            = var.github_deploy.repository != "" && var.github_deploy.infra_apply ? toset(["Group.ReadWrite.All", "Application.ReadWrite.OwnedBy", "User.ReadBasic.All"]) : toset([])
  app_role_id         = data.azuread_service_principal.msgraph.app_role_ids[each.value]
  principal_object_id = azuread_service_principal.github_deploy[0].object_id
  resource_object_id  = data.azuread_service_principal.msgraph.object_id
}
