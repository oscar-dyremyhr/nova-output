output "groups" {
  description = "Group key => { object_id, display_name }."
  value = {
    for k, g in azuread_group.this : k => {
      object_id    = g.object_id
      display_name = g.display_name
    }
  }
}

output "gateway_api_client_id" {
  value = azuread_application.gateway_api.client_id
}

output "gateway_api_identifier_uri" {
  value = azuread_application_identifier_uri.gateway_api.identifier_uri
}

output "gateway_api_scope" {
  description = "Full scope string clients request."
  value       = "${azuread_application_identifier_uri.gateway_api.identifier_uri}/${var.gateway_api.scope_name}"
}

output "copilot_client_id" {
  value = var.copilot_client.enabled ? azuread_application.copilot_client[0].client_id : null
}

output "copilot_client_secret" {
  value     = var.copilot_client.enabled ? azuread_application_password.copilot_client[0].value : null
  sensitive = true
}

output "github_deploy_client_id" {
  value = var.github_deploy.repository == "" ? null : azuread_application.github_deploy[0].client_id
}

output "github_deploy_object_id" {
  description = "Service principal object id, for Azure role assignments."
  value       = var.github_deploy.repository == "" ? null : azuread_service_principal.github_deploy[0].object_id
}
