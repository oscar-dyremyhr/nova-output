output "url" {
  description = "Public HTTPS URL of the gateway."
  value       = "https://${azurerm_container_app.gateway.ingress[0].fqdn}"
}

output "acr_login_server" {
  value = azurerm_container_registry.this.login_server
}

output "acr_id" {
  value = azurerm_container_registry.this.id
}

